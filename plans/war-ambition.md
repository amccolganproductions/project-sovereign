# War ambition: rulers who prepare before they strike (DRAFT for the user, 2026-10-25 night)

> **STATUS (2026-10-29).** P1 and P2 are BUILT. P3-P5 were deferred ("start fresh after the gate",
> docs/OPEN_ITEMS.md). **The spy side of P3a now belongs to Epic C** (Schemes, Plots, Spies and Blackmail;
> design in `~/.claude/plans/fighting-schemes-death.md`, section "EPIC C"; user, 2026-10-29: "Let's just do it
> now"). Moved there, ONE design with C's spy network: section 4a.1 the spymaster's informers, 4a.3 kin abroad
> writing home (both ways), section 9 "nothing simply arrives" (every report carried by letter or in person),
> "Hear his news" (Revision 2 items 2-6: the courier fuse, informer secrecy and stipends, NPC viewers learning on
> arrival, the chip's path into the turn, the deeds), and `realm_knowledge.record_intent` - the hook by which a
> placed informer or agent reports a rival's war preparations. **Also moved (user, 2026-10-29, later the same
> day): 4a.2 the chancellor's envoy staff** (Revision 2 item 1: widen `envoy_candidates`, cap from his diplomacy
> skill) - Epic C builds the council STAFFS together. **Still HERE, still deferred:** 4a.4 the free road-rumours (merchants, border folk; pilgrims wait
> for v2.18), section 4's monthly sensing pass and NPC counter-preparation, section 5 (the ruler knows his own
> plan; his council knows their part - prompts), the Rulers window intent line and the Military tab's threats
> (P4), the P5 warning instrument, and the 5-year sim. Epic C builds the intent store's write side; P3/P4 read it.

## The user's ask
"Is there currently any AI logic where a ruler might see an opportunity to press a war, but they
realise they aren't strong enough yet, so they spend time building up their army and war chest, pull in
alliances, etc, and then declare war."

Then, on approving the plan: "Just make sure that neighbours, with good intel, can sense a ruler
preparing for war, and that if the player should happen to bump into that ruler, then that ruler knows
what they are up to and what stage in the plan they are at."

## Today (read 10-25)
- Declaration is a weekly keyed roll per realm pair per cause (`war_engine._evaluate_realm`, ~1150-1200):
  `p = base_p x strength_factor x temperament x hate x church`.
  - A ruler too weak has p = 0. He forgets, and rolls fresh next week.
- Since fix1 the strength is judged on the battle's own arithmetic (`_judged_ratio`). More wars are now
  judged unwinnable, so without this plan more rulers simply sit.
- **A general war chest is kept back from building** (`ruler_ai.reserve_of`, `war_chest_of`). Nothing
  saves toward a chosen war.
- **Allies are called only after a declaration** (`alliances.ai_calls`). `alliances.ai_month` offers one
  pact a month world-wide, and only between rulers already bound by marriage.
- **NPC rulers neither drill nor raise companies.** `finance_military.hire_company` and drill are the
  player's.
- **Intel exists:**
  - spy and embassy missions (`officer_missions`);
  - what a viewer knows of a realm, with freshness (`realm_knowledge.report_of`);
  - the councillors' reports (`council_intel`);
  - an NPC ruler's and his officers' court facts in talk (`realm_facts.court_lines`, at most 4 lines);
  - secrets (`secret_store`).

## The design

### 1. The ambition (one store)
`war_state["ambitions"][attacker_top]` = {target_top, cause, since, stage, stage_since, chest_goal_d,
host_goal, sought: [titles], signs: {...}, why}. A realm has at most one.

- **Born** in `_evaluate_realm`. When a cause is valid and the temperament roll passes, but the judged
  ratio is below the ruler's bar, the ruler records an ambition instead of nothing. Keyed, no random.
  - The roll is the same one that would have declared, so ambitious, bold and zealous rulers form them
    more often. The validity check runs only after the roll passes, as today, so this stays cheap.
