# Realm Statecraft — plan v2 (2026-10-13; v1 + the user's answers + Fable's adversarial review)

## Context

Military Options merged today (643209f). The user wants to carry on: plug its gaps (no lesser peace,
a silent strength filter, no control of the host) and add a layer on top — a **Rulers window**
replacing the Realms tab, **knowledge tiers** for rulers, a **Council window** with skill-contest
**missions** both ways (embassies, spies, resident envoys), **marriage alliances** callable into wars
(CK3), **all diplomacy by courier**, and a **server-side ruler AI** (no LLM) whose traits decide how
each ruler spends, arms, wars, marries and makes peace. Built in **three merge waves**.

Facts this rests on (twelve Gemini reads + a Fable review with six more, 2026-10-13; JSON in the
session scratchpad `reads/`):
- **Distant rulers and their kin are traitless placeholders** (`generate_rulers.ensure_rulers`,
  `ensure_noble_matches`, `death_engine._mint_cousin`). Enrichment keeps pre-rolled traits
  (`main.py:13465`) but re-rolls `outlook`; `martial_of`/`stewardship_of` cache on first ask;
  `roll_personality(age, rng)` is pure and seedable. Only `martial` and `stewardship` exist as skills.
- **NPC realms decide nothing**: works/policy/military/loans/missions are `player_only`; no NPC
  waterfall or solvency clamp. `set_tax` and `manpower.set_target` already work for any title.
- **War engine**: one host per side; the weekly battle roll ignores position (`war_engine.py:720`
  "a pure PROJECTION"); the defender never moves and has no county; upkeep and the fatigue timers
  live only inside `_commit_battle`; battle steps are small (SD ≈ 3, `STEP_CLAMP` 13 rarely binds);
  ally banners can join a host mid-war through `contributions` (deduct/restore/`away_banners` all
  read it). AI has no peace logic. Typical war 90–120 days.
- **Map**: hosts drawn on the overworld as "A war host", fogged to the viewer's county + neighbours.
- **Knowledge**: people tiers exist (`familiarity.py`), nothing per title; `KNOWS_NAME` seeded to every
  noble. Four endpoints send raw ruler figures ungated (finding 9).
- **Marriage**: the player proposes only for himself; no arranged matches, no alliances; the letter
  `proposal` intent dead-ends in canned voice (`post_engine.py:1307`), and the whole
  `_understudy_reply` table is canned (finding 13).
- **Missions**: `officer_missions` is realm-agnostic, one mission per officer already
  (`start_mission` refuses a busy officer), `cancel_mission` exists (instant). Spymaster and
  chancellor are core offices.

## Decisions (user, 2026-10-13)

1. **Peace = EU4 priced terms on a 100 "demand" scale** (100 = full demands). Per the review the
   war LEDGER keeps its constants (a ×5/3 rescale would lengthen every war ~67 %); the player and
   the pricing read `demand = score × 100 / SCORE_CAPITULATE`. The ±100 clamp is then irrelevant to
   anyone. **Fatigue white peace at |demand| < 60** (user: "the old 60") = |score| < 36 in the ledger.
2. **AI rulers marry and ally among themselves**, with brakes; world gen marries the houses.
3. **A spy report is a dated snapshot** that goes stale.  4. **Three merge waves.**
5. **Liege at KNOWN.**  6. **The hierarchy and wars are public heraldry**; tiers govern figures and
   the person.  7. **Children may be betrothed** (CK3).  8. **Allied banners merge into the one host.**
9. **Every ruler gets traits at world gen; rolled is not seen.**  10. **Liege, vassal rulers and allies
   are always met.**  11. **All diplomacy rides the courier**, recalls included.
12. **Council window** for missions; **five skills**; every mission a contest of skills AND the
   relationship stats; **one mission per councillor**; standing duties; the AI sends missions too.
13. **Embassy visit AND resident envoys** (≤ 3 posts). Mission time = the road + ≤ 20 days' work.
14. **Map**: terrain-mode click still descends; political modes open the Rulers window.

## Laws every brief restates

Kuzu law 10 (every CREATE writes every STRING column; new columns `DEFAULT ''` / INT64); no LIMIT 1
without ORDER BY; set difference in Python; **one store** — new state in GameState JSON with ONE
writer module each; replay-safe keyed dice, monotonic month cursors; letters/deeds post-commit
(descriptors to `after_commit`); **NO CANNED VOICE** — offers and verdicts are instruments whose terms
are narration plus a model-written covering line or SILENCE, never `_understudy_reply`; **the war
ledger never learns where the player stands** (presence is read by HTTP and written as a dated fact);
**chips first** (see "Chips" below); never mint HAS_MET onto a raw placeholder; minor fence
(`contact_engine.romance_barred`, `ages.is_minor`); no example lines in prompts; agents run only their
own probes, Gemini none; Agent worktrees `git reset --hard <epic tip>` first.

## Chips — every action rides the existing chip machinery

From read L (2026-10-13). Chips exist in four families today, and every new action rides one of them —
**the same action, three distances**: face to face (talk), by letter (instrument), from a book.

1. **Talk — the handshake (A2).** `offer` token → the NPC's `reply_to_offer` accept|decline → the
   player's Take/Decline chips (`DialoguePanel.ts:4232`); walk and feeding already prove non-body
   offers (`handshake.py:456, :469`), and `reply_to_offer` needs no schema change. New gated
   **statecraft whats**: `propose_match`, `offer_alliance`, `offer_terms`, `call_to_arms`, settled by a
   new `handshake._settle_statecraft` (`handshake.py:411`); exempted from the body/romance/pose checks
   in `_execute_player_tokens` (`main.py:23683`) and from `isBodyMove`; offered only when the other
   party can bind his house (the ruler himself, his resident envoy or visiting embassy, his chancellor
   with a commission). NPC rulers and envoys offer them through a gated `statecraft_offers` act
   variant (`deed_menu.py:865`), never the unconditional `OFFER_WHATS`. The chip opens a small
   composer for its arguments (which kinsman, which terms) in `folioDeeds.ts`, the tile shape the
   command chips use. The orphaned `/api/player/propose` (no client caller) folds into
   `propose_match` (his own hand is one more choice of kin).
2. **Letters — instruments with answer chips.** Received letters are plain text today
   (`LetterPanel.ts:260`) and the summons' answer chips live elsewhere. New: an instrument carries
   `answers` (peace offer, match, alliance, call to arms, a caught spy's ransom demand), and ONE
   pending-answers list in `diplomacy_state` is rendered as `tp-chip`s in three places — the letter
   reader, the book card that concerns it, and the talk **Matters drawer** (where summons answers
   already sit, `drama_actions.py:103`, `_summons_answerable`). The summons is migrated onto the same
   list. One answer, wherever the lord meets it.
3. **Books — `tp-chip data-act`.** The Rulers and Council windows use the books' existing pattern
   (`act()` helper, armed two-step chips, inline notes) and post to ONE new server dispatcher,
   `statecraft_api.act` (the `military_act` shape), which also answers pending instruments. Host
   orders stay on the Military book's war card; missions move to the Council window.
4. **The war field** — at the front, host orders are `WarField.ts` choice chips through
   `/api/war/field/act` (immediate: he is there).
- **Not the wheel** — `wheelMenu.ts:9` "THE WHEEL IS YOUR BODY"; statecraft never goes there.
- A caught foreign spy is a pending answer (hold for ransom / release / expel); taking it to the moot
  uses the existing moot chips (`main.py:17829`).
- Out of scope, logged in OPEN_ITEMS: the never-built creditor chips in talk (Finances II P6).

---

## WAVE 1 — War: temperament, priced peace, honest counsel, orders by courier, the map

### 1.0 Gate first: a measured baseline
Before any edit, `war_probe` gains a **simulated-decade assertion** (mean days declared→ended,
wars/yr, white-peace share) certified on the current code; every later change stays within ±15 %
(the existing band test is closed-form and cannot see battles or peace).

### 1.1 Temperament (new `backend/db/temperament.py`)
- **One door `temperament.roll_for(conn, cid, age)`**: seeded `random.Random(crc32("ruler-traits|"+cid))`,
  `roll_personality` + hidden traits (`household_generator._seeded_roll` shape) + a rolled outlook
  with `Character.outlook_rolled INT64 DEFAULT 0 = 1`. Called by `ensure_rulers` and
  `ensure_noble_matches` for every soul of a ruling house, by `death_engine._mint_cousin`, by any path
  seating a soul on a title with an empty sheet, and by the **rev-8 doctor** (existing worlds only —
  forged worlds stamp the revision at birth, so the mint paths are what new worlds rely on). The
  doctor also resets cached skills and re-runs `first_glance` for ruler↔ruler pairs (trait-blind
  FEAR/ATTRACTION today, OPEN_ITEMS:560).
- The `pre_vis` branch (`main.py:13465`) keeps the DB outlook **only when `outlook_rolled = 1`**
  (staff and officers keep re-rolling, as today).
- **Nine AI values** −100..+100 from one trait table (boldness, compassion, greed, honour,
  rationality, sociability, vengefulness, zeal, ambition) + the admired `values` at half weight +
  outlook at quarter weight on boldness/ambition + a keyed jitter `h01("temper|cid|axis")×20−10`, so
  no axis is flat (the review simulated the bare table: 2 of 9 axes non-zero on average).
  `archetype_words(vals)` with a fallback vocabulary.
- Rolled is not seen: the player learns traits only through the existing dossier gate.
- Closes OPEN_ITEMS:27 (`_ultimatum_yields` reads boldness/honour).

### 1.2 Priced peace (new `backend/db/peace_terms.py`)
- **Demand scale** `demand = score × 100 / 60`; the ledger is untouched except the fatigue literal
  (`war_engine.py:2496` → |score| < 36) and `_upkeep_quote` gets `max(0, …)` (finding 15: a negative
  NPC treasury currently ADDS gold back).
- **Terms, priced in demand**: the cause's main term 75; vassalage instead of the title 45; gold
  5 per 10 % of their treasury (max 25); release prisoners 10; renounce the claim (defender's term)
  30; white peace 0. One table; `allowed_terms(war, side)`.
- **The player offers any basket** priced ≤ his demand (or concedes when behind), as an instrument by
  courier (1.4). AI acceptance on the arrival day: `price ≤ −their_demand + patience − pride`,
  `patience = 20 × min(1, age/540)`, `pride = (boldness + honour)/10`, keyed refusal dice.
- **The AI offers to the player** only at demand ≤ −60 or after its goal fort fell — a letter with
  accept/refuse chips. **AI-vs-AI wars keep today's end rules in wave 1** (pacing); priced peace
  between AIs is a wave-3 ruler-AI decision, admitted only inside the 1.0 band.
- `_make_peace` gains a `terms` override (OPEN_ITEMS:24). `sue_for_peace` = offer white peace.

### 1.3 Honest counsel
- The player's lawful causes no longer hide weak targets (the AI keeps `MIN_STRENGTH_RATIO`, shifted by
  boldness). Bands add **"we are likely to lose"** and **"we would be cut to pieces"**. One helper
  `perceived_ratio(conn, viewer_top, def_top)` read by `lawful_causes` AND
  `council_division.table_facts` (truth in wave 1; the knowledge tier in wave 2).
- The planned "brawling vassals" liege opinion −10 on a private war.

### 1.4 Orders, contact, the relief march, the courier (Opus agent; `war_engine`)
- **Orders** in `HostNode.detail.order = {kind, target_loc, stance, issued_day, effective_day}`:
  advance (chosen enemy fort), hold, withdraw (home), relieve (defender), stance seek/avoid.
- **Contact is a LEDGER predicate**: Tier A = attacker invested OR a relieving defender arrived;
  Tier B (AI-vs-AI, positionless) = invested, unchanged. `_campaign_week` splits into an
  **always-run weekly step** (upkeep, broke flags, fatigue timers) and a **contact-gated battle roll**.
  `withdraw` clears `invest_day`/works/setback and camps at home; `hold` still pays upkeep. Defaults
  must reproduce today's numbers inside the 1.0 band (the first battle today fires at muster —
  measure, then decide whether pre-contact skirmishes keep a reduced roll).
