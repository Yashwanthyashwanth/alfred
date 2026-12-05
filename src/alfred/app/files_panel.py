"""App card: which folders Alfred may use, what it may do there, and approvals."""

from __future__ import annotations

from pathlib import Path

from nicegui import run, ui

from ..tools.workspace import Workspace, is_secret_path
from .settings import save_settings

HOME = Path.home()
QUICK = {"Documents": HOME / "Documents", "Desktop": HOME / "Desktop",
         "Downloads": HOME / "Downloads", "Alfred project": Path(__file__).resolve().parents[3]}


def workspace_from_config(state) -> Workspace | None:
    w = state.cfg.section("workspace")
    if not w.get("enabled", False):
        return None
    folders = [f for f in w.get("folders", []) if Path(f).exists()]
    from ..vision.media import photos_dir, videos_dir
    media = [p for p in (photos_dir(state.cfg), videos_dir(state.cfg),
                         Path(state.cfg.data_dir) / "history") if p.exists()]
    ws = Workspace(folders, readonly_folders=media, allow_edit=bool(w.get("allow_edit", False)),
                   allow_run=bool(w.get("allow_run", False)),
                   ask_before_edit=bool(w.get("ask_before_edit", True)),
                   ask_before_run=bool(w.get("ask_before_run", True)))
    return ws


def build_files_panel(state) -> None:
    w = state.cfg.section("workspace")
    folders: list[str] = list(w.get("folders", []))

    with ui.card().classes("alfred-card w-full") as card:
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Files & programs").classes("text-lg font-medium")
            enabled = ui.switch("Alfred can use my folders", value=bool(w.get("enabled", False)))
        ui.label("Alfred reads, edits and runs things only inside these folders, without seeing "
                 "your screen. .env files and other secrets (.ssh, keys, credentials) are never "
                 "read, and their values are removed from anything Alfred sees.").classes("spec")
        folder_col = ui.column().classes("w-full gap-0")
        with ui.row().classes("w-full items-center no-wrap gap-2"):
            new_path = ui.input(placeholder=r"Add a folder, e.g. C:\Users\Yashwanth\Projects"
                                ).classes("flex-1").props("dense outlined")
            ui.button(icon="add", on_click=lambda: add(new_path.value)).props("flat round dense")
        with ui.row().classes("gap-1"):
            for label, p in QUICK.items():
                ui.button(f"+ {label}", on_click=lambda p=p: add(str(p))).props("flat dense no-caps size=sm")
        with ui.grid(columns=2).classes("w-full gap-1 mt-1"):
            allow_edit = ui.switch("Alfred can edit files", value=bool(w.get("allow_edit", False)))
            ask_edit = ui.switch("Ask me before each edit", value=bool(w.get("ask_before_edit", True)))
            allow_run = ui.switch("Alfred can run programs", value=bool(w.get("allow_run", False)))
            ask_run = ui.switch("Ask me before each run", value=bool(w.get("ask_before_run", True)))
        note = ui.label("").classes("spec")

    def draw():
        folder_col.clear()
        with folder_col:
            if not folders:
                ui.label("No folders shared yet.").classes("spec italic")
            for f in folders:
                with ui.row().classes("w-full items-center justify-between no-wrap"):
                    ok = Path(f).exists()
                    ui.label(("📁 " if ok else "⚠ ") + f).classes("spec truncate")
                    ui.button(icon="close", on_click=lambda f=f: remove(f)).props("flat round dense size=sm")

    async def approver(kind: str, title: str, detail: str) -> bool:
        with card, ui.dialog().props("persistent") as dlg, ui.card().classes("alfred-card min-w-[640px]"):
            ui.label(("✏️ " if kind == "edit" else "▶️ ") + title).classes("text-lg font-medium")
            ui.label("Alfred wants to do this. Approve?").classes("spec")
            ui.code(detail, language="diff" if kind == "edit" else "powershell").classes(
                "w-full max-h-[50vh] overflow-auto")
            with ui.row():
                ui.button("Approve", icon="check", on_click=lambda: dlg.submit(True)).props("color=positive")
                ui.button("Deny", icon="close", on_click=lambda: dlg.submit(False)).props("color=negative flat")
        result = await dlg
        dlg.clear()
        return bool(result)

    async def apply(save: bool = True):
        if save:
            cfg = await run.io_bound(save_settings, state.cfg.root, {
                "workspace.enabled": bool(enabled.value),
                "workspace.folders": folders,
                "workspace.allow_edit": bool(allow_edit.value),
                "workspace.allow_run": bool(allow_run.value),
                "workspace.ask_before_edit": bool(ask_edit.value),
                "workspace.ask_before_run": bool(ask_run.value),
            })
            state.reload(cfg)
        ws = workspace_from_config(state)
        if ws is not None:
            ws.approver = approver
            ws.on_action = lambda text: state.actions.append(text)
        state.workspace = ws
        state.toolchat = None
        if state.live:
            state.live.workspace = ws
            if state.live.session is not None:   # tell the running Live session right away
                await state.live.note("Yashwanth just changed your file permissions. "
                                      + (ws.describe() if ws else "File and program tools are now off."))
        if ws is None:
            note.set_text("Off: Alfred can't touch your files.")
        else:
            can = ["read"] + (["edit"] if ws.allow_edit else []) + (["run programs"] if ws.allow_run else [])
            asks = [k for k, v in (("edits", ws.allow_edit and ws.ask_before_edit),
                                   ("runs", ws.allow_run and ws.ask_before_run)) if v]
            note.set_text(f"On: Alfred can {', '.join(can)} in {len(ws.folders)} folder(s)"
                          + (f"; asks before {' and '.join(asks)}." if asks else ".")
                          + " Works in Live voice, and in typed chat when the chat brain is Gemini.")

    async def add(path: str | None):
        p = (path or "").strip().strip('"')
        if not p:
            return
        pp = Path(p).expanduser()
        if not pp.is_dir():
            ui.notify(f"Not a folder: {p}", type="warning")
            return
        if is_secret_path(pp):
            ui.notify("That folder holds secrets; Alfred can't have it.", type="negative")
            return
        s = str(pp.resolve())
        if s not in folders:
            folders.append(s)
        new_path.value = ""
        draw()
        await apply()

    async def remove(f: str):
        folders.remove(f)
        draw()
        await apply()

    for sw in (enabled, allow_edit, allow_run, ask_edit, ask_run):
        sw.on_value_change(lambda e: apply())
    draw()
    ui.timer(0.1, lambda: apply(save=False), once=True)
