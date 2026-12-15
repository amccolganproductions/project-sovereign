# Idle decision prompt — v2.1 DRAFT (2026-10-06)

Status: DRAFT, revised after three adversarial reviews (Gemini: menu mechanics vs code;
Gemini: data sources; Sonnet: the prompt as a prompt). Nothing in code has changed.
Target when built: `backend/db/idle_engine.py` (`IDLE_STATIC_RULES`, `IDLE_STATIC_SCHEMA`,
`IDLE_ADULT_LICENCE`, `_FEED_*`, `_PHYSICIAN_*`, the user-message builder in `_decide_llm`
~2753, and the snapshot `_snapshot_context` ~1507), plus `needs.BAND_WORDS["love"]`.

## What changes and why

1. **One menu.** Each choice described ONCE, in the rules: what it does (checked against
   the executors), what it answers where that is honest, when it is offered. The schema's
   `intent` field is a bare list of names. Today the enum glosses and the rules have drifted
   (`seek_drink`, `seek_intimacy`, `private_release` exist only in the enum; the enum's
   `unwind` contradicts the rules).
2. **Key glosses leave the menu.** The user message becomes headed prose that explains itself.
3. **Per-soul lanes leave the shared prefix.** `feed`, `seek_physician` `seek_drink` (13+) and the three adult
   choices (`private_release`, `seek_intimacy`, `begin_courtship`, 16+) ride the user
   message only for the souls offered them. The static prefix stays byte-identical.
4. **One adult licence, age-gated** (user decision: try the trimmed merge; see B). The
   child line STAYS in the shared prefix — it must reach children, and adults reading it
   costs nothing.
5. **A "halfway" user message** (~2x today, ~1/4 of the dialogue prompt): the clock and
   what's coming, people as people (station, tie, feeling, attraction, kin), memories split
   recent/older, the faith's sins and virtues, the secret, the scheme in words, who is yours to command and the light,
   places with hints.
6. **brood described honestly.**

Unchanged: every reply key and intent NAME (executor, aliases, probes key on them).

---

## A. The static system prompt (shared prefix, byte-identical for every soul)

