"""The app's Usage tab: plans, burn so far, projected burn, and every model call."""

from __future__ import annotations

import time
from pathlib import Path

from nicegui import run, ui

from ..usage import day_start, month_start, projected_month
from .settings import save_settings

DASHBOARDS = {
    "gemini": ("Google AI Studio usage", "https://aistudio.google.com/usage"),
    "openai": ("OpenAI usage", "https://platform.openai.com/usage"),
    "claude": ("Anthropic console", "https://console.anthropic.com/settings/usage"),
    "groq": ("Groq usage", "https://console.groq.com/dashboard/usage"),
}
TIERS = {"free": "Free tier", "paid": "Paid (pay as you go)", "subscription": "Subscription",
         "local": "Local (no cost)"}
PROVIDERS = ["gemini", "openai", "claude", "groq", "ollama"]


def _money(x) -> str:
    x = x or 0.0
    return f"${x:,.4f}" if x < 1 else f"${x:,.2f}"


def _tok(n) -> str:
    n = n or 0
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(int(n))


def build_usage_tab(state) -> None:
    ui.label("What each provider costs you. Estimates use the published paid-tier prices; "
             "providers don't tell an API key your real plan or bill, so set your plan here."
             ).classes("spec")
    with ui.row().classes("items-center gap-3"):
        period = ui.toggle({"day": "Today", "month": "This month", "all": "All time"},
                           value="month")
        ui.button("Export CSV", icon="download", on_click=lambda: export()).props("outline")
    cards = ui.row().classes("w-full gap-3 flex-wrap")
    ui.label("By model and activity").classes("text-base font-medium mt-2")
    by_model = ui.table(columns=[
        {"name": "provider", "label": "Provider", "field": "provider", "align": "left"},
        {"name": "model", "label": "Model", "field": "model", "align": "left"},
        {"name": "activity", "label": "Used for", "field": "activity", "align": "left"},
        {"name": "calls", "label": "Calls", "field": "calls"},
        {"name": "tokens", "label": "Tokens", "field": "tokens"},
        {"name": "latency", "label": "Avg latency", "field": "latency"},
        {"name": "cost", "label": "Est. cost", "field": "cost"},
    ], rows=[]).classes("w-full overflow-x-auto").props("dense flat dark")
    ui.label("Latest calls").classes("text-base font-medium mt-2")
    recent = ui.table(columns=[
        {"name": "time", "label": "Time", "field": "time", "align": "left"},
        {"name": "model", "label": "Model", "field": "model", "align": "left"},
        {"name": "activity", "label": "Used for", "field": "activity", "align": "left"},
        {"name": "tokens", "label": "Tokens (in / out)", "field": "tokens"},
        {"name": "latency", "label": "Latency", "field": "latency"},
        {"name": "cost", "label": "Est. cost", "field": "cost"},
        {"name": "request", "label": "Asked", "field": "request", "align": "left"},
    ], rows=[], pagination=15).classes("w-full overflow-x-auto").props("dense flat dark wrap-cells")

    def since() -> float:
        return {"day": day_start(), "month": month_start(), "all": 0.0}[period.value]

    async def save_plan(provider, tier, budget):
        cfg = await run.io_bound(save_settings, state.cfg.root,
                                 {f"plans.{provider}.tier": tier,
                                  f"plans.{provider}.monthly_budget_usd": float(budget or 0)})
        state.reload(cfg)
        ui.notify(f"Saved {provider} plan", type="positive")
        refresh(force_cards=True)

    card_state = {"key": None}

    def draw_cards(usage):
        cards.clear()
        tot = usage.totals(since())
        month = usage.totals(month_start())
        shown = [p for p in PROVIDERS if p in tot or p in ("gemini",)] or ["gemini"]
        with cards:
            for p in shown:
                plan = usage.plan(p)
                t = tot.get(p, {})
                m = month.get(p, {})
                billed_m = m.get("billed") or 0.0
                cost_m = m.get("cost") or 0.0
                proj_est = projected_month(cost_m)
                proj_billed = projected_month(billed_m)
                budget = float(plan.get("monthly_budget_usd") or 0)
                with ui.card().classes("alfred-card w-[340px]"):
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(p.capitalize()).classes("text-lg font-medium")
                        ui.badge(TIERS.get(plan["tier"], plan["tier"])).props(
                            "color=" + {"free": "positive", "local": "grey"}.get(plan["tier"], "primary"))
                    with ui.grid(columns=2).classes("w-full gap-1"):
                        for label, val in [
                            ("Calls", f"{t.get('calls', 0) or 0}"),
                            ("Tokens", _tok(t.get("tokens"))),
                            ("Audio in / out", f"{_tok(t.get('in_audio'))} / {_tok(t.get('out_audio'))}"),
                            ("Images/video in", _tok(t.get("in_image"))),
                            ("Avg latency", f"{(t.get('latency') or 0) / 1000:.1f} s"),
                            ("Errors", f"{t.get('errors', 0) or 0}"),
                            ("Billed (period)", _money(t.get("billed"))),
                            ("At paid rates", _money(t.get("cost"))),
                            ("Month projected", _money(proj_billed) + (
                                f" (paid rates {_money(proj_est)})" if plan["tier"] == "free" else "")),
                        ]:
                            ui.label(label).classes("metric-label")
                            ui.label(val).classes("spec text-right")
                    if p == "gemini":
                        n = usage.requests_today_pacific("gemini")
                        ui.label(f"{n} requests since midnight US Pacific (free-tier daily limits "
                                 "reset then). Free tier: Google may use your data to improve its "
                                 "products.").classes("spec")
                    if budget > 0:
                        used = billed_m if plan["tier"] != "free" else cost_m
                        ui.label(f"Monthly budget {_money(budget)}: {used / budget * 100:.0f}% used"
                                 ).classes("spec")
                        ui.linear_progress(min(used / budget, 1.0), show_value=False).props(
                            "color=" + ("negative" if used > budget * 0.8 else "primary"))
                    with ui.row().classes("w-full items-center gap-2 no-wrap"):
                        tier = ui.select(TIERS, value=plan["tier"], label="Plan").classes("w-40")
                        bud = ui.number("Budget $/month", value=budget, min=0, step=1,
                                        format="%.0f").classes("w-32")
                        ui.button(icon="save", on_click=lambda p=p, tier=tier, bud=bud:
                                  save_plan(p, tier.value, bud.value)).props("flat round dense")
                    if p in DASHBOARDS:
                        name, url = DASHBOARDS[p]
                        ui.link(f"Real usage: {name}", url, new_tab=True).classes("spec")

    def refresh(force_cards: bool = False):
        usage = state.alfred.usage
        rows = usage.by_model(since())
        by_model.rows = [{**r, "tokens": _tok(r["tokens"]), "cost": _money(r["cost"]),
                          "latency": f"{(r['latency'] or 0) / 1000:.1f} s"} for r in rows]
        by_model.update()
        recent.rows = [{
            "id": r["id"],
            "time": time.strftime("%d %b %H:%M:%S", time.localtime(r["ts"])),
            "model": f"{r['provider']} / {r['model']}",
            "activity": r["activity"] + ("" if r["status"] == "ok" else " ⚠"),
            "tokens": f"{_tok(r['in_text'] + r['in_audio'] + r['in_image'])} / "
                      f"{_tok(r['out_text'] + r['out_audio'])}",
            "latency": f"{(r['latency_ms'] or r['duration_ms'] or 0) / 1000:.1f} s",
            "cost": _money(r["cost_usd"]),
            "request": (r["request"] or "")[:80],
        } for r in usage.recent(100)]
        recent.update()
        key = (period.value, len(recent.rows) and recent.rows[0]["id"])
        if force_cards or key != card_state["key"]:
            card_state["key"] = key
            draw_cards(usage)

    async def export():
        out = Path(state.cfg.data_dir) / "exports" / time.strftime("model_calls_%Y%m%d_%H%M%S.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        n = await run.io_bound(state.alfred.usage.export_csv, out)
        ui.notify(f"Exported {n} calls to {out}", type="positive", timeout=8000)
        ui.download.file(str(out))

    period.on_value_change(lambda e: refresh(force_cards=True))
    ui.timer(5.0, refresh)
    refresh(force_cards=True)
