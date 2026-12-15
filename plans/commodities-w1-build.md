# Commodities — Wave 1 BUILD SPEC (plan v3, 2026-10-23)

The design is `plans/commodities.md` (v2, Argon-reviewed). This file is what the builders build:
the v3 changes the user asked for, the ONE shared state shape, the catalog, and each phase's files,
functions and stop rules. **A builder reads this file in full, then only its own phase.**

## v3 — what the user changed (10-23, after reading v2)

1. **The economy runs behind the scenes.** The ruler has only a few levers: start a NEEDED work
   (the steward asks for it), hire a better steward (exists: council appoint), set the steward's
   FOCUS (and a TRADE GOOD), sponsor a train (exists in the backend), patrol/escort (exist).
2. **The steward runs the lord's carts and cogs** by his stewardship (Wave 2/3, not this wave).
   In Wave 1 the steward's trade focus works through merchant trains he sponsors.
3. **Merchants are REAL souls**, moved on the map by the server the way couriers are, who can be
   met, robbed and killed, and who know what they are doing when approached.
4. **Production needs its worker**: "if the smithy gets killed or doesn't go to work, that product
   doesn't get made that day."
5. **Every working soul knows its trade** (FACTS lines — the orchestrator writes those, not you).
6. **Banditry matters**: a robbed train's goods are gone; a merchant can die on the road.

## Facts the design rests on (Flash reads 10-23, cited)

- Craftsman souls exist ONLY where the player has been: structures and their staff are minted on
  first visit (`generate_on_demand._populate_structure` → `placeholder_generator.
  generate_placeholder_staff`); at world-gen only the player's county has structures
  (`population_engine.py:5122`, `poi_generator.py:4066`). So production uses **level of detail**:
  an industry with a REAL bound master is gated by that soul; one without is worked by an
  abstract crew at the same average rate. A first visit must never change a county's expected output.
- When a master dies nobody replaces him (`death_engine.py:1082` refills fort households only).
- Character status columns: `is_dead` (BOOLEAN), `died_on` (DATE), `sick_until_day` (INT64),
  `gaoled_until_day` (INT64); away = in `GameState.journeys` (`journey_runtime.travelling_cids`).
  Batched read precedent: `bulk_reads.py:235` (`MATCH (c:Character) WHERE c.id IN $ids`).
- Couriers: an existing household soul, a `post_run` journey row (`noble_travel._build_trip`),
  `auto: True`, advanced by `journey_runtime.advance_party` on the game clock in `/api/tick`
  strides and in The Span (`span_engine` → `tick_engine._advance_journeys`); LOCATED_IN stays at
  home while riding (`travelling_cids` is the authority); on arrival `arrive_party` relocates and
  the hook RETURNS the return-trip row (registering it directly is clobbered).
- Merchant trains today: fake rider `train_<id>`, refused by `journey_runtime.py:190-195`, moved
  by `merchant_travel.daily_step`; NPC dues never collected (`finance_engine.py:717-720`).
- Bandits for auto journeys auto-resolve (`travel_events.auto_policy`); the leader is never killed
  (`travel_events.py:491`); a dead NPC leader dissolves the journey row (`death_engine.py:611-619`);
  the road-death pattern moves LOCATED_IN to the stop before `death_engine.kill(conn, cid, 'road',
  killer_cid=...)` (`travel_events.py:513-516`).
- The steward has NO missions and his duty has no code; envelopes live in `finance_policy`
  (`POLICY_DEFAULTS`, `_CHOICES`, `policy_next` promoted after the month); stewardship 0-20 is
  `finance_engine.stewardship_of`; his works pick (`finance_works.officer_goal`) is "the cheapest".

## Rules for EVERY builder (restated in every brief)

- Read AGENTS.md. Kuzu law 10: every node CREATE writes every STRING column ('' / []), never a
  None parameter. Never `LIMIT 1` without `ORDER BY`. No new column on a node table.
- **Never write economy state onto a Structure blob** (trade_engine rewrites whole blobs).
- **`econ_state` is loaded and saved ONLY by `db/econ.py`'s `load`/`save`**, and never inside
  `finance_engine._atomic` or any transaction that can roll back (a >1.5 KB string in a rolled-back
  txn wedges the row).
