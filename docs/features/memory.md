# Memory, facts and search

Alfred remembers what you said, what it saw, what it did, and the facts you gave it, and finds them
again by meaning ("that hilarious frog picture a few months back").

| Action | Voice | App / command |
| --- | --- | --- |
| Ask about the past | "When did I last see my keys?", "Do you remember…" | — |
| Correct Alfred | "No, that's my father, not me" (saved as a fact) | Facts & corrections card |
| Give a standing instruction | "From now on…", "you should never…" (saved as an instruction) | Same card |
| Forget a fact | "Forget that" | ✕ on the fact |
| Forget recent time | "Forget the last 10 minutes" | — |
| Pause/resume recording | "Pause recording" / "resume recording" | — |
| Index status, rebuild | — | Facts card → Memory index, or `alfred memory [index|reembed M|drop M]` |
| Snapshot the database | — | `alfred backup` (also automatic daily) |

What's stored: utterances, frames (captions), observations (objects, people, activity, events),
actions Alfred took (`memory_action`), facts, one-line session summaries, model calls.

Search (`memory_search` tool → `Retriever.search`):
1. Time filter from phrases ("yesterday", "this morning"; English and Kannada).
2. BM25 keyword search over utterances, captions and actions.
3. Observation lookups when the question hints at a slot.
4. Meaning search: each embedding model ranks separately (`gemini-embedding-2@768`,
   `e5-small@384`); the query is embedded with the same model; only close matches vote.
5. Reciprocal-rank fusion (k = 20), ±2 minute temporal join, facts ×1.5, actions ×1.2, a mild recency
   preference except for reminiscing questions, duplicates collapsed, top 8.

Facts: no fixed list in the prompt. After each thing you say, the (up to 3) saved facts closest to it
by meaning are handed to Alfred once per session, and typed chat gets them with each message; the rest
are found with memory_search. Standing instructions (fact kind `instruction`) all go into every session, within `memory.instruction_budget_tokens`
(1500, about 4 characters a token): at 75% Alfred tells you to review them and the Facts card shows
the meter; past 100% new ones are refused until you remove or merge some. Saving one returns related
instructions so Alfred asks you which to keep when they conflict. Alfred itself decides when something
is worth saving (a fact, a correction or an instruction) and calls `remember_fact`; there is no trigger phrase.
The only automatic check: if it claims it saved or will remember something and no `remember_fact` ran, a
silent turn makes it save. Vectors are tagged by
model and rebuilt from the text at any time; offline, the local model indexes immediately and Gemini
catches up when reachable. See [data](../data.md) and [decision 0004](../decisions/0004-model-tagged-vectors.md).
