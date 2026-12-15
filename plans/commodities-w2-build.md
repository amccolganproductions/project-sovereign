# Commodities — Waves 2-5 BUILD SPEC (2026-10-23)

The design is `plans/commodities.md` (v2) with the user's v3 direction in `plans/commodities-w1-build.md`
("the economy runs behind the scenes; the STEWARD runs the lord's carts and cogs by his stewardship;
the lord's lever is the steward's FOCUS and TRADE GOOD; no route planner; merchants and masters are
REAL souls; banditry matters"). Wave 1 is merged (918be32f). This file is what the Wave 2-5 builders
build. **A builder reads this file in full, then only its own phase.**

## Facts this rests on (seven Flash reads 2026-10-23, `logs/cw2/out_R*.json`; key lines re-checked)

- **Works** (`finance_works.py`): `start_work(conn, pid, title_id, county_id, key)` :524 pays half
  (county title, then top title, via `purse.transfer`), writes `blob["works"]["active"] = {key,
  paid_half, weeks_done, stalled, started_day}` on the COUNTY blob :553; `week_step(conn, state,
  title, ctx)` :599 counts weeks, pays the second half on finishing :634, and `ind:<kind>` completion
  calls `econ.add_industry_level(econ_st, cid, ind_kind)` :647. Weeks scale by
  `manpower.multipliers(people)["crafts_weeks"]` (`_weeks_needed` :582). **No materials anywhere.**
  Legacy `mill`/`mine_works` (:341/:348) are render adders only and never raise an industry, though
  `_work_need_score` scores them on grain/ore need. `officer_goal(state, title, ctx, conn)` :1000.
  Player entry: `POST /api/finance/work/start` (finance_api.py:160), `EconomyPanel.ts:1252`.
- **The steward's 'stores' focus** (`finance_policy._week_focus_stores` :627) buys grain into the barn
  with `econ.barn_give` :680 and **never takes it from any county store** (food from nothing).
  'trade' focus: `_week_focus_trade` :506, ranking `rank_trade_runs(econ_st, good, cap_cid,
  candidates, stw, seed_key="")` :437 (noise `(20 - stw)/20`), budget 5% of the treasury, calls
  `merchant_travel.sponsor` after temporarily setting the lord's `c.gold` (a known hack, leave it).
- **Merchant rows** (`merchant_travel._build_row` :679): kind `merchant_run`, `party.leader` = the
  merchant cid, `mode: "carriage"`, `path`, `minutes_total`, `cargo` (good, units, value_d,
  `sponsor_cid`, `escort: 0`). Registered by appending to `GameState.journeys`. **`journey_runtime.
  advance_party(j, minutes, events, clock_end_min, conn=None)` :163 is kind-agnostic; kind dispatch
  and arrival hooks are hardcoded in `tick_engine._advance_journeys` (~:511 clock throttle for
  merchant kinds, ~:587 arrival → `merchant_travel.on_arrival`) and in `merchant_travel.daily_step`
  :1059 (catch-up).** An arrival hook must RETURN the return row (saving it directly is clobbered by
  `tick_engine` ~:615). `on_arrival(conn, j, state=None, day_ord=None, events=None, econ=None)`
  :1448 gives cargo to the econ store, appends `state["train_dues"]`, pays the merchant's margin.
  `on_bandits(conn, j, ev, state=None, day_ord=None)` :1141 reads `cargo["escort"]`;
  `clamp_train_escorts` :1009 clamps escorts to knights on escort duty
  (`finance_military.assign` :405). Single-soul mint: `placeholder_generator.mint_master(conn,
  structure_id, role, key, current_date=None)` :684 (roles `["Resident", role]`, LOCATED_IN the id).
- **Lots** are `ItemNode`s `(Character)-[:OWNS_ITEM]->(ItemNode)` with `blob.lot = {good, n}`
  (`trade_engine.buy_lot` :503, `merchant_travel.mint_lot` :1665). `trade_engine.sell_lot(conn, pid,
  structure_id, item_id)` :669; client `financeLotSell` → `POST /api/finance/lot/sell`. **The Market
  does not buy CLS_BULK** (`trade_catalog.BUYS["Market"]`), so a bought lot cannot be sold back; the
  TradePanel shows no lots; carrying lots slows nothing. `trade_catalog.GOODS` duplicates the econ
  commodities' prices (OPEN_ITEMS).
- **Speed**: `travel_routing.py` SPEED_FOOT 6.25 / MOUNTED 18.75 / CARRIAGE 12.5 per hour; carriages
  are refused mountain edges. Player bandits: `travel_events.py` ~644-753 (`pay` coin, `stand` clash
  roll, `ride` spur through), choices ~257.
- **Weather** is server-side (`weather.py`, `GameState.weather_state`, 1,440-byte budget, fronts drift
  W→E, NO history). `finance_engine.harvest_mult(county_id, d)` :482 is a keyed roll; callers
  `econ._seed_stores` ~617, `econ_step` harvest ~770, `finance_engine._render_month` ~514; **main.py
  ~3933 duplicates the formula for gossip**.
- **The sea**: `LocationNode type='Sea'` (x, y, polygon) from `map_generator.py` ~297; BORDERS between
  seas, counties and mountains ~497; Sea components that do not touch the map edge are retyped
  `'Lake'` ~534 — so **every true Sea component touches the map edge**. A county's `has_sea` = it
  BORDERS a Sea (poi_generator ~2565); a settlement's blob `has_sea` includes lakes
  (settlement_setting ~735); **econ's county `has_sea` (econ.py ~600) ORs the settlements, so it is
  true for lake counties — never use it for ports.** Docks/Port Authority/Customs House/Dockyard come
  from the UNSEEDED charter on first visit (Towns: Docks if river or sea; Cities: + Port Authority
  (master "Harbormaster"), Customs House, Dockyard). "Smuggler's Cove" is an unpeopled wilderness
  landmark kind. `rider_fog._descriptor` :229 names merchant kinds "A merchant train"; `PUBLIC_KINDS`
  :37. Movers reach the map via `/api/world/journeys` travellers.
- **Matters** are a VIEW (`matters.build` :2702); finance matters come from
  `finance_matters.all_acute_matters(conn, state, title, county_blobs, day_ord, include_claims=True)`
  :73 (pattern: banditry :139); a chosen motion runs `finance_sweep.apply_decision(conn, fe, pid,
  title_id, motion, by=...)` (kinds ~:730); `matters._valid_motion` :1071. The absent council drops
  any motion without structured `{kind, args}` (council_absent ~454) and never enacts; its advice
  waits in `council_recs`.
- **Deeds**: `deeds.record(conn, kind, actor_id, *, ..., county_id="", facts=(), text="", witnesses=(),
  crime_key=None, ...)` :477; kinds come from `deed_catalog._ROWS` :99 (`deeds.KINDS` :167); every
  kind needs a `virtues.DEED_VIRTUES` entry :62 or esteem_probe fails; spread "through the word" is
  `word.send_word` :551 / `life_deeds.know` :206. **Crimes** (`justice_model.CRIMES` :60, 17 kinds)
  need 8 touch points: justice_model, deed_catalog/deeds.KINDS, `deeds.law_of` :259,
  `render_secret` :1752 / `render_known` :3916, `justice_engine.dooms_for` :765, `_doom_guilty`,
  `moot_prompts.DOOM_WORDS`, drama_actions.
- **ruler_ai**: tempers via `temperament.values_for` :389 (`greed`, `compassion`, `rationality`,
  `ambition`, `boldness`); Wave 1 built "no harsh tax in Dearth" (:209, :481) but **NOT emergency
  grain** (no 'grain' in ruler_ai.py).
- **War**: `HostNode` (war_engine.py :238: `banners`, `state` camped|marching|besieging|disbanded,
  `loc_id`, `owner_title`, `side`, `war_id`, `garrison`, `siege_supply`, `detail` JSON with `route`
  `[[day, county_id], ...]`). `war_engine.daily_pass(conn, today_ord, events)` :670 runs from
  `tick_engine` BEFORE `finance_engine.daily_pass`, and never sees econ. Tier-A hosts have a route
  (`_plan_county(det_h, day_ord)` :3102, `host_county_on` :3115); **Tier-B (off-screen) marches are
  "nowhere in particular" (None)**. Siege supply is a fixed countdown: `siege_supply_days` :3794
  (90 + 10/tier), the player's seat `SIEGE_PLAYER_SUPPLY` 30 + `PROVISIONS_SUPPLY_DAYS` 15 (:3951),
  starved when `day >= invest + supply` :4001. **A quiet siege day writes NOTHING** (war_engine
  ~156, war_probe ~2606 asserts `writes == 0`). Banners fall by `SET h.banners = h.banners - $l`
  (:3709 attrition pattern). Nothing naval anywhere.

## Review RV (Argon plan review 10-23, ten findings, citations re-checked) — BINDING; overrides the phase text below

- **A1 (F01):** `extra_want` goes into `econ.raw_target_of` (which `target_of`, `wanted_goods`,
  `_update_good_price` and `price_d` all call), `reprice_county` calls `raw_target_of` instead of
  `_raw_target` directly, a good with extra_want counts as DEMANDED (its price may rise above ×1),
  and `set_extra_want`/`clear_extra_want` reprice the county. **(F02)** There is no
  `econ._seed_stores`: the seed's harvest call is inside `ensure_seeded` (~617) before the county
  record exists — pass the queried county x, y there. `ensure_seeded` returns early on a seeded world,
  so the one-query xy backfill runs in `econ.load` too (and in `ensure_seeded`).
- **A3 (F02):** `_render_month` is a pure function without econ: give it `xy=None` and have its
  caller `_run_month` (~720, which holds `econ`) pass the county's xy. A3 may edit that one call.
- **A4 (F03):** material waiting NEVER touches `act["stalled"]` (that is the coin-default counter:
  STALL_LIMIT abandonment and the "half-built for want of coin" matter, finance_matters ~144); use
  `act["mat_wait"]` and `act["lacks"]`. Re-`set_extra_want` the still-missing goods every week;
  `clear_extra_want` on completion, in `abandon_work`, and on STALL_LIMIT abandonment. `start_work` and
  `abandon_work` take `econ_st=None` (None = an HTTP call: load → change → save; given = mutate in
  memory); the orchestrator passes the daily econ from `finance_sweep._steward_starts`. Put the legacy
  mill/mine_works, granary and cog completion hooks in `built_side_effects` so every completion path
  (player week_step and the AI) runs them.
- **A5 (F04):** `trade_catalog.GOODS` gains EVERY key of `econ_catalog.GOODS` as `CLS_BULK`
  dynamically (luxuries included). `sell_lot` pays the lot's full price from outside (the market's
  wholesale buyers, `from=None`), never `partial` from the counter's small retail till.