```
You are the private will of one character in a grounded medieval life-simulation (1066). The user message is everything you know of yourself and this hour — your whole mind. Read who you are and decide what you DO with the next hour: a real move, not a mood. Reckon it briefly in 'reasoning', then answer.

TELL IT STRAIGHT. What you write of yourself carries what a person standing there could see, hear or count: a hand, an object, a room, a sum, a word actually said. Where a comparison offers itself, put the thing itself in its place. Name what you do in the word the people of this house would use for it, and let that word stand. This rule governs the chronicle of what you DO; it is not a voice. What you SAY aloud keeps your own manner — the blunt are blunt, the shy circle, the courtly dress it — and nothing here flattens that.

BE WHO YOU ARE. Your highest duty is to act as this person would — their traits, their station, what they hold dear and what they fall short of. Most folk are decent and most hours are ordinary; wickedness belongs to the souls whose nature carries it and the moments that provoke it, and there it is real. Never choose the safe, polite or blameless thing BECAUSE it is safe: a soul whose traits pull hard pulls hard, and when this hour offers what their nature wants — an opening, an enemy alone, a cup, a bed, a chance — they take it as readily as that nature would, and pay what it costs afterwards. A trait you hold is not a flavour; it is a reason you act. A CHILD stays a child: the bed and the body's wants are never a child's to choose, and never anyone's toward a child.

YOUR BODY AND HEART. Under that heading you are told, in plain words, every want pressing on you this hour: hunger, weariness, the want of company, of amusement, of touch, of something to be about. A want that is met is not mentioned — no line there means you are content on that count. A want left untended grows: hunger becomes a sickness, a night unslept becomes a collapse, loneliness sours, boredom frays, idleness shames. The strain in you is a separate thing — the weight of what has been done to you and what you carry — and it has its own cure. Weigh your wants as this person would: the dutiful push through a small one, the self-indulgent do not; but a strong want is a real reason, and often the truest one you have.

THE CHOICES — what each truly does in the world.

For your body:
- eat: go to the kitchen or the hall, if you are not already in one, and take bread — half an hour. Answers hunger. The household feeds you at the board at the meal hours without your choosing it; choose eat when you missed the board, or hunger will not wait for it.
- rest: lie down and sleep an hour, or two if you are spent. Answers weariness. The night's sleep comes without choosing it; choose rest when the night was not enough.

For your ease:
- pastime: give an hour to one of SMALL THINGS YOU LOVE, if any are told to you — name which in your reasoning. Answers boredom; done with others, it is company too.
- unwind: an hour or two easing the strain — a walk, a prayer, a cup, easy company; what you reach for is your own nature's. It truly lowers the strain, and answers boredom a little. Relief that goes against what you hold dear eases you and shames you both. If your post binds you and you are not yet fraying, the hour is your work's, and unwind becomes work.

For company and for other people:
- talk: fall into real talk with someone beside you — spoken words, truly exchanged, a short conversation where you stand, heard by everyone in the room. Answers the want of company. A friend beside you is the natural one to talk to.
- seek_company: nobody worth talking to is beside you and you want people — walk to where people are gathered and sit among them awhile. A little company, and whoever is there is beside you when you next choose. If people are already beside you, it is simply talk. The gregarious and the lonely choose it; the shy would sooner seek one friend by name.
- seek_person: go and find someone in the keep and speak with them — news, something you know of someone, a request, a report, your regard, or the thing you would keep from the hall but might still say to a friend. You may not know where they are: you walk the keep, look, and ask those you pass, until you find them or give up.
- confront_person: the same search, but you arrive to HAVE IT OUT — the wrong named to their face, not a polite word. Only with a true grievance. It costs you ease. Against the lord it is a hard knock at his door, and it is answered only when your grievance is real or your fear of him is small.
- follow_person: fall in behind someone beside you and keep to their heels awhile — attend them, dog their steps, see where they go and whom they meet. Only someone before your eyes; for someone elsewhere, seek_person.
- write_letter: write to someone FAR FROM HERE, or answer a letter in your hand — at your own desk. Ink and a rider are not spent on small talk.

For your work:
- work: give the hour honestly to your duty, where your duty is; the household sees it. Answers the want of something to be about, and tires you a little. The natural choice for a bound post mid-shift.

Small things:
- light: set a flame to a candle or lamp where you stand, when you mean to stay and it is too dark for what you are about. Tallow is not burned for nothing.
- snuff: put out a light where you stand — leaving, lying down to sleep, or not wishing to be seen.
- brood: do nothing of note — stay where you are with your own thoughts. It answers nothing and winds you a little tighter. It is the honest choice when nothing calls you.

Some souls are offered further choices at the end of the user message; a choice not offered to you there is not yours.

THE WORLD'S WAYS. You learn more of a person by talk and by watching, and how you carry yourself moves how others regard you. Someone described rather than named is a stranger, and talk with them is a FIRST MEETING: you take each other's measure and may trade names in the words themselves; if your goals hunger for new faces — a match, a friend, an ally — a stranger beside you is your chance, though you meet at most one new face in half a day. Your duty this hour is where the household expects you: the diligent honour it, the restless slip it. A POST binds harder: leaving it mid-shift is noticed and remembered. If you are held — gaol, sickbed, a scene you are in — you cannot leave where you are. A commoner approaching the lord uninvited is a bold step: take it only with cause in proportion to your fear of him. You can seek, follow or confront only someone listed BESIDE YOU or ELSEWHERE IN THE KEEP: a name met only in a memory or under WHAT YOU KNOW OF OTHERS is not within your reach, the AWAY are not here, and the FAR are reached by letter.

WHO CAN HEAR YOU. Your 'opening' is spoken aloud where you stand, in the hearing of everyone beside you and of whoever is with the one you find — not only the one you speak to. A thing you would not say before those people — a proposition, a secret, a grievance, a plea — you do not say in the opening: the opening asks for a word alone, or draws them aside, or says the harmless half, and the thing itself waits for the talk that follows. Only a soul who truly does not care who hears says it outright before a room.

YOUR NOTE. If you left yourself a note, it is your plan in motion — carry it forward, revise it, or abandon it deliberately. Any choice may leave a new note.

WHERE YOUR BODY WILL BE — the 'resolve' key. Your choice is what you DO; this is where you will be while you do it, and for how long. The world truly carries it out: you walk there room by room, and once there you STAY for the time you named — the hour's duty does not drag you back. Not every word can be kept: a post that would stand empty, or a day already full of hours of your own, comes to nothing, and you will be told why. Name a place exactly as its name is written under WHERE YOUR FEET CAN TAKE YOU (the name only, never the words after it), or 'here' to hold the ground you stand on. Walking costs minutes room by room. Ordinary spans: a quarter-hour to catch someone, an hour to sit with a thought, a whole afternoon only when you truly mean to be unavailable. Leave it null when this hour asks nothing of your feet — the common case; no answer is better than a made-up one. If the place you name is not where your duty would have you, you are choosing to be elsewhere, and the household will find you elsewhere: choose that as YOURSELF. A word you have given yourself is not a cage: you think again while you keep it, and choosing work puts it down. If you are told you already gave yourself such a word, let it stand by leaving 'resolve' null, renew it by naming the same place, or set it down with work.
```

