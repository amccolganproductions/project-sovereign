# Esteem: the two flags (envy, admiration) become the core — plan, 2026-10-20

The user's direction (10-20), agreed point by point:

- KEEP esteem. Make ENVY and ADMIRATION the heart of it.
- Esteem MOVES in play, driven by DEEDS judged against the witness's own VALUES.
  Opinion = "did it serve me"; esteem = "was it worthy". "He hates you but
  respects you" must be reachable.
- ENVY becomes HIGH esteem + LOW opinion (they know you are worthy; that is the
  wound). Today it is a flat -20 esteem.
- The flags can be EARNED and BROKEN in play, not only rolled at first meeting.
- Envy feeds SCHEMES (as a grudge); admiration SHIELDS (an admirer will not
  scheme against the admired).
- Souls admire FIVE values, not three (3 of them on axes the soul has a nature on).
- Learning someone's (hidden) traits in play is also an esteem moment.
- NOT in this epic: schemes recording deeds (the next epic); plots against the
  player-lord (no lane exists — idle_engine.py:10692 says so); gossip (shut).

## Measured before (two live worlds, farrowdaleshire + blackmere)

- ~60% of ESTEEM_OF edges are exactly 0; envy ~2%, admiration ~2.5%.
- Toward the player it depends on the player's 4 visible traits: 5%/9% on one
  world, 0.8%/0.8% on the other.
- Nothing moves esteem after seeding except the Span's `win_favour` (+4,
  span_tables.py:101). deeds.react() (deeds.py:1934) moves opinion/trust/fear only.
- Simulated 5 values / 3 held: zeros 59% -> 43%, flags ~2% -> ~3%, souls with
  a standing shortfall 47% -> ~60%.

## Facts the builders rely on (verified)

- Values: db/soul.py — `N_VALUES`, `HELD_AXES_DRAWN = 2` (:80), `CONTRADICTION_P`,
  `roll_values()` (:151), `shortfalls()`, `OPPOSITE`, `NOT_ADMIRABLE`.
- Seed roll: db/generator.py `esteem_core()` (:574) and `calculate_esteem()`;
  `calculate_opinion(..., esteem=)` adds esteem INTO opinion (:630);
  `calculate_attraction(..., admiration=)` (+ADMIRE_PULL).
- World-gen writes ESTEEM_OF at db/population_engine.py:5418 (from
  `char.esteems[cid] = (est, reproach)`, :6915).
- First meeting in play: main.py `seed_default_regard()` (:14556), esteem block
  :14587-14618, which also adds esteem into opinion and ADMIRE_PULL to attraction.
  The legacy backfill writes ESTEEM_OF at main.py:14678.
- Schema: db/schema.py:199 `ESTEEM_OF(score INT64, reproach BOOLEAN)`.
  New columns go in `schema.POST_BIRTH_MIGRATIONS`.
- Witness reaction: db/deeds.py `learn()` (:607) -> `react()` (:1934) when
  `via in REACT_VIAS` (saw, told, moot, confessed, letter, evidence);
  `stake_of()` (:1767); edges moved with `_bump_edge`.
- Deed kinds: db/deed_catalog.py — 73 kinds in the catalog dict, `KindSpec`
  (:59). No virtue tag today.
- Trait knowledge: db/familiarity.py `ensure_fact()` (:147) is the ONE door;
  key "trait" (visible, all at once) and "hidden_trait" (multi-item: the quote
  rides `r.claim`; `disclosed_items()` (:282) matches it to `c.hidden_traits`).
  Returns True only when something NEW was learned. Callers: reckoning
  `_apply_learned` (:484), crime_actions `_expose_vampire` (:1951),
  familiarity `ensure_given_facts` (:795, household seeding at boot).
- Hidden traits are NOT value poles. They are secrets (traits.json
  `hidden.independent`): Adulterer, Cannibal, Deviant, Embezzler, Incestuous,
  Kinslayer, Murderer, Sadistic, Schemer, Fecund, Heretic, Spy, Traitor, Thief,
  Witch, Vampire, Time Traveler, Possessed, Against Nature, Sterile; plus
  `hidden_personality_conditions`.
- Visible traits are ALREADY judged at first meeting (no KNOWS_FACT needed), so
  the "learned in play" esteem moment is for HIDDEN traits.
