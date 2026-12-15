# The macro economy — NPC realms that can go broke, get rich, rot and recover (plan v1, 2026-10-24)

The user (10-24): the macro game must work with NO player and NO LLM — NPC rulers alone. Some
counties should go bankrupt and others swim in money, like real life, and either must be able to
turn around. Wealth should breed corruption ("corruption of people in the chain too, kind of like
banditry if the army gets too lax"); bankrupt counties should have more cause to back a contender
to oust the ruler, or the ruler fires the steward. The user trusts the design and asked that the
sim be run to see what happens; nothing merges without them.

Facts (7 Flash reads, `logs/balance/ans1-7.md` in the main checkout; verify before building):

- NPC money: Count render monthly (`finance_engine._render_month` ~508-533: base 400 + 160/village
  + 480/town + 1440/city + works adders, x wealth x harvest x tax x steward(0.85..1.15); coin share
  0.60; `fsw.drain` unrest x banditry floored 0.5; 10% tribute ONE hop to the liege, ~756-772);
  merchant dues; household wages + lighting on the TOP title (~800-822: Count 525d, Duke ~1,120d,
  King 1,195d + lighting); works upkeep/starts in ruler_ai.
- `ruler_ai.solvency` (~801-834) FORGIVES every NPC deficit: kings ~-1,305d/month minted back,
  41/97 counts loss-making (counts with 1-3 villages carry the full Count household). NPCs never
  borrow (`finance_loans` is player-only; reusable pure parts: `offer`, `_plan`, `_reduce`,
  `gage_apply`). Tribute does not cascade: dukes keep 100%, kings get only direct counts.
- No NPC wealth sink scales with wealth (geld, church ask are player-only).
- Merchants: `merchant_travel` spawn takes goods from the origin store FREE (~1013); arrival gives
  them to the destination free and MINTS the margin to the merchant (~1720-1735); 5% dues to the
  destination lord only. Same for cogs (~680-710, ~853-880). Industry recipes
  (`econ_step._apply_recipe` ~623) make goods, never coin; only mill/mine/market charter add render.
- Banditry (`finance_roads`): County.blob `banditry`/`banditry_x`/`banditry_wk`, weekly 5% revert to
  `baseline()` = 30*wealth + 0.6*`blob["corruption"]` - garrison/12 - 4*patrol - 5*walls; +2/wk at
  unrest>=50; drains render (`banditry_mult` 1-b/200) and tolls; runs for ALL counties.
  **`blob["corruption"]` already exists (world-gen) and nothing moves it.**
- Steward: honesty rolled once (`finance_audit.honest_p`, stored `state["steward"][tid]["honest"]`),
  skim 10-20% of the render when dishonest; audits are player-only and never dismiss.
- Unrest `state["unrest"][count_tid]` 0..100: bands, tax, geld, remit; theft at 70, riot at 85.
- Politics: `OPINION_OF` edges (muster reads them); `CLAIM_ON` (succession/fabricated/de_jure,
  10-year expiry); civil wars hard-blocked (`war_engine` ~1033); titles change hands only by death,
  conquest, `depose_to_heir`, ransom cession; `titles.transfer(conn, tid, cid, why, day)`.
  NPC council review: yearly slot, rationality roll, worst seat only, skill gap >= 4.

Found by the harness smoke (10-24, verified `finance_engine.py:536-596`):
- **NPC finances never use the council steward.** `_steward_snapshot` re-reads the council only for
  player titles; an NPC title's snapshot is the HOLDER (`cid = title.get("holder")`) and is never
  refreshed, so a seated NPC steward's stewardship, honesty and skim never touch the accounts, and
  `finance_audit.month_step` skips a holder who is his own steward (no NPC skim, ever).
- **NPC counties never riot or turn to theft**: `finance_policy.month_step` (unrest_flags, theft at
  70, riot/flight at 85) runs only for player titles (`finance_sweep.py:187`).

## Design (one store each; reuse before adding)

### M0 — the NPC steward is real; NPC unrest bites
- `_steward_snapshot`: NPC titles read the council steward exactly as player titles do (the
  `council_of` + Steward role query, monthly), falling back to the holder only when no steward
  sits. The honesty roll and the skim then run for NPC stewards (`finance_audit.month_step` already
  handles a seated steward). Snapshot replaced when the seated man changes.
- The unrest flags (riot at 85 -> `flight_until` 90-day x0.5 render; the theft-at-70 deed+case is
  NOT armed for NPCs in v1 — it mints CaseNodes into NPC halls nobody tries; log it) run for NPC
  counties: only the riot/flight half, which is pure finance state.

### M1 — budgets that add up
1. **Tribute cascades.** After the Count loop in `_run_month`, every non-Count title with a liege
   pays `TRIBUTE_PCT` of the coin it TOOK IN this month (its held counties' net coin + tribute
   received) to its liege, highest tier last so a king hears from dukes. One pass, in tier order
   Duke -> King -> Emperor. A knob `TRIBUTE_UP_PCT` (start 0.10).
2. **The household by means (NPC).** The wage + lighting bill of an NPC top title is multiplied by
   its TABLE: `lean` 0.65, `customary` 1.0, `lordly` 1.4 (`finance_policy` already has the lean/
   customary/lordly table, TABLE_OPINION and TABLE_RENOWN for the player — reuse the names and
   `state["renown"]`). ruler_ai picks it monthly (M4): lean when in debt or net < 0 for 3 months;
   lordly when the treasury holds > 12 months of household and the ruler is greedy/ambitious/
   bold-vain or simply rich (> 36 months); else customary. Lordly gives renown +1/month
   (TABLE_RENOWN) — renown is read by M6. This is the wealth sink that scales with wealth.
3. **Largesse.** An NPC liege whose treasury is above 24 months of household gives 1% of the excess
   a month to his direct vassals' top titles (split by their render), each recipient's ruler
   +1 OPINION_OF the giver (cap +40 from largesse). Money flows down; loyalty is bought.

### M2 — debt, bankruptcy, recovery (NPC titles only)
- `ruler_ai.solvency` stops forgiving. A shortfall becomes DEBT in `state["npc_debt"][tid] =
  {"d": pence, "since": day, "months_short": n, "status": "solvent"|"indebted"|"bankrupt"}`
  (one store, finance_state). The treasury still never goes below 0 (purse law).
- Interest `NPC_DEBT_RATE` 1.5%/month (the burgess rate). Each month the debt is the FIRST call on a
  positive delta (all of it until cleared). While indebted: no new works; the table is forced
  lean when rational >= 0 (an irrational/greedy ruler may stay lordly and sink).
- **Bankrupt** when debt >= `BANKRUPT_MONTHS` (6) x the title's gross monthly income (floor 600d):
  creditors take half the coin render as a gage (reuse `finance_loans.gage_apply` arithmetic or the
  same shape in npc_debt; the taken coin repays debt); unrest +2/month in the held counties (the
  reeves press the folk); household knights desert (NPC retinue -1/month while bankrupt, floor 0);
  the ruler's vassals and court lose -1 OPINION_OF him a month; works get no upkeep (condition
  decays). Recovery: debt back under 2 months of income -> "indebted"; 0 -> "solvent" (events).