- **A6 (F05):** the real constants are `SIEGE_PLAYER_SUPPLY = 16` and `PROVISIONS_SUPPLY_DAYS = 6`
  (war_engine.py:189-190). **1 banner = 1 man** (no men-per-banner constant exists). The
  `prep_provisions` chip lives in `backend/db/war_leaguer.py` (~514-612) — A6 owns it too. The barn rule
  applies only when econ is seeded AND the fort is a key of `econ["barns"]` (then an empty barn means
  `SIEGE_MIN_DAYS`); otherwise today's formula (so unseeded probe sections keep 16 + 6).
- **B1 (F06):** a cart run INTO the lord's own barn pays no sale and no dues (`econ.barn_give` only),
  and a cart never takes from the barn to deliver to the barn. `on_arrival` gets a dedicated cart
  branch that skips the merchant margin and the sponsor share; its return row carries `cargo.cart_id`
  and `owner_title`. Cart rows are excluded from `merchant_travel._live` (no MAX_TRAINS, not in the
  train view); carts and the lord's cog appear in their own views.
- **B2 (F07):** `tick_engine._positioned_journeys` (~620) interpolates road splines; a `by_sea` row is
  positioned by straight lines between its path nodes' x, y instead (B2 owns that branch). An
  outland cog's return never moves its master into a Sea node: the row is deleted on reaching the edge
  and the master stays at his port. Entry points are exactly `cogs.weekly(conn, fe, fin_state, d,
  d_ord, econ)` and `cogs.daily_step(conn, fin_state, day_ord, econ=None)`. **(F10)** a greedy
  merchant/outland master may evade customs by an `h01` roll on `(cog_id, day_ord, master)`
  (`customs_d = 0` in `cog_log`); the lord's own cog in his own port logs `exempt: True`.