- Scheme genesis that is LIVE: idle_engine `_decide_understudy` (:3643) needs
  `ctx["grudge"]`, filled at idle_engine.py:2252-2280 from recent grievances or
  the first IS_RIVAL; `_apply_choice` (:10681) opens poison_plot or feud via
  `drama_engine.create_willed_thread`. Span pursuit target: span_choice
  `_grievance_target_for` (:541). Dice-dealt genesis is OFF
  (`SEED_NEW_THREADS = False`, drama_engine.py:3793).
- Esteem readers that assume "higher = better": officer_missions.py:149
  (loyalty terms), span_tables.py:34 REGARD_WEIGHTS, matches.py:186. With envy
  becoming HIGH esteem these MUST read the reproach flag.
- Esteem wording: relationship_text.py `_esteem_word` (:227), noun phrases
  (:313-321); prompt line for envy main.py:4839; referee lines reckoning.py:237;
  memory prose edge_memory_engine.py:479.

## The design

### 1. The virtue map — NEW db/virtues.py (pure data + pure helpers)

`DEED_VIRTUES: kind -> (shows: tuple[pole], betrays: tuple[pole])`, judged on
the deed's ACTOR (INVOLVED_IN role 'actor'). Every one of the 73 kinds gets an
entry, `((), ())` where the deed says nothing about character (births, deaths,
illness, weddings, funerals, naming, gatherings other than feast, etc.).
Starting map (builders complete it in the same spirit; the orchestrator audits):

| kind | shows | betrays |
|---|---|---|
| theft, cheating, debt_default, housebreak, concealment | | Honest |
| embezzlement | | Honest, Loyal |
| perjury, bribery | | Honest, Just |
| murder, poison | | Compassionate, Just |
| bite, prisoner_tortured, prisoner_sacrificed | | Compassionate |
| assault, brawl | | Calm |
| duel_slaying, battle_fought | Brave | |
| lawful_kill, officer_dismissed, prisoner_banished, declared_war, prisoner_ransomed, prisoner_price | | |
| intimacy (only when the two are not married to each other) | | Chaste |
| prisoner_concubine | | Chaste |
| slander | | Honest |
| betrothal_broken | | Loyal |
| prisoner_released | Forgiving, Compassionate | |
| prisoner_executed | | Forgiving |
| gift, feast | Generous | |
| life_saved | Brave, Compassionate | |
| ransom_paid | Generous, Loyal | |
| oath_of_fealty | Loyal | |
| vows, pilgrimage | Zealous | |

`HIDDEN_VIRTUES: hidden trait -> (shows, betrays)`, same shape as DEED_VIRTUES:
Thief: shows Greedy; betrays Honest, Just · Embezzler: shows Greedy; betrays
Honest, Loyal · Adulterer: betrays Chaste, Loyal · Murderer: betrays
Compassionate, Just · Kinslayer: betrays Loyal, Compassionate · Sadistic:
betrays Compassionate · Schemer: shows Ambitious; betrays Honest · Traitor:
shows Ambitious; betrays Loyal · Spy: betrays Loyal, Honest · Heretic: betrays
Zealous · Witch: betrays Zealous · Possessed: betrays Zealous · Vampire:
betrays Zealous (its feeding is also judged as the `bite` deed) · Cannibal:
betrays Compassionate · Incestuous: betrays Chaste · Deviant: betrays Chaste,
Zealous · Against Nature: betrays Chaste, Zealous.
(User, 10-20: these are judged by SOULS through their own values — a portrait
of the world's people, not the game's verdict — so none is excluded for
sensitivity. The user rejected that exclusion explicitly.)
EXCLUDED only because no value axis fits (nothing to admire or betray):
Fecund, Sterile, Time Traveler, every personality condition.

