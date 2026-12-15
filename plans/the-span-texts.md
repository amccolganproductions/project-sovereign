# The Span — phase 2 texts and numbers (Opus, 2026-10-14)

Companion to `plans/the-span.md` §3, §4, §7. Everything here is AUTHORED text or a tuned number:
builders wire it exactly, never reword it, never add lines to it. Prompt texts carry no example lines.

## A. The household choice prompt (the idle prompt's variant)

**System message** (static, byte-identical for every soul and every span — the cache law):

```
SPAN_STATIC = SPAN_WILL + "\n\n" + IDLE_BE_WHO_YOU_ARE + "\n\n" + IDLE_BODY_AND_HEART + "\n\n" + SPAN_CHOICES
              + "\n\n" + SPAN_SCHEMA
```

`IDLE_BE_WHO_YOU_ARE` and `IDLE_BODY_AND_HEART` are the idle prompt's own "BE WHO YOU ARE." and
"YOUR BODY AND HEART." paragraphs, lifted out of `IDLE_STATIC_RULES` into named constants that
`IDLE_STATIC_RULES` is then rebuilt from — **`IDLE_STATIC_RULES` must stay byte-identical** (the probe
asserts its sha256 before and after). One source; the two prompts can never drift.

`SPAN_WILL`:

> You are the private will of one character in a grounded medieval life-simulation (1066). The user message is everything you know of yourself and this hour — your whole mind. The lord has let a span of days go by, and you will live through them. Decide what you will SET YOURSELF TO across those days: one real aim, not a mood. Reckon it briefly in 'reasoning', then answer.

`SPAN_CHOICES`:

> THESE DAYS. You are told under THESE DAYS how many days pass and from when. You live them as you always do — you eat at the board, sleep in your own bed and keep your post — and across them you set yourself to ONE thing beyond that round: the thing this person, as they are now, would truly reach for. Your wants, your loves and grudges, your fears and your station choose it; not what would please the lord, and not what would make a tale. A soul with nothing burning in them may simply rest, pray or keep to their own, and that is a true choice too.
>
> You choose only what you will TRY. Whether it comes to anything is settled by the days themselves — by your skill, by how the other regards you, and by chance — never by you. Do not say how it went, and do not promise yourself that it will go well.
>
> Your choices are listed at the end of the user message under YOUR CHOICES FOR THESE DAYS. Each says what it truly does, and some name the people it may be aimed at, each with an id in square brackets. Choose exactly one. If it names people, choose exactly one of them, by that id. A choice or a person not on your list is not yours.

`SPAN_SCHEMA`:

> Reply STRICT JSON: {"reasoning": "<one or two short sentences, in character: your private reckoning>", "pursuit": "<one choice id exactly as written under YOUR CHOICES FOR THESE DAYS>", "target": "<the id in square brackets of one person named under that choice, or null if it names none>", "aim": "<two short sentences to your future self, in your own voice and in whole sentences: what you mean to do with these days, and why it sits with you>"}

