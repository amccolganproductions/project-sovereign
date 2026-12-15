# Military Options — The Lord's Sword — PLAN v3, BUILT

**Status: APPROVED with amendments (§17) and BUILT on `worktree-military-options`,
2026-10-12 night (one session). Awaiting the full probe suite's verdict (recorded in the
merge commit) and the user's hand-test (list in `docs/OPEN_ITEMS.md`, "Military options").**
What landed: `manpower.py` (people, pools, the strength facade), `officer_missions.py` (the
three claim missions), `titles.py` (the one door for a title changing hands, governors, de jure
claims, the Empire, independence), `war_declare.py` (the hearing gate, the composer, the
sealed declaration), companies and three war works in `finance_military` / `finance_works`,
`military_api.py` + `MilitaryPanel.ts` (the four-page book on X), private wars and the
ultimatum in `war_engine`, `cb_claim` / `cb_independence` in the catalogue, the revision-7
doctor, 1–3 settlements for new worlds, five single-county sites on `primary_seat`, the
marshal's count before a division, probes for every module (`manpower_probe`,
`missions_probe`, `governor_probe`, `declare_probe`, `companies_probe`, `military_book_probe`)
and an HTTP smoke (`military_scenario.py`). Built the Finances II way: Sonnet modules as new
files with their own probes, Gemini for the mechanical phases, the orchestrator for the war
engine, the sweep wiring, the prompt line and every audit. Branch
`worktree-military-options` (worktree `.claude/worktrees/military-options`), base
`worldtick-clock` 95c54e2 (Finances II merged). Investigation: ten Gemini reads (war legal state,
manpower, campaign, settlements, titles, works, UI, council/chips/letters, seams) and one Gemini
genre survey (CK3, Manor Lords, Bannerlord). **v2 folds in one Gemini adversarial review of v1
(6 blockers, 6 majors, 5 minors, 4 fact errors — every point accepted; §16 lists them).** The
user's ask is in §0; what already exists is in §1 and decides the shape of everything after it.

## 0. What the user asked for (2026-10-12)

1. The military tab shows nothing unless at war; it should do far more.
2. War buildings on the county's nodes (the works of Finances II) that hire **trained units**
   from the city, towns and villages.
3. **A population count per county**, and (Manor Lords) **people assigned to jobs** — most of
   them in arms means little industry. Levies today outnumber the whole county (true: §1.2).
4. Counties should spawn **1–3 towns and cities by wealth** so the population is real.
5. **Declaring war** — for religion or a **claim** (CK3). Officers (spymaster / chaplain /
   chancellor) **fabricate a claim via a mission chip**; the claim goes **to the council** for
   support; war is declared **by letter as a chip, stating demands and winning conditions**.
6. A means of **warring**; **victory or surrender** conditions; **winning titles**; **ruling more
   than one county** (appoint a family member to govern); **forming a duchy/kingdom**;
   **independence** from a liege.
7. Orchestration: Gemini as much as possible; Sonnet and Opus for the hardest and the UI.

## 1. What already exists (the July "Banners of 1066" epic, M0–M10, all built and probed)

Every item cites the code the reads found; the design reuses rather than replaces it.

### 1.1 The legal engine (`war_catalog.py`, `war_engine.py`, `war_api.py`)
- **Five casus belli** (`war_catalog.py:112-186`): `cb_border_raid` (gold only), `cb_de_jure`
  (re-points `DE_FACTO_VASSAL_OF` to the winner — a liege gains a vassal), `cb_succession`
  (`transfer_title`: `HOLDS_TITLE` moves to the claimant), `cb_excommunicated`
  (`depose_to_heir` + gold), `cb_holy_war` (state religion + gold). Peace ops applied in
  `_apply_term` (`war_engine.py:2982-3126`). Every outcome releases prisoners.
- **Claims** are `CLAIM_ON` edges `{kind:'succession', since_day, expires_day}` minted ONLY
  post-commit from `death_engine.kill` → `war_engine.on_succession` (`:3191-3218`) for
  passed-over heirs, 10 years. **No player action can create a claim.** Expired claims are
  never purged (filtered at read, `war_catalog.py:69`).
- **The player's war**: `lawful_causes` / `player_declare` (`war_engine.py:1147-1216`; gates:
  ≤4 concurrent wars, not busy, chest ≥ 60 days of 70 % upkeep, no truce, strength ratio
  ≥ 0.8), `sue_for_peace` (white peace only; refused if they lead by ≥ 20, 35 % pride refusal
  in 0..19), `offer_capitulation`. **Hard block: a vassal cannot declare** — `_player_top`
  (`:1134-1144`) returns no top for a sworn count: "wars are his liege's to make". No civil
  wars in v1 (`:700, 727-729`).
- **War score** −100..+100: battle step ±13 (+2 if the other side is broke), +30 when the goal
  fort falls, decays 1 toward 0 per 30 days; **capitulation at ±60**; white peace after 540 days
  (180 if a side is broke) with |score| < 20 (`:2202-2312`).
- **Nothing severs vassalage, creates or destroys a title** (`:3007-3012`). A liege gains a vassal
  only via `cb_de_jure`.
- AI declares weekly, staggered by `crc32(title) % 7`, kings and dukes only; base_p 0.005–0.008
  (`:671-774`). Pacing certified at 3.1–3.2 wars/yr by `war_probe`.

### 1.2 Men and numbers (`war_engine.py`, `finance_military.py`, `population_engine.py`)
- **"BANNERS, NOT BODIES"** (`war_engine.py:9-11`): armies are `TitleNode.military_strength`
  (`schema.py:64`). Counties get 200–800 × wealth_mult (1.0 / 2.0 duchy seat / 6.0 kingdom
  seat), duchies 1,000–4,000, kingdoms 5,000–20,000 (`population_engine.py:4396-4450`).