- **B3 (F08):** `econ_edicts.apply(conn, fe, pid, title_id, motion, by="decree", econ_st=None,
  fin_state=None)` — given dicts, it mutates them in memory and does NOT load/save econ or finance
  state (the AI path inside `_run_month`); deed records from that path are queued for the month's
  after-commit (follow `ruler_ai`'s deed pattern ~342). B3 also strikes the in-kind render into NPC
  lords' barns (finance_engine ~860: the NPC branch skips it today) so NPC barns hold food for the
  open-barn and hoard rules. **(F09)** a fiscal matter today carries ONE motion: B3 extends
  `all_acute_matters`' tuple with an optional list of motions and `matters._adapt_finance`/the act path
  to present them as the card's `choices`, dispatching an `econ_*` choice through
  `finance_sweep.apply_decision`. **C1** uses the in-memory form of `apply`.
- **B4 (F10):** only `cog_log` entries with `customs_d == 0` and not `exempt` can be smuggling.
- Discarded: the review's `already_attempted` paragraph named functions that do not exist
  (`cattle_of`, `sown_of`, Lady Day sowing) — agy context compaction; ignore it.

## Rules for EVERY builder (restated in every brief)

- Read AGENTS.md. Kuzu law 10: every node CREATE writes every STRING column ('' / []), never a None
  parameter. Never `LIMIT 1` without `ORDER BY`. No new column on a node table.
- **Never write economy state onto a Structure blob** (trade_engine rewrites whole blobs).
- **`GameState.econ_state` is loaded and saved ONLY by `db/econ.py`'s `load`/`save`**, never inside
  `finance_engine._atomic` or any transaction that can roll back. A module handed the econ dict
  mutates it in memory and never saves it itself (the daily pass saves). Only code that runs OUTSIDE
  the daily pass (an API request, a war event) does `econ.load` → change → `econ.save`.
- **Perf**: no Kuzu query per county or per caught-up day. A weekly module may add at most 2 batched
  statements per weekly step (plus one UPDATE per affected host/cart where named).
- **Determinism**: every roll is `h01(key)` (crc32) on stable keys; no `random`; iterate dicts in
  `sorted()` order. A day stepped daily and the same days caught up in one call give the same state.
- **No prompt text.** Any string that goes into an LLM prompt (FACTS lines, DOOM_WORDS, prompt
  sections) is the orchestrator's: leave `# TODO(orchestrator): prompt text` where one is needed.
  Fixed narration (tidings, ledger lines, deed narration, UI labels) is yours.
- Do NOT run npm, npx, tsc, pytest, any install, any `*_probe.py` or `run_probes.py`, or any
  long-running subprocess. You MAY write the probe file your phase names. Grep first; read only line
  ranges; never read a whole file over ~1500 lines (main.py ~18,500; war_engine.py, finance_engine.py,
  travel_api.py, tick_engine.py, matters.py, deeds.py are large). Your context compacts at ~250K
  tokens. Immediately before you write a call into another module, re-open that function and copy
  its signature; never write a call from memory; never invent a column, table, role or function.
- Edit ONLY the files your phase owns. Other builders are editing other files in this worktree now.
- Do not delete a guard or a comment that records a bug it prevents.
- Where it matters, think from the player's perspective: will this work the way they would expect?
  How might they try something unaccounted for — another order of actions, doing it twice, walking
  away halfway, a save from before this wave, a time-skip of months, a lord who dies mid-run? Handle
  it or name it under `Blockers:`.
- End with `## Summary of Changes` (every file touched and what changed) and a `Blockers:` line.
  Before writing it, run `git diff --stat` and read your own diff back; describe only what it shows.

---

## Shared state additions (`GameState.econ_state`; A1 adds every default to `econ._fill_defaults`)

```
"carts":   {"<cart_id>": {"owner_title": tid, "owner_cid": cid, "carter": cid, "home_fort": fort_id,
            "home_sid": settlement_id, "bought_day": int, "trip": "<trip_id or ''>", "runs": int,
            "earned_d": int, "last": {good, units, from, to, net_d, day, outcome}, "lost_day": 0}},
"cogs":    {"<cog_id>": {"owner_title": tid, "owner_cid": cid, "port": sid, "master": cid or '',
            "commissioned_day": int, "trip": "", "runs": int, "earned_d": int, "last": {...}}},
"ship_masters": {"<port sid>": {"merchant": [cid, ...], "outland": cid or ''}},
"edicts":  {"<county_id>": {"forbid_export": until_day, "assize": until_day, "remit": until_day,
            "buy_grain": until_day}},          # absent / <= today = not in force
"wrecks":  {"<wreck_id>": {"county": cid, "goods": {good: units}, "day": int, "owner_title": tid or '',
            "bound_for": sid or '', "status": "open"|"claimed"|"returned"|"lapsed"}},
"hosts":   {"<host_id>": {"hungry_weeks": int, "week": int}},
"blockade": ["<county_id>", ...],              # rewritten weekly by econ_war
"cog_log": [ {cog_id, master, port_county, customs_d, day}, ... ]   # last 40 arrivals
"deed_marks": {"<key>": day}                    # once-per-period guards for monthly deeds
counties[cid] gains: "xy": [x, y]  (the county LocationNode x, y),
                     "granary": 0|1,
                     "extra_want": {"<work key>": {good: units}},
                     "ravaged_week": int (0 = never)
```

## Catalog additions (A1, `econ_catalog.py`)

- New class `CLS_LUXURY = "luxury"`; goods `wine_cask` (wine, 60d, food 0, rot 0), `furs_bale` (furs,
  120d), `spice_box` (spices, 200d). Weekly demand per 100 people, Towns/Cities only (a county whose
  people total ≥ 600): wine 0.2, furs 0.05, spices 0.03. Nothing in the realm makes them: only
  outland cogs bring them (Wave 3), merchants may carry them inland by margin.
- `ASSIZE_BAKERY_MULT = 0.5`, `GRANARY_ROT_MULT = 0.5`.
- `CART_LOTS = 2`, `COG_LOTS = 30` (the lord's cog), merchant cogs 30-50 lots, `LOT_UNITS = 10` exists.

---

## ROUND A — seven builders in parallel (disjoint files)

### A1 — econ core for the later waves (Argon)
**Owns:** `backend/db/econ_catalog.py`, `backend/db/econ.py`, `backend/db/econ_step.py`.
NEW probe `backend/db/econ_w2_probe.py`.
- Every shared-state default above in `_fill_defaults`; the catalog additions.
- `econ.edict_active(st, cid, name, day_ord) -> bool` (until_day > day_ord);
  `econ.set_edict(st, cid, name, until_day)` (keeps the later of old/new);
  `econ.set_extra_want(st, cid, key, wants: dict)` / `econ.clear_extra_want(st, cid, key)`.
  `target_of` / `wanted_goods` include the sum of `extra_want` for the good.
- **Assize**: while `assize` is in force in a county, its bakeries make `ASSIZE_BAKERY_MULT` of their
  run (econ_step), and `price_d(st, cid, "bread_batch")` never exceeds the catalog base (use
  `st["last_day"]` as today inside `price_d`).
- **Granary**: a county with `granary` 1 rots its FOOD goods at `GRANARY_ROT_MULT` of the rate.
- Luxury demand in the weekly consumption (Towns/Cities rule above); luxuries priced like any good.
- **County xy**: `ensure_seeded` and a backfill for records missing `xy` (ONE query over County
  LocationNodes when any record lacks it) store `[x, y]`. Both harvest call sites (`econ._seed_stores`
  and `econ_step` harvest) call `fe.harvest_mult(cid, d, xy=c.get("xy"))` — A3 adds that keyword.
- **Stop rule:** no other file. **Proof:** `econ_w2_probe` — luxury goods exist and are demanded only
  in big counties; an assize halves a bakery's run and caps bread; a granary halves food rot;
  extra_want raises a good's target and makes it wanted; edicts expire; every county has xy after load;
  defaults present on an old econ_state.

### A2 — sea lanes and ports (Argon)
**Owns:** NEW `backend/db/sea_lanes.py`; NEW probe `backend/db/sea_lanes_probe.py`.
- A per-world cache (the `merchant_travel._W` pattern, rebuilt when the conn changes) from at most
  three queries: seas (`type='Sea'`, id, x, y), BORDERS among Sea nodes and between Sea and County
  nodes, and Town/City settlements with their county (via CONTAINS) and blob `has_sea`.
- `ports(conn) -> dict` `{sid: {"county", "seas": [sea ids its county borders], "component", "x",
  "y", "rank", "dist"}}` — **(corrected 10-23, measured) there is no 'Town'/'City' node type: a
  county's town is `LocationNode type='Settlement'` (Town or City by `econ_catalog._settlement_rank`;
  villages are `type='Village'` and are never ports). A port is a `Settlement` whose county BORDERS at
  least one `type='Sea'` node (never `'Lake'`) and whose (x, y) lies within `PORT_REACH = 25` map
  units of the exterior of one of those Sea polygons (`LocationNode.polygon` JSON; shapely, as
  map_generator uses)** — the client draws a quay and a moored cog at a town within 25 units of the
  shore, so the player sees a port exactly where there is one. The blob `has_sea` (6 units, lakes
  included) is NOT the test. Never depends on a Docks structure. Measured: northwatchmoor (10-22) 60
  ports, herlote (09-17) 27, blackwatergard (08-02) ~1.
- **Probe world for this wave: `northwatchmoor-81ea56`** (the newest; the repo testbed
  blackwatergard predates the coast). The orchestrator runs these probes with `--world
  northwatchmoor-81ea56`.
- `component_of(conn, sea_id)`; `same_waters(conn, sid_a, sid_b) -> bool`.
- `itinerary(conn, src_sid, dst_sid) -> dict | None`: shortest path over the Sea–Sea graph (centroid
  distance) from a sea of the source county to a sea of the destination county, in **the same dict
  shape `merchant_travel._carriage_itinerary` returns** (read it first and mirror every key the row
  builder and `journey_runtime.advance_party` read), with `path = [src_sid, sea..., dst_sid]` and
  minutes at `COG_UNITS_PER_DAY = 220` map units a day over 480 sailing minutes; add `"by_sea": True`
  and `"sea_nodes": [...]`. None when not in the same component.
- `edge_sea(conn, component) -> sea_id` (the component's sea nearest the map's bounding edge, for
  cogs from beyond the map) and `outland_itinerary(conn, dst_sid)` / `outland_return(conn, src_sid)`
  in the same shape (from/to the edge sea; the off-map end is the edge sea itself).
- `coast_counties(conn, sea_id) -> list[cid]` (counties bordering that sea, sorted) and
  `cove_seas(conn) -> set` (seas bordering a county that holds a "Smuggler's Cove" landmark node —
  find how landmarks are stored by grepping `landmark_probe.py` / `poi_generator.py`).
- **Proof:** `sea_lanes_probe` on a world copy: every port's county borders a true Sea; no lake
  county is a port; an itinerary exists between two ports of one component and not across
  components; every inner path node is a Sea; minutes > 0; print the world's port count (old worlds
  may have 0-2: then the probe passes with a SKIP line and the orchestrator supplies a coastal world).