**User message** (volatile): `idle_render.render(ctx, …)` exactly as for an idle turn, with two blocks
LEFT OUT — `WHERE YOUR FEET CAN TAKE YOU` and the `FURTHER CHOICES FOR YOU:` tail (they are the hour's
menu, not the span's). The adult licence stays where the idle tail puts it, gated on true age as
today. Then, appended last:

```
THESE DAYS
The lord lets {days} days pass, from {date_from} to {date_to}.

YOUR CHOICES FOR THESE DAYS:
- {id}: {menu text}{" People: " + ", ".join(f"{name} [{cid}]") if the choice names people}
...
```

`{name}` is the name as THIS soul knows the person (the idle render's own naming of people — a soul
who does not know a name sees the description the idle prompt would show). Only choices this soul may
take appear, each with only the people it may aim at (§D). A choice with an empty people list is
dropped. `rest` is always offered.

**Menu texts** (`{id}: text`; `{scheme_target}` / `{ask}` filled per soul):

- `befriend`: win the warmth of someone you know, or mend a quarrel with them — time spent with them, small kindnesses, a word at the right moment. It moves how they regard you, a little either way.
- `win_favour`: seek the good opinion of someone above you or of use to you — service, being seen at their side, a gift where it would tell. It moves their regard of you; gifts cost you coin.
- `flirt`: let someone you are drawn to see it — looks, company, small attentions, nothing promised. It may kindle their liking or cool it.
- `court`: pursue a match with someone free to wed, openly, as courtship is done in this house.
- `undermine`: turn others against someone you hold a grievance against — a doubt sown here, a story told there. If you are found out, the shame is yours.
- `train`: give the days to arms — the yard, the blade, the horse. It may sharpen your hand; the body pays a little.
- `study`: give the days to letters, reckoning or learning. It may sharpen your mind.
- `devotion`: give the days to prayer and the church. It eases the strain and deepens your faith.
- `rest`: keep to your own round, ask nothing more of the days, and let the strain ease.
- `seek_advancement`: press the lord for something you want of him — a post, a gift, his leave, a better place in his house. When the days are done your petition waits for him.
- `petition` (an officer with a standing ask): put to the lord the matter your office has been pressing: {ask}. When the days are done it waits for his answer.
- `scheme`: set your scheme against {scheme_target} in motion — the plan you have been turning over. It runs on through the days, whether or not it prospers.

**Call**: the idle call's own client and shape (`client.chat.completions.create`, `json_object`,
`thinking_budget_tokens: 0`), temperature 0.8, max_tokens 400 (260 truncated the JSON in the live run, 10-15), timeout 40 s, on the ambient background
slot through `tick_engine.queue_background` (single-flight, as idle turns are). Salvage JSON as
`_decide_llm` does. `pursuit` not on this soul's list, or `target` not among that choice's ids →
the fallback (§D). The `aim` is written with `idle_engine._write_plan_note(conn, cid, aim, now_min,
kind="aim")`.

## B. Bands and set amounts

Each pursuit rolls at **beats**: day 7, 14, 21… and the last day if at least 3 days have passed since
the previous beat; a span under 7 days has ONE beat on its last day with amounts × `days/7` (rounded,
at least 1 where the amount is non-zero). Die: `h01(f"span|{span_id}|{actor}|{slot}|{beat}")`.
`margin = p − die`. Bands: **triumph** margin ≥ 0.35 · **success** 0 ≤ m < 0.35 · **mixed**
−0.15 ≤ m < 0 · **failure** m < −0.15 · **disaster** m < −0.50 (risky pursuits only — marked ⚠).
Triumph = success × 1.5 (rounded); mixed = success × 0.4 (rounded); failure and disaster as listed.
**Per pair, per stat, per span: net capped at ±25** (all beats, all pursuits). Base p per pursuit and
the contest terms (`officer_missions.contest_terms`): regard weights opinion 0.15, trust 0.10, esteem
0.10, attraction 0.15 (flirt/court only), fear 0.05; own terms none.

