# The Span — skipping time that still feels alive (plan v1.3, 2026-10-14: v1 + Argon's review §13 + the user's answers §8)

## The ask (user, 2026-10-14)

> Should a player want to skip ahead by a day, week, month, they can click wait, but I'm not sure
> anything much happens behind the scenes. I want the player to pick what they want to try and
> achieve during the period of time that passes, and the same question asked to all the active NPCs
> too, plus the rulers of the different realms. Maybe for the player it can be in a booklike format
> like the world wizard. Then the server rolls to see how successful they are. Opinions can change
> between people by a set amount, and random deeds can happen too, to people or between people.
> ... realms changing hands depending on wars.

And the earlier rule this answers (user, 2026-10-12, `plans/finances-2-money-means-something.md:51`):
*"play each day out, or skip forward months (a future loading-screen mode where NPCs pick goals for
the span and roll for them) ... waiting is cheap, so waiting must be eventful: tidings accrue and are
read on waking."* `finance_state.officer_goals[tid]` was written as this mode's hook; nothing reads it.

## What a wait does today (five Gemini reads + one measurement, 2026-10-14)

**The world already runs through a wait — the player just never sees it, and nobody intends anything.**

- **Client**: Wait menu (`UIOverlay.ts:542`) — 1 h, 6 h, 1 day, 1 week, Custom (`WaitPicker.ts`, up to
  90 days), "Wait while doing…" (a pastime: LLM-priced stress/piety/health drift, a vignette at the end).
  A long wait is a loop of `POST /api/tick` 1440 (`UIOverlay.ts:670`); the server clamps a tick to a day
  (`tick_engine.py:2063`).