### A3 — the summer's weather moves the harvest (Argon)
**Owns:** `backend/db/weather.py`, `backend/db/finance_engine.py` (ONLY `harvest_mult` and its
`_render_month` call), `backend/main.py` (ONLY the duplicated harvest formula ~3933).
NEW probe `backend/db/summer_harvest_probe.py`.
- `weather.summer_wetness_at(x, y, harvest_year) -> float` in [0, 1], PURE: bilinear interpolation of
  `h01(f"summer|{i}|{j}|{harvest_year}")` over a lattice of `SUMMER_CELL = 300` map units, so
  neighbouring counties share a summer and distant ones differ.
  `weather.summer_factor(w) -> float = 1.07 - 0.14 * abs(w - 0.5) * 2` (0.93..1.07, mean ≈ 1.00: a
  drought or a drowned summer both cut the harvest).
- The weather's summer fronts follow it: in June-August, the front spawner's choice of rain vs fair
  kinds at a spawn point leans by `summer_wetness_at` of that point for the current harvest year
  (harvest year = year if month ≥ 9 else year - 1; for June-August that is the coming September's
  year, i.e. `year`) — what the player SEES in summer and what the harvest gets must agree. Keep the
  state within its 1,440-byte budget; change no front shape; weather_probe must stay green.