| pursuit | skill vs | base p | success (per beat) | failure | disaster ⚠ |
|---|---|---|---|---|---|
| befriend | diplomacy vs — (counterpart 10) | 0.55 | their opinion +6, trust +3 | their opinion −2 | — |
| win_favour | diplomacy vs diplomacy | 0.45 | their opinion +8, esteem +4; actor gold −1 % (lord: gifts from his purse, ≤ 240 d a beat) | 0 | — |
| flirt (lord → NPC) | diplomacy + attraction terms | 0.45 | their attraction +6 | attraction −4 | — |
| flirt (NPC → lord) | diplomacy | 0.45 | her attraction +4, opinion +2 (her own edges); a triumph queues one live approach after the span | her attraction −3 | — |
| flirt (NPC → NPC) | diplomacy + attraction terms | 0.45 | their attraction +6 | attraction −4 | — |
| court (NPC → NPC) | diplomacy + attraction terms | 0.40 | opens/advances a `romance_engine` arc one stage | — | — |
| undermine ⚠ | intrigue vs intrigue | 0.40 | each of up to 3 of the target's acquaintances: opinion of target −5 | 0 | found out: a deed (`slander`), the target wronged (opinion of actor −25, trust −15), witnesses told |
| train ⚠ | martial | 0.40 | martial +1 (once per span at most), stress +2 | stress +2 | `Wounded` temp trait |
| study | learning | 0.40 | learning or stewardship +1 (once per span), stress −2 | — | — |
| devotion | learning | 0.60 | piety +4, stress −6; the chaplain's opinion +3 | piety +1 | — |
| rest | — | 1.0 | stress −8, health +3 | — | — |
| seek_advancement / petition | diplomacy vs the lord's regard | 0.50 | the petition waits as a pending item with chips; the actor's opinion of the lord +2 while it waits | — | — |
| scheme ⚠ | — (the drama thread runs its own beats) | — | opens the thread | — | — |
| **lord only** | | | | | |
| feast | stewardship | 0.60 | each league soul's opinion of the lord +4, lord stress −6; gold −120 d a beat | opinion +1 | a drunken quarrel: a `brawl` deed between two keyed league souls |
| family time | — | 0.70 | spouse/child opinion +6; a triumph: one keyed child +1 to one skill (once per span) | — | — |
| hold court | stewardship | 0.50 | unrest −3 in the county, its vassals' opinion +4; one justice case heard | — | — |
| oversee works | stewardship | 0.45 | a triumph: one work's `months_left` −1 (once per span) | — | — |
| drill | martial | 0.50 | `finance_state.drill_until[tid]` = +90 days (read by war_engine as +5 % host strength) | — | — |
| hunt ⚠ | martial | 0.55 | lord stress −8, companions' opinion +4 | — | the lord `Wounded` |

## C. The Chronicle — fixed narration, and the one model paragraph

Fixed lines (narration, not speech — allowed). `{t}` = the target's name as the lord knows it, `{a}` =
the actor's. Lord's pursuits, second person; the household, third person, only when the lord would
know (seen, told, or the target is himself).

| pursuit | good (triumph/success) | middling (mixed) | bad (failure/disaster) |
|---|---|---|---|
| befriend | You and {t} grew easier together. | {t} took your company civilly enough. | Your attentions sat ill with {t}. |
| win_favour | You rose in {t}'s esteem. | {t} marked your service, and little more. | {t} was not to be won. |
| flirt (lord) | {t} warmed to your attentions. | {t} let your attentions pass without answer. | {t} cooled toward you. |
| feast | Your hall feasted, and your house was glad of it. | The feasting was pleasant and soon forgotten. | The feast ended in a quarrel between {a} and {t}. |
| family time | Your family had your company, and were glad of it. | You kept your family's company. | — |
| hold court | You held court, and the county was the quieter for it. | You held court; little changed. | — |
| oversee works | Your eye on the works hurried them on. | You watched the works rise at their own pace. | — |
| drill | Your levies drilled until they moved as one. | Your levies drilled. | — |
| hunt | The hunt was good. | The hunt came home with little. | You were hurt in the hunt. |
| train / study / devotion / rest (lord) | The days at arms / at your books / at prayer / of rest did you good. | — | — |
| household befriend / win_favour | {a} spent the days winning {t}'s regard. | — | — |
| household flirt → lord | {a} sought your company through the days. | — | — |
| household court | {a} courted {t}. | — | — |
| household undermine (found out) | — | — | {a} was found sowing tales against {t}. |
| household seek_advancement / petition | {a} waits on you with a petition. | — | — |

The **opening paragraph** (one model call after the last day, `CHRONICLE_SYS`; on failure, no
paragraph — never a canned one):

