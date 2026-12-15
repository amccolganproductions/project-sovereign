# Walk-only movement — design (2026-10-07)

## The bug that started it
The lord bolted his solar (the room's only door; `GameState.door_state` entry `bolted`, by=player,
until=null — it survived quit + re-activate, verified on a world copy). He faded to black for an
hour; afterwards his page Beorhtric (word-bearer for the council) and others stood in the solar.

Cause: `tick_engine._castle_pass` ends with `locations[cid] = target` (tick_engine.py ~1035). Its
only door test is `door_locks.shut_in` on the room being LEFT. Nothing tests the room being
ENTERED. The valet shadow (`valet_engine.shadow_overrides` ~428) sends every attendant to
`lord_room`. Walking lanes (`idle_engine._advance_gotos/_advance_searches/_advance_follows` single
steps) DO honour the bolt via `_door_allows`; but a goto refused 3 times (`GOTO_STALL_MAX`) ends,
leaves `walking_cids()`, and the very next castle pass PLACES the soul through the bolt.

## User decisions (binding)
- Everyone in the building/castle the player is IN walks room to room through doors. Off-stage
  places (other castles, towns, the realm) keep abstract placement.
- Leaving 1-2 game minutes early is enough for the rota.
- The clock-stop freeze of ambient motion goes (separate phase, client only).
- Gemini does most of the building; Sonnet only for the hardest join.

## Facts the design rests on (verified)
- `_castle_pass` has three callers: the LIVE tick for the player's bubble fort
  (tick_engine.py ~1428, inside `_schedule_pass`), the boot company-reload (main.py ~10055), and
  `presence_seed.seed_structure_presence` (~128) when a structure is entered. Only the first is
  on-stage movement; the other two are legitimate SETTLES (the player has not seen the room yet).
- `world_clock.advance` runs `_schedule_pass` once per minute stride and the feet lanes
  (`idle_engine.pump`) under a shared `lanes_timeout_s` budget; out of budget = feet skipped, not
  teleported. A fade is an `advance(60)`, so walkers DO walk through a fade.
- The goto lane: `_begin_goto(conn, fort_id, cid, name, dest_room, dest_name, locations, now_min)`
  (idle_engine ~6942); refusals in `_goto_refusal` (~6906); one room per step; free souls step on a
  new minute OR a new pulse; at a refused door it stalls, after 3 stalls `_end_goto` with
  "goto:barred". In-memory only (`_notes`) — not persisted across reload.
- `_castle_pass` skips `walking_cids()` (and searchers/followers/leaders/posers/errand actors/
  spoken-for) — so an armed goto owns the soul's feet until it ends.

## Phase 0 — small client jobs (Gemini, parallel, independent)
0a. Freeze: `InteriorTier.ts:17003-17007` — `wispKit.setStir(walkMeter.moving || now < stirUntil ? 1 : 0)`
    becomes a constant `setStir(1)` (or the observer removed — WispKit defaults stir=1; check).
    Update `game/test/worldclock-probe.spec.ts:~178-198`, which asserts the freeze. Nothing else:
    driftBucket, refreshRoster suppression mid-dialogue, schedulePulse's webdriver gate all stay.
0b. Stairs menu: `InteriorTier.ts:16720-16731` labels via `storeyLabel(z)` (7073), list EVERY
    landing including the current floor (`stairLandings` filter at ~7520 drops it) with
    `disabled: true` for the current floor. Naming per the user's answer (Cellar/Basement).

## Phase 1 — the core (Sonnet): one door for "send this soul to that room"

