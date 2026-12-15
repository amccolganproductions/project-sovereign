# Project Sovereign — agent law

A 1066 medieval life-sim. A living world of souls with kin, bonds, memory, faith and grudges;
the player is a lord inside it. Read this file fully before touching anything.

**These are laws, not style preferences. Every one of them is here because breaking it already
cost a day of debugging. Do not rediscover them.**

**Known gaps and deferred work live in [docs/OPEN_ITEMS.md](docs/OPEN_ITEMS.md).** Read it before
starting work in an area it names. Delete an item there when you close it, and add one when you
knowingly leave something undone. Older items are one-line `OI-<n>` index entries whose full text is in
`docs/OPEN_ITEMS_ARCHIVE.md`; record a closed item in `docs/OPEN_ITEMS_RESOLVED.md`.

---

## Stack and layout

| | |
|---|---|
| `backend/` | Python 3.13 + FastAPI, served by uvicorn on `127.0.0.1:8000` |
| `backend/db/` | Kuzu 0.11.3 graph DB — schema, engines, probes. Most game logic lives here |
| `backend/main.py` | API surface. Expect parallel sessions editing it; keep edits narrow |
| `game/` | TypeScript + Vite + Babylon.js client, Electron shell, Playwright specs |
| `game/src/` | `core/ net/ render/ sim/ tiers/ ui/ world/` |
| dialogue | a local llama.cpp server — the LLM that voices NPCs |

**The interpreter is `backend\.venv\Scripts\python.exe` in the main checkout.** Never `python`
off PATH — that is a different, wrong interpreter.

Commands:

```
cd game  && npm run typecheck     # tsc --noEmit. Vite NEVER typechecks — this is the only gate
cd game  && npm run see           # playwright, list reporter
backend\.venv\Scripts\python.exe backend\db\<name>_probe.py
```

---

## Kuzu law

1. **Correlated `EXISTS{}` is unreliable.** An `EXISTS{}` with no relationship pattern binding
   the outer variable returns *different answers on different worlds*. Do the set difference in
   Python instead.
2. **`*0..` variable-length paths and `ANY()` are unreliable.** Same treatment.
3. **`LOCATED_IN` does not nest. `CONTAINS` does.** A soul in a room in a keep in a fort is
   `LOCATED_IN` exactly one node; walk `CONTAINS` to go up or down. Walking `LOCATED_IN`
   expecting nesting finds nobody, silently.
4. **DDL auto-commits the transaction.** A `CREATE NODE TABLE` inside a txn ends that txn.
5. **`$on` is a reserved parameter name.** Use `$flag` or anything else.
6. **Close explicitly before reopening.** `conn.close()` / `db.close()`, then reopen.
7. **Opening a database read-write MUTATES it** — it replays and truncates the WAL. Probes must
   operate on a *copy* of the world, never the live one. The WAL *is* the save state: a world
   diagnosed by opening `world.kuzu` alone tells you something different from base+wal.
8. **The active world is locked while the game runs.** `world.kuzu` is unreadable then. Copy it
   first or stop the server.
9. **A never-booted world lacks the lazy schema.** Tables are created on first boot; a fresh
   world will not have them.
10. **NEVER INSERT A NODE WITH A STRING COLUMN NULL** (proven 2026-10-05; it damaged 9 of 11
   worlds). Kuzu 0.11.3 — the final Kuzu release, the project is archived — stores a STRING
   column as a dictionary plus a bit-packed index. Once every row of that column has been
   rewritten, ONE insert that leaves it NULL (omitted from the CREATE map, or a parameter whose
   value is None) makes the next checkpoint re-encode the index in place without re-packing it,
   and every existing row then reads ANOTHER row's string — silently, or as a native crash.
   So: every node CREATE writes every STRING column (`''` when there is nothing; `[]` for a
   STRING[]), never `$x` where x can be None; every new STRING column is added
   `... STRING DEFAULT ''`. An UPDATE to NULL is safe. `db/null_insert_probe.py` enforces this.
   A world that already has the damage is caught at boot by `db/damage_scan.py` (a crash, OR
   content invariants on LocationNode `footprint` / `visual_buildings` / `visual_roads` — the
   damage is mostly silent, so a world that scans without crashing is NOT thereby clean) and
   reported on `/api/health` as `world_damaged` / `world_damage`; `db/damage_scan_probe.py`
   manufactures the damage to prove it.
