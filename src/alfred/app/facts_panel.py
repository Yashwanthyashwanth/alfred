"""App card: the facts and corrections Alfred must always follow (editable by hand or voice)."""

from __future__ import annotations

import time

from nicegui import ui


def build_facts_panel(state) -> None:
    with ui.card().classes("alfred-card w-full"):
        ui.label("Facts & corrections").classes("text-lg font-medium")
        ui.label("Things Alfred must always get right. It adds to this when you correct it by voice "
                 "(\"no, that's my father\"); you can add or remove them here too.").classes("spec")
        budget_label = ui.label("").classes("metric-label")
        col = ui.column().classes("w-full gap-0")
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            box = ui.input(placeholder="e.g. 204554.jpg is me and my father").props("dense outlined").classes("flex-1")
            ui.button(icon="add", on_click=lambda: add()).props("flat round dense")
        ui.label("Memory index").classes("text-base font-medium mt-2")
        mem_label = ui.label("").classes("spec")
        mem_rows = ui.column().classes("w-full gap-0")

    shown = {"n": -1}

    def draw():
        facts = state.facts.all()
        shown["n"] = len(facts)
        used, budget = state.facts.instruction_usage()
        n_rules = len(state.facts.instructions())
        warn = " - time to review them" if used >= 0.75 * budget else ""
        budget_label.text = f"Standing instructions: {n_rules} ({used}/{budget} tokens, {100 * used // max(budget, 1)}%){warn}"
        col.clear()
        with col:
            if not facts:
                ui.label("Nothing yet.").classes("spec italic")
            for f in reversed(facts):
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ui.label(("Instruction: " if f["kind"] == "instruction" else "") + f["text"]).classes("spec")
                    with ui.row().classes("items-center no-wrap gap-1"):
                        ui.label(time.strftime("%d %b", time.localtime(f["ts"]))).classes("metric-label")
                        ui.button(icon="close", on_click=lambda f=f: remove(f)).props("flat round dense size=sm")

    def add():
        t = (box.value or "").strip()
        if t:
            state.facts.add(t)
            box.value = ""
            draw()

    def remove(f):
        with state.facts.store._lock, state.facts.store.conn:
            state.facts.store.conn.execute("UPDATE fact SET active = 0 WHERE id = ?", (f["id"],))
        draw()

    def draw_memory():
        sem = getattr(state, "semantic", None)
        if sem is None:
            mem_label.set_text("Meaning search is off.")
            return
        st = sem.stats()
        mem_label.set_text(("Gemini reachable" if st["gemini_online"] else "Gemini offline: using the local "
                            "model; Gemini will catch up automatically") +
                           (f"  ⚠ {st['last_error'][:120]}" if st["last_error"] else ""))
        mem_rows.clear()
        with mem_rows:
            for name, s in st["models"].items():
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    missing = "" if s["missing"] is None else f", {s['missing']} waiting"
                    ui.label(f"{name}: {s['vectors']} vectors{missing}").classes("spec")
                    with ui.row().classes("gap-1 no-wrap"):
                        ui.button("Re-embed", on_click=lambda n=name: (sem.reembed(n), draw_memory())
                                  ).props("flat dense no-caps size=sm")
                        ui.button("Delete", on_click=lambda n=name: (sem.drop(n), draw_memory())
                                  ).props("flat dense no-caps size=sm color=negative")
    ui.timer(10.0, draw_memory)
    draw_memory()

    box.on("keydown.enter", lambda: add())
    ui.timer(3.0, lambda: draw() if len(state.facts.all()) != shown["n"] else None)
    draw()
