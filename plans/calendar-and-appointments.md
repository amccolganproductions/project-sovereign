# Calendar, the day's order, and appointments — DRAFT PLAN

**Status: DESIGN, 2026-10-11. Venue + letter decisions made by the user; build NOT yet
approved; nothing built.** Branch `worktree-calendar` off `worldtick-clock` 8de7293.
Investigation: five Gemini reads (client HUD, household day, date-keyed sources, NPC
commitments, page/desk/trip doors), load-bearing claims spot-checked. Gemini adversarial review
folded in (3 blockers, 3 major, 2 minor — every blocker verified in code: `give_order` has no
`not_before`; the approach beat is one-on-one; `summons_react`'s `else` routes to the errand
engine). Sections marked "(review)" changed because of it.

## What the user asked for (2026-10-11)

1. A **calendar** the player opens by **clicking the date** in the HUD: upcoming events and what
   is already on the schedule.
2. A **day schedule**: meal times, council sittings, services, "meetings, etc."
3. **Appointments** with people: **more than one invitee**, the player **picks the venue and the
   time**. Made **through the page or at an in-game desk**; the invite mechanics **like inviting
   people on a trip**.
4. Builders: **UI by an Opus 5.5 agent**; the rest Gemini or Sonnet.

OPEN_ITEMS this closes or touches: **"A calendar the player can read"** (2026-10-04) — closed by
P1+P2, with its source list corrected (below). Touches, does NOT close: "Moots on the schedule"
(the calendar SHOWS moot days; souls still do not travel to them), the worship schedule epic
(the day view shows the office; nobody but the chaplain attends — `schedule_model.py:984`
TODO), the ad-hoc council sitting with no EventNode (council loose ends, item 2).

## What exists (verified)

- **The HUD clock** is `HUDBar` `.hud-clock` (`span.clock-date`, `span.clock-time`,
  `HUDBar.ts:719`), `pointer-events: none` (`theme.css:7413`). Fed only by STRINGS in two shapes:
  `/api/player/hud` + `/api/room` send `'2 Jan, 1066'` / `'08:00 AM'`; `/api/tick` sends
  `'1066-01-02'` / `'15:10'`. `timeBus.canonicalDateKey` normalises. No client month names,
  weekdays or long dates exist. No agenda/upcoming UI exists; obligations are piecemeal
  (`HUDBar.checkMootMorning` gloss, the council-join prompt, the errands strip `.hud-errands`).
- **Panels**: HUD panels (`HUDBar.toggle`, `.hud-panel`), the F1 Controls sheet (a veil,
  `folio.css` `.cm-keys-*`), the dossier veil. None pauses the clock. Escape order is fixed
  (`HUDBar.ts:759`, `ControlsSheet.ts:188`): a new sheet must take its place in it.
- **The world calendar**: `GameState.current_date` DATE + `current_time` minute; day index =
  `date.toordinal()`; weekday = `date.weekday()` (0 = Monday); proleptic Gregorian from 1066.
  `world_clock.sun_times / rising / bedtime` move with the season (rising 05:00–07:00, bedtime
  20:00–22:00).
- **Date-keyed sources** (all pure arithmetic unless noted):
  `religion_calendar.feasts_on / feasts_for / next_feast / service_slot`;
  `finance_model.quarter_day_of` (also the shire: `justice_model.is_shire_day`),
  `finance_model.is_account_day` (1st), `GELD_AUTO_DAYS`;
  `council_session.COUNCIL_DAYS (0,2)` 09:00 for 120 min, `MOOT_DAYS (4,)`;
  `church_court.is_church_day` (Sunday); `schedule_model._is_market_day(settlement, date)`;
  per-soul DB reads: kin birthdays (`main._KIN_BDAY_QUERIES`), `war_engine.summons_state`,
  wergild (`WERGILD_ANSWER_D` 14 on the CaseNode), `Character.gaoled_until_day`,
  `pregnant_due`, `GameState.journeys`, truces `until_day`.
  **`justice_model.is_hundred_day` IS GONE** (C&P; `probe_justice.py:110` asserts it) —
  OPEN_ITEMS's list is stale there.
