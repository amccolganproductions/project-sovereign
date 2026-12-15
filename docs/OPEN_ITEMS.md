# Open items: known gaps, deferred work and follow-ups

The one list of what is known to be unfinished, for any agent (Claude, Opus, Gemini) picking up
work. **Read it before starting an epic in any of these areas.** When you close an item, delete it
here in the same commit. When you knowingly leave something undone, add it here, with its date and
where the code lives.

Split 2026-11-29: the recent batches stay below in full; everything older is a one-line index at the end of this file (`OI-<n>`), its full text in [OPEN_ITEMS_ARCHIVE.md](OPEN_ITEMS_ARCHIVE.md), and closed items in [OPEN_ITEMS_RESOLVED.md](OPEN_ITEMS_RESOLVED.md). Close an item by deleting it (here, or its index line and its archive entry) and adding a line to RESOLVED.

---

## FUTURE EPICS — Span & Life-Sim (2026-12-14)

- **OI-4860 — Circle member heading toward death (illness / injury / starvation) Span wake** (user idea during OI-4858, 2026-12-13; `backend/db/span_engine.py` `_check_wakes_after_day`): Span currently wakes on actual `kin_death` or the player's own `sickened`/`imprisoned`, never proactively when a close kinsman, councillor, or soul in the lord's circle/care is heading toward death from grave illness, severe wounds, or starvation (e.g. a settled vampire left in a cell at thirst 0). Design a general "circle member near death" wake (and optional Span care/tending rules) across illness, injury, and deprivation.

## `daily-pass-perf` (2026-12-04, branch `daily-pass-perf`) — remaining long-tail

Two-round optimisation landed (`OI-2357` closed in [OPEN_ITEMS_RESOLVED.md](OPEN_ITEMS_RESOLVED.md); 60-day Wait wall 905.49 -> 560.19 s / -38.1%, `run_day_passes` -39.5%, Kuzu execs -44.0%, READ time -50.0%, 0 `pass_memo` mismatches verified live, 88/88 probes green). Diminishing returns reached (no single remaining Kuzu caller exceeds 16.5 s / 60 d, 2.9% of wall); crisp measured leftovers (60-day Wait on `holloway-b56ab6`):

- **`drama_engine._bump_edge` outside `learn_batch`**: 16.53 s (14,040 calls, 7,020 `OPINION_OF`/`TRUST_OF` read-then-write updates).
- **Finance Python & MVCC RSS**: `dp:finance` pure Python takes 39.5 s (`town_growth` layouts on 1st-of-month spikes); `finance_sweep.weekly` / `fin.raw` executes 231 `SET g.finance_state` writes driving steady-state Kuzu MVCC RSS growth.

## BUGS-1130 — the 11-29 night's playtest inbox (2026-11-30, branch `worktree-bugs-1130`; reads, builder rules, reviews, live arm test in `logs/b1130/`) — leftovers

- **Council chairs** (bug 20261130-001315): fixed on branch `worktree-agent-a4b2af8699298a6b8` (`castle_plan._furnish_fixed`
  council: one continuous board, every chair at its edge, SEAT_CAP+1 seats, throne clear of the head) - NOT MERGED, waiting on
  the user's look at the A/B pairs in `logs/b1130/chairs_ab/` (castle-look rule). Existing saves keep their old hall until a
  one-time council-room re-lay migration (keep room ids, re-lay council furniture only, clear stale seat poses) - not built.
- **A lead to a room other than the one asked** (live arm test W5, `db/arm_walk_scenario.py --ways W5 --keep`): two of three
  souls answered "take me to the Gate Passage" with `[lead] X leads the player to The Council Hall`. Unconfirmed (the logs
  went with the world copies); rerun with --keep and read the `lead destination override` lines (`parley_turn` _req_match).
  Possibly the same as walk_offer_probe I2c (a lead to P2 came back as 'Outer Gate') (walk_offer_probe green since the on-foot gate, 2026-12-03).
  The 02:30 rerun (all fixes in, --keep): 2 of 2 accepted leads took him to the room asked (the third gave no answer), so
  the first run's Council Hall is not reproduced.
- **Mid-walk fence only with a destination** (`dialogue_actions.execute_structured`, "ON THE LORD'S ARM, ON THE WAY"): a
  bare arm / hand-in-hand hold with no place named (walk_state_of dest "") does not drop her in-room moves - standing arm in
  arm, stepping off to someone is her own choice. Revisit if a break shows up on a walk that named no place.
- **Prompt lines changed (user-revised 11-30):** `idle_render._council` ("the talk of the house" only);
  `idle_engine._render_last_parley` "earlier" line (the user's own wording); the Norse `acting_directive`
  (`religion_catalog`); `council_division` "a priest weighs it by the faith" (x3). The walk-up wits line was removed
  (the pre-written opener is being retired: `logs/b1130/PLAN_opener.md`).
- arm_walk_scenario's `said:` lines are empty (the done payload's speech key is not `response`/`text`).

## BUGS-1129c — open-items bug sweep (2026-11-29, branch `bugs-1129c`; triage, builder briefs, reviews and probe outputs in `logs/bugs-1129c/`) — leftovers

What it did: every bullet from the old line 360 on was code-checked (Gemini triage, the "already fixed" claims re-checked by
a second reader); ~170 closed items left the list (see OPEN_ITEMS_RESOLVED.md), and ~70 bugs were fixed, reviewed twice
(Neon + Carbon) and probed. The CORE tier is green again on the testbed (holloway-b56ab6): the 10 reds + world_clock crash
were 2 real bugs (an H-plan gaol's open back door — every prisoner walked out; healed in stored keeps and cached plans by
`world_doctors._rt_gaol_locks` + `castle_plan.load_cached_plan`) and 8 probes pinned to the old world. Weekly reds fixed on the
way found 3 more real bugs (a widow never told of her husband's execution, `dungeon._widows`; ~200 connection kin with no
home, runtime doctor `home-anchors`; a distant ruler's visit clash always a flat "no", `visits._next_free_day`; a summoned
councillor whose shortest way crossed the lord's occupied solar gave the sitting up at its door — walkers now go round a
barred room that is not their destination, `idle_engine._advance_gotos`).

- **Nothing here is seen in the game yet.** Most visible to the player: "Hold your tongue" while bubbles type now waits
  for the turn; a knock opens a clean talk; a locked door clicked mid-fight no longer flees the fight; spare/burnt town plots
  offer no Enter; a restore keeps one "Before restore" save; a dowry the chest cannot meet is refused at acceptance (offer kept).
- **Decisions the fixes left open** (each also in the index below, tagged "bugs-1129c skipped"):
  OI-2042 warning an NPC; OI-4036 affinal kin in courtship; OI-2670 busy vs goto-paused;
  OI-2149 room names after succession; OI-2182 raid ultimatum chest terms (peace_terms raid_loot/cap done in W1); OI-3816 missing vs zero feeling.
- **Prompt text (user approved 11-29, "apply them"):** OI-455 a knock at a door barred from the knocker's side now tells
  the answerer "The door is barred from the other side; you cannot open it..." (and she can no longer open it);
  OI-2165 a vassal too poor to pay a customary aid now gets the letter ("...his chest could not spare it and nothing was
  taken"), the `aid_asked` deed minted even when no one paid. Neither is seen in play yet.
- OI-3064 (Economy book "Next month" reads 0 before the first account) was tried and reverted: a wage-only estimate is wrong,
  the panel subtracts retinue/debt/portions from it. Needs the full forecast.
- After an abandoned or declined lead on a BARRED way the goto is not begun, so her self-order may still name the room;
  check whether `order_engine`'s override places her through that door without the door check (a teleport).
- `contracts.on_player_answer`'s REGENCY refusal (and the minor's "your guardian answers") still returns a plain line, so
  `diplomacy.answer` marks the offer answered and drops it: decide whether the regent should still be able to answer it.
- Unprobed new paths (read, not run): the dowry refusal; a reclaimed matter letter; the petition void with the model off;
  `transfer_title`'s new filing and a Duke/King rising winner's seat move (checked once on a world copy); the L2133 SITTING /
  PRIVACY / locked-first-door refusals (only the 404 is probed). war_probe (soak) was not run over the war changes.

## BATCH-1129b — the user's 11-29 decisions (branch `batch-1129b`; plan, reads, reviews, builder reports in `logs/batch-1129b/`) — leftovers

- **Nothing here is seen in the game yet** (minutes, past cases, "Give this case to…", the dubbing kneel, toll rows, truth changes).
- **The six truth oracles are closed (user's rule: the game never says whether a thing is true).** Look-into findings now come
  from witnesses the officer finds (keyed by his intrigue; believed/heard, never certain); a tale can be cried, pressed and
  confessed like a true deed; acquittals and convictions treat both alike. Fact text the look-into officer sends (5 lines,
  `officer_missions._resolve_look_into` ~1851) and `DYN_MENU_BLACKMAIL_TARGET_FALSE` are new model-facing text: watch them in
  play. With only unknown-doer witnesses the officer falls back to "I found no eyewitness, yet … I think it holds".
- **Own cause:** a presiding lord hears his accused officer's case at that sitting; "Give this case to <officer>" names a
  stand-in. Left: (a) when the lord presides he hears a given case himself, though the case file still says the stand-in
  judges it; (b) a severe own-cause case has no Before You card until a first sitting holds it (`matters.py` ~1896), so it
  cannot be given away beforehand; (c) giving a case takes effect at once (not an order by letter); (d) convene does not wait
  for a stand-in; `waver_at_hearing` uses the per-case judge only while his Justice presides.
- **Council minutes:** the chamber shows the last sitting's minutes (clerk's text via `COUNCIL_MINUTES_SYS`, mechanical items
  if the model is off). The clerk's text appears on the next opening of the chamber, not live.
- **Reaction weights (`deeds.py` `_J_*`, `_BELIEF_TRAIT_SHIFT`) are still first guesses**; church dooms now weigh (classes 1-4).
- **Crime near the lord (measured 11-29 on played worlds, `logs/batch-1129b/crime_report.md`):** herlote (21 days) had 288 crimes,
  27 in his county, 4 known to him; LLM idle turns never chose a crime in any log (likely `idle_engine._crime_offers` offers steal
  / strike only to Thief/Greedy/Deceitful/destitute or Wrathful/Vengeful/drunk souls); the chancellor took all 9 in-county cases
  and none was told to the lord. Not changed: needs a decision on each gap, and a 60+ day LLM-on world to trust rates.
- **Dubbing kneel:** dubbing from a talk's docked Matters page gets the kneel; a parley CHIP dub (if one exists) does not carry the
  client cue (`main` chat matter path returns no `kneel`).
- **Riverbanks / near trees (estate look now everywhere, user: "Just accept the changes"):** the earth-and-reed bank only fires on
  steep banks; rock loss on a steep highland bank is unverified. The look bench's `--world-caches` renders from stale cached
  terrain (towering bridges, odd water): its A/B pictures are not the game's.
- **Two toll houses in one town** are checked by reading only (no probe builds two).
- **Opening hooks:** father_bastard now needs a dead father; wreck_or_cargo and liege_or_charter can be dealt. steward_skim is
  still the single likeliest (~27% at modest wealth). `render_day._hear_accounts` (the hall hearing) was not checked for a day-1
  reeve shortfall.

## AFK-1129 BUG BATCH (2026-11-29, branch `afk-1129`; plan, reviews and builder reports in `logs/afk-1129/`) — leftovers

- **Intro slides still slow in the live game?** The day-passes worker now steps aside for foreground reads
  (`kuzu_stmt_cache` FOREGROUND FIRST; `intro_priority_probe`: slide reads 188 -> 128 ms during the January strike),
  but offline it never reproduced the report's 10-45 s. Other background threads share the connection behind the
  slides and are NOT marked low priority: `enrichment_warm.warm_fort` -> `materialize_cast`, `main._warm_the_page`,
  idle_engine `_enrich_job`, and `/character/<cid>/room`'s `_materialize_fort_interior` under
  `world_api._generation_lock` (keep-prestaff waits behind it). Marking them low risks the first-click stall (they
  prepare the keep the first click enters); measure before touching.
- An edited letter prefill can still contradict the sealed order (show the sealed order read-only beside the body: UI, needs the user).
- A grievance can lapse while its press rides by letter; the arrival finds it settled and the press is silently gone.
- A staged corporal doom (`punishments.speak` with `told=True`) sends no record: its `tell_lord` fires before the record is minted.
- Moot court beats never carry `llm_error` (the client is wired; the moot backend does not send it), so a cloud failure there still shows the fallback speech.
- A fetched soul who arrives while the lord's talk has emptied to just him is not admitted (he opens a talk with her himself).
- Disarming a "Pay homage" chip and later sending a plain kneel in the same talk still turns him to that soul (the bow/curtsy memory has the same quirk).
- NPC-county moot and shire dooms now prune distant non-capped commoner `judgement` DeedNodes (`ai_courts.should_record_far_judgement`, closed in `rival-ai-agency`); capped AI courts, nobles, and player-household dooms still mint DeedNodes — watch DB growth on long runs.
- `_opening_hook_matter` still runs `matters.build` before its existing-event check on council days (the early return was dropped: it could lead a council with a settled card); `seed_day` now skips non-council days.
- Settlement tier: ground tiles are prewarmed off-thread now; `[kit] setts pixels` (~170 ms) and `[wild] ground fields` (~540 ms) still run on the main thread.
- Interior wild scenes prewarm their tiles too (`InteriorTier` before `buildWildScene`); neither prewarm has been seen in game.
- `_adultery_floor_year` for NPC Adulterer / law-made pairs NOT done: widening it changes which bastards the forge mints (world-generation stream).
- pose_probe still pins `act_match._VERB_ROWS` (kept only for it); the spike's other dev paths (anim/retarget.py, gamemap/*, pick_souls.py) are untouched.
- prompt_lift_ext_probe A2/A4/B1-B3: its golden is stale since 9e97ed7b (a skipped one-time proof, like prompt_lift_systems).

## CALM-TIDE (2026-11-26, merged worldtick-clock 9ceb613e; plan + reads + both reviews in `logs/calm/`) — leftovers