- **Perf budget**: the economy adds at most 3 Kuzu statements per `finance_engine.daily_pass` call
  (econ load, one batched status read, econ save), never per county and never per caught-up day.
  The daily pass is already slow (~145 s a game-year, 97% Kuzu).
- **Determinism**: every roll is `h01(key)` (crc32) on stable keys; no `random`; iterate dicts in
  `sorted()` order. A day stepped daily and the same days caught up in one call must give the
  same state (probe_finances section G compares them).
- Do NOT run npm, npx, tsc, pytest, any install, any `*_probe.py` or `run_probes.py`. The
  orchestrator runs probes. Grep first; read only line ranges; never read a whole file over ~1500
  lines. Immediately before you write a call into another module, re-open that function and copy
  its signature; never write a call from memory.
- Edit ONLY the files your phase owns. Other builders are editing other files right now.
- Where it matters, think from the player's perspective: will this work the way they would expect?
  How might they try something unaccounted for — another order of actions, doing it twice, walking
  away halfway, a save from before the epic, a time-skip of months? Handle it or name it under
  `Blockers:`.
- End with `## Summary of Changes` (every file touched and what changed) and a `Blockers:` line.
  Before writing it, run `git diff --stat` and describe only what the diff shows.

---

## The shared state: `GameState.econ_state` (JSON; ONE writer module `db/econ.py`)

```
{
 "v": 1,
 "seeded_day": int,            # day_ord the doctor seeded
 "last_day": int,              # roll-call cursor (day_ord)
 "last_week": int,             # d_ord // 7 of the last weekly step
 "last_month": "YYYY-MM",      # the last month's people effects
 "counties": {
   "<county_loc_id>": {
     "stock":   {"<good>": float},          # the county market's store (the people's barns)
     "industries": [
       {"id": "ind|<county>|<kind>|<n>",     # stable, n = 0,1,2...
        "kind": "<industry kind>", "level": int (0-3),
        "settlement_id": "<loc id or ''>",   # '' = a wilderness/county site
        "worked": int,                       # crew-days worked since the last weekly step
        "master_cid": "",                    # bound real soul ('' = abstract crew)
        "structure_id": "", "subcat": "",    # the face it is bound to (set by bind_masters)
        "vacant_since": 0}                   # day_ord the bound master died/left; 0 = manned.
                                             # While vacant: NO output, never the abstract crew,
                                             # never re-bound until succession fills it.
     ],
     "harvest_year": int,                    # the harvest year already landed
     "band": "enough", "band_since": int,
     "price": {"<good>": float},             # multiplier on the catalog base, from stock vs target
     "flow":  {"<good>": [made, used]}       # last week, rounded to 0.1
   }
 },
 "barns":      {"<fort_loc_id>": {"<good>": float}},   # the lords' barns (larder = a view)
 "merchants":  {"<settlement_loc_id>": ["<cid>", ...]},# minted merchant rosters
 "succession": {"<industry id>": {"due": int, "how": "promote"|"newcomer", "cid": "<apprentice or ''>"}}
}
```

Units are floats rounded to 2 decimals when written. A missing key always means its default.

## The catalog: `db/econ_catalog.py` (pure data + pure functions, no conn)

**GOODS** — key: (name, base pence/unit, food person-days/unit, weekly rot fraction, class).
The six existing bulk keys keep their ids and prices.

| key | name | base d | food pd | rot/wk | class |
|---|---|---|---|---|---|
| grain_sack | grain | 8 | 25 | 0 | raw |
| fresh_fish_load | fresh fish | 6 | 15 | 0.5 | raw |
| salt_sack | salt | 30 | 0 | 0 | raw |
| wool_sack | wool | 24 | 0 | 0 | raw |
| timber_load | timber | 6 | 0 | 0 | raw |
| stone_load | stone | 12 | 0 | 0 | raw |
| ore_load | iron ore | 40 | 0 | 0 | raw |
| flour_sack | flour | 10 | 30 | 0.02 | processed |
| ale_cask | ale | 8 | 10 | 0.05 | processed |
| fish_barrel | salt fish | 18 | 30 | 0 | processed |
| charcoal_load | charcoal | 8 | 0 | 0 | processed |
| iron_bar | iron | 48 | 0 | 0 | processed |
| cloth_bolt | cloth | 36 | 0 | 0 | processed |
| bread_batch | bread | 12 | 36 | 0.15 | finished |
| tools_crate | tools | 64 | 0 | 0 | finished |
| arms_crate | arms | 96 | 0 | 0 | finished |

