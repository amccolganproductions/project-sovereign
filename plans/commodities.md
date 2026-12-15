# Commodities — "The Tally of the Shire" — PLAN v2 (2026-10-23)

v2 folds the Argon adversarial review (9 findings, 6 blockers — every blocker's citation re-checked
by hand) and its magnitudes. Changes from v1 are marked **(v2)**. NOT built; awaiting the user's
calls on the decisions at the end.

## What the user asked for (2026-10-23)

> "I want to work on commodities in the game. Currently, it's fairly bare bones. Do you know the game
> Transport Fever? I like their version of dealing with commodities, having basics that you can turn
> into something advanced if you have the right buildings/resources. But they have to be delivered.
> We have docks. We have merchants. I think the foundation is there to be built off. I also think
> there should be a food level per county. All this would really add to the accounts and tallies
> that everyone is always talking about. ... check previous relevant plans and open items ...
> consider anything else that may need to be built at the same time, or changed in order to work.
> Feel free to be creative!"

Transport Fever's loop, translated: **raw goods → processed → finished, only where the right
building has its inputs; nothing counts until it is DELIVERED; places grow when supplied.** Here:
the shire's barns and markets are the towns, carts and cogs are the vehicles, the lord's demesne is
his company, and the food level is the number every other number leans on.

Builds on Finances I (July: ledger, larder, markets) and Finances II (`plans/finances-2-money-means-
something.md`, merged 173c9e2: works, trains, bulk lots, the sweep). Finances II D5 built a
deliberately lean commodity layer and deferred "the supply/demand sim" to a later "Coin & Trade"
epic. **This is that epic, widened.** The Knights epic (which shares the finance files) MERGED
1575617b on 10-23 **(v2)**, so this epic builds on top of it.

---

## What exists today (six Gemini Flash reads + the Argon review, 2026-10-23; key lines re-checked)

**Goods.** 48 goods in `trade_catalog.GOODS` + 6 `CLS_BULK` (`grain_sack 8d, wool_sack 24d,
fish_barrel 18d, timber_load 6d, salt_sack 30d, ore_load 40d`, `trade_catalog.py:82-87`). **No
recipe anywhere.** Prices are `base × local_factor` (crc32 of county|class|quarter, clamp 0.75–1.35,
`trade_catalog.py:249-273`): **supply never moves a price.**

**Production** is derived, never stored: `trade_catalog.produce_of(county_blob)` from terrain flags.
It never looks at a building.

**Buildings.** The world is FULL of production buildings with named, staffed masters
(`placeholder_generator.OCCUPATIONS`): watermills, windmills, granaries, quarries, salt pans, fishing
piers/huts, logging camps, charcoal kilns, Iron/Copper/Silver/Gold/Gemstone mines, blacksmiths,
tanners, weavers, bakeries, breweries, docks, dockyards, port authorities, customs houses. **None
produces or consumes anything.** Shelves refill to `SHOP_STOCK` every week from nothing
(`trade_engine.py:139-151`); a mine's `blob.ore` is never read; county works (`finance_works.WORKS`)
are abstract render adders that touch no structure; `mine_works`' `produces_ore` flag is read by
nothing. Wilderness landmarks and county Mines ARE nodes from world-gen; settlement buildings
materialise on first visit, and the settlement charter uses UNSEEDED `random` **(v2)**.

**Trains** (`merchant_travel.py`): one spawn per realm-week, `MAX_TRAINS = 6`, round-robin, 1–3 lots
× 10 units, moved one leg a day by the finance daily pass (`journey_runtime.py:189-194`), robbery per
leg, lots land on the market's `shop.stock` (or the settlement's `market_stock`), 10% dues.
**Broken or unfinished:** dues taken only for PLAYER titles (`finance_engine.py:717-720` continues
before `take_dues` at :749) — NPC dues pile up forever; bulk lots invisible and unsellable at the
counter; trains carry `tolls: []` so `raise_toll` was removed (`finance_sweep.py:539`); escort is a
boolean and the Arms escort pool guards no train; trains carry no word.