11. **Kuzu replays whatever `world.kuzu.wal` sits beside a database, without checking it belongs
   to that file** (proven 2026-10-05: A's WAL beside B was replayed onto B silently). Never leave
   a WAL next to a database file it did not come from: when replacing world.kuzu, remove the old
   WAL BEFORE the replace and place a new one only AFTER it (`world_manager._apply_restore`).
12. **In-process `auto_checkpoint` at 16 MiB WAL crashes open handles (`_kuzu+0x565f77`)** (proven
   2026-10-15). Kuzu 0.11.3 defaults to `auto_checkpoint=True` with `checkpoint_threshold=16777216`
   (16 MiB). When `world.kuzu.wal` crosses 16 MiB during a long run (~30–220 game days), Kuzu's
   in-process auto-checkpoint leaves open in-memory `RelTable`/`NodeTable` structures inconsistent
   and the next scan/delete crashes natively (`0xC0000005`). `backend/kuzu_stmt_cache.py`
   (`install()`) now defaults `kuzu.Database(..., auto_checkpoint=False)` and issues
   `CALL auto_checkpoint=false` per connection. `db.close()` still checkpoints and folds the WAL
   cleanly on close (and `worlds_api.reopen_active_world()` folds it at save / every 30 span days).
13. **Never store custom/mutable engine queues in `Structure.blob`.** `trade_engine` rewrites
   `Structure.blob` whole from its in-memory cache and silently clobbers foreign keys. Store
   cross-structure queues and persistent engine state in a dedicated `GameState.<col> STRING
   DEFAULT ''` column added via `ALTER TABLE` outside a transaction (see `station_jobs.py`).

## Query law

**Never write `LIMIT 1` without `ORDER BY`.** Kuzu returns insertion order, which is arbitrary
and differs per world. Two separate shipped bugs (a camera landing in the undercroft, and a
wrong keep spawn) were both this one mistake.

## LLM prompt law

Prompts to the dialogue model live throughout `backend/`. When you write or edit one:

1. **Never put an example line in a prompt.** Gemma-class models parrot quoted samples verbatim
   and every soul ends up saying the sample. Describe the *habit* — "speaks in short clipped
   sentences" — never demonstrate it.
2. **Prompt vocabulary parrots exactly like examples do.** A distinctive word used in the
   instructions ("handed") reappears in the output at absurd rates. Deleting the word alone does
   not fix it; vary what is dealt per subject instead.
3. Prose-level bans ("do not mention X") fail on this model class. Enforce mechanically in code
   after generation.
4. `json_object` responses need `thinking_budget_tokens: 0` plus `extract_json_block`.

## Python law

- `except: continue` around per-item enrichment silently drops every item when the body throws
  on a missing attribute. If you add a field read inside such a loop, verify the column exists.
- Falsy-zero traps: `if not x` where `x` may legitimately be `0` (money, counts, indices).
- Character ids have **two shapes**: `uuid4` only from world-gen; anyone hired or born in play is
  `ch_<crc32hex>`, which is *not* valid hex. Never assume parseability.

## UI scaling law

The player runs at 5120x2160 as well as 1920x1080. The UI scales by CSS `zoom` (`--ui-scale`,
`game/src/core/settings.ts`: `applyZoomTo`, `registerZoomedLayer`, `effectiveUiScale`), applied only
to `#ui`, `#menu` and registered layers. It has been missed repeatedly (the painters pop-up, the
bug-report box, the text Cut/Copy/Paste menu), so **every piece of UI work checks all four**:

1. **Where it mounts.** Mount under `#ui`/`#menu`. Anything appended to `document.body` (a portal,
   a menu, a veil, a tooltip root) must be passed to `registerZoomedLayer`, or it renders at 1x.
2. **Where it is placed.** Pointer and rect coordinates are screen px; inside a zoomed box divide
   by the zoom (`uiZoom.ts`: `zoomOf`, `placeAtPointer`). In-world labels projected from 3D
   follow the same rule.
3. **What it is sized in.** Chromium does not scale `vh`/`vw` inside a zoomed box, and
   `window.innerWidth`/`innerHeight` are unzoomed. Divide the scale back out, as `settings.ts`
   does.
4. **Look at it scaled.** Before calling UI work done, view it at a UI scale of 2 (or at
   5120x2160) as well as at 1.

## Windows / shell law

- The dev machine is Windows 11 with **PowerShell 5.1**. It has no `&&`, no ternary, no `??`.
- **PS 5.1 mangles quoting in `git commit -m`.** Use `git commit -F <file>`.
- PS mangles UTF-8 on output redirection — pass `-Encoding utf8` explicitly.
- Use `npm.cmd run typecheck` in PS 5.1 (`npm.ps1` hits ExecutionPolicy). From a worktree, run
  `game/node_modules/.bin/tsc.cmd --project <wt>/game/tsconfig.worktree.json` from PowerShell
  (not Git Bash) and delete `tsconfig.worktree.json` afterwards.
- Prefer `git bash` for POSIX-shaped commands.

## Git and worktree law

- Epics land on the **`worldtick-clock`** branch first. `master` moves only when explicitly asked.
- Worktrees live under `.claude/worktrees/<epic>`.
- **A worktree has no `.venv`, no `worlds/`, no `models/` and no `node_modules`.**
- **NEVER junction any of them into a worktree.** `git worktree remove` follows the junction and
  empties the REAL directory. It has happened twice — once to the venv, once to `node_modules`.
- **Remove worktrees with `python tools/wt_clean.py`** (dry run by default;
  `--apply --force --prune-branches` to act). It probes the five link sites BY NAME — a filtered
  recursive reparse-point scan is on record returning nothing on a worktree that had one —
  unlinks with `rmdir` rather than a recursive delete, and verifies the venv and `node_modules`
  survive after every single removal. Do not remove one by hand.
- To run backend code against worktree sources: invoke the **main checkout's** venv python with
  the working directory set to the worktree's `backend/`. The tooling below already does this for
  you by locating the main checkout itself — no link on disk is ever needed.

## Evidence law — READ THE LOGS FIRST

**`logs/backend.log` is a written record of the player's actual session. Read it BEFORE forming
any theory about a reported bug.** `Start Game.bat` redirects the backend's stdout there (and
stderr to `logs/backend.err.log`, the client to `logs/client.log`). It is not a summary — it holds
the referee's verdict, the dialogue model's raw JSON, every `[chat]`/`[post]`/`[lanes]` tag, the
`[boot]` phase timings and `[perf]` endpoint timings from the very run the player is describing.