- **There is no population count anywhere.** `population_engine.py` is the Turn-0 pipeline
  only. Placeholder townsfolk are individual `Character` nodes, never aggregated or conscripted
  (`placeholder_generator.py:302-335`). A village materialises ~23–55 souls, a town ~220–540, a
  city ~550–1,350 (`settlement_charter.py:41-47`). So a county of one town and two villages has
  ~300–650 people and 200–800 "levies": **the user's observation is correct.**
- Muster: willing vassal commits 0.70 of strength, grudging 0.35 (`:71-72`), deducted straight
  off the title (`:1740-1743`); a **token levy** of 2–4 named guards/huntsmen/grooms per fort,
  cap 12 per host (`:80-83`); household knights cap 6 (`:98-99`, bounded by
  `finance_military.knight_cap`). Weekly replenishment on `day % 7 == 3`: 1 % of the deficit
  toward the genesis `mil_cap` snapshot (`:1893-1921`).
- **Finances II placeholder** (`finance_military.py`): retinue cap by tier from
  `ROLE_CATALOG['household_knight']['counts'] = (0,1,3,5,8)` — a Count's base is ONE knight,
  five with a barracks; wages 30d/month; drill 0..1 (`drill_edge`), road patrol / escort
  assignments, the marshal's standing asks (banditry ≥ 40 → patrol, ≥ 60 → walls);
  `POST /api/finance/arms`. War engine hooks read `drill_edge`, `walls_bonus`,
  `garrison_bonus`, `supply_bonus` (`war_engine.py:1791, 2020, 2503, 2594`).
- Known dead: `Character.military_strength` (gen-time 5 % figure, superseded by
  `Character.martial`); `QUALITY_PER_TIER` partly superseded by `drill_edge`.

### 1.3 The campaign (`war_engine.py`, `war_field.py`, `war_leaguer.py`)
- Attacker musters 21 days (defender 14) into a `HostNode`; **only the attacker marches**
  (half noble-train speed, 0.5 %/day attrition); **the defender never moves**
  (`:2317-2318`); targeting is automatic, capital fort → goal county fort (`:2356-2357`);
  the player cannot direct, split or retreat a host.
- `resolve_battle` (`:1935-2050`): banner ratio ±8, edge ±4 (quality, knights 0.25 each,
  commander martial/6, morale facts: blessed, ground, relief, oration, presence), three keyed
  phases. Casualties 6–20 % loser / 2–10 % winner; knight and levy fates by keyed dice; captives
  become `PRISONER_OF` (ransom 2,400d).
- Sieges derive progress closed-form (`siege_progress_at`, `:2433-2458`); a fall gives +30 and
  an `OCCUPIED_BY` overlay that **changes nothing** but score (`:2674-2708`).
- Tier A (witnessable) when the war touches the player's realm, he answered the summons and
  stands in the goal county on a campaign day: **13 field verbs** (`/api/war/field/act`) and
  **14 leaguer verbs** (`/api/war/leaguer/act`).
- Borders: `war_engine.stance` closes travel and post between belligerent KINGDOM locations
  (`travel_model.set_stance_provider`).

### 1.4 Counties, settlements, wealth (`poi_generator.py`, `finance_engine.py`)
- **Exactly one settlement per county** — a City if `wealth_mult ≥ 2.0` else a Town
  (`poi_generator.py:3254-3256`) — plus **1–3 villages** (`:3350`). Settlements are
  `LocationNode {type:'Settlement'|'Village'}` under the county by `CONTAINS`.
- `wealth_mult` on the county blob: 1.0 base, ×2 duchy seat, ×3 kingdom seat, +0.5 sea, +0.5
  river, −0.2 mountain, +1.0 king's road or pass. Demesne render =
  `(400 + villages·160 + towns·480 + cities·1440 + adds) × mult × harvest × tax × steward`
  (`finance_engine.py:354-398`). More towns therefore inflate render unless rebalanced.
- Materialising a town's 3D lots takes 30–36 s and happens on first visit; abstract settlement
  nodes are cheap. Migration into old worlds goes through `world_doctors.py` (phase MIGRATION,
  `WORLD_REVISION` is 6).

### 1.5 Titles and lieges (`schema.py:64`, `population_engine.py`, `death_engine.py`)
- `TitleNode(id, name, tier, gold, military_strength, succession_law, polygon)`; default world
  100 counties / 10 duchies / 2 kingdoms; only Count, Duke, King exist. `DE_JURE_VASSAL_OF`
  from geography, `DE_FACTO_VASSAL_OF` mirrored at generation.
- `HOLDS_TITLE` is re-pointed by **ad hoc Cypher** at `death_engine.py:430-456` and
  `war_engine.py:3003-3056`; there is no one door.
- Characters already hold several titles (a player Duke holds `title_player` and
  `title_player_realm`). But **six sites assume one county**: `war_engine.py:898-902`,
  `war_field.py:336, 1748`, `player_api.py:2338`, `main.py:19528`,
  `backend/move_engine.py:1044` (not under `db/`).
- Councils live on the Character (`council_of`, `roles[]`); every ruler has one. A **Sheriff**
  per county is the liege's placeholder officer (`shire_session.py:57`). **Governor does not
  exist**; Castellan is an alias of marshal. Unrest per county exists (Finances II,
  `finance_engine state["unrest"]`, drift by tax rate, grumble at 50). **No prestige or
  honour stat exists.**

### 1.6 Council, missions, letters, chips
- Motions: 18–19 kinds behind one door `finance_sweep.apply_decision` (`:472-530`); the chair
  proposes by LLM from the agenda matter; councillors vote sequentially by LLM; the player does
  not vote but may decree (overruling docks the officer 5, 10 more inside 90 days). The
  "council matter as a chip" gap is open (`OPEN_ITEMS.md:123`).
