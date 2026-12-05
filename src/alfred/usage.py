"""Every model call Alfred makes, with tokens, timing and estimated cost, in memory.db.

Table `model_call` is meant for later analysis: one row per call (a chat reply, a Live voice
turn, an event-diary judgement, a caption), with what the model was asked to do and a short
preview of what it produced. `alfred usage --csv file.csv` exports it.

Cost is an *estimate* at the provider's published paid rates (USD per 1M tokens). Provider
APIs don't expose your plan or real bill to an API key, so the plan (free tier or paid, and a
monthly budget) comes from config.toml `[plans.<provider>]`. On a free tier the real cost is
$0 and the estimate shows what the same usage would cost on the paid tier.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

# USD per 1M tokens: (input_text, input_audio, input_image, output_text, output_audio).
# From Google AI Studio's pricing page, December 2026. Override in config [pricing."<model>"].
PRICES: dict[str, tuple[float, float, float, float, float]] = {
    "gemini-4-live": (0.75, 3.00, 1.00, 4.50, 12.00),
    "gemini-3.8-live": (0.75, 3.00, 1.00, 4.50, 12.00),
    "gemini-3.8-live-extended-thinking": (0.75, 3.00, 1.00, 4.50, 12.00),
    "gemini-3.8-flash": (0.75, 0.75, 0.75, 3.75, 3.75),   # $1.50 / $7.50 from 2027-01-01
    "gemini-3.5-flash-lite": (0.30, 0.30, 0.30, 2.50, 2.50),
}
LOCAL_PROVIDERS = {"ollama", "local", "echo"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS model_call (
    id INTEGER PRIMARY KEY,
    ts REAL NOT NULL,
    provider TEXT NOT NULL,          -- gemini, openai, ollama, claude, groq, ...
    model TEXT NOT NULL,
    activity TEXT NOT NULL,          -- chat, live_voice, live_screen, event_judge, caption, ...
    in_text INTEGER DEFAULT 0,
    in_audio INTEGER DEFAULT 0,
    in_image INTEGER DEFAULT 0,
    out_text INTEGER DEFAULT 0,
    out_audio INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    latency_ms REAL,                 -- time to first output (or whole call)
    duration_ms REAL,                -- whole call
    cost_usd REAL DEFAULT 0,         -- estimate at paid rates
    billed_usd REAL DEFAULT 0,       -- 0 on a free tier / local
    status TEXT DEFAULT 'ok',
    request TEXT,                    -- what it was asked (short)
    response TEXT,                   -- what it produced (short)
    meta TEXT                        -- json: anything else
);
CREATE INDEX IF NOT EXISTS idx_model_call_ts ON model_call(ts);
CREATE INDEX IF NOT EXISTS idx_model_call_provider ON model_call(provider, ts);
"""


@dataclass
class Tokens:
    in_text: int = 0
    in_audio: int = 0
    in_image: int = 0
    out_text: int = 0
    out_audio: int = 0

    @property
    def total(self) -> int:
        return self.in_text + self.in_audio + self.in_image + self.out_text + self.out_audio

    def __iadd__(self, o: "Tokens"):
        for k in ("in_text", "in_audio", "in_image", "out_text", "out_audio"):
            setattr(self, k, getattr(self, k) + getattr(o, k))
        return self


def tokens_from_gemini(usage) -> Tokens:
    """google-genai UsageMetadata -> Tokens, split by modality when the API says so."""
    t = Tokens()
    if usage is None:
        return t

    def split(details, total, prefix):
        got = 0
        for d in details or []:
            m = str(getattr(d, "modality", "") or "").upper()
            n = int(getattr(d, "token_count", 0) or 0)
            got += n
            if "AUDIO" in m:
                setattr(t, f"{prefix}_audio", getattr(t, f"{prefix}_audio") + n)
            elif "IMAGE" in m or "VIDEO" in m:
                if prefix == "in":
                    t.in_image += n
                else:
                    t.out_text += n
            else:
                setattr(t, f"{prefix}_text", getattr(t, f"{prefix}_text") + n)
        if total and got < total:  # undetailed remainder counts as text
            setattr(t, f"{prefix}_text", getattr(t, f"{prefix}_text") + (total - got))

    split(getattr(usage, "prompt_tokens_details", None),
          int(getattr(usage, "prompt_token_count", 0) or 0), "in")
    out_total = int(getattr(usage, "response_token_count", 0) or
                    getattr(usage, "candidates_token_count", 0) or 0)
    out_total += int(getattr(usage, "thoughts_token_count", 0) or 0)
    split(getattr(usage, "response_tokens_details", None) or
          getattr(usage, "candidates_tokens_details", None), out_total, "out")
    return t