- **Courier**: the HTTP layer reads the lord's position with `rider_fog.viewer_county` (journey-aware;
  `war_field._player_county` lags on the road) and writes `effective_day` = today if he is in the
  host's county, else today + courier days over the route. The daily path reads only that date.
  **"Take command"** is a chip writing `detail.command_claim = {cid, day}` before muster day; muster
  reads the fact.
- **AI hosts use the same orders** (wave 1: the defender's relieve-or-hold by boldness and perceived
  ratio; wave 3: full temperament policy).
- Book page 3: the host card shows the order, the allied banners in it (wave 3), the courier ETA or
  "at your side".

### 1.5 The map (`rider_fog.py:293, :340`)
- The player's own host always shown, named ("Your host under Sir Ralf — marching on Dunholm"), route
  shown. Enemy hosts fogged; a fresh spy report reveals them 30 days. Allied banners appear in the
  host's label, not as separate markers (one host per side).

### 1.7 War is a deed — the wronged and the glad (user, 10-13); "Demand fealty"
- A declaration is recorded in the **Deed store** (`backend/db/deeds.py`, the one record of what was
  done) as a new statecraft kind `declared_war` (doer = the attacker ruler; involved: the defender as
  victim, a claimant as partner when the war presses someone else's claim) — post-commit (deeds are
  never recorded inside a war transaction). It also answers OPEN_ITEMS:20 (the deeds channel growing a
  title kind; `titles.transfer`'s descriptors can follow the same door later).
- **Reactions by stake**, through `deeds.stake_of` / `deeds.react` (today shameful deeds only, and only
  downward) grown a GLAD side: **wronged** — the defender ruler (−30 × vengefulness factor 0.5–1.5),
  his close kin (spouse, children, parents, siblings −15), his allies (wave 3, −10); **glad** — anyone
  who stands to gain: the claimant whose claim the war presses (+20), anyone holding a `CLAIM_ON` the
  goal title, kin included (the brother who wants his brother's throne is glad, not wronged), and
  rulers who hate the defender (IS_RIVAL, or opinion of him ≤ −40: +5..+10 toward the attacker).
  **Vassals are not touched** (user). A soul with both stakes takes the stronger. Every term is scaled
  by the cause: **just** (de jure claim, succession claim, independence, holy war against the
  excommunicated) ×0.6, **unjust** (border raid, fabricated claim, demand fealty) ×1.4. One-off moves
  of the existing regard edges (as every opinion bump in the engine today), for AI wars too. The
  knowers are the bounded set with a stake (no world-wide scan); they learn it `letter` (the herald).
- **"Demand fealty"** — a new cause in `war_catalog`: valid against a NEIGHBOUR (shared border), not of
  the same realm, not already your vassal, when your perceived strength is ≥ 2× theirs; main term
  `transfer_de_facto` (they keep their title and become your vassal); unjust (×1.4) and every ruler
  bordering the defender learns it as a bullying (−5). Player-usable in wave 1; the AI's `base_p` stays
  0 until the wave-3 ruler AI picks it by temperament (ambition, boldness) inside the pacing gate.

### 1.8 SUPPORTS — the glad side of every deed (user, 10-13; OPEN_ITEMS:91)
- **Foundation (built with 1.7, general to every deed kind):** a `beneficiary` role on the deed; a
  SIGNED `deeds.stake_of` (wronged negative as today, glad positive) read by every caller; `react`
  raises a glad knower's regard of the doer; `witness_choice` for a glad knower never presses or
  tells, and leans silent/leverage. War's claim/rival rules are its first user.
- **The rest of the SUPPORTS design** (plans/finances-2-money-means-something.md, end): beneficiaries
  **swear for the accused** on the compurgation rail (`justice_engine.canvass_oath / oath_answer`); a
  **`gift` deed** that makes beneficiaries (a steward feeding the chamberlain and chaplain from his
  skim); the chancellor's audit reads `support_mod` (already plumbed, 0 today) = the supporters the
  auditor owes; the council's `dismiss_officer` division counts supporters; the lord's counter is to
  court the supporters first. A phase at the end of wave 1, after 1.7 merges.

### 1.9 The war card shows the war (user, 10-13: "show this kind of progress… the max timer… the ratio")
- **The tide**: a tug-of-war bar on the demand scale (−100..+100) with the white-peace band (|demand| <
  60) shaded and the two capitulation ends marked; the score sentence stays as its caption. A bar,
  not a printed number (the war-score law), and the same scale the terms composer already prices in.
- **The war's clock**: "Four months in. If neither side is clearly ahead by <date>, the war ends in a
  white peace" — the fatigue date (540 days; 180 once a side is broke, and the line says which side is
  broke), and the muster/march/siege stage.
- **The balance of banners**: two facing bars from `perceived_ratio` — truth today; in wave 2 fogged by
  the knowledge tier ("we cannot count them") — with the marshal's sentence. Hosts stay bands, never
  counts.
- **The edge, in words**: what is helping and hurting each side this week, from the battle model's own
  inputs (commander's skill, knights, drill, companies and war works, defending ground, a relief,
  blessing, oration, the lord's presence, a broke chest) — "Ours: Sir Ralf commands well; the banners
  were blessed. Theirs: they hold their own ground." — so the lord sees what he can change. Our side in
  full; the enemy's only as the knowledge tier allows (wave 2; today the enemy's commander and ground).

### 1.6 The Letters window — overhauled to the parley window's standard (Opus UI agent)
(user, 10-13: "make it look as good as the parley window"). Today `LetterPanel.ts` (296 lines) is a
composer and a plain-text reader (`openReader`, `:260`) — no correspondence view, no answers.
- **Look**: built from the parley window's own visual language (`DialoguePanel.ts`, `style/folio.css`
  tokens — parchment, portraits, type scale, the chip style), not a new one; checked side by side with
  the parley window in look-bench screenshots before it is called done (memory: verify scenes
  visually). It is the style the Rulers and Council windows (2.3) then follow.