**Food.** Harvest = `0.70 + 0.55·h01(harvest|county|year)`, harvest year turns in **September**
(`finance_engine.py:456-461`); weather never touches it. The larder is person-days on the seat fort,
half-board (`finance_model.py:81-82`); an empty larder clamps to 0 and nothing happens
(`finance_engine.py:818-828`); `trade_api.py:72-76` writes it directly when provisions are bought at
a counter **(v2)**. A Duke's household never eats (render rows exist only for Counts; `_heads` sits on
the top title), and `_seat_fort_of` resolves with `LIMIT 1` and no `ORDER BY` (`finance_engine.py:
299-306`, a Query-law breach) **(v2)**. Trip provisions' "free from the castle larder" never touch it.
Field hosts never eat; siege supply is a fixed countdown. **No famine, dearth, shortage or plenty.**

**The people.** `GameState.manpower_state` (`db/manpower.py`, ONE writer): `{total, cap,
jobs{fields,crafts,trade,arms}, target}`; Village 80 / Town 600 / City 1800; +0.5% a month to cap;
die only in war (`record_losses` drains `arms` first). **No shrink or migration function (v2).**
`manpower` already fires a +5 unrest "larder failed" when `fields` < 40% (`manpower.py:36, 463`) — a
food rule that would double-count against this epic's **(v2)**. The `trade` pool multiplies nothing.

**The sweep** (`finance_sweep.py`): modules return `{lines, gold_delta, stmts, flags, tidings}`;
weekly on Wednesdays (`d_ord % 7 == 3`), month on the 1st, 10-year catch-up, LedgerNode-gated, one
transaction a month (`_atomic`), consumers from flags. NPC realms are bulk gold deltas. ~97 counties.
**The daily pass is already slow** (~145 s a game-year, 97% Kuzu; perf epic `~/.claude/plans/
daily-pass-perf.md`) **(v2)**.

**Water.** No journey goes by water (routing reads only `HAS_ROAD`, `travel_routing.py:126`). A
COUNTY's `has_sea` means it `BORDERS` a `Sea` node (`poi_generator.py:2565`); a SETTLEMENT's
`has_sea` includes lakes (`settlement_setting.py:735`); Lakes are isolated components; Docks are
minted for river OR sea towns **(v2)**. The client already DRAWS a quay and a cog at every coastal
town. New worlds ~12–20 coastal towns of 100 counties; old worlds ~0–2.

**The player's view.** Economy book (G) with seven tabs, one endpoint. Map modes terrain/kingdom/
duchy/county — **no economic overlay**; the county card has **no economic number**.

**The talk.** FACTS producers: the chest, the counter, the house, wages, county trouble. **The
"tallies" souls talk about are the model's own colour** — chancellors and reeves invent "the tally",
"the grain in the bins", "the accounts" with nothing dealt (`logs/backend-20261019-115100.log:1914,
1972, 2054`). There is nothing in the tally yet.

### Traps the build must respect

1. **Structure blob write hazard**: `trade_engine` rewrites a structure's WHOLE blob (`venues.py:383`).
   No new economy state on a Structure blob.
2. **County blob dedupe** in the month (`finance_engine.py:911-918`).
3. **A big JSON in a txn that rolls back wedges the row** (`finance_engine.py:128-130`). `econ_state`
   is never written inside `_atomic` **(v2, see D0)**.
4. **Structures materialise on first visit; the charter is unseeded** — industries never depend on
   Structure nodes or on calling the charter **(v2)**.
5. **Kuzu law 10**: new state is a `GameState ... STRING DEFAULT ''` column, not a node column.
6. **Docks ≠ sea; a settlement's has_sea ≠ the sea** (lakes) **(v2)**.
7. **Old worlds have no coast** — sea trade is a new-world feature (reroll policy).
8. **Visiting a place must never change the world's economy** (determinism; probes) **(v2)**.

---

## The design

### D0. Doctrine (binds every phase)

- **ONE stockpile shape, keyed by owner** (user rule "one store, not two systems"). A *store* is
  `{good: units}`. Owners: a county's market (the people's barns), a lord's barn (his seat fort), a
  cart, a ship, a merchant train. The larder and the shelves are VIEWS:
  - `LocationNode.larder` = the barn's food in person-days, a facade written ONLY by the econ writer
    (the `military_strength` precedent); every direct writer is re-routed (`trade_api._stow_provisions`,
    `finance_engine.larder_of`'s lazy seed, the month's `SET l.larder`, which stays an INT inside
    `_atomic`) **(v2)**.
  - A counter's commodity shelf shows `min(SHOP_STOCK size, what the county store holds)` on BOTH the
    lazy first seed and the weekly restock; reading or talking to the master NEVER drains the store;
    only a real `buy` draws from it and a real `sell` / `sell_lot` / train arrival credits it **(v2)**.
  - `settlement.blob.market_stock`, `claim_pending` and the bulk keys on `shop.stock` are DELETED; the
    doctor folds any units they hold into the county store **(v2)**.