**EAT_ORDER** (food is eaten in this order): fresh_fish_load, bread_batch, ale_cask, flour_sack,
fish_barrel, grain_sack.

**INDUSTRIES** — kind: faces (OCCUPATIONS subcategories it binds to), master role (as in
OCCUPATIONS), weekly capacity per level at a full 6-day crew, recipe(s) `(inputs, outputs)` per
unit of capacity. Raw industries have no inputs.

| kind | faces | master role | cap/level/wk | recipe per unit |
|---|---|---|---|---|
| mill | Watermill, Windmill | Miller | 120 | grain 1 → flour 1 |
| bakery | Bakery | Baker | 80 | flour 1 → bread 1 |
| brewery | Brewery, Tavern | Brewer / Tavern Keeper | 40 | grain 1 → ale 1 |
| fishery | Fisherman's Hut, Fishing Pier, Fishing Shack | Fisherman | 25 (river) / 40 (sea) | → fresh fish 1 |
| saltern | Salt Pan, Salt Pans | Salter | 20 | → salt 1 |
| salter | Fish Market | Fishmonger | 20 | fresh fish 2 + salt 0.5 → salt fish 1 |
| woodcutter | Woodcutter's Cabin, Logging Camp | Woodcutter | 30 | → timber 1 |
| kiln | Charcoal Kiln, Charcoal Burner's Kiln | Charcoal Burner | 20 | timber 1 → charcoal 1 |
| quarry | Quarry, Stonecutter, Masonry | Quarryman / Stonecutter / Mason | 20 | → stone 1 |
| shepherds | Shepherd's Hut, Grazing Pasture | Shepherd / Herdsman | 15 | → wool 1 |
| mine | Mine (type 'Mine', Iron only) | Mine Foreman | 15 | → ore 1 (level 0 until `mine_works` is built) |
| smith | Blacksmith, Smithy | Blacksmith | 10 | ore 1 + charcoal 1 → iron 1; iron 1 + timber 1 → tools 1; iron 1 + charcoal 1 → arms 1 (greedy by output price ratio) |
| weaver | Weaver | Weaver | 10 | wool 1 → cloth 1 |

A recipe runs only as far as its inputs are in the county store (the TF rule).

**SEEDING** (`seed_industries(county_id, settlements, county_flags, mines, landmarks)` — pure):
per settlement, by its durable blob flags (`has_river, has_sea, has_mountain, has_forest,
has_plains, on_hills`) and type, with `h01(f"ind|{settlement_id}|{kind}")` deciding the optional ones:

- Village: mill (river or plains), fishery (river or sea), saltern (sea), woodcutter (forest),
  kiln (forest, h01 < 0.6), shepherds (on_hills or mountain).
- Town: mill (river or plains), bakery, brewery (h01 < 0.6), smith, weaver (h01 < 0.6), fishery and
  salter (river or sea), quarry (mountain).
- City: as Town with bakery, brewery, smith, weaver all certain and level 2.
- County sites: every existing wilderness landmark node of a face kind and every Iron Mine POI is
  one industry (level 1; a mine level 0 until `mine_works`).
The table is the ONE truth; a Structure that materialises later is only a FACE (binding).

**Demand per week per 100 people** (non-food): tools 0.3, cloth 0.5, timber 1.0, salt 0.5;
arms 0.2 per 100 of the `arms` pool. Inputs (grain, flour, fish, salt, timber, ore, charcoal,
iron, wool) are demanded by the county's industries at capacity.

**Prices**: `mult = clamp((target / max(stock, 0.1*target)) ** 0.6, 0.5, 3.0)`; `target` = 8
weeks of the county's demand (food goods: of its food need share; inputs: 4 weeks of industry
use); a good with no demand: `target = 1`, so a surplus prices low.