This is not optional and it is not a last resort. On 2026-08-16 a chip that would not appear was
chased for a day through offline harnesses, three dispatched investigations and four wrong
theories. The log named the cause in five lines, and the decisive one was the ABSENCE of an
expected print. Grep for the tag that *should* be there and is not.

- `grep -E "^\[boot\]" logs/backend.log` — per-phase start-up cost, already broken down.
- `grep -E "\[perf\].*took" logs/backend.log` — endpoint timings, before you theorise about
  slowness.
- The dialogue model's whole response is dumped under `--- DEBUG: Dialogue Generator Combined
  Response ---`. If you are reasoning about what the model "probably" answered, stop: it is
  written down.
- The log survives the session. Ask for it, or read it, rather than asking the player to reproduce.

**The same rule for the model's own judgement.** Do not reason about what a referee or the
dialogue model returned — run it. A prompt constant (e.g. `reckoning._SYSTEM`, the `DLG_STATIC_*`
blocks) can be lifted out with `ast` and posted straight to `llama-server` on `:8080` (often still
up after the game exits) with no game boot at all; `backend/db/deed_live_smoke.py` drives a full
turn over HTTP. A guess about a model's output cost a whole wrong fix on the same day.

**Prose never changes the world (the deed overhaul, 2026-09-27).** The player's typed words and
`*asterisks*` are flavour; the per-turn attempt classifier (`classify_attempt`/`_CLASSIFY_SYS`) is
DELETED. Deeds, attempts, commands and offers come only from the player's chips
(`ChatRequest.tokens`) and the NPC's structured `acts` (json_schema grammar built by
`db/deed_menu.py`, the one source for both the prompt's id lists and the grammar enums). Do not add
a listener that infers a deed from wording; see `docs/deed_channel_contract.md`.

**Every deed kind and every hidden trait sits on the VIRTUE AXIS (esteem-flags, 2026-10-20).**
Esteem moves in play only through `db/virtues.py`: `DEED_VIRTUES` (deed kind -> the value poles
it SHOWS / BETRAYS, judged on its actor and partner) and `HIDDEN_VIRTUES` (hidden trait -> the
same), and `virtues.judge()` is the ONE door for an in-play esteem move. Adding a deed kind or a
hidden trait means adding its entry — `((), ())` only when it truly says nothing about
character — or `esteem_probe` fails. List only the obvious reading: the AXIS RULE mirrors it
(betraying Honest SHOWS Deceitful, so a soul who values cunning thinks better of a thief). A
witness judges by THEIR OWN values, never the game's: no hidden trait is left out for being
sensitive (user, 10-20), only for having no axis at all. Never write ESTEEM_OF directly from a
new lane: route it through `judge()` so the envy/admiration flags, their reversals, the
`rolled` latch and the day cap hold. Plan and decisions: `docs/esteem_flags_plan.md`.

---

## Testing law

- **Run the probe suite with one command, from anywhere:**
  `backend/.venv/Scripts/python.exe backend/db/run_probes.py --tier core` (or `--probe <names>`;
  the tiers are below). It finds the main checkout
  itself, hands every probe a pristine world copy, and fails only on NEW breakage — known
  failures live in `backend/db/probe_baseline.json` (regenerate with `--update-baseline`).
  Probes mutate a *copied* world, never the live one, and it refuses the active world while the
  game is listening on `:8000`. It runs jobs in parallel (`-j`, default 8 here), boots the
  testbed ONCE per engine revision so every probe sees the current schema (cached; `--raw-world`
  skips it), splits `war_probe` into shards, and leaves the SOAK tier out unless `--soak` is given:
  the 26-minute `lifecycle_probe`, `war_probe[5/5]` (the ~18-minute AI-war pacing decade) and
  `probe_finances` (a 3-year money catch-up by default since 2026-10-23, `SOVEREIGN_PROBE_YEARS` for longer; soak since 2026-10-22) and
  `span_probe` (~25 minutes under load; soak since 2026-10-27). Run
  `--soak` at the gate of an epic that touches war, finance, manpower or demography. A probe that
  prints `SKIP:` and checks nothing is reported SKIPPED, never green. It runs at most one of the
  probes that reach a live llama-server at a time (`LLM_PROBES`), holds new launches while free
  RAM is under 8 GB (`--min-free-ram`), and gives every child the game's Kuzu statement cache
  (`backend/db/probe_site/`), without which the war shards grew to 7-8 GB each.
- **`--changed` runs only the probes relevant to your branch**: those whose file changed, or whose
  source names a changed backend module (`git diff` from the merge-base with `worldtick-clock`,
  plus uncommitted and untracked files). It is the tool for a fix batch and for "did my edit break
  its own probes"; it cannot see a module reached only through another, so it is never a merge
  gate.
- **The tiers (user, 2026-10-27): `--tier core` before EVERY merge, and it must be green**
  (56 probes in `backend/db/probe_tiers.json`: money, food, death and succession, the parley,
  doors, saves; ~2 min at `-j 8`); **`--tier weekly`** once a week and at a big epic's gate;
  **`--tier soak`** (lifecycle, probe_finances, span_probe, war_probe[5/5]) overnight. Tiers
  combine; `--tier core weekly soak` is the whole suite. A probe must pass on ANY world, not just
  the testbed: find the cast by shape or mint the fixture on the copy.
- **Who runs a tier: the orchestrator, at the gate** — never mid-work or between phases. If you
  are an agent (builder, fixer, reviewer — any model), never run `--all`, `--tier` or `--soak`.
  Run only your own specific
  probe(s), the ones you wrote or touched, through the runner so they still get a pristine world copy:
  `backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe <name>_probe` (names
  space-separated; `--only '<glob>'` also works). Gemini runs no probes at all.
- **A probe that writes scratch must write it under `SOVEREIGN_PROBE_WORK_DIR`** when the
  runner sets it (the job's private dir) — never a fixed path beside the probe, which parallel
  jobs and concurrent sessions would share.
- **Clean up scratch afterwards** (user rule, 2026-11-03). A run removes all of its own scratch
  when it ends, failed probes' world copies included (`run_probes.py` does this; it also sweeps
  `sovereign_probe_run_*` over a day old in EVERY checkout). Keep a copy only with `--keep-temp`,
  and delete it yourself once you've inspected it. The same goes for anything you make by hand:
  copied worlds, sim outputs, scratch DBs, temp scripts. Delete them before you report, or put
  them in your job's tmp dir. On 11-03, kept copies had piled up to 324 GB across the worktrees
  and filled the disk mid-run.
- **Typecheck client work before declaring it done.** In the main checkout, `npm run typecheck`
  from `game/`; vite will happily build broken types. From a WORKTREE, which has no
  `node_modules`, run `python game/gen_worktree_tsconfig.py` and then the main checkout's
  `game/node_modules/.bin/tsc.cmd --project <wt>/game/tsconfig.worktree.json`.
- **Pulse-driven behaviour.** `navigator.webdriver` kills the client pulse loop
  (`InteriorTier.ts:7669`), so no Playwright spec reaches the world clock, the feet lanes or idle
  turns. The gate is client-only: offline probes and `backend/db/scenario_harness.py` (real
  uvicorn, real `/api/idle/pulse`, no browser) both reach the mechanics. They cannot judge feel
  or prose — that is still hand-tested, always.
- Playwright specs that hardcode `:8000` poke the **live game**. Honour `SOVEREIGN_TEST_BACKEND`.
- `SOVEREIGN_NO_LLM=1` for deterministic UI specs only. Real behaviour needs the LLM up — and
  note `main.py` builds `ai_client` unconditionally, so over HTTP the `ai_client is None` path
  that offline probes take is never reached; with llama down a scene turn returns
  FALLBACK_SPEECH, which `npc_scene` discards.

---

## Working agreement

You are dispatched one phase of a written plan at a time. Do exactly that phase — do not expand
scope, do not refactor adjacent code, do not "improve" things you were not asked about.

When a merge resolves a report in `bugs/inbox/`, move the folder to `bugs/done/` and append an
entry to `bugs/done/LOG.md` in the same merge (alongside closing matching `OI-*` entries in
`docs/OPEN_ITEMS.md` and `docs/OPEN_ITEMS_RESOLVED.md`).

End every response with a section titled exactly `## Summary of Changes` listing every file you
touched and what you changed in it, plus a `Blockers:` line (empty if none). That summary is
audited against `git status --short` and `git diff --stat`, so it must be truthful and complete.
If you could not finish, say so in `Blockers:` rather than claiming success.
