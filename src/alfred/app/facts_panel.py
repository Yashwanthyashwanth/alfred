"""App card: the facts and corrections Alfred must always follow (editable by hand or voice)."""

from __future__ import annotations

import time

from nicegui import ui


def build_facts_panel(state) -> None:
    with ui.card().classes("alfred-card w-full"):
        ui.label("Facts & corrections").classes("text-lg font-medium")
        ui.label("Things Alfred must always get right. It adds to this when you correct it by voice "
                 "(\"no, that's my father\"); you can add or remove them here too.").classes("spec")
        col = ui.column().classes("w-full gap-0")
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            box = ui.input(placeholder="e.g. 204554.jpg is me and my father").props("dense outlined").classes("flex-1")
            ui.button(icon="add", on_click=lambda: add()).props("flat round dense")

    shown = {"n": -1}

    def draw():
        facts = state.facts.all()
        shown["n"] = len(facts)
        col.clear()
        with col:
            if not facts:
                ui.label("Nothing yet.").classes("spec italic")
            for f in reversed(facts):
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ui.label(f"{f['text']}").classes("spec")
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

    box.on("keydown.enter", lambda: add())
    ui.timer(3.0, lambda: draw() if len(state.facts.all()) != shown["n"] else None)
    draw()