class UsageLog:
    def __init__(self, db_path: str | Path, cfg=None):
        self.cfg = cfg
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.conn:
            self.conn.executescript(SCHEMA)

    # ---- pricing & plans ----------------------------------------------------------

    def price(self, model: str) -> tuple[float, ...] | None:
        if self.cfg is not None:
            p = self.cfg.get(f"pricing.{model}")
            if isinstance(p, dict):
                return tuple(float(p.get(k, 0)) for k in
                             ("in_text", "in_audio", "in_image", "out_text", "out_audio"))
        return PRICES.get(model)

    def plan(self, provider: str) -> dict:
        p = dict(self.cfg.section("plans", provider)) if self.cfg is not None else {}
        if provider in LOCAL_PROVIDERS:
            p.setdefault("tier", "local")
        p.setdefault("tier", "free" if provider == "gemini" else "paid")
        p.setdefault("monthly_budget_usd", 0.0)
        return p

    def estimate(self, model: str, t: Tokens) -> float | None:
        p = self.price(model)
        if p is None:
            return None
        return (t.in_text * p[0] + t.in_audio * p[1] + t.in_image * p[2]
                + t.out_text * p[3] + t.out_audio * p[4]) / 1e6

    # ---- writing ------------------------------------------------------------------

    def record(self, provider: str, model: str, activity: str, tokens: Tokens | None = None,
               latency_ms: float | None = None, duration_ms: float | None = None,
               status: str = "ok", request: str = "", response: str = "",
               meta: dict | None = None, ts: float | None = None) -> int:
        t = tokens or Tokens()
        cost = 0.0 if provider in LOCAL_PROVIDERS else (self.estimate(model, t) or 0.0)
        tier = self.plan(provider).get("tier")
        billed = 0.0 if tier in ("free", "local", "subscription") else cost
        with self._lock, self.conn:
            cur = self.conn.execute(
                "INSERT INTO model_call(ts, provider, model, activity, in_text, in_audio, in_image,"
                " out_text, out_audio, total_tokens, latency_ms, duration_ms, cost_usd, billed_usd,"
                " status, request, response, meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts or time.time(), provider, model, activity, t.in_text, t.in_audio, t.in_image,
                 t.out_text, t.out_audio, t.total, latency_ms, duration_ms, cost, billed, status,
                 (request or "")[:500], (response or "")[:500],
                 json.dumps(meta, default=str) if meta else None))
            return cur.lastrowid

    # ---- reading ------------------------------------------------------------------

    def totals(self, since: float, provider: str | None = None) -> dict:
        q = ("SELECT provider, COUNT(*) calls, SUM(total_tokens) tokens, SUM(in_audio) in_audio,"
             " SUM(out_audio) out_audio, SUM(in_image) in_image, SUM(cost_usd) cost,"
             " SUM(billed_usd) billed, AVG(latency_ms) latency, SUM(status != 'ok') errors"
             " FROM model_call WHERE ts >= ?")
        args: list = [since]
        if provider:
            q += " AND provider = ?"
            args.append(provider)
        q += " GROUP BY provider"
        with self._lock:
            return {r["provider"]: dict(r) for r in self.conn.execute(q, args)}

    def by_model(self, since: float) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT provider, model, activity, COUNT(*) calls, SUM(total_tokens) tokens,"
                " SUM(cost_usd) cost, AVG(latency_ms) latency FROM model_call WHERE ts >= ?"
                " GROUP BY provider, model, activity ORDER BY cost DESC, tokens DESC", (since,))]

    def recent(self, n: int = 50) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(
                "SELECT * FROM model_call ORDER BY ts DESC LIMIT ?", (n,))]

    def requests_today_pacific(self, provider: str, model: str | None = None) -> int:
        """Free-tier daily quotas reset at midnight US Pacific time."""
        from datetime import datetime, timedelta, timezone
        try:
            from zoneinfo import ZoneInfo
            now = datetime.now(ZoneInfo("America/Los_Angeles"))
        except Exception:
            now = datetime.now(timezone(timedelta(hours=-8)))
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        q, args = "SELECT COUNT(*) FROM model_call WHERE provider = ? AND ts >= ?", [provider, start]
        if model:
            q += " AND model = ?"
            args.append(model)
        with self._lock:
            return self.conn.execute(q, args).fetchone()[0]

    def export_csv(self, path: str | Path) -> int:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM model_call ORDER BY ts").fetchall()
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if rows:
                w.writerow(["time_local"] + list(rows[0].keys()))
            for r in rows:
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["ts"]))] + list(r))
        return len(rows)


def month_start(now: float | None = None) -> float:
    lt = time.localtime(now or time.time())
    return time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def day_start(now: float | None = None) -> float:
    lt = time.localtime(now or time.time())
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def projected_month(cost_so_far: float, now: float | None = None) -> float:
    """Straight-line projection of this month's spend from the days elapsed."""
    import calendar
    now = now or time.time()
    lt = time.localtime(now)
    days = calendar.monthrange(lt.tm_year, lt.tm_mon)[1]
    elapsed = max((now - month_start(now)) / 86400, 0.25)
    return cost_so_far / elapsed * days
