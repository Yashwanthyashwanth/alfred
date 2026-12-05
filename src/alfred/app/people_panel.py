"""App card: scene analysis on/off, what Alfred currently sees, and the people it knows."""

from __future__ import annotations

import time
from pathlib import Path

from nicegui import run, ui

from .settings import save_settings


def ensure_analyzer(state):
    """Create the analyzer (models load on first use) if analysis is switched on."""
    if state.analyzer is None and state.cfg.get("analysis.enabled", True):
        from ..vision.analysis import OBJECTS, TAGS, Models, SceneAnalyzer
        objs = list(state.cfg.get("analysis.objects", OBJECTS))
        state.analyzer = SceneAnalyzer(
            state.alfred.store, state.cfg.data_dir, state.camera.frame,
            Models(Path(state.cfg.root) / "models", objs, list(state.cfg.get("analysis.tags", TAGS))),
            history=state.history, faces_enabled=bool(state.cfg.get("analysis.faces", True)),
            on_change=lambda text: state.scene_changes.append(text))
    return state.analyzer


def build_people_panel(state) -> None:
    with ui.card().classes("alfred-card w-full") as card:
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("What Alfred notices").classes("text-lg font-medium")
            enabled = ui.switch("Analyze camera", value=bool(state.cfg.get("analysis.enabled", True)))
        ui.label("While the camera is on, Alfred checks every second, on this laptop's GPU, for "
                 "objects (keys, wallet, cup, phone…), what you're doing, and who is there. It only "
                 "writes to memory when something appears or leaves.").classes("spec")
        faces = ui.switch("Recognise people's faces", value=bool(state.cfg.get("analysis.faces", True)))
        now_label = ui.label("").classes("spec")
        stats = ui.label("").classes("spec")
        ui.label("People").classes("text-base font-medium mt-1")
        ui.label("Unknown faces stay unnamed until you name them. Giving two groups the same name "
                 "merges them. Delete removes the person's faces and every memory about them.").classes("spec")
        people_col = ui.column().classes("w-full gap-1")

    def draw_people():
        people_col.clear()
        if state.analyzer is None:
            with people_col:
                ui.label("Turn on the camera with analysis to start recognising people.").classes("spec italic")
            return
        plist = state.analyzer.people.list()
        with people_col:
            if not plist:
                ui.label("Nobody seen yet.").classes("spec italic")
            for p in plist:
                with ui.row().classes("w-full items-center no-wrap gap-2"):
                    if p["thumb"]:
                        ui.image(str(Path(state.cfg.data_dir) / p["thumb"])).classes("w-12 h-12 rounded")
                    name = ui.input(value=p["name"] or "", placeholder=p["display"]).props("dense outlined").classes("w-40")
                    seen = time.strftime("%d %b %H:%M", time.localtime(p["last_seen"] or p["created"]))
                    ui.label(f"{p['faces']} faces · last seen {seen}").classes("spec")
                    ui.button(icon="save", on_click=lambda p=p, name=name: rename(p["id"], name.value)
                              ).props("flat round dense").tooltip("Save name")
                    ui.button(icon="delete", on_click=lambda p=p: delete(p)
                              ).props("flat round dense color=negative").tooltip("Forget this person")

    def rename(pid, name):
        if not (name or "").strip():
            ui.notify("Type a name first", type="warning")
            return
        state.analyzer.people.rename(pid, name)
        ui.notify(f"Saved: {name}", type="positive")
        draw_people()

    async def delete(p):
        with card, ui.dialog() as dlg, ui.card().classes("alfred-card"):
            ui.label(f"Forget {p['display']}?").classes("text-lg")
            ui.label("Deletes their face pictures, face data and every memory entry about them. "
                     "This can't be undone.").classes("spec")
            with ui.row():
                ui.button("Forget", on_click=lambda: dlg.submit(True)).props("color=negative")
                ui.button("Cancel", on_click=lambda: dlg.submit(False)).props("flat")
        if await dlg:
            out = state.analyzer.people.delete(p["id"])
            ui.notify(f"Forgot {p['display']}: {out['faces']} faces, {out['memories']} memories removed",
                      type="positive")
            draw_people()

    async def set_enabled(e):
        cfg = await run.io_bound(save_settings, state.cfg.root, {"analysis.enabled": bool(e.value)})
        state.cfg = cfg
        if not e.value and state.analyzer:
            state.analyzer.stop()

    async def set_faces(e):
        cfg = await run.io_bound(save_settings, state.cfg.root, {"analysis.faces": bool(e.value)})
        state.cfg = cfg
        if state.analyzer:
            state.analyzer.faces_enabled = bool(e.value)
    enabled.on_value_change(set_enabled)
    faces.on_value_change(set_faces)

    def refresh():
        on = enabled.value and state.camera.running
        if on:
            first = state.analyzer is None
            a = ensure_analyzer(state)
            if a and not a.running:
                a.start()
            if first:
                draw_people()
        elif state.analyzer and state.analyzer.running:
            state.analyzer.stop()
        a = state.analyzer
        if a and a.running:
            cur = sorted({a.labels[k] for k in a.present if k in a.labels})
            now_label.set_text("Now: " + (", ".join(cur) if cur else "nothing notable"))
            err = f"  ⚠ {a.errors[-1]}" if a.errors else ""
            stats.set_text(f"Looked {a.stats['looked']} times ({a.last_ms:.0f} ms each), "
                           f"logged {a.stats['changes']} changes.{err}"
                           if a.stats["looked"] else "Loading the vision models (first time takes ~15 s)…")
        elif not enabled.value:
            now_label.set_text("Off.")
            stats.set_text("")
        else:
            now_label.set_text("Turn the camera on to start.")
        if state.scene_changes:
            state.scene_changes.clear()
            draw_people()
    ui.timer(1.0, refresh)
    draw_people()