- Record every status change in `state["npc_debt_log"]` (capped 200) for the sim and the Span.

### M3 — chain graft (County.blob `corruption`, live like banditry)
- New module `db/graft.py`, weekly step for ALL counties, beside `finance_roads.week_step` (same
  shape: `corruption` INT for every existing reader, `corruption_x` float carry, `corruption_wk`
  replay stamp; the world-gen value becomes `corruption_seed` on first touch).
- Baseline = seed + THROUGHPUT (0..+20: the county's monthly coin render + dues + barn value
  relative to the world median, log-scaled — rich counties tempt) + LAXITY (steward: +1 per
  stewardship point below 10, dishonest steward +10, no steward +15; unrest >= 50 +5; bankrupt +10)
  - OVERSIGHT (an audit in the last 180 days -15; an embezzlement/market-crime doom in the county in
  the last year -5 each, cap -15; the ruler's `just`/`diligent` traits -5). Weekly 5% revert toward
  the baseline, +1/week while bankrupt (unpaid officers help themselves).
- Effects, each at the existing seam: (a) render: `graft_mult(c) = 1 - c/250` folded into
  `finance_sweep.drain`'s combined multiplier (keep the 0.5 floor); (b) tolls: `tolls` toll_mult x
  graft_mult; (c) the barn: bailiffs take `c/5000` of each held county's barn share a week (only
  food; logged); (d) customs: `cogs._evades_customs` adds `c/200` to the evade odds and lets a
  non-greedy master evade when c >= 40 (the customs officer is bought); (e) banditry already reads
  `blob["corruption"]` in its baseline — it now moves.