### 1a. `door_locks.sealed_against(conn, cid, room_id, now_min, locations) -> bool`
True when there is NO door into `room_id` this soul could pass from outside: every CONNECTS_TO
neighbour `n` of room_id either has the door bolted from room_id's side
(`door_state.bolted_against(conn, n, room_id, now_min)`) or a lock `cid` cannot turn
(`_lock_refuses(conn, cid, n, room_id, now_min, locations)`). False when room_id is not a Room,
when `cid` already stands in room_id, or on any exception (fail OPEN, logged — like _door_allows;
the existing walk checks remain the real barrier). Pure read.
It answers ONLY wood and iron — never privacy or night-bar (those are permissions a walker
negotiates per door; a settle placement is the household's own rhythm, not a trespass).

### 1b. `idle_engine.send_to(conn, fort_id, cid, name, dest_room, dest_name, locations, now_min, *, why)`
The one door. Returns "walk" | "already" | "placed" | "held".
- `locations.get(cid) == dest_room` -> "already".
- ON-STAGE = `fort_id` is the player's live bubble fort AND the soul's current room is a Room
  inside that fort AND dest_room is a Room inside that fort -> arm `_begin_goto`. A refusal
  ("goto:unreachable", "goto:shut_in", errand busy) -> "held" (stays where they are). Tag the goto
  `purpose="rota"` (new, handled as the default arrival — no memory line; arrival of a rota move
  is not an event worth remembering) and store `why`.
- OFF-STAGE (or current/dest not a Room in this fort — the grounds node, outdoors, unplaced) ->
  place: `locations[cid] = dest_room`, UNLESS `sealed_against(...)` -> "held".
- BARRED COOLDOWN: when a rota goto ends "goto:barred", remember `{cid: (dest_room, until=now+30)}`
  (in-memory, next to `_notes`). `send_to` for the same dest before `until` -> "held" (the soul
  waits where the walk stopped — for the page that is the passage outside the solar door, which
  is exactly right). Without it the next pass re-arms the same walk every few minutes and the
  log fills with stalls.

### 1c. `_castle_pass(..., walk=False)`
- New keyword `walk`. ONLY the live tick call (tick_engine ~1428) passes `walk=True`. Boot
  (main ~10055) and presence_seed (~128) keep `walk=False` (settle).
- The final write (`if target and locations.get(cid) != target: locations[cid] = target`) becomes:
  - `walk=True`: `send_to(...)`; count `moved` only for "placed".
  - `walk=False` (settle): `locations[cid] = target` unless `door_locks.sealed_against(...)` —
    then the soul keeps their room if it is inside the fort, else falls to the same fallback
    ladder the overflow uses (bed_room if not sealed, else emptiest unsealed room). This is what
    keeps a reload or an entering seed from standing anyone behind the lord's bolt. (The existing
    `keep_out` boot mechanism stays as it is.)
- LEAVE EARLY: with `walk=True`, compute `castle_room_target` with the hour of
  `now_abs + LEAVE_EARLY_MIN` (2) instead of `hour`, so a soul sets off two minutes before the
  hour turns. Day rollover: use the date of that same minute.
- `placed` cap accounting: a soul armed to walk still counts toward the TARGET room's cap for the
  rest of this pass (as if placed) so two passes cannot overfill a room with walkers.

### 1d. valet shadow
Residents already flow through the castle pass (fixed by 1c). The VISITING attendant placed by
hand (`valet_engine.py ~450`) goes through `send_to`.

### 1e. What must NOT change
- The player is never moved by any of this (`exclude_player=True` in the roster is load-bearing).
- `shut_in` stays (a soul locked in keeps no rota).
- `walking_cids()` and every other `skip` set stay; the pass still leaves souls with any lane alone.
- Drama overrides: still TARGETS (the story wins the choice of room) but they too walk when
  `walk=True` — flagged for review (a beat may run before its participant arrives).
- Infants: `_goto_refusal` refuses infants -> "held". An infant must still reach the nursery:
  infants are carried by a mother/nurse elsewhere; on-stage infant rota moves PLACE (not walk)
  but still respect `sealed_against`. Explicit carve-out.
- Night beds: `night and target == bed_room` souls walk to bed like anyone else.

## Phase 2 — the other on-stage placement sites (Gemini, one file per brief, parallel)
Each `locations[cid] = X` / `set_npc_live` / `place_npc` that runs while the player is in the
building becomes `send_to` (walk) — or, where the move is ONE step through a door the player
just opened/allowed (door admission, wait-without-the-door), stays a placement and is documented
as a single legal step. From the census:
- valet_engine: introduce_valet ~633, stage_morning_valet ~801.
- idle_engine: `_stage_arrival` placements ~4594/4618/4656/4697 (the seeker has ALREADY walked
  to the player's room in `_advance_searches`; the found condition is co-location — verify each
  placement is co-located or one legal step, else route through send_to); follow far-leap ~6361
  (becomes stepwise); `_walk_to_desk` ~8519.
- main.py: chat_hail ~11869; parley dismiss ~22214; door admission ~23865 (one step — keep,
  document); `_move_parley_hook` ~9392 (the party moving WITH the player — keep: the player's own
  move already passed every door; document).
- parley_turn: chaperone summon ~786 (walk); valet wait-without ~3403 (one step — keep);
  leave_room ~3925 (walk; precedent SOLO_BARE_GO).
- send_out.py ~434; council_session.py ~837 fallback; post_engine ~816/856; affect.py ~199 (add
  the door check); venue_life ~834/855/968 (only when the player is at the venue).
- word.py ~782 / errand_engine ~844/931 seed an UNPLACED soul: keep as settle + sealed_against.

## Phase 3 — the player's cross-floor walk (client, Gemini, tight brief)
`walkToRoomAndEnter` crossFloor branch (InteriorTier.ts ~12473-12508) walks to the stairwell door,
then `placeLive` (~9755) snaps the figure to the DESTINATION room's arrival door. Change: after
the server move, switch floor and set the figure at the stair head on the new floor
(`arrivalDoor` of the stair room), then walk the remaining path on the visible floor to the
destination. Never await a walk on a hidden wisp (wisps.ts ~928 instant-arrive). Handle the
PgUp/PgDn peek case (player wisp disabled at click time).

