# Data

All of Alfred's memory is on this laptop in `data\` (git-ignored). **It is production data and the
only copy exists here**: never write test data into it, never delete from it outside the app's own
features without Yashwanth's explicit yes, and snapshot before any migration.

## Database: `data\memory.db` (SQLite, WAL)

| Table | Holds |
| --- | --- |
| `episode` | Activity sessions (5-minute gaps split them) |
| `utterance` (+ `utterance_fts`) | What you and Alfred said |
| `frame` (+ `frame_fts`) | Pictures kept (history, events, photos) with captions |
| `observation` | Things noted: objects, activity, person, event, photo, holding, clothing… |
| `memory_action` (+ `action_fts`) | What Alfred did (photo shown, video played, file edited, session summary) |
| `fact` | Facts and corrections (soft-deleted with `active = 0`) |
| `person`, `face` | Recognised people and up to 20 face embeddings each |
| `vec` | Search vectors, one row per item **per model** (`model` column); rebuildable from text |
| `image_index` | CLIP embedding + face ids per picture file |
| `embedding` | Legacy single-model vectors (unused by default) |
| `model_call` | Every model call: tokens, latency, cost, request/response preview |
| `tool_log` | Every tool call in Live and typed chat, with arguments and result (debugging; not searched) |

Schema changes are additive only (`CREATE ... IF NOT EXISTS`, new columns with defaults).

## Folders

| Folder | Contents | Typical size |
| --- | --- | --- |
| `history\<date>\` | Kept camera/screen frames, AVIF q85 | ~40 KB each |
| `events\<date>\` | Older event photos (320 px JPEG) | ~6 KB each |
| `thumbs\` | 320 px previews for the app | ~10 KB each |
| `faces\<person id>\` | Face crops | ~5 KB each |
| `frames\`, `audio\` | `alfred capture` keyframes, `alfred voice` clips | — |
| `backups\` | Database snapshots | size of memory.db each |
| `exports\` | (unused) | — |

Photos and videos you ask for (including screen recordings, `alfred-screen_*.mp4`) live outside `data\`:
`Pictures\alfred-photos` and `Videos\alfred-video-recording`.

## Backups

- Automatic: one consistent snapshot of `memory.db` a day (SQLite backup API + integrity check),
  newest 7 kept, capped at 5 GB and 10% of free disk (always at least one).
- Manual: `alfred backup` (or `--tag before-<change>`); tagged snapshots are never pruned.
- Not yet covered: the media folders (could reach 100–200 GB) and any off-laptop copy. Planned:
  incremental copy of new files to a second drive or cloud.

## Deleting

- "Forget the last N minutes" deletes rows and files from that window.
- What Alfred notices → 🗑 on a person deletes their faces, crops and memories and scrubs captions.
- Facts card ✕ deactivates a fact; Memory index → Delete drops one model's vectors (text kept).
