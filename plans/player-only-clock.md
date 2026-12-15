# The clock belongs to the player

**Branch:** `worktree-player-only-clock` (worktree `.claude/worktrees/player-only-clock`),
off `worldtick-clock` @ `748cb67`.

## The complaint

"Time progresses, sometimes lurching forward by 10 minutes in one go." We failed to find
the lurch last session. The owner's ruling: stop hunting it, and remove the possibility.

    Game time advances ONLY when the player moves or talks (or deliberately buys time:
    Wait, sleep). NOTHING in the background may ever move the clock. Everything else is
    free — the idle engine and errands keep happening while time stands still.

## What the investigation found

Three parallel `agy` plan-mode dispatches audited the clock. Findings:

**There is exactly ONE background clock writer in the whole backend.** Every other one of
the 24 live sites is a player gesture (feet, speech, a wait, a knock, a council vote, a
drama verb). The single violator:

    backend/main.py:10592, inside POST /api/idle/pulse
    world_clock.advance(conn, 1, reason="npc_afoot", ...)

It charges **one game minute per pulse** whenever `player_business_afoot()` is non-empty
(an errand actor, a courier bearing a letter, a page seeking the lord). The client pulses
every 6 s. **That is 10 game minutes per real minute of standing perfectly still** — the
reported lurch, exactly, arithmetic and all.