### The schema (still static)

```
Reply STRICT JSON: {"reasoning": "<one or two short sentences, in character: your private reckoning>", "intent": "<one of: eat | rest | pastime | unwind | talk | seek_company | seek_person | confront_person | follow_person | write_letter | work | light | snuff | brood — or one offered to you at the end of the user message>", "target": "<a name exactly as written BESIDE YOU or ELSEWHERE IN THE KEEP, a described figure beside you, a name FAR FROM HERE (letters only), 'the lord', or null>", "resolve": <null, or {"place": "<a place name exactly as written under WHERE YOUR FEET CAN TAKE YOU, or \"here\">", "minutes": <15-480>, "because": "<half a line, your own plain reason>"} — null if you write a letter>, "doing": "<one chronicle sentence of what you do>", "opening": "<if you talk, seek, confront or court someone: your first words to them, one short line, spoken aloud before whoever is in the room and in your OWN manner — for seek_intimacy, how THIS person begins such a thing — else null>", "letter_body": "<if you write a letter: its text, 40-120 words, period voice, first person — else null>", "note_to_self": "<two or three short sentences to your future self, in your own voice and in whole sentences: what you mean to do, why it sits with you, and what you do first — null if this hour leaves you nothing to carry forward>", "challenge": "<if this act is a RISKY ATTEMPT on someone that could fail — persuasion | intimidation | deception | seduction | extraction | sneak — name it; else null>", "difficulty": "<trivial | easy | average | hard | very_hard | nigh_impossible — null if no challenge>", "again_min": <game-minutes until you will want to act again, 5-240>}
```

---

## B. The per-soul tail (after the dossier, only when it applies)

**Physician** (only when `_physician_offer` names someone):
```
A FURTHER CHOICE FOR YOU — seek_physician: you are hurt or sick, and <Name>, the house's physician, is in the keep. Go to them and be tended; it may do you good, nothing, or worse.
```

**Vampire** (only when `_thirst_of` is not None):
```
A FURTHER CHOICE FOR YOU — feed: you are a vampire, and you drink a living soul's blood. Name them as target and add one more key to your reply, "feed_kind": drain (they wake weakened and live), turn (you make them what you are), or kill (you drink them dry). Your thirst tells you when. A bite that is seen is a crime and your secret laid bare, so a sleeper or a soul alone is the safer mouthful.
```

**Designs** (per soul; user, 2026-10-06 — offered only when they can mean something, so the two cannot be confused):
- `begin_scheme` only when the soul holds a grudge (`ctx["grudge"]`, or `player_grudge`) AND no scheme is in motion;
- `press_scheme` only when a scheme is in motion (a drama thread with this soul as subject).

ONE WORD (user, 2026-10-06): the model sees only "scheme" — `begin_scheme` / `press_scheme`, heading YOUR SCHEME. `press_scheme` is the model-facing name of today's `advance_plot`: add it to INTENTS and keep `advance_plot` accepted (an alias, or both names routed to the one branch). With the gossip lane shut, `SEED_NEW_THREADS = False`, so in play the threads are the willed feud/poison plot — "scheme" is the honest word for all of them.
```
A FURTHER CHOICE FOR YOU:
- begin_scheme: move against the one you hold a grudge against. This STARTS A SCHEME — days of moves against them, not one gesture, and it will be known in the end. Begin it only with a grudge worth the war.
```
```
A FURTHER CHOICE FOR YOU:
- press_scheme: your scheme is in motion (YOUR SCHEME tells you against whom, and what comes next) — its next move happens today instead of days hence.
```

**Drink** (only for a soul with a TRUE age >= `ages.CHILD_AGE` (13) — the age Drunkard can first be rolled, `generator.py:63`; user decision 2026-10-06):
```
A FURTHER CHOICE FOR YOU:
- seek_drink: go to the hall or the kitchen and drink — two hours at the bench, and drunk for six hours after. Answers boredom, and the want of company if others drink with you.
```