- Lost coin is burned (officials have no purses), logged by `why` for the sim.

### M4 — the NPC ruler's levers and oversight (ruler_ai)
- **Table** choice (M1.2) and **largesse** (M1.3) decided in `ruler_ai.month`.
- **Steward focus**: NPCs set `policy[tid]["focus"]`: `stores` when a held county spent >= 2 of the
  last 6 months in dearth/famine; `trade` when the county has a non-food industry surplus and the
  steward's stw >= 10 (trade_good = the county's highest-value surplus good); else `accounts`.
  Hold 6 months between changes.
- **Acute steward review**: bypassing the yearly slot and the worst-seat filter, a ruler reviews
  the STEWARD when his county is bankrupt, or corruption >= 50, or 3-month unrest >= 60. Gate:
  `0.3 + rationality/200`. Replace when the best candidate's stewardship beats the steward's by
  >= 2 (not 4), via `council_engine.appoint`. Counts toward COUNCIL_SWAPS_PER_MONTH (raise to 6).
- **NPC audit**: a rational (>= 10) or `just` ruler whose county's corruption >= 40 or whose coin
  render fell >= 20% year on year audits once a year (the chancellor, or the ruler himself, as
  auditor; `finance_audit.audit_odds`). A dishonest steward caught is DISMISSED
  (`council_engine.dismiss_officer`) and the county's graft takes the -15 audit oversight; an
  honest steward is cleared. No CaseNode (player-only flows untouched).

### M5 — trade pays its way
- **Export dues**: when a merchant train/cog takes goods from an origin county store, the origin
  county's title gets `value_at_origin // DUES_DIVISOR` via the existing `state["train_dues"]`
  queue (credited monthly like arrival dues; trade focus +10% applies).
- **Production dues**: `ind:<kind>` industry output (not mill/mine — they already add render)
  pays `PRODUCTION_DUES_PCT` (0.05) of its value at the county price into the same queue, weekly.
- Merchant margins stay minted (they stand for the folk's coin); the sim measures them.

### M6 — poverty politics: pressure and risings (NPC-held titles)
- Monthly per NPC-held title, `pressure` 0..100 (finance_state `state["pressure"][tid]`, carry + log):
  + 3-month unrest/2, + 20 bankrupt, + 10 indebted, + corruption/4, + 10 per famine month in the
  last 6 (cap 20), + 10 if the ruler's vassals average OPINION_OF him < -20; - renown/2, - ruler's
  dread (avg FEAR_OF from his vassals)/4. Decays 10%/month toward that target.
- **A rising** needs a CONTENDER: a living soul with an unexpired CLAIM_ON that title who is not
  its holder (succession / fabricated / de_jure claims all count). When pressure >= 60 for 3
  months: once a year, keyed roll `p = clamp(0.15 + (pressure - 60)/80 - dread/200, 0.05, 0.6)`.
  Success: `titles.transfer(conn, tid, contender, "deposed", day)`; the deposed holder and the
  contender become rivals (both ways); the debt stays with the title; pressure resets to 30.
  Failure: the contender's claim is deleted (crushed), unrest -10, the ruler's dread +10 over his
  vassals (FEAR_OF bump). Event + tiding lines only (no new deed kind in v1).
- **Claims from poverty**: when pressure >= 50 and no contender exists, the ruler's nearest living
  passed-over kinsman (line of succession [1]) gains a `succession` CLAIM_ON (10 years) — "men
  remember who else had a right".
- Player-held titles are untouched in v1 (no rising against the player; the user wants the NPC
  macro game first). Logged in OPEN_ITEMS.

## Out of scope (logged)
NPC carts/cogs; NPC loans from named creditor souls; civil war in the war engine; a player-facing
UI for graft/pressure (only FACTS later); deed kinds for risings.

## Build (one worktree `econ-leftovers`; split by file ownership)
- **B1** (finance_engine `_run_month` tribute/table/debt paths, finance_model knobs,
  ruler_ai.solvency, new `db/npc_debt.py`): M1.1, M1.2 bill side, M2.
- **B2** (new `db/graft.py`, finance_roads/finance_sweep drain seam, tolls, cogs._evades_customs,
  the barn take): M3.
- **B3** (merchant_travel spawn, cogs take paths, econ_step production dues): M5.
- **B4** after B1 (ruler_ai.month/council_swaps/after_commit, finance_audit NPC path): M4 + M1.2
  choice + M1.3.
- **B5** after B1 (new `db/risings.py`, hook in finance month after-commit): M6.
Each builder adds one probe for its module and runs only its own probe(s) plus the existing probes
of the modules it touched. Then the balance sim re-runs (base + variants) and constants are tuned
from the numbers.

---

## v2 — BINDING decisions after the Argon plan review (RV, 2026-10-24; review in logs/balance/review_out.json)
These OVERRIDE anything above that disagrees. Verified names: finance_policy TABLE_BOARD_MULT
{lean .7, customary 1, lordly 1.5} / TABLE_LIGHT_MULT {.6,1,1.5} / TABLE_RENOWN / TABLE_OPINION
(:61-64); merchant_travel DUES_DIVISOR = 10 (:43); cogs DUES_DIVISOR = 12 (:26);
war_engine._tops_at_war (:656); death_engine.refresh_heirs (:326), is_secret_lover_child (:382),
line_of_succession(conn, holder_cid, law) (:268); lieges.realm_top_title (:222);
life_deeds.title_transfer (:808). There is NO titles.line_of_succession.

1. **A ruler's purse is pooled (RV M1-A).** For an NPC holder of several titles, each month after
   the renders the net coin of his subordinate held titles is swept into his TOP title; tribute
   between two titles of the SAME holder is not charged; M1.1's upward tribute is
   `TRIBUTE_UP_PCT` x the top title's net positive INTAKE this month (own demesne coin + tribute
   received + dues), recorded in a `tribute_up_of[tid]` dict; solvency/debt (M2) is judged per
   ruler on the top title after the sweep. Player titles keep their own path (no sweep).
