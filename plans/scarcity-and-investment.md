# Scarcity and investment — the economy that has to be played (plan v1, 2026-10-24)

Branch `scarcity` (worktree `.claude/worktrees/scarcity`), cut from `macro-econ` f06bba8b
(the macro economy epic, not yet merged; it lands first or together). Orchestrator: Opus.

## 0. Why — the 5-year balance sim (macro-econ, 110 NPC realms, logs/balance/runs/e_base)

* **The game is solved before it starts.** A typical count renders ~600-720d coin a month
  and starts with ~17,000d in his chest (two years' income). The whole works list costs
  ~40,000d; each work costs 1 month (woodcutter 600d) to 8 months (walls 4,800d) of render.
* **Saving is automatic.** "Households by means" (macro-econ M1.2) sizes every NPC hall to
  85% of intake: every lord saves ~15% a month forever. Total coin x5 in five years, the
  top tenth x15; 2 realms in 110 ever owed a penny.
* **The world hands everything out.** Every river/plains village has a working mill, every
  coastal village a fishery, towns and cities ~1,000-1,500 working workshops, any town
  near the sea is a port (cogs never look for a dock). Only iron mines (level 0 until
  `mine_works`) and markets (trains need the charter) work the way they should.
* **Goods are produced and never wanted.** Wool x40 (5.9k -> 240k units), salt x38, cloth
  x25, grain x2.7 (12.9 sacks a head and rising; price at the 0.5x floor everywhere;
  77 of 99 counties in "plenty"; dearth/famine only in the first summer). Tools collapsed
  (94/99 counties hold none; price pinned at the 3.0x ceiling), iron 50/99 none.
  Causes (Flash read D, spot-checked): wool, ore, charcoal, stone have NO final consumer;
  only the four food-processing crafts stop at a target, every other industry and the
  harvest run flat out; grain never rots (rot 0.0); goods carry no happiness (only food
  bands move growth and unrest); price clamp 0.5x-3.0x; **6 merchant trains in the whole
  world, 10-30 units each**; `mine_works` needs 5 iron bars and only 1-3 counties have an
  iron mine (a deadlock once the seed iron is gone).
* **Nothing costly to do with money.** Feasts and weddings cost nothing in coin or food,
  for anyone; no dowries; no endowments (Flash read E). NPCs cannot borrow.

## 1. The user's decisions (2026-10-24, binding)

1. Scarcity and demand "a bit like Civ 5 (this city wants furs!) or Transport Fever (the
   raw resources turned into something the people crave)". Consuming is the core.
2. Untapped resources: "you have to build mines/logging cabins/hunters etc to utilise them.
   Having them prebuilt should perhaps be the exception rather than the rule." Docks are a
   building to upgrade to, not a birthright of every coastal settlement.
3. **Idle buildings first**: an unbuilt industry keeps its world-gen structure on the map,
   idle ("an old jetty, unworked"); the work makes it productive. Physically placing new
   buildings in play is a later epic.
4. **Reroll worlds** (world-gen changes only; no migration of old worlds).
5. **Projects in months, not years**: "many players wouldn't see a single project come to
   fruition if it takes 5 years." The bite is in the SAVING (or the loan), not the wait.
6. **Feasts and marriages majorly expensive** — "a great money and food sink".
7. Food generally accessible, but "if there is too much food then it takes the sting out of
   famines".
8. (Earlier today) NPC rulers should decide naturally — graded restraint, creditors act,
   no tax flapping: BUILT on macro-econ f06bba8b. Spending outlets for the rich: here.

## 2. Targets (what the sim must show, 5 years, base variant)

* Total coin roughly flat to x1.5 (it was x5); a typical count's chest 3-9 months of render
  most of the time, swinging with projects; the top tenth no more than ~10x the median.
* A typical count funds about one medium work a year from surplus, two with a loan; no
  county has built everything it could by year 5.
* Food: a county enters harvest with ~3-6 months of stores; one bad harvest -> lean; two in
  a row -> dearth/famine unless a granary, imports or an opened barn; famine somewhere in
  the world most years, never everywhere; "plenty" in under a third of counties.
* Every good has a final consumer; no good's world stock grows more than ~x2 in five years;
  price spreads between counties close to transport + dues within a year where a road and
  a market exist, and stay wide where they do not.
* Several counties in debt at any time; a few in receivership; risings rare and earned.
* Perf: the daily pass no slower than macro-econ (+10% at most).

## 3. The design

### S1 Food that bites
* **Stored grain rots**: `grain_sack` rot ~0.4%/week (~19%/year); a granary halves it
  (existing `GRANARY_ROT_MULT`). **Overflow rots fast**: stock above `STORE_CAP_MONTHS`
  (e.g. 9) months of the county's need rots at ~5%/week (a barn holds so much).
* **Seed corn**: the harvest sets aside `SEED_SHARE` (~0.2) as seed; next year's harvest
  scales with the seed kept (a county that eats its seed sows less — the famine spiral).
  Eating stops at the seed unless the county is in famine.
* **Population grows toward the food**: the per-county `cap` becomes the LAND's capacity
  (fields x yield), not a fixed roll; plenty grows people toward it, so good years turn
  into mouths, then pressure on the land. Growth rates per band stay (manpower.GROWTH_RATE).
* **Regional bad years**: harvest variance already = per-county roll (0.70-1.25) x regional
  summer weather. Add a correlated regional drought chance (a dry run of 1-2 years over a
  weather region) so famine is regional and moving grain is a business and politics.
* **A floor**: gathering and hand-milling at low yield (grain is already edible at 25 pd);
  a county without a mill is poorer, never starving in an ordinary year.

### S2 Every good consumed; production meets demand
* Final consumers for every good: wool (home spinning where no weaver — households consume
  wool at a low rate), stone + timber (built works' upkeep is paid partly IN KIND every
  month; houses mend), ore + charcoal (smiths; charcoal also household heat in winter),
  iron (tools, arms, nails in upkeep), salt (preserving: up with fish and meat), cloth and
  tools wear (raise rates). Numbers set so a county's ordinary demand is visible in price.