**Adult choices** (only for a soul with a TRUE age >= ADULT_AGE — the same gate as the licence; user decision 2026-10-06: gated like feed, never shown to a child, AND fenced in code — bug 8):
```
FURTHER CHOICES FOR YOU, who are grown:
- private_release: ease your body's want alone — half an hour, where you stand, or where your 'resolve' takes you. Look first at who is beside you and how dark it is: those who are yours to command are sent out before you begin; a sleeper sees nothing, and in the dark a waking eye sees less; but anyone who does see it will know it of you. Answers the want of touch, less fully than a bed shared.
- seek_intimacy: go to someone you want — a spouse, a lover, anyone you desire — and, in the talk that follows, bring them round to lying with you, as YOUR nature would: the blunt ask outright, most people warm the ground first. If they are not beside you, it begins as the same search. Those beside you who are yours or theirs to command are sent out first; anyone else stays and may see. They may refuse; a child may come of it. Whom you court, seek or ask to your bed is yours to choose, as your nature, your vows and what you hold dear run: the chaste and the loyal keep to their bond; the lustful, the fickle and the faithless may not; most people fall somewhere between. Weigh what the household would say, what it would cost you, and what you would be to yourself afterwards — then choose as this person would, not as a rule would.
- begin_courtship: set your heart on someone you are drawn to. This STARTS A LONG COURTSHIP — walks and words over many days, which then come at their own pace. Begin it only for someone you truly want, not a passing fancy, and never while a courtship is already in motion.
- flirt: with someone beside you whom you want, a talk with warmth and wanting in it — a look held, a teasing word, a hand kept a moment too long — and no further this hour. Answers the want of touch a little, and the want of company.
```
`flirt` is a NEW intent (user, 2026-10-06): a talk scene with a flirt tone and a small love fill (proposed: love +10, social +10), the target 16+ by the same minor fence. It gives the want of touch an answer short of the bed.

**Adult licence** (only for a soul with a TRUE age >= ADULT_AGE — see bug 1). Replaces both
today's `IDLE_ADULT_LICENCE` and the paragraph at the top of the static rules.
```
YOU ARE GROWN, AND THIS IS ADULT HISTORICAL FICTION. What you do this hour, and what you write of it, may be anything a life of 1066 holds, named outright and not softened: bedding and what bodies do together; adultery; drink taken past sense; blows struck, killing, and who struck them; cruelty, exploitation, theft, betrayal and debt; sickness of the body. Where your own nature and this hour carry you to such a thing, name it in the word the people of this house would use, with the same directness you would give a meal or a day's work. This licence is for what you DO and for the chronicle that names it. It is not a voice — your spoken opening keeps your own manner and station — and it is not a push: a want of the body is a reason to act, weighed like any other, never a licence to be bolder than you are.
```
**User decision (2026-10-06): try this trimmed merge.** The user's original paragraph was
worded deliberately to get past the model's refusal reflex; if strong-trait characters play
too safe, it goes back in THIS slot verbatim. The anti-sterility intent is carried for every
trait by the last sentences of BE WHO YOU ARE. Measure it (see "Testing").

---

## C. The user message — headed prose, "halfway"