2. **Household by means (RV M1-B).** Reuse TABLE_BOARD_MULT on wages and TABLE_LIGHT_MULT on
   lighting (no new 0.65/1.4). An NPC COUNT's base wage quota is also scaled by settlement weight
   `min(1.0, max(0.45, (200 + 160*villages + 450*towns + 900*cities) / 720.0))` of his capital
   county (a 1-village count keeps a small hall). Lordly adds TABLE_RENOWN to `state["renown"][top]`.
3. **Receivership, not a death spiral (RV M2-A).** Interest accrues only while `indebted`; while
   `bankrupt` interest is frozen, the gage (half the coin render) repays principal, household
   spending is capped to the income left (no new shortfall is added), and debt is capped at
   `BANKRUPT_DEBT_CAP_MONTHS` = 12 months of customary household. Exits: debt < 2 months of income
   -> indebted; 0 -> solvent; after 24 months in receivership, or when a rising deposes the ruler,
   half the debt is discharged ("the creditors settle").
4. **Desertion as a counter; no works decay (RV M2-B).** `npc_debt[tid]["deserted"]` +1/month while
   bankrupt (cap 3), -1/month while solvent, cutting the wage bill by deserted x 30d. NO works decay
   in v1 (dropped).
5. **The steward is real (RV M3-A) = M0.** Plus an in-memory NPC audit path in finance_audit (no
   player-only _held / letters / post_engine).
6. **Graft seams (RV M3-B).** `finance_policy.combined_drain(unrest_m, banditry_m, graft_m=1.0)` =
   `max(DRAIN_FLOOR, um*bm*gm)` — graft lives UNDER the existing 0.5 floor. graft.week_step runs in
   finance_sweep.weekly's per-title loop BEFORE finance_roads, mutating `ctx["county_blobs"][county]`
   in place (finance_roads persists the blob; if graft's change must persist on its own, it writes
   the SAME dict), stamp `corruption_wk`. Audits and graft are keyed by COUNT title id; an NPC ruler
   audits his most corrupt held county.
7. **NPC focus (RV M4-A).** NPCs choose only `accounts` or `stores`: `stores` when the seat barn is
   thin/bare or a held county was in dearth/famine in 2 of the last 6 months; hold 6 months. NPCs
   never take `trade` (no carts; `_week_focus_trade` sponsors against the global MAX_TRAINS = 6).
8. **Audits/dismissals after commit (RV M4-B).** NPC audits, dismissals and replacements run in
   ruler_ai's after-commit step with `day=d_ord` passed explicitly; a steward dismissed for theft is
   recorded in `state["disgraced_stewards"][ruler]` and excluded from candidates; a vacant steward
   seat is filled by the best candidate (council_engine's own minting if none, keyed by day so the
   fired man is not re-minted); acute reviews have a 3-month per-ruler cooldown
   (`state["council_review_last"][ruler]`).