It is not a bug. It was bought deliberately (commit `7ec19bd`, "A page who took one step
and stood there for the rest of the afternoon") to fix the FETCH BUG and the LEAD
DEADLOCK, because every feet lane steps only when the game minute changes. Removing it
without replacing the metronome re-opens both.

**The replacement already exists.** `idle_engine._pulse_tick` (~line 179) is a monotone
counter bumped once per pump pass. `_can_step` (~line 2989) already lets FREE souls step
on either a new game minute or a new pulse tick. Only souls `is_on_player_business()`
calls billed are held to the game clock. So the metronome is built; the change is which
souls ride it.

## The design

### Who may still be held to the game minute

Not "everyone rides the pulse" — but the line is narrower than it first looks. The
adversarial review corrected the first draft here, and the code bears it out:

* **A LEADER walks AWAY from the player**, toward a destination (`_advance_leads` ~3873,
  `_first_step(my_room, L["dest"])`). Put her on the pulse and she takes a room every six
  seconds while the lord stands reading a dossier — she arrives alone, and worse, once she
  is more than one hop ahead the `L["waits"]` counter at ~3852 runs her out of patience and
  she abandons the lead outright. **Leaders stay on the game minute.** They lose nothing by
  it: while the lord is with her the lane deliberately does not step her at all (~3875 —
  the client walks the party and `_move_parley_hook` carries her across thresholds), so her
  lane is a safety net, not her legs.

* **A TAIL walks TOWARD the player** and stops dead on arrival (`_advance_follows` ~3661,
  `if t_room == my_room: continue`). It is structurally incapable of wandering off. Holding
  a tail to the game minute has the opposite failure: a follower separated by a door or a
  long stride is **stranded a room behind for as long as the lord stands still**, and today
  only an unrelated errand's `npc_afoot` minute rescues her. **Tails go free.**

So `billed` stops meaning "on the player's business" and comes to mean, precisely,
**"walks ahead of the player"** — leaders, and nobody else. Errand actors, couriers, valets
seeking the lord, summons targets following the page, and tails all move to the free branch
and walk on the pulse like the rest of the household.

### The pulse discharge (was: "the idle beat" — the review killed that draft)

The first draft proposed a `beat = now_abs + _pulse_tick["n"]` passed into the idle layer.
**The adversarial review killed it, correctly.** Two fatal objections:

1. A beat handed to `pump` escapes into Kuzu within a few frames. `_write_plan_note`
   (idle_engine:2318) writes `m.current_date` / `m.current_time` into a `MemoryNode`;
   `_write_act_memory` (2406) keys a memory id off `day.toordinal()` and `now_min % 1440`;
   `order_engine.mark_arrived` (443) persists `until = now_min + dwell` to `WorldState`;
   `post_engine` writes `delivered_min`; `drama_engine._pin_rumor` (1260) writes `since_min`
   into a `KNOWS_RUMOR` edge. All are reached from the lane-exit paths that `pump` calls
   with `now_min`. A beat would put fake future dates into the persistent graph.
2. Worse and subtler: `next_after` is written **in real game minutes by about twenty sites
   across five modules** (door_engine 207/319/720/793/817, npc_scene 496, travel_api 1050,
   errand_engine 641, and idle_engine's own). Compare those against a beat and every door,
   scene and travel cooldown is **instantly bypassed**, because the beat runs permanently
   ahead of the clock.

So: **no new unit, and not one writer changes.** Instead, every wedged gate is READ-side
only, and gains a second, independent way to lapse. `next_after` has exactly **three** read
sites, all inside `pump` (5415, 5454, 5504), which is what makes this cheap.

The rule, one pulse standing in for one minute — **exactly the rate the deleted `npc_afoot`
minute already bought**, so background pacing is unchanged and only the HUD stops lying:

    a deadline expressed in game minutes may ALSO discharge by the pulse metronome,
    and the bookkeeping for that lives only in the live-only dicts.

Two helpers in `idle_engine`, both storing their scratch in `_notes` / `_errands` (both
`{}` at module scope, both dying with the process — so a `_pulse_tick` that resets on
restart can never strand a stale stamp):

    def _cooling(note, now_min):     # for an ABSOLUTE deadline like next_after
    def _elapsed(d, now_min, min_key, tick_key):   # for "how long since", = max(minutes, pulses)

`_cooling` records, the first pulse it sees a deadline pending, the tick and minute it saw
it at; the deadline then also discharges once that many pulses have passed. `_elapsed`
returns the greater of minutes elapsed and pulses elapsed, so a companion `*_tick` is
stamped wherever the existing `*_min` is stamped — and every one of those stamps is already
inside idle_engine or errand_engine, never in Kuzu.

### The old idle beat (superseded — kept for the record)

Freeing the feet is not enough. With the clock frozen, everything the idle engine paces
in game minutes wedges — and the biggest is the per-soul turn cooldown
(`note["next_after"] = now_min + N`, checked at `pump` ~5504). Once every soul is on
cooldown the entire league falls silent and never speaks again until the player walks.
Same for the sighting sweep, and for every give-up timer (a search that never abandons, an
errand that never lapses, a summons whose silence is never taken for refusal).

So the idle layer gets its own monotone counter:

    beat = drama_engine.now_abs(conn) + idle_engine._pulse_tick["n"]

One minute of game time OR one pulse, whichever happens, moves it by one. At ~6 s per
pulse this **reproduces today's background pacing exactly** — `npc_afoot` was already
handing the background one minute per pulse. The only thing that changes is that the
player can no longer see it on the HUD.

**THE INVARIANT, and the whole safety of this:** a beat may be stored ONLY in
`idle_engine._notes` and `errand_engine._errands`, both of which are live-only in-memory
dicts (`_notes = {}` at idle_engine:105; `_errands = {}  # live-only` at
errand_engine:36). A beat must NEVER be written to Kuzu, never be compared against a raw
`now_abs`, and never be used in day arithmetic (`now_min // 1440` at pump ~5096 derives
the day for the star sweep and MUST keep the real clock, or a fake day rolls over every
1440 pulses). Because both dicts die with the process, a `_pulse_tick` that resets on
restart can never leave a stale future stamp behind.

### What is deliberately NOT changed

These are already frozen today whenever the player stands still and no errand is running,
which is the common case. Freezing them is what "time is paused" MEANS. Leave them:

* `npc_scene.due()` — a two-hander the lord is standing in front of holds its tongue until
  he spends a minute. That is a designed, player-facing mechanic with a Listen button on
  it (`POST /api/scene/listen`, 1 minute). Driving it from the beat would make the Listen
  button pointless. **Keep it on the real clock.**
* Council windows, temp traits, romance dates, war and death news maturation, door grants
  and door-state expiry, drama beat/rumour/scandal progression, mood holds, post rounds,
  valet duty hours and meal reminders. All ride the schedule pass, which runs only when
  the clock does. Unchanged by this work.
* Every player-gesture clock charge stays exactly as it is: walking, travel, a spoken
  parley turn, Wait, sleep, knock (1), listen (1), join (1), a drama verb (2), a council
  division (5), a decree (2), a deed, a war-field act (2), the page's answer at the door
  (1 — that one fires on the player's own speech).

## Phases

### Phase 1 — the lurch dies

1. `backend/main.py` ~10549-10596: delete the `npc_afoot` advance and the block of
   commentary arguing for it. Replace with a short comment recording the new law, what the
   minute used to buy, and the arithmetic that killed it (1 min/pulse = 10 game min per
   real min). Keep `events` behaviour otherwise identical.
2. `backend/db/idle_engine.py`: at the four `_can_step` call sites (~3411, ~3665, ~3868,
   ~4015) stop passing `is_on_player_business(cid)` and pass a new, narrower
   `is_carried_by_player(cid)` — true only for `player_leaders() | player_tails()`.
   `_can_step` itself is unchanged.
3. Retire `player_business_afoot()` (its only caller was the deleted block) and
   `is_on_player_business()` (its only callers were the four above). Delete both rather
   than leave dead code, and say in the commit why they went.
4. `backend/world_clock.py` module docstring: restate the law — the background may never
   move the clock — and name `_pulse_tick` as what carries the background instead.

### Phase 2 — the pulse discharge

**Phase 1 MUST NOT SHIP WITHOUT THIS.** The review's verdict, and it is right: with
`npc_afoot` gone and the cooldown gate untouched, every soul on the roster stamps
`next_after = now_min + N` on its first turn, the clock never moves while the lord stands
still, and **the whole castle is catatonic within half a minute** and stays that way until
he walks. Phase 1 alone is not a shippable state.

Add the two read-side helpers described above, then apply them:

| site | gate today | what it becomes |
|---|---|---|
| `idle_engine.pump` ~5504, and the post ~5415 / courtship ~5454 filters | `note["next_after"] > now_min` | `_cooling(note, now_min)` |
| `idle_engine.pump` ~5529 `active_order` | `until > now_min` (value comes from Kuzu — DO NOT fake it) | same discharge, read-side only |
| `idle_engine.pump` ~5105 sighting sweep | `now_min > _last_sight_sweep["min"]` | pulse companion in the same dict |
| `_advance_searches` ~3407, ~3491 | `elapsed >= SEEK_MAX_MIN` | `_elapsed(...)` |
| `_advance_follows` ~3639 | `elapsed >= f["max_min"]` | `_elapsed(...)` |
| `_advance_gotos` ~4007 | `elapsed > GOTO_MAX_WALK_MIN` | `_elapsed(...)` |
| `_execute` ~4638 `no_seek_lord_until`, ~4568 `stranger_talk_min` | `now_min - stamp < GAP` | `_elapsed(...)` |
| `errand_engine.on_pump` ~280, ~285 | `DONE_KEEP_MIN`, `ERRAND_DEADLINE_MIN` | `_elapsed(...)` |
| `errand_engine._step_summon` ~432, ~440 | `SUMMON_TIMEOUT_MIN` | `_elapsed(...)` |
| `door_engine` ~363, ~407, ~543 | `now_min - asked_min > DOOR_ASK_TIMEOUT_MIN` | `_elapsed(...)` — **a permanent wedge**: ignore a knock and the seeker stands there forever while `page_busy()` stays True, blocking that page from every future errand and valet duty |

Wherever a companion `*_tick` is needed beside an existing `*_min` stamp, add it at the
same line. Every such stamp is already inside `idle_engine` / `errand_engine` / `door_engine`
live-only dicts. **No stamp that reaches Kuzu changes, and no writer of `next_after`
changes.**

`errand_engine._instant_first_step` (~207) back-dates `last_step_min` but not
`last_step_tick`; back-date both, as `depart_after_parley` (~4109) already does.

Leave `reply_due_minute` (pump ~5407) on the real clock — it comes off a Kuzu letter row.

### Phase 3 — the room should not look dead

`game/src/tiers/InteriorTier.ts` ~7603: `wispKit.setStir(walkMeter.moving ||
performance.now() < stirUntil ? 1 : 0)`. `stirUntil` is only ever pushed by
`sovereign:time`. With the clock frozen most of the session the room damps to
`IDLE_FLOOR = 0.06` and looks embalmed even while souls walk through it. The pulse already
reports movement — `refresh` is `arrival_flag || pop_moved_flag() || scene_spoke ||
pose_moved` (main.py ~10688) and the client already calls `refreshRoster` on it. Push
`stirUntil` on that same signal so the room breathes while the household moves.

### Phase 4 — probes

`world_clock_probe`, `errand_probe`, `follow_probe`, `move_probe`, `order_probe`,
`valet_probe` assert the old metronome in places. Update assertions to the new law; pin
the LAW ("the lane was offered a step"), not the weather (how many steps a given world
took). **Pulse-driven behaviour cannot be Playwright-tested** — `navigator.webdriver`
disables the client pulse loop (`InteriorTier.ts` ~7669, `schedulePulse` returns early),
so Phases 1-3 are verified by probe + the owner's hand-testing, never by a spec.