- **Weekly tier, done overnight 11-26** (`logs/calm/probes/overnight_verdict.txt`): 8 reds were ours and are fixed (generator stress draw kept the forge's random stream; arms/econ_counter/valet/venue_life step off 1 Jan via `probe_fixtures.step_to_ordinary_day`, since New Year is a full rest day by the user's choice 11-26, shops shut on day one; opening_hook's pinned county line; pastime holds the tide still). 84 reds are ALREADY-THERE on the pre-merge base with this world (list in the verdict file) and want a look against a proper testbed. venue_life T1 "at home before it" fails on 2 Jan on the base too (a patron leaves home five minutes early).
- County topic pools (`population_engine._COUNTY_ISSUES_*`) are still all worrying: left alone because the lord's seat topic is the first council matter (user 09-29) and the pools are drawn from the forge's shared random stream.

## THE DEEDS BOOK (2026-11-26, branch `deeds-book`; plan `~/.claude/plans/deeds-book-build.md`; design page + reads + both diff reviews in `~/.claude/plans/deeds-window-fable/`) — leftovers

The Deeds window rebuilt as one book (`ui/DeedsPanel.ts`, the shared row `ui/deedRow.ts`, `ui/deedPersonView.ts`,
the case inside a deed's page via `ui/caseFileView.ts`), belief the hearer's own (`deeds._resolve_word`,
`POST /api/deeds/belief`), a suspect charged from an inquiry (`cases_api.charge_case`), every doom at the
lord's moot a `judgement` deed (`town_court.witness_judgement`, the `judgement` branch of `deeds.react`).

- **`charge_names_doer` (justice_engine) guards every court teaching of the crime deed** (the hall at a doom,
  `punishments._learn_all`): a suspect charged from an inquiry is judged on the charge, the deed is never read
  out. Any NEW code that teaches or renders a case's deed to an audience must ask it first.
- **Not built:** "Since the doom" on a crime's page (plan P7.5: `deeds_api._reactors` is empty for the lord's
  own judgement; nothing yet lets a soul tell him what they made of a doom, and souls stating a belief in
  their own turn was left out of this epic by the user).
- **The court in the book (P9, built 11-26):** the In hand band reads `GET /api/justice/cases` (the old Moot
  Roll's endpoint; `JusticePanel.ts` is deleted, the Moot button and M open the book). Left: with no court and
  no cases M opens a book with no In hand band (the roll said "No matters before your court"); a case named in
  two roll sections shows the first tag only; Dooms spoken shows only under the "By standing" sort; a roll-only
  row with no known file cannot be opened; the older look-bench `moot` state and grievance shot
  (`look_bench.mjs` ~1990-2044, ~4936) still drive the deleted roll and draw nothing.
- **An inquiry the lord opened has no Withdraw control** in the book or the case file, though
  `justice_api.post_withdraw` and the order's prefill support it.
- **The officer's own belief (P5.7, built 11-26):** kept on HIS `KNOWS_DEED` edge when he hears testimony out
  of court (`testimony.record`), so his edge on a `testified` deed may now read `heard` where it read
  `certain`; shown only on a line he reported (`cases_api._officer_belief`). Testimony the lord heard with his
  own ears has no `told_by` and shows none. The lean never gives `disbelieved`.
- **Reaction weights and the lean are first guesses** (`deeds.py` `_J_*`, `_BELIEF_TRAIT_SHIFT`): untuned.


## 11-24 RECURRING-BUG BATCH (branch `bugs-1124`; plan + investigations `logs/bugs1124/`) — leftovers

- **FUTURE EPIC: ONE CROSSING BUILDER (bridges everywhere).** Bridges are made separately by five pipelines
  (`castle_moat`, `castle_grounds`, `town_castle`, `town_plan`, `wild_map`), each laying a deck along the road's own
  angle wherever a road meets water, so any grazing/curving road makes a crossed, skewed or water-ending bridge
  (11-12 river reports, 11-24 Kingsmere X). Fix the class: one builder (extend `backend/db/crossings.py`) with four
  invariants — one bridge per crossing, square to the bank, both ends walked out to dry ground, roads off the water
  but for the crossing axis; the client `moatBridge` `!onBank` becomes a probe failure, not a warn + pier. Investigation
  `logs/bugs1124/out_bridge.json`. 11-24 built only the castle-moat small fix (looks branch, A/B for the user).
- **Seats in their town (CT-12) SWITCHED ON 11-24** (branch `town-castles-on`, user: "switch it on", he forges a new
  world to judge): CASTLE_FIT_RULE = CROWN_RULE = 2, so joined/citadel seats are drawn inside their town and lone forts
  are estates. Old worlds keep their forge (joined seats there still draw the square). Watch a fresh forge's log for
  `[castle_fit] rule 2 stripped` (a seat that fell back to the square). `logs/bugs1124/out_estate.json`.
- **Hand in hand (L1, looks branch):** `Pair_Handhold` was baked standing — check it on the walk clip.
- **Kneel vs pray:** being built 11-24 (Kneel = hands in lap, Pray, Homage = Kneel_Oath, one Kneel category on the
  wheel). Kneeling while holding hands still stands the kneeler up (`steerHeldPoses`), set aside by the user.
- **Invisible station whitens a figure (LOW, user 11-24):** the white square on the player's figure in the Gate Passage
  (`logs/bugs1124/white_square_crop.png`) is the invisible watchpost/station in the entranceway: where the invisible
  mesh overlaps a character it draws that part white. Lead (unchecked): an invisible mesh still drawn by the outline /
  glow or a depth pass. Three Hydrogen reads timed out on it; find the mesh by its name in the inspector first.

## ONE MATTERS WINDOW (2026-11-24, `ui/MattersWindow.ts` + `ui/matterPageView.ts`; MattersPanel retired) — leftovers


## 11-23 PLAYTEST FIX BATCH (branch `worktree-bugs-1123`) — leftovers


## LOADING — KEEP AND ROOM SWITCHES AS SHORT AS THEY CAN BE (user, 2026-11-23) — SECOND PASS DONE 2026-12-04, what is left below

The user: "When flicking between keeps in game, and even between rooms, is there a way to keep the
loading as short as possible? ... I think loading in this game isn't super optimised." Adjacent
rooms are already preloaded; keeps along a journey are already pre-staffed (`world_api.prestaff`).

**What the logs said (2026-11-23, 32 sessions of `logs/backend*.log`; a `[perf]` line prints only
past 250 ms, so these are the slow calls):**

| moment | the wait | median | worst |
|---|---|---|---|
| entering a keep | `/api/world/building/{id}` (layout, rooms, furniture) | **3.2 s, every entry** | 4.3 s |
| first room of a session | `/api/character/{id}/room` | 0.56 s (p90 5.9 s) | 7.4 s |
| room to room | `/api/room/travel` then `/api/room` (the roster) | ~0.6 s + ~0.4 s | 1.3 s p90 |
| client, a keep | builds every floor at once (Firstina: 59 rooms on 9 floors, 238 furnishings, 123 windows), then the grounds (~1 s main thread after the 11-23 worker fix) | | |

**Ideas, biggest expected win first (measure before building any):**
1. **Cache the keep's building payload server-side** with a version stamp (it changes only when
   something is built or moved): re-entry ~3 s -> near zero. Let the prestaff lane warm the payload
   of the keep the player is travelling toward.
2. **Keep the last one or two keeps built in the client** (hidden, not disposed), inside the
   ~1 GB client VRAM budget: flicking back is instant. Note `SceneManager` holds one scene at a
   time and disposes it before building the next (11-23 intro agent): this needs a design.
3. **Build the player's floor first**, the other floors in idle slices.
4. **Profile `/api/room`**: ~0.4 s to read who is in a room smells of a query per resident; batch.
5. **One round trip for a room move**: show the new room at once from the preloaded adjacent-room
   data, reconcile when `/api/room/travel` answers.
6. **Cache the painted textures across sessions** (IndexedDB: the nature tiles, the kit, the glass)
   so a new session's first keep skips ~2-3 s of painting; the 11-23 batch already moved the ground
   tiles into a worker (`render/natureTiles.ts`). The settlement tier still paints them on the main
   thread (see the 11-23 batch leftovers below).

**2026-12-04, measured and first pass built** (`backend/db/loading_bench.py`: boots a fenwickmoor copy,
times the player's calls with a Kuzu breakdown, `--no-profile` ~2 min; report `logs/sl/bench_baseline.txt`).
Done: the town layout is memoised in `town_layout.plan_v2` (it was generated 4-6x inside single requests:
the first idle pulse 11.0 s -> 4.4 s); the keep's lodging heal runs only when its signature changes
(`castle_household_assign`, a warm keep entry 1.0 s -> 0.19 s); on the client the last step into a room
walks while `/api/room/travel` answers, presence is fetched beside the building, the props manifest once.
**2026-12-04, second pass landed** (merged `intro-cache` `68e8e68f` and `menus-perf` `cef27dba` minus `knowers_bulk` to preserve FR11 N11; loading/pulse round 2 items 1–4 + `kuzu_stmt_cache.loc_topo_gen()` per-conn `word.loc_tree` cache; `opening_hook` forge-lock fix in `schema.init_schema` & `kuzu_stmt_cache`; backend Point 5a–5d: `door_locks.floor_door_statuses` + `adjacent_presence` dedupe, `/api/room` `sneaking_now` + `room_preload` + `search.keep_authority`, `_lodging_signature` v3 + `world_api._BLDG_GEO_CACHE`, boot `doctor_captains` + `seed_kin_met`). Measured on `loading_bench.py` (`fenwickmoor-7df20e`, Pass B wall `10ea1b55` → `c35a1414`):
- Boot `[boot] TOTAL` (warm): **10.17 → 6.53 s (-35.8%)** (`seat-lord` 3.79 → 0.63 s, `captains` 3.35 → 0.16 s)
- First room cold / warm (`/api/character/{id}/room`): **838 → 626 ms (-25.3%)** / **389 → 243 ms (-37.5%)** (`floor_doors n=46`: 151.3 → 21.7–22.5 ms)
- Keep entry cold / warm (`/api/world/building/{id}`): **1,165 → 1,122 ms (-3.7%)** / **234 → 186 ms (-20.5%, -61% Kuzu queries)**
- Travel (`10× /api/room/travel` avg): **563 → 485 ms (-13.9%, warm 9 avg 431 ms)**
- Normal `/api/room` (`10×` avg) / All `11×` avg: **404 → 251 ms (-37.9%, -47% Kuzu queries)** / **672 → 305 ms (-54.6%, 2.2×)**
- Great Hall 17:00 council rise (`#19`): **3,349 → 837 ms (-75.0%, 4.0×)** (0 `plan_v2` runs)
- Idle pulses `#1` / `#2` / `#3`: **2,296 → 1,540 ms (-32.9%)** / **774 → 588 ms (-24.0%)** / **159 → 137 ms (-13.8%)**; steady-state `_build_loc_tree` rebuilds = **0** across all 22 steady-state calls.

**Left, deferred / remaining long tail:**
- **Point 5e — Client 3D rendering (landed 2026-12-07 in `client-3d-5e`):** `SceneManager` keep retention within 760 MB / 2-keep LRU budget (`vram.ts`, `/api/world/building/{id}/stamp` `geo_sig`), `InteriorTier` progressive floor slicing + deferred `keepShell`/`KeepCover` (`interiorFloorQueue.ts`), 1-RTT `/api/room/travel` `include_room` (`travel_room_probe`), IndexedDB texture cache + unified inline paint worker + `interiorStyles` RAM cache (`texCache.ts`, `texPaint.worker.ts`, `texPrewarm.ts`), and 3D people QEM single-IBO `SubMesh` LOD (`OI-4787`) + far ghost (`OI-785`). **Remaining client tail:** `[wild] ground fields` (~540 ms in `SettlementTier`) and live hand-play visual check of `?lod=0|1|2|auto` and keep retention.
- **Remaining backend long tail (measured at `c35a1414`):** `kin-met` boot mark 2.47 s (pre-doctor boot attribution; next real boot doctors: `familiarity` 0.83 s, `drama-schema` 0.66 s, `seat-lord` 0.63 s, `enrich-brand` 0.58 s); cold keep entry `noble_lodging.rehouse_keep` (68.6% of 1,122 ms); travel `drama_engine.live_overrides` + `captain.watch_factor` → `_seat_residents` (18% of 431 ms warm travel); idle pulses `idle_engine._snapshot_context` (60.9% of `#2`/`#3`) + `matters._build` on `#1`.

## 11-22 PLAYTEST FIX BATCH (branch `worktree-bugs-1122`, NOT merged; the CASES epic it feeds: `~/.claude/plans/cases-and-evidence.md`) — leftovers

- **The opening skim card waits for the chancellor's walk-up on Day 1** (bearer hold, `audit_last.told`
  unset): kept on purpose (she brings it: the matter's "string"), though the hook's facts say the table
  was told two days before. Both reviewers would stamp `told`; the user decides.

## CASES C1 — the `inquiry` state (branch `cases`, 2026-11-22; plan `~/.claude/plans/cases-and-evidence.md`) — leftovers

- **Dedupe counts CHARGED cases only** (`accused`/`bound_over`/`tried`): a standing grievance is not
  joined, and a plot deed (`_PLOT_SECRET_KINDS`, one case per doer) is never deduped.
- **Not run: `deed_catalog_probe`** (its gold now carries slander's crime key), `probe_justice`, the
  esteem / witness probes. New intimacy deeds of two of one sex in a church-court county are now
  `against_nature` (severity 5), not fornication (2): watch secret / blackmail weights.

## CASES C5g-1 — a matter is a claim (branch `cases`, 2026-11-22; plan §10f) — leftovers

- **The shire's house is not the moot**: a hearsay-only tale clears per doomsman at
  `SHIRE_HEARSAY_VOTER_FLOOR` 0.70 (regard and kin still differ), so the house acquits about 85-90%,
  the moot and church 90%. A tale the shire's doomsmen heard acquitted learns its slander through
  `case_audience` + the judge; a doomsman outside that audience (AUDIENCE_CAP) does not.
- **C5g-2b (NPC-made tales, plan §10k) — capped AI courts live (rival-ai-agency), remaining polish:** `ai_courts.capped_ai_courts` (cap=8) now arms `invent_daily`, live `invent_tale`/`bring_tale`, and `npc_bring_tale_daily` across capped NPC counties; still open: a tale's
  words come from the catalog's render, so victimless kinds read vaguely ("struck someone"); NPC-to-NPC witness
  buying is C7c. Not run: `case_claims2_probe`, `case_board_probe`, `case_file_probe`,
  `case_testimony_probe`, `case_leads_probe`, `case_inquire_probe`, `case_orders_probe`, `case_block_probe`,
  `case_trail_probe` — all run once at the epic's end.
- **Tales (C5g-2b review):** against_nature tales are never made (the faith rules make a plausible one hard);
  capped AI courts (`ai_courts.capped_ai_courts`) are now wired so tales run beyond the player's counties too.
- **C5h:** a lord who saw the deed himself is exempt from the thin-bind cost and the table's "nothing but talk".
- **C6a forks taken (plan §10o):** Bite stays in the Attempt drawer (the Action wheel has no feeding entry to sit
  beside, and moving it would drop the in-talk roll); the three coin-giving paths (Attempt › Bribe, Offer › Give
  coin, Asks › Keep quiet › Pay them) and the three arrest paths are NOT folded — each carries a different stake.
  A failed info attempt about a case does not yet warn the culprit (the plan's "he may tell the culprit").
- **C6c:** a coerced confession heard only by the lord weighs 0.5 from its testified record; a poisoning stays
  "illness" until uncovered (no case); the summoned soul's come / refuse is a keyed rule, not the model.
- **C7 / C8:** capped AI courts (`ai_courts.capped_ai_courts`, cap=8) now run NPC cover-ups, 5-day NPC inquiries, `found_slain`, and NPC tales in rival courts (closed in `rival-ai-agency`); still open: the voiced questioning scene (C7b) and the one-answer latch have not run end to
  end (a live check); an NPC accuser's bought witness is found only by a crack at the hearing (no bystander);
  against_nature tales are never made; the onlooker's parley "Excuse yourself" = "Leave the hall".
- **UI (renders 11-23, tmp/shots):** forced scale 2 at 1080p is not a real setting (the zoom caps at width / 1280);
  the folded chamber at that forced scale pushes the pen out (older parley issue); faces in the renders were
  initials (no portrait server in the harness).

## CHOSEN SECRETS + DIST-8 (2026-11-22, merged worldtick-clock 9da4798f; plan logs in the job, summary in memory `distributable-build-1009`) — leftovers
- **Two two-way secrets at once** (MAX_PICKED_HIDDEN = 2): the first draw does not prefer a partner who also satisfies the second (a same-sex kin for Incestuous + Against Nature; a married one for an unwed lord's Incestuous + Adulterer), so the second is often dropped; the wizard gives no two-secret note (soul.ts secretCaveat). Neon + Carbon 11-22 "important".
- **Widowed lord + chosen Adulterer with no married soul anywhere**: still dropped (no marriage span exists for a wizard widow, so no past affair either). Documented in player_secrets_probe case 3.
- **_adultery_floor_year** clamps only the lord's Adulterer pair and Start-with-lovers; NPC Adulterer pairs and Incestuous/Against Nature pairs that the law makes adultery can still date the affair before the wedding ('married_other' missing on the deed).

---

## DIALOGUE PROVIDERS — Settings > Model: local / Claude / NanoGPT + age floor 18 everywhere (2026-11-21, branch `api-providers`, plan `docs/api_providers_plan.md`) — open
- **Not live-tested.** Every cloud path is probed against a fake upstream only (cloud_bridge_probe, llm_api_probe, nanogpt_portrait_probe). Needs one short session per provider on the user's own keys — Claude (Haiku, then Sonnet/Opus once: the server-side `fallbacks` beta and Opus's omitted-thinking shape are unverified live) and NanoGPT (Gemma, DeepSeek, one custom id).
- **`provider_switch_scenario.py` has never run end to end**: it skips while :8080 is held (the user's llama-server was up). Run it with the game closed: `backend\.venv\Scripts\python.exe backend\db\provider_switch_scenario.py`.
- **NanoGPT portraits A/B** (castle-look rule): NanoGPT exposes no seed/steps/CFG/negative prompt and the prompt is fitted to 1200 chars, so faces may drift from local ComfyUI; the 1024x1536 → 1024x1408 crop may clip the waist. Paint ~10 souls both ways (on the user's key, with his say-so) before any merge. Unverified: size spelling (`x` sent first, `*` on a 400) and images host (`nano-gpt.com/api/v1` vs `api.nano-gpt.com/v1`).
- **First boot of an old world runs the age pass once** (~5-17 s; moves only souls in bonds under 18 and living under-18 parents; history kept).
- Cost bands/≈$/hour are estimates from one Haiku playtest; re-measure per model from `logs/cloud_usage.txt`.

## FUTURE EPIC: LANDFORMS + RIVERS II (parked by the user 2026-11-20)
Plans, reviews and the islands read: `logs/fit/landforms_future/` (PLAN_LANDFORMS.md rev 2, PLAN_RIVERS_WANDER.md).
- **Landforms**: rule-2 land = flattened shelf + placed ranges/massifs/scarps/tilt; coasts follow relief; islands
  sometimes; one precomputed field feeds `_get_elevation` AND `export_terrain` (today export paints flat county slabs);
  every county on one connected landmass (island counties are not served: offroad riders cross the sea).
- **River detours**: Part A built on branch `rivers-wander` (de51da82; maps with a lost river 4 -> 46 of 96) but the
  rock grain is invisible - tie it to the landform strike. Planted A->B->C vales dropped.
- **Rivers II**: widths/wealth, castles by a third of river counties, crossings (logs/fit/PLAN_RIVERS.md R2-R4).
- **Estate moats - the wettest seat (E1b)**: user 11-19 "the seat picker should maximise the moat's wet area". Built
  on branch `estates-e1b` (95ffb4bc) and FAILED: served wet moats 27 -> 25 of 161, because its estimated wet share is
  ~1.0 for nearly every fed flat seat and cannot see whether a wet ring fits round the real house and lots. Never
  merged. Right design: rerank the top few seat candidates (within a score margin) by running the REAL served moat
  build (town_castle / castle_moat) on each and take the wettest.
- Inhabited islands (crossings for everyone, realms by landmass): separate, the user's call.

## FUTURE EPIC: PROCEDURAL KEEP LAYOUTS — variety, odd plans, secret ways (user, 2026-11-30) — NOT STARTED

The user: "they are meant to be somewhat procedural so that we don't always look at the same tower every time. But I think
the only procedural thing we have is a slight variation in the width of rooms, not layout ... It's especially notable with
towers because the shape largely stays the same, some of the other castles have wings and stuff ... But never any secret
corridors or odd layouts ... something I'd like to explore in the future."
What is true today: a tower keep (`backend/db/castle_grammar/arch_tower.py`) is one plan - state rooms on the front strip,
private rooms on the back strip, a passage between, the stair in a corner - and only the widths vary; rooms are then dealt
to spaces by rank (`castle_grammar/ranks.py`, the bugs-1130 castle rounds). Candidate scope (the user decides): several
storey plans per keep size (cross-wall, L, central hall, chamber-over-chamber, mural rooms in thick walls); rooms in the wall
thickness and turrets; secret stairs and hidden passages (with the door / lock / sight rules that make them playable);
irregular footprints (a keep grown in phases); every plan still passing the footprint, bed, council-seat and rank checks of
the 250-plan sweep. Reference memories: procedural-variety-not-templates, castle-grammar-epic.

## HAIR — style at the wardrobe, the barber, regrowth (bugs-1121b G, 2026-11-21) — leftovers
- Not rendered: the look-bench sheet of every style per length (PLAN G "Look") is still to make; nothing was A/B'd.
- NPCs never visit the barber; only the lord's hair is ever cut.

## WEEKLY PROBES (the 8 base reds of 2026-11-20 were fixed the same day: stale expectations / probe bugs, plus one real forge crash in poi_generator's estate-mill river closure)
- **Base reds of 2026-11-22 (worldtick-clock e6988aaa, not caused by perf-1122):** `leave_us_walk`, `arm_wrestle_offer`
  (6k0 solar barred), `parley_lists`, `probe_letters`, `witness_lane`,
  `castle_terrain` (FIT-1a crown rule), `appearance` (D coupling; flaky). BOOT-FLAKY (room ids are random per master
  boot): `knights_probe` Q1 (~1 boot in 4 on the base: its rewritten "first 4 rooms" may already have sleepers; a
  probe-side reorder fixed check 1 but broke the no-lodging fallback check — needs the guest-spare pool controlled
  too), `hall_overflow`. `valet_probe`'s pallet check was the same flake: fixed 3e978028.

## ESTATES — merged 2026-11-20 (`town-layout` 6ea67f0e, ESTATE_RULE = 2 for new worlds; plan `logs/fit/PLAN_ESTATES.md`; review page `logs/fit/estates_review/`) — leftovers
- **County map:** an estate mill's point card leads with "View the estate" (lands at the mill door) - typechecked only, not seen in game.
- **Mill interior** is the wild mill kit (timber plank walls inside a stone-and-thatch house); the interior faces the wild planner's bank turn, not the estate house's facing.
- **Dovecote** has no interior kind in the game: a tower with no door.
- **River castles** (flowing moats, islands) are rare on real ground until castles sit by rivers (PLAN_RIVERS R3, Rivers II).
- **Not done from the final review:** a walk inside the deer park across a concave lobe of the pale; keep-window views of orchards/hedges/pale/quarry/dovecote; the tail race's dig kept off the mill house; the estate mill's dedicated works upgrade path (#34); hamlet long-run support in off_screen_engine/town_growth (#42).
- **estate_probe** covers 2 estates on the testbed; the plan's 12-seed geometry sweep (E10) is not built.
- **Manor's village (`manor_village` / `manor_of`, E8) approach spur & econ tenancy readers deferred (2026-11-19)**: `poi_generator.py` forge ordering and `household_generator` recruitment wiring landed in `homes-work-estates`; still unwired: the approach spur when `road=False` (`estate.py`) and econ tenancy readers.

## EARSHOT — the player's talk outdoors carries 22 m (2026-11-19, P1a-P1c merged on `town-layout`; plan `logs/fit/PLAN_EARSHOT.md`, P0 `logs/fit/EARSHOT_P0.md`) — leftovers
- **Street talkers meet first (bugs-1121 P9, report 20261120-215148)**: remaining gap: `street_talk_meet_probe` found no estate node on the testbed (estate links are built on a visit) and proves it on a town street — the estate frame ordering in `/life` is code-read only. (`_street_ears`, town `street_spots`, and mutual talker facing `facing_cid` are now wired on `markets-and-outdoors`.)
- Indoors stays room-wide by the user's decision (outside only).
- Crime and contact reach is the 22 m earshot, not a touch range; `crime_actions`/`contact_engine` inner tests now use `earshot.at_hand`.
- Client-side Hail walk-over / turn-back / routing are typechecked only (not seen on screen).

## RIVERS — future: upland lakes (user idea 11-19; plans `logs/fit/PLAN_RIVERS_I.md`, `PLAN_RIVERS.md`)
- A river that would have to fill a basin before spilling on should form a lake at its spill level (a tarn / upland lake). Not built: every lake is a sea-level piece of Sea (water = h <= 0 in terrain, renderer, siting, harbours, shores, boats). Rivers I (rule 2) routes by Priority-Flood with no uphill steps; the unfilled basins are recorded as upland-lake sites on GameState for the later epic (to be built by a Neon XHigh swarm, user 11-19). Sea-level lakes have no outflow under rule 2.

- **Hedges are walk-through** (low priority, user 11-19): estate hedges, like town and castle hedges, do not block walking. If they ever should, wire them into the walk collision with gaps only at the field gates (the client's `estateHedges` already leaves 3.5 m gate openings).

## SALLY PORT (2026-11-19, merged on `town-layout` 82eb9ef8; plan `logs/fit/PLAN_SALLY.md` rev 3; review page `logs/fit/sally_review/`) — leftovers
- Stone curtains and rule-1 rings: the postern is prose only (no drawn door) by plan.
- NPCs slipping out (a besieged household, a prisoner escaping) belong to the Siege Life epic (`logs/fit/PLAN_SIEGE_LIFE.md`, future thread).
- `posternSeen` treats only walls and palisades as occluders, not buildings (a camera inside a roof still "sees" the door).
- `outside_place` does not test water between the fort and a realm-fallback place (the fort's own county is tried first).
- `_sally_teardown` skips (loudly logged) if the idle pump holds its lock past 120 s; no deferred retry.
- A journey already on the road when a siege closes round its destination arrives as today; companions caught with him stay in the besieged castle; arm_escalade's "the lord is home" now reads in_walls.

## ONE TOWN, ONE GROUND — PLAN_CT2 (2026-11-18, branch `castle-fit`; plan `logs/fit/PLAN_CT2.md` in the worktree) — leftovers
- **Lone castles are still on the old grounds planner** (moats dry unless the old narrow rule fires). Next: estates — PLAN WRITTEN 11-19 (`logs/fit/PLAN_ESTATES.md` in the castle-fit worktree: E0-E7, ~1,780 lines, 5 questions for the user); nothing built.
- **Hill towns: the slope up to a climbed castle stays bare** (T13/T14): ground steeper than HOUSE_MAX_GRADE 16% is never built. A terracing rule (terraced plots, stepped lanes, houses on platforms) is its own phase.
- **Wide-river crag towns lose houses** (R8): South Woldstead, 103 m river on a fixed-size map, 9 -> 28 unplaced. Options: a larger map radius for wide-river towns (forge) or a smaller roster.
- **Steep moat rings still read deep** (T11): 4 pounds max; 19 of 29 wet moats still > 1.3 m bank-over-water; cross-slope rings cannot be fixed by weirs. User 11-19 (castle_town4): "Leave the weirs as they are" — pounds and weirs stay; only revisit if he raises it.
- **Town street cobbles have no wear direction** (R4b): field U carries no street direction; courses are world-aligned, no wheel lines.
- **Valgard-size towns ~25 MB over the ~300 MB VRAM target** (T5b); next lever: the height texture at a 2 m cell above 1024 m.
- **Plain walled towns without a rule-2 castle don't get T12/T14** (walls, density) until a town-level marker exists (SW switch).
- **Palisades**: (PAL fixed: rule-2 lines are served straight by db/palisade.py, on the ditch's lip, clear of lots, houses, plots, a town's water and its wall.) Left: a LONE castle's line has no water test; an old world's (rule-1) castle still draws its raw ward ring 1.2 m in (zig-zags on a diagonal); the palisade gate never closes in war (built 11-19 on branch `ct2-palgate` 547a8f7b, NOT merged: if the gate is a castle's only way through the line, a player inside is shut in during a siege - the user's call); a gate tower can stand on a bridge-deck end (W1); the ditch moves 5 m out only where castle_moat rings the reserved line's outside and the grounds square holds it (of the 6 town seats rendered, only ct22 moved); an unwalled castle's shared arc is now drawn as the TOWN's wall (ct47: a stone town wall wraps the castle) - the user has not seen that yet.
- **Bailey people are drawn in the town but cannot be addressed from it** (`on_grounds(loc, town)` unchanged; T4b). 11-19: widening the presence gate (`main.py` fetch_characters ~3811, the parley prune ~31726, the cast filter ~4053) would put up to ~20 bailey souls into every market conversation's cast - against enrich-on-intent. Recommended: the `door_partner` pattern - the one soul the player picks joins, nobody else (helpers `castle_partner`/`in_reach` sketched and reverted). Awaits the user (it touches the conversation cast).
- **A town castle's walls work now lays its curtain in the town view (T4b, `generate_on_demand.raise_castle_walls`, probe `town_castle_walls_probe`), an unvisited town raises it on first serve (`raise_built_walls`); the shared-arc stretch is the town wall's when that is built (`on_arc` lots dropped at serve, `palisade.for_town` draws it), the castle's when dormant. Staged in-process, never rendered or hand-played: the client must still draw `features[castle].lots[].town_ring` and drop the palisade on `walled` (not hand-played); a work finishing while the player stands in the town shows on his next entry.**
- **RIVER_RULE = 2 is already on for new worlds** (R8), independent of the CT-12 / SW flip of CASTLE_FIT_RULE / CROWN_RULE.

## THE SQUARE FITS THE CASTLE + THE KEEP ON THE CROWN (PLAN_FIT, 2026-11-16/17 night, branch `castle-fit`; plan + notes in MAIN `logs/fit/`: PLAN_FIT.md, NIGHT_NOTES.md, REVIEW_FINDINGS.md, MORNING.md) — leftovers
- (11-19) Those pages were superseded by rounds crown_ab2..10 and castle_town2..5; `castle-fit` is still NOT merged into town-layout until his verdict on the latest round. The items below date from PLAN_FIT and predate PLAN_CT/CT2 (the castle now takes the most defensible spot, not the crown by rule): re-measure before acting on any.
- B2 crown clearance: as committed every crown is kept (34/34 fit crowns); a strict "house + clearance on buildable ground" rule kept 3/34, an 80% rule 19/34 (and dropped the approved e27830ef). His call after the A/B.
- Outbuilding comparison is strict by NAME: 304e464a / 38a0bc8b give up their crowns to keep a second Kitchen Garden; "no fewer outbuildings" would let them keep the crown.
- Citadel d1375017 with the crown on: the town's enclosure does not hold the castle's reserve + 10 m (castle shifted [-45, -17]).
- Dormant town walls with the crown on: 4635fe95 / 58615947 lose their arc along the castle's line (4635fe95 an open end of 28.3 m); b27315a0, c6a022ab keep an end tower by the castle (gap up to ~35-50 m); 55a23274 a doubled tower.
- 4 castles with an OLD non-site curtain (44d80f76, 79338ee0, a7dc5b51, d1375017) have a gatehouse that does not face their town: the gate street wraps round to it.
- Reserve over the ceiling square on 2-3 of 20 seats (up to 12,223 vs 10,000 m2); the fit reserve holds every grounds lot (gardens too).
- First visit to a crowned castle that loses a lot: up to 6 solve_plan calls (17.3 s worst, 38a0bc8b).
- (crown approach, 11-17) e27830ef crown-off keeps a cobbled king's road through its ward round the keep (38 pieces):
  its way in joins the gate's stem 3 m outside the gate cell, so `_site_roads`' KR rule (an unwalled keep's road ends
  at its reserved gate, the ward's way a track) never fires; crowned it fires (6 pieces + ward tracks to all 6 doors).
  A legacy quirk left as is (crown-off output must stay byte-identical); the user preferred that A - ask whether a
  cobbled forecourt to the door is wanted as a rule. 36a1c19b now yields its crown (a closed crowned ditch costs a lot).
- town_gate with a real gate_mouth, and town_layout_v2_probe's fit-seat branch, are not exercised by any probe (the testbed world has no fit seat) — a scratch forge check after merge.
- (CT-G floor gate, 11-17, castle_site `ward_floor` / `_floorable`) a rule-2 seat the scorer FELL BACK to (centre,
  reject "no room" / "no open approach": 9 of the 12 named castles, e.g. 0e2effeb, 330615e5, 36a1c19b, 4b9b3333, v12)
  stands on ground no 1:8 floor reaches within 3 m: the max-slope gate is left off them (gated, 330615e5's buildable
  fell 3019 -> 60 m2 and the curtain to the crown-off ring) and their floor clamps (13-33% of the ward unfloored); their
  keeps' own pads span 8-13 m, so a level pad still cuts 4-9 m. Fixing them is the seat search's (CT-1/CT-1b), not the floor's.
- (CT-G) the curtain's court growth (curtain.COURT_NEED_M2) stops where the plan would outgrow its grounds' share
  (assemble.GROUNDS_FACTOR: a larger grounds is another hill): 330615e5's tower (52x45 on 120 m grounds) cannot grow.
  Revetment records (terrace["revetments"]) wait for the client (PLAN_WILD W6); until then the fill shows as a bank.
- Probe checks printed as NOTEs (fail on approved builds): ward along the crest 14/25 short; ward over the lip 19 (mostly unwalled reserved lines); 6/10 fit wards poke out of the ceiling square.

---

# OLDER ITEMS — INDEX (full text: OPEN_ITEMS_ARCHIVE.md, search for `[OI-<n>]`)

Sorted by kind by a code-checked triage on 2026-11-29 (Gemini reads, the "already fixed" claims re-checked by a second reader); each line ends with the section it came from.

## Bugs (153)

- OI-360 Keeps on steep ground not moved by T3; FIT-1a seats keep on crown (partly fixed) — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-362 Steepest sites lose outbuildings to fall limits (partly fixed) — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-368 28 fixture doors meet steep ramp 2-4 m out from neighbour apron — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-385 West Great Isle Town end-loop street crosses scarp cut by _river_gorge_quay — *TOWN PLAN — no road down a cliff face: leftovers*
- OI-391 5 of 49 boat trades still > 3 m off water after _place_shore and _shore_lane — *TOWN PLAN — boat trades still off the water*
- OI-402 Identical twins Homely/Hideous dealt different flaws and proportions jitter — *HEADS — SHAPE ONLY*
- OI-407 Cached figure not rebuilt on birthday or trait change until key recomputed — *HEADS — SHAPE ONLY*
- OI-426 BODY AUTHORITY leftovers (fights, drift blinds, fade/hold) (partly fixed) — *BUG BATCH 11-15 AFTERNOON*
- OI-560 King's seat can be under-reserved on Count start (population_engine vs generate_rulers) — *SITES, WORKS, WALLS AND THE CASTLE BY ITS TOWN*
- OI-611 Routing souls to fallen or burnt Structure by id ungated (partly fixed) — *TOWN GROWTH AND DECAY*
- OI-638 v1 forge-raised building blob lacks angle field — *TOWN LAYOUT v2 — B2 wired the server*
- OI-640 set_plot_state file write can race layout generation callers — *TOWN LAYOUT v2 — B2 wired the server*
- OI-646 Mid Field City on greyrockgard bench had City Hall unplaced — *TOWN LAYOUT v2 — B2 wired the server*
- OI-696 Idle NPC door steps outside follow lane skip stolen_key_entry — *INN & ARRIVAL*
- OI-698 Town hall and castle guest chambers lack is_inn_bed_room client handling — *INN & ARRIVAL*
- OI-727 Sign reading restricted to front face; 7 m range and interiors unchecked (partly fixed) — *TOWNS M2 + M6*
- OI-740 Burgess loan succession and petition_letter debt wording gaps — *TOWNS M2 + M6*
- OI-745 Legacy customs landings without evaded flag and missing officer probe — *TOWNS M2 + M6*
- OI-777 Street earshot reads spot_map now, fallback and city cost unmeasured (partly fixed) — *TOWNS — THE MISSING PIECES*
- OI-812 Reeve house peopling gaps at seat birth, post-death mint, older worlds (partly fixed) — *LIVING TOWNS*
- OI-977 FX1 leftovers: tick_engine town loop still drops rite cast into away (stocks catch-up home restoration resolved in Epic 2.5 Wave 1) — *LIVING TOWNS*
- OI-1035 Cloth picker shows counter-wide forbidden list; empty counters still sell — *LIVING TOWNS*
- OI-1097 Town rites notables list lags up to a week before re-read — *LIVING TOWNS*
- OI-1098 Thin rite hosts take OPINION/TRUST edges but word_spread ignores them — *LIVING TOWNS*
- OI-1124 City raise step latency, night arrival look, and arrival spawn position (partly fixed) — *LIVING TOWNS*
- OI-1127 Lord's company in a town: ride_home, take_road_home, tail, LIMIT 80 (partly fixed) — *LIVING TOWNS*
- OI-1156 Beds for the company at inns: booking quote, _social_room, unbooked members (partly fixed) — *LIVING TOWNS*
- OI-1221 Reeve office key collision and seat_stamped household minting (partly fixed) — *LIVING TOWNS*
- OI-1261 Yearly choosing of the reeve leftovers (partly fixed) — *LIVING TOWNS*
- OI-1308 Towns outside seat county raise_town and prestaff leftovers (partly fixed) — *LIVING TOWNS*
- OI-1325 Shop names propagation and Temple quarter leftovers (partly fixed) — *LIVING TOWNS*
- OI-1334 The town street crowd placement and market-spot leftovers (partly fixed) — *LIVING TOWNS*
- OI-1358 Day of rest (WP-H) shut-shop, Sunday-rest, and review leftovers (partly fixed) — *LIVING TOWNS*
- OI-1387 Argon 11-10 round-three unacted review findings (partly fixed) — *LIVING TOWNS*
- OI-1395 Argon 11-09 finding: _street_home_sweep writes Structure id location — *LIVING TOWNS*
- OI-1401 Argon 11-10 afternoon review unacted items — *LIVING TOWNS*
- OI-1614 Lord leave/go command to a rider on road still runs walk-out lanes — *THE VERB FENCE*
- OI-1616 Bracket lane fallback plays [gaze at X] every time without held-look check — *THE VERB FENCE*
- OI-1655 Prompt editor preview limits and module-attribute swap race condition — *PROMPT EDITOR v2*
- OI-1670 Client stale-state strip edges after cut-in hold break or Not now — *FADE TO BLACK ON REQUEST*
- OI-1682 Arm-wrestle challenges at bystander dropped as "outside" instead of draw-in — *CONSENT IN THE TALK + CALL THE PAGE + SEND HOURGLASS*
- OI-1699 Routine acts omitted from _LEDGER_ROUTINE so NPCs don't see repeats — *BUG INBOX 11-07*
- OI-1742 Sterile husband does not piece non-paternity from his own sterility — *PATERNITY*
- OI-1793 Against Nature blackmail leverage and descriptions lack audience faith check (partly fixed) — *BUG INBOX 11-04 evening*
- OI-1799 Chancellor evening digest omits how many cases he took for moot — *BUG INBOX 11-04 evening*
- OI-1817 One-night, seeker departure, and loan grace clocks do not freeze while letter rides — *MATTERS BY LETTER*
- OI-1875 Audit other origin=instrument letters for fogged names at sealing — *BUG INBOX 11-03 evening*
- OI-1883 Thwarted company blackmail walk-up does not fall back to letter or private ambush — *BUG INBOX 11-03 batch*
- OI-1890 Ex-spouse with leftover Household or Knight role lists until seekers.step_day (partly fixed) — *BUG INBOX 11-03 batch*
- OI-1892 Hawise silent walk-up capped at 30s; local-avoidance waypoint stall unproven (partly fixed) — *BUG INBOX 11-03 batch*
- OI-1915 Divorce decree gaps: piety refund, stand-in crier, cleric paths, early cue spend — *bf1103b — the 11-03 triage follow-ups — leftovers*
- OI-1923 One-sided toddler edge memories cover only player-child pairs — *bf1103b — the 11-03 triage follow-ups — leftovers*
- OI-1931 Bearer digest picks away officers and lacks live-model smoke; base reds fixed (partly fixed) — *bf1103b — the 11-03 triage follow-ups — leftovers*
- OI-1957 Mill drive read once on building entry not updated mid-visit — *THE MILL SLICE — client leftovers*
- OI-2026 NPC lines between door click and room step reached box unprovenly — *BUG INBOX 10-31 batch*
- OI-2030 pose_book no longer picks chair/table for rest; free-floor rest remains (partly fixed) — *BUG INBOX 10-31 batch*
- OI-2032 Direct press paths omit witnesses and shire/church courts summon none — *BUG INBOX 10-31 batch*
- OI-2036 Failed night ambush trigger wakes sleeping lord for nothing — *EPIC C2 — plots in the player's keep — leftovers*
- OI-2042 Informer warning to an NPC whose hunt gives up is dropped (bugs-1129c skipped: no way exists to warn an NPC; how it should land is a design call) — *EPIC C2 — plots in the player's keep — leftovers*
- OI-2043 Waiting informer not pinned at door during busy petitioner arrival — *EPIC C2 — plots in the player's keep — leftovers*
- OI-2049 Poison struck mid-jump resolves doom one day late — *EPIC C4 — off-screen court plots — leftovers*
- OI-2074 Off-screen betray plots lack weekly recruit and leak step — *EPIC C8 — depose plots and betrayal — leftovers*
- OI-2080 Multi-day clock jump under siege spends betrayed gate headlessly — *EPIC C8 — depose plots and betrayal — leftovers*
- OI-2120 P4 UI and petition directives finished; prisoner guard and hook save remain (partly fixed) — *MARRIAGE UNDER STRAIN - open items*
- OI-2121 P3/P4 chips done; P1 attendants, return-visit copy and border slip remain (partly fixed) — *MARRIAGE UNDER STRAIN - open items*
- OI-2149 Keep rooms retain dead lord's name after succession (bugs-1129c skipped: room names are stored at build; renaming needs a design safe for store) — *THE HEIR*
- OI-2173 Argon minors: sowing jump, age_cohorts, capsules, geld, court miser, npc_debt (partly fixed) — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2175 virtues._flip_once vs jump, door_engine canned line, Arrivals gate (partly fixed) — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2182 Raid ultimatum composer offers chest terms; war_field._apply_outcome war_state overwrite risk (partly fixed in Epic W1: stamped-raid peace_terms now expose raid_loot & cap defender gold at cap_x=12000) — *WORLD TITLES — leftovers*
- OI-2369 Unidentified mint path creates LOCATED_IN without home_id; healed by runtime doctor (bugs-1129c skipped: one path fixed (_insert_member stamps home_id); unproven it is the onl) — *PROBE FIXES 10-27*
- OI-2370 Northwatchmoor road network fragmented into 13 pieces in world-gen — *PROBE FIXES 10-27*
- OI-2372 roll_facial_hair stamps adult beard style on children; readers unverified beyond beard_of — *PROBE FIXES 10-27*
- OI-2517 Thin soul's chosen dealt past preserved on enrichment; extra past deeds still dropped (partly fixed) — *DRAMA ARCS - Stage S*
- OI-2528 Forge lone two-way deeds get no rolled knowers (and eager sheet prose lacks them) — *DRAMA ARCS - round 7*
- OI-2537 In-play mints born after ~1050 lose two-way traits due to 1065 cap — *DRAMA ARCS - round 7*
- OI-2542 _ondemand_write drops sentences of a thin soul's second dealt past deed — *DRAMA ARCS - round 7*
- OI-2620 Scene memory does not stamp witnessed deed_id onto MemoryNode — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2644 station_role callers without conn still read stale role list — *Station follows the title — built 2026-10-19*
- OI-2654 Heir council transfer uses top title only when titles split — *Station follows the title — built 2026-10-19*
- OI-2656 Stray LIMIT 1 queries without ORDER BY or alive check (partly fixed) — *Station follows the title — built 2026-10-19*
- OI-2670 Seated councillor walking to council hall is not marked busy (bugs-1129c skipped: needs busy vs goto-paused split across ~10 callers (design)) — *The council sits without you — leftovers*
- OI-2684 Canned "my lord" intrusion fallback lines aimed at female player (partly fixed) — *Bug inbox 2026-10-21 overnight — leftovers*
- OI-2686 Walk-up with failed opener leaves soul mute in client — *Bug inbox 2026-10-21 overnight — leftovers*
- OI-2757 Debt petition respite does not pause monthly OWES_DEBT collection (bugs-1129c skipped: debt part fixed (granted respite pauses monthly collection); advanceme) — *Matters epic*
- OI-2761 Ad-hoc sitting walk-out fallback and settled matter shown in strip — *Matters epic*
- OI-2803 Player typed command with leave + named place still resolves as avoid — *Playtest switches + dismissal / self-word return fixes*
- OI-2826 Game over mid-span stops via lord_dead wake but lacks game_over field/UI case (partly fixed) — *The Span — the Intent, Turning and Chronicle books + househo*
- OI-2840 Ally levy/knights, front vignette, and vassal/silent calls (partly fixed) — *Realm statecraft WAVE 3 — marriages, alliances, the ruler AI*
- OI-2860 Worldgen doubled realm styles in TitleNode.name needs doctor (partly fixed) — *Realm statecraft WAVE 2 — the orchestrator's gate notes*
- OI-2920 Recall on road out turns officer from nearer end, not exact point — *Realm statecraft W2-F — missions both ways*
- OI-3014 Vassal view of liege war reads true ratio instead of perceived_ratio — *Realm statecraft wave 2, phase B — realm knowledge*
- OI-3036 titles.transfer and proclaim_empire deed descriptors undispatched (partly fixed) — *Military options*
- OI-3038 Discovered forge_pretext pins no KNOWS_RUMOR (bugs-1129c skipped: needs a new drama event kind + its narration (decision/voice)) — *Military options*
- OI-3064 expenses_est is 0 until the sweep first writes it (bugs-1129c skipped: a wage-only estimate was wrong (the panel subtracts retinue/debt/porti) — *Finances II — "Money Means Something"*
- OI-3066 Economy book (i) cards and Flash's unverified finance reads (partly fixed) — *Finances II — "Money Means Something"*
- OI-3093 The lord's first morning opening of the books (partly fixed) — *Finances II — "Money Means Something"*
- OI-3097 Couriers and the word leftovers (partly fixed) — *Finances II — "Money Means Something"*
- OI-3133 Elbow beat chips and delivery-latch for pending_ask (partly fixed) — *Finances II — "Money Means Something"*
- OI-3154 Merchant trains pay tolls and raise_toll motion (partly fixed) — *Finances II — "Money Means Something"*
- OI-3166 10-12 live test finance findings and day-tick slowdown (partly fixed) — *Finances II — "Money Means Something"*
- OI-3182 Oversized dialogue prompt fallback and 400 retry (partly fixed) — *Next epics the user has asked for*
- OI-3219 Caught in the act witness lane leftovers (C3) (partly fixed) — *Next epics the user has asked for*
- OI-3227 Council walk-out table handoff and ad-hoc sitting node (partly fixed) — *Next epics the user has asked for*
- OI-3229 Player catching NPCs red-handed wired to crime/justice mechanics (partly fixed) — *Next epics the user has asked for*
- OI-3340 Crimes and Punishment post-merge review open items (partly fixed) — *Next epics the user has asked for*
- OI-3392 Bribed witness silence persistence on KNOWS_DEED (partly fixed) — *Seekers, the knock, trespass and the lord's own charge*
- OI-3454 Enriched townsfolk keep traitless clothes and _VIRTUAL cache omits traits — *Clothes*
- OI-3457 station_of callers omit faith for non-Christian clergy — *Clothes*
- OI-3504 sess.bed_rolled_with not persisted across save/load — *Intimate poses*
- OI-3526 Carried attempt outcome on silent bystander lost when talk closes — *Deeds, parley and bodies*
- OI-3528 NPC bribes coin transfer and player-aimed haggle or bribery lane (partly fixed) — *Deeds, parley and bodies*
- OI-3532 Body in-room moves reach transcript with remaining gaps (partly fixed) — *Deeds, parley and bodies*
- OI-3557 Transcript stamps player true name in ordinary talks with strangers — *Doors*
- OI-3589 Picked HEIGHT in wizard has no family window — *Overnight batch 2026-09-29*
- OI-3594 Realm doctor families roll first-glance attraction before skin pass — *Skin line*
- OI-3598 Backfill and non-forge sheets not founder-settled for skin line — *Skin line*
- OI-3649 Shared Kuzu connection explicit transaction hazard across engine modules — *Shared-connection transactions*
- OI-3670 Prestaffed keep gets zero station edges or below-stairs bonds — *Keep first visits*
- OI-3683 Exposed opening affair does not populate secret_store known_to or NPC knowledge (partly fixed) — *Opening hook*
- OI-3687 NPC-to-NPC affair hidden on dossiers outside secret/deed memory (partly fixed) — *Opening hook*
- OI-3701 Bite on already-Wounded soul hides bite-at-throat card — *Vampires*
- OI-3706 Sun check skipped across war field and journey arrival clock jumps (partly fixed) — *Vampires*
- OI-3808 Idle soul memories stored in third person; STM dedupe fixed (partly fixed) — *Idle prompt v2*
- OI-3816 Zero feeling indistinguishable from missing edge in read_of (bugs-1129c skipped: needs get_relations to return None for a missing edge; 36 read_of call) — *Idle prompt v2*
- OI-3847 ensure_soul model call still runs synchronously in scene BUILD half — *The conductor, phase 1*
- OI-3875 level_up_child omits outlook_rolled; temperament.backfill misses childless-ruler heirs (bugs-1129c skipped: part a fixed (level_up_child sets outlook_rolled); backfill for childl) — *The conductor, phase 1*
- OI-3879 Dealt ruling-house soul physique sheet ignores physical traits — *The conductor, phase 1*
- OI-3968 Pulse-delivered lanes omitted from _lanes_afoot see 20s latency — *The conductor, phase 2: the league in rounds*
- OI-3982 Occupancy names in _awake_others_in_room unmasked by viewer knowledge — *Intimacy and lovers are deeds*
- OI-3989 Past-hour reconstructions ignore favourite's night bed — *Separate chambers + the favourite's bed*
- OI-4011 Non-whispered _body_deeds lines never reach bystanders in witnessed — *The room sees hands, even under a whisper*
- OI-4016 NPC touch now stirs desire (caress/stroke) but lacks unwanted-hand stress (partly fixed) — *The room sees hands, even under a whisper*
- OI-4034 Quit mid-date now honors rolled bed; final meeting still deferred (partly fixed) — *Overnight 10-06*
- OI-4036 Courtship begin_arc _close_kin misses affinal kin (wife vs sister) (bugs-1129c skipped: barring affinal kin from courtship is a design call) — *Overnight 10-06*
- OI-4202 Include earned-familiarity knowers in lord hidden-trait dossier tags — *Playtest 10-04 b + action surfaces*
- OI-4210 File session_history beat / caught handling on failed Draw steel — *Playtest 10-04 b + action surfaces*
- OI-4228 Fence running drama-thread beats pre-consummate and pass minor flag outside parley roster (partly fixed) — *Holds and the minor fence*
- OI-4270 Fix JourneyBar canvas focus loss after button click and Isolated Monastery village spacing (partly fixed) — *County Atlas*
- OI-4306 Finish forge determinism for town layouts (Pass 2 road_edges already fixed) (partly fixed) — *Settlement setting*
- OI-4418 Unattributed 3-minute freeze on first visit into keep — *Older open threads*
- OI-4478 Inn live smoke findings (0-coin patrons, dice catch prompt, taproom sleep) (partly fixed) — *Living Inn*
- OI-4629 King start flattens _root_anchor_map so sprinkle reaches whole realm — *The lord's lover pool and acquaintances*
- OI-4650 Spymaster secret still learned evidence on due_day — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4652 Killer name upgrade by plain told partly fixed (partly fixed) — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4684 Bare in-play placeholder enriched later re-rolls hidden traits — *Deed reactions — future epics the user asked to log*
- OI-4710 CONVERSION V3 UI and prompts done; apostasy wiring still open (partly fixed) — *CONVERSION - open items*
- OI-4738 Jealousy scar ledger is in-process only across restarts — *JEALOUSY - open items*
- OI-4739 Unknown doers add no jealousy heat from deeds — *JEALOUSY - open items*
- OI-4740 Standing co-wife evidence drops at 3 years; grievances wives-only — *JEALOUSY - open items*
- OI-4775 Stale body index across 2-year age bands; physique invalidation fixed (partly fixed) — *People in the game*
- OI-4788 garments/fit.py:95 RuntimeWarning invalid value in multiply (bugs-1129c skipped: cause found (_boundary_distance inf x 0 weight = NaN at fit.py:95); fi) — *People in the game*
- OI-4832 Castle v12 re-emit leaves dangling room refs and away residents un-bedded — *One castle, inside and out - Phase A1 lofts*

## Probes and cleanups (121)

- OI-366 Joined castle river level_m from own site plan untested vs town ground — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-373 castle_grounds._site_lots compares joined lot doors with gatehouse median, not town gate — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-410 Old <key>.glb files never deleted after BAKE_VERSION bump — *HEADS — SHAPE ONLY*
- OI-413 head_shape_sheet.py renders sample souls from raw sheets without derived face/flaws — *HEADS — SHAPE ONLY*
- OI-585 Seed #3 failures in town_castle_joint_probe outside default 3 seeds — *SITES, WORKS, WALLS AND THE CASTLE BY ITS TOWN*
- OI-613 render_ride.reeve_lines docstring says 2 lines, can return 3 — *TOWN GROWTH AND DECAY*
- OI-680 booked_guest_pass safety net can be retired once sync_keys holds — *INN & ARRIVAL*
- OI-712 Service panels, voyage bar, and learned directory untested in browser/zoom 2 — *TOWNS M2 + M6*
- OI-747 world_settlement_learn computes own-realm check on refusal path — *TOWNS M2 + M6*
- OI-748 town_character.of() open-transaction hazard documented only, not enforced — *TOWNS M2 + M6*
- OI-1049 Bath and alms client wedges typechecked but never run in client — *LIVING TOWNS*
- OI-1099 Town rite chip, calendar entry, and letter untested against live model — *LIVING TOWNS*
- OI-1115 Living towns branch never human-played; five UI edits not re-run in client — *LIVING TOWNS*
- OI-1385 Intermittent world_clock_probe crash on locked iron door — *LIVING TOWNS*
- OI-1427 Re-run town_live_smoke S5a with live LLM — *THE SHOP INSIDE THE SHOP*
- OI-1557 Half-day kin-alive minute cache and stale house-move memo — *THE HALF-DAY*
- OI-1592 Bracket-lane [approach] omits target id, near-guard, and placement write — *GROUNDING*
- OI-1609 Nine weekly fake-turn probes awaited weekly tier after verb fence — *THE VERB FENCE*
- OI-1611 Optional per-guard fenced-lane assertions in verb_fence_probe/guard probes — *THE VERB FENCE*
- OI-1642 Prompt editor tabs still read-only (tables, shared parts, compositions) — *PROMPT EDITOR v2*
- OI-1650 Prompt constants not yet registered in Prompt Editor v2 — *PROMPT EDITOR v2*
- OI-1671 "Not now" leaves fade_flow._pending set server-side until overwritten — *FADE TO BLACK ON REQUEST*
- OI-1681 Placeholder wording on OFFER_LAPSED_LINE in parley_turn.py — *CONSENT IN THE TALK + CALL THE PAGE + SEND HOURGLASS*
- OI-1704 PDA bystander reaction pending job and cooldown live in memory only — *BUG INBOX 11-07*
- OI-1720 Compare war_probe shard timing against b8ca9e65 and profile if slower — *VISITS FOLLOW-UPS / DECISION LEDGER / CASTLE-BEDS*
- OI-1758 Keep idle-engine paternity lane (_PAT_*) lacks a scenario_harness probe — *PATERNITY*
- OI-1803 Known-hidden-trait dossier memory lacks an end-to-end probe — *BUG INBOX 11-04 evening*
- OI-1838 Run live LLM smoke for letter reply feelings field — *BUG INBOX 11-04*
- OI-1852 probe_finances sections H..M still restore by columns instead of file copy — *BUG INBOX 11-04*
- OI-1878 Two letter ETA estimators (courier_days vs estimate_days) and unestimated replies — *BUG INBOX 11-03 evening*
- OI-1896 Earlier --changed run war_probe and outfit_values_probe reds already resolved (partly fixed) — *BUG INBOX 11-03 batch*
- OI-2031 Older officer walk-ups still bypass matters route; setChips disabled/title unused — *BUG INBOX 10-31 batch*
- OI-2039 plot_keep_live_probe covers end-scene/informer offline; live LLM recruit untested (partly fixed) — *EPIC C2 — plots in the player's keep — leftovers*
- OI-2071 Player depose plot auto-picks first eligible claimant without UI choice — *EPIC C8 — depose plots and betrayal — leftovers*
- OI-2076 can_strike_now skips depose readiness check so strike chip answers late — *EPIC C8 — depose plots and betrayal — leftovers*
- OI-2079 plot_leaks skips recomputing depose plot strength when member withdraws — *EPIC C8 — depose plots and betrayal — leftovers*
- OI-2119 P6 UI and Sisters/atheism lore finished; atheist secular routes remain open (partly fixed) — *MARRIAGE UNDER STRAIN - open items*
- OI-2127 Lord shire trial-by-combat chip built but untested in shire_court_turn_probe — *THE FIGHT, WOUNDS AND SICKNESS*
- OI-2146 Swearer oaths, heir first talk and child council unexercised with live LLM — *THE HEIR*
- OI-2154 journal_item.read duplicates player_api journal query and _family_of — *THE HEIR*
- OI-2171 council_engine._let_go_of per-call finance state loading (daily-pass perf largely closed in `daily-pass-perf`, 2026-12-04; long-tail above) — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2174 Probe/engine gaps: treaty ransom check, eyeshot/masked caps, cell_block, R4g — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2183 war_probe failures on fresh world northwatchmoor-bfa082 (partly fixed) — *WORLD TITLES — leftovers*
- OI-2184 Fresh-world weekly reds need fresh_fixtures minting instead of SKIP (partly fixed) — *WORLD TITLES — leftovers*
- OI-2226 NPC officer_missions folk-flagged costs not traced in ruler_ai — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2249 Knighting dubbing feast and holy-day revels remain free ambience beats — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2291 balance_sim wrapper functions use fixed-arity signatures — *MACRO ECONOMY — NPC realms that go broke, get rich, rot and *
- OI-2294 probe_finances _fin_restore does not restore TitleNode.military_strength — *MACRO ECONOMY — NPC realms that go broke, get rich, rot and *
- OI-2362 Unmet rival rules fixed; minor one-way dismissal rival edge and unmasked sheet endpoint left as-is — *PROBE FIXES 10-23*
- OI-2371 virtues._flip_once process-memory memo vs real N-day catch-up unmeasured — *PROBE FIXES 10-27*
- OI-2373 presence_seed.seed_structure_presence re-runs castle pass when soul is outside keep rooms — *PROBE FIXES 10-27*
- OI-2383 Phantom checker cannot catch wrong 3rd positional binding into purse.balance econ_st — *KNIGHTS II*
- OI-2409 Verify remaining council reload, quorum, and pastime-cut edge cases (partly fixed) — *BUG BATCH 10-21 EVENING*
- OI-2410 Prune or re-home unreachable door_engine.try_intercept — *BUG BATCH 10-21 EVENING*
- OI-2463 Beneficiary rules omitted for bribery and brawl for lack of mint data — *DEED REACTIONS P1 — the stance, the rules decider, the echo*
- OI-2495 Add HTTP scenario and live LLM smoke for reaction_lane — *DEED REACTIONS P2 — the mind lane*
- OI-2602 main.py _dynasty_of and _house_of still slice parts[2:] off name — *HERALDRY — seals and shields*
- OI-2661 bulk_reads ctx.titled query lacks alive check — *Station follows the title — built 2026-10-19*
- OI-2763 Link calendar deadlines to their docket matters via sovereign:open-matters — *Matters epic*
- OI-2764 Switch finance_sweep and matters from justice_engine private helpers to public wrappers — *Matters epic*
- OI-2766 Delete orphaned /api/drama/act endpoint & BackendAPI.dramaAct (partly fixed in Epic W1: unreachable HUDBar.renderWar deleted) — *Matters epic*
- OI-2796 lover_child_probe flaky under parallel suite load — *Open Country L2*
- OI-2852 Wave 2 suite gate note: re-time lifecycle_probe alone — *Realm statecraft WAVE 2 — the orchestrator's gate notes*
- OI-2899 Playwright probes hud-probe / portrait-probe updated but not run — *Realm statecraft W2-G — the Rulers, Council and Prisoners wi*
- OI-2985 '[post] mint failed ... duplicated ltr_' noise in war_probe shards — *Realm statecraft wave 1*
- OI-2993 Long-run probe issues: OCCUPIED_BY crash and duplicated ltr_ key — *Realm statecraft wave 1*
- OI-3037 Chancellor 7-day audit runs separate loop from officer_missions — *Military options*
- OI-3156 Loan default abbey piety, debt casus, and neighbour muster favour placeholders — *Finances II — "Money Means Something"*
- OI-3158 Add loan columns to OWES_DEBT edge table — *Finances II — "Money Means Something"*
- OI-3393 Knock skips errand bearers in _stage_arrival — *Seekers, the knock, trespass and the lord's own charge*
- OI-3395 Listener checks live awake count rather than last spoken aloud — *Seekers, the knock, trespass and the lord's own charge*
- OI-3398 Bribe and accuse {matter} uses crime word instead of deed sentence — *Seekers, the knock, trespass and the lord's own charge*
- OI-3404 Accepted NPC walk proposal targets room centroid only — *Walk together, by consent*
- OI-3437 Appointment answer pulse-tick reveal is not persisted across reload — *Calendar and appointments*
- OI-3440 Appointment purpose over 140 chars returns FastAPI default 422 list — *Calendar and appointments*
- OI-3449 Stale hundred court loading hint in hints.ts — *Calendar and appointments*
- OI-3463 Dead change_clothing slot in dialogue generation return tuple — *Clothes*
- OI-3465 Remove unused curated prose generators in portrait.py — *Clothes*
- OI-3506 Non-member _hs_h.settle in parley_turn runs after act loop — *Intimate poses*
- OI-3508 __sovereignBinds.stage hook lacks moved_by parameter — *Intimate poses*
- OI-3509 Remove redundant HeldPairMoved cast in InteriorTier.ts — *Intimate poses*
- OI-3545 Page-at-the-door live smoke phases 1-6 failure on worldtick-clock — *Doors*
- OI-3566 Caught-confront opener path in /api/room lacks dedicated probe (partly fixed) — *Doors*
- OI-3586 reconcile_prose_to_sheet misses synonyms, adverbs and body_shape prose — *Overnight batch 2026-09-29*
- OI-3607 Female anchor husband age-16 paternity check gated to custom families — *Kin ages*
- OI-3666 prestaff misses short direct walks, NPC journeys and homeless spotlights — *Keep first visits*
- OI-3691 Exposed opening hook rarity across offline forges (partly fixed) — *Opening hook*
- OI-3709 vampire_scenario.py duplicates PERF_MODES llama-server flags — *Vampires*
- OI-3790 Gunnora swap prompt 20-replay test not run — *2026-09-30 batches*
- OI-3791 Orphaned /api/parley/allow_join endpoint has no caller — *2026-09-30 batches*
- OI-3818 Scene pacing per-minute gate removed; still one line per pulse (partly fixed) — *Idle prompt v2*
- OI-3824 Prompt editor idle preview uses mock text and lacks choice tabs — *Idle prompt v2*
- OI-3843 HTTP scenarios not re-run after conductor pipeline change — *The conductor, phase 1*
- OI-3862 Seven probes still call live llama-server despite SOVEREIGN_NO_LLM=1 — *The conductor, phase 1*
- OI-3870 war_probe gate sections slowness optimization note — *The conductor, phase 1*
- OI-3885 siting_probe e2e village spacing -j 12 flake watch — *The conductor, phase 1*
- OI-3974 HTTP scenarios need re-run and update for league rounds (partly fixed) — *The conductor, phase 2: the league in rounds*
- OI-4045 Delete retired /api/scene/listen no-op endpoint when safe — *The conductor, phase 3*
- OI-4047 Run re-pointed scene_thin_live_smoke.py against live llama and world (partly fixed) — *The conductor, phase 3*
- OI-4052 Drop unused live scene branch from drama_engine.ambient_for_room — *The conductor, phase 3*
- OI-4092 Gate scene close fire_reckoning via defer_while_parley during multi-person parley (partly fixed) — *The conductor: the multi-person parley gate*
- OI-4105 Confirm InteriorTier.playTurn / __sovereignSay debug path and route or delete — *10-05 playtest fixes*
- OI-4188 Move remaining pure-read endpoints (floor_doors) to reader Kuzu connection (partly fixed) — *Room-change churn*
- OI-4206 Route felt/witness crime directives through outcome_directive instead of system_extra — *Playtest 10-04 b + action surfaces*
- OI-4223 Add Playwright spec for holds and clarify hand-partner room-change behaviour — *Holds and the minor fence*
- OI-4291 Move remaining name-suffix readers (household_generator, justice_engine, RoutePlannerPanel) to stored kind (partly fixed) — *Settlement setting*
- OI-4303 Name each connected sea/lake body once instead of per Voronoi cell — *Settlement setting*
- OI-4364 Fix idle_live_smoke nudged talk closing immediately on resolve walk — *Probe audit*
- OI-4367 Fix deed_live_smoke S7 dawn council-hour refusal before lie_together offer — *Probe audit*
- OI-4389 Audit remaining node table CREATEs for runtime None STRING parameters — *Kuzu null-insert guard*
- OI-4506 Coin-site inventory for migration to db/purse.py (partly fixed) — *Living Inn*
- OI-4659 Daily-pass events feed journey gate lacks probe; demo_journey debug path — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4693 Bare Herald role still keys as courier in ROLE_SYNONYMS — *The herald*
- OI-4705 seek_belief_probe B9 flakes under --tier core -j 8 — *Deed reactions epic - the gate*
- OI-4722 Conversion and FAITH_FLIGHT_RATE unmeasured over multi-year span — *CONVERSION - open items*
- OI-4762 No bake during world-gen and readiness uses 4 s poll — *People in the game*
- OI-4777 Palette side channel via wearing() instead of PersonSlot.wear argument — *People in the game*
- OI-4779 TRIM_IS_MAIL hardcoded in style.ts instead of trim_fabric extra — *People in the game*
- OI-4789 Scratch left outside repo in Documents/sovereign-envs/scratch/ — *People in the game*
- OI-4790 People-look merged; bake worker inputs untracked and enabled() lacks kit check (partly fixed) — *People in the game*
- OI-4814 F8 bug reports miss Babylon Logger console output — *People in the game*

## Needs your decision (67)

- OI-489 Castles and keeps still take '<County> Castle': should castles have own names? — *BUG BATCH 11-15*
- OI-514 Nobody locks a chamber behind them; 'last one out with key locks up' unbuilt — *DOORS — loose ends*
- OI-554 castle_tier reads player Duke/King own seat as Count's; decide with user — *SITES, WORKS, WALLS AND THE CASTLE BY ITS TOWN*
- OI-596 User ruling needed on raised town prospering rule (choice 1) (partly fixed) — *TOWN GROWTH AND DECAY*
- OI-1044 Lord's street walk across square costs too much clock time — *LIVING TOWNS*
- OI-1276 Render ride and render day user review and settled rules — *LIVING TOWNS*
- OI-1380 Day-one dearer bread prices for user review — *LIVING TOWNS*
- OI-1425 Shop counters sell at all hours even when keeper sleeps — *THE SHOP INSIDE THE SHOP*
- OI-1602 Decide after playtest whether E4B heart movement rate is right — *THE VERB FENCE*
- OI-1698 Ymma "bored of Orm" vs "infatuated with Orm" bug report — *BUG INBOX 11-07*
- OI-1775 Same-sex marriage for Sisters of the Moon deferred by user — *BUG INBOX 11-04 evening*
- OI-1827 Design needed for deliberate close-the-borders ruler order — *LETTERS + THE SPAN, 11-05 batch*
- OI-1843 Design decision: can a Dame knight become lady of the keep — *BUG INBOX 11-04*
- OI-1846 UI choice: should heard hall cases remain visible read-only in Before You — *BUG INBOX 11-04*
- OI-1908 Design choice: is steward focus read only from player top title — *BUG INBOX 11-03 batch*
- OI-1966 Server mill race done; guarded re-mint for old mills undecided — *THE MILL SLICE — client leftovers*
- OI-1995 E4B restored as Fast model; post-playtest choice vs Qwen remains (partly fixed) — *SLOW CARDS*
- OI-2004 --cache-ram 0 landed; llama-server hung-request restart watchdog awaits approval (partly fixed) — *SLOW CARDS*
- OI-2061 Raids split and re-baselined; raid pace approval remains open (partly fixed) — *WAR PACING — war_probe[5/5] red on the base too*
- OI-2148 Swearing refusal weights need playtest tuning on normal worlds — *THE HEIR*
- OI-2166 Tune FALLEN_DEAD_SHARE and knight banner deaths on seat county — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2172 Food mill/no-mill tuning, seed cap, empty county settlers (partly fixed in Epic W1: manpower.SACKS_PER_FIELD_HAND synced to 20.0) — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2201 Lords' share of rich county: multure/charter/survey landed; bread tax fallback pending sim (partly fixed) — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2217 Render modifiers redistribute from commons purse; decide productivity vs take after sim — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2368 Round hall-and-tower keep waives gaol; user decided to leave for now — *PROBE FIXES 10-27*
- OI-2401 Decide whether worthy guard martial bar stays seasoned or moves to veteran — *KNIGHTS EPIC*
- OI-2406 Decide whether overworld land clicks open county card or descend directly — *BUG BATCH 10-21 EVENING*
- OI-2439 Dead arranging ruler voids unsealed contract instead of passing to heir — *DEED REACTIONS P3 — contracts: the betrothal flow, appeals, *
- OI-2533 Decide whether thin townspeople should be mixed/ranked first in lone two-way deals — *DRAMA ARCS - round 7*
- OI-2568 Watch whether +-12 trait synergy reads too strong in play — *ESTEEM FLAGS — envy and admiration by deeds*
- OI-2650 Empty crown seat assesses geld with no letter and auto-grants licences — *Station follows the title — built 2026-10-19*
- OI-2696 Lord has no deed-dealt memories at world-gen — *Bug inbox 2026-10-20 — leftovers*
- OI-2697 Deed lines mix first-person and second-person voices in Deeds list — *Bug inbox 2026-10-20 — leftovers*
- OI-2699 The Court window design overlapping Council and People I Know — *Bug inbox 2026-10-20 — leftovers*
- OI-2775 Second concurrent war summons is dropped rather than queued — *A count's liege answers to a king*
- OI-2801 Scene queue active; decide whether to keep or restore CAP_SELF_ORDERS — *Playtest switches + dismissal / self-word return fixes*
- OI-2836 Confirm or veto wave 3 build design decisions — *Realm statecraft WAVE 3 — marriages, alliances, the ruler AI*
- OI-2838 'His steward is building' fades by year 6 — *Realm statecraft WAVE 3 — marriages, alliances, the ruler AI*
- OI-2954 Overruled prisoner_fate motion charges an officer's regard (partly fixed) — *Realm statecraft W2-E — the dungeon*
- OI-3018 Kin of a ruler are not REAL by blood; decide if family opens ledger — *Realm statecraft wave 2, phase B — realm knowledge*
- OI-3031 Balance people garrisons vs roads on wealthy seat counties — *Military options*
- OI-3054 Steward works_auto ('pick') and corvee food dock playtest review (partly fixed) — *Finances II — "Money Means Something"*
- OI-3139 Allow player to withhold loan payment — *Finances II — "Money Means Something"*
- OI-3162 Count base retinue quota is one knight vs two in plan — *Finances II — "Money Means Something"*
- OI-3402 One-hand-in-one-hand pose subtlety awaits user judgement — *Walk together, by consent*
- OI-3433 Appointment night check ignores duration_min — *Calendar and appointments*
- OI-3461 Consider shorter describe_outfit form for LLM prompts — *Clothes*
- OI-3510 Lap facing away is gated TENDER instead of intimate — *Intimate poses*
- OI-3514 Street figures float outdoors in SettlementTier by design — *Deeds, parley and bodies*
- OI-3637 With blank tastes, lover of lover's child ignores age gap — *Wizard book*
- OI-3716 Rumour clocks set on murder/bite while gossip lane is shut — *Vampires*
- OI-3732 In-play NPC lover sites use separate thresholds from forge 80/40 rule (partly fixed) — *Forge lovers*
- OI-3813 First glance fires on meeting rather than sight — *Idle prompt v2*
- OI-3829 Flirt bar_lover decided and fixed; playtest feel watch remains (partly fixed) — *Idle prompt v2*
- OI-3887 Kept prose lanes under deed contract law 1 (bed_referee now gone) (partly fixed) — *The conductor, phase 1*
- OI-3960 Urgent extra turn excludes council one-on-ones; user must decide — *The conductor, phase 2: the league in rounds*
- OI-3965 Tune ROUND_MIN = 10 and FEET_MS = 6000 by playtest — *The conductor, phase 2: the league in rounds*
- OI-4107 Persist _FEEL_DAY_NET daily feelings tally in save snapshot if needed — *10-05 playtest fixes*
- OI-4129 Tune or replace WALK_TOPUPS_PER_SCENE and same-name room guard — *Scene walk*
- OI-4149 Decide whether lord's Leave us should bind other people's attendants — *10-01 playtest fixes*
- OI-4447 Board, toast, loaded dice, plain dress, recognition decisions to review (partly fixed) — *Living Inn*
- OI-4623 Chaperone crime recording for ages 13-15 deferred by user — *Walk-only movement*
- OI-4627 Starting household lover wed to another not framed as adultery (partly fixed) — *The lord's lover pool and acquaintances*
- OI-4702 Painter on 8 GB cards: measure before batching — *Deed reactions epic - the gate*
- OI-4759 3D body bake speed and solver step trade-off — *People in the game*
- OI-4827 Curtains keep authored h over walks pending user A/B decision — *One castle, inside and out - Phase A1 lofts*

## Look and UI (94)

- OI-375 Curtain walk light up to 0.3 m off course; level abutment gaps under pitched deck — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-380 F3-E early-turning serpentine riser king's roads await user look — *TOWN PLAN — no road down a cliff face: leftovers*
- OI-415 Hood worn UP renders as shoulder drape due to HOODS_UP_AS_DOWN workaround — *HEADS — SHAPE ONLY*
- OI-457 Furniture pick boxes cover whole outline at full height; GLB props use built-in bounds — *BUG BATCH 11-15 AFTERNOON*
- OI-459 Hair follow-up (BAKE 7 plaits/coils): merged, coils on ear await user look (partly fixed) — *BUG BATCH 11-15 AFTERNOON*
- OI-463 Carved hair round 2 (carved-hair-2): now merged, visual/triangle leftovers remain (partly fixed) — *BUG BATCH 11-15 AFTERNOON*
- OI-494 Hair batch leftovers: bycocket scalp sliver, hanging hanks, sword belt skip — *BUG BATCH 11-15*
- OI-601 P9 rebuild grant/refuse has no client UI or reeve line (partly fixed) — *TOWN GROWTH AND DECAY*
- OI-605 Client does not render plot_state or green refugee camp tents — *TOWN GROWTH AND DECAY*
- OI-630 stamping.ts levels building foundation pads in mirror frame — *TOWN LAYOUT v2 — B2 wired the server*
- OI-648 County map boundary_rings still uses siting scatter, not v2 plan — *TOWN LAYOUT v2 — B2 wired the server*
- OI-654 F3-C hill roads leftover grade, hairpin, fan, V and tight turns — *TOWN LAYOUT v2 — B2 wired the server*
- OI-685 Town welcome supper has no seated scene, uses appointment room view — *INN & ARRIVAL*
- OI-1009 Jeweller feature record and UI/leftover gaps (barred metals, haggle display) (partly fixed) — *LIVING TOWNS*
- OI-1075 Public justice stills in logs/settlements/shots/justice/ unjudged — *LIVING TOWNS*
- OI-1119 Settlement, journey, and towns-book stills await user visual judgement — *LIVING TOWNS*
- OI-1225 Town hall interior (merged): solar residence, lot sizing, dais chair height (partly fixed) — *LIVING TOWNS*
- OI-1236 Town shops & houses interiors (P8/P8b/P8c merged): generic craft workshops (Barber-Surgeon, Scribe, Fletcher, Glassblower, Potter, Brewery) & front-door window clearance resolved (`inbox-squash-20261206`); door/house/stock/look leftovers remain (partly fixed) — *LIVING TOWNS*
- OI-1301 The Towns book display and missing county/calendar leftovers (partly fixed) — *LIVING TOWNS*
- OI-1473 Cutpurses and fair/feast leftovers (client fair day, look review, warden chip) (partly fixed) — *THE FEAST, THE FAIR AND THE MARKET DAY*
- OI-1581 Watch approach placement 0.9m walk vs 0.75m steerPlacements in play — *GROUNDING*
- OI-1669 Check Fade to black button and Not now banner layout at zoom — *FADE TO BLACK ON REQUEST*
- OI-1675 Check Call <page> button and Send hourglass at UI zoom — *CONSENT IN THE TALK + CALL THE PAGE + SEND HOURGLASS*
- OI-1715 on_top/underneath pose upper body still floats slightly high — *BUG INBOX 11-07*
- OI-1735 Family tree, _family_of, kin whitelists, and dynamics ignore SIRED edges — *PATERNITY*
- OI-1788 Client UI faith panels use neutral terms instead of player faith names — *BUG INBOX 11-04 evening*
- OI-1840 Bandit Hideout sunken lane bank dips 0.12 m in wild_map_probe M19 — *BUG INBOX 11-04*
- OI-1863 Saves list UI does not mark damaged save slots — *Saves*
- OI-1945 Client seats landmark roofs at wallH ignoring eave_h — *POI INTERIORS P1 — what the backend fixes leave to the clien*
- OI-1946 Short-span loft roofs fall back to lean-to near edges — *POI INTERIORS P1 — what the backend fixes leave to the clien*
- OI-1950 Flush wall racks still sit 0.65m from door openings — *POI INTERIORS P1 — what the backend fixes leave to the clien*
- OI-1962 Mill sluice shut and reefed sails draw only at build — *THE MILL SLICE — client leftovers*
- OI-1963 Windmill gear train unbenched and 2.6m storeyH unsupported — *THE MILL SLICE — client leftovers*
- OI-1965 Mill flour dust faint by day and walk through train unbenched — *THE MILL SLICE — client leftovers*
- OI-1974 Watermill short leat crosses track and other biomes keep three rivers — *THE MILL SLICE — client leftovers*
- OI-1979 Riverside watermill track wades river and pool wading unblocked client-side — *THE MILL SLICE — client leftovers*
- OI-2017 Wide council untucked chair offset and shortened board on enfilade doors — *BUG INBOX 10-29 — leftovers*
- OI-2018 castle-beds merged; round-drum rooms still lack centrepiece furnishing (partly fixed) — *BUG INBOX 10-29 — leftovers*
- OI-2025 1.6m plank bench overhangs +-0.85m end seat slots by 5cm — *BUG INBOX 10-31 batch*
- OI-2027 Cove switchback 1m heightmap still shows saw teeth at bank feet — *BUG INBOX 10-31 batch*
- OI-2028 Wild ruts softened uniformly and non-landmark roads still fade — *BUG INBOX 10-31 batch*
- OI-2029 Set-piece map token can sit on road junction; generic camp and no farm pen — *BUG INBOX 10-31 batch*
- OI-2125 Radial wheel 12-wedge label sizing, rim chevrons and hub proportions — *THE FIGHT, WOUNDS AND SICKNESS*
- OI-2311 Manual visual check needed for Economy map mode, county card barns, and Trade tab — *COMMODITIES Waves 2-5 — carts, the sea, hunger as politics, *
- OI-2351 Sponsor merchant train button not built in UI despite backend/API endpoint — *COMMODITIES Wave 1 — "the shire breathes"*
- OI-2384 castle-beds branch merged onto worldtick-clock; visual A/B rounds remain (partly fixed) — *KNIGHTS II*
- OI-2400 castle-beds merged; remaining bed placement and A/B look leftovers (partly fixed) — *KNIGHTS EPIC*
- OI-2407 Hand-test place cards at true UI scale 2 on 5120x2160 — *BUG BATCH 10-21 EVENING*
- OI-2408 Castle A/B (667df3ab) outer ward from masonry already merged in HEAD — *BUG BATCH 10-21 EVENING*
- OI-2573 Eyeball wizard appearance greyed picks mirroring _strands_partner — *ESTEEM FLAGS — envy and admiration by deeds*
- OI-2675 Room-entry shaking fixed; mover avoidance near 0.15 m goal remains (partly fixed) — *Bug inbox 2026-10-21 overnight — leftovers*
- OI-2679 interiorNav refineLeg can route through walls when unhinted — *Bug inbox 2026-10-21 overnight — leftovers*
- OI-2706 Measure figure shake on entering a room before changing anything — *Bug inbox 2026-10-19 — deferred*
- OI-2711 Partition faces and corner stub gap for non-backed furniture — *CASTLE FURNITURE: THE FOOTPRINT LAW — leftovers*
- OI-2723 Rooms under strips.role_min are not grown across all archetypes — *CASTLE FURNITURE: THE FOOTPRINT LAW — leftovers*
- OI-2729 Crowded rooms drop some banners, desks, pews, or kitchen tables — *CASTLE FURNITURE: THE FOOTPRINT LAW — leftovers*
- OI-2780 Open Country S3b visual polish: mill wheel, hideout cut, barn, sails, stakes — *Open Country L2*
- OI-2786 Mountainside still reads as rolling green hills instead of mountains — *Open Country L2*
- OI-2788 Cave Entrance rock still reads as a rounded lump — *Open Country L2*
- OI-2789 Bench visual review owed for S3 tweaks, ravine, cove, winter snow — *Open Country L2*
- OI-2791 Missing jetty/ferry night lanterns, Crossing 3D point, and hedge banks — *Open Country L2*
- OI-2809 NOT MERGED: strip menu Watch Trailer entry before reusing trailer-draft — *Trailer — Argon's first draft PARKED on branch `trailer-draf*
- OI-2821 Span book and folio CSS have no light theme palette — *The Span — the Intent, Turning and Chronicle books + househo*
- OI-2822 Span book two-page spread not laid out narrower than 900x720 — *The Span — the Intent, Turning and Chronicle books + househo*
- OI-2848 Wave 3 alliance/match/call UI forms not screenshotted — *Realm statecraft WAVE 3 — marriages, alliances, the ruler AI*
- OI-2863 Multi-ward castle cell block sits in middle of barracks floor — *Realm statecraft WAVE 2 — the orchestrator's gate notes*
- OI-2893 Not built: Ruler link on every realm hover label — *Realm statecraft W2-G — the Rulers, Council and Prisoners wi*
- OI-2968 Round towers keep one gaol room because cells.carve cuts rects only — *Realm statecraft W2-C — the cell block and the gaoler*
- OI-2971 Hall-tower and enclosure cell counts short of plan — *Realm statecraft W2-C — the cell block and the gaoler*
- OI-2972 Cells lit by daylight only; below-grade cells are pitch dark — *Realm statecraft W2-C — the cell block and the gaoler*
- OI-3197 Codex Margins UI leftovers, look-bench gaps, and failing specs (partly fixed) — *Next epics the user has asked for*
- OI-3495 Portrait anti-strap chemise tail and Z-Image close-fit check (partly fixed) — *Clothes*
- OI-3517 Bed poses wait on mannequin figures for met/unmet souls (partly fixed) — *Deeds, parley and bodies*
- OI-3519 Spin emote motion has never been hand-tested — *Deeds, parley and bodies*
- OI-3520 kneel_before_seated sinks knees in front of raised dais — *Deeds, parley and bodies*
- OI-3643 Wizard Kin tree concubine/lover labels and compact layout below 1500x850 — *Wizard book*
- OI-4216 Fix Wait menu y-offset replacing 34px row guess with measured height — *Playtest 10-04 b + action surfaces*
- OI-4442 Tavern patron capacity overflow in large towns with few taverns (wisp performer visuals resolved in Epic 2.5 Wave 2) — *Living Inn*
- OI-4459 Builder findings: Star Room style, connect_rooms rounding, ground cellar, South Ford Inn (partly fixed) — *Living Inn*
- OI-4466 Inn at night leftovers (occupancy lighting, feast hours, bench shots) (partly fixed) — *Living Inn*
- OI-4597 Wild scene props cast no shadows and no secret door mechanic — *Open Country*
- OI-4610 Open Country renderer polish not yet benched together — *Open Country*
- OI-4612 Weather over wild terrain at DENSITY 4 not re-shot — *Open Country*
- OI-4707 POI interiors P1 backend leftovers — *Deed reactions epic - the gate*
- OI-4763 3D people emotes, mood idles, paired poses, dye/toggle untested in play (partly fixed) — *People in the game*
- OI-4767 3D person client rough edges: TWIST_SIGN, cadence, seats, heightM, clip timeout — *People in the game*
- OI-4781 15 catalogue garments not drawn and faith robes share cote/habit — *People in the game*
- OI-4784 Braids under brimmed hats fixed; new pieces unchecked in non-standing poses (partly fixed) — *People in the game*
- OI-4785 Hands/forearms animation flaws on stout weep, Recoil, Stomp, Warm, Rest — *People in the game*
- OI-4841 Unfolded storey capsule overlaps minimized talk chip and dressing pill — *Cutaway v2*
- OI-4842 Low camera cutting lower wing shell shows gap (K1 deferred) — *Cutaway v2*
- OI-4843 Loft roofs inside deferred to Phase S — *Cutaway v2*
- OI-4857 Cutaway v2 Phase S leftovers: edge-click, unserved towers, plinths, cut doors — *Cutaway v2*

## Prompt text (34)

- OI-506 Group-parley bidding scene_prompt_block(..., npc=None) still sees intrusion block — *BUG BATCH 11-15*
- OI-693 Companion did not use carried bed line in E4B live smoke — *INN & ARRIVAL*
- OI-1051 Commoners speak freely to their equals prompt rule not changed — *LIVING TOWNS*
- OI-1576 Beat 5-sense details and Underfoot floor/walls/light/hearth grounding (partly fixed) — *GROUNDING*
- OI-1578 Moved NPCs (led/fetched/walk-together) lack came_to ledger grounding line — *GROUNDING*
- OI-1589 SINCE YOU LAST SPOKE uses raw NPC names and 6-staff cap — *GROUNDING*
- OI-1780 Canned NPC speech lines still exist in main.py and drama modules (partly fixed) — *BUG INBOX 11-04 evening*
- OI-1785 Soul never_would and intro spotlight prose are not faith-guarded — *BUG INBOX 11-04 evening*
- OI-1805 Opening writer payload uses gendered keys (your_opinion_of_him) for lady lords — *BUG INBOX 11-04 evening*
- OI-1925 Remaining mechanical letters outside 11-03 brief still lack model-written cover lines — *bf1103b — the 11-03 triage follow-ups — leftovers*
- OI-2254 Model match-proposal prompt omits dowry amount — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2320 W2-5 econ_facts entries not yet A/B tested against live dialogue model — *COMMODITIES Waves 2-5 — carts, the sea, hunger as politics, *
- OI-2392 Write mind-lane prompts for fosterage, service, and proposal contracts (partly fixed: face-to-face concubinage now uses parley offer_concubine + consider) — *KNIGHTS EPIC*
- OI-2415 Void/refused contracts hidden from docket; one-night chip lacks NPC line — *DEED REACTIONS P3 — contracts: the betrothal flow, appeals, *
- OI-2497 reaction_lane SYSTEM asks for stance even when skim sends no STANCES section — *DEED REACTIONS P2 — the mind lane*
- OI-2616 Shared record in dialogue prompt is pre-play only — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2619 Lived vs heard: known_lines does not skip deeds with existing memories — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2622 Topic recall uses exact 4+-letter word overlap instead of stems — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2626 KNOWS_NAME seeded at first boot after forge memory generation — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2668 Formal chair prompt still says defer to your lord when lord is away — *The council sits without you — leftovers*
- OI-2795 NPC talk lines about weather not yet written — *Open Country L2*
- OI-2856 Silent seams: envoy_news and peace offer covering line (partly fixed) — *Realm statecraft WAVE 2 — the orchestrator's gate notes*
- OI-2859 Concubine reaction prompt tends toward 'silk', watch in play — *Realm statecraft WAVE 2 — the orchestrator's gate notes*
- OI-2911 Resident envoy news by courier is silent (envoy_news) — *Realm statecraft W2-F — missions both ways*
- OI-2988 Unanswered AI peace offer pending list and peace_offer cover seam (partly fixed) — *Realm statecraft wave 1*
- OI-3311 Lord's moot hearing leftovers from C5a (partly fixed) — *Next epics the user has asked for*
- OI-3522 Bare kneel body line read kneeling instead of kneeling on ground (partly fixed) — *Deeds, parley and bodies*
- OI-3530 Observed identity slip where NPC referred to herself by name (partly fixed) — *Deeds, parley and bodies*
- OI-3559 Door answerer prompt clause omits that knocker came to her — *Doors*
- OI-4027 Date talk prompt tuning for metaphor sparring by playtest — *Overnight 10-06*
- OI-4213 Pass entry reason phrase when chip catch admits a witness to parley — *Playtest 10-04 b + action surfaces*
- OI-4699 Fixed-text letters older than deed reactions epic — *Deed reactions epic - the gate*
- OI-4704 API edition Claude Haiku 5.5 leftovers — *Deed reactions epic - the gate*
- OI-4733 Jealousy prompt placeholders mostly filled; tie wording and review remain (partly fixed) — *JEALOUSY - open items*

## Future epics (124)

- OI-411 Complexion range omits olive/swarthy/dark pending other races later — *HEADS — SHAPE ONLY*
- OI-419 Later: carved face (Willow-figurine look) — *HEADS — SHAPE ONLY*
- OI-521 Future epic: each settlement has its own wealth and happiness (unrest) — *FUTURE EPIC: PEOPLE WHO MOVE, AND THE WEALTH AND HAPPINESS O*
- OI-523 Future epic: county wealth and happiness derived from settlement population weights — *FUTURE EPIC: PEOPLE WHO MOVE, AND THE WEALTH AND HAPPINESS O*
- OI-525 Future epic: migration between settlements and with foreign cogs — *FUTURE EPIC: PEOPLE WHO MOVE, AND THE WEALTH AND HAPPINESS O*
- OI-617 Monthly finance pass holds kuzu_guard without safe yield points — *TOWN GROWTH AND DECAY*
- OI-688 No explicit 'hear the reeve's account' act exists yet — *INN & ARRIVAL*
- OI-734 Take ship limitations: no land+sea stitch, trade lots, consent, probes — *TOWNS M2 + M6*
- OI-907 Town liberties leftovers: in-person ask, refusal deed, new liberties, prompt text — *LIVING TOWNS*
- OI-1003 Neighbouring keeps' servants visiting a non-seat town not read — *LIVING TOWNS*
- OI-1007 Clothes leftovers: selling plain wear, cloth-bolt pricing, tailor interiors (partly fixed) — *LIVING TOWNS*
- OI-1165 Written burgher households, other towns' circles, and officer bonds unbuilt — *LIVING TOWNS*
- OI-1177 Town actor loop sightings, hunt, witnesses, and remote mail leftovers (partly fixed) — *LIVING TOWNS*
- OI-1204 Town actor loop v1 skipped lanes, need bars, walk-ups, overheard talk (partly fixed) — *LIVING TOWNS*
- OI-1439 Stall goods line partly tied to origin cargo / peddler border wares / thematic local stalls, but local commoner keepers still rotate across days rather than locking to household craft (partly fixed) — *THE STALLS*
- OI-1445 Unbuilt merchant stay features (rare goods, advance orders, road hail, cut) — *MERCHANT STAYS*
- OI-1515 Unbuilt guild liberties, dues, prices, and works UI note — *A CITY'S GUILDS, CATHEDRAL AND QUARTERS*
- OI-1530 Half-day second slice and deferred attendant/visitor edge cases — *THE HALF-DAY*
- OI-1598 Attempt removed from model acts; future server lane if NPCs initiate tries — *THE VERB FENCE*
- OI-1740 Skin-band tell for paternity pieced_unknown is not built — *PATERNITY*
- OI-1744 Heard-only suspicion raises no matter and Paranoid/Wrathful denial unbuilt — *PATERNITY*
- OI-1747 Church court forum for contested paternity denial is not built — *PATERNITY*
- OI-1987 Windmill woodland siting and hearth next to meal floor deferred to P4/P5 — *THE MILL SLICE — client leftovers*
- OI-2090 Reckoning still scores self-stress/piety and learned facts as referee (partly fixed) — *NO REFEREES — six live referees remain*
- OI-2096 pastime_engine _PLAN_SYS still judges typed wait activities via LLM (partly fixed: client "Wait while doing…" UI retired; backend pastime route remains) — *NO REFEREES — six live referees remain*
- OI-2098 bidding_prompts Narrative Director still selects next speaker via LLM — *NO REFEREES — six live referees remain*
- OI-2100 council_division.propose_motion still drafts motion via separate director call — *NO REFEREES — six live referees remain*
- OI-2116 Wedding dowry still transfers chest-to-chest instead of riding by post — *MARRIAGE UNDER STRAIN - open items*
- OI-2139 Drunkard off-screen drinking bouts remain unbuilt — *THE FIGHT, WOUNDS AND SICKNESS*
- OI-2140 Fight exchanges use fixed narration with no fighter-voiced lines yet — *THE FIGHT, WOUNDS AND SICKNESS*
- OI-2141 Personal battlefield combat commander duel deferred as future epic — *THE FIGHT, WOUNDS AND SICKNESS*
- OI-2152 Playing landless house member deferred as future epic — *THE HEIR*
- OI-2163 Player aid chip missing for feudal_dues.ask_aid — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2164 Subsidy council motion, prompt directive, and levy UI readers unbuilt — *ECONOMY REBALANCE — prosper or decline by management, both a*
- OI-2179 Forge-time enrichment of the lord's circle needs prompt door lifted from main.py — *WORLD TITLES — leftovers*
- OI-2180 Player as protector or protection offer to player unbuilt in protection.py — *WORLD TITLES — leftovers*
- OI-2195 Unify soak probes into assertions reading one recorded balance_sim span — *PROBE TIERS — core / weekly / soak*
- OI-2205 Manors: guests.lodge and noble_travel are still fort-keyed (partly fixed) — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2207 Burglary lays housebreak deed/trail but opens no automatic court case (partly fixed) — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2209 Pilgrim site selection uses holy_sites distance/rank; fame unbuilt (partly fixed) — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2240 Lost typed parley actions: loan-ask built; lend, goods trade, show proof unbuilt (partly fixed) — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2246 Built works do not appear as visitable places in the 3D world — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2259 No NPC victory feast after winning a war — *SCARCITY AND INVESTMENT — the economy that has to be played*
- OI-2287 NPC lord carts/cogs and river barges unbuilt; merchant margin cap kept — *MACRO ECONOMY — NPC realms that go broke, get rich, rot and *
- OI-2314 Deferred commodities items: NPC carts/cogs, warehouses, river barges, barn skim, multi-shipmasters — *COMMODITIES Waves 2-5 — carts, the sea, hunger as politics, *
- OI-2349 Meeting a merchant on the road has no Hail them roadside parley — *COMMODITIES Wave 1 — "the shire breathes"*
- OI-2393 No withdraw verb once an offer is made — *KNIGHTS EPIC*
- OI-2394 Player-written letter prose around offers not judged by LLM — *KNIGHTS EPIC*
- OI-2395 Captain watch not wired into trespass challenge or hue hop cap — *KNIGHTS EPIC*
- OI-2405 Add 'Skip to this day' action on calendar's day order — *BUG BATCH 10-21 EVENING*
- OI-2422 No LLM backend to judge player-written match letter prose — *DEED REACTIONS P3 — contracts: the betrothal flow, appeals, *
- OI-2441 Lord cannot withdraw his own match proposal at will — *DEED REACTIONS P3 — contracts: the betrothal flow, appeals, *
- OI-2466 Office/rite deeds mostly live now; only apprenticeship remains Annals-only (partly fixed) — *DEED REACTIONS P1 — the stance, the rules decider, the echo*
- OI-2503 Known bastards from one-night stands deferred from Stage C/S — *DRAMA ARCS - Stage C*
- OI-2559 Feud insult/sabotage schemes are still EventNode beats, not deeds — *ESTEEM FLAGS — envy and admiration by deeds*
- OI-2586 Unsigned letters still filed under writer's thread in Letters book — *HERALDRY — seals and shields*
- OI-2593 Wife's impaled shield and cadency differencing deferred — *HERALDRY — seals and shields*
- OI-2596 Player-designed arms wizard step deferred by user — *HERALDRY — seals and shields*
- OI-2630 Chronicle book still uses span_state instead of deed view — *THE PAST AS DEEDS — built 2026-10-19*
- OI-2758 Instigator accessory role not yet built into GLAD_RULES — *Matters epic*
- OI-2767 Deferred statecraft items out of Matters epic scope — *Matters epic*
- OI-2847 Market charters not AI-built; NPC retinue/drill/companies (partly fixed) — *Realm statecraft WAVE 3 — marriages, alliances, the ruler AI*
- OI-2913 Wave 3 embassy_bonus, envoy hand-delivery, and AI embassy in-person proposals (partly fixed) — *Realm statecraft W2-F — missions both ways*
- OI-2930 Skills learned by station on a council or moot not written — *Realm statecraft W2-F — missions both ways*
- OI-2991 Creditor talk chips (Finances II P6) never built — *Realm statecraft wave 1*
- OI-3007 AI attackers never change orders; Tier B wars stay positionless (partly fixed) — *Realm statecraft 1.4 — host orders, contact, relief, orders *
- OI-3035 manpower.multipliers['trade'] multiplies nothing yet — *Military options*
- OI-3129 Loan ask/repay by letter and sealed proposal (partly fixed) — *Finances II — "Money Means Something"*
- OI-3214 Game trailer for distributable release — *Next epics the user has asked for*
- OI-3216 Seeker talk through shut barred door and page relay gaps (partly fixed) — *Next epics the user has asked for*
- OI-3251 Buying clothes from weavers, tailors, drapers, and mercers (partly fixed) — *Next epics the user has asked for*
- OI-3258 Hidden traits discovered and spread dynamically instead of crc32 gate (partly fixed) — *Next epics the user has asked for*
- OI-3273 Widened crimes C4 leftovers (arson, poaching, kidnapping, sumptuary, reeve roles) (partly fixed) — *Next epics the user has asked for*
- OI-3296 The moot, revised as a physical scene (partly fixed) — *Next epics the user has asked for*
- OI-3306 Moots on the schedule with travel to site (partly fixed) — *Next epics the user has asked for*
- OI-3322 Shire as a scene leftovers from C7 — (4) physical Church Court Sunday sitting built in Wave 1 Intimate Faith (`church_session_probe`); shire (1)-(3), (5)-(6) remain (partly fixed) — *Next epics the user has asked for*
- OI-3377 Sumptuary scandal or crime when seen in finery — *Next epics the user has asked for*
- OI-3385 Giving coin has no reach or hand-over animation — *Chip audit*
- OI-3426 Cross-settlement venues for appointments — *Calendar and appointments*
- OI-3429 Idle brain snapshot lacks multi-day look-ahead — *Calendar and appointments*
- OI-3446 Moots on schedule, worship schedule, and ad-hoc council EventNode — *Calendar and appointments*
- OI-3460 NPCs do not pack or loot others' chests — *Clothes*
- OI-3552 High-value castle rooms lack iron locks — *Doors*
- OI-3568 Key-holder walking through locked door never re-locks behind them — *Doors*
- OI-3615 Legitimacy epic remaining routes for atheism and NPC lords (partly fixed) — *Wizard book*
- OI-3679 Opening hook Phase 2 dead-father deed and border threat kinds (partly fixed) — *Opening hook*
- OI-3703 tick_temp_traits retired; Drunkard off-screen bouts unbuilt (partly fixed) — *Vampires*
- OI-3821 Visible reaction beat missing from NPC-to-NPC scenes — *Idle prompt v2*
- OI-3913 Deeds that lost their door when solo box was retired — *The conductor, phase 1*
- OI-3997 Co-wife jealousy has no dedicated mechanic beyond _spouse_of LIMIT 1 — *Separate chambers + the favourite's bed*
- OI-4040 Plots against the lord epic (planned in plans/plots-against-the-lord.md) (partly fixed) — *Overnight 10-06*
- OI-4137 Multi-speaker (>2) scene walk not built — *Scene walk*
- OI-4285 Wire tier3_map_generator to blob.setting instead of random coast/river/road flags — *Settlement setting*
- OI-4317 Extend world damage scan/compaction and migrate from Kuzu to LadybugDB later (partly fixed) — *Probe audit*
- OI-4424 Inn rooms and lodging ledger leftovers (loft cap, NPCs, gentry quote) — *Living Inn*
- OI-4431 County inns thin (towns excluded, awaiting commoner travellers) — *Living Inn*
- OI-4489 Future fighting epic: brawls, NPC fight visuals, and table arm-wrestling — *Living Inn*
- OI-4501 Real NPC travellers at inns deferred to Coin & Trade epic — *Living Inn*
- OI-4504 Commoner dice purses never refill (Coin & Trade) — *Living Inn*
- OI-4599 Add open-air scenes for Mountain and Crossing wilderness points — *Open Country*
- OI-4619 Courier delivery inside player building still uses placement — *Walk-only movement*
- OI-4620 Drama-staged souls still placed (need walking lead time) — *Walk-only movement*
- OI-4622 Cross-structure NPC moves still place across bailey — *Walk-only movement*
- OI-4637 Draw steel as a hush reserved for fighting epic — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4669 Merchant trains carry no word — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4672 Nobody is a carrier on the road mid-journey — *THE WORD — gossip, rumours, earshot, hushing*
- OI-4677 Gatherings: fair in live play (feast built in S1b; playable hunts & tournaments built in Wave 3 — only fair remains deferred) (partly fixed) — *Deed reactions — future epics the user asked to log*
- OI-4678 Pilgrimage sites and travel to them — *Deed reactions — future epics the user asked to log*
- OI-4679 Disease and calamity live epidemics — *Deed reactions — future epics the user asked to log*
- OI-4681 House ties: journey_together and similar deeds — *Deed reactions — future epics the user asked to log*
- OI-4682 Flight: refused soul flees to countryside or elopes — *Deed reactions — future epics the user asked to log*
- OI-4689 Herald is not walked between places — *The herald*
- OI-4691 Herald places beyond lord own lands not offered — *The herald*
- OI-4700 Judging a letter the lord writes himself lacks backend — *Deed reactions epic - the gate*
- OI-4723 CONVERSION V4b UI and proselytise texts built; notes (c)-(f) remain (partly fixed) — *CONVERSION - open items*
- OI-4734 Courtship deeds and couple reassurance records not yet minted — *JEALOUSY - open items*
- OI-4737 Bound pair own bed leaves no deed to reassure jealousy — *JEALOUSY - open items*
- OI-4799 No bodies baked during world-gen for player, met cast, seat household — *People in the game*
- OI-4821 No trims in lofts A1; stairless/blocked blocks deferred to A2 ladders — *One castle, inside and out - Phase A1 lofts*
- OI-4829 Drum walks sit below exterior parapet pending Phase B — *One castle, inside and out - Phase A1 lofts*
- OI-4844 Round drum towers still have square inscribed rooms (parked) — *Cutaway v2*

## Castle ground leftovers, not re-triaged (15)

- OI-340 6 unwalled keeps on wet ground that rolled a moat get none (9607fe6e, 8dc3cfc6, 25c07f3c,  — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-342 KING'S ROAD (castle_reach_probe: one KR check still RED, 3 fixtures, all "near ... in the  — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-350 (fix round 3) unwalled keeps' lots are laid afresh round the aimed gate: 74 of 82 fixture  — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-353 752c6eac (scarp): the road's bearing (132.5) lies beside a steep ray (112.5) without being — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-356 Ditch count fell 30 -> 22 in round 4 (pits removed; 4 castles whose ditch faced away from  — *CASTLE DITCHES, MOATS AND CASTLES ON REAL GROUND*
- OI-780 /life on a big city: warm ~110-165 ms (at the ~150 ms budget), the first call of a quarter — *TOWNS — THE MISSING PIECES*
- OI-784 Plot SUPPORTERS get no plot urgency in the league (only leader/recruit act on plots). — *TOWNS — THE MISSING PIECES*
- OI-786 The settlement layout is no longer prefetched before arrival (it carried a stale mounted/a — *TOWNS — THE MISSING PIECES*
- OI-788 B4 residual: a hail sent while a Join's /api/scene/join is in flight relies on request ord — *TOWNS — THE MISSING PIECES*
- OI-789 The herald's cry on castle grounds hangs over the lord when the herald is not on the groun — *TOWNS — THE MISSING PIECES*
- OI-790 Not live-smoked by a person: see the live smoke report in logs/towns-missing/ for what the — *TOWNS — THE MISSING PIECES*
- OI-791 GROUNDING (live smoke T4, 11-12): the town head's CLERK, hailed in the street, said "I am  — *TOWNS — THE MISSING PIECES*
- OI-796 GROUNDING (live smoke T2, 11-12): the model mangles £sd in a letter. The steward's render- — *TOWNS — THE MISSING PIECES*
- OI-805 Warm-up of the arrival layout REMOVED (F3, 11-12): JourneyBar fetched /api/world/settlemen — *LIVING TOWNS*
- OI-1547 Not done: the LORD'S OWN page/handmaid keeps the lord (the errand lane's page_of and the d — *THE HALF-DAY*