- `finance_engine.harvest_mult(county_id, d, xy=None)`: today's value × `weather.summer_factor(
  weather.summer_wetness_at(xy[0], xy[1], harvest_year))` when `xy` is given, unchanged when not.
  `_render_month` passes the county's xy from the econ dict it already has in scope (find how econ
  reaches the month; if it is not in scope there, pass `xy=None` and say so under Blockers).
- main.py ~3933: call `harvest_mult` (with xy from `econ.load(conn)`'s county record) instead of the
  duplicated formula, so the gossip matches the harvest. No other main.py change.
- **Proof:** `summer_harvest_probe` — factor range and mean over a lattice; neighbouring points
  correlate more than distant ones; `harvest_mult(c, d, xy)` stays within 0.65..1.34; the September
  harvest year boundary; determinism.

### A4 — works that need materials; real mills and mines; the granary; the steward buys honestly (Argon)
**Owns:** `backend/db/finance_works.py`, `backend/db/finance_policy.py` (ONLY `_week_focus_stores`).
NEW probe `backend/db/works_materials_probe.py`; update `backend/db/works_probe.py` if it breaks.
- `WORK_MATERIALS = {key: {good: units}}`: `ind:mill`/`mill` stone 20 timber 30; `ind:bakery` stone 15
  timber 10; `ind:brewery` timber 20; `ind:smith` stone 10 iron_bar 5; `ind:kiln` stone 10;
  `ind:mine`/`mine_works` timber 40 iron_bar 5; `ind:quarry` timber 10 iron_bar 3; `ind:weaver`
  timber 15; `ind:fishery` timber 25; `ind:saltern` stone 10 timber 10; `ind:salter` timber 15;
  `ind:woodcutter` iron_bar 3; `ind:shepherds` timber 10; `granary` stone 40 timber 30; `cog` timber
  120 iron_bar 15 cloth_bolt 20 (A4 adds the `cog` WORK; see below). Other works: none.
- On `start_work`: the active record gains `"materials": {good: units}` and `"got": {}`, and
  `econ.set_extra_want(econ_st, cid, f"work:{key}", missing)` so markets, carts and merchants see it.
- Each `week_step`: the steward buys what is still missing from the COUNTY store at the county price
  (`econ.take`, paying `econ.price_d × units` from the lord's title purse with `purse.transfer`, key
  per week); `weeks_done` advances only once every material is in, else `stalled += 1` and the record
  carries `lacks: [goods]` for the view; on completion `econ.clear_extra_want`. A work started before
  this wave (no `materials` key) finishes as before.
- Legacy `mill` and `mine_works` completion ALSO raise the real industry (`add_industry_level` kind
  `mill` / `mine`), keeping their render adders (the lord's multure and dues on them).
- New work `granary` (cost 1200d, 4 weeks): completion sets `econ.county(econ_st, cid)["granary"] = 1`;
  `can_start` refuses a second.
- New work `cog` (cost 2400d, 8 weeks, materials above): startable only in a county with a PORT
  (`sea_lanes.ports(conn)` — lazy import inside the function; A2 builds it in parallel; treat an
  ImportError as "no port"); completion calls `cogs.on_commissioned(conn, econ_st, title_id, cid,
  day_ord)` (lazy import, guarded: B2 builds it next round; on ImportError keep the record
  `built` and log).
- Wherever works read the econ dict, use the one already in scope (ctx / the weekly econ); never
  `econ.load` inside the daily pass.
- `_week_focus_stores`: buy the food from the store of the lord's best-fed HELD county whose band is
  Enough or better (`econ.take` there, at its `price_d`), never from nothing; if none can spare it,
  buy nothing and push a tiding ("The steward finds no grain to spare in your counties."). Keep the
  week throttle, budget and barn_give.
- **Proof:** `works_materials_probe` — a started ind work stalls without stone and finishes after
  stone is in the store; materials leave the store and coin leaves the purse; a legacy mill raises
  the mill industry; a granary is refused twice; the stores focus takes grain out of a county store
  (store falls by what the barn gains).

### A5 — riding with a lot (Argon)
**Owns:** `backend/db/trade_engine.py`, `backend/db/trade_catalog.py`, `backend/db/travel_events.py`
(ONLY the player's bandit branch), `backend/travel_api.py` (ONLY mode selection for a party with
lots). NEW probe `backend/db/lot_ride_probe.py`.
- `trade_catalog.GOODS` reads the price of every econ commodity key from `econ_catalog.GOODS` instead
  of repeating it (one price), so the luxury goods A1 adds appear without a second edit.
- **Any Market buys a lot** the player carries: the Market's counter view lists each carried lot under
  the player's sellables with its price = `LOT_UNITS × n × econ.price_d(the Market's county) ×
  haggle_sell`; `sell_lot` pays that and `econ.give`s the units to that county store (load/save econ
  as trade requests already do). A lot bought in one county and sold in a dearer one is profit.
- `CARRY_LOTS_MAX = 4` lots on the party; `buy_lot` refuses more ("Your wains are full.").
- A party whose leader carries any lot plans its route in CARRIAGE mode (carriage speed, no mountain
  passes): find where travel_api chooses the mode and apply it there; walking/riding without lots is
  unchanged.
- Player bandits while carrying lots: `ride` (spur through) is not offered; `pay` costs no coin but
  they take a third of the lots (ceil, by item, sorted by id); `stand` and lose → every lot is taken;
  `stand` and win → kept. Taken lots are deleted (the goods are gone, banditry +1 as today).
- **Proof:** `lot_ride_probe` — buy a lot in county A, sell it at a Market in county B for B's price,
  B's store rises by the units; a fifth lot is refused; the travel mode with a lot is carriage; a
  forced pay takes a third, a forced lost stand takes all.

### A6 — war and want (Argon)
**Owns:** `backend/db/war_engine.py` (siege supply + provisions + the siege-end barn draw only),
NEW `backend/db/econ_war.py`, `backend/db/war_probe.py` (only assertions this changes).
NEW probe `backend/db/war_want_probe.py`.
- `econ_war.hosts_eat(conn, st, fin_state, d_ord, events=None) -> dict` (called WEEKLY by the
  orchestrator from `finance_sweep.weekly`): ONE query for live hosts (state camped|marching|
  besieging): id, war_id, owner_title, side, banners, state, loc_id, detail; the host's county is
  `_plan_county(detail, d_ord)` for a routed march, the county containing `loc_id` when camped or
  besieging (one batched lookup), and its OWNER's home county for a Tier-B march with no route (it
  marches on its own lands). Men = banners × the war engine's men-per-banner constant (find it;
  never invent one). Need = men × 7 person-days a week (full board on campaign), eaten from that
  county's store via `econ.take` by EAT_ORDER (`ec.eat_from_stock` pattern).
  - **Ravaging**: when the county's top liege is on the OTHER side of the host's war, the host takes
    twice its need (waste and plunder), `fin_state` unrest of that county +5 (clamp 0-100, the
    `month_people` pattern), `ravaged_week` stamped, a tiding to both lords, and once per war per
    county `deeds.record(conn, "ravage_lands", <host commander or owner holder>, county_id=...)`
    (A7 adds the kind; call it inside try/except and log on failure).
  - **Hunger**: when the store cannot meet the need, `hosts[hid].hungry_weeks += 1` and the host
    loses `ceil(banners × 0.05 × short_frac)` banners by one UPDATE (the :3709 statement pattern),
    never below 1; a fed week resets `hungry_weeks`.
  - Writes `st["blockade"]` = sorted coastal counties (county BORDERS a Sea) that hold an enemy host
    of their liege or are the target of a siege this week.
  - Replay-safe by `hosts[hid].week` (skip a host already fed this week).
- **Siege supply = the barn**: at investment, when the besieged fort holds a barn in econ
  (`econ.barn_food_pd(st, fort_id)`, read with ONE `econ.load(conn)` on that event day only),
  `supply = clamp(barn_pd // max(1, garrison_men), SIEGE_MIN_DAYS=10, SIEGE_MAX_DAYS=240)`; a fort
  with no barn keeps today's formula. The player's seat uses the same rule (its barn) instead of
  `SIEGE_PLAYER_SUPPLY`; the `prep_provisions` chip, instead of +15 days, BUYS
  `PROVISIONS_SUPPLY_DAYS × garrison_men` person-days of grain into the barn at the capital's price
  (econ.load → barn_give → econ.save at that moment) — so it lengthens the larder by the same days.
  Quiet siege days still write NOTHING. When a siege ends (falls, lifts, peace), the barn is drawn
  once by `min(barn, days_besieged × garrison_men)` person-days (`econ.barn_eat`; load/save at that
  event). Update war_probe's supply assertions to the new rule (section X "provisions lengthen the
  larder exactly" becomes "by PROVISIONS_SUPPLY_DAYS days"); keep the zero-write assertion green.
- **Proof:** `war_want_probe` — a host in its own county drains that store by men×7 a week; in an
  enemy county it drains twice and raises unrest; a host in an empty county shrinks; a besieged seat
  with a full barn holds longer than one with an empty barn; provisions add their days; the siege end
  draws the barn; blockade lists a besieged port county.

### A7 — the new deeds (Argon)
**Owns:** `backend/db/deed_catalog.py`, `backend/db/virtues.py`, and the deed narration branches in
`backend/db/deeds.py` that a new non-crime kind needs (find them by following an existing simple
lordly deed such as an alms or largesse kind through `deed_catalog._ROWS`, `render_known`,
`render_secret`). NEW probe `backend/db/econ_deeds_probe.py`.
- Kinds (none is a crime): `open_granary` (shows Compassionate, Generous), `hoard_in_dearth`
  (betrays Compassionate, Generous), `claim_wreck` (betrays Generous), `return_wreck` (shows Generous,
  Honest), `ravage_lands` (betrays Compassionate). Family: the lordly/realm family the alms deeds use.
- Narration (fixed text, yours) that reads naturally for a knower who heard it ("opened his barns to
  the hungry of <county>"), following the existing render patterns; no prompt text.
- **Proof:** `econ_deeds_probe` — each kind records via `deeds.record`, renders for a knower, has a
  DEED_VIRTUES entry; esteem's judge returns the expected poles.

---

## ROUND B — after round A is audited (disjoint files)

### B1 — the steward's carts (Argon)
**Owns:** NEW `backend/db/carts.py`, `backend/db/merchant_travel.py`, `backend/finance_api.py`.
NEW probe `backend/db/carts_probe.py`.
- A cart = a wain, oxen and a real CARTER soul. `CART_COST_D = 480`, upkeep 10d a week (paid in
  `carts.weekly` from the owner title's purse, ledger key per week), cap per lord `2 + stw // 5`.
- `carts.buy(conn, pid, title_id)`: pays, mints the carter with `placeholder_generator.mint_master`
  at the lord's seat (role "Carter", deterministic key), adds the cart record.
  `carts.sell(conn, pid, title_id, cart_id)`: refused while out; refunds half; the carter stays a
  resident. Both do `econ.load` → change → `econ.save` (API requests). finance_api: `POST
  /api/finance/cart/buy {title_id}`, `POST /api/finance/cart/sell {title_id, cart_id}`.
- `carts.weekly(conn, fe, fin_state, d, d_ord, econ) -> dict` (`{lines, gold_delta, tidings}` like a
  sweep module; the orchestrator wires it into `finance_sweep.weekly` after `econ_step.week_step`):
  the owner is the current holder of `owner_title` (refresh `owner_cid`); a cart whose carter is
  dead/gaoled/outlawed idles 2 weeks then a new carter is minted. For each idle cart (sorted), the
  STEWARD (`finance_policy._steward_stw`; none = 5) picks ONE run with
  `finance_policy.rank_trade_runs` (its candidate format — read it), carrying `CART_LOTS ×
  LOT_UNITS` units, origins/destinations within 3 road hops of the lord's held counties
  (`merchant_travel.hop_table`), in this order of duty:
  1. a `buy_grain` edict, a held county Lean or worse, or focus `stores`: fetch FOOD from the
     best-fed county in reach into the wanting county (or into the barn under focus `stores`);
  2. a held county's works `extra_want` materials: fetch them from the cheapest county holding them;
  3. focus `trade` with a `trade_good`: carry that good out of a held county with a surplus to the
     best market, or into the capital if it is wanted there;
  4. otherwise the best margin of any good out of a held county's surplus (or the barn) — TF's line.
  Never carry food OUT of a county under `forbid_export`. Buying at the origin: from the lord's own
  barn is free; from a county store `econ.take` at its `price_d`, paid from the title purse.
- The run is a `merchant_run` row built by `merchant_travel._build_row` with new keyword args
  `cart_id`, `owner_title` (leader = the carter; cargo carries both; `sponsor_cid` = the owner);
  escort = the owner's escort-duty men shared across his live carts (clamped by
  `clamp_train_escorts`). Cart rows never count toward the merchant train caps or the merchant
  rosters, never spawn from `spawn_weekly`.
- `merchant_travel.on_arrival` for a cart row: the units go to the destination county store (or
  the barn), the SALE (units × destination `price_d`) is paid to the owner title (`purse.transfer`
  from None), dues only when the destination county is not the owner's; the cart's `last`, `runs`,
  `earned_d` update; the return row carries `cart_id`, and its arrival frees the cart (`trip` '').
  `on_bandits` for a cart row: as for merchants; a killed carter loses the cart (record removed,
  tiding); a robbed cart comes home empty.
- `merchant_travel` spawn and carts obey `forbid_export` for food goods
  (`econ.edict_active(st, cid, "forbid_export", d_ord)`).
- `carts.view(conn, econ, title_id) -> dict` for the Trade tab: `{cap, cost_d, upkeep_d, carts:
  [{id, carter, carter_name, state: home|out|returning|idle_no_carter, where, good, units, last,
  runs, earned_d}]}`.
- **Proof:** `carts_probe` — buy a cart (purse falls, a carter soul exists); a week with a Lean
  county sends it for food; it arrives and the store rises, the lord is paid for a sale run; it comes
  home; sell refused while out; a killed carter loses the cart; forbid_export blocks a food run.

### B2 — cogs: merchant cogs, outland cogs, the lord's cog (Argon)
**Owns:** NEW `backend/db/cogs.py`, `backend/db/travel_events.py` (ONLY a `by_sea` guard),
`backend/db/rider_fog.py` (descriptor + PUBLIC_KINDS), `backend/tick_engine.py` (ONLY adding the cog
kinds beside the merchant kinds in the clock throttle and the arrival dispatch).
NEW probe `backend/db/cogs_probe.py`.
- Kinds `cog_run` / `cog_return`; rows built in the merchant row shape with `sea_lanes.itinerary`
  (A2), `mode: "carriage"`, `by_sea: True`, leader = a real ship master soul minted per port with
  `mint_master` at the port settlement (role "Shipmaster"; outland: role "Shipmaster", one per port,
  `ship_masters[port]["outland"]`). `travel_events` gives a `by_sea` row NO road interruptions.
- **Merchant cogs**: weekly, ≤ `1 + ports // 8` sailings, active cap `2 + ports // 6`, by margin
  between two ports of one component (price at destination − origin − customs), 30-50 lots of real
  units taken from the origin store; arrival gives them to the destination store; **customs** =
  cargo value // 12 to the destination port county's liege through `state["train_dues"]` (the
  merchant dues pattern) and a `cog_log` entry; the return row sails home.
- **Outland cogs**: weekly, none in December-February, `h01` 0.5 a week per component with a port:
  a cog from `sea_lanes.edge_sea` sails to the component's dearest-luxury port bringing 8-15 lots of
  wine and 2-6 lots each of furs and spices (`econ.give`), and on arrival BUYS up to 30 lots of the
  port county's surplus wool, salt and grain (`econ.take`; never food under `forbid_export`), then
  sails back to the edge and is gone. Customs on both cargoes.
- **The lord's own cog**: `cogs.on_commissioned(conn, econ_st, title_id, county_id, day_ord)` adds a
  record at that county's best port; the steward routes it weekly exactly like a cart (B1's duty
  order, `COG_LOTS × LOT_UNITS` units, between ports of its component, upkeep 40d a week);
  `cogs.view(conn, econ, title_id)` in the carts.view shape.
- **Risk at sea**, per sailing day by `h01`: storm (December-February 4%, March/November 2%, else
  0.5%) → the cog founders: a wreck record on `sea_lanes.coast_counties` of the current sea node
  (first, sorted) with the cargo, the master drowned (`death_engine.kill` with an EXISTING cause —
  grep the causes; never invent one), the row dissolved; pirates on a sea in `cove_seas` (3% a day)
  take a third of the cargo.
- **Blockade**: no cog sails to or from a port whose county is in `st["blockade"]`.
- `cogs.daily_step(conn, fin_state, day_ord, econ=None)` mirrors `merchant_travel.daily_step` for
  cog rows (the orchestrator wires it into the finance daily list); `cogs.on_arrival` returns the
  return row (tick_engine and daily_step both call it).
- rider_fog: `cog_run`/`cog_return` → "A cog under sail", public.
- **Proof:** `cogs_probe` on a coastal world (the orchestrator supplies one if the probe world has
  < 2 ports in one component: SKIP otherwise) — a merchant cog moves units between ports and pays
  customs; an outland cog lands wine and takes wool; a commissioned cog is routed; a forced storm
  leaves a wreck and a dead master; a blockaded port gets no sailing.

### B3 — hunger as politics: the dearth matter, edicts, wrecks (Argon)
**Owns:** NEW `backend/db/econ_edicts.py`, `backend/db/finance_matters.py`, `backend/db/matters.py`
(ONLY motion registration/validation if new kinds need it), `backend/db/finance_sweep.py` (ONLY a
branch in `apply_decision`), `backend/db/finance_engine.py` (ONLY the in-kind render skip under
`remit`). NEW probe `backend/db/dearth_matter_probe.py`.
- Matters (view, the banditry pattern): `dearth:{cid}` when a held county is Dearth or Famine;
  `wreck:{wid}` for an open wreck on a held county. Motions, all structured `{kind, args}`:
  `econ_open_barn {county_id}`, `econ_buy_grain {county_id}`, `econ_forbid_export {county_id}`,
  `econ_assize {county_id}`, `econ_remit {county_id}`, `econ_claim_wreck {wreck_id}`,
  `econ_return_wreck {wreck_id}`.
- `econ_edicts.apply(conn, fe, pid, title_id, motion, by="decree") -> dict` (econ.load → change →
  econ.save; finance_sweep.apply_decision delegates these kinds to it):
  - open_barn: move food from the lord's barn into the county store, up to 8 weeks of the county's
    need (`econ.barn_take` → `econ.give`, EAT_ORDER); in Dearth/Famine record `open_granary`.
  - buy_grain: buy up to 4 weeks of need from the best-fed county within 3 hops at its `price_d` ×
    1.2 (carriage), paid by the title purse (`econ.take` there, `econ.give` here); set the
    `buy_grain` edict 28 days (the carts and cogs then fetch for it).
  - forbid_export: edict 56 days. assize: edict 56 days. remit: edict 90 days and that county's
    unrest −3; `finance_engine` skips the county's in-kind render while `remit` is in force.
  - claim_wreck: food goods to the barn, others to the county store, `claim_wreck` deed;
    return_wreck: the goods to the store of the port it was bound for (or the county store when
    none), `return_wreck` deed. One decision per wreck; an open wreck lapses after 30 days into the
    county store (the people scavenge it).
- `econ_edicts.month_check(conn, econ, fin_state, d) -> dict` (the orchestrator wires it into the
  month): `hoard_in_dearth` — a lord whose barn holds > 12 weeks of his household's need while a held
  county has been Dearth/Famine ≥ 4 weeks and no open_barn in 60 days; once per 180 days per lord
  (`deed_marks`); spread to that county's people through the word (`deeds.record` with the county,
  then the word pattern the alms deeds use — find it).