- **Future recurring events are NOT in the DB.** `drama_engine.ensure_seeded` mints only up to
  today; council/moot/shire EventNodes appear on their day. The calendar's future is computed
  from the rules, never queried. Today's minted nodes (state scheduled/resolved) refine today.
- **The household day**: meals FIXED (`CASTLE_MEAL_HOURS {10, 17}`, second sitting
  `{11, 18}`, `needs.MEAL_HOURS`); ruler/family hours (`schedule_model.family_hour`); the castle
  rota `castle_activity(role_key, cid, day_key, hour)` is pure. `castle_time_activity`
  (`main.py:5241`) is the ONE oracle for indoor duties. No endpoint returns "the day" as a list.
- **Commitments that move a soul**: `order_engine.give_order(.., 'goto', room, minutes,
  now_min)` is the HOLD (in `GameState.orders_state`; one order per soul, latest wins; expires
  `minutes` after it is GIVEN; no `not_before` parameter), and `idle_engine.send_to` /
  `_begin_goto` are the LEGS — the ONE door for movement. The council's `summon`
  (`council_session.py:653`) issues both halves 30 min before a sitting. The approach beat
  (`_stage_arrival`) opens a ONE-ON-ONE parley; a gathering opens like the council
  (`/api/room` field + seeding the parley); `_admit_to_parley` is the one door in.
- **The trip invite** (`travel_api.invite_riders`): bound servants and guards obey with no model
  call; companions get an idle summons note `kind: 'ride'`; the summons lane decides by model
  (`_decide_summons_llm`, `IDLE_SUMMONS_STATIC`) or keyed die (`summons_answer`:
  `60 + opinion//3 + trust//4 + fear//2`); a yes walks to the muster, a no sends a RUNNER who
  carries the word back in hops (`_hops_to_muster`); at departure `_resolve_ride_answers`
  force-settles the undecided by the die; `_drop_missing` cuts the absent. State per invitee lives
  in `GameState.pending_trip` JSON.
- **The doors**: the page = DialoguePanel Orders tab → `PagePicker` → `/api/errand/{fetch,word}`
  (one target, in-memory `_errands`); desks = `InteriorTier.ts:17256` (map table: Plan a journey,
  Write a letter) and `:17281` (writing desk / escritoire / lectern: Write a letter), each
  `actAt(st, …)` first; letters = `LetterPanel.openCompose` → `/api/letters/send` →
  `post_engine.create_letter`, replies by post (`_remote_replies`, `_llm_reply`).
- **Pickers**: multi-select companions (`RoutePlannerPanel.renderCompanions`), circles
  (`PagePicker` → `api.playerCircle('court'|'known')`), keep rooms (`folioHere.places`),
  hour presets (`RestPopup.presets`). No date picker anywhere.

## Design

### A. The calendar read (backend, one module, one endpoint family)

`backend/db/calendar_view.py` — **pure gathering, no writes, no new store.**

- `GET /api/calendar?from=<iso>&days=<n≤62>` →
  `{today: {iso, weekday, minute, long: "Monday, the 2nd of January, 1066"}, days: [{iso, weekday,
  entries: [Entry]}]}`
- `GET /api/calendar/day?date=<iso>` → `{iso, sun: {rising, bedtime, sunrise, sunset}, rows:
  [Row]}` — the day's order at the lord's seat (or where he is lodged).
- `Entry = {kind, title, minute?, until?, place?, place_id?, who?: [{cid, name, answer?}],
  ref?: id, mine: bool}`. `kind` ∈ feast, quarter_day, shire, moot, council, church_court,
  account_day, market, birthday, deadline, journey, appointment, service.
