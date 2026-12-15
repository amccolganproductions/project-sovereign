---
name: bug-inbox
description: Triage the in-game bug inbox (bugs/inbox/ in the main checkout) — the reports the player filed with the F8 hotkey while playing. Use when the user says "triage the bug inbox", "look at my bug reports", "/bug-inbox", or asks what bugs they filed.
---

# Triage the bug inbox

The player files bugs mid-play with **F8** (game/src/ui/BugReport.ts → backend/bug_report.py).
Each report is one folder in the MAIN checkout's `bugs/inbox/<YYYYMMDD-HHMMSS>-<slug>/`
(gitignored), holding:

| file | what it is |
|---|---|
| `report.md` | the player's words, severity, tier/place/game time, client errors + failed calls — **read first** |
| `screen.png` | the real screen at the keypress, before the box opened — **look at it** (Read the PNG) |
| `screen_marked.png` | the same shot with what the player drew on it (red/yellow strokes and boxes) — when present, **look at this first**: it points at the bug |
| `backend.log.txt` | the backend log up to the keypress, a marker line, then what was written while the player typed. Since 2026-10-18 every line starts `HH:MM:SS.mmm` (wall clock, set by serve.py), the same format as the call times in `client.json` — line them up |
| `backend.err.log.txt`, `client.log.txt` | tails of the other two logs, when non-empty |
| `gen.log.txt` | the tail of the active world's `gen/gen.log` — world-gen runs in a child whose output never reaches backend.log, so a gen-time fault (a doctor skipped, a chronicle on its template) shows only here |
| `gen.forging.<world>.log.txt` | the tail of a world still being FORGED when F8 was pressed (it is not the active world yet, so `gen.log.txt` is the old one's) |
| `client.json` | the client's state, its last ~300 console lines and last ~60 fetches |
| `prompt_newest1.txt`, `prompt_newest2.txt` | the two newest dialogue prompts from `backend/prompt_ring/` |
| `llama_server_log.txt` | the last 256 KB of llama-server's own log (since 2026-10-31): per-task `prompt eval time` / `eval time`, slot launch/release — **read it for any slow or silent reply** (is the model reading the prompt, writing, or stuck?) |

## The pass

1. List `bugs/inbox/` oldest first. For each: read `report.md`, look at `screen.png`.
2. **Group before fixing.** Several reports often share one cause — cluster them by
   tier, endpoint, error text and log tag before touching code. Say the clusters to the user.
3. Evidence law (AGENTS.md): grep the report's `backend.log.txt` for the tag that SHOULD be
   there and is not, *before* forming a theory. The log is the session; an absent print is
   the strongest evidence.
4. Rank: Blocker → Broken → Annoyance, then by how many reports a cluster holds.
   **Request** is not a bug: an idea or design ask. Keep requests in their own list, answer
   them as design questions, and never let one jump the bug queue.
5. Propose the fix batch to the user (tiers per CLAUDE.md: reads to Flash, builds sized to
   the right model). Don't silently start a large fix.
6. When a report is FIXED (merged) or judged not-a-bug, move its folder to
   `bugs/done/` and append one line to `bugs/done/LOG.md`:
   `- <folder> — <fixed in <sha> | not a bug: reason | duplicate of <folder>>`.
   A report that is triaged but not resolved (a fix still to verify, a design ask parked,
   a deferred item) gets a `TRIAGE.md` note beside `report.md` saying what changed or what
   was decided, and its folder MOVES to `bugs/triaged/` (user, 2026-10-30) — so
   `bugs/inbox/` holds only reports nobody has looked at yet. Look in `bugs/triaged/` only
   when a new report may duplicate an old one.

Never delete a report. Never move one you have not resolved.