- NPC lords use the same `apply` with `by="ai"` (B6 calls it).
- **Proof:** `dearth_matter_probe` — a Dearth county raises the matter with five motions; open_barn
  moves food and records the deed; buy_grain moves units and costs coin; forbid_export stops a
  merchant food run; assize caps bread; remit skips the render; a wreck can be claimed once.

### B4 — market crimes (Argon)
**Owns:** `backend/db/justice_model.py`, `backend/db/justice_engine.py`, `backend/db/deed_catalog.py`,
`backend/db/deeds.py` (crime branches), the drama_actions file the touch-point list names, NEW
`backend/db/market_crimes.py`. NEW probe `backend/db/market_crimes_probe.py`.
- Crimes `forestalling` (buying up food before market in a hungry county to sell dear), `false_measure`
  (a master's short weight), `smuggling` (landing a cargo past the customs) — each through all 8
  touch points (`moot_prompts.DOOM_WORDS` entries are PROMPT TEXT: leave a `# TODO(orchestrator)`
  stub entry, the orchestrator writes them).
- `market_crimes.weekly(conn, econ, fin_state, d_ord) -> dict` (wired by the orchestrator): in a
  county Lean or worse, a merchant on its roster (`econ["merchants"]`) with high greed
  (`temperament.values_for`) forestalls with `h01` odds; a bound industry master with high greed gives
  false measure (rarer); a ship master in `cog_log` who paid no customs smuggles. Each is a
  `deeds.record` with the crime key, so it reaches the lord's justice as the theft crimes do (follow
  how `finance_policy._unrest_theft` raises one). At most 2 crimes a week realm-wide.
