# Ways up: new wealth from geography and enterprise (follow-on epic; user APPROVED 2026-10-26)

After scarcity's v2.19 (the survey, craftsmen selling their own wares, outlets for the rich) lands. A poor
county needs real paths up, and rich counties should be rich for reasons the player can see on the map.
User: "I do think it's realistic that some counties are richer than others ... What gameplay feature is
there for poor counties to get out of poverty?"

Rule for every item: natural mechanisms only. Coin moves between real purses. Keyed rolls, no random.
A month played day by day equals one jump. NPC lords use every item too. The player acts by chips.

## D1. Toll houses (buildable)
- **Today:** tolls exist (`tolls.py`: pass gates, toll houses, rates by county wealth), but toll houses
  are placed at world-gen (3 in a world) and cannot be built.
- **The work:** a `toll_house` work for a county that a king's road (`route_engine` road edges) crosses.
  - Built once per crossing.
  - Its take is paid by the merchant journeys and travellers that pass (the existing toll path), into
    the county's treasury. The skimmed share goes to the reeves, as since fix1.
  - Too many toll houses on a road make merchants choose another route. Read `merchant_travel`'s
    routing cost.

## D2. Prospecting
- **Today:** resources are seeded at world-gen. Untapped potentials exist (level-0 mines, bog iron,
  hill veins) but nothing new is ever found.
- **The expedition:** paid (miners' and surveyors' wages to the folk), for months, in a county.
  - A keyed chance by terrain: hills and mountains for ore, stone and silver; fens for bog iron and
    peat; coast for salt.
  - It finds a new level-0 potential to develop, or nothing.
  - A precious-metal find is rare, and history-making: the realm talks of it (a deed). Its mine is a
    named coin source.

## D3. Farming by land
- **Today:** fields come from the headcount (`manpower.arable_for(people)`) times a terrain multiplier
  (plains 1.25, river 1.10, mountain 0.85).
- **The change:** fields come from the county's AREA (its hexes or tiles on the map) and its terrain,
  capped by the hands to work them.
  - A big plains county is a breadbasket that sells grain to hilly neighbours.
  - A crowded small county must buy food.
  - The grain trade (merchants, carts, cogs) carries it.

## D4. Bridges and ferries
- A work where a king's road crosses a river.
  - A ferry is cheap; a bridge is costly but lasts.
- It shortens the route (`route_engine`: a new or cheaper edge), so merchant traffic shifts to it.
- It takes a crossing toll (D1's machinery).
- A bridge town becomes a hub.

## D5. Relics: a new shrine
- A lord or an abbey acquires a relic:
  - bought abroad (an outland import: a named exit); or
  - bought from another church (a transfer); or
  - STOLEN, the "holy theft" medieval monks practised: a crime and a deed.
- The county's church becomes a shrine (v2.18's holy-site store, rank "shrine"; a faith's site count
  may grow by acquisition).
- Pilgrims' coin follows. The site's fame grows with miracles (keyed, rare, a deed).

## D6. The Cistercian route
- A lord endows a new abbey in a poor, empty or upland county: land and coin to the church.
- Over years the abbey:
  - clears waste and raises sheep (shepherds, then weavers);
  - lends (v2.19 C5's moneylender is the abbey's cousin);
  - feeds the poor in dearth.
- A slow, permanent lift for a county nobody else wanted.

## D7. Peace pays (war leaves scars)
- **Today:** an enemy host eats double from the store and adds 5 unrest a week (`econ_war`). Nothing
  lasting is damaged.
- **The change:**
  - A ravaged county loses fields (some arable burned, regrowing over seasons).
  - Its workshops' levels fall (looted, rebuilt by the works machinery or by the craftsmen
    themselves).
  - Its people flee (the existing migration).
- A county left in peace compounds; a war zone takes years to recover.
- War has an economic cost the AI weighs: war ambition's judgement can count the damage to his own
  lands as a defender.

## Later epics (not this one)
- **New towns and charters:** a lord charters a new town with lower dues for settlers. People move in
  from crowded neighbours.
- **Dynamic industries and moving people:**
  - Craftsmen set up shop where there is demand and material, and leave a dying town.
  - World-gen seeds industry by geography: towns are craft centres, resource counties get their trades,
    rural counties get a mill and a smith.
  - Population moves for work and poverty, not only famine.
  - Today: working industries are 3-10 per county, every county has a smith and a mill, nothing moves,
    and people move only in famine (abstract headcount, one hop).

## Phases and checks
Each item is its own phase with its own probe. Argon reviews this plan first and each phase's diff. A
5-year sim at the end checks:
- counties diverge for geographic reasons;
- poor counties climb;
- the coin stays near flat.

## Revision 1: after Argon's plan review (2026-10-26; logs/scarcity/v219/out_b.json). All 7 findings ACCEPTED.
**Sizes:** D1 medium, D2 medium, D3 medium, D4 LARGE, D5 medium-large, D6 medium, D7 medium-large.