**Food bands**: `weeks_left = food_pd(stock) / weekly_need`; `weeks_to_harvest` = weeks to the
next 1 September; `r = weeks_left / max(1, weeks_to_harvest)`:
Plenty r ≥ 1.5 (and weeks_left ≥ 12), Enough ≥ 1.0, Lean ≥ 0.6, Dearth ≥ 0.25, Famine < 0.25.
`weekly_need = people_total * 3.5` (half-board: 0.5 pd a soul a day from the stores).

**Harvest** (the September turn, one harvest year with the render): grain lump =
`fields_workers * 10 * finance_engine.harvest_mult(county_id, d) * tools_mult`;
`tools_mult = 1.10` if the store holds `fields_workers / 20` tools (consumed), else 1.0.

---

## Phases (Wave 1 backend). P0 first; then P1-P5 in parallel (disjoint files); then P1b, P4b.

### P0 — catalog, state, seeding, doctor (Argon)
**Owns:** NEW `backend/db/econ_catalog.py`, NEW `backend/db/econ.py`, `backend/db/schema.py`
(the column only), `backend/db/world_doctors.py` (one doctor + WORLD_REVISION bump),
`backend/db/finance_engine.py` (ONLY: extract the harvest formula at :456-458 into
`harvest_mult(county_id, d)` and call it there — no other change). NEW probe
`backend/db/econ_seed_probe.py`.
**econ.py API (exact names; other phases call these):**
- `load(conn) -> dict` (defaults filled), `save(conn, st) -> None` (skips the write when the JSON
  is unchanged; never inside a txn).
- `ensure_seeded(conn, st, today_ord, d) -> bool` — seeds every county once (industries by the
  table; stores by the date: grain = `fields_workers * 10 * harvest_mult * weeks_to_harvest/52`,
  plus 4 weeks of every other demanded good; barns from each seat fort's current `larder`
  person-days as grain = larder/25; folds any settlement `market_stock` and any CLS_BULK units on
  shop blobs it can find into the county store and deletes `market_stock`). Idempotent.
- `county(st, cid) -> dict` (creates the default record), `take(st, cid, good, n) -> float`
  (what was taken), `give(st, cid, good, n)`.
- `barn(st, fort_id) -> dict`, `barn_take(st, fort_id, good, n) -> float`, `barn_give(...)`,
  `barn_food_pd(st, fort_id) -> int`, `barn_eat(st, fort_id, pd) -> int` (eats by EAT_ORDER,
  returns pd eaten).
- `food_pd(stock: dict) -> int`, `price_d(st, cid, good) -> int` (base × mult, ≥ 1),
  `band_of(st, cid) -> str`, `surplus_goods(st, cid) -> list[str]` (goods whose stock > 1.5 ×
  target, sorted), `wanted_goods(st, cid) -> list[str]` (stock < 0.6 × target, sorted).
