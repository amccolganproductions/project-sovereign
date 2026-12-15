# The arrival polish — the stall, the lurch, the courier and the led walk

Evidence for every item below comes from `logs/backend.log`, the backend's stdout from the
player's own session. Read it before touching anything.

## The finding that ties three symptoms together

```
DEBUG COMBINED CONTENT FOR Somerled Marsh: '{ "goals": [...], "secret": ..., 18 edge_memories }'
[courier] Seeded knowledge for courier be72b890-...: 52 of their household, 340 realm rulers known.
[accost] be72b890-... enriched - fit to speak
[perf] /api/pose took 17434ms
[STARF] Advanced time by 1m. New DateTime: 1066-01-01 14:36
[STARF] Advanced time by 1m. New DateTime: 1066-01-01 14:37
[STARF] Advanced time by 1m. New DateTime: 1066-01-01 14:38
```

A full character-sheet LLM generation ran **inside `POST /api/pose`** and blocked it for 17.4
seconds. `/api/pose` is what registers the player's movement and banks walked minutes, so:

- the world does not notice the player has moved (reported for weeks as "the game does not
  recognise me being in the solar"),
- and when it finally returns, the banked minutes are billed at once — the lurch.

Every other `[perf]` line in that session is under 711ms. This is the one.

---

## Phase 1 — no LLM call on a movement path

**`backend/db/idle_engine.py`, `_stage_arrival` (~2592): the `_accost_enrich` call is synchronous.**
An accosting soul is enriched before they may speak, on whatever request happened to trigger the
staging. Remove it from the request path.

The soul must still be fit to speak by the time the player answers. Two lanes already exist and
one of them must be used rather than inventing a third:

- `parley_turn.py` (~242-253) already materialises a thin soul on demand when a parley opens;
- the `[BACKGROUND]` thread pattern used for subjective scene summarisation.

Prefer letting the beat stage THIN and enriching in the background, so the approach is instant
and the sheet is ready by the time words are exchanged. If the parley path already guarantees
materialisation, the background call is belt and braces, not a second mechanism.

**Checklist:** no `[accost] ... enriched` line can appear between a `POST /api/pose` and its
`[perf]` line; `[perf] /api/pose` stays in the low hundreds of ms.

## Phase 2 — the letter arrives with the courier, not before him

**`backend/db/post_engine.py` (~662-695).** When the delivery target is the player it currently:

1. `locations[runner] = room` — teleports the courier into the player's room;
2. `_deliver_hand(...)` — pushes "A courier finds you - a sealed letter is pressed into your
   hand" immediately;
3. `_begin_search(...)` — and only then sends him looking for the lord.

The letter is in the player's hand before the courier has walked a step, which is why the player
only ever sees the card and never meets anybody.

Correct order:

1. no teleport — the runner starts from where he stands;
2. the letter goes **in transit**, carried by the runner (`_give_item` / `set_state(...,
   "in_transit", courier_cid=runner)`);
3. `_begin_search` as now, plus the established instant-first-step so he sets off without waiting
   for a clock tick (`errand_engine._instant_first_step` is the precedent);
4. `_deliver_hand` fires when the arrival beat opens the parley — the moment he is actually
   standing in front of the lord.

Also: do not relocate the runner back to the post nook while his search or approach beat is still
live (the known defect that leaves the client with no live body to walk up to).

**Checklist:** the player sees the courier arrive and the card lands on the handover, not before.
A courier who cannot reach the player must still eventually deliver — say in `Blockers:` how that
is preserved.

## Phase 3 — the clock runs at ten times speed while anyone is afoot

`idle_pulse` advances one game minute per pulse when `active_actor_cids() | souls_afoot()` is
non-empty. The client pulses every 6s, so **one real minute becomes ten game minutes** whenever
any soul in the keep is on a feet lane — with the player standing still. Visible in the log at
lines 378-397: 14:52, 14:53, 14:54, 14:55 with nothing but pulses between them.

Advance from **real elapsed time**, not per pulse: keep a monotonic stamp of the last
afoot-advance and bill a minute only when 60 real seconds have passed. NPC lane stepping stays on
every pulse — only the clock changes.

**Checklist:** with the player standing still and an NPC walking, one game minute passes per real
minute, not ten. The lanes still step every pulse.

**DO NOT TOUCH** the threshold-minute floor in `move_engine`
(`max(0 if _led else 1, min(world_clock.MINUTES_PER_CROSSING_CAP, carried))`). Its comment
records "walking the keep, the single commonest thing a player does, stopped the world".
`MINUTES_PER_CROSSING_CAP` and `WALK_MINUTES_CAP` stay as they are.

## Phase 4 — the led walk (client)

`game/src/tiers/InteriorTier.ts`. Player report: "I'm getting to doors before him sometimes. We
are waiting for each other, going back the way we came, the routing isn't elegant. And the
cinematic camera is still on during the journey."

1. **The camera.** A led walk must own the camera. Find where `cinematicHold` is set and cleared
   and make a live `followMode.target` release it for the duration of the journey, restoring
   whatever it was on arrival. The existing guard `if (rig.cinematicHold && !followMode.target)
   return;` is the trailing camera declining to fight it — that is not enough on its own.
2. **`steerLeader` must aim at the ROUTE's next door**, never fall back to the current room's own
   doorway when the next door is missing or cross-floor. Falling back to where he already stands
   is what walks the pair back the way they came.
3. **Do not backtrack on `adjacent_presence`.** When `followMode.target.dest` is set, the leader's
   momentary appearance in an adjacent room must not re-point the player at it; walk forward
   along the room path toward the destination.
4. **Pace on the leader's real progress**, not a fixed clamped delay, so the player cannot arrive
   at a door first.

**Checklist:** the guide reaches each doorway first; no leg retraces a room already crossed; the
trailing camera holds the whole journey.

---

## Verification (mine, not the implementer's)

- `cd game && npm run typecheck` in the **main checkout**.
- Probes from the main checkout venv after merge: `errand` (baseline 81/85 — four documented
  `reminder` failures), `intent` 141, `follow` 52, `door` 24, `valet` 84/90, `council` 174/175.
  Baselines are per-world; control with `git stash` before blaming a change.
- Live playtest by the player. `navigator.webdriver` disables the idle pulse, so no Playwright
  spec can exercise any of Phase 3 or 4.