- **Exactly one officer mission exists**: the chancellor's 7-day audit with a keyed roll
  (`finance_audit.py:314`). That is the pattern.
- Letters: `/api/letter/send`, `origin='player'`, six intents, 600 chars; the model rewrites an
  impaired lord's line. **Sealed instruments** (`origin='instrument'`, seal, `war_ref`,
  `due_day`) are minted only by `_send_summons`; the player receives them, never sends. The
  legal effect fires on a day fuse, not on the courier's delivery (`_instrument_effect`,
  `war_engine.py:827`) — the M5 lesson: *the instrument is legal state; the letter is only its
  vehicle.*
- Chips are context-gated drama verbs (`drama_actions.available_verbs`, `:184`) or deed-channel
  tokens; a new chip is registered in `drama_actions.py`.

### 1.7 The UI
- The "War" tab in `HUDBar.ts:178` is a dimmed **slide-out**, key **X**, flagged
  `future: true` ("a future chapter"). Empty state `HUDBar.ts:1602-1612`: "The realm is at peace
  — for now." — and its early return **hides the church petitions and the mercy toggle in
  peacetime** (a bug). Chips there: answer/send banners/scutage/refuse; sue; capitulate; the
  two-step "Send the herald → Seal it"; holy war / Peace of God; ransom / set free; mercy.
- `WarBar.ts` (field/leaguer strip, 20 s poll) and `WarField.ts` (scene runner) are live.
  `MusterPanel.ts` is the **travel** party muster, not military.
- The Economy book has 7 tabs; its **Arms** leaf (`EconomyPanel.ts:717`) is the declared
  placeholder. Map modes: terrain / kingdom / duchy / county only, painted in the terrain shader
  (`atlas/politicalPaint.ts`). `LetterPanel.ts` has no instrument surface.
- `war_api.py:4-6` law: *numbers never cross the client boundary; war score is a sentence.*

## 2. Laws this design obeys

- **One store, not two systems.** The county's people become the ONE source of manpower;
  `TitleNode.military_strength` remains as a **facade column** the sweep recomputes, so every
  war-engine READ stays untouched and every WRITE goes through one new door (`manpower.py`).
- **Banners, not bodies — but banners counted from people.** Named souls still fight only as
  knights, commanders and the token levy. The numbers are bounded by the population.
- **The instrument is legal state; the letter is its vehicle** (M5). Declarations, renunciations
  and charters are facts first, letters second.