- **Proof:** `market_crimes_probe` — each crime records and opens a case through the existing
  justice path; doom words stubbed; at most 2 a week.

---

## ROUND C

### C1 — the NPC lords answer by temper (Argon) — `backend/db/ruler_ai.py`; extend `ruler_ai_probe`.
- In Dearth/Famine: compassion high → `econ_edicts.apply(... econ_open_barn, by="ai")`; greed high →
  nothing (the hoard check will find him); rationality → `econ_buy_grain` when the treasury allows
  (the missing Wave 1 emergency grain). Wrecks: greed or low compassion → claim, else return.
  Once a month, in the existing `month(conn, ctx)` loop; econ is loaded ONCE for the loop and saved
  once after it (outside any txn).

### C2 — the Span (Flash) — `backend/db/span_engine.py` only.
- "While you are away" lines for the lord's carts and cog (runs, earnings, losses) and a WAKE when a
  held county crosses into Famine.

### Orchestrator (not builders)
Wiring into `finance_sweep` (carts.weekly, cogs weekly + daily_step, econ_war.hosts_eat,
market_crimes.weekly, econ_edicts.month_check, the economy_view `carts`/`cogs`/`edicts`/`wrecks`),
FACTS lines (carters, ship masters, harbourmaster, customs, dearth edicts, ravaging, the barn opened
or hoarded), DOOM_WORDS, all UI (Trade tab: carts/cog/sponsor; Economy map mode; county card food
band/goods/bread price; TradePanel lots; cog movers), the phantom check, probes, the gate.

## Out of scope, named
NPC lords buying carts or cogs (merchants serve their realms); river barges and the ferry; a
warehouse work; skimming the barn; animated carts in 3D; foreign souls beyond one shipmaster a port.
