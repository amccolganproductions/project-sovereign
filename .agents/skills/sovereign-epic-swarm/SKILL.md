---
name: sovereign-epic-swarm
description: >-
  Use when designing, coordinating, reviewing, or merging multi-file epics or
  bug-fix batches in Project Sovereign using parallel worktrees/swarm builders.
  Covers design-first codebase checks, disjoint file ownership, worktree
  typecheck commands, high-frequency engine gotchas, adversarial diff review,
  and the worldtick-clock merge gate.
---

# Project Sovereign — Epic & Swarm Runbook

## 1. Design Before Building
- Check the live codebase BEFORE proposing mechanics or asking `/grill-me` questions:
  reuse existing engines (`station_jobs.py`, `room_items.py`, `wild_menu.py`,
  `sneak_state.py`, `crime_actions.py`, `conditions.py`, `deeds.py`, `virtues.py`)
  instead of building parallel subsystems.
- Lock a written spec artifact with explicit per-slice code line budgets and zero
  overlapping file ownership across parallel builders.

## 2. Disjoint Worktree Ownership & Gotchas
- Spawn builders with `workspace:"share"`. Never junction `.venv`, `worlds/`,
  `models/`, or `node_modules`.
- Require builders to check in on the board before editing any file outside their
  owned list.
- **Deed / Prompt Registry coupling:** Adding new deed kinds or `DYN_FIND_*` strings
  updates `deed_catalog.py`, `virtues.py`, `dialogue_dynamic_ext.py`, and pinned
  counts/registry checks in `esteem_probe.py`, `deed_reaction_probe.py`, and
  `prompt_lift_ext_probe.py`. Assign all of those to ONE disjoint builder.
- **Schema verification:** Never guess Kuzu columns or edge names (e.g. `Deed` has
  no `d.summary`; trust edge is `TRUST_OF`, not `TRUST`; verify every `STRING`
  column on `CREATE` to satisfy Kuzu Law #10 / `null_insert_probe`).
- **Station & room-item invariants:**
  1. Check `QUEUE_CAP` before mutating `ItemNode.blob` or stripping worn items.
  2. Cancel `in_station` jobs whenever an item is worn, moved, or destroyed.
  3. Key 3D room-item diff caches (`InteriorTier.ts` `syncRoomItems`) on BOTH
     `room.id` and `item_ids` so meshes never strand across room transitions.
  4. Never write mutable queues into `Structure.blob` (`trade_engine` clobbers it).
  5. Keep `morning_collect` / daily sweeps gated by hour-of-day and never auto-wash
     or erase the player's own stains/evidence.

## 3. Verification Commands (Windows PS 5.1)
- **Main checkout typecheck:** `cd game; npm.cmd run typecheck`
- **Worktree typecheck (from PowerShell, NOT Git Bash):**
  ```powershell
  backend\.venv\Scripts\python.exe <wt>\game\gen_worktree_tsconfig.py
  game\node_modules\.bin\tsc.cmd --project <wt>\game\tsconfig.worktree.json
  Remove-Item <wt>\game\tsconfig.worktree.json
  ```
- **Targeted probes (builders):**
  ```powershell
  backend\.venv\Scripts\python.exe backend\db\run_probes.py --probe <probe1> <probe2>
  ```
- **Git commits:** Always write a UTF-8 (no BOM) message file and run
  `git commit -F <msgfile>`, then delete the temp file.

## 4. Merge Gate to `worldtick-clock`
1. Merge builder branches into an integration worktree (or clean branch) and run
   **ONE adversarial diff review pass** focusing on silent bugs, oracle leaks,
   Kuzu laws, and UI scaling (`#ui`/`registerZoomedLayer`, `zoomOf`, `--vh`/`--vw`).
2. Fix all blockers and pin each blocker with a regression assertion in the epic's
   probe.
3. Run the merge gate and **read the full output** before merging:
   - `npm.cmd run typecheck` (exit 0)
   - Epic's targeted probes (100% PASS, 0 skipped)
   - `backend\.venv\Scripts\python.exe backend\db\run_probes.py --tier core -j 8`
     (100% GREEN; promote new epic probe to `backend/db/probe_tiers.json` `core`).
4. In the same merge: move resolved `bugs/inbox/<id>/` reports to `bugs/done/` +
   `bugs/done/LOG.md`, close matching `OI-*` entries in `docs/OPEN_ITEMS.md` &
   `docs/OPEN_ITEMS_RESOLVED.md`, and clean up scratch/worktrees.
