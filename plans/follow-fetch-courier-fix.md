# Follow, fetch and courier — the arrival epic

## Context

Three player-reported failures, investigated 2026-08-15. They are **not** one root cause, but
two of them share a theme: an arrival is staged and then something invalidates the actor's
position or the player's attention before it can land.

**A. Follow deadlocks.** In a parley the page offers to lead the player to the council hall; the
player accepts. The page walks to the doorway and both stand there forever.

The lead lane is armed correctly — `_begin_lead` (`backend/db/idle_engine.py:3524`) stores the
real destination. But `_advance_leads` will not step again until `now_min > L["last_step_min"]`
(`idle_engine.py:3586`), and the world clock only advances off the player's own foot distance:
`WalkMeter` flushes to `POST /api/pose` and `world_clock.minutes_for_distance` bills **1 minute
per 5 metres** (`backend/player_api.py:3577`). The player walks ~2m to the doorway, banks zero
minutes, and stops because the page has stopped. No metres → no clock → the page cannot take its
next room step → nothing to follow. **A deadlock, not a navigation bug.** This is why the
previous fix (a `ReferenceError` in `steerLeader`) changed nothing.

**B. Fetch returns alone and reports nothing.** `_start_return` (`backend/db/errand_engine.py:320`)
sends the page home on the **search** lane, which has no wait logic, while the fetched target
trails on the **follow** lane. `_advance_searches` runs before `_advance_follows` in `pump()`, so
the page steps first; the moment that opens a 2-hop gap, `_lose_trail` (`idle_engine.py:3483`)
silently drops the target's follow note. Separately, the arrival beat opens a parley containing
only the player and the page, so the target — if they arrive at all — stands mute in a corner.

The lead lane already solves this properly: at `idle_engine.py:3646-3662` a leader whose
follower is >1 hop behind increments `waits` and **does not step**, up to `LEAD_WAIT_MAX`, then
degrades into a `goto`. The return leg simply never used it.

**C. Courier never hands the letter over.** Two independent defects, both real:
1. `post_engine.py:729-730` relocates the runner back to the post nook in the same tick that
   staged the arrival beat, so `liveByCid.get(npc_id)` is undefined client-side and
   `walkUpToPlayer` aborts. Breaks even when the player is standing still.
2. **Cancel-on-move.** While the player walks, an NPC who intercepts them is neither a `_tail`
   nor a `_leader`, so `_move_parley_hook` (`backend/main.py:6339`) drops them as `_left` and
   resets the world to `solo`; `onEntered` (`InteriorTier.ts:5775`) then closes the window with
   "(You part ways mid-word)". Aggravated by `walkToRoomAndEnter` continuing to fire its
   remaining legs after a parley opens, and by `scene_in_room` (`main.py:12507`) finding no beat
   once `player_room` has changed.

### Design decisions taken

- **Follow becomes parley-led only.** The right-click "Follow them" entry point is removed. With
  time advancing only on player movement, following a stationary NPC was never going to work.
- **Break the deadlock by advancing the clock while a lead is live**, reusing the pattern the
  errand fix already established in `/api/idle/pulse`.
- **Make the fetcher wait**, rather than exempting the target from `_lose_trail`. The drop rule
  exists on purpose (no psychic tracking through doors) and stays.

---

## Phase 1 — Follow: break the deadlock

1. **`backend/main.py`, `idle_pulse`**: it already advances the clock while an errand is active,
   gated on `_ee_pulse.active_actor_cids()`. Extend the same gate to cover souls with a live
   `lead` note so a lead in progress keeps time moving. Reuse the existing helper rather than
   adding a parallel mechanism; if no equivalent accessor exists for leads, add one beside
   `active_actor_cids()` in the same style.
2. **`game/src/tiers/InteriorTier.ts:6762-6770`**: remove the right-click "Follow them" menu item.
   `followMode.start` keeps its two parley entry points (`parley.ts` `offerLead`, and the
   `lead_offer` chip at `InteriorTier.ts:5488`).
3. **`InteriorTier.ts:7400`** — verify before changing: `refreshRoster` is gated on
   `!ctx.ui.dialogue.isOpen`. A lead begins *from* an open parley, so if the window is still open
   the client may never observe the page changing room, and `followAfterRoster` never fires. If
   confirmed, allow roster refresh while a follow is live.
4. **Leave `steerLeader` alone for now.** Walking the leader to the current room's doorway is
   correct behaviour for leaving a room; the investigation's claim that it "fights" the server is
   only evidenced by it ignoring `t.dest`. Fix the clock first and re-test. If the page still
   stalls, revisit — do not pre-emptively rewrite it.

**Checklist:** clock advances while a lead is live; right-click follow gone; parley-led follow
walks the player room-to-room to the named destination.

## Phase 2 — Fetch: bring them home and say so

1. **`backend/db/errand_engine.py`, return leg**: gate the page's homeward step on the fetched
   target being within 1 hop. Reuse the lead lane's rule and `LEAD_WAIT_MAX`
   (`idle_engine.py:3646-3662`) rather than inventing a second wait constant. The page waits at
   the door for the target, then they cross together.
2. **The arrival parley must include the target.** Where the page's `approach_beat` is consumed
   (`backend/main.py:12560`), `active_parley_members` is `{player, page}`. Add the fetched target
   when the errand's outcome was `accepted` and they are co-located, so the report happens and
   the target is a participant rather than scenery.
3. Do **not** change `_lose_trail` or the ordering of `_advance_searches`/`_advance_follows`.

**Checklist:** page and target arrive together; the page reports success in a parley the target
is part of.

## Phase 3 — Courier and cancel-on-move

1. **`game/src/tiers/InteriorTier.ts:5448`, `handleEntryEvent`**: call `stopWalking()` the moment
   an entry event arrives, before dispatching on `ev.kind`. This bumps `walkEpoch` via
   `claimWalk()`, so `walkIsCurrent(token)` fails in `walkToRoomAndEnter`'s leg loop
   (`InteriorTier.ts:5867`) and every remaining leg is abandoned; `endRoute({inPlace:true})`
   freezes the mesh. **Exclusions:** `spotlightMode` (already guarded at 5449), overland journeys
   on `RoadTier`, and `handleCaughtSneaking` (5457) which owns its own choreography.
2. **`backend/db/post_engine.py:729-730`**: do not relocate the runner to the nook in the same
   tick as a hand delivery staged for the player. Let them stand in the player's room until the
   handover parley resolves, then return to the nook.

**Checklist:** an NPC who intercepts the walking player stops them and opens a parley; a courier
walks up and hands the letter over.

---

## Verification

- `cd game && npm run typecheck` — vite never typechecks.
- `backend/db/errand_probe.py` and `backend/db/follow_probe.py` via the **main checkout's**
  `backend\.venv\Scripts\python.exe`, cwd set to the worktree's `backend/`.
- Live-smoke in the main checkout, LLM included: start a world, take the page's offer to lead to
  the council hall and confirm arrival; order a fetch and confirm both return and the report
  fires; trigger a courier delivery while walking and confirm the stride halts and the parley
  opens.
- `/code-review` over the accumulated diff before merging to `worldtick-clock`.