- **Each day-tick**: `world_clock.advance` = 24 hourly schedule passes (`plan_ticks`), then
  `run_day_passes` (`tick_engine.py:1884`): lifecycle (births, deaths, weddings, conception), affect,
  needs, memory hygiene, religion, noble travel, post, war field/leaguer, **war** (marches, sieges,
  weekly battles, AI declarations, peace, **titles changing hands** — fully automatic AI-vs-AI,
  `war_engine._make_peace`/`_apply_term`), diplomacy (couriers, instruments, AI answers), **finance**
  (monthly `_run_month`: taxes, works, loans, people growth, missions billing; missions settle in
  `officer_missions.daily_step`), **off_screen_engine** (overnight thefts/affairs/killings between NPCs
  in every settlement EXCEPT the lord's, with witnesses, deeds, opinion/trust/fear edges), justice.
- **What the player is told**: up to 6 events of the LAST day as toasts, and "(N days pass.)".
  Everything else lands silently: world news goes by the word door (`word.py`, a servant's mouth or the
  post — and no servant walks during a wait), the Economy book's 6 tidings, the Military book notices.
- **Nobody intends anything**: the household (the idle league, LLM-driven) only acts on the final
  stride; on 60-minute strides every goto aborts (`GOTO_MAX_WALK_MIN 30`) and every search gives up
  (`SEEK_MAX_MIN 45`). Rulers have temperament (war appetite) but no span intent.
- **Engines that are only right when stepped one day at a time** (all fine under today's day-loop,
  all wrong under any multi-day jump): `affect.daily_decay`, `needs.daily_pass`, `post_engine.daily_pass`,
  `noble_travel.daily_pass` run once per call; `off_screen_engine` clamps catch-up at 14 days,
  `lifecycle`/`religion` at 30; `_advance_journeys` runs only inside `/api/tick`; `_gaoler_round` keeps
  an in-memory day. **So the Span steps the world ONE DAY AT A TIME, always.** It never jumps.
- **Cost** (measured on a world copy, see §9): ~2 s a game day, flat; 30 days ≈ 1 minute. But the
  server's memory climbs ~37 MB a day with no plateau — a season would add ~3 GB. Found first (§9).

## 1. The shape

A wait of **a day or more** becomes a **Span**: three moments, one book.

1. **The Intent** (before) — a book, the world wizard's `BookShell`: how long, what the lord will try
   to achieve, what wakes him. Sealed with "Let the days turn".
2. **The Turning** (during) — the same book open on a calendar spread: the date turns day by day, the
   chronicle fills on the facing page as things happen (CK3's ticking headlines, the user's "loading
   screen"). A Stop chip ends it at the next dawn.
3. **The Chronicle** (after) — the book again: how each pursuit went, what the household sought and
   how it went (as far as the lord would know), the realm, the wider world, and the letters waiting
   for an answer. Every line is a fact the world now holds: opinions moved, deeds recorded, memories
   written — so souls TALK about the span afterwards.

A wait under a day stays exactly as it is (the quick menu and "Wait while doing…").

**The law that keeps it honest — a Span is the condensed form of the same days, not a different
world.** Everything outside the lord's household runs exactly as it would if he played the days out
(same engines, same keyed dice, same order — the finance probe's "daily == jump" stays byte-identical
for everything outside the household). What the Span adds is the *agency* that live play would have
supplied: the lord's pursuits (his walking and talking, condensed), and his household's pursuits (the
idle league's LLM turns, condensed). Rulers already have their own agency in the normal passes (war
appetite now, `ruler_ai` in Realm Statecraft wave 3), so a ruler never acts differently because the
player skipped.

## 2. The Intent book

Built on `game/src/ui/menu/book/BookShell.ts` (the wizard's two-page spread, page turns, pips,
widgets: pills, capsules, steppers, toggles), lifted so it can mount in-game in `#ui` as well as
`#menu`. Opus builds all of it (user: all UI is Opus's).

**Page I — The Span.** Pills: *a day · three days · a week · a fortnight · a month · a season*
(1/3/7/14/30/90; a stepper for an exact count of days, max 90 as today). Left page drop-cap: the date
now and the date he wakes. **"Wake me for"** toggles (CK3's pause settings), all on by default:
a letter needing my answer · war declared on me or by my liege · my lands attacked · a death or birth
in my family · someone at my door who will not wait (a summons, an urgent petition) · an appointment
I made. **"While you are away"** ledger, read-only with links to the books that own them: missions
under way and their due days, works building, wars and hosts, letters on the road, appointments that
fall inside the span (named: "you will miss supper with Lady Ysolde on the 14th" unless woken).

**Page II — Your pursuits.** Slots by span: 1 for a day to three days, 2 for a week or fortnight, 3
for a month or season. Each slot is a card: the pursuit (pills by family), its target where it has one
(a person picker over people the lord KNOWS — the dossier's met/named gate; a council seat; a county),
the odds in words ("a fair hope", "long odds") from the same contest table as council missions, the
cost (gold, a word on risk: "if found out, Sir Hugh will know it was you"), and the stakes ("his
regard of you, a little either way"). An empty slot is allowed ("Let the days take care of
themselves").

**Page III — Seal.** The summary in the wizard's seal style; "Let the days turn".

**The Turning spread** (user, 10-14: "some kind of nice calendar ticking through animations").
Left: a calendar that turns — **bespoke and animated is welcome** (user, 10-14: "you don't have to
reuse the calendar; if something bespoke with an animation would look nicer, go for that"): the day
cell lighting, the leaf turning at each month's end, feast days and appointments marked as they pass.
The UI builder's call. Fallback if bespoke does not earn its place: lift the HUD month grid out of
`CalendarSheet.ts` into an embeddable view (today the sheet is a full-screen veil, a global singleton,
and re-reads at most every 8 s — read 10-14), so there stays ONE month grid. Either way it reads the
calendar endpoint's marks (feast, quarter day, appointment, birthday, deadline, journey, account day). Right: the chronicle so far, newest first, one line per headline (§6), each with its day.
Beneath both, a **big "Stop here" button**: the span ends at the current day (no further days are
stepped; the Chronicle is written for the days that passed) — for when something drastic happens and
the player wants the clock back.
- **News pops up and does not pause**: a headline lands on the right page with a brief flourish (a
  death, a battle, a county lost) and the days keep turning.
- **A letter pauses** (user, 10-14): when a letter or instrument arrives for the lord, the days stop
  and the letter opens over the book (the Letters window's reader, its answer chips live) with two
  choices: *Answer now* (the chips; the span resumes when he closes it) or *Later* (it waits in his
  satchel and on the pending list; the span resumes at once). Either way it is one click to carry on.
- **The other wakes** (war declared on him, his lands attacked, a death or birth in his family, a
  summons, an appointment) stop the span with the event shown and two chips: *Attend to it* (the
  span ends there) and *Carry on* — except *war declared on me* and *a letter that lapses before the
  span ends*, which always stop it (user agreed, decision 6).
- **Save and Load are greyed out** while a span is open (user, 10-14), with a tooltip "the days are
  turning". No such gate exists today: `PauseMenu.ts:32-33` disables them only when `MenuManager.available`
  lacks `saves` (a static set), and a save during a tick fails with a 503 "World is busy". The span
  adds a live flag the pause menu reads; Escape during the Turning pauses the stepping while the menu
  is open. A crash or reload mid-span still re-opens the book where it stopped (§5).
- **The letter pause** blocks the stepping loop on a promise (the `RestPopup.ask` pattern, the one
  blocking prompt the client has) around the Letters window's reader (`LetterPanel.openReader`).

**The Chronicle book.** Leaves: *Your pursuits* (each with its band and what moved), *Your house*
(what each soul sought, as far as the lord knows), *The realm* (his lands: tax, unrest, works, people,
missions, cases), *The wider world* (wars, battles, sieges, peaces and the titles that changed hands,
deaths of rulers, successions, marriages), *Awaiting your answer* (the pending-answers list as
`tp-chip`s — the Letters window's own renderer). A short model-written opening paragraph above the
leaves ("the season in a paragraph", narration, §7). The Chronicle is kept: the Journal's Chronicle
tab gains a "Spans" list so the lord can reread it.

## 3. Pursuits — one catalogue, the lord's and the household's

The same verbs on both sides (CK3 symmetry: the steward's son can court your daughter). The romance
pair differs because the engines do: `romance_engine` is the NPC-to-NPC courtship machine (dates
staged between two souls in the keep, `romance_engine.py:19-21, 252`), while the lord's courtship is
LIVE — his own words in a talk. So the lord **flirts** in a span; two NPCs **court**. A soul who flirts
at the lord moves nothing in him (the player has no attraction edges — he decides) but the Chronicle
tells him she sought his company.
Each pursuit is a **contest** rolled at weekly beats (day 7, 14, …) and on the last day; a span under a
week rolls once, weighted by its days. Every roll is keyed:
`span|{span_id}|{actor}|{slot}|{beat}` (crc32 `h01`, the house rule) — a replayed span lands the same.

**The contest** is wave 2's mission contest, never copied. Today `officer_missions.contest(conn, m)`
(~640) is bound to a mission dict, so Phase 2 lifts its arithmetic into one generic
`officer_missions.contest_terms(conn, actor, counterpart, skill, base, regard_terms, own_terms)` that
`contest()` itself then calls (one formula): `base + (actor skill − counterpart skill)/SKILL_DIV (40)`
+ the target's regard of the actor (opinion/trust/esteem/fear/attraction, each `score/100 × weight`)
+ the actor's own regard terms; clamp `P_MIN..P_MAX` (0.05–0.95). Skills via `skills.skill_of` (five,
0..20). Odds words via `officer_missions.odds_word` ("a forlorn hope" … "all but certain"). Edge
changes via `drama_engine._bump_edge` (all five tables, clamped, and it bumps the read-cache epoch). The margin
`h01 − p` picks a **band**: *triumph · success · mixed · failure · disaster* (disaster only for risky
pursuits). Each band carries **set amounts** (the user's words) per beat — the table is mine to tune.

| Family | Pursuit | Target | Skill vs | Moves (on success; disaster in brackets) |
|---|---|---|---|---|
| People | **Befriend / mend** | a known person | diplomacy vs — | their opinion +8, trust +5 |
| People | **Win the favour of** | a ruler, vassal or councillor | diplomacy vs diplomacy | opinion +10, esteem +5; gold spent on gifts |
| People | **Flirt** (the lord) | a known adult, not `romance_barred` | diplomacy + attraction terms | their attraction toward him +6 (failure −4: a flirt can misfire); nothing else — the span forces no scene and no arc (user, 10-14) |
| People | **Court** (NPC → NPC) | an adult in the household, not `romance_barred` | diplomacy + attraction terms | opens or advances a `romance_engine` arc (its dates count as held on success) |
| People | **Undermine** | a rival | intrigue vs intrigue | others' opinion of the rival −6 (found out: a deed, the rival and his friends wronged) |
| Self | **Train at arms** | — | martial | martial skill +1 chance, health ±, stress +; (a wound) |
| Self | **Study** | — | learning | learning/stewardship +1 chance |
| Self | **Devotion** | — | learning | piety +, stress −; the chaplain's opinion + |
| Self | **Rest and mend** | — | — | health +, stress −; heals Wounded/Feverish faster |
| House | **Feast the household** | — | stewardship | the household's opinion +4 each, stress −; gold; (a drunken scandal deed) |
| House | **Time with the family** | spouse, a child | — | their opinion +6; a child's tutoring = a keyed +1 to one of the child's five skills on a triumph |
| Realm | **Hold court / ride the county** | a county he holds | stewardship | unrest −, vassals' opinion +; petitions heard (justice cases move) |
| Realm | **Oversee the works** | — | stewardship | a triumph takes one month off a work's `months_left`; (the skim audit stays a council mission — not here) |
| Realm | **Drill the levies** | — | martial | `finance_state.drill_until[tid]` for 3 months, read by the war engine as +5% host strength |
| Realm | **Hunt** | companions | martial | stress −, companions' opinion +; (a wound) |

**Council missions, works, wars and letters are NOT pursuits.** They already have their books and
chips (Council window, Economy, Military, Letters — chips at three distances, Realm Statecraft). The
Intent book shows them under way and links to those books; it never duplicates their actions.

**The household's pursuits.** Asked of the **idle league** and no one else (user, 10-14): the souls
`idle_engine.priority_queue` would deal turns to (met, enriched, not riding, LEAGUE_CAP 12), read at
the moment the book is sealed — asleep or not, since a span is days. **Each soul CHOOSES by a model
call** (user, 10-14: "it should be a model call, no way around that; the results are weighted dice"):
- **The prompt is the idle prompt with different instructions** (user, 10-14: "the full dialogue/idle
  prompt or a close variation of it, BUT with different instructions, so they act in character"):
  the idle engine's own builder supplies the whole head and the soul's facts exactly as for an idle
  turn (IDLE_PROMPT_BUILDER), and only the instruction block is swapped: the span's dates and length,
  and a MENU — the pursuit ids they may take, each with its allowed targets as ids from a list the
  server built (only people they know, never a minor for Court or Flirt, never the lord's own chamber
  for a theft). It returns `{pursuit, target, aim}`: `aim` is one private sentence in their own voice,
  written as their plan-note aim through the idle engine's own writer (`mem_plan_{cid}`), so their
  talk after the span carries the same intention. An id off the menu, or a target off the list, is
  refused and the soul takes the fallback. The cache law holds (the shared head first, per-soul
  values in the volatile tail); no example lines. **The instruction block is my text**, written into
  this plan before Phase 2 dispatches; builders wire it, never author it.
- **The outcome is dice**: the model picks; the contest (below) rolls. The model never says how it went.
- **Cost and pacing**: the calls start the moment the player seals the book and run while the first
  days turn; nothing needs a pick until the first weekly beat (day 7; the last day for a shorter
  span), and the step waits only if a pick is still out. A day asks no one (one day is not a plan).
- **Fallback, never a stall**: model down, timed out, or off-menu → a keyed weighted table from traits
  (Ambitious → win favour; Lustful → flirt or court; Deceitful/Vengeful + a rival → undermine;
  Zealous → devotion; Gregarious → befriend; high stress → rest). The probes run on the table.
- **NPC-only pursuits**: **seek advancement** (a petition waiting for the lord when the span ends: a
  post, land, a marriage — a pending item with chips) and **scheme** (opens one of drama_engine's
  `THREAD_TEMPLATES` — poison plot, embezzlement, affair, feud — whose beats then run day by day as
  they do in live play; capped at one new thread per span per settlement, only from souls already
  holding the grievance, and only while the fort has fewer than `drama_engine.MAX_ACTIVE_THREADS` (3)
  live threads). A councillor's standing asks (`finance_state.officer_goals[tid]`, Finances II's hook)
  are put on his menu first — the hook is finally read.
- **An NPC may flirt with the lord** (user, 10-14: "that SHOULD be allowed"). The lord has no
  attraction edges (the player decides for himself), so it moves only HER edges toward him (success:
  attraction +4, opinion +2, she is emboldened; failure: attraction −3, she cools), writes a
  Chronicle line ("Lady Ysolde sought your company through the autumn") and her memory, and on a
  triumph queues one live approach after the span (she seeks him out; what happens is play). Minor
  fence and `romance_barred` apply both ways.

**Everyone else** (the council's thin families, servants, knights, villagers) gets no pursuit; the
overnight roll (`off_screen_engine`, and the span's home roll, §4) is their life, as today. The
council's families do live in the keep (read 10-14: a spouse ~75–90 %, one or two children ~80 %, in
the officer's own chamber on trundle beds, generated thin like servants). Giving them household roles
is a world-gen item, not this epic (OPEN_ITEMS).

## 4. Random deeds — the overnight roll comes home

`off_screen_engine` excludes the lord's own settlement because the live idle engine covers it
(`word.lord_place`). During a Span the live engine is not running, so **the lord's settlement gets its
own overnight roll for the span's days** — a separate helper in `span_engine.day()`, NOT a change to
`off_screen_engine` (Argon F05: its world-wide 12-a-day cap serves the player's county first, so
adding his settlement there would starve the rest of the world and break "the world outside equals
plain waiting"). Its own rate and cap, its own keys (`span|{id}|home_deed|{day}`), and the lord
himself in the target pool (`_residents` strips him today). The household's pursuits bias the kinds (a soul courting a married woman → an affair is likelier; an
underminer → theft or a slander deed). Deeds toward the lord himself join the table: a gift, a slight,
a theft from his chamber, a whispered slander — each a `deeds.record` with the wronged and the glad,
witnesses by the existing `deed_witness.resolve`, so he learns of what was SEEN (and the Chronicle says
"you heard that…" only for what reached him). Rates are mine to tune; the world-wide daily cap stays.

## 5. The engine (`backend/db/span_engine.py`, `backend/span_api.py`)

- **One store**: `GameState.span_state STRING DEFAULT ''` (in the GameState CREATE map and
  `ensure_migrations` — Kuzu law 10), JSON written once per endpoint, post-commit — never inside a
  transaction that may roll back (the >1.5 KB rollback wedge) — with ONE writer module. Holds the open
  span (id, start, days, slots, the household's picks, wake settings, cursor day, ≤ 40 headlines) and
  the last 8 closed chronicles as summaries for the Journal; kept under 16 KB.
- **Endpoints**: `GET /api/span/intent` (the book's data: allowed spans, slots, pursuit catalogue with
  eligible targets and odds words, the "while you are away" ledger), `POST /api/span/begin`
  (validates, rolls the household's picks, stores), `POST /api/span/step` (advances ONE day, returns
  that day's headlines and any wake), `POST /api/span/stop`, `GET /api/span/chronicle/{id}`.
- **Before the first day** (`begin`): refuse on a road journey (a plain Wait still works there), in a
  parley, in a live war-field scene, in an open moot or council, while dying or collapsed; end a
  running pastime; stand a sneaking lord up; a vampire lord outdoors is refused unless he has a roof;
  name a pending trip muster in the ledger. An **imprisoned** lord may span, with prisoner pursuits only
  (rest, devotion, study, befriend his gaoler or captor). Clear every household walk, seek and idle
  agenda (they would dangle).
- **One day of a span**, in post_tick's own order, minus the 24 hourly schedule passes nobody watches
  (Argon F02/F03/F06/F15/F16 named each hourly duty a day still owes):
  1. appointments falling inside the coming day are checked FIRST (a wake at the appointed hour, or
     `appointment_engine.on_tick` lapses it if the wake is off);
  2. the clock crosses exactly one midnight to the same minute; `_advance_journeys(1440)` (post
     riders and noble trains keep riding) BEFORE `run_day_passes` (every engine, unchanged);
  3. **ONE ordinary schedule pass** (`tick_engine._schedule_pass(60, …, heavy=True, ambience=False,
     dispatch_idle=False)`) at the landing hour — not 24. It places the household where its schedule
     says, and it already carries most hourly duties (needs' schedule pass, `temp_traits.tick`, the
     gaoler round, the post round, drama's heavy stride); the builder lists what it does NOT carry and
     calls those explicitly. The duties named here are the checklist:
     `temp_traits.tick`; the gaoler round (moved into the day passes with a stored cursor); the post
     round of the lord's fort (his letters into his hand, the household's mail answered);
     `death_narrative.world_news_for_player`, `war_engine.news_for_player`, `word.deliver_pass`
     (household news the Span reads as "word reached you"); `drama_engine.on_tick(… 'heavy' …)` for
     his HOME fort (with seeding and arcs refreshed, at the full minute);
  4. the household is **placed** where its schedule says at the beat hour (so witnesses stand somewhere
     true), then `span_engine.day()` (pursuit beats, the home deed roll), then
     `death_engine.process_pending_deaths`.
- **Needs are suspended, then dealt** (user, 10-14: "we have to assume people look after themselves
  while time is passing; the needs are there to ground the characters while time advances normally").
  For the span's days, `needs.daily_pass`'s starvation/exhaustion penalties and `affect.break_soul` are
  skipped for the lord and every `needs_live` soul (a span flag the pass reads; meals and sleep are
  only credited in the hourly pass, so without this the household would starve from day 2 — Argon
  F02). When the span ends, each soul's bars (hunger, energy, ease, purpose, social…) are **dealt** a
  keyed plausible value for the landing hour (rested at dawn, hungry before supper), re-anchored with
  their `*_at` stamps. Stress and health still take the pursuits' and events' deltas. No one starves
  on a wait.
- **A span outlives the client.** An open or unread span is returned by `GET /api/span/intent` and the
  boot state; a reload, crash or loaded save re-opens the book on the Turning, the wake or the
  Chronicle — never strands a half-stepped span.
- **Wakes**: `span_engine.day()` checks the wake list after the day's passes — a NEW id from
  `diplomacy.pending_for(conn, pid)` (Realm Statecraft's one list, ~2 ms: peace offers and ransom
  demands, which never lapse, and the war summons, which lapses at its muster day — 14 or 21 days;
  diff the ids, not the length), a personal letter delivered to him (unread count up), a war involving his top title began,
  his county has a host in it, a close-kin death or birth event, a summons or urgent petition, an
  appointment inside the next day. A wake ends the step with the event and the remaining days kept, so
  "Carry on" resumes the SAME span (same id, same slots).
- **Per-day cost budget**: §9. The client drives one `step` per day (as it drives ticks today), so the
  Turning spread shows progress and Stop works between days.
- **Determinism**: every roll keyed on the span id + actor + slot + beat; the household's picks keyed
  on span id + cid; a probe asserts a replayed span on a world copy is byte-identical, and that the
  world outside the household after a 30-day span equals 30 day-ticks of plain waiting (the "daily ==
  jump" law, extended).

## 6. What the player is told, and how it stays honest

Headlines come from what the day's passes ALREADY emit (`events`, war news, finance tidings,
lifecycle events, mission settlements, deed records) plus the pursuit beats, filtered by **what the
lord would know**: his household's doings that were seen or told (KNOWS_DEED, the word door's queue
for household news, which a Span delivers as "word reached you" instead of a servant's walk — the word
door stays the one door, the Span is its reader), his realm's ledgers, public heraldry (wars, peaces,
title changes, ruler deaths — public by Realm Statecraft decision 6), and letters that arrived (they
are in his satchel, unread, as today). A soul's secret pursuit that was not found out appears nowhere
— he learns of it the way he would have in live play, later, or never.

## 7. Prose — who writes what

- **Narration may be fixed** (the no-canned-voice rule covers a soul's spoken line, not narration):
  chronicle lines are fixed phrases per event kind and band, written by me.
- **One model-written opening paragraph** per Chronicle (the pastime vignette's pattern: one call,
  after the last day, from the headline facts; on model failure, no paragraph — never a canned one).
  My prompt; no example lines.
- **Memories** through `memory_gen.write_moment` (the ONE memory door; deterministic, no model call —
  `memory_gen.py:471`; dealt strings are noun phrases; it runs a DDL guard per call, which §9's
  cache fix must make cheap): each
  pursuit outcome that touched a soul writes one memory for that soul ("the lord's hunting party in
  the autumn", "his gifts at the feast"), so the household's idle talk after the span refers to it.
  Batched; capped at one per soul per span plus deeds' own memories.
- **No spoken lines are generated during a span.** The first words after it are live play.

## 8. Decisions (the user's answers, 10-14)

1. **How the household chooses**: **a model call per soul, a closed menu; the outcome is weighted
   dice** (user). §3.
2. **Romance for the lord**: **Flirt, not a romance arc** — a few attraction points up or down, and
   the span forces nothing afterwards (user). §3.
3. **Rulers** (agreed): their span "intent" is not a new system — a monthly *focus* (expand /
   build / consolidate / court alliances / intrigue) rolled from temperament inside Realm Statecraft
   wave 3's `ruler_ai`, which every ruler has whether or not anyone skips. The Chronicle's *wider
   world* leaf reads it for rulers the lord KNOWS ("the King of Anglia is building"). Until wave 3
   lands, the Span shows only what rulers DID (wars, peaces, titles), which already happens.
4. **Order of building**: after Realm Statecraft **wave 2** merges — the Span reuses wave 2's
   `skills.py` (diplomacy, intrigue, learning), its mission contest table, and the one pending-answers
   list, and shares `officer_missions`/`finance_sweep`/the Letters window with it. **Wave 3 is not a
   dependency**: it only adds the rulers' monthly focus, which the Chronicle starts reading when it
   lands. Phase 0 (memory) and the §10 fixes touch neither wave and can start now.
5. **Longest span**: a season (90 days), repeatable (user).
6. **Wakes**: all may be declined except *a letter that lapses before the span ends* and *war
   declared on me* (user). In the code only the war summons lapses (at its muster day); peace offers
   and ransom demands wait forever (read r2, 10-14) — so the summons is the one letter that cannot be
   carried past.
7. **The Chronicle's prose** (asked 10-14): a results page of fixed narration lines (allowed — the
   no-canned-voice rule covers a soul's spoken line) under one model-written opening paragraph (§7).
8. **Marital status in the dossier** (user, 10-14; a side item, not the Span — it can ship first):
   a "Marital status" row on the dossier's left plate beside age and faith: *Married (to Lady X, when
   her name is known) · Betrothed · Widowed · Unwed · Concubine of …*, from the edges that already
   define it (`MARRIED_TO`, `BETROTHED_TO`, `WIDOW_OF`, `CONCUBINE_OF`, `FORMER_SPOUSE_OF`). **Fog of
   war**: shown when the lord knows the soul's `kin` fact (its `provable()` already checks
   `MARRIED_TO`), or the soul is his own kin, or a public figure he has met — exactly the family tree's
   gate (`player_api.py` ~5274), so the row and the tree never disagree; otherwise "Unknown to you".
   A lover is never shown there (secret). The server already builds the kin list behind that gate
   (`player_api.py` ~4459); the client stopped drawing it when the tree replaced it. Builder: a small
   Sonnet server change + the row (UI, Opus).
9. **Who is asked**: the idle league only (user) — so the council's thin families are not asked, and
   their household roles are a separate world-gen item (OPEN_ITEMS). **NPCs may flirt with the lord**
   (user), §3.
10. **Who builds** (user, 10-14: "use Argon to build as much as possible as usage is running out"):
   Argon takes every backend phase; Gemini Flash the reads and single-file fixes; the books stay Opus
   (UI, the user's rule).

## 9. Cost (measured 2026-10-14)

Real uvicorn on a copy of `netherbyholt-192068`, 30 × `POST /api/tick 1440` (`skip_idle`, no LLM),
the client's own loop (script: job scratch `measure/measure_ticks.py`):

| | wall clock | server memory |
|---|---|---|
| boot | — | 546 MB |
| 1 day | 0.9 s (cold days up to 3–4 s) | 614 MB |
| 7 days | 13.8 s | 914 MB |
| 30 days | 58.7 s (~2 s/day, not growing) | 1,670 MB |

**After Phase 0** (bfab842, the cache fix): 30 days 53.8 s, 1,188 MB; 60 days: 900 → 1,082 → 1,189 →
1,265 → 1,350 MB at days 10–50 (the slope falling, 18 → 8 MB a day), then **800 MB at day 60** — the
page cache and WAL released at a checkpoint. Bounded, not a leak. Phase 0 closed.

No `catch-up clamped`, no traceback, < 300 events in 30 days. **Time is acceptable for a "loading
screen"** (a month ≈ a minute, a season ≈ 3 minutes) and the Span should beat it: it drops the 24
hourly schedule passes per day. **Budget: ≤ 1 s a span-day on this world** (a month ≤ 30 s), measured
by `span_probe`.

**Memory is not acceptable**: +1.1 GB in 30 days, still climbing. It may be Kuzu's buffer pool filling
(bounded, harmless) or a leak (the 10-14 prepared-statement leak was one; the 10-05 "server grew to
~16 GB by day 130" was another). **Phase 0 finds out by measuring, not reading**: the same 30-day run
with `tracemalloc` snapshots and the Kuzu buffer-pool size logged per day; if Python heap grows, name
the holder; if it is the buffer pool, cap it and show the curve flattens. No span is built on an
unexplained climb. (User, 10-14: "does the server memory get emptied after the skip?" — not if it is a
leak: native memory the server lost track of is held until the server restarts, which is why the
cause must be fixed rather than the memory cleaned up after. A full buffer pool is held too, but it is
reused and capped, so it stops growing.)

## 10. Fixes the Span needs first (found by the reads; each small)

1. **An AI peace offer orphaned when its war ends** stays on `diplomacy_state.pending` (OPEN_ITEMS:28)
   — prune pending answers whose subject is gone, on the day it goes. A Span makes this common.
2. **The statement cache is wiped after EVERY DDL, even a failed one** (`kuzu_stmt_cache.py:74-79`
   bumps the generation in a `finally:`), and DDL guards run per call in the day's work
   (`death_engine.kill` → `ensure_schema` at `death_engine.py:747`; every `memory_gen.write_moment` →
   `ensure_memory_node_narrative_column`). Each wipe re-prepares every statement (~230 KB each, the
   10-14 leak's unit). The prime suspect for §9's climb (Argon F01; its claim that post_engine runs
   DDL 24× a day is wrong — that guard runs only in `configure`). Bump only on success; run each
   `ensure_*` once per connection. Phase 0 proves it with the curve.
3. **Appointments lapse with −3 opinion** when skipped past (`APPT_GRACE_MIN 30`): an appointment is a
   wake, and the Intent book names it.
4. **NPC romance arcs freeze during a Span** (`note_absence` is only called by the idle engine): an NPC
   pair with a Court pursuit advances its arc on weekly successes; an arc with no pursuit holds still
   and is neither retired nor advanced.
5. **The gaoler round runs only in the hourly pass** (`tick_engine.py:983`, inside `_castle_pass`) with
   an in-memory day: give it a stored cursor and call it once a day (§5 step 3).
6. **A 90-day Wait today**: the single-step engines are fine only because the client loops day-ticks;
   nothing changes there, but `sleep`'s `jump_to` is capped at a day — keep that cap.

## 11. Phases, and who builds what

0. **Memory** — Argon makes the `kuzu_stmt_cache` fix (§10.2); I re-run the 30-day measurement on the
   worktree. In parallel, the §10 fixes as Gemini Flash single-file dispatches.
1. **The engine** (Argon): `span_state`, begin/step/stop, the one-day step, wakes, guards, needs
   suspended and dealt, determinism; no pursuits yet — a span with empty slots must equal plain
   waiting outside the household. `span_probe` part 1 (written by Argon, run by me).
2. **Pursuits** (my table and instruction block, written into this plan first; Argon wires): the
   contest calls, the resolvers onto the existing doors, the household picker (the idle prompt
   variant + the fallback table), the home deed roll, memories, the Chronicle data. `span_probe` part 2.
2C. **The long-run crash** (found 10-15 by the Realm Statecraft W3 gate; memory
   `kuzu-native-crash-long-runs`): Kuzu 0.11.3 dies natively (0xC0000005, `_kuzu+0x565f77`) after
   30–220 game days of day passes on ONE open Database; in-process state, not file damage;
   reopening every 30 days avoids it. A season-long span is exactly that shape. **The span reopens
   the world every 30 span days** — between steps, outside any transaction, through the same
   close-and-reopen the snapshot save already uses (`worlds_api` save → `main._rebind_conn`, which
   repoints every module), lifted into one `reopen_active_world()` both callers use. Verified by a
   90-day span over HTTP on a world copy (`span_scenario`), the run that would expose the crash.
   Note for the other investigation: Phase 0 made prepared statements live longer (the cache is no
   longer wiped by every failed DDL); the crash predates the cache (seen 10-13), but a long span is
   the place to watch.
3. **The books** (Opus — UI is never Gemini's): the Intent book, the Turning, the Chronicle, the letter
   pause, the Save/Load gate, the Wait menu rewire. Screenshots before it is called done.
4. **Argon on the whole diff; `span_scenario`; the full suite `--soak`; merge; your hand-test.**

- **Me (Opus)**: the pursuit table, contest bands and set amounts, household pick weights, the deed
  rates for the lord's settlement, the chronicle phrases, the choice prompt's instruction block, the
  opening-paragraph prompt, the memory phrases, every audit, every probe run, the full suite, the merge.
- **Gemini Argon**: every backend build phase (user, 10-14), one concern per dispatch, file ownership
  named; this plan's review; the finished diff's review.
- **Gemini Flash**: the §10 fixes (single-file, exact), the reads before each phase, typings, OPEN_ITEMS.
- **Opus (UI)**: Phase 3.

## 13. Review (Argon, 2026-10-14, 14 min) — every finding and its decision

Each checked by me against the code before it was accepted.

| # | Finding | Decision |
|---|---|---|
| F01 | Memory climb = the statement cache wiped by DDL that runs per call | **Partly accepted** — the mechanism is real (`kuzu_stmt_cache.py:74-79`), and so are per-call DDL guards in `death_engine.kill` and `memory_gen.write_moment`. Argon's post_engine path is wrong (boot only). §10.2; Phase 0 proves it by measurement |
| F02 | Without the hourly passes the household starves (meals and sleep are credited only hourly) | **Accepted, user's shape** — needs suspended for the span, dealt at the end (§5) |
| F03 | Letters and news never reach the lord (post round, news passes and word door are all outside the day passes) | **Accepted** — §5 step 3 |
| F04 | The player cannot have a romance arc (`romance_engine.py:252`, verified) | **Accepted, user's shape** — the lord Flirts (attraction ± only, nothing forced after); NPC pairs Court with arcs (§3, §10.4) |
| F05 | His settlement in `off_screen_engine` would eat the world's 12-a-day cap, and the lord is stripped from targets | **Accepted** — a separate home roll in `span_engine` (§4) |
| F06 | Appointments, temp traits, vampire sun and sneak are hourly duties | **Accepted** — §5 begin and steps 1 and 3 |
| F07 | No guards for a journey, parley, war field, moot, prison, dying, pastime, muster | **Accepted** — §5 begin |
| F08 | `skills.py` absent; contest scale differs; the pending wake by length misses expiries | **Accepted** — hard gate on wave 2, the contest is called not copied, wake by id diff |
| F09 | Drama stepping needs seeding, arcs, the full minute and the home fort; thread cap 3 | **Accepted** — §5 step 3, §3 scheme gate |
| F10 | Placing the household only at the end makes witnesses stand in day-1 rooms; dangling walks | **Accepted** — clear at begin, place daily (§5) |
| F11 | `span_state` size and law 10 | **Accepted** — DEFAULT '', caps, post-commit (§5) |
| F12 | `memory_gen` needs an LLM, so offline memories fail | **Rejected** — `write_moment` is deterministic (`memory_gen.py:471-491`); only its DDL guard matters (F01) |
| F13 | A reload, crash or loaded save strands an open span | **Accepted** — §5 "a span outlives the client" |
| F14 | Drill, tutoring and works progress have no backing state | **Accepted** — each given its state in §3; the skim audit stays a mission |
| F15 | `_gaoler_round` is hourly only (`tick_engine.py:983`, verified) | **Accepted** — §10.5 |
| F16 | Journeys must advance BEFORE the day passes, as post_tick does | **Accepted** — §5 step 2 |

## 12. Verification

- `span_probe` (offline): determinism (a replayed span byte-identical); the "world outside the
  household equals plain waiting" check over 30 days; every wake fires; no engine clamp logs
  (`catch-up clamped`); pursuit bands land their set amounts and nothing more; per-day cost under budget.
- `span_scenario` (HTTP, real uvicorn): begin a month with three pursuits, an AI peace offer arriving
  mid-span wakes it, Carry on resumes, the Chronicle lists what the lord would know and not what he
  wouldn't (a secret pursuit unfound stays out).
- The full suite once, before the merge, by me, `--soak` (it touches war-adjacent passes).
- **Your hand-test** (feel, prose, the book — automation cannot judge these): skip a week with three
  pursuits, read the Chronicle, then walk the keep and talk to the souls it named — do they remember?
  Skip a season in wartime and see a county change hands in the wider-world leaf.