- **Fog of war** (the user's world is fog-of-war everywhere): feasts of the lord's OPEN faith and
  the county faith only (never a secret faith — `special_day_line` already excludes it);
  birthdays of souls in a relationship WITH THE PLAYER (the `_KIN_BDAY_QUERIES` shapes, centred
  on the lord, living only); moot/shire/church days are public; docket details only where
  `shire_session.player_stake` / the lord's own moot; war summons only via `summons_state`;
  journeys only via `rider_fog`. **Per-soul deadlines are the lord's own or his household's
  only** (review): `pregnant_due` only for the lord's wife or the lord herself, and only once
  the pregnancy is known (the dossier's own gate — never a secret or a lover's); wergild only on
  cases where the lord is accused, accuser or sits in judgement; `gaoled_until_day` only for the
  lord and his kin; truces only where the lord's realm is a party; the geld only for his seat.
- **Past, today, future** (review): days before today show only what was HELD — resolved
  EventNodes (sittings, appointments, executions) — never arithmetic ghosts; today merges the
  minted nodes over the rules (a council already `resolved` reads "has risen"); future days are
  arithmetic plus the lord's own appointments.
- The structured `today` block also fixes the string-only clock for the client.

### B. The day's order

Rows for ONE day at the lord's seat, ordered by minute: rising (`world_clock.rising`), morning
court (08:00–12:00), council 09:00 (Mon/Wed) or moot 09:00 (Fri), the meals (10:00 and 17:00,
second sitting 11:00/18:00), the office of the lord's faith (`service_slot`, in the chapel —
labelled as the chaplain's office, since nobody else attends yet), the market day of the seat
town, appointments, the household's bedtime / night bar. Optional detail per row: who is
EXPECTED there, read through `castle_time_activity` / `castle_activity` (never
`resolve_schedule` alone — it hides indoor duty). Season-moving anchors are never hard-coded.

### C. Appointments — "a trip that goes nowhere"

**One store.** An appointment is an **EventNode** (`type 'appointment'`, `template_key
'appointment'`, `state` scheduled → gathering → open → resolved | lapsed | cancelled,
`abs_minute`, `duration_min`, `room_id`/`room_name`, `fort_id`, `subject_id` = the lord,
`detail` JSON `{invitees: [cid], answers: {cid: yes|no}, answered_at, answer_lines, word_at,
arrived, purpose, door: 'page'|'desk'}`). The calendar reads it like any other entry. **No
parallel store** (`pending_trip` stays the trip's). The CREATE names EVERY string column (Kuzu
law 10; review):

```cypher
CREATE (e:EventNode {id: $id, description: $descr, type: 'appointment', fort_id: $fort,
  room_id: $room, room_name: $room_name, subject_id: $pid, target_id: '', thread_id: '',
  template_key: 'appointment', state: 'scheduled', juiciness: 0, is_public: false,
  abs_minute: $at, duration_min: $dur, created_date: $today, rumor_t0: -1, detail: $detail})
```
(P3 checks the live column list in `drama_engine.py:114` and `schema.py` before writing it —
any column the template misses must be supplied, never left NULL.)

1. **Compose** (client): one Appointment composer, opened from (a) the page — Orders tab, a new
   "Arrange a meeting" tile beside Fetch / Send with a word; (b) a writing desk, escritoire,
   lectern or map table — a new "Arrange a meeting" item beside Write a letter (after
   `actAt`); (c) the calendar's day view — "Arrange a meeting on this day". Fields: invitees
   (multi-select over court + known, the `PagePicker` circles with `renderCompanions`' checkbox
   rows), venue (a room of the keep he is in, or a public venue of the seat town — §Decisions), day (a date pick from the calendar grid, today … +28) and
   hour (`RestPopup.presets` plus custom), duration (an hour by default), and an optional
   purpose (the lord's own words, ≤ 140 chars, flavour only — prose never changes the world).
2. **Invite** (`backend/db/appointment_engine.py`, `POST /api/appointment/create`): a sibling of
   `invite_riders`, and like it the asks go out AT ONCE to every invitee (review: serial page hops
   would stall creation for tens of minutes). Bound servants and guards **obey** (answer `yes`,
   no model call). Everyone else gets an idle summons note `kind: 'appointment'` (carrying the
   appointment id) and is decided in the existing summons lane — the model branch gets an
   `appointment` ask (WHO else is invited, WHERE, WHEN, the purpose), else the keyed die
   `summons_answer` with its own salt (`appt|<id>`). The page and the desk differ only in the
   surface the lord used. **Three summons-lane sites change** (review — the third was missed):
   the dispatch, `_decide_summons_understudy` / `_decide_summons_llm` (`idle_engine.py` ~8609,
   ~8634), and the resolution in `_execute` `intent == "summons_react"` (`idle_engine.py` ~9789),
   whose `else` today sends every non-ride answer to `errand_engine.on_summons_decided` — it
   needs an `elif kind == "appointment": appointment_engine.on_answer(...)` branch, or an
   appointment answer corrupts the errand engine.
3. **Answer — word, not a toast.** Exactly the trip's contract (`on_ride_answer`): no event is
   appended when she decides. The answer, its minute and her line are stored on the node with
   `word_at = answered + hops` (`_hops_to_muster`'s count, here from her room to the lord's —
   a delayed reveal, not a walking runner). The calendar entry shows her as "sent for" until
   `word_at`, then her answer and her line. A yes shows as "will come" — and her arrival at the
   hour is the proof.
4. **Hold — issued at the hour, not at the asking** (review: `give_order` has NO `not_before`,
   expires `minutes` after it is GIVEN, keeps one order per soul — latest wins — and an active
   order puts a soul into obedience for its whole span). The commitment lives ONLY on the node
   until `abs_minute − APPT_CALL_LEAD_MIN` (30, the council's `CALL_LEAD_MIN` precedent). Then a
   pulse/tick check (`appointment_engine.call_due`) issues, for each yes, `give_order(cid,
   'goto', venue, duration + grace, now)` and the legs (`send_to` / `_begin_goto` with its instant
   first step) — the council's `summon` two-halves pattern (`council_session.py:653`). A soul
   whose order is overwritten later simply is not there; the node notes it.
5. **The hour — the council's pattern, not the approach beat** (review: the approach beat is
   one-on-one — it sets `active_parley_members = {player, seeker}`, `main.py` ~20195 — and
   `_stage_arrival` admits one cordial approach at a time). `/api/room` reports an appointment
   gathering in the player's room (an `appointment` field beside `council`/`moot`/`shire`); when
   the lord is in the venue from `abs_minute` (or walks in within the grace), the meeting opens
   with everyone present seeded into the parley — an auto-open, no button needed — and late
   arrivals join through `_admit_to_parley`. Any invitee still undecided at `abs_minute` is
   force-settled by the die (`_resolve_ride_answers` precedent). The attendees' volatile tail
   carries one line: an engagement kept (`appointment_line`, Opus text).
6. **No-shows** (grace window `APPT_GRACE_MIN`, 30): an attendee who came and found no lord
   waits out the grace, leaves, and keeps a memory ("the lord did not come") with a small
   `OPINION_OF` loss (−3; the refused-summons precedent is −8). A yes who did not come
   (blocked, asleep, travelling, or her order overwritten) simply does not appear; the node
   records why when known; no penalty in v1. The node resolves `lapsed`.
7. **Clashes** (review): the composer marks the council (Mon/Wed 09:00–11:00) and moot
   (Fri 09:00) hours and the household night; a councillor invited across a sitting is a
   conflict the composer warns about, and at call time the council's own summons outranks the
   appointment (`call_due` skips a soul already under a council order).
8. **Cancel**: `POST /api/appointment/cancel` resolves the node `cancelled`; if the call has
   already gone out, it lifts those `goto` orders.

**What the model writes**: every spoken line (an answer's line, the meeting's
talk). **What a die decides**: only the understudy answer and the force-settle at the hour.
**What is fixed**: narration and UI only (no canned voice text).

## Phases and builders

The user's rule: **UI → an Opus 5.5 agent**; plumbing → Sonnet; mechanical/simple → Gemini;
prompt text → the orchestrator (me). Every brief: no `run_probes.py --all`, only its own
probe(s) + tsc via the main checkout; Gemini runs no probes at all.

| # | Phase | Builder | Files (ownership) |
|---|---|---|---|
| P1 | `calendar_view.py` + `/api/calendar`, `/api/calendar/day` + `calendar_probe.py` | **Sonnet** | `backend/db/calendar_view.py` (new), router registration, `backend/db/calendar_probe.py` (new) |
| P2 | Calendar sheet: clickable clock, month grid, upcoming list, day's-order tab, Escape order, look-bench state `calendar` | **Opus 5.5 agent** | `game/src/ui/CalendarSheet.ts` (new), `HUDBar.ts` (clock click only), `BackendAPI.ts` (two calls), CSS, `look_bench_states.py`/`look_bench.mjs` |
| P3 | `appointment_engine.py`: EventNode, create/cancel/state endpoints, invite (summons `kind 'appointment'`), delayed-word answers, `call_due` (hold + legs at the hour), the gathering + auto-open, no-shows, clashes + `appointment_probe.py` + an HTTP scenario | **Sonnet** | `backend/db/appointment_engine.py` (new); in `idle_engine.py` ONLY the three summons-lane sites (dispatch, understudy, the `summons_react` `elif`); in `main.py` ONLY the `/api/room` `appointment` field + the auto-open beside the council's; probe + scenario |
| P3p | The `appointment` ask in `_decide_summons_llm`, the attendee's volatile `appointment_line`, any arrival narration | **Orchestrator (Opus)** | prompt text only |
| P4 | Appointment composer (invitees, venue, day+hour, purpose), the page tile, the desk items, the calendar's day action, answer states on the calendar | **Opus 5.5 agent** | `game/src/ui/AppointmentComposer.ts` (new), `DialoguePanel.ts` (Orders tile), `InteriorTier.ts` (desk items only), `CalendarSheet.ts` |
| P5 | OPEN_ITEMS update, hints line, F1 Controls entry | **Gemini** | `docs/OPEN_ITEMS.md`, `hints.ts`, `ControlsSheet.ts` |
| — | Adversarial review of this plan; review of each diff | **Gemini** | — |
| — | Full probe suite once, right before merge (llama UP), code review, live smoke | **Orchestrator** | — |

P1 ∥ P3 can run together (disjoint files); P2 needs P1's contract (written here, so it can start
against a fixture); P4 needs P2 + P3. P3p lands before P3's probe.

## Decisions (user, 2026-10-11)

1. **Venues in v1: the keep the lord is in + the seat town's public venues** (inn taproom,
   church, market). Invitees outside the lord's walls are placed door-checked by `send_to`.
   Another settlement (travel for both sides) is a later chapter.