- **Dies** when:
  - the cause lapses (the claim expires, the faiths make peace, a truce is minted);
  - the target becomes his ally or kin by marriage;
  - years pass with the gap not closing (patience by temperament: rationality and boldness);
  - he dies. His heir re-judges by his own temper; he may take it up, and that is a deed the court
    remembers.
- The player never holds one; he prepares by his own choices. But he can be anyone's target.

### 2. The stages (what he is doing about it)
Each month the ruler re-judges the war (the same `_judged_ratio`, plus the banners of allies who have
promised) and works on the BIGGEST gap. The stage is that gap. It is a record, not a script.

1. **Filling the chest:**
   - `chest_goal_d` = the war chest that war needs (`war_chest_of` on the expected host, about 60 days).
   - His reserve rises to it, so works wait (`reserve_of`'s chest term becomes the ambition's goal).
2. **Raising the host:**
   - The NPC marshal drills the levy and raises companies: an NPC door onto
     `finance_military.hire_company` and the drill. They are paid to the folk who serve, and arms come
     from the county store at its price.
   - Where the edge gap is walls or ground, he raises more men.
3. **Seeking friends:**
   - Envoys ride to the target's rivals, to lords of his own faith in a holy cause, and to a strong
     neighbour for a marriage.
   - This is an ambition-targeted offer in `alliances.ai_month`. The once-a-month world-wide cap is
     lifted for ambitions; the marriage-bound rule stays for idle offers.
   - A pact is a promise, counted in the re-judge.
4. **Ready:**
   - The judged ratio, with allies, passes his bar. He waits his moment: the campaigning season,
     sooner when bold, later when cautious.
   - Then he declares through the normal door (`_declare_war`); the allies are called as today.