1. **D3, farming by land** (blocker).
   - The harvest is capped by the field hands (`econ_step` ~903), the grain target is a static 8 weeks
     (`econ_catalog` ~1009), and grain above 11 months of the county's own headcount rots (`econ_step`
     ~1047). Extra land therefore grows nothing, and a surplus rots.
   - Counties are polygons (`LocationNode.polygon`), not hexes.
   - **The fix:**
     - arable = polygon area x `land_mult`;
     - a bounded outfield bonus where land exceeds hands;
     - the granary cap sized by the land's yield;
     - `SACKS_PER_FIELD_HAND` synced to `HARVEST_SACKS_PER_WORKER x (1 - SEED_SHARE)`.
2. **D1, toll houses** (high).
   - Merchants route "fastest", ignoring tolls (`merchant_travel._route_static`), estimate tolls
     without the real houses, and pay route tolls without the reeves' skim.
   - **The fix:**
     - route "thrifty";
     - estimate from the itinerary's real tolls;
     - pay through `tolls.credit_treasury`.
3. **D1 and D4, roads** (high).
   - WORKS write only the county blob, while `RouteEngine.reload()` (`travel_routing.py`) reads Crossing
     and Structure nodes once at boot.
   - King's roads already cross rivers at full speed.
   - **The fix:**
     - an unbridged-ford penalty on any road edge crossing a river; a ferry halves it, a bridge removes
       it;
     - a finished toll house, ferry or bridge mints its Crossing and Structure through `tolls.py`, then
       reloads the route engine and invalidates `merchant_travel.hop_table`.
   - D4 is the large one.
4. **D2, prospecting** (high).
   - Bog iron is seeded at level 1, not 0. There are no fens and no peat.
   - quarry and saltern are not site-bound, so they can be built anywhere.
   - **The fix:**
     - hills and mountains yield veins and quarries; river land, bog iron; the coast, saltern;
     - quarry and saltern join `SITE_BOUND_KINDS`;
     - a county with an unbuilt mine row counts as saturated for another;
     - at most one deterministic prospected deposit per county per decade.
5. **D5, relics** (high).
   - `holy_sites.nearest` ignores fame, so a new remote shrine draws no one. The lazy village shrines
     have no room or item to steal from.
   - **The fix:**
     - a `fame` field on site entries, subtracted from the distance in `nearest`;
     - relic purchase and holy theft as council or abbey missions (officer_missions) that MOVE a site
       entry between counties;
     - an outland relic import only when the faith is below its site count.
6. **D6, the Cistercian route** (high).
   - It overlaps `religion_mechanics.ENDOWMENTS["glebe"]` and the abbey lender. `CHURCH_SPEND_SHARE`
     drains `church_d` monthly.
   - **The fix:**
     - extend `endow` ("glebe"/"abbey") to a chosen county of the lord's, stamping `c["abbey"]`;
     - the abbey lender keys on that stamp;
     - the abbey's capital reserve is exempt from the monthly spend while it clears land (paid to the
       folk as labour).
7. **D7, peace pays** (high).
   - `hosts_eat` neither receives nor saves `manpower_state`, and runs per host every week.
   - Lowering industry levels would desync `works["built"]`.
   - `shrink_county` kills at least half of those fleeing.
   - The war judgement is attacker-only.
   - **The fix:**
     - pass and save `mst`;
     - damage once per county per week, keyed, stored as `arable_burned` that regrows seasonally;
     - sync `works["built"]` when a level falls;
     - fleeing people migrate, not die;
     - a defender's expected damage enters the ambition judgement.

## D3 REVISED (user, 2026-10-26): land helps through yield, pasture and room. Not raw grain.
This supersedes D3 above and Revision 1 item 1's "outfield bonus" framing. The mechanics fixes in that item
still apply:
- arable from the polygon area x `land_mult`;
- the granary cap sized by the land's yield;
- `SACKS_PER_FIELD_HAND` synced.

User: "do you think farms should be more productive if there aren't more farm hands than other
counties?" No. Medieval farming was bound by labour. Spare land helps in three ways:

1. **Yield per hand rises gently with land per head, then saturates.**
   - With land to spare, a village farms its best fields and rests the soil longer.
   - Grain per field hand = base x a saturating curve of (arable per field hand): a real gain at first,
     flat soon after. Name the curve's constants.
   - This is the post-Black-Death pattern: output per worker and wages rise, while total output follows
     the hands.
2. **Spare land is pasture.**
   - Land the plough cannot use (arable beyond what the field hands can work) feeds animals, which need
     few hands:
     - sheep, giving wool;
     - cattle, giving hides, and meat and dairy as food;
     - draught oxen, giving the plough team (a yield bonus to the arable).
   - Pasture output = pasture area x terrain (uplands and hills favour sheep, river meadows cattle) x a
     small herders' share of the hands. It goes into the stock as goods: `wool_sack` exists; add hides
     (a new good, or the `pelts_bundle` kin); food as the dairy and meat share.
   - A big, thinly peopled county becomes wool and livestock country and sells to the weaving towns.
   - Ties to D6 (the Cistercian route) and the shepherds and weaver industries.
3. **Room to grow.**
   - Population capacity follows the land (`cap_for_arable`), so a land-rich county can hold many more
     families.
   - The real payoff (the county filling up and producing more) arrives with the future epic "people
     move for work": a big empty county is a magnet for settlers.

**The result:**
- plains with good soil and enough people are the breadbaskets;
- big empty uplands are wool country;
- crowded small counties buy food and sell craft goods.

Trade follows from that.