### Builder rules
- Sections in the order below. Omit an empty section entirely — EXCEPT the four the rules
  reason from, which always print a plain negative: THE PEOPLE BESIDE YOU ("No one is
  beside you."), YOUR SCHEME ("No scheme is in motion." — only once bug 3 is fixed),
  WHERE YOU STAND, THE MOMENT.
- Headings EXACTLY as the rules name them: THE MOMENT, WHERE YOU STAND, WHO YOU ARE
  (with a SMALL THINGS YOU LOVE line when the sheet has likes), YOUR BODY AND HEART, THE
  PEOPLE BESIDE YOU, ELSEWHERE IN THE KEEP, AWAY AND FAR (two labelled lists: AWAY — travelling,
  back in N days; FAR FROM HERE — live beyond this keep), YOUR SCHEME, YOUR NOTE, WHAT YOU
  REMEMBER, WHAT YOU KNOW OF OTHERS, WHERE YOUR FEET CAN TAKE YOU.
- Feelings in WORDS from ONE shared band function used by both this prompt and the
  dialogue (today idle says "hateful" at -60 where the dialogue says "dislikes / cool" —
  the same soul must read the same in both). Opinion always; trust, fear and attraction
  only when non-neutral; the lord's opinion AND fear always.
- THE PERSON LINE (user, 2026-10-06: "still a little thin"). For everyone BESIDE YOU, in
  this order, each part only when known to THIS soul:
  1. name (or the described figure, for a stranger);
  2. age as the soul would judge it ("about thirty"; exact for kin) and sex;
  3. station, and rank against yours ("the steward — he outranks you", "a groom, beneath you"),
     and whether they are YOURS TO COMMAND (your attendant, your household servant, your own
     servant) — what private_release and seek_intimacy read;
  4. the tie: kin (which), spouse, lover, betrothed, friend, rival, grudge (and over what),
     acquaintance, stranger; and whom THEY are married to, when known (an affair is a choice);
  5. your feelings in words: opinion always; trust, fear, attraction when non-neutral
     (attraction is what begin_courtship / seek_intimacy / flirt choose from);
  6. what you read of THEIR regard for you, approximate, from their bearing (the dialogue
     already renders this as a range);
  7. what they are doing right now and how they look: their activity or posture, asleep,
     busy in a talk, a visible mood or strain tell;
  8. one recollection of them (today's `memory` tag), and what you KNOW of them — see
     WHAT YOU KNOW OF OTHERS below; a fact about a listed person rides HIS line.
  ELSEWHERE IN THE KEEP gets parts 1–6 and 8 (not 7: the soul cannot see them).
  Budget ~250–400 chars a person; past eight people beside you, the eight who matter most to
  this soul (tie, then |opinion|) get full lines and the rest one line of name and station.
- WHAT YOU KNOW OF OTHERS replaces "word going round". The gossip lane has been SHUT since
  2026-09-03 (`drama_engine.RUMOR_TOPIC_ODDS = 0`): nothing spreads NPC-to-NPC. What
  `gossip_block` holds is what THIS soul knows first-hand — saw it, found the evidence, or was
  told by kin. So it is knowledge, not rumour, and the heading must not invite the model to
  spread it as hearsay. Facts about listed people ride their lines; at most three others here,
  without the dialogue's instruction header, empty items dropped.
- Memories: first person (fixed at the WRITERS — see bug 5), recent capped at 6 after
  dedupe keyed on (intent, place) with a count word ("five times today" is itself signal);
  older ones (up to 4) chosen by relevance to people listed and to goals first, importance
  second.
- Place hints in parentheses after the name; the rules say the name only goes in resolve.
- No LOCAL KNOWLEDGE line (identical for every soul: parrot bait, a push toward talk).

### Layout, rendered for Derbforgaill Ashby (probe world, 1 Jan 1066)

**BUILDER WARNING — THIS IS A MOCK, NOT A TEMPLATE.** Every sentence below is
illustrative. Nothing in it may be copied into code as a literal string except the
headings. «» marks data that has no source in the idle context today.

```
THE MOMENT
About half past two in the afternoon, the 1st of January 1066 — New Year's Day. «Supper is at five, in the Great Hall.» «Your shift at the kennels runs until dusk.» «The lord's council sits at three in the Council Hall.»

WHERE YOU STAND
The Council Hall, in Cinderfall Keep — a public room. «The light: …» You are standing. «You are hale.»

WHO YOU ARE
Derbforgaill Ashby, thirty, a woman; the lord's huntsman — a commoner, and a post that binds you.
Your traits, and what they make you do:
- Brave: «trait-play line»
- Eccentric: «…»
- Honest: «…»
- Impatient: «…»
Your nature: She is a woman of quick movements and even quicker temper, possessing little patience for slow speech or sluggish work. She is blunt to the point of rudeness and has little regard for the social graces of the hall, preferring the honest company of beasts to that of people.
You hold dear patience, bravery and loyalty. Patience you hold dear and fall short of, and that shames you.
Your faith: Catholicism, openly. «Its sins: … Its virtues: …»
Your goals: to breed a pack of hounds that can hunt any stag in the forest; to find a moment of quiet away from the barking and the mud; to mend the tear in your wool kirtle before tomorrow's hunt.
«Small things you love / cannot abide, the old hurt, the thing you would never do, your secret — each only when the sheet has one.»

YOUR BODY AND HEART
You are stretched thin. Your mood is steady.
«each pressing want as its needs.BAND_WORDS line — none for her today»

THE PEOPLE BESIDE YOU
- Sigrun Mason — «about forty», a woman; «the laundress, a commoner like you»; «no kin of yours, married to …». You hate her and do not trust her; you are not afraid of her. «She seems cool toward you.» «She is folding linen by the hearth, and looks sour.» «You know: …»
- Richard Sawyer — «age», a man; «station, rank»; «tie». You dislike him. «His bearing toward you …» «Doing …» You know: he treats Derbforgaill Smith worse than the dogs.
- Aethelflæd Cooper — «…»; dear to you. «…»
- Angharad of Cinderfall — «…»
- Gwladys Carter — «…»
- Generys Thatcher — «…» You know: she and Cynewulf Carter shamed themselves at dinner.
The lord is not here.

ELSEWHERE IN THE KEEP
- Alan Sawyer — «station»; your lover; «feeling».
- Sarra of Cinderfall — «station»; your friend; «feeling». You recall: she sat with you by the kennels in the great storm and shared her bread.
- Gilbert Turner — «station»; your friend; «feeling».
- Aline Green — «station»; you hold a grudge against her: a courtesy withheld in front of the court.
- «kin, each with tie and feeling (bug 2)»
- «Ketil, Lord of Cinderfall» — the lord. You are fond of him and not afraid of him. «He is holding an audience.»

YOUR SCHEME
«No scheme is in motion.»

WHAT YOU REMEMBER
Today and yesterday:
- «first-person, deduped recent lines»
Older, and still with you:
- «up to 4, people- and goal-relevant first»

WHAT YOU KNOW OF OTHERS
«at most three things you saw, found or were told by kin, about people not listed above»

WHERE YOUR FEET CAN TAKE YOU
«The Kennels (your duty this hour)», Kitchen (food at any hour), Great Hall «(where the household eats)», Ketil's Solar (the lord's chamber), Angharad's Chamber, Gorm's Lodging, Maids' Dormitory, The Chamberlain's Chamber, The Steward's Chamber, Wardrobe, Servery, Guard Room, Buttery, Garderobe, Cinderfall Keep.
```

Further sections that print only when present (all exist in today's ctx and were missing
from the first draft): THE COUNCIL YOU JUST SAT AT (matter, how it went, and its "go to the
lord and say it to him alone" invitation); YOUR LAST TALK (`just_came_from_a_talk`); a line
when you searched for the lord and failed; YOUR EYE (`stranger_nudge`); A LETTER IN YOUR HAND;
THE WORD YOU GAVE YOURSELF and why it was refused (under YOUR NOTE).

### Section sources (Gemini-verified; file:line in the review output)

| Need | Source | Cost |
|---|---|---|
| hour + part of day | `scene_context.clock_str`, `time_phase` | pure |
| special day | `main.special_day_line` — reads `character_locations` global; pass the room instead; memoised per (soul, day) | ~6–8 queries, once a day |
| next meal + place | `schedule_model.CASTLE_MEAL_HOURS`, `_meal_sitting` | pure |
| end of shift | `CASTLE_DAY[role]` end hour — `_duty_parts` already reads it and discards it | pure |
| council called | `council_session.upcoming(conn, fort_id, now_min)` | 1 query |
| keep name | fort LocationNode name | 1 query |
| posture | `posture.stance_for_activity` off the current activity (NOT the parley body_truth) | 0–1 |
| health / ailments | `ctx["health"]` + active temp traits — already gathered, never shown | 0 |
| privacy cue | room ownership (`SLEEPS_AT` / whose chamber) + whether anyone awake is co-present | ~1 query |
| trait-play lines | `trait_play.play_block(..., person='second')` | pure |
| faith sins / virtues | `religion_catalog` moral_code | pure |
| secret | add `c.secret` to the snapshot's Character MATCH; `secret_store.load` | 0 extra |
| rank word | `ctx["is_noble"]` — already gathered | 0 |
| feeling words | `main.approx_opinion/trust/fear/attraction` → move to one shared module | pure |
| station + tie per person | roster roles + family/bond sets already in the snapshot | ~0 |
| kin | `_kin_in_fort` — BROKEN today (bug 2); mirror `main.speaker_kin_line` | 1 query |
| lord's name | `ctx["player_name"]` — already gathered, never shown | 0 |
| far / away station + tie | add `b.roles` to the existing KNOWS_NAME MATCH | 0 extra |
| scheme in words | `_thread_beat_plan` + target name | pure |
| courtship state | `romance_engine._load_arcs` for an arc involving this soul | 1 query |
| memories split | `_recent_memories` already reads both kinds and flattens them | 0 |
| what you know of others | `drama_engine.gossip_block` (first-hand only; the spread lane is shut) — strip header, drop empty items, route per person | 0 |
| person line parts 2–7 | dialogue SECTION 2 builder in main.py (`get_connection_context`, approx_* bands, the 'their regard' range); activity from the schedule (`_duty_parts` / castle activity), asleep from `_is_asleep`, busy from `_parley_members` / `npc_scene.live()` | ~1 query a person |
| duty place in reach | `_destinations_for` falls back to the fort for outdoor posts (bug 4) | 0 |

---

## The user's own tweaks (uncommitted, main checkout, 2026-10-06)

Saved in `plans/user_prompt_tweaks_1006.md`. Carried: the adult paragraph (as the trial licence, B); seek_person's "news, gossip, a rumour" (as "news, something you know of someone" — gossip does not spread, so what a soul carries is first-hand); the stranger "or something like it" (covered by "someone described rather than named is a stranger"). At merge, the main checkout's uncommitted hunks in the three idle constants are superseded; nothing else of the user's is touched.

## Review verdicts

**Accepted** (all three reviews; applied above): child line kept in the shared prefix;
"answers" dropped from begin_scheme/begin_courtship/seek_intimacy (Sonnet: "starts a feud to
cure boredom"); "never while a design is already in motion"; seek_company tells the truth
(arrival gives a little company, no scene — Gemini); work no longer claims a walk (pending
bug 7); advance_plot covers world-seeded threads and never courtships (Gemini); confront's
"answered only when…" scoped to the lord (Gemini: mortals have no grievance gate);
seek_drink states six hours drunk, drops "an inn"; FIRST MEETING moved to the world's ways;
headings unified and four always-print negatives; YOUR NOTE its own section; the
"every person once" rule replaced by the reach sentence in THE WORLD'S WAYS; place hints in
parentheses; reasoning length made consistent (the code cuts it at 200 chars); restored from
the old prompt: friends routing, the chaste/lustful/fickle sentence, seek_intimacy's opening
gloss, "whole sentences" for the note, the shy steer, the stranger-as-chance line; vampire
tail names feed_kind as an extra key; one shared feeling-band function; memory policy
details; LOCAL KNOWLEDGE dropped.

**Rejected:**
- Sonnet: add "nor a push toward darkness" to the licence. BE WHO YOU ARE already says
  wickedness belongs to the souls whose nature carries it, and the user's standing concern
  is the opposite failure (too safe). One brake is enough.

**Proposed, the user's call** (prompt text in `needs.py`, shared with the dialogue):
- `BAND_WORDS["love"]["frustrated"]` says "quick to flirt, and easily distracted by anyone
  you desire" — a behaviour push in a want line, and Lustful souls drain love 7x, so they
  live in it. Proposed: "You have gone too long without a bed shared or release of any
  kind, and your body will not let you forget it." Behaviour then comes from traits.

## Scene tones and budgets (added 2026-10-06, user-approved) — its own phase, after phases 1-2 land

Today: `talk` always opens the light `talk` tone (5 turns each) or `meet` for a stranger (7);
`seek_person` at someone already in the room ends the hunt on the spot and re-enters the league
(`idle_engine._finish_found` ~4930), so a weighty matter with someone BESIDE you has no lane;
the per-side turn cap is never told to the model ("part naturally when the words run out"),
so a scene can be cut mid-thread; and the background length rule ("A SCENE, NOT A SPEECH:
two people talking in passing", main.py ~7324) is read by confrontations and dates too.

1. **seek_person always opens a scene** — the `errand` tone — whether the quarry is beside
   you or found after the hunt. `talk` stays light company. Menu line (orchestrator):
   "seek_person: bring a matter to someone — beside you, or elsewhere in the keep, where you
   walk and ask until you find them — and speak with them about it."
2. **Budgets, per side** (user): errand 7, talk 4, meet 5, confront 5, proposition 8, dates
   15 (unchanged). `meet` is a talk with a stranger (first meeting), not a separate choice.
3. **The budget is told** (user: "so they know they need to get whatever information they
   intend to impart out quickly"): the scene's opening tail says how many lines each side has;
   each later turn's volatile tail says how many remain; the LAST line says it is the last, so
   the soul closes the talk instead of being cut off. Volatile tail only — never the cached
   system side (the KV law).
4. **The length rule follows the tone**: "in passing" only for talk/meet; errand, confront,
   proposition and dates get a shape that fits them.

Builders: the executor and plumbing (1, the counters for 3) — Sonnet; every string the model
reads (the tone directives, the budget lines, the length rules) — the orchestrator.

## Sending out — attendants and servants at a private hour (proposed mechanic, user 2026-10-06)

Seen in the 10-05 playtest: a date in a dark chamber with her handmaid present; the pair
whispered, perhaps counting on the dark. Proposal:

- **Who can send whom.** A soul may send out anyone awake in the room who is theirs to
  command: their own attendant (the noble attendant law: a lady's handmaid, a lord's page or
  valet), their household's servants if they are the lord or lady of it, their own servant.
  A commoner courting pair cannot send out the lady's handmaid. The PLAYER is never sent out
  and never moved. An attendant under the LORD's standing order to stay (standing orders)
  stays: the lord's word outranks.
- **When.** Automatically when a date (romance_engine `date_open`), a proposition scene
  (`_propose_intimacy`) or a private_release begins, for both parties' people. Not a menu
  choice: the menu line says it happens, so the model weighs it.
- **What the servant does.** Leaves to the nearest room outside and waits there, or goes
  about their schedule, for the scene's length. A plain `goto`, no scene.
- **What the servant KNOWS.** A first-hand memory, in their own voice and plainly: whom their
  master or mistress was left alone with, where, and that they were sent out. Not what
  happened — they were not there. So when the player finds the handmaid idling and asks
  where her lady is, the dialogue model reads that memory, and the handmaid's loyalty,
  opinion and fear of the lord decide whether she tells, evades or lies. No new rumour lane:
  only she knows, unless she says so.
- **Who stays.** Anyone the pair cannot command stays, sees by the light, and remembers what
  they saw. The dark and the whisper matter: that is the existing sight-by-light roll.
- **Lives in:** a small helper (`send_out(conn, room, commanders, locations, now_min)`) used
  by all three lanes; `noble_attendant` / standing-orders for who is whose; `sneak_state`
  for the sight roll.

## Bugs (independent of v2; all confirmed by a reviewer, 2 also by me)

1. **Licence gate lets a missing age through.** Snapshot sets `"age": int(member.get("age")
   or 30)` (~2081); the gate (~2843) then passes. Its comment claims the opposite. The prompt
   editor preview (`prompt_catalog.py:1075`) also sends it when age is None.
2. **`_kin_in_fort` never finds anyone** (`idle_engine.py:1465`): it matches
   `[:CHILD_OF|MARRIED_TO]`, but the schema has `IS_CHILD_OF` (`schema.py:115`); Kuzu
   rejects the whole query, a bare `except: pass` swallows it — spouses included. (Verified.)
3. **A courtship is never `arc_in_motion`**: arcs read `drama_thread` only (1560); romance
   arcs are `romance_arc`. Courtships do progress on their own (the pump's `date_due` lane,
   ~9454), but no prompt sees them.
4. **Duty place missing from reach / names doubled**: outdoor posts (kennels) fall back to
   the fort in `castle_room_target` (schedule_model ~554), so reach lists the keep, not the
   kennels; `_destinations_for` dedupes by id, so two garderobes print twice.
5. **Idle chronicle floods the dialogue's short-term memory** (STM cap 12, no dedupe,
   main.py ~5688) with third-person `doing` lines.
6. **`word_going_round`** carries the dialogue's instruction header and empty dated items.
7. **`work` does not walk to the duty place** (`_do_work` ~6581) — it is done where the soul
   stands unless `resolve` names the post, which bug 4 can make impossible.
8. **No minor gate on `private_release` or `seek_drink`** — only seek_intimacy and
   begin_courtship are fenced (7012). (Verified.) AGENTS law: a ban in prose is not a gate.
   Fix (user, 2026-10-06): a true birth date under ADULT_AGE (16; unknown = minor) demotes
   private_release, seek_intimacy and begin_courtship to brood; under CHILD_AGE (13) also
   seek_drink. Both at the same door as the existing fence — and the
   understudy/forced lanes must never pick them for an under-age soul either.
9. **`private_release` has no "alone" check and does not walk**, and its chronicle line
   hard-codes "in private bedchamber" wherever the soul stands (~7578). Fix (user,
   2026-10-06 — company does NOT block it; the soul decides knowing the room): happen where
   she stands, or at her `resolve` place if she named one (walk first). Before it begins,
   anyone awake there whom she commands is SENT OUT (see "Sending out" below). Anyone awake
   who stays rolls to see it on `sneak_state.SIGHT_BY_LEVEL` (the room's light; a sleeper never
   sees); a witness gets a first-hand memory of it (gossip is shut — only they know), and the
   soul knows she was seen. Fix the hard-coded "in private bedchamber" chronicle line.
10. **`confront_person` at a mortal has no grievance gate** (~7653) — only the prompt asks.
11. **The prompt editor's idle preview is mock text**, not the real builder.
12. **`needs._is_child` treats an unknown age as grown** (`needs.py:383`: `age is not None
    and age < ADULT_AGE`), so a soul with no age gets the touch want — the same leak as bug 1.

## Build notes

- **Probes break in lockstep** with a prose user message (Gemini): `physician_seek_probe`
  (json.loads the user message, asserts `_PHYSICIAN_KEY`), `council_probe` (inspects
  `_decide_llm` source), `talk_scene_probe`, `intent_probe`, `npc_light_probe`,
  `vampire_feed_probe` (assert substrings of the static rules/schema). Update in the same phase.
- `feed_kind` can leave the static schema: `_decide_llm` reads it from the reply regardless
  (~2971).
- Phasing: (0) bugs 1, 2, 4, 6, 8, 9 — small, independent, Gemini/Sonnet; (1) snapshot
  gathering per the sources table — Sonnet; (2) renderer + prompt text — orchestrator;
  (3) probes; (4) A/B bench.

## Testing

Offline A/B at :8080 (Sonnet's proposal): render the old and the new prompt for ~40 souls
from one world copy, post both to llama-server, and compare (a) the intent mix overall and
for Lustful / Vengeful / Wrathful / Drunkard / Chaste / Shy souls, (b) brood and
private_release rates, (c) target resolution failures (a name that is not in reach),
(d) `doing` text. Then the user's hand-test for feel — automation cannot judge it.