9. **Export dues (RV M5-A).** Charged at BOTH merchant_travel spawn sites (~1013 and ~1057) and in
   `cogs._spawn_merchant_cogs` (~1768; pass the finance state in), NOT on outland cogs (they already
   pay customs on exports at ~686-698) and NOT on a lord's own cart/cog. Rate = the module's own
   DUES_DIVISOR. Export dues are SUBTRACTED from the merchant's candidate margin and arrival margin
   (no extra minting). For NPC titles, take_dues is credited in the month's step 1 (before
   ruler_ai.month) so dues count toward the AI's budget; the player path is unchanged.
10. **Production dues (RV M5-B).** Computed once per county per week at the END of
    econ_step.week_step from the week's total output value of every non-mill/non-mine industry
    (world-gen and lord-built alike — every workshop pays the market toll) at the county price x
    `PROD_DUES_PCT` (0.08), accumulated in `econ_state["prod_dues"][cid]` (no finance_state inside
    econ_step); credited to the county's title at the month's step 1 and zeroed.
11. **Risings per ruler (RV M6-A).** Pressure and risings are per NPC ruler on his top title, using
    the MAX unrest over his held counties. Contenders: unexpired CLAIM_ON on any of his titles, or
    (claims from poverty) `death_engine.line_of_succession(conn, holder, law)` filtered to: alive,
    adult (`db/ages.py`), not Player, not a secret lover's child, not PRISONER_OF anyone, not
    gaoled/outlawed, holding no title of higher tier than the target, inside the target's realm.
12. **What a rising does (RV M6-B).** Skip any ruler whose realm top is at war
    (`war_engine._tops_at_war(war_engine.active_wars(conn))`). A successful rising transfers ALL of
    the deposed ruler's titles to the contender (lowest tier first) via `titles.transfer(conn, tid,
    winner, "deposed", day)`, then for each: `death_engine.refresh_heirs(conn, tid)`,
    `life_deeds.title_transfer(conn, desc)`, and remove GOVERNS edges on them. If the deposed was the
    player's direct liege or direct vassal, also send a letter (`post_engine.create_letter`) so the
    news cannot be evicted from the 6-slot tidings. Runs after commit, never inside the batch.
13. **Replay (RV BUILD-A).** Every new monthly/weekly step is stamp-guarded and h01-keyed; every
    after-commit action takes the simulated `day_ord` explicitly; `probe_finances` section G
    (daily == jump, byte-identical) must stay green — extend `_fin_snapshot`/`_fin_restore` to
    HOLDS_TITLE / HEIR_TO / CLAIM_ON / minted officers if a builder's step writes them.
14. **Margin cap (measured, 10-24 base run, months 1-5).** Merchant cog margins minted 1,268,466d in
    97 voyages (max 45,000d in one) and the world's coin grew 62% in 5 months. The minted arrival
    margin is capped at `MARGIN_CAP_PCT` (0.25) x the cargo's value at the origin price (overland
    trains and merchant cogs; outland cogs keep their 0.15). Follow-on (not v1): merchants as the
    NPC lenders (the minted wealth flows back to lords as loans, defaults burn it).

### M7 — the realm knows itself (user question 10-24: "if the player visits another ruler halfway
through, will they and the council be aware of what's going on in their realm?")
Today: `econ_facts.county_lines` gives every resident the county's food/market/edicts (any county);
`finance_facts.chest_facts` and `econ_facts.stores_lines` serve ONLY the player's household. No NPC
ruler or officer has a fact about his own realm's debt, receivership, table, graft, desertions,
riots, pressure or risings — the model would improvise and contradict the sim. Build FACTS lines
(facts, never sample speech; varied per subject so no word parrots) with knowledge tiers: the ruler
(debt status, receivership, table, a steward he sacked, a rising he crushed/faced); his steward (the
books' standing — a dishonest steward never reveals his own skim); his marshal (deserters, unpaid
men); chaplain/almoner (hunger, unrest); the folk (harsh tax, thieving reeves/bailiffs at high
graft, a riot, a rising or a deposition); the player's household hears a liege's or neighbour's
bankruptcy/deposition only as realm news it could have heard. Opus writes it (prompt law); A/B
against the live model if llama-server can be brought up, else it goes on the hand-test list.