* **Every industry stops at a target**: `target = local demand x K + an export allowance`
  (the food crafts' existing rule, generalised). A glutted good's price falls; workers move
  to the best-priced recipe (the greedy recipe choice already exists) or idle.
* **Price clamp widened** to 0.25x-5x so real scarcity and real glut show.
* **Fix the iron deadlock**: `mine_works` materials become timber + stone (no iron).

### S3 Trade that closes gaps
* Merchant trains scale with the world: cap ~1 per 3 counties (was 6 total), lots sized by
  margin (3-10 lots), so a 6x spread is worth many trains. Measure perf (trains were the
  sim's slowest growth).
* Unchartered towns still cannot receive trains (the charter stays the investment); a
  **peddler** lane moves basics (salt, cloth, tools) between neighbouring counties in small
  lots so no county is wholly cut off.

### S4 Untapped land (world-gen; reroll)
* World-gen records **resources** per county (ore kind and richness — iron, copper, silver,
  gold, gems; timber stands; game; fishing grounds; clay; stone; salt pans; pasture) in the
  county blob, read by econ and the map.
* Industries seed at **level 0** (idle structure) except the exceptions: a county seat keeps
  its mill and one or two crafts; cities keep their guild crafts at level 1-2; a small
  chance (~10%) of an "old works" (an ancient mine, a long-worked quarry). Coastal villages
  keep shore fishing as subsistence (the floor), not a fishery industry.
* The `ind:<kind>` works open a resource (logging camp, hunting lodge, fishery, quarry,
  clay pit/kiln, saltern, sheep walk, mine) — only where the resource exists. Non-iron mines
  become real: silver/gold add coin (a render adder as today) and copper feeds the smith.
* **Harbour** work: a coastal town is a POSSIBLE port; cogs call only after its harbour is
  built (sea_lanes.ports filters on it). Great cities start with a harbour. The idle dock
  structure stays on the map either way.
* New luxuries from the land: **furs** (game + hunting lodge), **wine** (vineyards on warm
  southern land), **honey & wax** (apiary), joining imported **spices**. Geography decides
  who has them.

### S5 Prices of works and the start
* Costs re-based on months of the county's coin render (a typical count ~650d):
  camps/lodges ~2-3 months; mill, smithy, brewery, granary, weaver ~4-6; mine, harbour,
  market charter, walls ~8-12. Build times weeks to a few months (walls/harbour 4-6
  months). Paid in monthly instalments while building (NPCs too); a stalled work keeps
  costing upkeep. Upkeep partly in kind (S2).
* **Starting chests** 3-6 months of render with variance; a few old-money houses rich; a
  few counties start indebted (an `npc_debt` record at world-gen).
* Households by means stays (it fixed dukes and kings) but the share rises toward ~0.92 so
  saving is a margin, and the NPC's discretionary spends (S6, S7) are where coin goes.

### S6 Wants and prosperity (the Civ 5 / Transport Fever loop)
* Each settlement has **needs** (food, salt, cloth, tools, timber), **comforts** (ale,
  bread, iron goods) and, for towns/cities, **luxuries** (one or two named wants, rolled at
  world-gen and drifting yearly: "Hollowmere wants furs").
* Each month a county's satisfaction (share of each tier met) moves: growth (+/-), unrest
  (needs unmet hurt; luxuries met soothe), and the render (+/- up to ~10%). A met luxury
  want is a small "the town is content" boon; tidings and the Economy map mode show wants.
* Satisfaction is the demand that pulls goods across the map; it is why a lord builds a
  hunting lodge or charters a market.

### S7 Sinks: weddings, feasts, endowments
* **Weddings**: a dowry by rank (bride's house pays; e.g. a count's daughter ~6 months of
  render) and a wedding feast drawn from the host county's stores (grain, ale, meat/fish,
  and wine/spices for nobles) plus coin. Too poor a wedding costs esteem; a great one wins
  renown and opinion. NPC houses pay the same.
* **Feasts**: a lord may hold a feast (holy days, victories, knighting, a guest) —
  modest / great / lavish — eating stores and coin; prestige/opinion of the guests and the
  household scale with the fare; a lavish feast in a dearth is remembered badly.
* **Church endowment**: coin -> piety, clergy opinion, and a chance of a chapel/abbey work.
* NPC rulers do all three by temperament and means (logged in `npc_ai_log`).

### S8 Saving and borrowing
* **NPC project loans**: a ruler who wants a work with a payback better than the interest
  borrows from an abbey or a merchant (merchant purses become lenders — closes the
  deferred OPEN_ITEMS line, and recycles trade margins); the rash (restraint lag) borrow
  regardless. Default feeds `npc_debt` (receivership, risings).
* **Player project loans**: the existing lenders (abbey, burgess, neighbour) may lend up to
  the cost of a named work, secured on it.
* NPC building picks by payback with a savings goal (he saves for the mine, not whatever
  the roll lands on).

### S9 Player-facing (Opus; UI law: zoom-checked, screenshot-verified)
* Stores tab: each settlement's wants and how well they are met; the store's months of food
  and the seed held back.
* Works list: costs in months of income; the resource a work opens; "idle" structures named
  as such.
* Economy map mode: wants, gluts and shortages.
* Hand-test list for the user at the end.

### S10 Harness (balance_sim)
* New columns: stores in months of need at harvest, seed kept, wants satisfaction by tier,
  stock and price per good (all 19+), trains active, works started/finished, loans taken,
  weddings/feasts/endowments and their cost.

## 4. Phases (each: build -> targeted probes -> a 5-year sim -> tune)
* **P1 Food + consumption + throttles + trade** (S1, S2, S3): econ_step, econ_catalog, econ,
  merchant_travel, finance_works (mine materials). Sim.
* **P2 Untapped land + harbour + costs + start** (S4, S5): world-gen (poi_generator,
  settlement_charter, econ_catalog seeding), sea_lanes, finance_works, world chests. Reroll
  the probe testbed and the sim source world. Sim.
* **P3 Wants and prosperity** (S6). Sim.
* **P4 Sinks** (S7) and **P5 Loans** (S8) — in parallel by file ownership. Sim.
* **P6 UI** (S9), Opus. Gate: full suite once (`--all --soak`), llama up, PC held awake.

## 5. Open questions for Argon (decide, do not offer a menu)
1. S1 seed corn: is "harvest scales with seed kept" too punishing with the existing
   per-county roll + weather (a death spiral)? Propose the curve.
2. S2 targets for non-food industries: how to keep exports flowing (the allowance) without
   re-creating gluts.
3. S4 level-0 seeding: what breaks downstream (probes, the commodities waves' assumptions,
   the player's opening months) — list the readers of industry levels that assume a
   seeded world.
4. S5 the household share 0.85 -> 0.92: does it re-break dukes/kings (tribute-funded)?
5. S6 the render modifier: does it double-count with food bands' unrest?
6. Perf: more trains, more consumption lines — the daily pass cost.

---

# v2 — BINDING (2026-10-24 late: Argon's review of v1 + the user's follow-ups)

Evidence: `logs/scarcity/argon_review_v1.txt` (17 findings, 8 blockers; the three scariest
re-checked by Opus against the code and true) and the Flash reads `logs/scarcity/flash_*.txt`
(abc works/world-gen/loans, d demand, e feasts/marriages, f merchants, g councillor reports).
Where v2 and v1 disagree, v2 wins. Numbers below are starting values for the sim to tune.

## v2.1 Food (replaces S1's growth idea — F01 blocker)
* Growth alone makes the glut WORSE: one person at 60% fields grows 0.60 x 14 x 25 = 210 pd a
  year and eats 182.5. So each county gets a fixed **`arable_fields`** at seed (`seed_total x
  0.60 x land_mult`; plains 1.25, river 1.10, mountain 0.85, else 1.0); field workers above it
  yield a quarter (`eff = min(fw, arable) + 0.25 x excess`); `cap` = what the arable feeds.
  Plenty grows people into diminishing returns — and the margin is eaten.
* Grain rot ~0.4%/wk; overflow rot (5%/wk) only above **`STORE_CAP_MONTHS` 11 (18 with a
  granary)** — the whole harvest lands in September, so 9 would rot a normal year into spring
  dearth (F09). Castle barns get the granary multiplier too. Seed corn `SEED_SHARE` ~0.15, held
  back unless in famine; next harvest scales with seed kept (gently — tune against a spiral).
* Regional drought runs; the subsistence floor (grain edible, shore fishing) stays.

## v2.2 Consumption, throttles, prices (S2; F02-F04, F11, F16, F17)
* Every industry stops at **`prod_ceiling = max(1.5 x target, 30 units) + work wants`** — inside
  `econ_step._run_recipes`, both the single- and the multi-recipe (smith) branch. 1.5x keeps
  stock above `surplus_goods`' 1.2x so trains still export (F03).
* One track per industry kind, levels 1-3, never duplicate rows (F04).
* **Bootstrap materials** (F02): woodcutter none; quarry 15 timber; kiln 10 timber + 10 stone;
  mine 40 timber + 20 stone; smith 15 stone + 15 timber; each county store seeded 25 timber +
  15 stone.
* Final consumers for wool, stone, timber, charcoal, iron as v1 S2.
* Price clamp **0.25x-4x**; a lord's own work order does not raise the price he pays himself
  (reprice against the target without his `work:*` want); shop counters cap at 2.5x (F11).
* **Staples met** (`goods_met` 0-4: timber, salt, cloth, tools at >=50% of demand) moves the
  county's monthly unrest target (+4 / +2 / 0 / -3 / -6) after a 90-day grace (F16).
* Retinues take 2 arms crates a company when stocked, else pay an import surcharge (F17).

## v2.3 Trade (S3; F10 + user)
* **Perf first** (Flash F): `GameState.journeys` is one JSON blob loaded and saved every tick,
  and every candidate run re-runs Dijkstra (only failures cached). Cache routes and stop the
  per-tick whole-blob rewrite, measure, THEN raise `MAX_TRAINS` to ~counties/3 with 3-10 lots
  by margin (commodities.md already specified `max(6, counties // 6)` and 4-8 lots — never
  built, OPEN_ITEMS).
* **NPC realms sponsor trains** (user): a ruler with a glut and a gap sends one (temperament +
  means); the margin is his, not a merchant's.
* **Close the sponsor mint**: a sponsored train's return (cargo x 1.0-1.4, minted, no dues)
  pays dues and obeys the margin cap like a merchant's.
* **Peddlers** over county BORDERS (not the market hop table, which skips village-only
  counties): at most 1 lot (10 units) of basics a county a week, from >1.2x target to <0.6x,
  only when the price is >=1.35x; respects export bans and blockades (F10).

## v2.4 Untapped land, harbours, costs, start (S4, S5; F05-F08, F12)
* Industries seed at **level 0** (hidden from the Stores tab — F05), except **one
  terrain-native level-1 industry per county** (fishery if coast/river, else woodcutter if
  forest, else shepherds if hills, else a mill) and the cities' bakery and smith: the county's
  signature trade, a live master on day 1, 85%+ of its potential unbuilt.
* **Mines unified** (F06): `mine_works` = `ind:mine`; every ore kind seeds a level-0 mine with
  its richness; iron and copper make ore (x(1 + richness)); silver, gold, gems add coin to the
  render (600 x richness a level).
* **Harbours** (F08): `ports()` = active (cities + built harbour), `potential_ports()` = any
  coastal town (the harbour work's gate). Day 1: every coastal city, the richest coastal town
  of any sea with fewer than 2 cities, and 25% of other coastal towns start with one. The geo
  cache is dropped when a harbour is finished.
* **Costs** fixed per work, scaled to a typical count's ~650d/month (F07): camps 1,300-1,950d
  (4-6 weeks); workshops and granary 2,600-3,900d (6-8 weeks); mine, harbour, market charter,
  walls, barracks, armoury, cog 5,200-7,800d (8-16 weeks). **Paid monthly as it is built**, the
  rest on the final week; a missed instalment pauses (upkeep still due), 3 missed abandons.
  NPC works go through the same instalments and the same store materials (they paid all up
  front and used no materials before).
* **Starting chests** (F12): county 2,400-4,800d (3.5-7 months), duchy 7,200-14,400, king
  18,000-36,000. `PENCE_NATIVE_MIN_AVG_TITLE_GOLD` 3000 -> 1000 (else the legacy x240
  redenomination fires on a poor world!) and a fixed `DUCAL_CHARTER_GIFT_D = 1440`.
* Households by means: share stays 0.85 for now; the sinks below do the work. Revisit by sim.

## v2.5 Wants and prosperity (S6)
* v2.2's `goods_met` is the needs tier; towns/cities add comforts and named luxury wants (S6).
* The court eats too (F16): a customary table draws ale and cloth from the seat store, a lordly
  one wine, spices and winter furs; short luxuries are bought at 1.5x or the lordly renown is
  forfeit.

## v2.6 Sinks (S7; F13, F14 — the user: "majorly expensive")
* **Dowries** frozen at betrothal (3 months of the bride's house's render; 0 on world-gen
  betrothals), **transferred** house to house (never minted); short = pays what it has, a
  slight (-15 opinion, -5 esteem).
* **Wedding feast** tier from the host's table (lean/customary/lordly), capped by what his
  chest and stores afford; the player may set it before the day.
* **One feast mechanic** (the Span's 120d pursuit folds into it): heads x person-days of food +
  ale (+ wine/spices if held) and 360d customary / 960d lordly a feast; a feast during a dearth
  is a deed (`feast_in_dearth`, unrest +5, against Compassionate/Temperate).
* **Endowments**: bell 1,200d, chapel 3,600d + stone/timber, glebe 7,200d; piety cooldown a year.
* NPCs pay all of it, by temperament and means.

## v2.7 Loans (S8; F15)
* NPC **project loans** are NOT distress debt: `rec["project_loan"]` at ~0.5%/month over 24
  months, at most one, up to half a work's cost when the chest covers the other half and the
  surplus covers 1.5x the service; only missed instalments fall into `debt_d`.
* Player loans: `for_work_key` raises the ceiling to min(cost, 6 months' render), a 4-quarter
  term. Merchants as lenders (purses recycle margins).

## v2.8 Intelligence (user, 10-24) — the councillors carry the economy
Today (Flash G): the spy report = REAL figures (gold, armies, levy, knights, companies, net,
unrest, works, faith) for 360 days; the embassy = KNOWN band words for 730 days + opinion +
ruler skills; the Economy map mode shows a food band at KNOWN, top surplus goods and bread at
REAL. NPCs already spy and send embassies (5%/month, 2 a month world-wide) and their matches read
the knowledge; their wars and trade do not.
* **Embassy (chancellor, the official picture)** adds the trade picture in words: what they
  have in glut, what they lack, what their towns crave, how their barns stand.
* **Spy (spymaster, the hidden picture)** adds the numbers: stores in months, the prices of the
  short and wanted goods, the realm's debt status — and **one secret** (user: "secrets and
  dirt"): a fresh secret of the target ruler or his court, through the same door the dungeon's
  torture uses (`dungeon._torture_yield`: a KNOWS_RUMOR the captor lacks) — or, if the deeds
  knower door is the right one, that door. Check the door before building; if it is messy, the
  secrets go to OPEN_ITEMS with this sketch and the rest of v2.8 still lands.
* The Economy map mode shows wants at KNOWN.

## v2.9 Phases (each: build -> its probes -> a 5-year sim -> tune)
* **P0 perf**: journeys store + route cache (before any train scaling). Measure.
* **P1 food + consumption + trade**: v2.1, v2.2, v2.3.
* **P2 land + harbours + costs + start**: v2.4 (world-gen; reroll the probe testbed and the
  sim source world; the probes in the review's DOWNSTREAM section move with it).
* **P3 wants + the court's table**: v2.5.
* **P4 sinks** || **P5 loans** (file ownership split): v2.6, v2.7.
* **P6 intelligence + UI** (Opus): v2.8, S9.
* Gate: full suite once, `--all --soak`, llama up, PC held awake. Nothing merges without the user.

## v2.10 The user's answers (2026-10-24 late, binding — override v2.6 where they differ)
1. **Wedding and feast tiers** (modest / customary / grand / lavish), the ruler picks. The payoff
   is NOT a new prestige system (renown stays as it is — a counter nothing reads; do not build
   on it). It is:
   * **opinion** of the other house, the guests, the household and the vassals, scaling with tier;
   * **rank expectations**: each rank has a customary tier — below it is an insult (negative
     opinion from the other house and the guests), above it impresses;
   * **grand and lavish open the feast to the county**: the folk eat, unrest falls;
   * **the deed** carries its tier and is judged by values through the one door
     (`virtues.judge`): the generous and the proud approve lavishness, the temperate and the
     pious frown, a lavish feast in a dearth is `feast_in_dearth`.
   Feasts use the same tiers and payoff; the occasion flavours it (holy day: piety; victory: the
   marshal's men; knighting: the knights; an honoured guest: that guest).
2. **Feasts any time, diminishing returns**: each feast within ~3 months of the last gives less
   opinion (one cannot buy favour), but a lord may always feast an occasion.
3. **Foreign ships fill a map-wide shortage**: outland cogs carry any good scarce across the whole
   map (not only wine, furs, spices), priced ~2-3x base, to harbour towns only; the coin paid
   leaves the map (a sink). A lifeline, not a substitute for building.
4. **Dowries are negotiable in the match offer**: the proposer names a dowry (the bride's house
   pays by default, the groom's if matrilineal; the offer suggests ~3 months of the paying
   house's income); a bigger dowry raises the acceptance odds (a term in the match acceptance
   roll), a dowry below the rank's expectation lowers them. NPC proposers choose by means and
   desire. Paid house to house at the wedding (never minted); short = pays what it has + a slight.
   World-gen betrothals carry none.
5. The probe gate (full suite, `--all --soak`) runs ONCE at the end of all of this, over
   macro-econ + scarcity together.

## v2.11 Your own realm through your council (APPROVED by the user 10-24 late — built in P6)
Today (Flash H, `logs/scarcity/flash_h.txt`): own titles are "natural REAL" — omniscient and
skill-blind. Unrest: band words on the Demesne tab (EconomyPanel.ts:2048, "never a meter") but
the exact number in the Rulers panel (RulersPanel.ts:1354) — inconsistent. Banditry: the exact
number, bar, trend and baseline (EconomyPanel.ts:1191; travel_api.py:975 `TODO(banditry-fog-of-
war): currently omniscient`). Corruption: tracked, drains render/dues/barn, and shown NOWHERE
(0 references in game/src; folk talk only). The "Render kept" meter counts banditry only
(EconomyPanel.ts:1193) and the loss line omits graft (finance_engine.py:1143-1150). Food,
stocks, prices, works condition: exact. The skim: hidden until an audit (good). Claims against
the player and pressure: not tracked (player titles never rise, macro-econ v1).
Proposal:
* **Steward** (stewardship) — the books: render and its losses split into roads / grumbling /
  "the reeves keep back" (graft); corruption as a band word per county, sharper with skill
  (low: "the accounts seem thin"; mid: band + trend; high: band + which county is worst). A
  dishonest steward plays down the graft he shares in and his own skim stays out of the book.
* **Marshal** (martial) — the roads and the men: banditry as band + trend; the number only at
  high martial; no marshal = what is heard (a band, a season late). The travel planner reads
  the same (closes the TODO).
* **Chaplain** — the folk's mood: unrest stays band words everywhere (the Rulers panel's own-
  title number goes, for consistency), with the trend.
* **Spymaster** (intrigue) — what is hidden at home: which county's chain is worst and roughly
  how much it takes; a known culprit raises the next audit's odds; claimants and plots against
  you (CLAIM_ON edges on your titles) listed when found.
* **No officer in the seat** = only what the lord sees and hears himself.
* Food, stocks, prices and works stay exact (your own barns and walls).

## v2.12 The steward asks first (user, 10-24 late)
The outland lifeline (P1, cogs.py) charges the receiving county automatically. For a PLAYER's
county it must ask first: the steward raises it (a council matter / the steward's word in the
Economy book: "a foreign cog offers N <good> at <price>; buy?"), accepting lands and pays, refusing
or letting it lie past a few days sends the cog on to the next needy port. NPC counties keep the
automatic purchase. Built with P6 (the matter + UI), or earlier as a small fix after P2.

## v2.13 Trade pays its way (user, 2026-10-25 morning, binding)
The s7 sim (tunings 1-5) kept a typical count's chest flat but total coin grew x5: trade MINTED coin
(goods taken and sold with nobody paying; the merchant's margin, export dues and arrival dues all
created on arrival; a hub town took 41-61k a month in dues against a 757 render). I proposed capping
a county's dues; the user rejected it: "Capping doesn't seem like a natural solution to me. It's an
easy solution but it kind of goes against the ethos of the game." Decision: **trade pays its way** -
the merchant buys the cargo from the exporting county (its title is paid), the importing county
buys it (its title pays, keeping the lord's dues), the merchant's profit is the real price gap; no
coin is created by trade; a county buys only what it can afford and trains are not sent where the
buyer cannot pay; the player sees his imports and exports on his account. Brief:
logs/scarcity/brief_trade2.md.

## v2.14 Wages reach people; people live on them (user, 2026-10-25 midday - QUEUED after the s8 sim)
User: "making the economy actually be somewhat true to life ... the player really feel like they are
in a living breathing world, with every person full of their own concerns and wants and goals and
needs." Measured motive: the household bill (servants, council, herald, watch, knights' keep) is
debited from the chest and LEAVES THE MAP. No courtier, kinsman or servant has an income, which is
why lenders came up empty once loans stopped minting. With trade made honest (v2.13), probe_finances
shows the median county chest x0.20 in 3 years. Rule: who pays whom, never caps.

1. THE ROOF FEEDS. Whoever's roof a soul sleeps under bears its board, from that house's larder or
   chest. This is already the household's lights-and-board line. Castle folk (servants, the
   household, kin at home, guests, fosterlings, hostages) have NO food drain of their own.
2. WAGES TO THE WAGED, from the payer's chest into named souls' purses:
   - councillors' fees;
   - knights' pay;
   - herald, captain and the watch's sergeants;
   - servants' wages. A named servant gets his own wage. The unnamed quota stays one household line,
     paid to the county's common folk (see 5), not to nowhere.
   - A realm that cannot pay owes arrears, and that is remembered: opinion, desertion. The existing
     arrears and desertion rules stay.
3. KIN AND LANDLESS NOBLES live on a PORTION:
   - The head of the house pays each dependent kinsman an allowance from his chest: spouse, children,
     siblings, a widowed mother (her dower: the customary third), and an unlanded uncle.
   - The amount comes from the house's means and the head's temperament (generous, miserly).
   - Each kinsman EXPECTS a portion by his station and birth order. Paid less, his opinion of the head
     falls; paid more, it rises. This is the same expected-tier pattern as feasts (v2.6), and it feeds
     the existing scheming and kin rivalry.
   - A kinsman with land or an office lives on that instead, or as well.
   - KIN ELSEWHERE:
     - The allowance still comes from his OWN head of house, sent across the map. Board comes from the
       roof he is under.
     - A fosterling's house may pay the host a fostering fee.
     - A hostage is fed by custom.
     - A daughter married out belongs to her husband's house: her pin money is his to pay, and her
       birth house's duty ended with the dowry.
     - A brother serving another lord, as castellan, knight or courtier, is paid by that lord, and may
       still draw a portion from home.
   - Non-councillor courtiers live on a portion from their own house. If they serve (lady-in-waiting,
     household knight), they also earn that service's fee.
4. PEOPLE SPEND - their own wants, station by station, monthly and deterministic:
   - CLOTHES (cloth bolts) and DRINK (ale; wine for the gentle), bought at the market where they live.
     The coin goes to that county's title (or a shop till), and the goods leave the store.
   - Men of war: horses and arms.
   - Gifts to lovers and friends: opinion.
   - Alms by piety, to the church, the poor and unrest.
   - Dice by temperament.
   - SENT HOME (user 10-25): a servant or worker from a village sends part of his wage to his family
     there. The coin goes into that county's common folk, where it eases want, unrest and hunger in
     the village and is spent at its market. This is how a castle's wages reach the countryside, and
     it is the natural answer to a servant growing proportionally rich on board he does not pay for.
     The share comes from his kin ties and temperament. It is not a cap.
   - SAVING toward a goal: a younger son's horse and harness to seek service, a mother's dowry chest for
     her daughter, a knight's armour, a burgess's house.
   - An unmet want is a grievance (opinion of the payer, stress). A met one is contentment.
   - The goals are visible in the dossier as concerns. That is the "living breathing world" the user
     asked for.
5. COMMONERS:
   - Peasants stay AGGREGATE. They make the render and eat their own grain, as now.
   - Town workers and craftsmen (the roll call's workers and the masters) are paid wages by the county
     title, which owns the output (B-LEAKS: the workshop output IS the county's). They BUY THEIR FOOD
     at the county market: grain, bread and ale out of the store, coin back to the title.
   - In dearth, prices rise, a worker's wage buys less, and hunger shows as unrest. This is the poverty
     politics the user asked for (10-24), and it arises without a clamp.
6. THE CHURCH:
   - Tithes and endowments go to the clergy's purses: abbot, bishop, priest.
   - The clergy pay alms (to the poor: unrest down) and build. The abbey LENDS from a real purse,
     which brings abbey loans back naturally.
   - Peter's pence goes to Rome: a real exit from the map (see 7).
7. THE EXITS. With every coin conserved, the faucets (render, tallage, mines) need natural ways OUT,
   or coin piles up. They are:
   - outland luxuries (v2.13 already);
   - Peter's pence and pilgrimages abroad;
   - ransoms and tribute paid beyond the map;
   - coin hoarded and lost: a miser's buried chest, a dead man's hidden purse. This is small, and
     keyed and deterministic.
   - Tune these against the faucets in the sim; never clamp a total.
   - s8 EVIDENCE (5 years, trade honest): the sinks that still BURN coin to nowhere, and should pay
     SOMEONE instead, are:
     - feasts: 265k. The food, wine and fees go to the county market or title, the cooks, the
       minstrels and the merchants who sold the spices.
     - endowments: 32k, to the clergy's purses (see 6).
     - the traders' household spend: 48k (`merchant_purse`). It goes to the market where they live.
     - the steward's food purchase.
     After that, only the explicit exits above leave the map.
     - Coin also POOLS in merchants: 0 → 204k, 22% of all coin. v2.14's spending (4) applies to
       traders too: they spend by station and save toward goals (a house, a ship, a daughter's dowry).
8. PERF: one monthly batch per purse-holding soul, run as set operations, never a query per soul.
   The sim measures it. Thin souls with no purse stay out of it.
Before building: an Argon review of this section (the player's eye: what does a portion look like
from the head of house's chair? Can he see what each kinsman expects? What happens when he cuts one
off, or a kinsman is captured, outlawed, or turns monk?). After building: a 5-year sim with
`money_flows.csv` per reason.

## v2.15 v2.14 after the Argon review (2026-10-25; review: logs/scarcity/argon_v214_out.json)
Argon's decisions are ADOPTED unless amended here. Builders read the review file in full
(structured_output.findings: each has evidence with file:line and a decision).

A. ONE WAGE SPLIT (finding 1, blocker). Today the player's and NPCs' wage bills use different maths.
   The quota counts zero for the chancellor and spymaster, and envoy stipends burn
   (officer_missions.envoy_stipends). New module `db/wages_pay.py`, run inside `_run_month`, for
   player AND NPC rulers alike:
   - total debited from the chest == the sum paid into named souls' purses + the remainder to the
     county's common folk (B).
   - Seated councillors, the herald, captains, knights on the roster, envoys and `serves_cid`
     attendants are paid FIRST, de-duplicated by cid.
   - An NPC's household-by-means scale (wscale) scales what is PAID. A poor lord pays his people less
     than their due; that is ARREARS, felt as opinion. Arrears and desertion rules stay.
B. THE COMMONERS' PURSE (finding 2, blocker): `econ_state["counties"][cid]["folk_d"]`, plus a
   church purse `church_d` per county, both separate from the lord's TitleNode.gold.
   - Payments to local tradesfolk go to folk_d: feast purveyors, the court table, larder grain, the
     steward's grain buying, lights, repairs, works' labour, traders' household spend.
   - This also fixes the lord paying himself when he buys from his own county.
   - folk_d SPENDS at the county market: goods out of the store, coin to the title. Its weight
     (folk_d per head) is a want/poverty signal: low folk_d with high prices is unrest (the 10-24
     poverty politics), with no clamp.
   - The render stays the faucet, as now.
C. NO SECOND FOOD DRAW (finding 3, blocker): `econ_step.week_step` stays the ONE physical draw.
   The town/craft share of that existing consumption is PAID for out of folk_d. The peasants' own
   grain is not paid for.
D. ESTATES (finding 4, blocker). A soul that dies with coin and no heir passes it to:
   1. parents, then
   2. siblings, then
   3. the house head's chest, then
   4. the employer, then
   5. the county title (escheat).

   The corpse's gold is always zeroed. The outlaw's coin goes to the lord, as B-LEAKS ordered it.
   The "exits" stay real, never clamps.
E. CATCH-UP (finding 5) is the Sonnet job running now; v2.14 steps are keyed by (mkey, cid).
F. KIN PORTIONS (finding 6), `db/portions.py`. The head of house is found 3 hops out
   (uncles/aunts/nephews/nieces; WIDOW_OF for unremarried widows). The cases:
   - captive: the portion continues; the ransom is the house's affair.
   - outlaw: cut off by law; a soft-hearted head may send coin in secret, which is a crime if found.
   - monk/nun/priest: no portion; the church feeds them; a gift at entry (the "dowry to the church").
   - bastard: a smaller customary expectation, and a head's choice (acknowledged or not).
   - ward: fed by the guardian's roof; his OWN estate's income pays his portion; the guardian may skim
     (an existing graft shape).
   - a child lord's regent: paid as an office by the realm.
   - remarried widow: her dower stays hers for life.
   - a landless house: no portion; kin live on service, gifts, and marriage.
   - double-hatting: an office's wage counts against the expected portion.
   - player as a NPC's kinsman: he RECEIVES a portion into his purse by the same rule.
   - player as head: he sets portions (G).
G. THE PLAYER'S HOUSEHOLD TAB (finding 7). This is UI, mine (Opus):
   - a "Kin of the house" roll: name, relation, where they live, what they expect, their current
     setting, and their mood about it;
   - settings bind at the next account (`portions_next`), so toggling cannot be exploited;
   - a one-shot "Give coin" gift;
   - a household-wide envelope.
H. PERF (finding 8): 3 set reads and 1 batched transaction a month; LedgerNodes only for the
   player's own accounts (souls' purses move by a batched SET, recorded in money_flows by reason).
I. CONCRETE RECIPIENTS (finding 9):
   - Remittances are REMIT_SHARE 0.25, shifted by compassion and greed (50% in dearth at home), to the
     origin county's folk_d.
   - Feasts, endowments and trader spending pay folk_d, church_d and the clergy's purses.
   - Souls' wants and goals (v2.14 #4) spend into folk_d, church_d and merchants. Kit, wardrobe,
     piety and opinion effects follow.
PHASES (Argon's, amended):
- P1 catch-up + estates (E, D).
- P2 folk_d/church_d + recipients (B, C, I-payouts).
- P3 wages_pay + remittances (A, I-remit).
- P4 portions engine (F) + the Household tab (G; me).
- P5 souls' wants/goals (v2.14 #4).
- Then a 5-year sim: minted == the stakes only, burned == the exits only.
Each phase: one Sonnet builder, its probes, my audit. The full suite runs once at the end.

## v2.16 follow-on epic: houses in exile (user idea, 2026-10-25 - APPROVED; the user builds it in a NEW THREAD after scarcity lands)
User: "should we have a few float around with claims at world gen, split and living in other
people's castles as they are unlanded."

What the code has today:
- Unlanded SOULS exist and work: courtiers, kin, knights. `generator.py:555` seeds a landless noble's
  purse at `SEED_LANDLESS_NOBLE` 240-2400d. `lieges.py` treats them as serving someone, `guests.py`
  lodges them, and `feasts` handles a landless host.
- CLAIM_ON edges exist (de_jure, succession, from risings and wars), the war AI has `cb_claim`, and
  the spymaster reports claimants (council_intel).
- What does NOT exist: a whole HOUSE with no landed head. `ruling_house_of` finds no head, so it would
  be portionless, and nothing generates one at world gen.

The idea:
- **How many, and where from:** 2-4 per realm at world gen. Origins are a line deposed by a rising, a
  cadet branch whose land was lost, and foreign exiles.
- **The claim:** a CLAIM_ON (kind `dispossessed`) on a real county.
- **Where they live:** split across several roofs. The head lodges as a guest of a lord who is a rival
  of the current holder. Kin live as courtiers elsewhere or in a town; a son serves another lord as
  a knight.
- **Money:** the remains of the family's coin (in the head's purse, with no chest), a patron's pension,
  and service wages. The head pays portions from a shrinking purse, so time pushes them to act.
- **Goals (v2.14 #4):**
  - win a patron to press the claim (a backed `cb_claim` war, where the patron gains a grateful vassal);
  - marry into land;
  - scheme against the holder.
- **What they do to the world:** a claimant gives the war AI a reason to fight (s8 had no war after the
  first month). They are a marriage and alliance prize for the player, a threat to the player's own
  land if he holds a contested county, and a guest at his court he must decide about.
- **Needs:** a world-gen change, so REROLL the test world, plus guests and lodging for a long-staying
  household.

## v2.17 A lord feeds all his counties (s8 finding, 2026-10-25; Flash: logs/scarcity/flash_multicounty_out.json)
Coin pooling is correct: `ruler_ai.solvency` sweeps lesser titles to the top title monthly, and
works/feasts draw on the pool. The FOOD is not. `finance_engine` ~1140-1166 strips every held
county's in-kind food render into the TOP seat's barn. A lesser county (Fieldness, s8) goes into
dearth and then famine while its own lord's barn is full. Relief exists only as the temperament-gated
`dearth_choice` → `econ_buy_grain` (ruler_ai ~345-361, ~1520-1552). Famine and poverty push unrest
to 100, and the riot then halves the render: a lock.

Natural fix (no caps):
1. **Each county's render in kind stays in THAT county's store/barn** (the lord's barn at that seat,
   or the county store if it has no castle). It is not hauled to the top seat. The top seat's
   household still eats from its own county's render plus what it buys.
2. **A lord's barns are one larder.** When one of his counties falls to dearth and another of his
   barns has a surplus, the steward moves grain between them.
   - Use the lord's wains (`carts.py`, the real hauling, with its days on the road) where they exist.
   - Otherwise, a direct transfer between his own stores that costs the haulage in coin, to folk_d.
3. **Temperament changes how fast and how much, not whether.** A callous lord sends late and little
   (the deed is remembered); a compassionate one sends early.
4. **The pooled chest buys relief** (econ_buy_grain) for a county in famine when no barn of his has
   grain, judged by the same temperament speed.

Probe: a two-county house, one county in famine and the other with full barns. Within weeks, grain
moves, coin moves only for haulage, and the famine county's unrest stops climbing.
After P3 (it shares finance_engine).

### v2.17 (cont.) Castellans and second castles (user, 2026-10-25 - APPROVED)
Today: a lord with two counties lives at his top seat. The other castle keeps whoever was there (the
old household, the previous lord's kin), unbilled and unpaid: B-WAGES pays only the SEAT's named
staff. "Castellan" in the code is just a synonym for marshal.
1. **A CASTELLAN for every castle the lord holds beyond his seat:** an office, his own appointment.
   - The NPC AI prefers a landless kinsman (younger son, brother, uncle), then one of his knights,
     then a trusted household man. It is keyed and deterministic; temperament weighs kin vs merit.
   - The player appoints from the Household tab (UI is mine). Until he does, the AI's pick stands in
     and he is told.
   - The castellan lives there. His wage is wages_pay's (an office), and it counts against his
     portion (v2.15 F double-hatting).
2. **A REDUCED HOUSEHOLD at each such castle:** the castellan, a garrison (the guard quota of a Count's
   keep, scaled down), and a few servants.
   - It is billed to the lord's pooled chest and paid by the same wage step: named souls into their
     purses, the unnamed share to THAT county's folk_d.
   - The existing staff there are kept; nobody is minted. Extra staff beyond the reduced quota are let
     go: they leave service and become commoners in that county, with no purse lost.
3. **The UNNAMED household share spreads across his lands.** The seat's unnamed remainder (B-WAGES:
   all to the seat county's folk_d) is split across ALL the lord's counties by population. A castle
   draws its servants from his villages, so a little coin reaches his outlying folk.
4. **The previous lord's family** (inheritance or conquest):
   - Kin of the new lord's house become his dependents: portions (P4), board at the castle where they
     live.
   - Kin of another house stay as the castellan's guests until a deterministic month (a season), then
     go to their own house's roof. If they have none, they stay as guests: the seam for v2.16's exiled
     houses.
5. **The barns** (v2.17 above): each castle's county keeps its own render in kind, and the castellan
   asks for relief grain when his county hungers.
After P4 (portions supplies the kin rules). Probes: a two-county house gets a castellan in the second
castle, the wages split across both counties' folk, the old staff paid, and the previous lord's kin
placed.

## FUTURE EPIC: works appear in the world (user, 2026-10-25 - APPROVED as a future epic, after v2.16)
User: "Make the works appear in the world, of course. How could the player visit them otherwise?"
Today (Flash, logs/scarcity/flash_buildings_out.json):
- A finished work changes only the numbers.
- Settlement buildings are worldgen-static and mostly generic; their trades are told apart by dressing
  (settlementDressing isTrade/isBarnish, settlementLife tradeOf). Windmills have distinct sails.
- Vineyard, saltern, muster yard and barracks have no 3D presence at all.
- look_bench cannot aim at a given building.

Shape:
- Building a work spawns its structure (a lot in the settlement or open country, or a room in the
  castle), named and visitable: walk in, meet the master and workers from the roll call, and see the
  goods.
- Distinct kit pieces per kind, held to the look-fidelity bar (the best tier's) and A/B-reviewed before
  change.
- look_bench gains a framing for a named lot, so the Economy book's vignettes can become real
  screenshots.

## v2.18 Pilgrimage has a reason; holy sites (user, 2026-10-25 night)
s9: 2,981 pilgrimages in five years (~50 a month), 831k pence, 87% of every coin leaving the map. The
vow was every soul's fallback goal and the only goal that repeated. User: "There aren't holy sites
yet but I think it should definitely be added."

**A. The vow needs a reason. BUILT 10-25 night, in fix1 (`soul_spend._vow_reason`):**
- **Penance:** an unabsolved grave deed he did (severity >= 6, or murder, poison, child_wrong,
  incest, heresy, apostasy, adultery).
- **Grief:** a parent, child or spouse dead within the year.
- **Healing:** he is sick or wounded now.
- **Devotion alone:** zeal >= 40, once in a life; zeal >= 70 may go again after ten years.
- Each reason is answered once. A token records it on the soul's done list (the deed's minute, the
  death's day, the month), so the same sin or grief never sends him twice.
- No reason, no vow. A soul who wants nothing keeps his reserve and looks again each month.
- The dossier says only "a pilgrimage". "In penance" would reveal a hidden sin.

**B. Holy sites (APPROVED by the user 10-25 night; built right after fix1 and the s10 sim).** Today there are none.
The groundwork is in `logs/scarcity/pilgrim/out_faith.json`:
- ReligionNode and STATE_RELIGION;
- `religion_catalog.holy_city_flavor` (Rome, Mecca, Uppsala..., flavour only);
- religion_geography paints contiguous homelands but saves no home county;
- cathedrals (the bishop's seat; City lots only), churches, monasteries, isolated wild monasteries
  and shrines exist as LocationNode structures.

1. **Each faith in the world gets 1-3 sites**, picked from places that already exist. No new geography.
   - **The great church:** the faith's grandest house (a Cathedral lot, else its largest Church) in the
     county nearest the centre of its own state-religion counties: its heartland.
   - **One or two relic shrines:** a monastery, an isolated wild monastery or a shrine in another of
     its counties.
     - Keyed picks; the larger the faith, the more sites.
     - Each gets a relic or saint named in the faith's own vocabulary. This is fixed narration for a
       place name, never a voice line.
2. **One store:** `religion_state["holy_sites"]` = {site_loc_id: {faith, rank (great | shrine),
   county, relic}}.
   - A migration fills it once for old worlds, deterministically. New worlds fill it at the end of
     world-gen.
3. **The pilgrim's coin goes to the site.** The soul vows for the nearest site of his own faith.
   - A grave penance, or a devout soul's second vow, chooses the great church.
   - His spend goes into the site county's church_d (offerings) and folk_d (inns, guides, relic
     sellers). A share of what the church takes goes to the county folk in alms, as today.
   - **A faith with no site in the world:** the soul vows for the far holy city (`holy_city_flavor`),
     and the coin leaves the map, the one remaining exit.
   - **A pilgrim of a faith that is persecuted where its site lies:** he goes all the same. The coin
     still reaches the shrine.
4. **What a site gives:**
   - A holy site's county grows rich in a natural way: offerings in, inns full.
   - The lord who holds it gains renown each year (one line in the book).
   - A holy war's goal prefers a county holding the attacking faith's site ("free the shrine"). That
     is a cause weight, not a new cause.
5. **The player sees:**
   - the sites in the Rulers window's Faith section and as map markers;
   - in his own county's Economy book, the pilgrims' offerings this year;
   - in a soul's dossier, "went on pilgrimage to <site>" as a deed. The `pilgrimage` deed kind already
     exists.
6. **Later, with the visitable-works epic:** a pilgrim actually leaves home for weeks and is met on
   the road, and a site is a place the player can walk into. A player's pilgrimage is a chip, never
   typed.

Probes:
- every faith in a fresh world has >= 1 site;
- the migration is idempotent;
- a month with a pilgrim moves his coin into the site county's church_d and folk_d (conservation
  holds);
- a faith with no site exits the coin.

## v2.19 The lords' coin comes back (user, 2026-10-26 morning; APPROVED. Argon reviews before building)
s11 (the commons buy their bread from their own peasants; holy sites; war ambition P1):
- The commons recovered: render median 77 -> 274, riots 43 -> 15.
- The lords are poor: title gold x0.24, county chest median 34.
- **The coin collects in three places:**
  - misers' hoards: 227k, 120 souls, mostly councillors (stewards first, the skim included) and clergy;
  - the commons of a few counties: the 10 richest hold 62% of all folk coin;
  - personal savings.
- **The rich/poor split is NOT geography.** Working industries per county are 3-10 (median 4; every
  county has a smith and a mill). The poor counties' craftsmen earn NOTHING, because their broke lord
  owns the workshops' output and pays them half of what it adds. A broke lord leads to unpaid
  craftsmen, a render they cannot pay, and a broke lord: a poverty trap.

**A. The survey** (render follows the commons' means):
- Every SURVEY_YEARS, per county, the lord's steward reassesses the customary render against the
  commons' standing purse (`folk_d` per head) and their last year's earnings.
  - A county grown rich owes more; a ruined one gets relief.
  - It moves by a bounded STEP per survey (a rate, not an outcome cap), so it lags reality.
- When it comes, by temperament:
  - a greedy or harsh lord surveys sooner and reads high;
  - a just lord surveys later and fairly;
  - the player's steward asks first (v2.12).
- The book shows the assessment, and the player can order a survey (an envelope).
- NPC lords may also lay the existing tallage on a visibly rich county when their chest runs low.

**B. Craftsmen sell their own wares.**
- A workshop's value added belongs to its craftsmen: the county's folk.
- The lord takes:
  - MARKET DUES on what is sold at his market (the county title; the existing market lot machinery);
  - the render.
- Today's FOLK_WAGE_SHARE wage paid out of the lord's chest goes.
- A broke lord no longer starves his craftsmen; a rich market enriches the lord through its dues.
- The goods the souls and the folk buy at market still pay the market's keeper as today. Check that
  nothing is paid twice. Read `econ_step._folk_acc` va, the market sale paths, and `pay_market`.

**C. Outlets for the rich** (consumption that circulates; nothing destroyed):
1. **Buying a manor and an honorary title.**
   - A soul above a wealth line, ambitious or vain, petitions his lord.
   - He pays the lord (to the title's chest) for a manor house (a dwelling in the county; lodging and
     home reuse) and a courtesy rank (a role or style, e.g. "of <manor>"; never a TitleNode, never
     land).
   - The lord gains coin; the man gains standing (esteem; a dossier line).
   - NPC lords sell; the player is asked by a chip or matter, and may sell.
2. **His own feasts and hunts.**
   - A rich soul holds a feast (the feasts machinery, a host without a title: the folk paid).
   - He buys hunting rights: a fee to the lord, the huntsman's wage to the folk.
3. **Display:** fine clothes, plate and a good horse, as market goods. `soul_spend` gains a "display"
   want that scales with spare coin and vanity.
4. **Piety:** endowing a chantry (masses for his soul), a window or a tomb, paid to the county's
   church. It is a goal kind with a memory and esteem; a pious greedy man's conscience outlet.
5. **Lending, and it is usury.**
   - A miser lends his hoard to lords and burgesses in need, at interest, through the existing loans
     machinery as a new lender kind ("a moneylender").
   - Every loan he makes is a USURY deed (it betrays a value the church holds). Known to the lender's
     confessor and the borrower, it is a sin a later penance pilgrimage answers.
6. **Hoards draw thieves.**
   - A known hoard (greed shown, a fat purse) raises the keyed chance of a theft on the crime system
     (burglary).
   - The thief's take is real coin to the thief.
- **Misers spend.** A "hoard" goal now leaks: each month a miser spends a small share of his excess
  on C1-C4 by temperament, before he hoards the rest.

**Then:** an s12 sim. The targets:
- the lords' chests no longer collapse;
- the commons are not squeezed back into riot;
- the coin stays near flat;
- the hoards shrink.

The FOLLOW-ON epic (geography and enterprise) is `plans/ways-up.md`.

### v2.19 Revision 1: after Argon's plan review (2026-10-26; logs/scarcity/v219/out_a.json). All 8 findings ACCEPTED.
1. **B, the market belongs to its folk** (blocker).
   - `acc["va"]` is a book valuation, not coin. Today every market sale pays the Count TITLE in full:
     - merchant buys at the origin (B-TRADE2);
     - souls' `pay_market`;
     - the folk's comforts;
     - grain edicts.
   - **The decision:** the county's STOCK (the market's goods) belongs to its folk, `(FOLK, county)`.
     - Every sale out of the stock pays the folk, and the Count title takes MARKET DUES on each sale
       (the existing dues rate, `DUES_DIVISOR` / dues_mult).
     - A purchase INTO the stock (imports, grain bought in, the barns sold to market) is paid BY the folk,
       with the same dues.
     - The lord's own render in kind (the barns) stays his: a barn sale pays him.
     - The `folk_wage` transfer goes (va stays a metric only).
   - Every sale path is re-pointed: merchant_travel/trade_engine, `soul_spend.pay_market`, econ_step
     comforts, econ_edicts, castellans relief, cogs and carts cargo.
   - `trade_conservation` and `coin_conservation` must hold.
2. **The survey never touches the mine** (blocker).
   - The survey multiplier lives in its own `blob["survey_mult"]` (default 1.0). It applies in
     `_render_month` to the NON-MINE base only.
   - It is assessed against a 12-month ring of the folk's inflows (`c["folk_in_12m"]`), updated at month
     end.
   - It moves by a bounded step per survey.
3. **An NPC tallage is in-memory inside the month** (blocker). It is a helper that takes through
   `_folk_take(econ, folk_taken, county, ask)`, respecting what the render already took. Never call
   `finance_policy.tallage` (it loads and saves state itself) from the month.
4. **Misers can spend** (blocker).
   - Misers (greed >= MISER_GREED) run the wants at a greed-reduced share.
   - The lump-sum outlets (C1 manor, C2 feast or hunt, C4 piety) are weighed against the accumulated
     hoard (gold less reserve), decrementing the hoard's goal[2] when spent.
   - Vanity: a `temperament.vanity_of(vals, traits)` from the existing axes.
   - The display goods are the existing luxury and comfort goods (cloth, wine, furs, spices) at higher
     quantity. A horse is the existing horse goal.
5. **Prosperous commons buy more** (high; was the morning recommendation).
   - The folk's reserve becomes a small per-head sum (`people x FOLK_D_PER_HEAD`), no longer weeks of the
     board.
   - Their non-food and comfort demand scales with `folk_d` per head above that reserve. More wares
     sold means more market dues to the lord, and more merchant trains.
6. **Feasts for a landless host** (high). `feasts.seat_county` and `seat_fort` fall back to the host's
   home county and home fort. A soul's feast chosen in soul_spend is queued as a descriptor and held
   after the commit.
7. **The moneylender** (high).
   - A new lender kind, `"moneylender"`, backed DIRECTLY by a rich miser soul (not the merchant pool):
     principal from his purse, instalments and interest to his purse.
   - `ruler_ai._pick_lender` considers him.
   - **Usury** is a new deed kind (DEED_VIRTUES betrays a value: pick from the real poles in
     traits.json, e.g. Generous/Charitable or Just; verify). It is recorded when a loan is made; the
     borrower knows it.
   - A grave-enough usury (severity) joins the penance reasons.
8. **Burglary** (high).
   - A monthly keyed burglary pass over souls holding a big purse, weighted up for a shown Greedy trait
     or a known usury deed.
   - A thief is picked in the county (an existing thief or commoner pick). A keyed share moves
     `(CHAR miser) -> (CHAR thief)`, plus a `housebreak` deed.
   - The pass is batched and post-commit.
9. **The manor** (medium).
   - The manor is a `Structure` in the county with a guest chamber. The buyer's `home_id` stays at his
     employer's seat while he serves; his manor is a property.
   - The ask to the PLAYER is a petition (`petitions.PETITION_KINDS["manor_grant"]`), answered by the
     existing chips.

### v2.19 phases (by file ownership; reviews: Argon on each diff)
- **P1 (Opus agent), B and item 5:**
  - the market belongs to its folk, with dues;
  - the reserve and the demand scaling.
  - Files: econ_step, merchant_travel/trade_engine, econ_edicts, castellans relief, carts/cogs cargo,
    and soul_spend's `pay_market` only.
- **P2 (Sonnet, parallel with P1), items 6-8 and 9's backend:**
  - feasts' landless fallback;
  - the moneylender and usury (finance_loans, deed_catalog, virtues, ruler_ai's `_pick_lender`);
  - burglary (a new module, called from finance_engine's post-commit);
  - the manor petition (petitions, lodging).
  - P2 does NOT touch soul_spend, econ_step or the trade files.
- **P3 (after P1):**
  - A, the survey (finance_engine render, ruler_ai's tallage choice);
  - item 4, misers spend (soul_spend: wants for misers, lump-sum outlets wired to P2's doors).
- **Then:** s12 (one sim set, nothing else heavy running), the screenshots, and the full suite at the
  gate.