- **Left page — the correspondence**: threads by correspondent (portrait, name, title, knowledge-tier
  chip once wave 2 lands), unread seals; pinned at the top **"Awaiting your answer"** (the
  pending-answers list, Chips §2) and **"On the road"** (your letters and instruments riding, with
  the day they arrive; a recall's rider; a herald under safe-conduct).
- **Right page — the thread**: personal letters as written pages in the sender's hand; **instruments
  as sealed documents** — the house seal, the terms as narration, the covering line (model-written,
  or none), and the **answer chips** in place.
- **The composer**: recipient picker (search; known rulers first), then *a letter* (today's intents,
  the 600-char body, the light/editor rules unchanged) or *an instrument* — peace terms, a match, an
  alliance, a call to arms, orders to the host, a recall, posting an envoy — each opening the SAME
  argument composer the talk chip uses (one component shared with `folioDeeds.ts`). The courier's ETA
  is shown before sealing.
- **Server**: one payload `GET /api/letters/book` (threads, pending answers, on the road) on
  `post_api.py`; sending stays on the existing `post_engine.create_letter` / instrument path; answers
  post to `statecraft_api.act`. The physical post rules (the nook, the courier trip, closed borders
  vs safe-conduct) are unchanged.

**Wave 1 probes**: the 1.0 decade gate; `letters_book_probe` (threads, pending answers, on-the-road
ETAs, no figure above the tier); `temperament_probe`; `peace_terms_probe`; `host_orders_probe`
(courier vs presence via a journey fixture, contact, relief, withdraw clears the siege, hold pays
upkeep); `war_probe` literals updated. HTTP smoke `war_orders_scenario`.

---

## WAVE 2 — Knowledge, the council, missions, the dungeon, the Rulers, Council and Prisoners windows

### 2.1 Realm knowledge (`realm_knowledge.py`, `GameState.knowledge_state`)
- Per **title**, realm figures split from the person; effective tier = max(natural, earned, fresh
  report). Natural: UNKNOWN by default; **KNOWN** — bordering rulers (`BORDERS`), rulers in his de
  jure duchy, his liege, anyone met; 2–3 "spice" realms keyed `h01("spice|{player_id}|{tid}")` from
  merchant-train partners (`cargo.origin_county/dest_county` → `tolls.county_title`); **REAL** — his
  titles, de facto vassals, allies (wave 3).
- **Met by station**: liege and vassal rulers HAS_MET through the enrichment door first (wave 2),
  allies in wave 3.
- **What shows**: UNKNOWN — name, title, the public hierarchy, wars (heraldry), basic family tree
  (shape). KNOWN — army band, wealth band, exports (`produce_of_county`), alliances, temperament words
  once the person is known. REAL — levy pool, companies, knights, treasury, renders, unrest, works as
  numbers; **hosts as bands even at REAL** (`war_api.py:5`).
- **Faith on the realm sheet** (user, 10-13): the title's **state religion** (`STATE_RELIGION`) is public
  heraldry (UNKNOWN tier up), shown at every level of the tree (a county's, its duchy's, its
  kingdom's — a heretic count under a pious king reads at a glance). At KNOWN, the **folk's faith**
  as a sentence ("mostly of the Old Way, a few of the Church"), derived from the county's named souls'
  `FOLLOWS_RELIGION` (a sample — the people blob has no faith), and the faith's fervour as a word;
  at REAL, the shares. A **faith map mode** (a fifth mode beside kingdom/duchy/county in
  `OverworldTier`/`politicalPaint`, coloured by state religion) is a stretch goal of 2.3.
- **One gate `may_see_figures(viewer, cid)`** applied to every ruler-figure field in
  `/api/character-sheet`, `/api/inventory`, `/api/room` tier 2, the dossier's `show_ledger`
  (trust ≥ 50 no longer opens a ruler's treasury), and `overview()` truces; non-rulers unchanged.
- **The gate also covers** (Argon F1): `/api/room` tier 1 AND tier 2 ruler `military_val`/`gold_val`
  (`main.py` ~20614-20624: a met ruler's "≈ 450-550" band midpoint is his exact count), the dialogue
  prompt's ruler facts (`main.py` ~4788), the war card's "their chest is empty"
  (`war_view._broke` for the OTHER side, in `_clock` and `edge_view`), and `peace_terms.allowed_terms`
  (~229): below REAL the gold indemnity is ALWAYS offered (the settlement already caps it at what they
  hold) so its absence never tells the player their treasury is empty.
- A report is REAL dated `day`, KNOWN "an old report" after 360 days; on succession realm figures stay
  and the person resets. `/api/player/realms` retires.
- **`perceived_ratio` is gated for the PLAYER only** (Argon F2): the AI callers
  (`host_orders.ai_relieves`, the evaluators) keep the true ratio. For the player's own war title:
  UNKNOWN → None ("we cannot count banners we have never seen"); KNOWN → the midpoint of its counsel
  band (2.0 / 1.35 / 1.0 / 0.65 / 0.35), so `counsel_for`, Demand fealty's 2× test and
  `war_view._balance` see a band, never the float; REAL → the dated report's ratio (live for his own
  titles, liege and vassals).
- **The family tree's SHAPE is public for every titled soul** (Argon F3): `character_dossier`
  (`player_api.py` ~4460) and `character_tree` (~5275) open `shape_only` for a title holder at tier 0;
  names stay behind kin/intimate/REAL.
- Merchant-train contact resolves its realms with `WarContext.realm_top(tolls.county_title(...))`
  (there is no `manpower.realm_top`; Argon F4).

### 2.2 The council: skills, contests, standing duties, missions both ways
- **`skills.py`** — diplomacy, intrigue, learning join martial and stewardship (`Character.<skill>
  INT64 DEFAULT -1`, lazy, deterministic, traits + roles); `skill_of(conn, cid, name)` fronts all
  five. Seats: chancellor diplomacy, spymaster intrigue, chaplain learning, steward stewardship,
  marshal martial.
- **Skills on screen** (user, 10-13: "can you see the martial skills of characters somewhere?" — today
  nowhere): the **dossier** gains a skills row (all five, a word + the 0..20 number, CK3-style:
  "Martial 14 — a seasoned soldier"); the **Council window** shows each seat's own skill; the **Rulers
  window** shows the ruler's; the war card's edge words (1.9) name the commander's. Gated like traits:
  known by station for the lord's kin, council and household (familiarity tier 2 "given"), and for
  anyone else learned as `KNOWS_FACT` keys (`skill_martial`, … — the key, never the value): seeing
  him command in a battle the lord witnessed (martial), an embassy (diplomacy, and the ruler's
  others at the chancellor's skill), a spy report (intrigue, martial), serving on his council or
  sitting a moot he chairs. Unknown → "Unknown to you", as the dossier does today.
- **Every mission is a contest**: `base + (officer skill − counterpart skill)/40` + relationship terms
  — the target ruler's **opinion, trust, esteem, fear, attraction** toward the lord (each where it
  applies; trust also lowers spy discovery) and the officer's own opinion/trust of the lord (a
  despising spymaster may get himself "caught", keyed betrayal at opinion < −40). One table in
  `officer_missions.py`; the window shows odds as words.
- **Mission time = the road** (real `noble_travel` route, mounted) **+ the work** (embassy 10–20,
  spy 12–20 days, shorter when skilled). The officer is off the board while away.
- **One mission per councillor** (player and AI). **Standing duties** when home: the spymaster
  watches the court (foreign-spy check full strength only then), the chancellor keeps vassals sweet,
  steward/marshal as today, the chaplain a small piety tick.
- **Recall by post**: `cancel_mission` becomes a courier instrument (instant only while the officer
  is still in the lord's county); the mission runs on until the rider arrives; no refund.
- **spy_on_realm** → dated report; **caught** → held at their court (`PRISONER_OF`, ransom path),
  their opinion −20, a rumour, the seat empty. **embassy** → opinion +10..+20, KNOWN 2 years, person
  facts, alliances, a proposal bonus.
- **Resident envoys** (≤ 3; `diplomacy_state.envoys`, created in wave 2): a household soul posted as a
  guest at their seat (`noble_travel` guest stay), monthly stipend line, keeps the realm KNOWN, sends
  news by courier (model-written or silent), hand-delivers proposals (bonus, no outbound leg),
  expelled on war or opinion < −40, recalled by post. The AI posts envoys too.
- **Where the contest runs** (Argon F5): a mission resolves in `officer_missions.daily_step` at its
  `due_day` (post-commit, after `_run_month`), as the claim missions already do. `month_step` stays
  the waterfall charge only. Every graph or letter write of a result happens there or later.
- **An officer away is away** (Argon F6, a LIVE bug today: `council_session._away_cids` asks
  `noble_travel` for `travelling_cids`/`away_cids`/`abroad_cids`, none of which exist, so an officer
  on an errand still sits at council): `noble_travel.away_cids(conn)` = journey travellers + guests
  of `noble_visits` away from home + `officer_missions` officers on the road or at work. A mission's
  guest stay carries its `mission_id`: `noble_travel.daily_pass` never auto-returns it, and it does
  not count against `MAX_ACTIVE_TRIPS`. `diplomacy.where_is` gets a locator for an officer on a
  mission (where he is on the road or at court, so a recall's fuse is honest). `cancel_mission` sets
  `state = "recalling"` (a second Recall is refused) and the mission stops rolling; the arriving
  instrument turns him for home.
- **A caught officer** (Argon F7) is `PRISONER_OF` the captor's TitleNode, held in THEIR dungeon (2.4).
  The player gets a `ransom_officer` instrument by courier with answer chips (Pay / Leave him), paid
  from the lord's treasury. `WarContext.realm_of_character` and `_send_captive_home` fall back to the
  realm the officer SERVES (his council seat's title) when he holds no land.
- **The AI sends missions** through the same door (spies incl. on the player, embassies, fabricated
  claims — OPEN_ITEMS:16 — sanctified causes). **At the player's court**: weekly foreign-spy check →
  a tiding with chips (hold for ransom / release / expel); a foreign embassy arrives as a guest in his
  hall and makes its proposal in person.

### 2.3 Windows (one Opus agent, one style)
- **RulersPanel.ts** on R (the Realms tab becomes a button): left page the realm tree (de facto, de
  jure dotted, tier chips, filters); right page Ruler / Family (`FamilyTree.ts`) / Diplomacy /
  Intelligence. Map: political modes 2–4 click → this window; terrain mode keeps descent; a "Ruler"
  link on every realm hover label.
- **CouncilPanel.ts** (the HUD Council tab becomes a button): each seat — holder, skill, regard,
  task, days left, odds word, standing duty — with the seat's mission chips. Rulers window and the
  Military book open it at the right seat.
- **The map click** (Argon F8; user, 10-14): the intro leaves the map in a POLITICAL mode
  (`OverworldTier.ts` ~672) and a terrain click is today's only way into a county in every mode
  (~529-537). User: "Clicking should show the ruler, but there should be a show county button. Ride in
  doesn't work here as really you should select a tier 3 or 4 map object like a fort, city, or POI to
  ride to, not the county generally." So: a click in a political mode opens the Rulers window at that
  realm; the window's realm card carries a **"Show the county"** chip that VIEWS it (the same
  `ctx.goto('county', ...)` descent the click makes today — the lord does not move); travel is chosen
  on the county map by picking a fort, city or POI. Terrain mode keeps the direct descent. The county
  map must let every node be VIEWED as well as travelled to (user, 10-14: "I want to be able to view
  them without travelling there too, like cities and towns") — a regression under investigation,
  fixed outside this epic if it is small.
  `/api/rulers/{id}` accepts a TitleNode id OR a County/Duchy/Kingdom LocationNode id.
- **Tests that pin the old tabs** (Argon F9): `game/test/hud-probe.spec.ts`,
  `game/test/portrait-probe.spec.ts` and `look_bench.mjs` (~1329) click the HUD Council/Realms tabs and
  count `.hud-row .hud-portrait`. They are updated to the windows in the same phase, never deleted. The
  **Liege card** (`HUDBar.ts` ~1452-1474) moves into the Council window. The Military book's own
  mission form (`MilitaryPanel.ts` ~734-795, hard-coded to the three wave-1 kinds) is replaced by a
  chip that opens the Council window at the right seat.
- **The letter's instrument composer** (Argon F10; the hook `LetterPanel.instrumentComposer`, `:191`,
  `:912`, exists since 1.6): an instrument chosen there is SENT by the instrument's own door
  (`statecraft_api.act`, or `military_act` `declare` with the cause's terms), never ALSO by
  `lettersSend` (one letter, not two); peace opens the same priced-terms composer as the war card.
- Endpoints `/api/rulers/index`, `/api/rulers/{tid}`, `/api/council/book`, and ONE action
  dispatcher `statecraft_api.act` for both windows and every pending answer (see Chips).

### 2.4 The dungeon — prisoners, CK3-style (user, 2026-10-14)
What exists (Flash reads P/R, 10-14, verified): war captives are `PRISONER_OF (Character → TitleNode,
war_id, since_day, ransom)` written by `war_engine._capture` / `war_field.field_captured`, held as
guests at the captor's `Fortification` (not in a cell); ransom is INSTANT (`ransom_demand`, `set_free`,
`pay_own_ransom`); the castle has a `gaol` room (`castle_grammar/catalog.py:139`, a locked iron gate)
that the justice system uses for sentenced commoners (`gaoled_until_day`, `crime_actions._escort_to_gaol`,
`tick_engine._gaoler_round`); faith doctrine lives in `religion_catalog` (`human_sacrifice` true for two
faiths, `concubine_cap`); `religion_mechanics.take_concubine` / `can_marry(as_concubine=True)` /
`marriage_capacity`; `religion.follow` converts; there is no escape mechanic; prisoners are listed only
as two chips in `HUDBar.renderWar` and the Military book's "Prisoners and hostages".

- **One store**: `PRISONER_OF` stays THE record of a soul held at a ruler's pleasure; a justice
  sentence (`gaoled_until_day`) stays a sentence. New per-prisoner state (cell, fates tried, the
  escape cursor, a banishment) lives in `GameState.dungeon_state`, ONE writer: new
  `backend/db/dungeon.py`. Every existing PRISONER_OF writer and deleter routes through it or calls it.
- **The cell** (user: the dungeon by default): a captive brought to the PLAYER's seat is placed in his
  castle's `gaol` room (the `_escort_to_gaol` machinery, door locked) — a real body the lord can
  visit and talk to (that is how rapport is built). House arrest (a guest chamber in the keep) is a
  chip, a courtesy. AI captors keep their prisoners at their seat as today (no interior until visited).
  **Trap**: `tick_engine._gaoler_round` lets out anyone in a gaol room without a sentence or hold —
  `PRISONER_OF` must count as a hold, or the gaoler frees every war captive at dawn.
- **The cell block and the gaoler** (user, 10-14: "If the dungeons need more cells... do feel free to tweak
  the castle's spawning design. Is there a gaoler role?"). Today every one of the ten castle
  architectures (`castle_grammar/arch_*.py`) hand-places ONE `gaol` room of about 3–4 × 3–5 m
  (`catalog.py:139`), behind a locked gate off the guard room, and no castle household has a gaoler.
  "Gaoler" is already a key-holding officer word (`door_locks.KEY_ROLE_WORDS`,
  `crime_actions.OFFICER_ROLE_KEYS`), and town lockups mint a Gaoler or Jailer (`placeholder_generator`).
  - The gaol becomes a **cell block**: the gaol passage (the gaoler's lodge) with separate CELLS off it,
    each its own room with its own locked door. About 2 cells for a tower or manor, 3–4 for the
    courtyard and multi-ward plans, 6 for a palace. A noble prisoner gets a cell of his own; commoners
    may share. The escort machinery (`crime_actions._cell_rooms`) and the gaoler round read every room
    whose role is `gaol`/`cell`.
  - **A gaoler in every castle household** (`household_generator` staff): he holds the keys, walks the
    dawn round (`tick_engine._gaoler_round`) in person, and is the man a prisoner tries to BRIBE (his
    greed and his regard of the lord move the escape odds).
  - **New castles only**: built castles keep their one gaol room (it holds several); no
    `castle_plan_version` bump (the reroll policy). Castle-look law: before/after screenshots of every
    architecture, shown to the user before merge; the cells furnished to the best tier's fidelity.
    Built by an Opus agent (visual work).
- **House arrest** (user, 10-14: "will they just get assigned to a guest room?"): yes. He is bedded in a free
  `guest_chamber` (every architecture has them; the same pool and test as `noble_travel._free_guest_room`,
  shared with visiting lords). He is CONFINED TO THE KEEP: he may move among the keep's rooms, but the
  gate watch turns him back and the idle engine never gives him a destination outside the castle (a new
  rule in the movement/destination code, owned by `dungeon.py`'s confinement check). No free chamber
  means he stays in his cell, and the chip says so ("every guest chamber is taken"). It costs him no
  health and no dungeon regard loss; escape odds are about 3× the cell's.
- **The dungeon bites**: monthly, a noble in the dungeon loses health on keyed dice (CK3) and
  −2 opinion of the captor; the lord's dread (FEAR_OF) rises a little among his court. House arrest
  costs neither.
- **The fates** — `dungeon.apply_fate(conn, captor_cid, prisoner_cid, fate, arg)`, the ONE door for the
  window, the council's decision and the AI:
  - **release** (today's `set_free`): his opinion +15, kin glad.
  - **ransom** — an INSTRUMENT by courier (replaces the instant `ransom_demand`): to his realm's ruler,
    or his closest landed kin when he holds nothing; answered on arrival (AI: greed, gold, how dear he
    is — heir, spouse, child count most; may refuse), with chips when the player is the one asked.
    The captor's liege still takes his third.
  - **execute** — `death_engine.kill(..., "execution")`.
  - **sacrifice** — only when the captor's faith has `human_sacrifice`; a rite, not an execution.
  - **take as concubine** — gates: the captor's faith `concubine_cap` > 0 and room under
    `marriage_capacity`; `can_marry(as_concubine=True)`; the prisoner an adult (`ages.is_minor` fence);
    never kin. **The STATUS needs no consent; INTIMACY STILL DOES** (user: "It's an offer, both have to
    say yes, I don't want rape in the game"): the concubine's bed is the existing consent gate,
    unchanged. A married prisoner's marriage breaks (`FORMER_SPOUSE_OF`; the spouse and kin wronged).
    **The reaction is model-judged** (user): ONE LLM call in the prisoner's own voice decides content /
    resigned / resentful from the rapport the lord built (OPINION/ATTRACTION/TRUST of him, raised by
    talking on visits to the cells), being married, low birth (a rise for some), faith and traits; the
    spoken line is model-written or SILENT, never canned; the verdict moves regard. The prompt is the
    orchestrator's (no example lines). The concubine leaves the dungeon for a chamber on the family
    floor (`household_generator` separate chambers).
  - **demand conversion** — he accepts by zeal (keyed dice); `religion.follow`; a refusal stands 90 days.
  - **torture** (user: "in the game, but I don't want it to be very visual") — NARRATION ONLY, one sober
    line, no pose, no scene, no 3D; health damage (the `flog` effect's Wounded); on dice against his
    boldness it yields either one secret he holds (a `KNOWS_RUMOR`) or a dated REAL report on his realm
    (2.1); a shameful deed.
  - **demand a price** — freedom for renouncing a claim (`CLAIM_ON`), ceding a title he holds, or
    swearing fealty (`transfer_de_facto`); he weighs it by ambition, boldness and days held.
  - **banish** — freed and sent to a distant realm's town; `dungeon_state.banished` bars him from the
    lord's court.
  - **recruit** — offered a place at court (Resident at the lord's keep) if his opinion and ambition allow.
  - **dungeon / house arrest** — the cell chip.
- **Every fate is a deed** (the 1.7/1.8 machinery, `deeds.stake_of`): wronged — the prisoner (alive),
  his spouse and close kin, his liege; glad — his rivals (IS_RIVAL or opinion ≤ −40), and for a
  sacrifice the zealous of the captor's faith. Scaled like war causes: a convicted traitor's execution
  is just (×0.6); a war captive's is tyranny (×1.4), and every ruler who learns of it fears the lord
  more. Deeds post-commit, bounded knowers only.
- **The council** (user: "could be a council meeting topic, or simply left to the player"): the window's
  **"Put it to the council"** chip queues a proposal with the structured spec
  `{kind: "prisoner_fate", cid, fate, arg}`; the division votes as for any motion; carried (or decreed)
  it settles through `finance_sweep.apply_decision`'s kind table (a new kind) into `dungeon.apply_fate`.
  `council_division.table_facts` gains the prisoner's facts (who he is, why held, his kin, the fate's
  faith gate). Or the lord decides alone.
- **Escape** (user: "bribing the guard, or picking the lock"; server DICE, since prisoners never reach
  the idle league): monthly keyed dice per prisoner, about 2% in the dungeon and 6% under house arrest.
  The METHOD is chosen by his means (a purse to bribe a gaoler, intrigue and boldness to pick the
  lock, kin with intrigue for help from outside) and moves the odds; the lord's spymaster at home on
  his standing duty (2.2) halves it. An escape is fixed NARRATION (a tiding), a deed against the
  lord's prestige, and the man **rides home as a real journey** (`noble_travel`, a fugitive until he
  arrives; user: "make sure they can get back home afterwards") — never a teleport.
- **The alarm and the search** (user, 10-14: "if the alarm is raised while they are still in the county, there
  should be a search chip available with a small chance of discovering them"): an escape is DISCOVERED at
  the gaoler's next dawn round (or at once when the method failed noisily). The tiding (and the
  Prisoners window) carries a **Search** chip from the alarm until he is home (user: "The chip can still be
  there, it just might be futile"); the player is never told where he is. The search can only find him
  while his `npc_escape` journey is still inside the captor's county (his position read when the search
  is made); beyond it the party comes back with "no trace of him", the same words as an unlucky search
  inside it. One search per escape, keyed dice `h01("search|<escape id>")`: about 15% base, raised by the captor's marshal's martial,
  lowered by the escapee's intrigue and by a head start over a day. Found → he is brought back to a CELL
  (never house arrest), an `escape_attempt` deed is recorded, and a bribed gaoler falls under suspicion
  (his regard of the lord drops; he becomes someone to question). AI captors search too, by temperament
  and their marshal.
- **AI captors** (wave 2: a temperament rule; wave 3's ruler AI refines it): monthly, post-commit —
  ransom by default (greed), execute when vengeful and wronged by him, release when compassionate,
  sacrifice or concubine only with the doctrine AND the temperament, and rare. **The player as a
  prisoner** is never executed, sacrificed, tortured or taken as a concubine (the justice law: the
  player is never hanged); an AI captor holds him, ransoms him by letter (chips) or demands a price.
- **Priced peace** (answers the open question): a basket without `release_prisoners` leaves them in the
  dungeon; the window is where their fate is then decided.
- **The Prisoners window** (`PrisonersPanel.ts`, the Opus UI agent, the Letters window's style):
  left — each prisoner (portrait, name and rank, held since, cell, worth, his kin), then the sentenced
  souls in the lord's gaol, read-only, linking to the Moot Roll. Right — the prisoner's card and the
  fate chips (two-step armed for anything irreversible; a gated fate says why it is unavailable),
  "Put it to the council", "Go down to the cells" (walks the lord to the gaol room). Opened from the
  Military book, the Council window and the war card. The old prisoner chips in `HUDBar.renderWar`
  and the Military book become a link to it (one door).
- **Argon's review of 2.4 (10-14), every finding decided** — these OVERRIDE the bullets above where they differ:
  - **D1 death** (blocker; verified: `death_engine` never touches PRISONER_OF): `death_engine.kill` and its
    startup audit delete PRISONER_OF; a post-commit `dungeon.on_death` drops `dungeon_state[cid]` and voids
    his pending ransom instruments; `prisoners_of_player`, `_send_captive_home`, `peace_terms._has_prisoners`
    and `_apply_term("release_prisoners")` skip the dead (no ransom for a corpse, no LOCATED_IN for one).
  - **D2 placement** (blocker): a captive at a materialised keep is anchored `LOCATED_IN` the keep
    STRUCTURE (the castle roster reads Structure presence only; `roster.fort_roster`), and placed in his
    cell / guest chamber in `main.character_locations`; PRISONER_OF joins `_gaoler_round`'s held set;
    `dungeon.room_overrides` merges into `tick_engine._castle_pass`'s overrides BEFORE role stationing, so
    a settle pass or a captive who holds an office at home never walks him to the hall or a station.
  - **D3 one door** (blocker): EVERY PRISONER_OF write and delete — `_capture`,
    `_apply_term("release_prisoners")`, `war_field._captivity_begin`, `captivity_release`, `_apply_save`,
    `pay_own_ransom`, `set_free`, `ransom_demand` — goes through `dungeon.capture` / `dungeon.release`.
    Capture snapshots `home_loc` and his liege title into `dungeon_state` (a landless knight still goes
    home; `realm_of_character` is None for him). Release evicts him from `character_locations` and orders.
    **The player's own captivity keeps its 30-day cap** (the captor's patience: the player is never held
    for ever) and his "Pay your own ransom" chip, which now pays the captor's DEMANDED price; the captor
    also sends a ransom letter with chips.
  - **D4 concubine** (blocker; verified: `can_marry(as_concubine=True)` refuses the married, the
    betrothed, the mourning and a gap over 20): `apply_fate("concubine")` does NOT call `can_marry`; it
    checks `marriage_capacity` (cap > 0, room left), adult, the custom's sexes as `can_marry` encodes them,
    not close kin (`household_generator._close_kin`); severs MARRIED_TO (→ FORMER_SPOUSE_OF), CONCUBINE_OF
    and BETROTHED_TO; then `take_concubine`. She claims an unowned guest chamber in the keep
    (`owner_cids`, SLEEPS_AT), never a servants' dorm.
  - **D5 council** (blocker): the spec is `{"kind": "prisoner_fate", "args": {"cid", "fate", "arg"}}`
    (`main.council_propose` keeps only kind + args); `prisoner_fate` joins `finance_sweep`'s motion kinds,
    `finance_api.post_proposal`'s list, and `finance_matters.proposal_line` (naming the prisoner and the
    fate; that line is orchestrator-reviewed narration). Settling re-checks PRISONER_OF and alive.
  - **D6 sacrifice** (verified: `religion_mechanics.sacrifice` exists — the player's blot, refuses nobles,
    needs a gaol room, 90-day cooldown): `apply_fate("sacrifice")` checks the CAPTOR's faith tenet and
    PRISONER_OF itself (AI captors, nobles, house arrest all allowed), kills with cause "sacrificed", and
    applies the existing HSAC piety, fervour and fear constants directly. The player's own blot stays as it is.
  - **D7 escape journey**: kind `npc_escape` (home in `visit.home_locs`), wired to the return-arrival
    re-home in `tick_engine._advance_journeys` and `noble_travel.daily_pass`, excluded from the "banners on
    the road" crossing line; a home under an hour's ride → an immediate re-home (`_build_trip` returns None).
  - **D8 ransom letters**: the payer is resolved from the captive's snapshot liege (and the WarNode by id
    even after the war ended); one ransom instrument per captive in flight; any other fate voids it; the
    answer re-checks PRISONER_OF + alive; both directions (the player demands; an AI captor demands of him).
  - **D9 demand a price**: swear fealty only when his top tier is BELOW the captor's and no cycle forms;
    cede a title only if it is not his last (never the player's last county), with
    `war_engine._evict_displaced_from_seat`; renounce only claims on the captor's realm.
  - **D10 deeds**: the fate kinds are `statecraft` deeds with no crime key (never a secret, never pressable
    in court); `deeds._statecraft_stake` dispatches them to `dungeon.stake`; `deeds.react` lets a cruel
    statecraft deed (execute, sacrifice, torture) raise FEAR_OF.
  - **D11**: torture applies the health loss and the Wounded temp trait directly (the flog effect refuses
    nobles); banish never applies to a foreign landed ruler, seizes his purse to the captor's title and
    sends him to `punishments._nearest_other_town` (never a local bandit hideout); recruit deletes his old
    EMPLOYS first.
- **Probe** `dungeon_probe`: a capture lands in the gaol room; the gaoler round keeps him; every fate's
  gates (faith, minor, capacity, kin) and deed stakes; ransom by courier both ways; escape dice keyed
  and replay-safe, the escapee's journey home; the player never executed; the council spec settles.

### 2.5 Hire and fire the council (user, 10-14: "can council members be hired and fired?")
What exists: the steward and marshal can be dismissed only as a council motion (`finance_sweep._dismiss_officer`,
Finances II: the role comes off, his regard of the lord −20); chancellor, spymaster and chaplain cannot be dismissed;
an empty seat refills itself on `council_engine`'s next ensure pass (kin under the roof at the forge's 20% nepotism odds
via `_appointable_kin` / `_appoint_officer`, else a minted stranger). The lord never chooses.
- **Appoint**: each seat in the Council window gets "Appoint…": candidates are the adults living at his court (kin
  under his roof, courtiers and household, guests, a recruited prisoner), never a minor, a prisoner still held, the
  dead or a foreign ruler; each with that seat's skill as the dossier shows it (known by station or seen at work,
  else "untried"). One who already sits elsewhere SWAPS seats. The door is `council_engine._appoint_officer` (the
  stamps a minted officer gets).
- **Dismiss**: any of the five seats, armed two-step, from the window (the council-motion route stays). A
  `statecraft` deed: he and his close kin wronged, his crimes' beneficiaries (SUPPORTS) resent it, a keyed rival
  chance by his vengefulness; his regard −20 as today.
- **The empty seat**: stays empty for a grace (30 days) after a dismissal, its standing duty lapsing (no spymaster
  watching the court); then the automatic refill resumes. A seat emptied by death refills as today.
- AI councils are unchanged (wave 3).

**Wave 2 probes**: `knowledge_probe`; `rulers_book_probe` (hits all four figure endpoints + the new
ones; nothing above the tier leaks); `skills_probe`; `missions_probe` (contests, road time, recall,
capture, AI missions, foreign spies); `envoy_probe`; `dungeon_probe`. HTTP smoke `rulers_scenario`; screenshots of
the three windows.

---

## WAVE 3 — Marriage, alliances, the ruler AI

Expanded 2026-10-14 from six code reads (scratch `sov-w3/read_{M,F,A,E,W,S}.json`). What the code already
has, so no builder rebuilds it: `religion_mechanics` (`rm`) owns `can_marry` (`:246`: both ≥ 16, gap ≤ 20,
same resolved faith, no shared parents, cousins by doctrine, no former spouse, no standing promise, not in
mourning), `betroth` (`:304`, NO age check), `wed` (`:314`, NO age check, `matrilineal` flag on
MARRIED_TO); `BETROTHED_TO {wed_day DATE}` (`schema.py:154`, no matrilineal column);
`matchmaking._wedding_scan` (`:168`, daily, weds on `wed_day` WITHOUT re-checking `can_marry`, moves the
bride or groom by faith with `_relocate`, which moves no servants and sets no `home_id`);
`ensure_noble_matches` (`generate_rulers.py:861`) matches only the player's and liege's kin and only
adults (`heads = [player, liege]`, `:906`); `/api/player/propose` (`player_api.py:6143`) has no caller;
the letter intent `proposal` ends in a canned understudy line (`post_engine.py:1307`). Diplomacy
instruments (`diplomacy.register_kind`, `send(..., immediate=True)` for a lord who hands it over in
person), the pending list, `statecraft_api.act` (12 kinds) and the instrument composer
(`instrumentComposer.ts`: peace, declare, council) all exist; match / alliance / call-to-arms do not, in
any layer (`LetterPanel.ts:63` has only their labels). No talk-distance statecraft chip was ever built
(waves 1–2 shipped letters and books only). NPC realms: no works, no tax change, no solvency clamp
(`finance_engine.py:671` waterfall is player-only), no company wages; renders already read
`county_blob.works.built` for every county. AI war: weekly per realm in `war_engine._run_day`, the
appetite gate by temperament (measured decade 2.6 wars/yr, mean 161 days, 0 % white peace —
`war_pacing_baseline.json`), cause = first key in sorted order whose roll passes; `cb_claim`,
`cb_demand_fealty`, `cb_independence` have `base_p` 0. AI hosts: only the defender's relieve-or-hold.
AI missions (2/month world-wide) and AI envoys (1/month) exist since wave 2.

### 3.1 Arranged marriages and betrothals (Sonnet — B1)

**The rules (`religion_mechanics`, the ONE door):**
- `rm.can_betroth(conn, a, b) -> (ok, why, wed_day)`. Both alive, opposite sex, both dobs KNOWN (a NULL
  dob refuses: "no one knows their years" — the soul is never treated as 30 here), neither under
  `ages.INFANT_AGE`, every `can_marry` rule except the age floor (shared helper, not a copy), the gap
  rule as `can_marry` has it, and **if either is a minor the gap is at most 6 years** (decision: children
  are promised to children, never to a grown man or woman; CK3's adult-to-infant betrothal is out).
  `wed_day` = the day the younger turns `ages.ADULT_AGE` if either is a minor, else today + 14..27
  (keyed) as `/api/player/propose` does today.
- **Guards at the edge writers**: `betroth` refuses (returns False, writes nothing) when either is under
  `INFANT_AGE` or has a NULL dob; `wed` refuses when either is under `ADULT_AGE`. Every caller checks the
  return.
- `BETROTHED_TO` gains `matrilineal BOOLEAN DEFAULT false` (rel-table ALTER in
  `schema.POST_BIRTH_MIGRATIONS`); `betroth(..., matrilineal=False)` writes it; `_wedding_scan` passes it
  to `wed`.
- **`_wedding_scan` re-checks** `can_marry` on the day, with the pair's own promise excluded from the
  "a promise already stands" rule. "too young" or mourning → `wed_day += 365`; any other refusal (dead,
  faith changed, wed elsewhere, blood) → the promise breaks (both edges deleted) and a tiding names it.
- **Who moves at the wedding** (an arranged match is a wedding where either party is of a ruling house):
  the player never moves; a ruler never moves; otherwise the matrilineal flag decides (bride moves to
  him, or groom to her). The mover moves with `generate_rulers._move_household` (servants, `home_id`,
  `LOCATED_IN`), not `_relocate`. Two rulers wed live apart. A betrothed child stays home until the
  wedding. Common-folk weddings keep `_relocate` unchanged.

**The match instrument (new `backend/db/matches.py`, registered kinds `match_offer`, `match_reply`):**
- Payload `{ours, theirs, matrilineal, alliance}`; `ours` is any of the sender ruler's unwed close kin
  (self, children, siblings, grandchildren — a new shared `kin.close_kin(conn, ruler)` helper; the four
  existing `_kin_of`s are left alone), `theirs` any of the receiving ruler's unwed close kin. The
  sender's own hand counts (`ours` = himself): `/api/player/propose` is deleted and its acceptance roll
  folds in here.
- Three distances, ONE door `matches.offer(conn, from_ruler, to_ruler, payload, day, via)`:
  by letter (`diplomacy.send`, courier), by a resident envoy at their court (`immediate=True`, +0.10),
  face to face with the ruler or his resident envoy/visiting embassy (`immediate=True`, the verdict
  read out in the talk — see 3.4).
- **Acceptance on arrival (mine, pure, keyed):**
  `p = 0.30 + 0.10·clamp(rank(sender) − rank(receiver), −2, 2)` (rank: county 1 … empire 4)
  `+ 0.25·opinion/100 + 0.10·trust/100 + 0.05·esteem/100 + 0.10·max(0, fear)/100` (the receiving ruler
  toward the sender ruler, `officer_missions._rel` promoted to a shared helper)
  `+ 0.10 if perceived_ratio(sender realm, receiver realm) ≥ 1.5`
  `+ 0.05·sociability/100 + 0.05·greed/100 if the sender's treasury is the larger`
  `+ embassy bonus (diplomacy_state.embassies) or 0.10 via envoy`
  `+ 0.15 if ours is the sender's heir − 0.15 if theirs is the receiver's heir`
  `− 0.25 if matrilineal and theirs is the groom` (pride, × (1 + boldness/200))
  `− 0.10 if alliance is asked too`;
  refused outright: at war with each other, `can_betroth`/`can_marry` fails on the day, theirs already
  promised. Accept iff `h01("match|{iid}") < clamp(p, 0.05, 0.92)`. On accept the betrothal is written ON
  ARRIVAL (the promise is sealed when the house says yes; peace terms do the same), and the alliance
  consent too when asked (3.2). The reply rides back; the verdict is narration; the covering line is
  the shared seam (3.4).
- The odds are shown as words before sealing (`officer_missions.odds_word`), at the tier the knowledge
  allows (UNKNOWN realm: "you cannot judge their mind").
- **The married kin's own regard**: on the wedding, the mover's opinion of the ruler who sent him −5..+5
  by the match's age gap and rank (a keyed roll), and the spouses roll `first_glance` as today.
- **AI ↔ player**: the ruler AI's matchmaking (3.3) sends `match_offer` to the player as a letter with
  answer chips (accept / refuse; the player's own kin named, the terms narrated). Capped at one AI
  proposal to the player per 90 days.
- **The letter intent `proposal`**: its canned understudy line is deleted (silence), and the letter
  composer's "proposal" intent points to the instrument ("A proposal of marriage is sealed as an
  instrument").
- **World gen and the doctor (rev 9)**: `ensure_noble_matches` runs over EVERY ruling head, not only the
  player and liege (same rate rules and buckets), and betroths children 6–15 to children of other houses
  at a 20 % rate with `can_betroth`; a founding alliance consent is written for 50 % of cross-house
  marriages between two rulers' close kin (keyed). The rev-9 doctor runs the same pass once on existing
  worlds (the matches only — it never unmarries anyone).

**The minor fence for a promised child (every item from read F):**
- A promise where either party is a minor (or has a NULL dob) is **"promised in marriage by the
  houses"**: `snapshot_facts.ties_for` (`:878`) gives kind `promised` with that word and leaves it out of
  `lord_ties` (`:916`); `idle_engine` (`:2200`, `:2428`, `:2861`) gives no "your betrothed" tag and no
  `wed_line` (a neutral fact only); `main.py` `_KIN_BDAY_QUERIES` (`:5355`) names it "promised"; the
  dossier relation (`player_api.py:4281`) reads "Promised by the houses".
- `familiarity._is_kin` (`:573`) and `tiers_for` (`:668`) drop `BETROTHED_TO`: no one is family until the
  wedding (figures, coffers and the inner-circle tier open at the wedding, not the promise).
- `word.py` `_kin` (`:418`) drops `BETROTHED_TO`; a promised soul is addressed formally (today it falls
  through to "brother"/"sister").
- Attraction: unchanged — `generator.calculate_attraction` already masks −100 under 16, and `can_betroth`
  refuses a NULL dob so the 30-year default in `_shim_from_row` never meets a promised child.
- Intimacy: unchanged — `contact_engine.romance_barred` already bars every path for a minor.

### 3.2 Alliances and calls to arms (Sonnet — B2)

**The store**: `GameState.alliance_state` (new STRING column `DEFAULT ''`), ONE writer
`backend/db/alliances.py`: `consents {pair_key: {since, by, marriage: [a, b]}}` keyed by the two TOP
titles sorted, `calls {call_id: {...}}`, `broken [{pair, day, why}]` (trimmed to 40).
- **Validity is derived at read time**: `alliances.allied(conn, ta, tb)` = a consent exists AND a live
  `MARRIED_TO` or `BETROTHED_TO` binds `close_kin(ruler(ta))` to `close_kin(ruler(tb))` (death, a broken
  promise or a new ruler without the bond simply ends it; no hook). `allies_of(conn, top)` lists them;
  one cached read per day pass.
- **Brakes**: not with one's own de facto liege or vassal; not while at war with each other; at most 4
  alliances per realm.

**The alliance instrument** (`alliance_offer` / `alliance_reply`): needs a live bond first (the composer
says "no marriage binds your houses" otherwise; the match composer's "and an alliance" box is the usual
road). Acceptance (mine): `p = 0.35 + 0.30·opinion/100 + 0.10·trust/100 + 0.10·honour/100 +
0.05·sociability/100 + 0.10 if they share a rival or an enemy at war − 0.15 if the sender is at war
now (they would be called at once) + embassy/envoy bonus`; keyed dice; at war with each other → no.

**Calls to arms** (`call_to_arms` / `call_reply`):
- Who calls: the war leader on either side, at declaration (attacker) and at delivery (defender), up
  to 2 allies per side; the player from the war card or the letter composer; the AI by the ruler AI
  (3.3) at the same moments.
- On arrival the ally decides (mine): **conflicted** (allied to both leaders) → sits out, no break, no
  cost, a line says so. Otherwise `p = 0.45 + 0.20·honour/100 + 0.20·opinion/100 + 0.10 if the
  caller's side is the stronger (perceived) − 0.35 if the ally is already at war − 0.15 if broke`; the
  ally's liege or vassal on the other side → refuses without a break (the realm comes first).
  Refusal (unconflicted) → the consent is deleted (`broken` records why), the caller's opinion of
  the ally −20, every other ruler allied to the caller −20 toward the ally, a public tiding ("X failed
  his ally").
- **The player as ally** receives AI calls as letters with answer chips (join / refuse, the war and
  its cause narrated); answering through the Matters drawer works as the summons does.
- **Joining**: `war_engine.join_side(conn, war, side, ally_top, day)` — commit = `COMMIT_ALLY` (0.5) ×
  the ally top's own strength (his vassals stay home); `SET h.contributions` (the JSON grows a key),
  `h.banners += commit`, `t.military_strength -= commit`; `WarNode.detail.allies = {"attacker":
  [tid], "defender": [tid]}`. Before muster the ally's banners simply join the muster; after it they
  join the standing host (demobilization's pro-rata restore already walks `contributions`).
- **Busy**: `_tops_at_war` counts the allies of every war (an ally at war cannot declare a new one).
- **Upkeep is split** by share of contributions between the leader (with his own vassals, as today) and
  each ally (`_upkeep_quote` per payer, per branch at `:2433`, `:2453`, `:2458`).
- **Peace**: terms touch the two leaders only (CK3); `_mint_truce` writes a truce for every
  cross-side participant pair; allies' banners go home at peace as the vassals' do.
- **The map**: `rider_fog._player_host_trips` (`:292`) also matches a host whose `contributions` hold
  the viewer's titles ("The host of {leader} — your banners under {commander}"); `_host_label` names
  allies ("The banners of {leader} and {ally}").
- Ally deeds: none in v1 beyond the refusal's regard (a joining ally is not a deed).

### 3.3 The ruler AI (Opus agent — B3)

`backend/db/ruler_ai.py`, pure in memory, called as **Step 2b of `finance_engine._run_month`** (after the
renders and NPC wages, before the commit), signature `month(conn, ctx) -> descriptors`, where `ctx` holds
`titles, lieges, demesne, gold_delta, county_blobs, module_stmts, state, day, today_ord`. Its memory lives
in `finance_state['ruler_ai'] = {tid: {focus, tax_month, unrest3: [..], works_month}}` — saved by the
month's own atomic commit (one writer: the month transaction).

For each NPC top ruler (bulk `temperament.values_for` once):
1. **Reserve**: `months = 4 + rationality/25 + greed/50` (1–8) × monthly household cost; spendable =
   gold + this month's delta − reserve.
2. **Tax with hysteresis** per demesne county via `state['tax_next']` (the path the player's `set_tax`
   uses, applied next month): unrest ≤ 30 and (greed > 20 or gold below reserve) and compassion < 40 →
   harsh; mean unrest of the last 3 months ≥ 60 → light; otherwise customary; never changed twice within
   3 months.
3. **Works**: at most one start per ruler per month, when spendable ≥ cost: the economic works (mill,
   market charter, mine works) weighted by greed + rationality, the war works (walls, barracks, muster
   yard, armoury, stables) by boldness + ambition + martial; written into `county_blobs[c]['works']` in
   the shape `finance_works.start_work` writes (a pure helper extracted from it, not a copy), cost in
   `gold_delta`; works upkeep (customary rate) charged every month in `gold_delta` for every NPC county
   with built works; NPC works do not decay (no condition step for NPCs).
4. **Arms share** per demesne county: target `10 % + 20 % × (boldness + ambition + martial bias)` clamped
   10–30 %, moved at most 5 points a month through `manpower.set_target` (its own state).
5. **Solvency clamp**: an NPC top's gold never ends a month below 0 (`gold_delta = −gold` at worst; the
   AI's own starts are undone first). War upkeep outside the month is untouched (`_upkeep_quote` is
   already clamped).
6. **Focus**: the month's dominant choice (`treasury`, `building`, `arming`, `war`, `courting`) is stored
   and read by `ruler_ai.focus_of(tid)`: the Rulers window shows it at KNOWN ("his steward is
   building"), and The Span's chronicle reads it later.
7. **Dynastic matchmaking**: ≤ 2 `match_offer`s world-wide a month (AI → AI and AI → player, the latter ≤
   1 per 90 days), the sender chosen by sociability + ambition, the target house among KNOWN-by-them
   neighbours of the same faith, the pair by `can_betroth`; ~half ask for an alliance. AI alliance
   offers to rulers already bound by marriage: ≤ 1 a month.
8. **Calls to arms**: at declaration/delivery the AI leader calls its two strongest unconflicted allies
   (descriptors to `after_commit` — never a letter inside the war transaction).
9. **AI council**: once a year per ruler, rationality-weighted, a seat whose holder is ≥ 4 skill below
   the best adult at court is swapped through the wave-2 appoint/dismiss door (the dismissal is a deed
   as it is for the player); ≤ 3 swaps world-wide a month.

**Weekly war** (`war_engine`, the declaration gate untouched): the causes are tried in order of their
temperament-weighted `p` (keyed tiebreak), not sorted key order: zeal × the holy war and excommunicated
causes, ambition × de jure / succession / claim / demand fealty, vengefulness × the border raid against
a rival. `cb_claim` gets a `base_p` (the AI presses the claims its councillors fabricate) and
`cb_demand_fealty` a `base_p` for the bold and ambitious only. **AI host orders** (`host_orders.ai_week`):
an attacker whose perceived ratio has fallen under 0.5 or whose chest is broke withdraws (rationality >
0); a cautious defender who will not relieve takes stance avoid. **AI-vs-AI priced peace**: a losing AI
leader at demand ≤ −40 offers the cheapest basket the winner's `acceptance` takes — built only if the
decade gate holds with it (else logged and left off).

**The decade gate** (re-certified at the wave's end): wars/yr between 2 and 3 (user, 10-14), mean war
length within ±25 % of 161 days, no realm's treasury negative at a month's end, and the ruler AI's month
≤ 1 s on the default world (timed in the probe).

### 3.4 Windows, chips and the covering line (Opus UI agent — B4, after B1–B3 merge)

- **Letters composer** (`instrumentComposer.ts`) gains three instruments, each one argument form shared
  with the books (`folioDeeds.ts` pattern): **A match** (our kin → their ruler → their kin; matrilineal
  box; "and an alliance" box; ineligible pairs greyed with the `can_betroth` reason; odds in words; the
  courier ETA), **An alliance** (bound houses only), **A call to arms** (a war of ours × an ally).
- **Rulers window**, Diplomacy page: alliances (derived), the marriages and promises binding the two
  houses, truces, the ruler AI's focus at KNOWN; chips Propose a match / Offer alliance / Call to arms.
- **Dossier / family tree**: on the player's own unwed close kin, a "Seek a match" chip opening the
  composer prefilled; a promised child shows "Promised by the houses to …".
- **The war card**: allies in each side's host line, "Call an ally" chip, the ally's answer pending.
- **The talk distance**: in the talk Matters drawer, when the person can bind his house (the ruler, his
  resident envoy, a visiting embassy), a Statecraft group (Propose a match, Offer alliance) opens the same
  composer and seals with `immediate=True`; the verdict appears as a narration line in the talk log.
- **The covering line (mine)**: one shared prompt that writes the sender's covering line for every
  instrument reply (peace, match, alliance, call) from the verdict and the regard — model-written or
  silent, never canned; filled into the existing `payload['cover']` seam (`peace_terms.py:42`).

**Wave 3 probes**: `marriage_arrange_probe` (betrothed at 10 → no MARRIED_TO before 16, attraction −100,
no intimacy chip, both edges present with the matrilineal flag, the re-check defers and breaks, the
player and a ruler never move, the movers' servants follow); `alliance_probe` (derived validity dies with
the bond, the brakes, conflicted ally sits out, refusal breaks and spreads −20, join adds contributions,
truces to all pairs, upkeep split, busy); `ruler_ai_probe` (determinism, budgets by archetype, tax
hysteresis, solvency, works earn renders, perf ≤ 1 s/month); the decade gate with alliances and the ruler
AI (`war_probe` decade, soak). HTTP smoke `alliance_scenario` (propose by letter → accept → call an
ally → join).

---

## Review (Fable, 2026-10-13) — every finding and its decision

1 rescale lengthens wars → keep the ledger, demand scale (Decision 1). 2 priced peace shortens wars
unseen → decade gate 1.0; AI-vs-AI unchanged in wave 1; AI offers to the player at −60. 3 contact
breaks upkeep/fatigue/Tier B/withdraw → ledger predicate, split weekly step (1.4). 4 wrong position
read → `rider_fog.viewer_county`, command-claim fact (1.4). 5 finance seam impossible at `:515` →
inside `_run_month` after `_bulk_world` (3.3). 6 betrothal age/wedding/prompt leaks → `can_betroth`,
wedding re-check, fence list (3.1). 7 traitless mint paths, flat values → one `roll_for` door, jitter
(1.1). 8 outlook keep freezes staff → `outlook_rolled` flag (1.1). 9 four ungated figure endpoints →
`may_see_figures` (2.1). 10 wars are public → heraldry (Decision 6). 11 allies unbusy/no truce/upkeep →
3.2. 12 allied map markers impossible → host label (1.5). 13 canned understudy → instruments narrate
or stay silent; the understudy table logged in OPEN_ITEMS as a standing violation. 14 no death hook →
derived validity (3.2). 15 `_upkeep_quote` negative bug → fix in 1.2. 16 tax oscillation → hysteresis
(3.3). 17 trait-blind ruler fear → doctor re-runs first glance (1.1). 18 host sizes are sentences →
bands at REAL (2.1). 19 spice keying → 2.1. 20 table_facts → 1.3. 21 genre gaps → no liege
alliance, truce to all, "failed his ally" news, no split/retreat-into-fort (v1, stated).

## Review (Argon, 2026-10-14, wave 2 before building) — every finding and its decision

Ten findings; citations spot-checked (three quoted plan text or code that is not there — `sow_dissent`,
`RealmPanel`, a `days_done` field — but the substance survived checking). F1 figure leaks in wave-1 code
and `/api/room` tier 1 → gate them (2.1). F2 `perceived_ratio` is shared with the AI → gate the player
only, bands at KNOWN (2.1). F3 the tree's shape needs HAS_MET → shape public for the titled (2.1). F4 no
`manpower.realm_top` → `WarContext.realm_top` (2.1). F5 contest placement → `daily_step` at `due_day`
(2.2). F6 away officers still sit at council (a live bug), visits auto-return, a recall can be sent
twice → `noble_travel.away_cids`, mission-tagged visits, a `recalling` state, an officer locator (2.2).
F7 a caught officer has no ransom path → the `ransom_officer` instrument, the realm-served fallback
(2.2, 2.4). F8 the map click is the county door in political modes → user: the click shows the ruler; a
"Show the county" chip views it; travel targets are forts, cities and POIs (2.3). F9 tests pin the HUD tabs → update them; the Liege
card into the Council window; the Military book's mission form becomes a link (2.3). F10 the letter's
instrument composer would send twice → the instrument's own door only (2.3).

## Review (Argon, 2026-10-14, wave 3 before building) — every finding and its decision

Fourteen findings; F1, F4, F5, F6, F10, F11, F13 spot-checked against the code and real. Its
"already built" note that `ensure_noble_matches` betroths minors is wrong (`:1022` takes kin at 18+).
**These decisions override the 3.1–3.4 text where they differ.**
- **F1** the betrothed still opens the inner circle through `player_api._family_of` → `_family_ids`
  (`:273`, `:299`) and the `fam_ids` short-circuit in `familiarity._is_kin`/`tiers_for` → `_family_ids`
  leaves out "Betrothed"; `intimate`/`open_tree`/`close` (`:4386`, `:4491`, `:5297`, `:5330`) do not count
  it; `idle_engine.py:1597` drops `BETROTHED_TO`; `familiarity_probe`, `skills_probe`, `league_gate_probe`
  updated to match.
- **F2** a promised pair who met as children keep the −100 attraction edge (`first_glance` skips an
  existing edge) → at the wedding, an `ATTRACTION_TO` of exactly −100 between two souls who are now
  adults is deleted before `first_glance` re-rolls it.
- **F3** the fence wording → `idle_render._tie_words` (`:341`) never prefixes "your " to a `promised`
  tie; `snapshot_facts.away_far_lines` (`:1059`) and `calendar_view` (`:61`, `:327`) join the fence; the
  birthday word is "promised match".
- **F4** `word._kin` also drives `far_sender` (illness word from a foreign court) → keep `BETROTHED_TO`
  there; drop it only from `_salutation`'s brother/sister fallback (`:1278`). A promised soul's DEATH:
  `death_engine.kill` already collects `betrotheds` before deleting the edges (`:942`) → use that list to
  send the tiding (the player's own promise or his kin's) and to note a broken alliance bond. The
  `_wedding_scan` "dead" branch is therefore never reached and is not built.
- **F5** `can_marry(a, b)` assumes a = groom → `can_marry`/`can_betroth` normalise by sex first ("no rite
  joins them" unless one man and one woman); `betrothed_of` gets `ORDER BY`; a soul named in a `riding`
  or `arrived` `match_offer` cannot be offered again and is skipped by `matchmaking._pairing_pass`.
  `_age`'s 30-year default stays for `can_marry` (common folk); `can_betroth` refuses a NULL dob itself.
- **F6** widening `heads` empties `theirs` (`:963` `if r_cid in heads`) → the loop runs per head with
  `r_cid == head` and `our_seat`/`_bucket` computed per head. The mover: when the flag picks the player
  or a ruler, swap mover and anchor; two rulers move neither. `_move_household` was written for world
  gen: the in-play wedding places the mover with the door that seats an arriving soul at a fort (the
  one `noble_travel` uses for a guest stay, which knows a materialised castle), drops `SLEEPS_AT`, and
  moves the servants; B1 finds that door and uses it, never a hand-written `LOCATED_IN`.
- **F7** `contributions` keys must be COUNTY titles for `manpower` and `_make_peace` → `join_side`
  commits `COMMIT_ALLY` (0.5) across `ctx.members(ally_top)` exactly as `_complete_muster` does, and
  recomputes `detail.quality_pts`; `_host_edge` and `war_view` read `owner_title` for a mixed host. (So
  an ally sends half of his realm's banners, vassals included — replaces "his vassals stay home".)
- **F8** two-belligerent readers → every upkeep site (`:2409`, `:2624`, `:2690`, `:2772`), `war_view._broke`
  and `_balance`, `_player_side`/`_player_belligerent`, `rulers_api._wars_block`, `officer_missions._at_war`
  read `detail.allies`. A player who joins an AI war as an ally does NOT promote it to Tier A: his
  banners join the leader's host, the war shows on his war card as "you fight as an ally", and orders and
  terms stay the leader's.
- **F9** calls are gated at sending, arrival and answer: the war still `herald`/`raging`; the ally not
  busy, not in the foe's realm, no truce with the foe; the defender's call is sent only after the
  ultimatum check (`war_engine.py:1044`); pending calls are voided when the war ends.
- **F10** works → the real keys (`mill`, `market_charter`, `mine_works`; `walls`, `barracks`,
  `muster_yard`, `armoury`, `stables`), each gated by its `needs`; the AI does NOT use `works.active`
  (the week step is player-only and would charge the second half again): `ruler_ai` keeps its own
  `building {county: {key, done_day}}`, charges the full cost at the start, and on `done_day` writes
  `works.built[key]` through a pure helper extracted from `finance_works`' completion (including the
  walls side effect).
- **F11** inside the month transaction → AI council swaps are descriptors run after the commit
  (`council_engine` loads and saves `finance_state` itself); the AI raises no retinue, drill or companies
  in wave 3 (logged); arms-share changes are descriptors applied after the commit through `manpower`'s own
  state; the NPC solvency clamp runs at Step 4 AFTER the steward's skim.
- **F12** perf and pacing → swap candidates are pre-selected by one bulk read and `appoint_candidates`
  is called only for the ≤ 3 swaps of the month; `cb_demand_fealty` `base_p` ≤ 0.04; `cb_claim` 0.145
  (it is valid only where a fabricated or real claim exists).
- **F13** `host_orders.ai_week` returns early for a player defender and before a siege → split into an
  attacker branch and a defender branch, each skipping only the player's own host; `_siege_standing`
  gates only the relief.
- **F14** `instrumentComposer.ts` is a launcher by design (no composer twice) → the match / alliance /
  call / break forms live on the Rulers window's Diplomacy leaf; the composer gets a `rulers(tid, leaf)`
  door; `statecraft_api.ActBody` gains `ours_cid`, `theirs_cid`, `ally_tid`, `side`, `matrilineal`,
  `alliance`; `rulers_api` fills `alliances` (now `[]`). The war card's "Call an ally" opens the same leaf.
  An alliance can be broken from the leaf (a deed: the other house −30, no reputation spread).

## Who builds what

- **Me (Opus)**: the temperament table, prices and acceptance formulas, the contest table, the
  marriage/peace covering-line prompts, the concubine-reaction prompt, the prisoner facts in `table_facts`, Kuzu queries in trap files, every audit, the full suite,
  the merges.
- **Opus agents**: 1.4 (war_engine orders/contact/relief); 1.6 the Letters window (sets the style);
  2.3 the Rulers and Council windows plus 2.4's Prisoners window (the same agent's style, fresh agent); 3.3 ruler AI (B3); 3.4 the wave-3 windows and composers (B4, after B1-B3).
- **Sonnet agents**: the chips plumbing (statecraft handshake whats + composer, the pending-answers
  list and its three renderers, `statecraft_api.act`) — wave 1 needs it for peace offers;
  1.2 peace_terms; 1.0 decade gate; 2.1 realm_knowledge + gates + rulers_api; 2.2
  skills + missions + envoys; 2.4 `dungeon.py` (the cell, fates, escape, ransom instruments, the council kind, AI captors); 3.1 marriages + fence; 3.2 diplomacy + calls.
- **Gemini, many narrow single-file dispatches**: the doctor, rider_fog naming, the outlook flag,
  counsel bands, `_upkeep_quote`, fatigue literal, mission table rows, dossier gate tweaks,
  BackendAPI typings, OPEN_ITEMS, reads before each phase.

## Verification (per wave)

1. Builders: their own probes via `run_probes.py --probe <name>`; tsc from the worktree.
2. Me: the wave's HTTP scenario on a world copy; screenshots of new UI; the **full suite once**
   (`run_probes.py --all`, llama-server up, RAM checked); `/code-review` of the wave diff; merge to
   `worldtick-clock`.
3. The user hand-tests each wave (lists in `docs/OPEN_ITEMS.md`), LLM up: W1 — declare, watch the host,
   send orders from home (ETA) and from its side (instant), receive an AI offer, offer a lesser basket;
   the new Letters window side by side with the parley window (answer an offer from the letter);
   W2 — open R and the Council window, the three tiers, embassy/spy/envoy, a recall by post, a caught
   spy, a foreign envoy in the hall; W3 — arrange a match (and a child betrothal), call an ally, an ally
   torn between two friends, a year of AI realms building and arming by temperament.