> You write the opening of a household's chronicle for a span of days just past, in a grounded medieval world (1066). You are given the facts of those days as the lord of the house knows them; nothing else happened. Write one paragraph of four to six plain sentences, in the past tense, speaking to the lord as "you": what he set himself to and how it went, what stirred in his house, and the weightiest news from beyond his walls. Use only the facts given: invent no event, no person and no outcome, and name people exactly as they are written. Write what a person standing there could see, hear or count; no speech, no quotation. If the days were quiet, say so plainly. Reply STRICT JSON: {"paragraph": "<the paragraph>"}

User message: the span's dates, then the chronicle's fixed lines and headlines as a plain list (the
lord's pursuits first, then the house, then the realm, then the wider world). Temperature 0.7,
max_tokens 400, the same client.

## D. Who may aim at whom (the menu builder) and the fallback

- Targets are ids the server lists; a soul is offered a person only if it KNOWS them (HAS_MET or kin or
  council) and they are alive and not away. Never a minor for `flirt`/`court`; `contact_engine.
  romance_barred` both ways; `court` only between two unwed adults (no MARRIED_TO, no BETROTHED_TO).
- `befriend`: up to 6 known people, the lowest-opinion first (mending) and then the warmest.
- `win_favour`: the lord, councillors, and anyone noble the soul knows (up to 6).
- `flirt`: adults the soul's ATTRACTION_TO is ≥ 20 for (the lord included, when ≥ 20).
- `undermine`: people the soul's opinion of is ≤ −30 (never the lord: that is a scheme).
- `scheme`: only if the soul already holds a grievance thread target and the fort has fewer than
  `drama_engine.MAX_ACTIVE_THREADS` live threads; the target is that grievance.
- `petition`: only an officer whose `finance_state.officer_goals[tid]` holds an ask; `{ask}` is its
  plain description.
- **Fallback table** (model down / off-menu / timed out), keyed `h01(f"span|{span_id}|{cid}|pick")`
  over weights: rest 1; befriend 1 (+1 Gregarious); win_favour 0.5 (+1.5 Ambitious); flirt 0 (+1.5
  Lustful, only with a ≥ 20 target); undermine 0 (+1.5 Deceitful or Vengeful, only with a target);
  devotion 0.3 (+1.5 Zealous); train 0.3 (+1 for a soldier's role); study 0.3 (+1 for a clerk's or
  steward's role); petition 1.5 when offered. The weighted pick's target is the first on its list.

## E. The home deed roll (plan §4)

Each span day, ONE roll for the lord's settlement: `λ = 0.35 × (1 − exp(−N × 0.0105 / 0.35))` over its
N adult residents (off_screen_engine's own curve), count 0–1 (cap 1 a night), keyed
`span|{span_id}|home_deed|{day}`. Kinds and weights: the overnight roll's theft / affair / kill with
its own weights (kill keeps KILL_BASE), plus three toward the lord: **gift** (a soul whose opinion of
him ≥ 50: weight 0.6), **slight** (opinion ≤ −20: weight 0.6), **chamber theft** (Thief or Greedy:
weight 0.5). A household pursuit adds +1.0 weight to its kind (flirt/court → affair only if one of
the pair is married; undermine → slight; scheme → the thread, not a deed). Witnesses, deeds,
`deeds.learn` and `deed_witness.resolve` exactly as off_screen_engine does them.

## F. Memories (through `memory_gen.write_moment`; noun phrases; ≤ 1 per soul per span)

`{season}` = the season of the span's middle day (spring/summer/autumn/winter), `{year}` its year.

| outcome | whose memory | summary |
|---|---|---|
| lord's befriend/win_favour/flirt, good | the target | the lord's attentions in the {season} of {year} |
| lord's feast, any | each league soul | the lord's feast in the {season} of {year} |
| lord's hunt, any | each companion | the lord's hunt in the {season} of {year} |
| lord's family time, good | spouse and children | the {season} the lord kept to his family |
| household befriend/win_favour, good | the target | {a}'s attentions in the {season} of {year} |
| household flirt, good | the target | {a}'s glances through the {season} |
| household undermine, found out | the target | {a}'s tales against me in the {season} |
| train/study/devotion, good | the actor | a {season} at arms / at my books / given to prayer |