- `add_industry_level(st, cid, kind, settlement_id='') -> dict` (for works).
**Doctor:** `econ-seed` (WORLD_REVISION + 1) calls `ensure_seeded` on boot for old worlds;
new worlds are seeded by the same lazy call from `finance_engine.daily_pass` (P2 adds that call).
**Stop rule:** nothing in the sweep, the step, the larder or the trade code. **Proof:**
`econ_seed_probe` — catalog sanity (every recipe's goods exist; every face kind is in
OCCUPATIONS), a seed on a world copy (every county has a record; Village/Town/City industries per
the table; a January world's grain ≈ 8 months of need), idempotence (seed twice = same JSON),
no Structure blob written.

### P1 — the step: roll call, production, consumption, prices, bands, people (Argon)
**Owns:** NEW `backend/db/econ_step.py`, `backend/db/manpower.py`, `backend/db/finance_sweep.py`.
NEW probe `backend/db/econ_step_probe.py`.
- `econ_step.bind_masters(conn, st)` — weekly, ONE query over materialised settlement structures
  and county Mines with their LOCATED_IN souls; binds `master_cid` for each industry whose face
  kind and master role match (sorted; one master per industry; unchanged when already bound and
  alive).
- **(review RB)** The roll call is TWO functions, because one `daily_pass` call covers many days
  and the weekly step runs inside its day loop:
  - `econ_step.read_master_status(conn, st) -> dict` — called ONCE per `daily_pass` call, BEFORE
    the `for d_ord in range(...)` loop: one batched read of every bound master (`is_dead`, `died_on`
    (a DATE — convert with `.toordinal()`), `sick_until_day`, `gaoled_until_day` (INT day
    ordinals), `outlawed`, `home_id`) + the travelling set from `GameState.journeys`; no query at
    all when nothing is bound.
  - `econ_step.roll_call_day(conn, st, d_ord, status)` — called INSIDE the loop for each `d_ord`,
    BEFORE `if d_ord % 7 == 3: fsw.weekly(...)`, guarded by `d_ord > st["last_day"]` and setting it.
    First it fills any succession whose `due <= d_ord`. Then per industry: no work on Sundays
    (`date.weekday() == 6`); vacant → 0; otherwise absent when `h01(f"crew|{id}|{day}") < 0.04`
    (the SAME roll for bound masters and abstract crews, so a first visit changes nothing), and a
    bound master also when dead (died ordinal ≤ day), sick (> day), gaoled (> day), travelling,
    outlawed, or no longer living at the structure (`home_id`). Increments `worked`.
    A bound master found dead, outlawed or banished sets `vacant_since = d_ord` and a `succession`
    entry (`due = d_ord + 14..28 by h01`, `how = promote` when a living soul LOCATED_IN
    `structure_id` holds `"<master role>'s Apprentice"` or `"'s Hand"` (ORDER BY c.id), else
    `newcomer` at +28..56). The master role is `OCCUPATIONS[ind["subcat"]][0]`.
- `bind_masters(conn, st, status)` writes the newly bound masters' status into `status` from its
  own query's columns, so a master bound on a Wednesday mid-catch-up has the same status in a
  daily run and a jump. Its ONE query is 2-hop CONTAINS from the County: `(cty:LocationNode {type:
  'County'})-[:CONTAINS]->(p)-[:CONTAINS]->(b:LocationNode {type: 'Structure'})<-[:LOCATED_IN]-(c:
  Character)` covering settlements, county Mines (their staff live in the Mine's child Structure)
  and wilderness biome points; `ORDER BY` every key; Iron mines only.
- `econ_step.week_step(conn, st, people, d_ord, d) -> dict` — pure over the dict except reading
  `people` (manpower counties, passed in): the harvest lump at the September turn; production
  `min(level*cap*worked/6, inputs)`; consumption (food by EAT_ORDER at `total*3.5`, non-food by
  demand); rot; prices; bands; `flow`; resets `worked`. Returns `{"tidings": [...], "bands":
  {cid: band}}`.
- `econ_step.month_people(conn, st, mp_state, fin_state, d)` — once a month: Plenty growth ×2;
  Lean no growth; Dearth `manpower.shrink_county(… 1%)` with half of it `manpower.migrate`d to the
  best-fed neighbour (merchant_travel's road hop table, hop 1); Famine 3%; unrest deltas into
  `fin_state["unrest"][title_id]` (−1/+2/+5/+10 by band, clamp 0-100; title via
  `manpower.title_of_county`). Stamped by `last_month`.
- `manpower.shrink_county(state, county_id, n)` and `manpower.migrate(state, src, dst, n)`: never
  touch the arms reserved by away banners and hired companies; spread across the other pools so
  `sum(jobs) == total`; clamp immigrants to `cap - total`. **Retire `LARDER_MIN_SHARE` /
  `larder_failed`** (manpower.py:36, 448-464, 544 and finance_sweep.py:144-147) — the food bands
  replace it.
- `finance_sweep.weekly`: call `econ_step.bind_masters` + `econ_step.week_step` AFTER the
  `for tid in sorted(titles)` loop and BEFORE `trains.spawn_weekly`, with the econ dict that
  `finance_engine.daily_pass` passes in (P2 adds that parameter: `weekly(conn, fe, state, d,
  d_ord, econ=None)`; tolerate `econ is None` = no-op). `_people_month` calls
  `econ_step.month_people`. `economy_view` adds `t["stores"]`: per county `{county_id, name, band,
  weeks_left, weeks_to_harvest, stock: [{good, name, units, price_d, trend}], industries: [{kind,
  level, settlement, manned, idle_days, lacks: [goods]}]}`.
**Stop rule:** no finance_engine edits (P2 owns it); no trade code. **Proof:** `econ_step_probe`
(a decade on a world copy: Dearth ≤ 15% of county-years with no trade, Famine ≤ 3%; a forced
bad harvest makes a spring Dearth; a killed bound master stops his industry that day; a Sunday
makes nothing; daily == caught-up), `manpower_probe` updated.

### P1b — succession (Argon, after P1)
**Owns:** `backend/db/econ_step.py` (succession only), `backend/db/placeholder_generator.py`
(a single-soul mint helper). On `due` (inside `roll_call_day`): `promote` replaces the
`"<role>'s Apprentice"` / `"<role>'s Hand"` element of the apprentice's `roles` (STRING[]) with
`OCCUPATIONS[subcat][0]`, keeping "Resident" and any other roles (trade_engine._master_of keys off
that element); falls back to `newcomer` if he died or left. `newcomer` mints ONE master soul (never
`generate_placeholder_staff`, which mints the whole crew) at `structure_id` through a single-soul
helper built on `insert_placeholder_char` (law 10; deterministic id and name by h01). Either way:
`master_cid` = the new soul, his status entered into the in-memory `status`, `vacant_since = 0`,
a tiding for the county's lord. Abstract industries never vacate. **Proof:** `econ_step_probe`
succession section.

### P2 — the barn, the larder facade, provisions, the seam (Argon)
**Owns:** `backend/db/finance_engine.py` (except `harvest_mult`, already done by P0),
`backend/trade_api.py`, `backend/travel_api.py`, `backend/db/travel_model.py`.
- `daily_pass`: `econ = econ.load(conn)` beside `_load_state`; `econ.ensure_seeded`; pass `econ`
  to `fsw.weekly(..., econ=econ)` and into `_run_month`; **(review RB)** call
  `status = econ_step.read_master_status(conn, econ)` ONCE before the day loop and
  `econ_step.roll_call_day(conn, econ, d_ord, status)` INSIDE the loop for each day, before the
  Wednesday `fsw.weekly`; `econ.save(conn, econ)` at the foot beside `_save_state`, and right
  after `_atomic` commits in `_run_month`.
- The month's larder block: the in-kind render takes goods from the county store into the seat's
  barn (by value, food first); the household eats via `econ.barn_eat`; `SET l.larder =
  econ.barn_food_pd(...)` stays an INT statement inside `_atomic`; the struck-once-per-fort rule;
  Duke/King seats resolve to the capital county's fort; `_seat_fort_of` gets `ORDER BY`.
- `larder_of`'s lazy seed and `trade_api._stow_provisions` go through the barn.
- **Dues for every lord**: take train dues for NPC titles too (bulk gold delta, no ledger line).
- Provisions: free days only when leaving the lord's own seat and only as far as the barn has food;
  the draw is stored on the pending trip and refunded to the barn on cancel.
**Proof:** `probe_finances` larder sections + section G; a provisions confirm/cancel check.

### P3 — counters as windows on the store (Argon)
**Owns:** `backend/db/trade_engine.py`, `backend/db/trade_catalog.py`.
- `RETAIL_OF` map (retail good → commodity, per the plan D1); a commodity-backed shelf seeds AND
  restocks to `min(SHOP_STOCK size, county store units × RETAIL_UNITS)`; reading never drains;
  `buy` takes from the county store, `sell`/`sell_lot` give to it; the retail price follows
  `econ.price_d`'s multiplier on the existing list price.
- The Market counter lists bulk goods from the county store (buy a lot = `mint_lot`; sell =
  `sell_lot`), and the restock no longer carries CLS_BULK keys.
- The structure blob keeps only `till/stock/week/haggle` as today.
**Proof:** `econ_counter_probe` (a famine county's bakery shelf is thin; buying draws the store;
talking to the master does not; a visit to an unseen shop seeds capped).

### P4 — real merchants on the road (Argon, two steps)
**Owns:** `backend/db/merchant_travel.py`, `backend/db/journey_runtime.py` (the bypass only),
`backend/db/travel_events.py` (a merchant branch only), `backend/db/tolls.py`,
`backend/db/rider_fog.py` (descriptor only). NEW probe `backend/db/merchant_souls_probe.py`.
- **P4a — souls and movement:** a merchant roster per market settlement in
  `econ["merchants"]`, minted on first need (≤ 2 per town, 3 per city) through the existing
  placeholder minting path (role "Merchant", LOCATED_IN the settlement); `spawn_weekly` picks runs
  by margin (`econ.price_d` at destination − origin − tolls − risk), ≤ 1 + counties//12 trains a
  week, cap `MAX_TRAINS = max(6, counties // 6)`; a merchant at home and not travelling leads;
  cargo = 4-8 lots × 10 units taken FROM the origin county store at spawn; the row is a courier-
  style `auto: True` journey (kind `merchant_run`, leader = the merchant, `tolls` priced from
  `tolls.py`), advanced by `journey_runtime.advance_party` (remove the bypass); `daily_step` no
  longer moves trains; on arrival the hook gives the cargo to the destination county store, pays
  dues (every lord), credits the merchant's purse with his margin, and RETURNS the return row.
  `produce_of_county` becomes a facade over `econ.surplus_goods`. Sponsor and escort keep working.
- **P4b — bandits:** a `merchant_run` bandit event resolves in `merchant_travel.on_bandits(conn,
  j, ev)` (called from travel_events for that kind only): escort men (diminishing: risk ×
  `1/(1 + men/4)`) decide pay (lose a third of the cargo) or stand (win: keep all; lose: cargo
  gone, merchant wounded, killed with p 0.15 — salvage nothing, move LOCATED_IN to the stop, then
  `death_engine.kill(conn, cid, 'road', killer_cid=outlaw)`; the row dissolves by itself);
  banditry +1 (`note_robbery`), outlaw's purse gets the value, tidings to both lords.
**Proof:** `merchant_souls_probe` (a train has a living leader; he rides by the clock and arrives;
cargo leaves and lands; a forced ambush loses goods; a forced death records a road murder and
leaves no orphan row), `trains_probe` updated.

### P5 — the steward's levers, the AI, the Span (Argon)
**Owns:** `backend/db/finance_policy.py`, `backend/db/finance_works.py`, `backend/db/ruler_ai.py`,
`backend/db/span_engine.py`, `backend/finance_api.py`. NEW probe `backend/db/steward_focus_probe.py`.
- Envelopes: `focus` ∈ (`accounts` default, `trade`, `stores`) and `trade_good` (a GOODS key or
  ''), through `set_policy` (next-month hysteresis as today). Effects: **accounts** — today's
  behaviour. **trade** — the steward's render factor uses half his skill; once a week he sponsors
  a merchant train for `trade_good` toward the lord's capital county (or out of it if it is a
  surplus there) within 5% of the treasury, picking the run with an error that shrinks with
  stewardship (`h01` noise × (20 − stw)/20 on the margin); market dues in his counties +10%.
  **stores** — the render is 60% in kind; when the capital county is Lean or worse he buys food
  into the barn up to 8 weeks of household need.
- Works: a work family `ind:<kind>` (+1 level to that industry in the county, gold only in Wave 1,
  cost by kind 600-2400d, 2-4 weeks); `officer_goal` ranks startable works by NEED (`econ.
  wanted_goods` that an industry kind would make, inputs present, industry missing or saturated),
  with a stewardship-dependent chance to pick the cheapest instead.
- `ruler_ai`: never `harsh` when a county is Dearth or Famine; its works pick includes `ind:<kind>`
  by need.
- `span_engine._while_away_ledger`: lines for the lord's sponsored trains and his counties in
  Dearth/Famine.
- `finance_api`: the focus/trade_good in the policy endpoint.
**Proof:** `steward_focus_probe` (focus trade sponsors a train for the good; stores buys food in a
Lean county; officer_goal names a mill when grain piles up without one; a poor steward sometimes
picks the cheapest).

### Orchestrator (not builders)
FACTS lines (`econ_facts.py` + main.py sections), the UI (Stores tab, focus selectors, sponsor
button, county card, counter bulk), integration, the phantom check, the probes, the gate.