- **No canned voice text.** Letters a soul writes (the lord's declaration, the enemy's answer,
  the king's charter) are model-written from structured terms; narration and ledger lines are
  fixed.
- **×4 pacing** (Finances II): fabrication a quarter, war works 4–8 weeks, muster unchanged.
  Every mechanic has a day face (a chip, a tiding) and a month face (a line).
- **The council is the gate**: a claim is pressed only after the council has heard it (passed
  or decreed). The decree law (opinion cost) already exists.
- **Numbers**: the war-score sentence law stands. Population, jobs, levies and companies ARE
  shown as numbers in the Military book, exactly as coin is in the Economy book — the user asked
  for a count.
- **Replay-safe**: every new daily/weekly step is keyed (`h01(f"...|{day_ord}")`) and reads no
  "now"; residency moves and letter minting run **post-commit** (the Kuzu txn doctrine).
- **Kuzu law 10**: no node is ever created with a NULL string column.

## 3. The people of the county (A)

A county gets a **population**, stored on the county node in its **own column**,
`LocationNode.people STRING DEFAULT ''` (JSON; added in `POST_BIRTH_MIGRATIONS`) — NOT inside
`blob`: `finance_engine._run_month` caches every county blob at the start of the month and
writes them all back blind at the end (`finance_engine.py:542, 804-811`), so a war-engine write
to `blob["people"]` mid-month would be silently discarded. A separate column has no such race
and is still the county, one store:

```
people: { total: int, cap: int,
          jobs: { fields: int, crafts: int, trade: int, arms: int },   # people, not shares
          target: { fields: 60, crafts: 20, trade: 10, arms: 10 },     # the lord's wish, in %
          companies: [ {id, name, kind, size, home_loc, drill, hired_day} ],
          last_month: "YYYY-MM" }
```

- **Count at generation / migration**: village 80, town 600, city 1,800 people, × a terrain
  factor (river/sea +15 %, mountain −20 %). The named placeholders are the souls the player can
  meet — a sample, not the whole. `cap` = the same sum × 1.25 (room to grow).
- **Settlements by wealth (new worlds)**: `n = clamp(1 + floor(wealth_mult), 1, 3)` settlements
  per county; the first is the seat (City if `wealth_mult ≥ 2.0` else Town, as now), the rest
  Towns sited by `place_siting`; villages unchanged (1–3). Render constants `RENDER_TOWN_M` /
  `RENDER_CITY_M` are **untouched** (probe_finances section K asserts a 10-year treasury ratio on
  one-town worlds); instead the demesne render counts the **first** settlement at full value
  and each further town at **half** (`finance_engine.py:354-398`, a per-county rule), so
  existing worlds render exactly as today. Old worlds: the migration doctor (revision 7) computes
  `people` from the settlements that exist; it does **not** site new towns — the test-world
  policy is reroll, not repair (user). (Open decision 3.)
- **Jobs**: four pools. Each month the sweep moves at most 5 % of `total` from pools above
  their target to pools below it ("people move slowly"), so a lord who orders 40 % to arms
  waits half a year to see it. Effects, all through existing multipliers:
  - `fields` → a harvest/render multiplier `clamp(sqrt(share/60), 0.5, 1.15)` applied in the
    demesne render beside `harvest`; below 40 % the larder fails: unrest +5/month.
  - `crafts` → works speed: a work's `weeks` × `clamp(20/share, 0.75, 2.0)`; goods output of
    Finances II markets × `share/20`.
  - `trade` → market and toll income × `clamp(share/10, 0.5, 1.5)`.
  - `arms` → the **levy pool** (§4). Above 25 % the fields and crafts multipliers bite hard —
    the tension the user asked for arrives on its own.
- **Growth**: +0.5 % of `total` per month toward `cap` (×4 of a medieval 0.1 %); war deaths
  (banner losses, §4) and the Finances II famine/unrest hooks subtract. Plague is not this epic.
- The **steward** sets targets (he is the one who moves people): chips at the steward and the
  Military book's first page; the Economy book's Demesne tab shows the same facts read-only.

## 4. Levies from people, companies, war works (B)

- **`manpower.py` — the one door.** `levy_pool(county) = people.jobs.arms − Σ company.size`
  (companies are counted as their own banners in §4 below, so they are never mustered twice;
  the token levy of named guards stays as is). It writes `TitleNode.military_strength` for the
  county's title every week and at any change — **as `levy_pool − banners currently away with
  an active host`**, read from `HostNode` exactly as `_replenish_week` does today
  (`war_engine.py:1904-1916`); a blind recompute would overwrite the muster's deduction and
  demobilize would then restore the survivors on top of it, duplicating men. So
  `WarContext.strength`, musters, `mil_cap` and the probes read what they read today. The war
  engine's three WRITES (`_complete_muster` deduct `:1740-1743`, demobilize restore
  `:2923-2929`, `_replenish_week`) are redirected into `manpower.deduct / restore / grow`, which
  move `people.jobs.arms` and `people.total` and re-sync the column (dead banners leave
  `total` for good). The weekly 1 %-of-deficit replenishment is **replaced** by population
  growth + job drift (§3); `war_state['mil_cap']` becomes dynamic: `cap × target.arms`,
  re-snapshotted by the revision-7 doctor and whenever a target changes, and `war_probe.py:1089`
  ("no title above its genesis cap") is rewritten against the dynamic cap. The same weekly pass
  refreshes the **realm titles'** household figure (next bullet); nothing else ever writes
  `military_strength` (the review listed every writer: generation, the three war sites, and the
  probes' fixtures).
- **Duchy and kingdom titles.** Their own `military_strength` today is pure abstraction — an
  NPC duke holds no county at all (§12.1). With counties carrying real people, a realm title
  keeps only its **household**: `knights × 10 + Σ companies + 2 % of the people of its seat
  county` (the crown's own retainers drawn from the capital). The realm's power is its
  subtree, which `WarContext.members` already sums. Pacing is re-certified by `war_probe`; the
  knob is `base_p` and the chest gate (fewer banners → cheaper upkeep → more declarations pass
  the chest gate → lower `base_p`).
- **Companies (the trained units).** A company is `{kind: spears|bows|horse, size 20, home
  settlement, drill 0..1, wage 200d/month}` hired **from a settlement that has a war work**:
  the fort's barracks gives the lord's own company; each town with a **muster yard** gives one
  town company; a village with **stables** gives a horse company (size 10). Hiring moves 20
  people from `crafts`/`fields` into `arms` immediately and names the company by its home
  ("the Harrowgate spears"). In battle a company counts its size as banners and adds
  `+0.25 × (0.5 + drill)` to the edge, like a knight (`resolve_battle` quality). Companies die
  by percentage with the banners (their share of the host's loss, no second roll); a company
  below half is disbanded with a tiding. Wages are **their own ledger line, "Companies"**
  (`probe_finances.py:513-521` asserts the retinue line equals the knights' quota wage, so they
  cannot share it). Drill: the marshal's existing `set_drill` raises company drill +0.1/month at
  a cost.
- **War works** (new `finance_works.WORKS` entries, same contract): `muster_yard` (site: a town;
  1,800d, 4 weeks; +1 company slot, levy edge +0.25), `armoury` (site: the fort; 2,400d, 6
  weeks, corvée; muster 7 days faster, levy edge +0.5), `stables` (site: a village or the fort;
  2,000d, 4 weeks; horse company slot, host march ×1.25). `military_adders` grows the keys
  `company_slots`, `levy_edge`, `muster_days`, `march_mult`. The existing `barracks` keeps its
  retinue +4 and also opens the fort company slot.
- **Garrison**: `people.jobs.arms` left at home (not mustered) feeds the siege garrison bite
  (`4 + garrison/400`) in place of today's residue.

## 5. Claims and the officers' missions (C)

**`officer_missions.py`** generalises the chancellor's audit into one engine:
`missions: [{id, kind, officer_cid, target_tid, started_day, due_day, cost_month, key, state}]`
in `finance_state` (it already holds the audit), one daily step in the finance sweep, one
completion notice (tiding + a letter from the officer if he is away), and a chip at the
officer ("How goes the matter of Harrow?").

| kind | officer | target | days | monthly cost | success | on success | on failure |
|---|---|---|---|---|---|---|---|
| `fabricate_claim` | chancellor | a county title in the same duchy or bordering the lord's | 90 | 120d | 0.45 base, +0.15 if the officer's traits include a cunning/learned token (vocabulary from the trait ring, cited by the builder), +0.10 per prior failed term | `CLAIM_ON {kind:'fabricated', since, expires +10y}` | may renew |
| `forge_pretext` | spymaster | any county title within 2 counties | 45 | 150d | 0.55; **discovery 0.25** per term | `CLAIM_ON {kind:'forged'}` | discovered: target ruler opinion −30, a rumour (`KNOWS_RUMOR` pin), the claim void |
| `sanctify_cause` | chaplain | a county of another faith, bordering | 60 | 60d; needs county fervor ≥ 40 | 0.5 | `CLAIM_ON {kind:'holy'}` — lets the lord use `cb_holy_war` against that title **without** the institutional fervor ≥ 70 call | the bishop's displeasure: faith opinion −10 |

- **The catalogue must learn the new kinds**: `war_catalog._valid_succession` (`:69`) filters
  `kind == 'succession'` only, and `_valid_holy_war` (`:95-96`) reads fervor, never claims. v2:
  one `_valid_claim(kinds)` predicate shared by `cb_succession` (succession), a new
  `cb_claim` (fabricated, forged, de_jure — terms `transfer_title`, optional `gold_pct`), and
  `cb_holy_war` gains an OR: fervor ≥ 70 **or** a `holy` claim on the defender's title.
- A **forged** claim pressed in war carries a risk: each campaign month a keyed 0.10 roll
  exposes the forgery (score −10, the enemy's muster response rises a notch).
- Claims gained by succession stay as they are. A **de jure claim** (§9) is minted by holding
  land, not by a mission.
- The chancellor's audit moves into this engine unchanged (facade kept: `start_audit` calls it).
- Missions are **player-only in v1**; AI lords keep their July behaviour (pacing). v2 may let
  AI dukes fabricate on the player.

## 6. The council of war (D)

- New motion kind **`press_claim {claim_id}`** in `MOTION_KINDS` / `apply_decision`, proposed
  by the player (`/api/council/propose`) or raised as an acute matter when a mission completes
  ("the chancellor has found a claim on Harrow"). The chair's LLM proposal line carries the
  terms; the councillors vote as they do now (opinion, bonds, memory); the marshal's vote
  weighs the strength ratio through a **behavioural** directive in his vote prompt (urge
  caution when the realm is outnumbered; counsel the attack when its superiority is
  overwhelming) — never quoted trigger words, which the model parrots.
- **Passed**: the claim is `heard: 'carried'`; the lord's own muster commits FULL (0.70) without
  a roll, every knight rides, the marshal commands. **Failed, then decreed**: `heard:
  'decreed'`; the existing decree penalty applies and the muster rolls as today; a councillor
  who voted nay may `beg_off` the campaign (the existing refusal path).
- Only a **heard** claim shows the "Send the herald" chip. This closes the "council matter as a
  chip" gap for this one matter: the proposal line arrives as a chip at the council table
  (the general gap stays in OPEN_ITEMS).

## 7. Declaring war by letter (E)

- **The composer** (Military book, page 2): pick the cause (a heard claim, a succession claim,
  a holy pretext, or `cb_border_raid` which needs none), pick the **terms** from the cause's
  allowed list (the catalogue already types them: `transfer_title`, `transfer_de_facto`,
  `gold_pct`, `convert_state_religion`), and the **winning condition** is stated from the
  engine's own law: *"when your banners break or your seat falls"* (score +60 or the goal fort
  fallen and +30 held 30 days). The model writes the letter in the lord's hand from the
  structured terms (prompt text is the orchestrator's; the lord's impairment editor applies);
  the lord may redraft once; **Seal** mints the instrument.
- **The instrument is a WarNode first.** Seal creates the `WarNode` at once with
  `status='ultimatum'`, `detail = {terms, due_day, cb, claim}` — so `war_ref` is never dangling,
  `_tops_at_war` (`war_engine.py:548-554`) already marks both titles busy (no second declaration
  slips in during the fuse), and a crash between Seal and the fuse replays cleanly: the daily
  pass finds an ultimatum past due and resolves it, idempotently, keyed on the war id. Then
  `create_letter(origin='instrument', seal='player', instrument='declaration', war_ref,
  due_day = today + fuse 1–3 days)` — the same fuse as the AI herald. On the due day
  `_instrument_effect` runs the **defender's answer** (keyed `answer|war|day`):
  - **yield**: strength ratio ≥ 3.0 and the ruler's traits lack a brave/proud token → terms
    applied through `_apply_term`, the WarNode closes `outcome='yielded'`, opinion −20, a
    tiding; else
  - **defy** → the ultimatum becomes `raging` exactly as `_instrument_effect` promotes a
    declared war today (`:827-841`); the war begins on delivery.
  The letter itself rides the post as decoration; if the rider is refused at a closed border
  the fuse still fires (M5 law).
- The defender's answer is a letter in HIS hand (model-written from the verdict) delivered
  back by the ordinary post.

## 8. Warring — what changes, what stays (F)

Keep the campaign engine. Spend the budget on the political layer, not on manoeuvre. Three
changes only:

1. **Private wars.** `_player_top` becomes `_player_belligerent`: the player's highest title.
   A sworn count may declare on (a) another vassal of the same liege — a civil war the liege
   sits out (liege opinion −10, "brawling vassals"), or (b) his liege (§10 independence).
   Cross-realm wars stay the liege's. The evaluator's civil-war exclusion
   (`realm_top(atk) == realm_top(def)`) is bypassed for player-declared wars with
   `WarNode.private = true`; `stance` returns `open` for private wars (no kingdom border
   closes inside one realm). `WarContext.members(count)` already yields just the count.
   Two muster rules bend for private wars: `_complete_muster`'s `if t == top: frac = 1.0`
   (`:1675-1676`) would empty BOTH counties to the last man — private wars muster the
   belligerent's own county at the ordinary 0.70, leaving a garrison; and `_send_summons`
   (`:965-968`) returns nothing when the top's ruler IS the player — a player count who is the
   DEFENDER in a private war must still be served a summons so he can answer, send banners or
   beg off (the plan's answer flows stay the same three).
2. **The goal** is the claimed title's seat (it is today, by cause); the Military book shows
   the host's march and the siege as sentences and a "Ride to the host" route chip (the field
   is witnessable only in the goal county — the existing M6 rule).
3. **The defender still holds his ground (v1)**; a defender's relief march is v2.

## 9. Peace, victory and surrender (G)

- Thresholds stay: ±60 capitulation, white peace rules unchanged.
- **Offer terms** (new, both ways): at score ≥ +30 the lord may offer a **lesser peace**
  (`gold_pct` only, or `transfer_de_facto` instead of `transfer_title`); the AI accepts if his
  score ≤ −30 and a keyed pride roll fails (0.35, as `sue_for_peace`). At ≤ −40 the AI sues to
  the player with lesser terms, surfaced as a letter and a chip (accept / refuse); refusing
  costs nothing but time.
- `offer_capitulation` and `sue_for_peace` remain; `capture of the enemy ruler` on a Tier A
  field gives +30 (it gives a prisoner today; the score bump is new and keyed off the capture
  fact).

## 10. Titles won, lands governed, duchies formed, independence (H, I)

- **One door for a title changing hands**: `titles.transfer(conn, tid, to_cid, cause)` used by
  `_apply_term.transfer_title`, `depose_to_heir`, and the two sites in `death_engine`
  (facade kept). The county's `people` and works stay on the county, so nothing moves. It
  **returns a deed descriptor** and records nothing itself: its callers run inside the peace
  and death transactions, where `deeds.record` is forbidden (Finances II law); the deed is
  dispatched post-commit through the existing `after_commit` hook.
- **The six single-county sites** read a new `player_api.primary_seat(pid)` (= `title_player`'s
  seat; `ORDER BY tier, id`), never `LIMIT 1` on all titles.
- **Governors.** `appoint_governor(county_tid, cid)`: `Character.governs = county_tid`,
  `roles += 'governor'`, the governor **moves house** to that county's fort (the residency
  helper the seam read names, run post-commit). Any adult of the court or kin may be named;
  kin get +10 opinion of the lord, a non-kin with a claim on the county is refused with a line.
  The finance sweep runs **per title the player holds** (seam fact to confirm); an ungoverned
  second county renders at −30 % and gains unrest +2/month; a governed one renders at
  `0.8 + opinion/250` (hostile 0.6 → loyal 1.0) and his `martial/40` adds to its garrison.
  A governor with opinion < −20 may skim (the Finances II steward's skim path, reused). The
  Military book's page 4 lists titles and governors with chips: name / recall. The lord keeps
  `HOLDS_TITLE`; the governor is an office (`governs`), never a holder — granting the title
  itself is a separate, deliberate act ("Grant the county", page 4), which makes him a vassal
  count under the lord through `DE_FACTO_VASSAL_OF` to the lord's top title.
- **Forming a duchy — usurp the de jure title; never mint one.** Every duchy and kingdom
  already has a `TitleNode`. Holding ≥ 50 % of a duchy's de jure counties (by count) mints a
  `CLAIM_ON {kind:'de_jure'}` on the duchy title (checked monthly, one tiding). Press it two
  ways: **by war** (`cb_de_jure` gains a `transfer_title` term when the attacker holds the
  claim: the duchy's `HOLDS_TITLE` moves to the lord; the duchy's own liege edge and its
  vassal counts' edges are untouched, so he stands exactly where the old duke stood. The old
  duke held NO county (§12.1) and becomes a landless noble where he sits — titled nobodies
  already exist, `generate_rulers.py:1094` — his household is the next epic's problem), or
  **by petition**: a letter to the king (model-written) granting
  the duchy if his opinion ≥ 60 and a gift of one year's ducal render; the answer is his letter
  and a keyed roll on opinion. A kingdom follows the same rule at ≥ 50 % of its duchies (reachable
  through the skip-forward mode; the design does not pretend a day-player sees it).
- **Independence.** New `cb_independence`: attacker = the player's top title, defender = his
  liege. Allowed only after a heard `press_independence` council motion (same gate). Victory
  (+60 or the liege's capitulation) **deletes** the `DE_FACTO_VASSAL_OF` edge — `realm_top`
  already treats a title with no liege as a top — and leaves `DE_JURE` in place, so the king
  keeps his `cb_de_jure` on the new realm (he may come back). **Independence must be a durable
  fact, not the absence of an edge**: `generate_rulers._mirror_vassalage` (`:383-396`) runs at
  every boot and re-creates a missing `DE_FACTO` from `DE_JURE` — a reboot would silently
  undo the war. v2 adds `TitleNode.independent_since INT64 DEFAULT 0` (migration); the mirror
  skips titles with it set, `tolls.title_chain` (`tolls.py:228-245`, which falls back to
  `DE_JURE` when `DE_FACTO` is absent) stops there, and `stance` treats it as a top. A later
  `cb_de_jure` victory clears it when it re-points the edge. Defeat: `gold_pct`, the lord's
  liege opinion −40, and the lord **a hostage at the liege's seat** for 90 days (the M9
  hostage-as-guest residency), ransomable. AI vassals do not seek independence in v1.

## 11. The Military book (J) — Opus/Sonnet UI

`MilitaryPanel.ts`, a two-page `ModalFrame` book like the Economy book, key **X** and the HUD
tab (the dimmed slide-out retires; its summons chips move in; `WarBar`/`WarField` stay).
Payload `GET /api/military/book` (one endpoint, sentences for war score, numbers for people).

1. **The Muster Roll** — people (total, by job, with the steward's target sliders as chips),
   the levy pool and what a full muster would raise, companies (hire / disband / drill), war
   works (link to the Economy works flow), the retinue (the Arms leaf moves here; the Economy
   book keeps a one-line pointer).
2. **Claims and Causes** — claims held (kind, on whom, expiry, heard?), missions running (officer,
   days left, cost), lawful causes today, the "Put it to the council" and "Send the herald"
   chips, the declaration composer.
3. **The Wars** — active wars as cards (score sentence, host whereabouts, siege sentence, the
   terms sought), offer-terms / sue / capitulate, prisoners, truces; the church block and the
   mercy toggle live in **persistent containers of their own**, rendered whether or not a war
   card exists (the peacetime early-return bug of `HUDBar.ts:1602-1612` is not carried over).
4. **The Realm** — titles held and their governors (name / recall), the liege, the duchy and
   kingdom progress sentences ("you hold three of the seven counties of Harrow"), the
   independence motion, the petition letter.

A **Wars map tint** (belligerents, claims) is a stretch goal, listed in OPEN_ITEMS if not built.

## 12. Seam facts (verified by Gemini read b10, 2026-10-12)

1. **An NPC duke or king holds NO Count title.** Every county title has its own placeholder
   Count (`generate_rulers.py:144`); the duke is merely anchored at the seat fort
   (`_seat_for`, `:73`). So a realm title's `military_strength` today (1,000–4,000 /
   5,000–20,000) is pure abstraction with no county behind it, and §4's household figure
   replaces it cleanly: nothing is orphaned. Realm power becomes the sum of the counties — a
   true feudal pyramid.
2. **The finance sweep already runs per county title**: render (`finance_engine.py:544`) and
   works (monthly `finance_sweep.py:149` block, weekly `:322`) once per Count title held;
   retinue, policy and loans once on the holder's top title (`is_top`, `:149`). Governors therefore need no sweep restructuring; the
   governor multiplier hooks into the per-county render step.
3. **`WarNode.attacker_title / defender_title`** (`war_engine.py:204`) are written from
   `atk_top / def_top` (`:776`); `_evaluators` (`:682`) lists Kings and Dukes only and
   `_evaluate_realm` (`:699`) bars civil wars. A count as belligerent needs `_evaluators`
   untouched (AI counts stay passive, v1) and `_player_belligerent` + the `WarNode.private`
   flag (§8). **`stance`** (`:2741`) climbs `DE_FACTO_VASSAL_OF` up to 6 hops and strips
   `title_` to get a kingdom LOCATION id — an independent county's top would yield a county
   location, which never matches a kingdom border, so its borders simply never close. Accepted
   for v1 and noted in OPEN_ITEMS; the fix is to map a top title to its `CAPITAL_LOCATION`'s
   realm polygon. `realm_top` (`:360`) already returns a liegeless title as its own top, so
   deleting the edge (§10) is legal state the engine understands.
4. **Unrest** is `finance_state['unrest'][count_tid]` 0–100: harsh tax +3/mo, squeeze +10,
   geld +8, tallage +15; customary −1, light −3, alms −1/−2. Thresholds: ≥ 40 bars tallage,
   ≥ 50 render ×0.9, ≥ 70 theft cases, ≥ 85 render ×0.5 and riots (`finance_policy.py:74, 283`).
   The design's unrest effects (§3 larder failure +5, §10 ungoverned +2) use the same store.
5. **Residency**: `generate_rulers._move_household` (`:795`; repoints `LOCATED_IN`, sets
   `home_id`, moves bound servants) + `matchmaking._relocate` (`:240`; drops the old
   `SLEEPS_AT`) + `move_engine.place_npc` (`:1121`; syncs the live dict) are the template for
   `appoint_governor`'s move. The new bed is left for the schedule model to allocate.

## 13. Pacing (×4) — the day face and the month face

| mechanic | span | day face | month face |
|---|---|---|---|
| job drift | 5 %/month toward target | steward's word when a pool crosses a target | render / works lines |
| fabricate / forge / sanctify | 90 / 45 / 60 days | officer chip "how goes it", tiding on success | mission cost line |
| war works | 4–6 weeks | the work's weekly tiding (exists) | upkeep line |
| council | one sitting | the proposal chip | — |
| herald | 1–3 days | the defender's answer letter | — |
| muster → march → siege | 21 d + march + weeks | host sentences, ride-to chip | upkeep line |
| war | ≤ 540 d, broke 180 d | score sentence | — |
| duchy claim | checked monthly | tiding "you hold half of Harrow" | — |

## 14. Build plan — who builds what

**Gemini (mechanical, one concern per brief, named lines, stop rules):** WORKS entries and
`military_adders` keys; `MOTION_KINDS` + `apply_decision` branches for `press_claim` /
`press_independence`; the six `LIMIT 1` sites → `primary_seat`; `POST_BIRTH_MIGRATIONS`
columns (`LocationNode.people STRING DEFAULT ''`, `Character.governs STRING DEFAULT ''`,
`TitleNode.independent_since INT64 DEFAULT 0`, `WarNode.private BOOLEAN DEFAULT false` — every
string column with a default, Kuzu law 10, and every node-creation site passes the new string
columns); the revision-7 doctor skeleton; the generator's settlement count and the
first-settlement-full / extra-towns-half render rule; `tolls.title_chain` stop; the
`_mirror_vassalage` skip; HUD slide-out retirement; `OPEN_ITEMS` edits.

**Sonnet (modules as NEW FILES with a probe each, the Finances II pattern):** `manpower.py`
(people, jobs, growth, the facade sync, deduct/restore/grow) + `manpower_probe.py`;
`officer_missions.py` (+ the audit facade) + `missions_probe.py`; companies in
`finance_military.py`; `titles.py` (`transfer`, `appoint_governor`, de jure claim check) +
`governor_probe.py`; `cb_independence` + the private-war flags in `war_catalog`; the
`/api/military/book` payload builder; the declaration instrument minting + `_instrument_effect`
answer branch (spec'd to the line).

**Opus (orchestrator, in context):** every prompt (the lord's declaration, the defender's
answer, the king's charter, the officer's report line, the marshal's vote directive); every
Kuzu query in `war_engine.py`/`death_engine.py` (trap files); the `_player_belligerent`
rework and the stance change; the integration pass; the audits; the full probe suite once
before merge. **Opus agent:** `MilitaryPanel.ts` (UI).

**Phases** (each audited against `git diff --stat` before the next): A people + facade →
B companies + war works → C missions + claims → D council motion + declaration instrument →
E private wars + independence + peace terms → F titles door + governors + duchy claim → G the
Military book → H migration doctor, generator, pacing re-certification, OPEN_ITEMS.

**Probes**: new `manpower_probe`, `missions_probe`, `governor_probe`; `war_probe` gains a
section for private wars / independence / usurpation and re-asserts pacing; `works_probe`
covers the three war works; the Finances II probes must stay green (render rebalance).

## 16. The v1 review, folded in (Gemini adversarial review, 2026-10-12)

Blockers, all accepted: (1) `_mirror_vassalage` at boot would undo independence →
`independent_since` (§10); (2) the weekly facade would overwrite deducted banners and
demobilize would duplicate men → facade = pool − away (§4); (3) a declaration waiting on the
fuse left `war_ref` dangling and the tops un-busy → the ultimatum WarNode at Seal (§7); (4) the
finance month's blind blob writeback would discard war-engine people writes → own column (§3);
(5) private wars would muster 100 % of both counties and serve the defending player no summons
→ 0.70 and a summons (§8); (6) dividing the render constants fails probe_finances K → per-county
first-full/extra-half (§3). Majors: companies excluded from the levy pool; the `mil_cap`
snapshot made dynamic and the probe assertion rewritten; deeds from `titles.transfer`
post-commit; `war_catalog` taught the new claim kinds; `tolls.title_chain` stops at an
independent title; company wages on their own line. Minors: behavioural marshal directive;
`governs` with a default; `move_engine` path; realm titles refreshed weekly; church/mercy in
persistent containers. Fact errors corrected in §1.5, §5, §10, §12.2.

## 17. The user's amendments (2026-10-12 night) — APPROVED, build started

1. **The liege sits out and never leads a battle** — this engine is not for that. But **the
   lord himself may ride to the front**: the July witnessed field (Tier A, §1.3) arms when the
   player stands in the goal county on a campaign day; v3 brings it to parity for the lord's
   OWN wars (he is a belligerent ruler, so the summons gate does not apply — the field's
   witnessable test treats a `WarNode` whose attacker or defender is held by the player as
   Tier A outright) and adds the **"Ride to the host"** chip (page 3) that plans a route to the
   goal county through the existing route planner. The host still marches itself.
2. **Wars are fought with small armies.** Build the war buildings and the unit kinds as
   **tables with room to grow**: `finance_works.WORKS` gains the three war works; `COMPANY_KINDS`
   is a table `{kind: {size, wage, edge, needs_work, label}}` (spears, bows, horse in v1) read by
   `resolve_battle` through one `company_edge()` call, so a fourth kind is a row, not a branch.
3. **New worlds only** for the extra towns; old worlds count the people they have.
4. **AI lords do not fabricate claims or seek independence in v1** — the mission engine and
   `cb_independence` are written realm-agnostic (any ruler id), and OPEN_ITEMS records the two
   seams (an AI mission picker in the weekly evaluator; `_evaluators` widened to counts).
5. **The book**, as designed. 6. **Duchies by usurpation**, as designed.
7. **An Empire.** A lord who holds **two or more kingdom titles** may proclaim an empire from
   page 4: this is the one place a title is **minted** — `TitleNode {id: 'title_empire_<crc>',
   tier: 'Emperor', name: 'the Empire of <seat name>', gold 0, military_strength 0,
   succession_law = his kingdom's, polygon ''}` (every string column written, Kuzu law 10),
   `HOLDS_TITLE` to him, each held kingdom's `DE_JURE_VASSAL_OF` and `DE_FACTO_VASSAL_OF`
   pointed at it, `CAPITAL_LOCATION` = his primary seat's county. Every tier table already
   knows `Emperor` (`death_engine.TIER_ORDER`, `finance_model.HOUSEHOLD_TIER` and `SEED_REALM`,
   `castle_tier.TIER_BY_TITLE`, `noble_travel`), so the household, the castle tier and
   succession follow without new branches. Pacing: the AI evaluator stays King/Duke; an
   emperor's wars are evaluated as a king's (tier rank ≥ 3).
8. **Integrate into existing systems** wherever one exists: unrest, the finance sweep, the
   works contract, the audit's mission shape, the summons and instrument paths, the route
   planner, the deeds channel.

**Storage amendments after the Kuzu law-10 check (phase 0):** `people` lives in
`GameState.manpower_state STRING DEFAULT ''` (the `war_state` / `finance_state` pattern, one
writer, no county-blob race); the governor is a **`GOVERNS` rel** (`FROM Character TO
TitleNode, since_day INT64`), not a Character string column — a new string column on
`Character` or `LocationNode` would oblige every CREATE site in the codebase to write it;
`TitleNode.independent_since INT64 DEFAULT 0` and `WarNode.private BOOLEAN DEFAULT false` are
non-string and safe.

## 15. Decisions for the user (the design assumes the first option of each)

1. **Private wars inside the realm with the liege sitting out** (v1) — or should the liege be
   drawn in by opinion?
2. **Population and levy numbers shown as numbers** in the Military book (the war-score
   sentence law untouched).
3. **New towns for NEW worlds only**; old worlds get people counted from what they have (reroll
   policy) — or a doctor that sites towns into old worlds too (Voronoi re-siting; risky).
4. **AI lords do not fabricate claims or seek independence in v1** (pacing stays certified).
5. **The HUD war slide-out retires** into the book; `WarBar`/`WarField` stay.
6. **Duchies by usurpation of the existing de jure title**, never by minting a new one.