### 3. Signs (what preparation looks like from outside)
Each stage leaves real signs, recorded on the ambition (`signs`) with a strength:
- **Chest:** his works stop and his chest swells.
- **Host:**
  - musters at drill;
  - companies raised;
  - arms bought (the arms price rises in his counties' markets);
  - smiths busy.
- **Friends:** couriers riding to the target's rivals; a marriage sought.
- **Ready:** the host gathers.

The signs exist whether anyone sees them.

### 4. Sensing: neighbours with good intel see it coming (the user's first condition)
Monthly, keyed, for each realm that borders the preparer or is his target, plus any realm with a fresh
spy report on him.

- **The chance** comes from:
  - the viewer's spymaster's intrigue;
  - the freshness of what he knows (`realm_knowledge`: a fresh spy report, an embassy, or nothing);
  - being the target (the most watchful);
  - sharing a border;
  - merchants on a shared trade route;
  - the strength of the signs (a raised host is hard to hide; a swelling chest is easy).
- **What is sensed** has three levels. It is stored in `realm_knowledge`, the viewer's one store of what
  he knows of a realm, as an `intent` entry with a day, so it ages like the rest:
  - **rumour:** "he is arming";
  - **signs:** "he is arming, and his envoys ride to X", aim unknown;
  - **sure:** target, cause and stage. Only from a spy mission, or from a councillor of his who talks.
- **The NPC response** (natural, no new rules for the outcome):
  - The sensed target re-judges and prepares in turn: reserve, walls in `ruler_ai`'s priorities, his own
    friends.
  - Or, if he judges himself the stronger, he strikes first. That is the same `_evaluate_realm` with the
    sensed threat as a weight.
  - Third realms may promise to one side.
- **The player:**
  - His spymaster and chancellor bring it in their reports (`council_intel`). These are facts in the
    councillor's prompt, never canned speech.
  - The Rulers window shows the intent at the level known: fixed UI text, with an age.
  - A spy mission sent at a realm with a rumour can make it sure.

### 5. The ruler knows his own plan (the user's second condition)
When the player meets him, his talk carries his ambition as plain fact (`realm_facts.court_lines`):
- whom he means to fight, over what cause;
- where the plan stands, in words, never numbers:
  - "the chest is not yet full";
  - "the levy is at drill";
  - "your envoys are with the Count of Y";
  - "you are ready and await the season".

Prompt rules:
- It is framed as his own counsel, using the house's existing frame for a private matter (the secrets
  block's wording, `secret_store`), so the model knows it is not common talk.
- **No instruction on what to say, and no example lines.** Whether he lets it slip, boasts, or lies
  smoothly is his character's (house prompt law).
- If the player IS the target, the line says so plainly, and his regard reads accordingly.
- **His council knows their part:**
  - the marshal knows the host;
  - the steward knows the chest;
  - the chancellor knows the envoys;
  - the spymaster knows all of it.
  - A councillor who talks is the "sure" door in section 4. He spills only when the player wins it
    through a chip: bribe, spy, gift, the existing secret doors.
- **What the player hears in talk stays talk.** The Rulers window learns only through intel and the
  secret doors. The player acts and learns by chips only.

### 6. Balance and the economy
- An ambition spends real coin in real places:
  - companies and drill pay the folk;
  - arms come out of the stores and push prices up;
  - envoys are paid.
- A ruler who prepares grows poorer and stronger. His works wait, so his county grows more slowly. That
  is the natural cost of ambition.

### 7. Phases
- **P1 (Sonnet):**
  - the ambition store, its birth and death, and the monthly re-judge and stage;
  - the chest goal through `reserve_of`;
  - probes.
- **P2 (Sonnet):**
  - the NPC marshal's drill and companies (an NPC door onto finance_military);
  - ambition-targeted alliance and marriage offers;
  - probes.
- **P3 (Sonnet):**
  - signs and sensing into `realm_knowledge`;
  - the NPC counter-preparation and the pre-emptive strike weight;
  - probes.
- **P4 (Opus, mine):**
  - the prompt lines (court_lines for the ruler and his council; the councillors' reports);
  - the Rulers window intent line, the map, and the war counsel;
  - A/B-check the prompt for parroting.
- **Reviews:** Argon on this plan before P1, and on the diff before the user sees it.
- **Then a 5-year sim.** Targets:
  - wars declared per year back to the pre-epic ~2;
  - most wars preceded by an ambition;
  - attackers winning a real share (not 1 in 9);
  - the median months from ambition to declaration;
  - ambitions abandoned;
  - targets that sensed it before the declaration.

### 8. Probes
- **The ambition lifecycle:**
  - a weak but ambitious ruler forms an ambition instead of declaring;
  - the stage moves as gaps close;
  - he declares when ready;
  - he abandons when the cause lapses.
- **Sensing:**
  - a target with a fresh spy report learns the target and stage;
  - a blind neighbour learns nothing;
  - the levels age.
- **Prompt:** court_lines for the preparing ruler and for his marshal carry the stage, with no number
  and no example line.
- **Conservation:** every company, drill and envoy cost lands in a real purse.

## Open questions for the user
1. Should the player's council PROPOSE an ambition to him: "my lord, the Count of X is weak and his
   claim is yours, shall we prepare?" It would be a council motion; he decides by chip.
2. Should a sure sensing by the target let the player send a warning, or an ultimatum, through
   existing diplomacy chips?

## Revision 1: after Argon's plan review (2026-10-25 night; logs/war_ambition/out.json)
The review found 4 blockers and 5 highs. All are accepted, with the decisions below. These override the
sections above where they differ.

1. **The ambition's birth is reachable (blocker).** Today `_evaluate_realm` returns early when the chest
   is short (~1121), and `strength_factor` is 0 below `min_ratio`, so the roll can never pass.
   - Pass the war `state` in (it is saved by `daily_pass` ~718; never load or save it inside).
   - Move the chest check after the cause roll, so a short chest turns a passing roll into an
     ambition.
   - Below the bar but above a reachable floor (`ratio >= 0.5 x min_ratio`: what drill, companies and
     allies can bridge), an `ambition_f` lets the roll pass and records the ambition instead of
     declaring.
2. **Alliances (blocker).** Every alliance read and prune requires a marriage bond (`alliances.py`
   ~294-295, ~474-479, ~705-706, ~765, ~796).
   - ONE store: a consent may carry `"against": target_top`, a war-pact.
   - `offer_why`, `_arrive_offer`, `_answer_offer` and `allied()` accept a marriage bond OR a live
     ambition on that target.
   - When the ambition dies without a war, the pact lapses with no `alliance_broken` deed.
   - Marriage seeking goes through `matches` (`matches.ai_month` ~794), not alliances.
3. **NPC military (blocker).** `finance_sweep` runs the drill and companies for the player only (~211,
   ~367). `hire_company` checks the player's titles, loads and saves finance state itself, takes store
   arms for 0d, and burns the outland surcharge.
   - Build an in-memory NPC military step inside `ruler_ai.month`: drill and company wages paid to the
     seat county's folk through `_pool_pay` and `res["folk_credit"]`; `drill_next -> drill` promoted.
   - A company needs `COMPANY_ARMS_CRATES` in a held county's store, bought at the store price and paid
     into that county.
   - If the store is short, arms go on the county's wants so merchants bring them. There is no outland
     burn for NPCs.
4. **Rulers' seats (blocker).** A Duke's or King's capital is the Duchy or Kingdom node.
   - `_county_adders` now falls back to the county he lives in. **FIXED in fix1, 10-25.**
   - NPC drill and companies are recorded on the top title. Company slots are read across his held
     counties.
   - In stage 2, a ruler with no free company slot sets his `ruler_ai` building goal to a war work
     (muster yard, barracks, stables).
5. **Catch-up law (high):**
   - Never write `TitleNode.military_strength` inside the month: read `manpower.effective_strength_of`.
   - Pass the simulated `d_ord` into every `realm_knowledge.Survey` (never `world_day`).
   - Refresh `_EvaluationContext` when a multi-day jump crosses a month.
6. **Runaways (high):**
   - `_judged_ratio` counts at most `AI_CALL_MAX` (2) unconflicted allies on BOTH sides, weighted
     `COMMIT_ALLY / HOST_COMMIT_FRAC`.
   - **Stand down:** with no war, no ambition and no fresh sensed threat, a ruler whose month runs at a
     loss, or whose chest is under his reserve, stops the drill and disbands companies. The arms race
     ends when the money does.
   - **An ambition is abandoned** after `patience` months without closing the gap: 6-24 months by
     rationality against boldness, a rate inside the formula. It is also abandoned when the ruler
     falls into arrears or debt.
   - **Pre-emption only on "sure":** "sure" knowledge that HE is the target, AND a valid cause of his
     own. Rumours never start wars.
7. **Prompt wiring (high), P4, mine:**
   - The ambition line goes FIRST in `realm_facts.court_lines`, before the `[:4]` cut.
   - Add the chancellor and spymaster to `realm_facts.OFFICERS`.
   - The player's councillors get sensed threats through `finance_facts.chest_facts`, with `spymaster`
     added to `OFFICER_TOKENS`. `council_intel` stays UI-only.
   - Stage words come from 2-3 `_pick` variants, with no numbers.
   - The private-counsel clause reuses the existing one (`main.py` ~6513: "your own counsel, not
     common talk; you do not blurt it"). The line in section 5 citing `secret_store` is withdrawn:
     that store has no prompt framing.
8. **"Sure" needs explicit hooks (high).** `secret_store` and `_spy_secret` expose shameful deeds only.
   `realm_knowledge.record_intent(...)` is called from two places:
   - a successful `spy_on_realm` against a realm with an ambition;
   - the parley's bribe or extraction success against the preparer or his marshal, steward,
     chancellor or spymaster.
9. **Player edge cases (high).** An ambition ends at once when:
   - the two realms come under one liege;
   - the target loses all land;
   - a marriage binds the houses.

   Also:
   - Stage 2 needs a seated, free marshal: not imprisoned, not dead. Capture him and the drilling
     stops.
   - The heir taking up an ambition is a new deed kind with its `DEED_VIRTUES` entry (Duty).
   - Intent knowledge expires after 90 days, or at once when the war is declared or the ambition dies.
10. **Perf (medium).** Sensing runs post-commit on the 1st, over the live ambitions only:
    - one graph read, one spymaster read, one merchant journeys read;
    - one `realm_knowledge` load and one save.

### The open questions, decided
- **Q1, the council and an opportunity** (user: only when there is a cause).
  - The player holds no ambition record.
  - When a neighbour is weak and a cause exists, his marshal or chancellor knows it as a plain fact in
    counsel (`finance_facts`), and says it in their own words.
  - With no cause but a tempting prize, the chancellor's fact is that a claim could be found
    (`fabricate_claim`).
  - The player then acts by his own chips.
- **Q2, warnings and ultimatums** (user: "Sounds fun").
  - Today an ultimatum is a war declaration with terms, which needs a cause.
  - A WARNING is a new diplomacy instrument: a letter through `post_engine`, `diplomacy.register_kind`,
    and an AI answer rolled on temperament (back down, deny, defy).
  - It is its own phase, **P5**, after P4.

## Section 4a: intelligence is a staff (user, 10-25 night), folded in

> **2026-10-29: 4a.1 (informers), 4a.3 (kin abroad) and section 9 (carriers) MOVED to Epic C** - see the status
> block at the top. They are kept below as the record of what the user asked for; Epic C's design governs.
> 4a.2 (envoys) moved too, later the same day. 4a.4 (road-rumours) stays with this plan.

User: "the number of spies and diplomats should scale [like knights] ... It'll be hard to keep track of
more than one or two rival rulers before you're out of resources. I'm not saying get rid of the
spymaster, but maybe they should be in charge of a number of spies. Same with chancellor." On kin
abroad: "Of course they would spy secretly."

## Today (read 10-25)
- One mission per officer at a time (`officer_missions.start_mission`, `active_of`, ~803).
- `spy_on_realm` is about 12-20 days' work plus the ride, 120d a month, and gives REAL figures for 360
  days.
- `embassy` is 10-20 days, 90d a month, and gives KNOWN band words for 730 days.
- So one spymaster keeps one or two rivals in view.

## The shape: how a medieval court actually knew things
Information came through people. Each source below is a real person or a real flow already in the
world, and each feeds the viewer's ONE store of what he knows (`realm_knowledge`, the same intent
entry as section 4, with its day and its level: rumour, signs, sure).

### 1. The spymaster's informers (paid, placed, deniable)
- **An informer is a soul in a rival's household:** a servant, a clerk or a squire. He is kept on a
  retainer: a stipend paid monthly from the lord's chest into the informer's purse, a real transfer.
- **Recruiting one** is a spymaster mission: the existing `spy_on_realm` contest, extended. On success
  an informer is placed. He is a named soul of that court, picked among the rival's staff by keyed
  roll, weighted by greed, low loyalty to his lord, and grievance (unpaid wages from fix1 H2 make men
  bribable).
- **While placed, he reports monthly.**
  - The rival's picture stays fresh at "signs" level.
  - "Sure" comes when a preparation's stage touches his post: a servant overhears the council; the
    marshal's groom sees the drill.
- **How many the spymaster can handle** comes from his intrigue skill (a handler's span, like a
  captain's knights). Past it, reports thin. **How many the lord can afford** comes from the chest.
  No fixed cap.
- **An informer can be caught.** It is a monthly keyed chance from the rival spymaster's intrigue and
  how long he has been in place.
  - It becomes a deed (betrayal) in that court, and an incident between the realms: opinion falls,
    and it is a cause weight.
  - The informer may hang. The player's eye: he chose to place him, and he sees the cost.

### 2. The chancellor's envoys (a staff, not one rider)
- **Envoys are men of the household:** clerks, chaplains and household knights who can carry a letter
  and a message.
- **How many can be on the road at once** comes from the chancellor's diplomacy skill and the household
  souls fit to go (literate or of rank). Each envoy's ride is paid: his keep along the road goes to
  the folk of the counties he passes, and the host's welcome to the host.
- **The embassy mission** remains the formal look (`embassy`, KNOWN for 730 days). It can now run
  several at once, one per envoy.

### 3. Kin abroad: the household's natural informants (the user's favourite)
- **A daughter, sister or son married into another house** writes home. A kinsman at another court as
  a ward, a squire or a guest is the same.
- **Whether they pass news, and how much,** comes from:
  - their regard for their birth family against the house they married into;
  - their temperament: honesty, loyalty, intrigue;
  - how they are treated where they live. A neglected wife writes more.
  - It is keyed monthly. Most kin pass small news ("rumour"); a few with intrigue and a grudge pass
    real secrets ("signs", sometimes "sure").
- **It runs both ways.**
  - A spouse who married INTO the player's house may write home about the player.
  - An NPC lord's daughter at a rival court feeds her father.
  - Any court can find its in-law writing letters: the existing knowers door, with the secret letter as
    evidence. That is a deed of betrayal, and a marriage under strain.
- **The letters:**
  - A letter from kin reaches the player as a real letter, through the existing couriers and the F8
    inbox path.
  - Its words are model-written in the kin's voice. **NO canned voice text.** The facts it carries are
    the sensed intent at its level.
  - Its arrival also updates the Rulers window's intent line, with fixed UI text and its age.
- **A kinsman who refuses to spy** is a choice the player cannot force. A chip could ASK (a request
  carried in a letter), and the kin's regard and temperament answer.

### 4. Free sources already in the world (rumour, sometimes signs)
- **Merchants:** a trader whose route passes the rival's markets carries what he saw (arms prices up,
  grain bought up, men at drill) to the markets he visits next. This rides the existing
  `merchant_travel` route data. It is free, slow, and rumour-level.
- **Pilgrims and clergy:** souls returning from a holy site (v2.18) and the clergy's correspondence
  carry news of the realms on the road. Rumour-level.
- **The folk of a border county** see a host gather across the river. A muster on the border is
  "signs" for the neighbour, free.

### 5. NPCs live by the same rules
NPC spymasters place informers, NPC chancellors send envoys, and NPC kin write home. All of it uses the
same stores and the same monthly keyed passes. A lord with a sharp spymaster, a merchant city on his
border and a daughter at the rival's court sees war coming months sooner. A blind, friendless lord is
surprised. That is natural, with no cap.

### 6. Where the player sees it
- **The Rulers window, per realm:**
  - what is known of the realm, the intent at its level, its age, and its source ("from your
    informer", "your sister writes", "merchants say");
  - your informers placed there, and their stipends.
- **The Military tab:** a "threats" block listing who is believed to be preparing against you, how
  sure you are, and links to their entries.
- **The council:**
  - the spymaster's and chancellor's reports in their own words (prompt facts, `council_intel`);
  - the spymaster's staff, the informers, as a roster like the knights' (pay, place, recall), each
    action a chip.

### 7. Perf
- **Monthly:**
  - one read of all placed informers and their hosts' ambition stages;
  - one read of married-abroad kin (MARRIED_TO across houses, cached per pass);
  - merchants from the trade state already in memory.
- One batched write: knowledge entries and stipends.
- No per-pair Cypher in a loop.

### 8. Phases
This lands as **P3a, before P3** (sensing). P3's sensing then reads these sources, not a single flat
chance:
- the informer store and recruitment, extending the spy contest;
- the envoy staff;
- kin letters both ways;
- merchant, pilgrim and border rumours;
- probes:
  - an informer's stipend lands in his purse;
  - a caught informer makes a deed;
  - a neglected wife abroad writes more;
  - a spouse writes home about the player;
  - a merchant carries a rumour one market on.

### 9. Nothing simply arrives: every report is carried (user, 2026-10-25 night)
User: "The spy report UI would need to report where the info came from. Does the kin write to you or
your spymaster? The reports shouldn't just simply arrive, they should be mailed or delivered in
person."

**Each knowledge entry records its whole chain:**
- **source:** the informer, the sister or the merchant;
- **who carried it, and how:** a letter by courier, or in person;
- **who it reached:** you, or your spymaster first;
- **seen_day** (when it was true) and **reached_day** (when you learned it).

A letter from a far court is weeks old when it lands. The UI says both dates: "seen at Martinmas,
reached you a fortnight later".

**Who each source reports to (who they are loyal to):**
- **Kin write to their FAMILY, not to an office.**
  - A daughter writes to her father or mother. A sister writes to the sibling she is closest to (highest
    regard among the house's kin).
  - When that is the player, the letter comes to him. When it is his mother, she holds the news until
    she sees him, or writes to him if he is away.
  - Kin are no man's agent. A letter from a sister is a family letter with news in it, in her own
    model-written voice.
- **Informers report to their HANDLER, the spymaster.**
  - An informer cannot write openly. His news rides with a go-between (a pedlar, a merchant, a
    carter) to the spymaster: a real letter on a real carrier, through `post_engine`'s riders and,
    where they exist, the merchants' journeys.
  - The spymaster then brings it to his lord **in person**. It is a pending report he holds. When the
    lord next speaks with him, at council or in a talk, the report is delivered:
    - the knowledge entry lands, stamped "from your spymaster, by his man in <court>";
    - the spymaster's prompt carries it as plain fact he has come to tell. It is not a canned line;
      he says it in his own words.
  - **Urgency:** if the lord is away and the news is "sure" and aimed at the lord's own realm, the
    spymaster writes, or rides himself if it is grave. A delay the player can feel, but not a silence.
- **Envoys report on their return,** in person to their lord (the chancellor's report follows at
  council), and carry letters home on the way.
- **Merchants and pilgrims tell whoever they talk to.** The news reaches a market. The steward or
  spymaster picks it up there, as a rumour they hold until they see the lord. The lord can also hear
  it himself, by speaking with the merchant.

**The physical post (reuse `post_engine`, ONE door; never a second mail system):**
- Every carried report is a letter item (`create_letter`, the single choke point), riding a real
  courier or carter.
- So it can be **late** (the roads, the weather), **lost** (the courier dies and the satchel is
  requeued) or **intercepted** (a letter in a post nook is stealable, as post_engine already says).
- **A rival's spymaster may read your sister's letter before you do.** Counter-intelligence comes free
  from the physical layer, and he learns that she writes to you.
- A letter's intent field marks it as news. Its facts are the knowledge entry it delivers WHEN THE
  RECIPIENT READS IT, not when it is minted.

**What the player sees:**
- **Letters:** in his letters as any letter, written in the sender's voice by the model, from the facts.
- **The Rulers window, per realm:** each line of intent shows its source, carrier, seen-day and
  reached-day:
  - "Arming; envoys to the Count of Y. Your sister Matilda writes, seen in Lent, reached you at
    Easter."
  - "Sure: means war on you over the Wessex claim; the levy at drill. Your spymaster, from his man
    in the Duke's kitchens, a week ago."
- **The council:** a spymaster with a report waiting shows a mark ("has news for you"), so the player
  knows to call him. Calling him in is a chip or a summons.

**Phasing:** P3a builds the carriers with the sources. Sensing in P3 creates PENDING reports held by a
person or riding in a letter. Knowledge lands only on delivery: a letter read, or a meeting held.

## Phases (revised)
- **P1:** the ambition store, birth and death (Revision 1 items 1, 5, 6, 9); the chest goal. BUILT.
- **P2:** NPC military in `ruler_ai` (item 3), war works (item 4), war-pacts and matches (item 2). BUILT.
- **P3a:** the intel staffs and carriers (section 4a, including 9: nothing simply arrives). **Informers, kin
  abroad, the carriers, "Hear his news" and the envoy staff MOVED to Epic C (2026-10-29)**; the
  road-rumours remain here.
- **P3:** sensing as pending reports, delivered by letter or in person; NPC counter-preparation; "sure"
  hooks (item 8). (A spy's "sure" report is written by Epic C's network through `record_intent`.)
- **P4 (Opus):** prompts (item 7), the Rulers window (source, carrier, seen and reached), the Military
  tab's threats. (The spymaster's informer roster is Epic C's spy staff, in its Intrigue book.)
- **P5:** the warning instrument.
- **Reviews:** Argon reviews this revision, then the diff of each phase.
- **Then a 5-year sim** with the section 7 targets.

### Reports are knowledge: delivered by a letter read, or by a chip (user, 10-25 night)
- **A report is neither a chip nor a deed.** It is what the lord KNOWS of a realm, and lives in
  `realm_knowledge`, the store the Rulers window already reads.
- **By letter:** reading the letter delivers it.
- **In person:** a councillor or visitor holding a pending report shows a Matters chip in talk, "Hear
  his news", beside "What you owe".
  - Choosing it delivers the knowledge, and his prompt carries the facts to tell in his own words.
  - Unasked, the report waits. A "has news" mark on him in the council view reminds the lord.
  - The player acts only through chips; he chooses when he is told.
- **Deeds only where something was DONE:**
  - an informer caught (betrayal);
  - kin caught writing home (betrayal, a marriage strained);
  - an heir taking up an ambition (Duty).

## Revision 2: after Argon's second review (2026-10-26 night; logs/war_ambition/out_rev1.json)
Argon confirms Revision 1 answers all nine first findings. Section 4a (intel) had 3 blockers, 3 highs and
1 medium, all ACCEPTED below; these override section 4a where they differ. P1-P2 are unaffected; this
shapes P3a and P3.

1. **ONE envoy staff.** Resident envoys already exist (`diplomacy.py` ~918-1304,
   `diplomacy_state["envoys"]`, stipend paid, `envoy_news`).
   - Section 4a.2 builds on them; there is no second system and no multi-instance embassy mission.
   - Widen `diplomacy.envoy_candidates` to household clerks, chaplains and household knights.
   - The cap comes from the chancellor's diplomacy skill (`envoy_max_of`, 3 at skill 10-14 so
     `council_missions_probe` holds).
   - `embassy` stays the chancellor's own formal mission.
2. **Carried, deterministically.** A report travels on a courier fuse
   (`diplomacy.courier_days`, `arrive_day = day + days`, as `diplomacy._seal` does).
   - **NPC viewers and the informer-to-spymaster leg:** the report resolves in `daily_step` on
     `day >= arrive_day`. No `post_engine` items are minted, so a catch-up stays equal to day-by-day,
     and the 4-rider and 40-letter caps are not swamped.
   - **Letters to the PLAYER** (kin, envoy dispatches, the P5 warning):
     - minted on `arrive_day` as a real letter (`deliver="in"`, `origin="drama"`,
       `drama_ev=report_key`);
     - the body is in the sender's voice, written by the model when it is up;
     - with no model, the letter waits rather than carrying canned speech.
   - The user's "mailed or delivered in person" holds: every report takes its road time, and the
     player's arrive as letters or through a person.
3. **Informers are secret.**
   - They are stored in `finance_state["informers"]`.
   - The player's informer stipends ride a dedicated `informer_payees` line, settled straight into
     the informer's purse. They never enter `wage_book`, `wage_arrears` or the Household roll.
   - An unpaid month pauses his reports.
   - NPC rulers pay theirs in `ruler_ai.month` (`_pool_pay` plus a credit statement).
4. **NPC viewers learn on arrival** (they have no chips): an arrived report commits to
   `realm_knowledge` on its `arrive_day`. The existing mission writes (`record_known`,
   `record_report`) are unchanged.
   - The PLAYER's in-person news is staged in `pending_news[speaker]` and lands through the chip
     (item 5).
5. **"Hear his news" has a real path into the turn.**
   - `chip_menu_payload` gains `news_from`.
   - The client arms `{verb: "hear_news", target_cid, news_key}`.
   - `_execute_player_tokens` pops the pending report, writes `realm_knowledge.record_ambition`, and
     adds a plain-fact beat for the speaker's turn.
   - `spymaster` joins `finance_facts.OFFICER_TOKENS`.
6. **Deeds on real poles** (`traits.json` has no "Duty" or "betrayal"):
   - `informer_service` and `kin_informant` are concealment deeds: `betrays=("Loyal","Honest")`,
     recorded via `deeds.record` when the act begins. Uncovering one is `deeds.learn(..., "evidence")`.
   - `ambition_taken_up` is a statecraft deed: `shows=("Loyal",)`.
   - Update `deed_catalog.REACTIONS` and the `esteem_probe` count.
   - Extend `officer_missions._watch` weekly over the courts holding informers.
7. **Pilgrim and clergy road-rumour** waits until v2.18 adds physical pilgrim journeys. P3a's road
   rumour rides `merchant_travel` journeys only.
