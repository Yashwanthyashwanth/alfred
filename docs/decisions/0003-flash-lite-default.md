# 0003: Gemini 3.5 Flash-Lite as the default text and vision model

Date: 2026-12-05 · Status: accepted

Context: Gemini 3.8 Flash's free tier allows 5 requests/minute and 20/day and was often overloaded
(503s, timeouts); test runs used up most of a day's quota.

Decision: default to `gemini-3.5-flash-lite` (15/min, 500/day, ~2–3 s per call) for typed chat with
tools, picture picking, summaries and the diary judge; fall back to `gemini-3.5-flash`; skip a busy
model for 10 minutes. Tests never use 3.8 Flash.

Consequences: slightly weaker reasoning than 3.8 Flash, compensated by tools and look-and-reason
prompts; 3.8 Flash can still be picked manually in the Models tab.
