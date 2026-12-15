# Plots against the lord — design draft (2026-10-06, for the user to shape)

> Status: **design only, nothing built.** Written overnight at the user's request ("design doc only").
> Every decision below marked **[USER]** is the user's to make; everything else is a proposal.
> The factual inventory behind it (file:line for every lever) was gathered read-only on 10-06.

## Why

The user's rule for the idle engine: NPCs should feel like real role-playing players who are also in
the game — they see, want, and act to get what they want. Today a soul with a grievance against the
lord can only brood. The idle prompt even offers `begin_scheme` against "the lord", and `_execute`
silently drops it (`idle_engine.py` ~6724 `if tgt and not tgt.get("is_player")`). The overnight
`idle-loops` fix routes such a scheme into a confrontation (a knock at his door) as a stopgap; this
document is the real thing.

## What already exists (and can be aimed at him)

- **Threads** (`drama_engine.THREAD_TEMPLATES` ~1219): multi-beat arcs a soul wills with
  `create_willed_thread`. Beats are EventNodes in real rooms at real hours; sneaky beats hide their
  cast (`sneak_state.SNEAKY_TEMPLATES`); a beat witnessed by a third party EXPOSES the thread and
  mints a justice case (`_thread_exposure`, `_mint_summary_case`). Today: `feud`, `poison_plot`,
  `embezzlement` (already robs the lord's treasury), `affair`, `heresy_trial`.
- **Grudges**: the durable one is an `IS_RIVAL` edge (no score, never decays); the transient one is a
  grievance event of the last 7 days (`_grudge_context` ~1543). `player_grudge` is either aimed at him.
- **Levers already in the world**: letters (physical items, can be forged/intercepted), the council
  (motions, divisions, private `note`s), vassal levies and refusals (`war_engine`), the
  `depose_to_heir` peace term, the door engine (knock, wait, storm in), sneaking and red-handed
  catches, secrets with `known_to`, crime actions (theft, plant, murder — today player-only as actor),
  parley violence stakes (player-only today), poison culmination (`apply_gravely_ill`, doomed fate).
- **What the lord sees today**: the idle log (which shows everything — see "fog" below), his journal
  ("I walked in on it myself", "Overheard:", "Told to me:"), letters, the council table, his page at
  the door, overheard scenes.

## Principles

1. **A plot is a soul doing things, not dice.** No clock-minted incidents (the 09-03 law that shut the
   gossip seeder stands): every step is a deed a soul chose on its own turn, in a real room, at a real
   hour, that someone could witness.
2. **Fog of war.** The lord learns of a plot the way a lord would: by catching it, being told, finding
   evidence, reading a letter, noticing a pattern. **[USER] The idle log is the problem here** — it
   currently shows every soul's reasoning and private note. Options: (a) keep the log as a dev/god
   view and accept spoilers; (b) mask scheme-related entries from it ("Morag broods in the chapel");
   (c) only show what the lord could plausibly know.
3. **Counterplay at every step.** Every beat can be noticed, interrupted, punished, bought off, or
   turned. A plot the lord can only discover after the fact is a cutscene, not a game.
4. **Proportion.** A grudge over a slight produces a slight (a sneer at the council, a withheld levy,
   a malicious letter); murder needs a soul who would murder (traits: Murderer, Vengeful, Sadistic;
   values; the never_would line), a grave wrong, and means.
5. **Allies are souls too.** A plot that needs a cook to poison the wine must recruit the cook, in a
   real scene, and the cook may refuse — or tell the lord.

## The shape of a plot

A plot against the lord is a **thread** with the lord as `cast_b`, whose beats are chosen by the
plotter on their own idle turns (`advance_plot`, with its 10-06 stall fix), from a ladder of aims:

| Grade | Aim | Beats (each a real deed) | Existing lever |
|---|---|---|---|
| 1 Spite | shame him | a sneer at the council; a slander to one listener (deed-based rumour, a real scene); a withheld courtesy | council divisions, npc_scene, KNOWS_RUMOR from a real telling |
| 2 Undermine | weaken him | vote against him and lobby others; withhold levies; skim the treasury; lose his letters | council, war_engine, `embezzlement`, post_engine |
| 3 Betray | profit from him | sell a secret to his rival (a letter out of the keep); steal from his chamber; bribe his page | post_engine, crime_actions (needs NPC actor), secrets |
| 4 Depose | replace him | win the council; court a rival lord or his heir; a vassal's open refusal; an invitation to war | council, war_engine (`depose_to_heir`) |
| 5 Kill | end him | recruit the means (cook, apothecary, guard); rehearse; the attempt (poison at a meal, a blade in the dark) | `poison_plot`, sneak_state, challenge `kill` stake mirrored onto an NPC actor |

**[USER]** Which grades are in scope for the first build? Proposed first slice: grades 1–2 (spite and
undermining) plus the *recruitment scene* — they reuse what exists, are survivable, and give the lord
something to discover and answer. Grade 5 against the player raises the "can the player die?" question.

## How a plot starts, runs and ends

- **Start**: a soul with `player_grudge` (or a deep fall in opinion/esteem toward him, or an ambition
  he blocks — e.g. an heir, a rival councillor) chooses `begin_scheme` aimed at him; the grade is
  capped by the grievance's weight and the soul's own nature (traits, values, never_would).
- **Run**: each `advance_plot` turn stages the next beat as a real EventNode; beats that need another
  soul open a **recruitment scene** (npc_scene, tone `conspiracy`), whose verdict decides: joins /
  refuses / refuses and tells the lord (through the door engine: "my lord, I must speak with you").
- **Discovery** (any of): the lord or a loyal soul witnesses a sneaky beat (sight rolls); evidence is
  minted by a beat and found; a recruit informs; a letter is intercepted; the page notices ("Lady
  Morag has been in the steward's room three nights running"); a council pattern.
- **Answer**: confront in parley (the soul may confess, lie, or attack); accuse at the hall court
  (justice_engine, with the caught-red-handed item now in OPEN_ITEMS); buy them off; turn them (a
  double agent); exile; ignore (the plot climbs a grade).
- **End**: culminates (its effect lands), is exposed and punished, is abandoned (grudge healed —
  `IS_RIVAL` severed by a reconciliation), or the plotter dies.

## What has to be built (rough sizing)

1. `begin_scheme` → lord: new thread templates (`spite_plot`, `undermine_plot`, `betrayal_plot`,
   `depose_plot`, `kill_plot`) with lord-aware beats; grade selection. *(medium)*
2. Beat executors that ACT on the lord's world: council lobbying/votes, levy refusal, letter
   interception/forgery, theft from his chamber (crime_actions with an NPC actor), slander as a real
   scene. *(large — one per lever)*
3. Recruitment scenes + the informer path through the door engine. *(medium; prompt work is mine)*
4. Discovery: evidence minting per beat, the page's pattern-noticing, journal entries. *(medium)*
5. Fog in the idle log. *(small, but **[USER]** decides the policy)*
6. The lord's answers: accusation hook into justice (pairs with the red-handed item), buy-off and
   turn as parley deeds. *(medium)*

## Questions for the user

1. **[USER]** First slice: spite + undermine (+ recruitment), or straight to the dangerous grades?
2. **[USER]** Can the player be killed by a plot? If not, what does a successful kill-plot do (grave
   illness the physician must cure in time; a wounded lord; a near-miss the guard stops)?
3. **[USER]** The idle log's fog policy (see Principles 2).
4. **[USER]** Should plots ever target the lord's family (heir, spouse) as the way to hurt him?
5. **[USER]** How often should this happen? (A keep where three souls plot at once is a thriller; one
   plot a season is a slow burn.)
