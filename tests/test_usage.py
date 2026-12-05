import time
from types import SimpleNamespace as NS

from alfred.config import Config
from alfred.usage import Tokens, UsageLog, projected_month, tokens_from_gemini


def _log(tmp_path, raw=None):
    return UsageLog(tmp_path / "m.db", Config(raw=raw or {}, root=tmp_path))


def test_gemini_usage_is_split_by_modality():
    u = NS(prompt_token_count=132, response_token_count=37, thoughts_token_count=32,
           prompt_tokens_details=[NS(modality="TEXT", token_count=52),
                                  NS(modality="AUDIO", token_count=46),
                                  NS(modality="VIDEO", token_count=20)],
           response_tokens_details=[NS(modality="AUDIO", token_count=37)])
    t = tokens_from_gemini(u)
    assert (t.in_text, t.in_audio, t.in_image) == (52 + 14, 46, 20)
    assert (t.out_audio, t.out_text) == (37, 32)  # thinking billed as output text


def test_cost_estimate_and_free_tier(tmp_path):
    log = _log(tmp_path)
    t = Tokens(in_audio=1_000_000, out_audio=1_000_000)
    log.record("gemini", "gemini-4-live", "live_voice", t)
    row = log.recent(1)[0]
    assert abs(row["cost_usd"] - 15.0) < 1e-6   # $3 in + $12 out
    assert row["billed_usd"] == 0               # gemini defaults to the free tier


def test_paid_plan_bills_and_local_is_free(tmp_path):
    log = _log(tmp_path, {"plans": {"gemini": {"tier": "paid"}}})
    log.record("gemini", "gemini-3.5-flash-lite", "event_judge", Tokens(in_text=1_000_000))
    log.record("ollama", "qwen3:4b", "chat", Tokens(in_text=5000, out_text=100))
    rows = {r["provider"]: r for r in log.recent(5)}
    assert abs(rows["gemini"]["billed_usd"] - 0.30) < 1e-6
    assert rows["ollama"]["cost_usd"] == 0
    tot = log.totals(0)
    assert tot["gemini"]["calls"] == 1 and tot["ollama"]["tokens"] == 5100


def test_custom_price_override(tmp_path):
    log = _log(tmp_path, {"pricing": {"gpt-6-luna": {"in_text": 1.0, "out_text": 2.0}}})
    log.record("openai", "gpt-6-luna", "chat", Tokens(in_text=1_000_000, out_text=1_000_000))
    assert abs(log.recent(1)[0]["cost_usd"] - 3.0) < 1e-6


def test_csv_export(tmp_path):
    log = _log(tmp_path)
    log.record("gemini", "gemini-4-live", "live_voice", Tokens(in_text=10), request="hi",
               response="hello")
    n = log.export_csv(tmp_path / "u.csv")
    text = (tmp_path / "u.csv").read_text(encoding="utf-8")
    assert n == 1 and "live_voice" in text and "time_local" in text


def test_projection_scales_to_month():
    now = time.time()
    assert projected_month(0.0, now) == 0.0
    assert projected_month(1.0, now) >= 1.0