**THE AXIS RULE (user, 10-20: "some of these should have admiration rather
than all just betrays").** A deed or trait is a point on a value AXIS, and a
soul judges it from whichever pole THEY value. In judge(), for each pole P the
knower holds:
- it counts as SHOWING P if `P in shows` or `OPPOSITE[P] in betrays`;
- it counts as BETRAYING P if `P in betrays` or `OPPOSITE[P] in shows`.
So the maps list only the obvious reading and the rule supplies the mirror:
a soul who values Cynical thinks BETTER of a discovered Heretic; one who
values Lustful admires an Adulterer; one who values Deceitful admires a
clever lie or theft; one who values Vengeful approves an execution; one who
values Greedy thinks a lavish gift-giver a fool. NOT_ADMIRABLE poles are never
held as values, so Fickle/Craven/etc. never fire. The shortfall roll applies
on either side: an Honest soul who admires Deceitful (rare, but it exists)
watching you lie well gets the grace-or-gall roll.

### 2. The ONE door — `virtues.judge(conn, knower, actor, shows, betrays, weight, why)`

Every in-play esteem move goes through it (deeds, learned hidden traits). It
reads the knower's values + visible traits + outlook and the ESTEEM_OF edge
(score, reproach, admires), then for each pole V in the knower's values:

- **shows V**
  - knower EMBODIES opp(V) (a shortfall) and the pair has NO flag yet -> the
    grace-or-gall roll, ONCE per (knower, actor, V), seeded
    `esteem-earn:{knower}:{actor}:{V}`, same lean as esteem_core
    (gracious +8 each, bitter -8 each, (outlook-50)//3, threshold 45):
    admire -> set `admires`, esteem +ADMIRE_ESTEEM, opinion +ADMIRE_OPINION,
    attraction +ADMIRE_PULL if both 16+ and not kin;
    envy -> set `reproach`, esteem +ENVY_ESTEEM, opinion ENVY_OPINION.
  - pair already ENVIOUS -> envy DEEPENS: esteem +STEP, opinion
    -ENVY_DEEPEN_OPINION, knower stress +ENVY_DEEPEN_STRESS through
    `affect.feel` (the ONE stress door; tag "esteem/envy").
  - otherwise -> esteem +STEP (admirers too).
- **betrays V**
  - pair ADMIRES -> DISILLUSION: clear `admires`, esteem -DISILLUSION_ESTEEM,
    opinion -DISILLUSION_OPINION.
  - pair ENVIOUS -> "so you're no better": clear `reproach`, esteem -STEP,
    opinion +ENVY_RELIEF_OPINION.
  - otherwise -> esteem -STEP.
- **GRACE**: a deed whose BENEFICIARY/saved/captive/released is the knower, by
  an actor the knower envies -> one more roll, seeded
  `esteem-grace:{knower}:{actor}:{deed_id}`, lean +GRACE_LEAN toward admiration;
  on admiration: clear reproach, set admires (the admire effects above).

STEP = round(ESTEEM_STEP * weight); weight is 1.0 saw/confessed/evidence,
0.5 told/moot/letter, ×1.5 if the deed's family severity >= 6. Net esteem
movement per (game day, knower, actor) held to ±ESTEEM_DAY_CAP, a process-local
tally exactly like dialogue_actions FEEL_DAY_CAP (flag flips are never capped).
The knower never judges themselves; souls with no values judge nothing; the
PLAYER is never a knower (the player has no simulated regard). A missing
ESTEEM_OF edge is created with `{score, reproach, admires}` all non-null.

Knobs (start): ESTEEM_STEP 6, ESTEEM_DAY_CAP 15, ADMIRE_ESTEEM 25,
ADMIRE_OPINION 10, ADMIRE_PULL 20 (existing), ENVY_ESTEEM 15, ENVY_OPINION -20,
ENVY_DEEPEN_OPINION 4, ENVY_DEEPEN_STRESS 3, ENVY_RELIEF_OPINION 8,
DISILLUSION_ESTEEM 20, DISILLUSION_OPINION 10, GRACE_LEAN 20.

### 3. Seeding changes

- soul.py: `N_VALUES = 5`, `HELD_AXES_DRAWN = 3`. Update the MEASURED comment
  and soul_probe's pinned distribution to the new measurement.
- esteem_core returns (score, reproach, admired) as today but the ENVY branch
  adds +ENVY_ESTEEM to score (not -20) and a separate opinion term. New
  signature returns a 4th item `opinion_delta` (admire +ADMIRE_OPINION,
  envy ENVY_OPINION, else 0). calculate_opinion and seed_default_regard STOP
  adding esteem into opinion and add `opinion_delta` instead. (Today esteem
  feeds opinion 1:1; after this, liking and respect are separate except
  through the flags.)
- schema: `ALTER TABLE ESTEEM_OF ADD admires BOOLEAN DEFAULT false` in
  POST_BIRTH_MIGRATIONS; every ESTEEM_OF CREATE (population_engine:5418,
  main.py:14616, :14678, reckoning.py:320, drama_engine._bump_edge's create
  path if any) writes `admires` explicitly.
- New worlds only. No migration of old worlds' values or scores (user policy:
  reroll rather than repair).

### 4. Wiring

- deeds.react(): after the existing opinion/trust/fear block, call
  `virtues.judge` for the deed's actor(s) with DEED_VIRTUES[kind]. Intimacy
  only betrays Chaste when the pair is not MARRIED_TO each other.
- familiarity.ensure_fact(): when it returns True for key "hidden_trait"
  (new knowledge, or an appended claim that teaches a NEW item), resolve which
  hidden trait(s) the claim discloses (`disclosed_items` against the subject's
  hidden_traits; the vampire path's BITE_FACT_CLAIM) and call
  `virtues.judge(..., shows=(), betrays=HIDDEN_VIRTUES[t], weight=1.0)`.
  NOT for via="known" household seeding at boot (that is not a discovery).
  ensure_fact is called inside transactions on some paths: judge must not
  raise (Kuzu aborts the whole txn on an exception inside it — see
  memory birth-doctor-txn-abort) — wrap its body, and do no work inside judge
  that writes a >1.5 KB string.

### 5. Readers that assume higher = better

One helper `virtues.esteem_effective(score, reproach)`:
`score` normally; `min(score, 0) - 20` when reproach. Use it at
officer_missions.py:149, span_tables REGARD_WEIGHTS use site, matches.py:186.
The dossier bar keeps the raw score; its WORD comes from the flags.

### 6. Schemes

- idle_engine grudge (:2252-2280): an envied soul becomes a grudge candidate
  for an envier who holds a BITTER trait (_ESTEEM_BITTER), after the existing
  sources (recent grievance, then IS_RIVAL), never the player.
- span_choice `_grievance_target_for`: same, same order.
- ADMIRATION SHIELDS: `_decide_understudy` and `_grievance_target_for` drop a
  target the actor admires.

### 7. Surfaces (the orchestrator writes all prompt text)

- relationship_text: an admiration word + noun phrase (e.g. the dossier word
  "Holds you up as the measure of what a person should be"); envy keeps
  "Cannot forgive you for being what they are not".
- main.py speaker prompt: an ADMIRATION line beside the envy line (:4839).
- reckoning referee: admiration line beside `_reproach_lines`.
- No canned spoken text anywhere (user rule): these are UI/narration words and
  prompt facts, never a soul's line.

### 8. Probe

NEW backend/db/esteem_probe.py on its own tiny Kuzu DB: map completeness
(every catalog kind has an entry; every pole is a real value pole; HIDDEN map
keys are real hidden traits), THE AXIS RULE (a Cynical-valuing soul's
esteem RISES on learning Heretic; a Zealous one's falls; a Greedy-valuing
soul's falls at a gift), each judge branch (earn admire, earn envy,
deepen, disillusion, envy relief, grace), the day cap, the player never a
knower, no-values knower does nothing, flags never re-roll for the same
(pair, pole), ensure_fact hidden-trait hook fires once and not for via='known',
esteem_effective. Plus soul_probe's re-pinned distribution.

## The player's eye

- What the player will SEE: the esteem bar actually moving after public deeds;
  envy and admiration appearing on dossiers after you act, not only at
  meeting; enviers going cold and scheming against each other; admirers
  falling hard when you are caught out.
- Ways the player might try what this plan has not accounted for:
  - FARMING esteem with repeated cheap virtuous deeds (gift spam) — the day cap
    holds it to 15 per watcher per day; flags roll once per pole.
  - Wanting to MAKE someone envious or win an envier over — the grace path is
    the designed answer; it must be reachable with an ordinary gift.
  - Expecting a hidden-trait discovery to hurt among the PIOUS especially —
    it does only through values (a Zealous soul learning Heretic).
  - Doing a virtuous deed UNSEEN — no witness, no esteem; that is honest.

## Phases and ownership (parallel builders, one concern each)

- P1 (Sonnet): db/virtues.py (maps + judge + esteem_effective + day tally),
  schema migration, db/esteem_probe.py.
- P2 (Sonnet, after P1): seeding — soul.py knobs, generator.esteem_core /
  calculate_opinion / calculate_esteem, population_engine writer,
  main.py seed_default_regard + backfill, soul_probe re-pin.
- P3 (Sonnet, after P1): wiring — deeds.react, familiarity.ensure_fact hook.
- P4 (Sonnet, after P1): readers + schemes — officer_missions, span_tables use
  site, matches, idle_engine grudge + shield, span_choice.
- P5 (Opus, orchestrator): every prompt/UI word (relationship_text, main.py
  prompt lines, reckoning referee line).
- Gate: tsc (if TS touched), each builder's own probes only; the orchestrator
  runs `run_probes.py --changed` once at the end. No full suite unless the user
  asks (10-20 bug batches have been merging without it on their word).

## Argon plan review (10-20) — accepted fixes; THESE OVERRIDE the sections above

B1. judge() is called in deeds.react() RIGHT AFTER the `_is_player` and
    `_reacted_to_affair` guards — BEFORE the NEW_KINDS regard/shame early
    returns, the gift/beneficiary return and the stake_of return (deeds.py
    ~1950-1966), or no virtuous deed ever reaches it. And life_deeds.know()
    (~:214) defaults `feel = bool((spec and spec.regard) or kind in
    virtues.DEED_VIRTUES_LIVE)` where DEED_VIRTUES_LIVE = kinds whose entry is
    non-empty, so feasts/vows/battles are felt. Check every other
    `deeds.learn(..., feel=False)` caller that is NOT world-gen (via='worldgen'
    already skips) and list them in the summary.
B2. esteem_core / calculate_esteem keep a 3-tuple return? NO: they return
    (score, reproach, admired, opinion_delta). Update EVERY unpacker:
    population_engine.py ~6900, main.py ~14600 and ~14674, soul_probe.py
    ~219-222 and ~260. population_engine stores (est, reproach, admired) in
    char.esteems (~6915) and unpacks 3 at ~5432/5438, writing `admires`.
    calculate_opinion KEEPS its keyword name `esteem=` (callers pass the
    opinion_delta through it) — renaming would break soul_probe:260.
B3. The hidden-trait hook diffs what is disclosed: inside ensure_fact, when
    key == "hidden_trait", compute
    before = set(disclosed_items(conn, viewer, subject, "hidden_trait", hid, strict=True))
    (empty when no row existed), do the write/append, compute `after` the same
    way, and judge ONLY `sorted(after - before)`. ensure_fact returns False on
    an append (familiarity.py ~208) — do not gate on its return value. Never
    call disclosed_items without strict=True (it fails open to EVERY trait).
    Skip via in ("known", "claimed").
B4. A new column `rolled STRING DEFAULT ''` on ESTEEM_OF: the comma-joined
    poles this knower has already rolled grace-or-gall on for this actor. A
    pole in `rolled` never rolls again, even after a flag breaks (no
    disillusion/grace re-roll farming of +20 attraction). The GRACE roll is
    once per (pair, deed_id). Every ESTEEM_OF CREATE writes rolled: '' (Kuzu
    law: never a NULL string). And judge() snapshots
    was_envious/was_admiring BEFORE its pole loop: within ONE call a flag that
    was just earned cannot also deepen, and a flag broken cannot be re-earned.
B5. Every ESTEEM_OF reader that feeds a surface reads `admires` too:
    player_api.py ~224, main.py ~3845/~3853/~3868 (_batch_all_relations,
    _rel_of), edge_memory_engine.py ~482/~507; relationship_text gets an
    `admires=` kwarg on _esteem_word (~227), regard_nouns_third, regard_words_third
    (~325-402), regard_bars (~446). (relationship_text.py lives in backend/,
    not backend/db/.)
B6. Envy as grudge (idle_engine ~2252-2287): only a LIVE soul on this keep's
    roster, never the player; grudge dict carries "is_player": False
    explicitly; `over` = "bitter envy", added to snapshot_facts._GRUDGE_OVER
    (~229) so the idle prompt says grudge, not rival. The ADMIRATION SHIELD
    applies at grudge SELECTION too (an admired soul never becomes the
    grudge, from any source) as well as in _execute.
B7. soul_probe ~95-96: re-pin the contradiction band to the new measurement
    and the "nobody falls short of ALL" check to `max(sf) < N_VALUES` with the
    new measured max reported.
S1. judge(conn, knower, actor, shows, betrays, weight, why, deed_id="",
    graced=False). In react(): graced = the knower holds INVOLVED_IN role
    beneficiary/saved/captive, OR role 'victim' on prisoner_released /
    prisoner_ransomed. Map `prisoner_ransomed` (the kind live play mints;
    `ransom_paid` is never minted live) — but its ACTOR is the captor who took
    the gold, so it shows nothing about the captor's virtue: keep it
    ((), ()) and let graced carry it.
S2. drama_engine._bump_edge's CREATE path (~2303) and
    religion_mechanics._bump_edge (~293) write {score, reproach: false,
    admires: false, rolled: ''} for ESTEEM_OF; soul_probe's private schema
    (~277) gains the two columns.
S3. esteem_effective is applied ONCE inside officer_missions.rel() (~244)
    when name == "esteem" (it serves contest_terms, span_pursuits and
    matches). The referee's regard line (reckoning.py ~197-201) and the memory
    consolidation prompt (main.py ~11655-11661) annotate envy: "+15 (envious)".
S4. react() judges role in ("actor", "partner") (never the knower); intimacy
    betrays Chaste unless the actor/partner pair is MARRIED_TO.
    A confession teaching hidden_trait AND secret in one turn may judge the
    same betrayal twice (trait + bridged deed): judge keeps a process-local
    set of (day, knower, actor, pole, 'betray'|'show') and a FLAG transition
    (earn/break/deepen) fires at most once per that key per game day.
S5. Five values raises conscience/understudy damping (idle_engine ~3648
    halves begin_scheme for Forgiving/Just/Compassionate holders: ~45% -> ~66%
    of souls). ACCEPTED as the intended cost; envy's new grudge source offsets
    it. Report the measured share in the summary.
S6. (covered by B6.)
N.  judge() never raises (it runs inside callers' transactions); the knower
    query also returns c.roles and judge returns at once for the Player.

## User decisions after the review (10-20) — THESE OVERRIDE everything above

U1. ADMIRATION'S ATTRACTION: +30 between compatible adults, +15 when the pair
    are kin OR the admirer's orientation does not run toward the other's
    gender; 0 when either is under 16. ONE rule: virtues.admire_pull(adults,
    kin, oriented) + virtues.orientation_ok(sexuality, gender, other_gender).
    The SEED roll uses it too (generator.calculate_attraction's admiration
    term, main.seed_default_regard's ADMIRE_PULL) — generator.ADMIRE_PULL goes.
U2. A BROKEN FLAG GIVES BACK WHAT IT GAVE, then the breaking deed lands
    (built in virtues.judge): disillusion = undo admiration (esteem, opinion,
    attraction) + a fall (DISILLUSION_ESTEEM 10, DISILLUSION_OPINION 10);
    envy relief = undo envy (esteem -15, opinion +20) + the betrayal step;
    grace = undo envy + admiration. Envy DEEPENING costs are not given back.
U3. THE PLAYER IS A LEGITIMATE ENVY TARGET ("I do want the player to be a
    target!!!"). B6 is REVERSED in intent: envy-as-grudge MAY pick the player;
    the grudge dict carries "is_player": True for the player so
    idle_engine._execute routes it to the existing lord lane
    (_confront_the_lord, ~:10697) — never into create_willed_thread with the
    player as cast. Real plots against the lord arrive with the next epic
    (schemes onto deeds). Non-player targets: live, on this keep's roster.
U4. Seeded flags latch their pole: the seed paths (population_engine,
    main.seed_default_regard, the backfill) write `rolled` = the comma-joined
    shortfall poles they rolled on (v in target's visible traits AND
    OPPOSITE[v] in the evaluator's traits), so a disillusioned seeded admirer
    is not re-rolled on the same pole in play.