2. **Far invitees by letter: v1.1.** v1 invites only souls the page can reach; desks and the page
   open the same composer. Later: `create_letter` intent `appointment` with a structured
   accept in the post reply (a post-reply prompt change — Opus) and multi-day lead times.

## Traps (carried into every brief)

- `.hud-clock` `pointer-events: none` — give pointer events to the date only, keep the plaque
  from eating canvas clicks; `placeLabels.ts:86` occludes labels under `.hud-clock`.
- Two date-string shapes on the client; parse through `timeBus`, never a third parser.
- Escape order (`HUDBar.ts:759`, `ControlsSheet.ts:188`): the calendar sheet slots in, never
  leaks Esc to the pause menu.
- `navigator.webdriver` gates the pulse: no Playwright spec exercises the hour; P3's mechanics
  are proven by `appointment_probe` + an HTTP scenario (`scenario_harness.py`).
- Kuzu law 10: no NULL string column on any CREATE; `LIMIT 1` needs `ORDER BY`.
- HOLD without LEGS teleports: `give_order` AND `send_to`/`_begin_goto`, issued together at
  call time, never days ahead. A new walker needs its instant first step (frozen clock).
- No notifications: an answer is a delayed reveal on the calendar (`word_at`), never an event
  appended when the soul decides (`on_ride_answer`'s contract).
- Prose never changes the world: the purpose is flavour; acceptance comes from the summons lane's
  structured answer.
- Background LLM jobs never touch Kuzu; the summons lane already obeys this — stay inside it.
- `order_engine`'s leaf lock: take no other lock while holding it.
- The single-flight background LLM slot yields to player summons; N invitees = N summons turns —
  queue them through the lane, never in parallel.
- Bound servants and guards obey with NO model call.
- `castle_time_activity` is the one oracle for indoor duty; `resolve_schedule` hides it.
- Romance fence: an appointment confers no romantic premise; `contact_engine.romance_barred`
  still governs anything said or done at it.
- `is_hundred_day` is dead; do not resurrect it.