## Tests
- New probe `walk_only_probe.py` (Sonnet writes it with Phase 1): (1) the lord bolts his solar;
  the castle pass with walk=True for several hours never puts anyone in the solar; the page ends
  in the passage outside; (2) remove the bolt -> the page walks in within a few passes;
  (3) settle (walk=False) at boot with the bolt thrown places nobody inside; (4) a rota change
  arms gotos and souls arrive within N minutes, never jumping more than one room per step;
  (5) a fade-length `world_clock.advance(60)` with the bolt thrown leaves the solar empty.
- Existing probes that call `_castle_pass` directly default to walk=False — unchanged behaviour.
- Full suite once, by the orchestrator, before merge.

## Open questions for the adversarial review
1. Movers missed by the census that run on-stage.
2. Souls stranded: a rota walk "held" forever (unreachable, sealed) — does anything re-home them?
3. Room caps with walkers in flight.
4. Drama beats firing before their walking participants arrive.
5. Performance: ~50-100 residents arming gotos on an hour change.
6. Anything that relies on the rota placing someone instantly (meals, council seat checks,
   justice, the valet's morning, word delivery) and will misbehave if they arrive minutes late.

## REVISIONS AFTER THE ADVERSARIAL REVIEW (binding — these override the sections above)

R1. ON-STAGE IS THE PLAYER'S STRUCTURE, not the fort. (User's own words: "the building or tier
    the player is actively on".) Verified on a live world: structures inside a fort connect only
    through the Fortification node (Keep's Great Hall -[:CONNECTS_TO]-> Fortification), never
    Room-to-Room, and `sneak_state._adjacent_rooms` only follows Room neighbours — so a
    cross-structure goto is "unreachable". Do NOT relax `_adjacent_rooms` (sneak/hearing use it).
    Define THRESHOLD ROOMS of a structure = its Rooms with a CONNECTS_TO edge to a non-Room node.
    `send_to` cases (src = soul's current room, dest = target):
      a. src and dest both Rooms in the player's structure -> goto (walk).
      b. src in the player's structure, dest elsewhere (another structure, the grounds/fort node,
         outdoors) -> goto to the nearest threshold room (fewest steps from src), purpose
         "leave_building" carrying the final dest; on arrival, PLACE at the final dest (sealed
         check). If src is itself a threshold room, place at once.
      c. src elsewhere, dest in the player's structure -> PLACE at the threshold room nearest to
         dest (sealed check on that room), then arm a goto to dest. If dest IS that threshold
         room, the placement is the arrival.
      d. neither in the player's structure -> PLACE (sealed check). Off-stage, as today.
    The player's structure = the Structure that CONTAINS the player's live room
    (`locations[player_id]`), computed once per pass.
R2. VALET INTRO / MORNING VALET STAY PLACEMENTS (valet_engine ~596-615 forbids a search/goto: the
    opening panel freezes time and a walking page deadlocks). Add only the sealed check: if the
    lord's room is sealed against the page, hold him outside (no placement).
R3. LANE BUDGET: `world_clock.advance` spends ONE deadline across all strides, and that deadline
    also burns the pump's own runtime, so after a stride or two every later stride gets 0s and
    the feet are skipped — a fade would freeze every walker. Fix: the budget counts only time
    spent WAITING for the pump lock (accumulate the wait per stride; a stride that got the lock
    pays nothing for its run time). Keep the 0.25 s total for waiting.
R4. CAP ACCOUNTING: in `_castle_pass`, a soul in `walking_cids()` counts toward its goto's DEST
    room in `placed`, not its current room (add `idle_engine.goto_dest_of(cid)`).
R5. DRAMA OVERRIDES STAY PLACEMENTS in Phase 1 (settle with the sealed check). Beats have no walking
    lead time and would resolve with participants mid-corridor. Recorded as an OPEN item.
R6. Phase-2 list gains the reviewer's missed movers: council_convene late snap (main ~14918),
    `_gate_welcome` (tick_engine ~332, a settle), presence_seed ~95/~215 (settles: sealed check),
    the TOWN schedule pass (tick_engine ~1679/1691 — the town house/tavern the player is in is
    on-stage exactly like a castle structure; same send_to), open_country landmark staff ~1203,
    gaol let_out (door_locks ~835: keep — the gaoler's key opens the cell; document).
R7. The reviewer's Phase-3 point is void: it read the floor-walk change already merged into this
    worktree. (Hand-test still checks the far leg is non-empty.)