- **ONE writer**: `db/econ.py` owns `GameState.econ_state`, the `manpower_state` pattern.
- **Where it loads and saves (v2, Argon F1):** loaded ONCE at the top of `finance_engine.daily_pass`
  beside `_load_state`, passed through `_run_month`, `fsw.weekly` and `fsw.daily` as a dict, and saved
  OUTSIDE `_atomic` in exactly two places: right after the month's `_atomic` commits (a monotonic
  `econ_state.last_month` stamp so a crash between the two cannot double-apply the month), and once at
  the foot of `daily_pass` beside `_save_state` — never once per catch-up day.
- **The weekly step** runs inside `finance_sweep.weekly` after the `finance_roads` county loop and
  BEFORE `trains.spawn_weekly` (trains see the week's fresh stocks and prices). Pure Python over the
  dict; replay-safe by `econ_state.last_week`.
- **Perf budget (v2):** at most 2 extra Kuzu statements per `daily_pass` call (one load, one save, the
  save skipped when nothing changed), zero per county, zero per catch-up day. Measured with the perf
  epic's `qtime.py` harness at the gate.
- **Every number has a day face and a month face** (Finances II pacing rule): a FACTS line, a shelf, a
  tiding, a bead on the map — and a ledger line.
- **Industries are records, buildings are their faces (v2):** a county's industries are seeded ONCE by
  the doctor into `econ_state` from (1) the wilderness Structures and Mine POIs that already exist as
  nodes (with a name-normalising table: `Charcoal Burner's Kiln`/`Charcoal Kiln`, `Salt Pans`/`Salt
  Pan`, `Fishing Shack`/`Fisherman's Hut`; a mine's `blob.ore`, with `finance_works`' name fallback for
  old worlds) and (2) a keyed table per settlement, `h01(ind|settlement_id|kind)` over its durable rank
  and terrain flags. That table is the ONE truth: a Structure that materialises later is the FACE of
  its kind's industry (its master voices it), never an addition — so visiting a town changes nothing.
- **Prose never changes the world**: every lever is a chip, a book button or a council motion.

### D1. The goods ladder (Wave 1: 16 goods; the six bulk keys keep their ids)

| Tier | Good | Comes from | Food (person-days/unit) **(v2)** |
|---|---|---|---|
| raw | **grain** (`grain_sack`) | the fields — the year's HARVEST lump | 25 |
| raw | **fish** (new `fresh_fish_load`) | fishing piers/huts/shacks; **rots ½ a week** | 15 |
| raw | **salt** (`salt_sack`) | salt pans (true sea) | — |
| raw | **wool** (`wool_sack`) | hill/upland grazing | — |
| raw | **timber** (`timber_load`) | logging camps | — |
| raw | **stone** (new `stone_load`) | quarries | — |
| raw | **ore** (`ore_load`) | an IRON mine with mine works | — |
| proc | **flour** | grain → mill | 30 |
| proc | **ale** | grain → brewery | 10 |
| proc | **salt fish** (`fish_barrel`) | 2 fish + ½ salt → salter / fish market | 30, keeps |
| proc | **charcoal** | timber → kiln | — |
| proc | **iron** | ore + charcoal → bloomery (smithy) | — |
| proc | **cloth** | wool → weaver (a fulling mill boosts) | — |
| fin | **bread** | flour → bakery | 36 |
| fin | **tools** | iron + timber → blacksmith (raises the next harvest and fields output) | — |
| fin | **arms** | iron + charcoal → armourer/smith/fletcher (the levy's edge) | — |

So a full grain→flour→bread chain feeds +44% more people from the same harvest — the reason to
build it. Later: hides → leather, silver/gold, wine/furs/spices (the outland trade, D6), livestock.

**Retail goods map onto commodities** (`loaf, provisions_day → bread/flour/grain`, `ale_gallon → ale`,
`salt_fish → salt fish`, `knife/tools/spade/iron_pot → tools`, `spear/sword/arrows → arms`,
`tunic/cloak_wool → cloth`, `timber/barrel → timber`). Pottery, rings, candles, parchment stay
`SHOP_STOCK` as today.

### D2. The county's stores and the food level (the user's "food level per county")

- **Stores**: `econ_state.counties[cid].stock`, seeded for every county by a WORLD_REVISION doctor
  **according to where the world's date falls in the harvest year (v2)** — a world in January holds
  about eight months of grain, one in August almost none — so no county starves in its first winter.
- **The half-board doctrine for the people**: half of every soul's board is the cottage plot, the pig,
  the hedge, and never touches the stores (the larder's doctrine, `finance_model.py:81`). The stores
  carry the other half: **0.5 person-day per soul per day** — a 760-soul county (a town, two villages)
  needs **2,660 person-days a week** from its stores **(v2)**.
- **The food year (v2)**: grain lands ONCE, at the **September turn of the harvest year** — the same
  turn the render already uses (`finance_engine.py:456`), so there is one harvest year in the game.
  Lump = fields workers × **10 sacks** × the harvest roll × tools supply (later: the summer's weather).
  Fish, ale and bread flow weekly. Spring before harvest is the hungry gap.
- **Tuning targets (v2, Argon's arithmetic):** an average harvest (0.975) ends the year with ~4 weeks
  in the barns ("Enough"); a good one (1.17) is Plenty and exports 15–20 train-loads; a bad one (≤0.78,
  about 1 year in 7) turns Lean in late March and Dearth from May to the harvest — unless 3–4 trains,
  carts or the lord's barn bridge the gap. Probe target: with no trade, Dearth in ≤15% of
  county-years; with trade ≤5%; Famine only from a bad harvest plus war, ravaging or two bad years.
- **The food level** = stores ÷ weekly need against the weeks left to the harvest, in five bands:
  **Plenty · Enough · Lean · Dearth · Famine**.
- **What the bands do** (through existing levers):
  - Plenty: people grow ×2, unrest −1/month, render +5%, food cheap.
  - Enough: as today.
  - Lean: no growth; unrest +2/month; food dear.
  - Dearth: people shrink ~1%/month by deaths AND flight to a fed neighbour county; unrest +5;
    banditry up (`finance_roads` target); the council's dearth matter (D7).
  - Famine: shrink ~3%/month; unrest +10 (riots at 85 as today); illness odds up for the county's
    named commoners; thefts of food.
- **Shrink and migration (v2, Argon F6):** new `manpower.shrink_county` and `manpower.migrate` (the
  ONE door stays `manpower.py`): never touch the `arms` reserved for away banners and hired companies;
  spread the loss across the other pools so `sum(jobs) == total`; clamp immigrants to the destination's
  cap (`manpower_probe`'s `total <= cap`). **`LARDER_MIN_SHARE` / `larder_failed` is retired** — the
  food bands replace it, so a fed fishing or mining county is no longer punished for a low fields share.
- **The lord's barn** (`econ_state.barns[seat_fort]`, keyed by the physical fort, struck ONCE a month
  per fort **(v2)**): the 40% in-kind render physically MOVES goods from the county store into the
  barn, so a starving county renders less in kind. The household eats from it as today. Fixed on the
  way: a Duke or King's seat resolves to his capital county's fort (`_seat_fort_of` gets its
  `ORDER BY`) and his household eats; buying provisions at a counter fills the barn.
- **Trip provisions (v2, Argon F9):** the free days come from the barn only when the lord leaves his
  own seat and the barn has food (`min(barn, free days × party)`); the draw is stored on the pending
  trip and refunded on cancel, so confirm-and-cancel cannot empty the barn.

### D3. Industries (Transport Fever's factories)

- `econ_state.counties[cid].industries = [{kind, level 1–3, condition}]`, seeded per D0.
- **Weekly**: `output = level × base × labour × inputs`. Labour = the county's `crafts` pool (raw
  extraction reads `fields`); inputs drawn from the county store. **No grain at the mill, no flour; no
  flour, no bread** — the miller stands idle and says so (D8).
- **Works build and upgrade industries.** `finance_works.WORKS` gains industry works (bakehouse,
  brewhouse, fulling mill, kilns, bloomery, saltern, fish quay, granary = storage, warehouse); the
  existing `mill`/`mine_works` become real industries (their render adders stay as the lord's DUES on
  them — the medieval mill monopoly's multure). **Works need materials** (stone, timber, iron) in the
  store; the steward buys what is missing at the county price.
- **Ruler AI** builds by deficit as well as temper.

### D4. Markets and prices (the end of the quarterly hash)

- **Price per county per good** from stock against target (weeks of need), clamped ≈ ×0.5–×3, with a
  light remnant of today's quarterly jitter. Retail prices follow their commodity.
- **Counters are windows on the store** (D0): a county short of flour has a thin bakery shelf and dear
  bread, and the baker says why.
- **The Market counter sells and buys bulk** (finally visible); `sell_lot` gets its UI.
- `manpower`'s **`trade` pool** multiplies market dues and the share of trains a county draws.

### D5. Delivery on land: merchants and the lord's carts

- **Merchant trains v2**: spawn where the margin is (destination price − origin price − tolls − risk),
  several a week (cap by counties, not 6), **4–8 lots (mean 6 = ~1,500–1,800 person-days, ~4–5 days of a
  760-soul county's store need) (v2)**, REAL units out of the origin store into the destination's.
  Robbed = the goods are gone. **Tolls are paid** to toll-house owners; `raise_toll` returns with an
  apply branch. **Dues for every lord**, NPC included. Escort scales with men (diminishing), and the
  Arms escort pool covers the lord's own carts and sponsored trains. `produce_of_county` stays as a
  facade (the county's net-surplus goods from `econ`) for `rulers_api._exports` and the Demesne tab
  **(v2)**.
- **The lord's carts — TF's lines.** Buy a cart (wain, oxen, carter: **2 lots = 20 units, ~500
  person-days of grain (v2)**); give it a **standing route**: from (his barn or a county store) to (a
  market), what good, "full load or go". It runs on the daily pass like a train, pays tolls, risks the
  road, earns the difference — a ledger line. Upkeep weekly. This is the merchant lord's game.
- **In person**: buy a lot at a Market and ride with it (the party gains a cart; it slows him; the
  bandit ambush can take it); sell it at the far end.

### D6. Delivery by sea: ports, cogs, and the world beyond the map

- **Ports (v2)** = a settlement with Docks whose COUNTY borders a `Sea` node (lakes excluded).
- **Sea lanes (v2, Argon F7)**: built once at boot from connected components of `Sea`–`Sea` `BORDERS`;
  two ports link only inside one component; a cog's path runs through the chain of sea polygons
  (never a chord across land); `leg_counties` are the coastal counties beside each leg, and
  `rider_fog` says "a merchant cog".
- **Cogs**: the margin rule, **30–50 lots (~4 weeks of a 760-soul county's need) (v2)**, round the
  mountains; risk is the weather at sea and pirates near a Smuggler's Cove.
- **The lord's own cog**: commissioned at a Dockyard (weeks; timber, iron and cloth for the sail).
- **The outland trade**: cogs from beyond the map's edge (Flanders, Norway, Gascony) BUY wool, salt and
  grain and SELL wine, furs and spices (new luxury goods). Wool counties near a port grow rich. The
  **Customs House** takes the lord's customs; the **harbourmaster** speaks of what lies at the quay.
- **Right of wreck**: claim the goods or return them (a deed either way).
- River barges and the ferry as a road link: named, not in this epic.

### D7. Hunger as politics (where the drama comes from)

- **The dearth matter** at the council, with chips: *Open the lord's barn*, *Buy grain* (the steward
  sends for a train or a cog), *Forbid grain leaving the county*, *Set the assize of bread* (a price
  cap; ruinous to bakers below cost), *Remit the render*.
- **Deeds on the virtue axis** (each with its `virtues.DEED_VIRTUES` entry): `open_granary`,
  `hoard_in_dearth` (a full barn while the county starves, known through the word), `claim_wreck` /
  `return_wreck`.
- **Market crimes** (each a `justice_model` crime, 8 touch points): forestalling, false measure,
  smuggling.
- **NPC lords (v2)**: `ruler_ai` never taxes harsh into a Dearth, buys grain in an emergency, and
  answers by temper (the compassionate open the barn; the greedy hoard — and their people know).

### D8. The tallies made real (the talk and the book)

- **FACTS lines (Opus — prompt text)**, dealt by role and place, never example lines: the county's
  food band and the weeks to harvest (any resident); what is dear and cheap (traders, alewives); a
  master's own industry (the miller short of grain, the smith short of iron, the harbourmaster's cogs);
  the barn and the stores to the steward and the chancellor; arrivals and losses on the road.
- **The steward's skim stays coin-only in Wave 1 (v2)**; skimming the barn is a later, deliberate feature.
- **The Economy book (Opus — UI)**: a **Stores** tab styled as the reeve's tally (food gauge against the
  year, each good's stock and weekly trend, industries and what they lack, prices against the best known
  market) and a **Trade** tab (carts, cogs, sponsored trains, the market board — `realm_knowledge`
  gated).
- **The map (Opus — UI)**: an **Economy** map mode (food-level tint for known realms, chief goods as
  icons, carts and cogs as movers); the county card gains its food band, chief goods and the price of
  bread.
- **The Span (v2)**: "while you are away" lists the lord's carts, sponsored trains and any county of his
  in Dearth or Famine, and a county crossing into Famine WAKES him.

### D9. War and want (last wave; touches war_engine, a trap domain)

- **Armies eat** from the county they stand in; in an enemy's county that is **ravaging**.
- **Siege supply = the castle's barn**: today's fixed countdown becomes the real larder.
- **Blockade**: an enemy port's cogs stop.

### Out of scope, named

River barges and the ferry as a road link; hides/leather and the precious metals (later goods);
NPC merchants seated at inns and commoner travellers (still Coin & Trade); named commoners' wages;
the 3D of new works; animated carts on 3D roads; skimming the barn.

---

## Waves (each lands on its own; the user hand-tests between)

| Wave | Contents | Player sees |
|---|---|---|
| **1 — The shire breathes** | D0, D1, D2, D3 seeded industries running recipes (no new works yet), D4, D5 trains v2, D7's ruler-AI food sense, D8 FACTS + Stores tab + county card + the Span lines | a county that can go hungry; dear bread; a miller with no grain; trains that matter |
| **2 — Build the chain** | D3 industry works + materials, ruler AI by deficit, D5 the lord's carts and riding with a lot, Trade tab, Economy map mode | TF's core: build a mill, haul wool to a city, watch the line pay |
| **3 — The sea** | D6 | the coast comes alive |
| **4 — Hunger as politics** | D7 matter, chips, deeds, market crimes | famine as a story |
| **5 — War and want** | D9 | sieges and campaigns with a belly |

## Wave 1 phases, owners, stop rules (split by file ownership for parallel builders)

| Phase | Work | Owner | Files | Proof |
|---|---|---|---|---|
| W1-P0 | `econ_catalog.py` (goods, food values, recipes, industry kinds, the keyed seeding table, name normaliser) + `econ.py` (state load/save, seed per county by date, doctor folding `market_stock` and shelf bulk units) + schema column + WORLD_REVISION doctor; first, a short facts check of anything the build relies on that a read has not cited | Sonnet (Argon on a low-budget day) | new files; `schema.py`; `world_doctors.py` | new `econ_probe` A |
| W1-P1 | The weekly step (produce/consume/rot/price), the harvest at the September turn, bands; `manpower.shrink_county` + `migrate`; retire `larder_failed`; the load/save seam in `finance_engine.daily_pass` + `fsw.weekly` | Sonnet | `econ.py`; `manpower.py`; `finance_sweep.py`; `finance_engine.py` (seam only) | `econ_probe` B (a decade: the tuning targets in D2), `manpower_probe` updated |
| W1-P2 | The barn + larder facade; the in-kind render moves goods; Duke/King seat; `_seat_fort_of` ORDER BY; provisions draw and refund; `trade_api._stow_provisions` | Sonnet | `finance_engine.py` (larder block), `travel_api.py`, `travel_model.py`, `trade_api.py` | `probe_finances` larder sections |
| W1-P3 | Counters as windows (seed + restock capped, buy/sell write through); bulk at the Market; prices from stock; delete `market_stock`/`claim_pending` | Sonnet | `trade_engine.py`, `trade_catalog.py`, `merchant_travel.py` (shelving only) | `econ_probe` C + `trains_probe` shelving checks |
| W1-P4 | Trains v2: margin spawn, real cargo, 4–8 lots, tolls, dues for every lord, escort scaling, `raise_toll` restored, `produce_of_county` facade | Sonnet | `merchant_travel.py`, `tolls.py`, `finance_engine.py` (dues line), `finance_sweep.py` (motion) | `trains_probe` reworked, `roads_probe` |
| W1-P5 | `ruler_ai`: no harsh tax in Dearth, emergency grain; the Span ledger + Famine wake | Sonnet | `ruler_ai.py`, `span_engine.py` | `ruler_ai_probe`, `span_probe` |
| W1-P6 | FACTS lines (food, prices, masters, steward/chancellor stores) | **Opus (me)** | `econ_facts.py` new + `main.py` sections | A/B against the live model |
| W1-P7 | Stores tab, county card, counter scarcity + bulk UI | **Opus (me)** | `EconomyPanel.ts`, `TradePanel.ts`, `OverworldTier.ts` | look bench + zoom 1/2 |

**Probe shapes that must move in lockstep (v2, Argon F2/F8):** `probe_finances` (snapshot/restore and
the knob patcher must cover `econ_state`; knobs are read off the `finance_model` module, never copied),
`span_probe` (`_outside_household_snapshot` includes `econ_state`), `trains_probe` (16 goods, multi-
train weeks, 4–8 lots, no `market_stock`), `manpower_probe` (no `larder_failed`), `roads_probe` (tolls).

Every brief: no `run_probes --all` (the orchestrator runs it once before merge, with `--soak` — this
touches finance, manpower and demography); Gemini runs no probes; never write to a Structure blob;
never `LIMIT 1` without `ORDER BY`; never write `econ_state` inside `_atomic`; the player's-eye line.

## Decisions for the user (defaults in bold; say if otherwise)

1. **Goods depth** — **16 goods in Wave 1 as in D1** / only the 6 existing bulk goods + recipes / a
   richer ~25 with leather, metals and the outland luxuries from the start.
2. **Who dies of famine** — **the county's people (the abstract pool) shrink and flee; named commoners
   get illness odds, not death by hunger** / named souls can starve too.
3. **The lord's own carts and cogs (TF lines)** — **yes, Wave 2** / merchants only, the lord sponsors.
4. **The harvest and the weather** — **the summer's weather moves the harvest (Wave 2)** / keep the keyed
   roll only.
5. **Old worlds** — **every world gets stores, industries and trains by a doctor; the sea needs a new
   world (reroll)** / a doctor that tries to find coasts in old worlds.
6. **The world beyond the map** (Flemish wool cogs, wine, furs) — **yes, in the sea wave** / no outside.
7. **The hungry gap every spring** — **an average year runs Lean before harvest but not Dearth (the D2
   targets)** / gentler (Enough all year in an average year) / harsher.

## Review log

- 2026-10-23 Argon plan review (two passes; the first timed out at 35 min with nothing, the second
  returned 9 findings). Folded: F1 load/save seam, F2 probe snapshots, F3 larder writers + Duke seat +
  `_seat_fort_of`, F4 shelves as windows, F5 industries without the charter (NOT its "union with
  materialised structures": the seeded table stays the one truth so visiting changes nothing), F6
  shrink/migrate + retire `larder_failed`, F7 sea components and lakes, F8 missed callers and probes,
  F9 provisions exploit and first-winter seeding. Its claim that new games start on 15 September was
  NOT confirmed (the code's fallback is 1 January 1066 and the first morning brings the January
  account); the decision it drove — seed by the date's place in the harvest year — stands anyway.
- Four narrow Flash cross-checks (larder writers, migration, charter, sea) failed on Google's side
  ("503 No capacity"); Argon's second pass covered the same ground.

## OPEN_ITEMS this closes or touches

Finances II leftovers: bulk lots invisible at the counter; trains pay no tolls / `raise_toll`; the Arms
escort guards no train; escort as a boolean; NPC train dues never collected; the `trade` pool dead;
`produces_ore` unread; mine `blob.ore` unread; a seat with no fort drops the in-kind render. Food: the
Duke's household never eats; trip provisions' free larder days; the empty larder that harms no one.
Coin & Trade (partly: supply/demand prices). Military options: famine hooks on the people. Query law:
`finance_engine._seat_fort_of` `LIMIT 1` without `ORDER BY`.
