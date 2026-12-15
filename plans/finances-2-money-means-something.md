# Finances II — Money Means Something — DRAFT PLAN v3

**Status: BUILT on the branch `worktree-finances-2`, 2026-10-12 (approved and built the
same day); NOT merged to `worldtick-clock` — the user keeps it on the branch to revert
easily.** Base 629bc31, `worldtick-clock` a5f3e12 merged in afterwards. What was left undone
is in `docs/OPEN_ITEMS.md` under "Finances II". The design below is as approved; where the
code differs it says so there. Investigation: nine Gemini reads (money
model, Coffers UI, council/steward, places & buildings, military; then roads/journeys/bandits,
goods & prices, crimes & the clock's pace, the deeds system), one Gemini genre survey, one Gemini
adversarial review of v2 (folded in; three points rejected with reasons) and one seam fact-check.
v3 adds what the user asked for on 10-12 afternoon: **a gameplay loop, pacing (×4), commodities
and merchants on the map, banditry as a drain, loan default as a crime, the steward's skim as a
deed, the interaction model, and a note for a future "supports" epic.** A second Gemini
adversarial review (of v3: 6 blockers, 6 major, 5 minor) is folded in — every point accepted
(the loop's day-one beat and the post as the keep-bound lord's road; the ×4 relics; trains
restructured; the skim recorded after the commit with the snapshot invalidated; the banditry
anchor and the combined drain floor; `Repay` at the creditor; `motion_spec`; the queued elbow
beat; settings-in-the-book / acts-as-chips; the gaged county's geld; the Warden fallback).

## What the user asked for (2026-10-12)

1. Revamp finances; **the Coffers screen expanded to an Economy screen**.
2. **Money must mean something, with visible effects.**
3. **County nodes that can be invested in and upgraded**; existing buildings with upgrade
   potential (financing now; the building of them is a later epic — design what a built one is).
4. **Loans. Taxes.** Defaulting on a loan joins the **crime** list.
5. **Council decisions with real fiscal impact — via chips.**
6. **The military-vs-economy tension** (placeholder the military concept).
7. **Adjustable settings via the Steward.**
8. **Commodities**; travelling merchants on the world map; POIs, the king's road, the pass;
   **bandits** as a danger to travellers *and a thief of the county's wealth*.
9. **Corruption — a steward who skims**, the coin landing in his purse; skimming is a **deed**;
   a future epic for **supports** (the opposite of witnesses: those who gain from a deed and
   press against its trial; a supported steward makes an audit hard or crooked).
10. **A gameplay loop**, built on what is already there; **pacing in mind** — the game is slow,
    anything that takes years will never be seen.
11. Orchestration: Gemini as much as possible; Sonnet/Opus for the hard and important parts.

## Time, measured (this decides the shape of everything below)

The clock moves only through player actions (`world_clock.py`: 5 m/min walking, 1–4 min a
dialogue turn, 2 min an act, the morning jump at `/api/end_scene`, `/api/tick` waits up to a
day, a travel day ≈ 14 clock hours in 5–12 real minutes):

| | keep play (talking) | road play | wait / sleep through |
|---|---|---|---|
| 1 game day | ~3 real hours | ~5–12 real min | ~1–3 s |
| 1 game week | ~20 real hours | ~1–1.5 real hours | ~20 s |
| 1 game month | ~75–105 real hours | ~4–6 real hours | ~1–2 min |

**The user's rule (10-12 evening):** the player will have the choice — play each day out, or
skip forward months (a future loading-screen mode where NPCs pick goals for the span and roll
for them). So years ARE reachable; what the design must do is (a) **run ×4 faster than life**
("things should happen quicker than real life… maybe by a factor of 4"): a work that took a
season in life takes a month here, walls that took a year take a quarter, a loan's year is one
quarter; (b) give **every mechanic a day-or-week face** (a word, a tiding, a chip) *and* a month
face (a ledger line), so the day-player sees it move and the skipper reads it in the account;
(c) make every weekly and monthly step **replay-safe under a long catch-up** (`CATCHUP_MAX_DAYS`
exists; the LedgerNode gate exists; nothing may read "now" inside a sweep); (d) leave the
**skip-mode hook**: the officers' standing asks and the steward's `works_auto` pick are already
"what the NPC wants to achieve in that span" — `finance_state.officer_goals[tid]` is where the
future skip screen will read them, and this epic writes them. Waiting is cheap, so waiting must
be eventful: tidings accrue and are read on waking.

## The gameplay loop

The lord runs one cycle, at whatever pace he plays:

1. **See it** — the Economy book (what the steward *reports*), the steward's letter on the 1st,
   the steward at the lord's elbow on a due day, the marshal's word on the roads, tidings from the
   road ("the Gardsea train was taken on the pass"), market talk, the Deeds journal.
2. **Decide it, by chip** — at the council (fiscal motions), at the steward (envelopes, an
   audit), at the marshal (patrol, escort), at a creditor (a loan), at a Market Warden (sponsor
   a train, a charter), on the map (ride with cargo, hunt the road).
3. **Do it in the world** — ride to the city to see the Warden; escort a train yourself; walk
   the mill works (the building epic will dress it); sit the moot that dooms the defaulter.
4. **Feel it, weekly and monthly** — a render line moves; banditry falls or climbs; a train
   arrives or is lost; a counter fills with a wanted good; unrest; officers' opinions; a deed
   surfaces.
5. **Be pressed again** — the geld, a loan's quarter day, winter lighting, a thin harvest year,
   a muster, a steward who skims, a marshal who wants spears — the squeeze that forces the next
   decision.

**Three guards so it is a loop and not a list** (v3 review): (a) **Day one**: the steward's
first word is an *opening of the books* — an approach beat on the first morning (the page's
morning-greeting pattern) that reads the inherited account aloud and asks one thing (the table
envelope, or what to do about the work the old lord left half-built — new worlds seed one
stalled work in the home county), so something fiscal reaches the player in the first half
hour, not behind the G key. (b) **The keep-bound lord has the post**: every creditor and the
Warden can be reached **by letter** (`Ask the abbey for a loan`, `Ask the Warden to send a
train`, `Repay` by a courier with coin — the post engine and couriers exist), with the answer
coming back as a letter in days; nothing needs a city visit, a visit merely makes it a talk.
(c) **The travelling lord has the seal**: a queued proposal can be sent *under seal* to the
steward (a letter) — a decree without a sitting, with the council's objection landing as
opinion when he is next at the board; the acute matters wait for him, but the steward's letter
and the elbow beat on return say what waited.

Four lords the loop supports without any of them being "the" way: the **merchant lord**
(trains, a charter, tolls, a sponsored caravan's margin), the **warlord** (retinue, patrols,
walls, spoils, scutage taken), the **careful steward** (light tax, alms, works, a clean audit),
the **gambler** (loans, tallage, the pass toll raised). Each has a visible daily surface and a
monthly bill.

## What exists (verified; file:line as of 629bc31)

**Money.** INT64 pence in `Character.gold` / `TitleNode.gold`; £sd display only. One monthly
account on the 1st (`finance_engine._run_month` `:458-635`, one transaction, LedgerNode-gated
`:469-472`, **one LedgerNode per account with lines** `:44-48`, durable facts only `:14-20`).
Income `_render_month` `:376-397`: `(400 + 160·villages + 480/1440·settlements) × wealth_mult ×
harvest(0.70–1.25 by h01) × TAX_MULT × steward(0.85 + 0.015·stw)`, 60% coin / 40% larder,
credited to the **county** title; wages (static `ROLE_CATALOG` quota, a Count's 2
`household_knight` at 30d), lighting, grain charged to the **highest** title. Treasury floors at
0, `arrears` counts. `finance_state` keys default at load (`:93-104`). The valve
`treasury_move` `:1065-1147` (25% soft cap, steward −10). Geld `:704-941`. Tax `set_tax`
`:1045-1059` with next-month hysteresis (`:474-480`, keep the comment). **Unrest does nothing.**
`purse.py` is the single-deed coin door and **must never run inside a batch** (`:20-22`).
**Debt**: `OWES_DEBT(FROM Character TO Character, amount, principal, monthly_rate,
day_incurred, day_due, purpose, paid, status)` `justice_engine.py:64-65`, serviced monthly by
`_service_debts` `:2290-2321` (siphons `min(gold, amount)` from the debtor's purse). A title or
abbey **cannot** be a creditor or victim (`_add_gold` matches Characters only).

**Places.** `LocationNode` by `type`; Structures via `CONTAINS`; **no level/condition field**.
`County.blob.wealth_mult` (read by finance) vs `blob.wealth` (topographic — never confuse,
`poi_generator.py:4020-4029`); `has_river / has_sea / has_mountain` on the county
(`:2681-2687`), `has_forest / has_plains / on_hills / site` on settlements
(`settlement_setting.py:729-749`); Mine `blob.ore` + `richness` 0.1–0.5 (**unread**,
`:3300-3322`); biome Structures (Watermill, Quarry, Salt Pans, Fishing Shack, Logging Camp…)
produce nothing. `_bulk_world` counts settlements by `s.type` only (`finance_engine.py:354-365`).

**Goods.** 42 goods in 7 classes (`trade_catalog.py:24-78`); price = base × `local_factor`
(`0.90 + 0.25·h01(px|county|cls|quarter)`, wealth-biased, clamped 0.75–1.35, `:239-249`);
`SELL_RATE 0.6`. Every counter of a kind stocks the **same table everywhere**; **no origin, no
scarcity, no cargo**; tills on `Structure.blob.shop.till` restock weekly on read
(`trade_engine.py:127-147`) and never reach a treasury. Items are one `ItemNode` each with
`blob.good_key` and `prov` (`bought/found/battlefield/taken/public`); the satchel is unbounded.

**Roads.** `HAS_ROAD` edges with `travel_cost` 1 (king's road) / 2 (local), passes, bridges and
marches as toll Structures (`tolls.py:17-56`), fords; routing fastest / safest / thrifty
(`travel_routing.py:486-536`). Journeys are JSON rows in `GameState.journeys` (kinds `party`,
`npc_visit/return`, `post_run/return`, `npc_war_host`; `itinerary` legs with `banditry`,
`stop`, `state riding/at_stop/event`, `stash_rooms`). **No journey carries goods or coin.**
Road events `travel_events.py`: one roll a day-leg, `P = 18 + road_mod …`, weights `bandits 22
(× (0.3 + banditry/40)), trader 20, weather 24, lame_horse 12, omen 22`; the **bandit ambush
exists** (pay / stand / ride; a named outlaw from `justice_engine.pick_outlaw`; lost fights cut
25% provisions); the **trader on the road exists** (buy provisions / news). **County banditry**
0–100 is seeded once at world-gen: `round(30·wealth_mult + 0.6·corruption − military/12)`
(`population_engine.py:4534-4541`) — a `corruption` term already exists — and never moves.
The Bandit Hideout is built and **unpeopled** (Outings epic). The map draws many movers
(`OverworldTier.ts:345-423`) under rider fog (`rider_fog.py`: neighbouring counties, named if
`KNOWS_NAME`). Noble journeys spawn ≤ 2/day, ≤ 6 live (`noble_travel.py:29-30`).

**Crimes & courts.** `justice_model.CRIMES` (`class, bot, wite, oaths, severity, word`);
**`embezzlement` already exists** (`justice_model.py:66-72`, "the steward's skim", bot 120,
wite 240, oaths 3, sev 4, word "false stewardship") and so does `deeds.KINDS["embezzlement"]`.
A new crime needs 8 touch points (`justice_model`, `deeds.KINDS/law_of/render_*`,
`dooms_for`, `_doom_guilty`, `moot_prompts.DOOM_WORDS`, `drama_actions`). An NPC can press the
**player**: `court_for` routes a lord to the **shire** moot, `shire_session.on_pressed` sends a
sealed summons and the steward's warning; absent lords are outlawed, never gaoled (C0 guard).
Outlawry strips an NPC's coin (2/3 to the county lord); **no distraint of goods exists**.

**Deeds.** `Deed` node + `INVOLVED_IN {role}` (actor/partner/victim…) + `KNOWS_DEED {via:
did/saw/saw_unknown/told/confessed/moot/letter/evidence}`; ONE door `deeds.record(...)`
(`deeds.py:327-412`); secrecy is computed (`is_secret` `:847`); a witness rolls `press / tell /
confront / leverage / silent` (`witness_choice` `:1376-1428`, dampened by fondness ≥ 40);
`tell` reaches the lord as a FACTS line through the word door and lands in the Journal's
"Witnessed or told" and arms the **Accuse** chip; `press` mints a case. **Off-screen NPC deeds
are already recorded without a scene** (`off_screen_engine._do_theft/_do_affair/_do_kill`).
No accomplice/beneficiary/faction concept exists; `STAKE` (`:1200`) is the seam.

**Council.** One standing matter a sitting (`council_session.py:1354-1358`, minted from
`opening_hook.live_issue(blob)` — a function over `blob.issue`, never re-read once minted);
chair → motion → polled division (voters already vote by office) → `/api/council/decree`
`{carry, overrule}` writes **strings only** (`parley_session.py:1094-1133`). **Nothing
mechanical follows.** Chips need five client touch points (`CouncilAct`, `councilGates`,
`councilToken`, `DialoguePanel.runCouncilChip`, `councilVerbs`); `MAX_CHIPS = 3`.

**Military.** Abstract banners on `TitleNode.military_strength`; upkeep ≈ 0.7d/banner/week;
scutage banners × 12d; knight ransom £10; siege provisions £4. Seams: `_quality_pts` → `edge`
(`war_engine.py:2018`), `_siege_pass` `garrison`/`sg["supply"]` (`:2491-2504`),
`_resolve_assault` `walls` (`:2578`). **No garrison, walls or drill persist.**

**UI.** `LedgerPanel.ts` (G, 620px `ModalFrame`; law `:8-10` "nothing in it ever demands
action" — it already carries draw/deposit/tax/geld buttons, so the law forbids *prompting*, not
acting). `GET /api/finance/ledger` → `ledger_view` (`:1173-1236`). Journal sheet tabs
(`HUDBar.ts:1932-1983`) and `BookShell` are the house multi-tab frames.

## Genre lessons taken (and refused)

Take: split accounts (the valve, guarded by the steward); **no frictionless tax slider** (ours
binds next month — the harsh rate becomes a council act); **loans with a gage and a court**
(CK2's cascade, EU4's bankruptcy teeth, scaled; Yes Your Grace's political loans); **policy
envelopes, not approvals** (Bannerlord's wage cap, CK3's steward directives); **officers who
defend a budget**; **wealth visible in the hall and on the road** (Yes Your Grace, Manor Lords'
carts); **the squeeze through people** — the steward at your elbow, unpaid men, a creditor's
summons. Refuse: snowballing income, instant construction, abstract bank credit, a black-box
automate button, daily graph churn, anything that takes years.

## Design

### D0. Doctrine (binds every phase)

- **One store.** Per-title facts in `finance_state`; per-county facts in `County.blob`
  (`works`, `banditry`, `produce` is derived, never stored); **loans in `OWES_DEBT`** (its
  columns already fit: `purpose = 'loan:<kind>'`); deeds in the deed store; cargo on the journey
  row. No new node tables, no schema change, no WORLD_REVISION — readers fill defaults.
- **The week is the working beat; the month settles.** A weekly finance step inside
  `finance_engine.daily_pass` (day_ord % 7 == the war engine's `REPLENISH_WEEKDAY`, so one
  weekly sweep) advances works, caravans' fates are read, banditry drifts, the steward's
  weekly word is composed — small blob writes, no LedgerNode. The monthly `_run_month` settles
  coin as **lines in the one LedgerNode**, in the one transaction, by a fixed **waterfall**:
  tribute → debt service → household wages & board → retinue → works → drill → repairs →
  alms; the first short step takes what is left, the rest get their consequence; floor at 0.
  **Nothing in either sweep calls `purse.pay`, `deeds.record`, `mint_case` or
  `create_letter`** — side effects are **flags** the owning daily pass consumes next day
  (`unrest_crime`, `skim_deed`, `default_press`, `tidings`).
- **Hysteresis**: every knob is charged for the month in force and `*_next` is promoted after
  the charge (the tax ordering); a day-30 flip buys nothing.
- **Deeds move money; prose never does.** A steward's objection is a backend enum passed to
  his prompt as context.
- **The book is the steward's account, and the lord may act on it.** It shows what the
  steward *reports*; it never prompts; asks arrive as letters, the elbow beat, FACTS lines,
  council matters, tidings.
- **Determinism**: sweeps read frozen records (loan terms frozen at the offer; the steward and
  marshal **snapshot** cids are the only souls nudged; no live positions, no live opinion).

### D1. Works — nodes that can be invested in (weeks, not months)

A work is a county project: half its cost at the start, half at completion, a duration in
**weeks**, optional corvée, and on completion a durable improvement the render reads. First cut
(five; they exercise every seam):

| key | needs | cost | weeks | corvée | built effect |
|---|---|---|---|---|---|
| `mill` | river or a mill Structure | 1920d (£8) | 4 | yes | `+0.25 × villages × 160` on base |
| `market_charter` | a Town; the king's licence (a letter; crown opinion ≥ 0) | 3600d (£15) | 2 | no | `+240` base; the Town's market becomes a **wanting** market (D5) |
| `mine_works` | a Mine | 2400d (£10) | 6 | yes | `+600 × richness` base; the county **produces ore** (D5) |
| `walls` | the fort | 4800d (£20) | 12 | yes | `military.walls += 1` (D6) |
| `barracks` | the fort | 2400d (£10) | 4 | no | retinue cap +4 (D6) |

Rules. One active work per county; **the county title pays**, the ruler's highest title tops it
up if short (ledger lines on both). Progress is weekly; a week with the completion half unpaid
**stalls** (three stalled weeks abandons and forfeits the first half — so start-and-abandon
costs). **Corvée** docks the county's in-kind (larder) render 25% in any month a corvée work was
active (un-gameable, review). **Upkeep** 0.25% of cost a month under customary repairs; under
deferred repairs `condition` falls, below 40 the effect halves, at 0 it is lost; full
repairs mend +5/month at 0.5%. **×4 (review)**: under deferred repairs `condition` falls
**15/month** (not 5), so neglect bites in a quarter, not two years. State: `County.blob.works = {active: {key, paid_half, weeks_done,
stalled, started_day}, built: {key: {condition, day_done}}}`. **Payback** at these numbers lands
in the next 1–2 accounts as a visible line and clears in ~6–12 months of game time — fine on
the road, and in keep play the *reward is the line*, next month. The building epic inherits
`weeks_done`, `condition`, and the Structure to dress.

### D2. Loans — credit with a gage, and a court for the defaulter

Loans are **`OWES_DEBT` edges from the lord to a real soul** (one store; the Debts tab shows
them beside wergild debts): `purpose = 'loan:abbey|burgess|neighbour'`, `principal`, `amount`
(owed), `monthly_rate`, `day_due` (the **next quarter day at least two months out** — a year in
life is a quarter here, the ×4 rule), `status`. `_service_debts` skips `loan:*`;
`finance_loans.month_step` services them in the waterfall (interest accrues monthly; a third of
the principal falls due each month from the first account after taking; partial repayment any
time; the quarter day is the hard date for the balance).
The **gage** lives in `finance_state.gage[loan_id] = county_id`.

| creditor | who (fact-checked) | ceiling | terms | on a missed quarter |
|---|---|---|---|---|
| **the abbey** | the Abbot (`OCCUPATIONS["Monastery"]`; minted if the house has none) | 3 months' coin render | no interest; a 10% *gift* at clearance | the gaged county's coin render goes to the abbey until cleared; the chaplain's letter; piety −1/month |
| **a burgess** | the **Market Warden** of the nearest City | 2 months' render | `monthly_rate` 1.5% (×4 of ~5%/yr) | a month's grace and a letter; then **he presses** (`default_press` flag → `deeds.record('debt_default')` → `deeds.press`) — the lord is summoned to the **shire moot** (exists); the doom enforces the gage + wite; no further credit |
| **a neighbour lord** | a liege or neighbour with opinion ≥ 20 **at the ask** (frozen) | 4 months' render | no interest; **a favour owed** (`finance_state.favours`: his next muster must be answered `answer_call` / `send_banners`); gaged | opinion −40; the gage; a `debt` casus (placeholder in `war_catalog`) |

**`debt_default` is a new crime** (`justice_model`: class `theft`, bot = 0 (the sum is the
debt), wite 240, oaths 3, severity 4, word "breach of pledge"; the eight touch points). Taking a
loan is a chip in talk with the creditor (`Ask for a loan` → offer by means and frozen opinion →
`Accept`) or a council motion, **or by letter** (the keep-bound lord's road: a letter to the
Abbot or the Warden, answered by post in days). Repay from the Debts tab, **by the `Repay` chip
at the creditor**, or by a courier carrying coin (`POST /api/finance/loan/repay`, via
`purse.transfer`, outside any sweep). A dead creditor's loans pass to the office successor
(`death_engine.kill` hook). **The Market Warden is minted** through `insert_placeholder_char`
if the nearest City's market has none (review: the probe world may lack one). **A gaged county
is exempt from the geld assessment while gaged** (review: its render is not the lord's). The
player's death is game-over, so no heir path.

### D3. The steward: envelopes, the audit, and the skim

**Envelopes** — `finance_state.policy[tid] = {table, repairs, alms, wage_cap, works_auto}`,
`policy_next` promoted after the charge:

| envelope | values | cost | effect |
|---|---|---|---|
| **table** | lean / customary / lordly | board ×0.7 / 1 / 1.5; lighting ×0.6 / 1 / 1.5 | steward- and marshal-snapshot opinion ∓1/month; `renown[tid]` ±1; FACTS "the ale is thin" / "spiced wine on the board" |
| **repairs** | deferred / customary / full | 0 / 0.25% / 0.5% of built works | decay / hold / mend |
| **alms** | none / customary / open | 0 / 1% / 3% of coin render | unrest −0/−1/−2; piety +0/+1/+2 via `grant_piety` — separate from the chapel alms rail |
| **wage_cap** | pence/month | retinue beyond it paid off at the strike | the marshal objects |
| **works_auto** | off / repairs only / the steward's pick | — | starts the next work when the treasury holds ≥ 3 months' expenses **plus the full cost**; his letter says so |

**Settings live in the book; acts are chips** (review: eleven policy chips would break the
three-chip drawer). Envelopes are set from the Household tab (`POST /api/finance/policy`) in
the lord's own hand; the steward *reacts* — the backend returns `objection ∈ {none, grumbles,
refuses_until_council}` and his next line carries it. The chips at the steward are acts:
`Show me the rolls` (opens the Household tab in-parley — the book is the record), `Put it to
the council`, `Pay it`. Light/customary tax are his; **harsh and tallage need the council**
(D7).

**The skim** (user, 10-12). Each steward snapshot carries `honest: bool` rolled once by keyed
die from his traits (`stewardship_of` already reads traits at `finance_engine.py:218-256`;
grasping/deceitful lean dishonest, diligent/pious lean honest) — stored in the snapshot so the
sweep never reads live traits. **The snapshot is re-taken whenever the fort's steward changes**
(the monthly refresh compares the seated steward's cid — a durable role, not a position — and
`council_engine`'s appoint/dismiss door invalidates it; review: today `if snap: return snap`
caches forever). A dishonest steward skims **10–20% of the coin render** every month (review:
3–8% vanished under the ±25% harvest swing): in the batch, `t.gold −= skim`, `steward.gold +=
skim` (plain statements — allowed), and the month's ledger line shows the **reported** render
(true − skim): *the book is his account.* **Immediately after `_atomic` commits** (same call,
no next-day lag — review), the deed is recorded through the ONE door with a deterministic id
so a replay cannot double it — `deeds.record("embezzlement", steward, victim_id=lord,
ref_id=f"treasury_{tid}", facts=[f"pence:{skim}"], origin="overnight",
deed_id=f"deed_embezzlement_{steward}_{month}", witnesses=…)` — with witnesses rolled from the
counting-room souls (clerk, chamberlain) by keyed die; `witness_choice` then does what it
already does (tell → a FACTS line and the Journal; press → a case; silent). No new deed kind:
`embezzlement` is already "false stewardship". The tell for an attentive lord is the gap
between the harvest talk, the forecast and the reported line — and the steward's purse, if he
is ever searched.

**The audit** — a chip at the chancellor (`Audit the accounts`) or at the steward himself
(`Show me the rolls`): costs 7 days (a `finance_state.audit = {by, due_day}`), and on the due
day the auditor's keyed roll (his stewardship vs the steward's, **dampened by his opinion of the
steward ≥ 40** — the existing fondness rule, and the hole the supports epic widens) either
`learn`s every skim deed of the last two quarters to the lord `via: 'evidence'` (a dedicated
query — `MATCH (s)-[:INVOLVED_IN {role:'actor'}]->(d:Deed {kind:'embezzlement'}) WHERE
d.minute >= $cutoff` — not `deeds_of`, which is `LIMIT 12` unfiltered; the Journal fills,
the Accuse chip arms, a council matter is minted) or reports clean. A found skim: the lord may
Accuse (court), bring it to the council (motion `dismiss_officer`), or let it lie; restitution
rides the existing drama thread. **Supports** is out of scope but shaped for: see the end.

### D4. Banditry — a thief of the county's wealth

`County.blob.banditry` becomes **live** (seeded value kept as the start). A **baseline** is
re-derived monthly from durable facts — the seed formula with today's values
(`30·wealth_mult + 0.6·corruption − military_strength/12 − 4·patrol − 5·walls`) — and the
weekly step moves the live value **5% of the way back toward the baseline** (review: an
unanchored walk) plus events: `+2` if unrest ≥ 50, `+1` per train robbed in the county that
week (**capped +2/week**), `−5` for an ambush won on its roads (exists) or an outlaw hanged,
clamped 0–100. It **drains**: coin render and tolls `× (1 − banditry/200)` (at 50 → −25%, a
ledger line "lost to the roads"), **with a combined floor: unrest and banditry together never
take more than half the render** (review: the death spiral); train robbery odds (D5); the
existing road event tilt.
The **marshal's standing ask** when ≥ 40; the **tidings** line each week it rises. The lord's
levers: `military.patrol` (retinue men assigned, their upkeep continues, each −2/week), walls,
the hunt (Outings epic hook: a `hunt_road` motion placeholder that costs a week of the retinue
and rolls a keyed clearance), hanging outlaws (exists), alms and light tax (through unrest).
The banditry fog-of-war (planned) stays planned; mechanics are truth-based.

### D5. Commodities and merchants — lean, on the map, in weeks

**Produce** (derived, never stored): a county produces by terrain — `grain` (plains /
farmsteads), `wool` (hills / shepherd), `fish` (sea or river), `timber` (forest), `salt`
(sea + salt pans), `ore` (a Mine with `mine_works` built). Six **bulk goods** join the catalogue
(`grain_sack 8d, wool_sack 24d, fish_barrel 18d, timber_load 6d (exists as timber), salt_sack
30d, ore_load 40d`), class `bulk`, stocked by no counter — they move only as **lots**. A
**wanting market** (every City; a chartered Town) wants the bulk goods its own county does not
produce; a wanted lot sells there at `× 1.4`, an unwanted one at `× 0.8`.

**Trains** (restructured after the v3 review). A journey `kind: "merchant_run"` from a
producing county's market to a wanting market, carrying `cargo: {good, lots, value_d}` on the
row. **Spawn**: the weekly step spawns **one** train per realm-week, choosing the producing
county by a **round-robin cursor** (`finance_state.train_cursor`) so no county starves, under
its own cap `MAX_TRAINS = 6` that is **not** counted against the noble-travel cap; the
destination is the nearest wanting market by the **county road-hop table** computed once at
boot (BFS over `HAS_ROAD` between settlement centres — a few ms), and **one** `get_route_between`
call at spawn gives the polyline (review: never per candidate). **Movement**: trains are
advanced by `daily_pass`, one leg a day, *not* by the client pulse — so a skipped season moves
them too. **Robbery**: per day-leg the real two-stage odds the bandit event uses, with no scene
— `P = 0.18 × (0.3 + banditry/40) × 0.22`-ish (~6% at banditry 50, ~12% at 100; a four-day
run at 50 is robbed about one time in five; escort halves it). Drawn on the map as **"a
merchant train"** under rider fog — `rider_fog` gains the kind (today it would say "a
traveller") and **strips `cargo` for strangers**, revealing it only when the owner is known.
**Arrived**: the lots go into the destination counter's `shop.stock` and the **weekly restock
preserves bulk keys** (decaying by a third a week — review: today restock replaces the dict),
so a wanted good is *visible on the shelf*; the **destination** market's Count earns the
**dues** line on his next account (`value_d × 0.10`; review: dues are the market's, not the
origin's), the Warden's till keeps the rest, and the toll houses on the way credit as today.
**Robbed**: the lot is lost, the county's banditry `+1`, a tiding to both lords ("the Blackmere
train was taken on the march"), the named outlaw (if any) gains the lot's value in his purse.

**The lord's levers** (chips, by consent of the Warden): **`Sponsor a train`** (pay the lot's
cost at the Warden's counter; on arrival the sale's margin comes to the purse — a 1–3 week
bet on the road); **`Escort it`** (assign retinue men: robbery odds halved, their upkeep
continues, they are away); **ride with it** (the player's own journey with a lot in the satchel
— a lot is one `ItemNode` with `blob.lot = {good, n}`, sold through a **dedicated `sell_lot`**
route at a market counter — `n × sell_price × want`, paid from the *market* till and capped
by it — never through `trade_engine.sell`, which prices one unit and deletes the node (review);
the trip planner's party gains "a cart"); **`Raise
the pass toll`** (a motion: per_head +1d on an owned toll; thrifty routing then avoids it —
exists — so trains thin: a real trade-off); a **charter** (D1) makes a Town a wanting market and
pulls trains to it. NPC lords' trains run on their own; the player's counties simply join the
same weekly roll.

**Why lean**: no supply/demand sim, no per-shop economy — six goods, one weekly roll, one
journey kind, one new blob key on the row, two new price multipliers. Everything else (map
beads, rider fog, tolls, the bandit numbers, counters, items, tidings) already exists.

### D6. The military placeholder — a budget line that bites

`finance_state.military[tid] = {retinue, drill, walls, patrol, escort}`:
- **retinue** — sworn men 0..cap (cap = the static `household_knight` quota, +4 with
  `barracks`), **replacing** the quota's knight wage in `_wage_quota` (no double billing); 30d
  and 15 larder person-days each a month; `_levy_for` pulls at most `retinue` knights;
  `_siege_pass` garrison += 25 × retinue. Arrears ≥ 1: FACTS "the sworn men sit sullen";
  arrears ≥ 2: one leaves a month.
- **patrol / escort** — men assigned out of the retinue (D4, D5); they still cost; they are not
  in the hall (a FACTS line) and not at a muster.
- **drill** — none / some (120d) / hard (360d) a month → `edge` +0 / +0.5 / +1.0.
- **walls** 0..3 — only by the work → `sg["supply"]` +15/level, `walls` +0.25/level.

The military epic replaces these numbers with bodies; this epic makes the marshal's demand for
coin real and gives banditry a counter.

### D7. Council: fiscal matters with teeth

Two doors, both structured; the one standing matter stays:
1. **The acute fiscal matter**: on a sitting day with fiscal pressure (geld pending, a loan's
   quarter within the month or missed, arrears ≥ 1, unrest ≥ 50, banditry ≥ 40, a stalled work,
   a found skim), `ensure_matter` mints the fiscal matter under its own id
   (`matter_fiscal_id(fort, month)`) carrying `detail.motion = {kind, args}`; else the county
   trouble as today.
2. **The lord's proposal**: the book queues ONE proposal per title (`finance_state.proposal`);
   one chip at the board, **`Put the proposal`**, moves it.

Motion kinds (fixed enum): `start_work | take_loan | repay_loan | set_tax | set_policy |
raise_retinue | patrol_road | hunt_road | sponsor_train | raise_toll | tallage | pay_geld |
dismiss_officer`. `parley_session._formal["motion_spec"]` holds the structured `{kind, args}`
**apart from** the chair's spoken question (the spec never passes through prose — review); the
chair's ≤ 25-word question text is mine. **Carried or decreed → `finance_engine.apply_decision(conn, tid, motion)`** — the
same door the book's routes use. Lost and not overruled → nothing. **People**: a decree against
the division costs −5 with the steward (fiscal kinds) or the marshal (`raise_retinue`,
`patrol_road`); two overrules of the marshal in a season → −10 and his line.
`finance_state.decisions[tid]` keeps the last 24.

### D8. Taxes, unrest with teeth, tallage

Tax keeps light / customary / harsh with the next-month bind; harsh by council. **Tallage**: a
one-off county levy (motion or decree), +1 month's coin render, +15 unrest, **once per county
per two quarters, unrest < 40** (×4); the county's `blob.issue` becomes the tallage for a
season. **Unrest**: ≥ 50 render ×0.9; ≥ 70 ×0.75 and the `unrest_crime` flag
(`justice_engine.daily_pass` mints one `theft` case — there is no poaching crime); ≥ 85
render ×0.5 **for a quarter** (×4) and a riot matter — all under the combined ×0.5 floor with
banditry (D4). Alms and light tax bring it down.

### D9. The Economy book

`EconomyPanel.ts` replaces `LedgerPanel.ts` (hotkey G, HUD tab, `ModalFrame` widened, the
`.ledger-panel` z-group). Left page: the **steward's account** — purse, treasury per title, next
month's **forecast** by the waterfall, due loans, the active work, this week's **tidings**.
Tabs: **Coffers** (accounts, draw/deposit, geld) · **Demesne** (per county: render terms,
harvest, unrest, **banditry**, produce, works, *Start a work* / *Queue for council*) ·
**Roads** (trains live and lost this month, tolls taken, *Sponsor* / *Escort* via the Warden
and marshal chips — the tab shows, the chips act) · **Household** (envelopes, wages, larder,
*Audit*) · **Debts** (`OWES_DEBT` loans + judgments, *Repay*) · **Arms** (retinue / patrol /
escort / drill / walls, the marshal's ask — a labelled placeholder) · **Council** (proposal queue,
decisions). Pence through `fmtLSD`; no charts. `GET /api/finance/economy` one payload;
`/api/finance/ledger` stays a facade for the HUD.

### D10. Visible effects, in words now

A **treasury band** (`empty / lean / sound / rich` by months of expenses covered) drives the
hall FACTS line, the steward's letter's tone, and one field the building epic reads to dress
the hall. **The steward at the elbow** (`idle_engine._stage_arrival` approach beat with
`detail.steward_ask`, through the `entry_event` pipeline that `lead_offer`/`valet` use) on the
day a loan's quarter falls, the geld lands, arrears begin, a train is lost: `Pay it` / `Put it
to the council` / `Not now`. **It queues**: `/api/room` carries one `entry_event` and the
approach lock is 240 s (review), so the ask waits in `finance_state.asks[tid]` until the slot is
free and otherwise rides as a FACTS line and the letter — it never clobbers a waiting beat.
**Tidings**: the weekly step writes `finance_state.tidings` (≤ 6
lines) and the word door carries the one that matters. **Unpaid men**, **creditors**, **the
summons** as FACTS and letters. On the road: the trader-met event can be *your* train.

### D11. The interaction model — where the player meets it, who decides, at what pace

The rule of thumb: **the book shows, chips decide, people carry the news, the server rolls the
world, the model voices it.** Nothing the player must act on is only in a panel; nothing the
model says changes a number.

| surface | what the player meets there | who decides | cadence |
|---|---|---|---|
| **The Economy book** (G) | the steward's account, forecast, tidings, works, roads, debts, arms, the council queue; *Start a work*, *Queue for council*, *Set policy*, *Repay*, *Draw/Deposit*, geld answers | **player** (buttons → one route each); the book never prompts | whenever opened |
| **The steward at the elbow** (approach beat with chips) | a due loan, the geld, arrears, a lost train, a found skim | **player chip** (`Pay it` / `Put it to the council` / `Not now`); the steward's **line is the model's**, his *objection* is a server enum | the day it happens |
| **Talking to officers** (chips in parley — **acts, never settings**; ≤ 2 shown by context under `MAX_CHIPS`) | steward: `Show me the rolls`, `Pay it`, `Put it to the council`; chancellor: `Audit the accounts`; marshal: `Patrol the road`, `Escort the train`, `Hunt the road` | **player chip** → route; the officer's reply is the **model's** with the server verdict as context | any talk |
| **Talking to a creditor / the Warden** | `Ask for a loan` → offer → `Accept`; `Repay`; `Sponsor a train`; `Escort it` | offer terms = **server** (means, frozen opinion); accept = **player**; words = **model** | any talk, on the road or at the city |
| **The post** (the keep-bound lord's road; the traveller's seal) | `Ask the abbey / the Warden by letter`; `Repay by courier`; a proposal sent *under seal* to the steward | **player** writes (fixed forms); answers = **server** letters | days, by courier |
| **The council** | the acute fiscal matter or `Put the proposal`; the seven ruling chips | motion text = fixed kind rendered by the chair; votes = **model** (as today, by office and interest); carried/decreed → **server** applies | Mon/Wed sittings |
| **The map** | merchant trains as beads under rider fog (hover: "a merchant train", click: cargo and owner if known); the trip planner's *with a cart* | spawn, route, robbery = **server rolls**; ride-with = **player** | weekly spawns; daily legs |
| **The road** (travel events) | the bandit ambush (exists), the trader met (may be your train), the toll bar | **player chips** on the event; odds = **server** | per day-leg |
| **Letters** | the steward's monthly account, the chaplain's and the Warden's demands, the shire summons, the king's licence | **server** writes them (fixed narration is allowed; only spoken lines are model-written) | monthly / on the day |
| **FACTS lines in any talk** | the hall's wealth band, unpaid men, thin ale, the county grumbling, a witness who has come forward | **server** composes the fact; the **model** voices it | every talk |
| **The Deeds journal / Accuse chip** | a skim told or found; the defaulter's case | witness choice = **server roll**; accuse = **player** | as it surfaces |
| **The moot** | the defaulter tried; the steward doomed | dooms = **player** (hall) / **server doomsmen** (shire) | moot days |

What is **pure server roll**, keyed and replay-safe: the harvest, the skim and its witnesses, the
audit result, robbery, banditry drift, loan offers, the steward's `works_auto` pick, the
officers' standing asks, tidings selection. What is **model-driven**: every spoken line, council
votes, the chair's reading of a motion kind. What is **player-driven**: every coin that leaves
on purpose, every policy, every work, every loan, every doom, every ride.

### Out of scope, named so nobody "finishes" them

The 3D of works, hall dressing, carts on the road (building epic); bodies-not-banners,
mercenaries, the fyrd (military epic); peopled bandit hideouts and the hunt proper (Outings);
banditry fog-of-war (planned, separate); the supply/demand sim, NPC merchants seated at inns,
commoner travellers, dice purses (Coin & Trade); provisions as a journey sink; dowries; the
marriage favour; the pacing fix itself.

**Future epic — SUPPORTS (user, 10-12).** The opposite of witnesses: souls who *gain* from a
deed and press against its trial. Seam (fact-checked): `INVOLVED_IN {role: 'beneficiary'}` on
the deed, an **inverted stake** in `deeds.stake_of` / `witness_choice` (`p.press = 0`, `silent`
and `leverage` up), and the compurgation rail (`justice_engine.canvass_oath / oath_answer`) so
beneficiaries swear for the accused. For the skim: a steward who feeds the chamberlain and the
chaplain from his skim (a `gift` deed with the beneficiary role) gets an audit that is
*dampened by every supporter the auditor owes*, a council that votes `dismiss_officer` down,
and oath-helpers at the moot; the lord's counter is to court the supporters first. This epic
leaves the audit roll with one `support_mod` argument defaulting to 0 so that epic plugs in.

## Phases, owners, stop rules

Every brief restates: no npm/npx/tsc/pytest/`run_probes.py --all`; builders run only their own
probe; name what must not change and why — the `tax_next` ordering (`finance_engine.py:474-480`);
one transaction / one LedgerNode per account (`:14-20`, `:44-48`, `:469-472`); the treasury
floor (`:581-584`); `purse.py:20-22` (no own transaction, never in a batch); `wealth_mult` vs
`wealth`; war_engine's batch blocks (`:2111-2124`, `:2235-2253`) and LOW WRITES; `deeds.record`
as the one door; `council_session.py:171` seat gating and `:653` HOLD+LEGS; the bandit event's
numbers (`travel_events.py:118-134`) reused, not re-rolled; `LedgerPanel`'s record law.

**No two phases edit `_run_month` or `daily_pass`**: each helper module exposes `week_step(conn,
state, tid, ctx)` and/or `month_step(conn, state, tid, ctx) -> (lines, gold_delta, stmts,
flags)`; one integration pass wires both sweeps.

| # | phase | owner | files | probe |
|---|---|---|---|---|
| P0 | **Coin sites onto `purse.pay`** — only sites outside batch transactions (`tolls`, `trade_engine`, `travel_api`, `crime_actions`, `death_engine`, `castle_grounds`, `generator`, `main._ondemand_write`, war_engine's single-statement ransom/scutage); `LEDGER_KEEP_VALVE` wired | Gemini ×8 | the inventory's files | `probe_finances`, `war_probe` sections |
| P0b | **Crime & goods data** — `debt_default` crime (8 touch points, mechanical), the six bulk goods + class `bulk` + want multipliers in `trade_catalog` | Gemini ×2 | `justice_model`, `deeds` renders, `moot_prompts`, `drama_actions`; `trade_catalog.py` | `probe_justice`, `probe_finances` A |
| P1 | **Works** — `finance_works.py` | Sonnet | new; `finance_model` constants; `finance_api` | new `works_probe` |
| P2 | **Loans** — `finance_loans.py` over `OWES_DEBT`; gage; the default flag → press; successor hook | Sonnet | new; `finance_api`; `justice_engine._service_debts` (skip `loan:*`); `death_engine` hook | new `loans_probe` |
| P3 | **Policy, skim, audit, unrest, tallage** — `finance_policy.py`; the `skim_deed` consumer in the overnight pass; the audit roll with `support_mod=0` | Sonnet | new; `off_screen_engine` (one consumer); `justice_engine.daily_pass` (one consumer) | `probe_finances` extended; `skim` section |
| P4 | **Banditry + military** — `finance_roads.py` (banditry drift, drain, patrol/escort) + `finance_military.py`; the three war seams; `_wage_quota` knight substitution | Sonnet | new ×2; `war_engine` three read-sites; `finance_engine._wage_quota` | `war_probe` sections; new `roads_probe` |
| P5 | **Trains** — `merchant_travel.py`: the boot-time county road-hop table, one spawn per realm-week by cursor under `MAX_TRAINS`, one routing call at spawn, daily legs in `daily_pass`, the two-stage robbery roll, arrival → `shop.stock` (restock preserves bulk) + dues line + tidings; lots as items with `sell_lot`; sponsor/escort/ride-with; `rider_fog` kind + cargo strip | Sonnet (hard joins) | new; `journey_runtime` (one hook), `trade_engine` (`sell_lot`, restock), `rider_fog`, `travel_api` cart | `roads_probe` + a scenario |
| P5½ | **Integration** — the weekly step, the waterfall in `_run_month`, `apply_decision`, the economy payload, the letter, tidings | Opus (me) | `finance_engine.py`, `finance_api.py` | `probe_finances` |
| P6 | **Council fiscal matters** — `matter_fiscal_id`, `_formal.motion`, the proposal chip, decree → `apply_decision`, officer consequences; the Warden / marshal / steward / creditor chips (`folioDeeds` COMMAND_TILES) | Sonnet plumbing; Opus (me) text | `council_session`, `council_division`, `main.py` council routes, `parley_session`, `folioDeeds.ts`, `DialoguePanel.ts` | `council_probe` + scenario |
| P7 | **Economy book** | Opus agent (UI) | `EconomyPanel.ts` (new), `BackendAPI.ts`, `theme.css`, `HUDBar.ts`, `OverworldTier.ts` train bead | tsc; Playwright smoke |
| P8 | **Visible words** — treasury band, FACTS lines, the elbow beat, letters, tidings prose, the chair's questions | Opus (me) | `main.py` FACTS, `finance_engine` letter, `idle_engine._stage_arrival` | live smoke |
| P9 | Gemini adversarial diff review → fixes → `/code-review` → full probe suite once, llama up → live smoke → merge to `worldtick-clock` | me | — | all |

Parallelism: P0 + P0b fan out at once; P1–P5 concurrently as separate modules (P5 is the
heaviest and may start first); P5½ after all; P6 after P5½; P7 after P6 fixes the payload; P8
last. This is roughly twice v2's build; if the budget bites, **P5 (trains) is the one phase
that can ship a cut later** without unpicking anything — the produce/want multipliers and the
banditry drain stand on their own.

## Decisions taken by default (say if you want them otherwise)

1. Harsh tax and tallage only by council motion or decree.
2. The neighbour-lord favour is the muster obligation only.
3. **Skim is IN** (user), as the existing `embezzlement` deed; restitution rides the drama thread.
4. Unrest flight = render ×0.5 for a year, not a lost village.
5. Five works; six bulk goods; one train kind; works in weeks.
6. The book may set policy and start works (never prompts).
7. Loans live in `OWES_DEBT` (one store) and are the lord's personal debts, gaged on a county.
8. Loan default is a crime (`debt_default`, "breach of pledge") tried at the shire moot.

## OPEN_ITEMS this closes or touches

Closes: the coin-site inventory's non-transactional half (P0); "mine richness recorded, not
used" (P1/P5); "the council's matter as a chip" for fiscal matters (P6; the caught-crime half
stays). Touches: the church fabric fund; dice purses and NPC travellers at inns (trains do not
halt at inns — Coin & Trade); the banditry fog-of-war; the Outings epic's bandits; council
walk-out / ad-hoc sitting loose ends.
