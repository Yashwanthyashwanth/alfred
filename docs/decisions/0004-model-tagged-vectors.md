# 0004: Search vectors tagged by model; text is the source of truth

Date: 2026-12-05 · Status: accepted

Context: meaning search should use Gemini Embedding 2 (better, multimodal, free tier) but keep
working offline, and vectors from different models must never be compared. Yashwanth asked to be able
to clean up and re-embed per model without losing data.

Decision: a `vec` table keyed by (kind, item, model). Every model ranks separately with its own query
embedding; rankings are fused with RRF. The local `e5-small` model indexes everything immediately;
Gemini catches up when reachable (backs off 60 s on rate limits, 5 minutes when offline). Any model's
vectors can be dropped or rebuilt from the original text (`alfred memory`, Facts card).

Consequences: two vectors per item (~1.2 KB), rebuildable at any time; Gemini's free-tier embedding
rate limit makes catch-up slow but automatic.
