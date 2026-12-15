# Matters — plan v2 (2026-10-17; eight Gemini Flash reads + Opus spot-checks + Argon's gate-one review folded)

> **v2 note.** Argon's review (4 blockers, 9 major, 4 minor) is folded in below; the decisions it
> changed are marked **[R]**. Argon also cited plan text that does not exist (`murder_schemes.py`,
> `marriage_law.py`, a "B8") — those citations were discarded; its code findings were checked and
> the ones that changed the design were re-opened by Opus (the oath rail, the monthly expiry cursor,
> the legitimation item).

## Context

The user (2026-10-17): "the matters chip is probably the next big thing, and a lot hinges on it" —
and asked for a plan that also **checks what is currently missing or disconnected**, with the example
that the deeds of Crimes & Punishment (10-11) predate the beneficiaries / SUPPORTS of Realm Statecraft
1.7/1.8 (10-13) and were never retrofitted ("crimes will always have someone who wanted it to happen").

Wanted since 2026-10-07 (OPEN_ITEMS "The council's matter, and a caught crime, as a chip"): the matter
a sitting is called on, and a caught crime, become something the lord can **pick up and act on** —
put it to the table, decree on it, defer it, doom it. The parked tutorial (OPEN_ITEMS, 10-10) lists
"the council matter as a chip; an aims card; the player proposal UI" as what is missing first.

**The finding that shapes everything:** the world already produces a great many things that wait on
the lord — 14 finance/military states, 8 justice states, 10 statecraft/post states — but each lives in
its own corner with its own surface (or none), and almost none can reach the council. There is no
docket, no inbox, no aims. Several systems *tell the player something happened that did not*. So this
epic is two things in one: **a matters layer** (one docket over every source, one set of verbs, chips
wherever the lord meets a matter), and **a reconnect pass** that makes the sources honest before the
docket shows them off.

Evidence: the eight read reports (JSON) are in the session scratchpad; claims marked ✓ below were
re-opened by Opus in the code, the rest are Gemini-reported with file:line and are re-checked by the
builder of the phase that touches them.

---

## Part A — the audit: what is missing or disconnected

### A1. Broken promises (the game says something happened and it did not) — fix FIRST

| # | What | Where | |
|---|---|---|---|
| A1.1 | A council that sits without the lord "carried the matter in your absence" — a keyed die, narration only; `apply_decision` and `mark_heard` are never called. Nothing changes; the acute matter re-mints next month. | `council_session.dooms_without_you` 1581, `sit_without_lord` ~1760 | ✓ |
| A1.2 | `raise_toll` is in `MOTION_KINDS` and `proposal_line` but has no branch in `apply_decision` → `no_such_motion`; trains carry no tolls anyway (OPEN_ITEMS knows the latter). | `finance_sweep.py:477`, 521-606 | ✓ |
| A1.3 | A queued proposal put to the table is **popped at once**; if the sitting rises undecided it is gone for good. | `main.py` `/api/council/propose` ~16727 | ✓ |
| A1.4 | `finance_state['proposal']` holds **one** proposal per title; the Economy, Military and Prisoners books all write it, so the second silently erases the first. | `finance_api.py:314`, `dungeon.py:2444`, `military_api.py:537` | ✓ |
| A1.5 | An AI peace offer whose war ended by other means stays pending and errors on Accept ("the terms come too late"). Already in OPEN_ITEMS:274. | `peace_terms.py` 440-495 | |
| A1.6 | The Prisoners window renders "Sentenced, in your gaol" but the server never fills `sentenced`. Commoners in the lord's gaol are invisible until they walk free. | `dungeon.py` view ~2337 vs `PrisonersPanel.ts:203` | ✓ |
| A1.7 | `motionText` has no case for `prisoner_fate`, `press_claim`, `press_independence` — the Economy book shows "prisoner fate" with no prisoner, no fate. | `EconomyPanel.ts` 1156-1209 | |
| A1.8 **[R]** | `finance_matters.acute_matter` returns only `found[0]`; every lower-priority fiscal matter is hidden, and multi-instance keys (`loan_due`, `loan_missed`, `banditry`, `stalled_work`) carry no loan/county qualifier, so two of a kind collide. | `finance_matters.py` 33-126 | |
| A1.9 **[R]** | The sitting's matter is **baked at dawn** by `seed_day` into the EventNode; `/api/council/convene` reads the baked line, and `/api/council/chair_motion` re-reads `formal_matter_line()` — so anything that becomes urgent after dawn never reaches that day's table. | `council_session.py` 1455-1519, `main.py` ~16339, ~16620 | |
| A1.10 **[R]** | Two more absent-council holes: a lord who opens the sitting then walks out is closed by `_rise_the_sitting(lord_present=False)` with no settle at all; and `dooms_without_you` rolls its verdict independently of the per-councillor votes it reports (the tally can say 3–1 against and the verdict "carried"). | `main.py` ~17340-17447, `council_session.py:1581` | ✓ (second half) |

### A2. Silent expiries and silent auto-decisions (the player is never told, or told only after)

| # | What | Where |
|---|---|---|
| A2.1 | Marriage proposal to the lord lapses after 90 days, voided with no word. **[R]** And the expiry runs only on the month rollover (`daily_step` returns early behind the month cursor ✓), so it lands up to 30 days late. | `matches.py` 614-640 |
| A2.2 | A call to arms lapses after 45 days, −20 with the caller, no word of why — behind the same monthly cursor. | `alliances.py:1058` |
| A2.3 | An alliance offer and a ransom demand **never** expire (inconsistent with A2.1/A2.2). | `alliances.py` (no expiry ✓), `dungeon.py` |
| A2.4 **[R]** | Two different things. A **caught-in-the-act grievance** (a CaseNode in `grievance`) lapses silently after 30 days (`_lapse_grievances`). A **reported deed** (`deed_report` → `KNOWS_DEED {via:'told'}`, no CaseNode) never lapses — it simply sits, pressable only face to face with the doer (Accuse). | `justice_engine.py` 1006-1020, `word.py:1075`, `deed_witness.py:229` |
| A2.5 | A wergild's 14-day `due_day` is read **only** by the calendar ✓; no word, the kin never seeks him, nothing happens on the day; the quarter court quietly turns it into debt. | `justice_engine.py:726`, `calendar_view.py:383` |
| A2.6 **[R]** | Sanctuary: no word when a fugitive **takes** sanctuary in the lord's church (`_set_sanctuary`); he hears only at the abjuration on day 40 (`abjure` sends `_court_word`). No action in between. | `crime_actions.py` 396-409, 1076-1086 |
| A2.7 | A by-face case lapses after 3 put-offs with no warning. | `justice_engine.py` 1753-1801 |
| A2.8 | A feud thread aimed at the lord (turned away at the door, opinion ≤ −40) stages beats and culminates in 4 days; invisible, no counterplay. | `door_engine.py:867`, `drama_engine.py:1275` |
| A2.9 | A stalled work is abandoned after 3 weeks (half the cost lost) with no courier to a travelling lord. | `finance_works.py:543` |

### A3. The SUPPORTS retrofit (the user's example, and its relatives)

SUPPORTS is not an edge: it is `INVOLVED_IN {role:'beneficiary'}` on a Deed, read by `stake_of`,
`react`, `witness_choice`, `supports.living_beneficiaries`, the oath rail (`canvass_oath`/`oath_answer`),
the audit (`support_mod`, crooked auditor), `council_division.supporter_cast` and
`council_engine.dismissal_stake`.

| # | What | Where | |
|---|---|---|---|
| A3.1 | Of 33 deed kinds only `declared_war` and `gift` record a beneficiary at creation (`embezzlement` gains them later through gifts). **Every crime kind records none.** | `deeds.KINDS` 103-153, every recorder | ✓ (record path) |
| A3.2 | `perjury`: the deed rightly does not make the accused a perjurer, but never names him the **beneficiary** of the false oath — the one soul who certainly gained. | `justice_engine.py` ~1486 | ✓ |
| A3.3 | `deeds.record` calls `learn()` only for actor/partner/turner; a beneficiary never gets KNOWS_DEED, so `react` never fires for him. For a gift that is wrong (the recipient knows he was given coin). For a murder's heir it is right (he may not know). The fix is per-kind, not blanket. `add_beneficiary`'s docstring still says "none is built yet" — stale. | `deeds.py` 425-458 | ✓ |
| A3.4 | `council_division.supporter_cast` counts only `skim_deeds_of` (steward embezzlement); `council_engine._supporters_of` counts all crime deeds. Two readers, two answers. | `council_division.py:664`, `council_engine.py:825` | |
| A3.5 | A doom wrongs nobody but the accused: no beneficiary resents it or hears of it (a dismissal does — `dismissal_stake`). | `justice_engine._settle`, `_bump_regard` 615 | |
| A3.6 | No crooked-judge check: `doom_at_sitting` never asks whether the judge is a beneficiary of the accused's deeds (the audit does ask it of the auditor). | `justice_engine.py` 1951 vs `finance_audit.py:415` | |
| A3.7 | There is no **instigator** — no role for the one who commissioned a deed (who paid the poisoner). `poison_plot` tracks poisoner and target only; plots-against-the-lord is design-only. | `deeds.py:59`, `drama_engine.py` 1267 | |
| A3.8 | The Span records `slander` and `brawl` deeds that are not in `deeds.KINDS` — invisible to law and council. | `span_pursuits.py` 1962-1988 | |
| A3.9 **[R]** | **The readers assume a beneficiary is a friend of the doer.** `oath_answer` makes every living, non-Honest beneficiary swear for the accused at p = 1.0, no roll ✓; `canvass_oath` puts them first in the pool ✓; `stake_of` is reported to test `beneficiary` before the wronged kin/spouse ties. Today that is true by construction (the only beneficiaries are war claimants and gift receivers). **The moment a murder's heir is a beneficiary, he swears for his father's killer** and is glad of him. Any retrofit must change the readers first (B4). | `justice_engine.py` 1249-1290, `deeds.stake_of` 1356 | ✓ (oath) |

### A4. Missing bridges (a thing that waits on the lord cannot reach a decision surface)

| # | What |
|---|---|
| A4.1 | The sitting's matter is inert text in the strip and in the Economy book; it cannot be tabled, decreed, deferred. Chair-raised county trouble (the opening hook) carries `matter_spec None` — nothing can carry. |
| A4.2 | No crime, deed or case can reach the council; the lord cannot press a reported deed except face to face with the doer (Accuse), cannot pardon before doom, cannot doom outside the Friday moot. |
| A4.3 | Only 4 of 22 motion kinds have a "queue for council" button (start_work, the officer ask, press_claim/independence, prisoner_fate); the Council window (N) has no proposal UI at all and shares no state with the sitting. |
| A4.4 | `_claim_found` is hard-coded to `cl.kind = 'succession'` ✓ — a fabricated claim the chancellor spent 90 days on never comes before the table. |
| A4.5 | Statecraft instruments (match, alliance, call, peace, ransom) cannot be put to the council. Ransom and peace are also missing from the parley's Matters drawer (`_SC_KINDS`). |
| A4.6 | **Petitions do not exist** in live play. The Span rolls them, renders them as dead bullets ("Waiting on you in the hall"), and forgets them. |
| A4.7 | The steward's elbow beat voices an ask (pay it / put it to the council / not now) but the chips were never built; the lord can only answer in words, and words change nothing. |
| A4.8 **[R]** | Legitimation stays a church petition (OPEN_ITEMS ~892, item 2). What OPEN_ITEMS wants from the council is the **succession clause**: "That <child> stand in the succession" — carried → the legitimised child ranks by age; lost → behind every trueborn sibling (the Beaufort clause); the displaced heir takes a grievance either way. Item 3: for an atheist house (no clergy) the council route is the only door. |
| A4.9 | Calendar deadlines are inert text (only appointments are clickable). Letters awaiting an answer have no badge or gloss card. |
| A4.10 | The player's three generated ambitions (`Character.goals`) are fed to his own prompts but **never shown** anywhere. |

### A5. Housekeeping found on the way (do with the phase that touches the file; no phase of their own)

- `HUDBar.renderWar` (~60 lines) is unreachable (comment at `HUDBar.ts:189`) ✓ — delete. Before deleting,
  confirm the server's war declaration enforces the council-hearing gate itself (B reported the dead
  panel as a bypass; it is unreachable, but the endpoint must not rely on the client).
- `/api/drama/act` and `BackendAPI.dramaAct` are orphaned since the action-surfaces epic — check scenario
  tests before removing.
- "Matters" names three unrelated things today: the parley drawer (personal drama verbs), the Council
  window's "Matters to set him to" (missions), and the sitting's matter. This epic owns the word: the
  drawer becomes **"Asks"**, the Council window's list **"Errands abroad"** (UI copy only).
- `HUDBar.checkMootMorning` dismissal is DOM-only — it comes back on reload.
- Free-text council motions carry `spec None` and change nothing. That is correct (prose never changes
  the world) — but the strip should say so ("a question for the table's opinion") so the player is not
  misled. The docket is the structured path.

**Out of scope, recorded:** geld refusal has no teeth; vassals cannot resist a crown geld; licence
requests never reach a player liege; the duchy charter / Empire bypass the council (a design question,
not a bug); loans cannot be withheld (OPEN_ITEMS already holds it — the docket's loan matter is where
Withhold will live when built).

---

## Part B — the design

### B1. A matter is a VIEW, not a new store (one-store law)

Every source already owns its state (CaseNode, Deed, `diplomacy_state` instruments, `finance_state`,
`dungeon_state`, the county blob). A parallel matters table would be the "two systems" the user has
ruled out. So `backend/db/matters.py` is a **docket over adapters**: each adapter reads its own store
and yields matters; each verb routes back to the owning system's existing door.

```
Matter = {
  id:        "case:<id>" | "deed:<id>" | "inst:<iid>" | "fiscal:<key>" | "trouble:<fort>" |
             "petition:<pid>" | "prisoner:<cid>" | "sanctuary:<cid>" | "claim:<title>" ...
  kind:      fixed key (catalogue below)          source: "justice" | "finance" | ...
  line:      noun phrase, the journal's own wording (never model-written)
  about:     [cid...]  (doer, petitioner, captive...)   title_id: whose realm
  raised_day, due_day (0 = none), cost_of_ignoring: one fixed sentence ("the steward dooms it")
  stakes:    [{cid, side: "for"|"against", why}]   — B3
  verbs:     the subset of B2 this matter allows, each with enabled + why_not
  motion:    {kind, args} | None — present iff it can be put to the council
}
```

Ids are **stable and derived** (from the source's own id), so tabling twice, deferring, or a reload
all land on the same matter. An adapter re-validates on every read: a matter resolved elsewhere simply
stops appearing; if it was on the agenda it drops off with a line ("The matter of X was settled
elsewhere").

**The only new persistent state** (small, keyed by matter id — never a big JSON blob written inside a
transaction that may roll back, see memory `kuzu-rollback-wedges-big-string`):
1. **The agenda [R]** — lives where the proposal lives today, **replacing** it in the same store:
   `finance_state["agenda"][title_id]` = ordered list of `{matter_id, kind, args, tabled_day}`, **no cap**
   (user, 10-17: a cap refuses the player for a reason he cannot see; a sitting hears items in his order
   while it sits and what it does not reach carries to the next, the strip saying so — a silent safety
   bound of 64 only guards the stored size). A
   legacy `finance_state["proposal"][title_id]` migrates into element 0 on first read and the key is
   then deleted (one store, never two). `/api/finance/proposal` stays as a facade that appends; the
   Economy, Military and Prisoners books keep working unchanged. Popping happens only when a decision
   **settles**; an undecided rise leaves it on the agenda (fixes A1.3, A1.4).
2. **Deferrals and petitions [R]** — a new `GameState.matters_state STRING DEFAULT ''` column (added in
   `schema.POST_BIRTH_MIGRATIONS` **and** the birth `CREATE`, written as `''` never NULL — Kuzu law 10):
   `{deferred: {matter_id: until_day}, petitions: [...], gloss_dismissed_day}`. Deferring never stops a
   source's own clock (a wergild still falls due); the docket shows the deadline beside the deferral.

**Cost [R].** The full `docket()` runs adapters that are not cheap (`war_engine.lawful_causes` builds a
world WarContext; `dungeon.view`; case and instrument scans). It runs **only** on `/api/matters` and
`/api/matters/act`. The pulse carries a cached summary `{count, due_soon, top_line}` keyed on
`(pid, day, hour, matters_epoch)`; `matters_epoch` is bumped by `matters.act`, `apply_decision`, the
diplomacy/justice/dungeon writers that create or close a matter source, and the day rollover. A stale
count for up to an hour is acceptable; a wrong count after the lord's own act is not (his act bumps it).

### B2. The verbs (one set, every surface)

| Verb | Meaning | Door |
|---|---|---|
| **Put to the council** | onto the agenda; the next sitting hears it | agenda |
| **Decree** | rule it yourself, now, by your word | the source's existing decide path (`finance_api.decide`, `statecraft_api answer`, `dungeon act`, ...) — same door the council's carry uses |
| **Not now** | defer to a day (default: next council day) | deferrals |
| **Hand it to <officer>** | the seat that owns the kind decides it, by the same keyed die the absent council uses today — and it is **applied for real** | the decide path, `by=officer` |
| **Hear it** (justice only) | the lord judges it: convene the hearing now if he is in his hall and the case is his court's, else it is set first on the next moot | `/api/moot/convene` |
| **Answer** (instruments/petitions) | the instrument's own choices, as the Letters window has them | `statecraft_api answer` |

A verb a matter cannot take is shown **disabled with its reason**, never hidden (the chip audit law:
every refusal is seen). Every verb the player uses lands in the Journal.

### B3. Stakes — proponents and opponents on every matter

`stakes` is computed, never stored: `deeds.stake_of` for deed-backed matters (wronged → wants it
pressed; beneficiary → wants it dropped), the instrument's parties for statecraft, the officer whose
ask it is for fiscal matters. Two consumers:
- **The docket card shows who wants what** ("Wulfstan's widow wants it pressed. His steward, who
  shared the takings, does not.") — known-gated: only stakes the lord could know (KNOWS_DEED, KNOWS_FACT,
  the dossier's earned knowledge). Unknown stakes are a count, not names ("someone at court gained").
- **The council division** reads stakes for **every** motion with a deed or a person behind it, through
  one reader that replaces both `supporter_cast` and `_supporters_of`'s private queries (A3.4): a seated
  councillor with a stake votes his stake unless his opinion of the lord clears the existing ≥ 60 bar.
  **[R]** Until B4's reader fixes land, the shared reader keeps `supporter_cast`'s present scope
  (embezzlement only) so nothing widens before the oath rail is safe; it widens in P2 after them.

### B4. The retrofit: who is glad of a crime (A3)

**First, the readers [R] (A3.9) — nothing in the table below lands before these.** A beneficiary is
someone who *gains*; he is not thereby the doer's friend. So:
1. `deeds.stake_of`: the wronged ties (spouse, kin, household of the **victim**) are tested **before**
   `beneficiary`; a soul with both takes the stronger by weight, as the war rules already say ("a soul
   with both stakes takes the stronger"). Open the function and confirm the present order first.
2. `justice_engine.oath_answer` / `canvass_oath`: a beneficiary swears without a roll **only if** he is
   not kin or spouse of the victim **and** his opinion of the accused is ≥ 0 **and** he knows the deed
   (KNOWS_DEED) — a man swears for a friend he knows is accused, not for a stranger whose crime made him
   rich. Otherwise he is an ordinary candidate with the ordinary roll.
3. `witness_choice`: the "glad never presses" rule applies only to a glad knower who is not also wronged.
A probe line per reader: an heir of a murdered man is a beneficiary AND never swears for the killer,
never warms to him, and may press.

Beneficiaries are recorded **at record time, by rule per kind, deterministic, bounded** (no world
scan; each rule names a small set), in one table `deeds.GLAD_RULES`, applied **inside `deeds.record()`
when the caller passes no `beneficiary_ids` [R]** — one choke point, so every recorder (`record_death`,
`crime_actions.attempt_murder`, `_record_attempt_crime`, `off_screen_engine`, `span_pursuits`, the
sneak path) gets it without being edited:

| Kind | Glad (beneficiary) | Learns it? |
|---|---|---|
| murder, poison, duel_slaying | the victim's **heir** if the doer is not the heir; any IS_RIVAL of the victim with opinion ≤ −40 | no — glad without knowing; learns when told like anyone |

  **[R] The heir must be captured before succession runs.** `deeds.record_death` is called post-commit
  (`death_engine.py` ~1095), after `resolve_succession` (~882) has moved the titles and deleted the
  `HEIR_TO` edges — the dead man no longer has an heir to look up. `death_engine.kill()` passes the
  heir it already resolved (the successor of the first title, else the eldest child — whatever
  `line_of_succession` gave) into `record_death(..., heir_id=)`. Untitled victims: eldest living child.
| theft, housebreak, embezzlement | the doer's spouse / household dependants who share the purse | no (the gift rail already makes knowing beneficiaries) |
| bribery | the briber's principal when the bribe was on another's behalf (e.g. a steward bribing for his lord); else none | yes |
| perjury | **the accused** the oath was sworn for (A3.2) | yes — he was there |
| adultery / fornication | partner is already a doer; none added | — |
| assault, trespass, child_wrong, bite | none (no gain) | — |
| gift | the receiver (exists) | **yes** — fix A3.3: the receiver learns the gift deed, so `react` fires |
| slander, brawl (Span) | catalogue them in `KINDS` (A3.8); slander: the slanderer's rival-of-target; brawl: none | — |

Then: a **doom wrongs its beneficiaries** (A3.5): living beneficiaries who know the deed take the
`dismissal_stake`-shaped resentment toward the judge, and hear of the doom; and the **crooked judge**
(A3.6): `doom_at_sitting` reads the same rule the audit uses — a judge who is a beneficiary, or owes
one (opinion ≥ 40 or kin), leans the doom light, and a beneficiary judge is a fact a later audit or
witness can find.

**Instigators are NOT built here** (A3.7). An instigator is culpable (pressable as accessory) and needs
the commissioning act that plots-against-the-lord designs. This epic leaves the seam: `GLAD_RULES`
takes a `role` column so `instigator` slots in later without touching readers.

**Back-fill:** a WORLD_REVISION doctor applies `GLAD_RULES` to existing crime deeds — **only deeds with an
open case or unpressed and less than a year old** (an old settled murder gains nothing by a new glad
edge, and a decade-old world holds tens of thousands of deeds). **[R]** It preloads `{cid: rivals}` and
`{cid: eldest living child}` in bulk queries before iterating, never one query per deed. A past murder's
heir is not recoverable after succession — the doctor uses the eldest living child and says so in its
log line. Next revision number = current + 1 (read `WORLD_REVISION` at build time; 10 is `household-roles`).

### B5. The matter catalogue (sources → matters), v1

| Source | Matter kinds | Motion? | Notes |
|---|---|---|---|
| finance (`finance_matters`) | the 12 acute keys — **[R]** a new `all_acute_matters()` returns every active one in priority order (`acute_matter` stays = the first one not deferred, for the dawn seed); ids qualified `fiscal:<title>:loan_due:<loan_key>`, `…:banditry:<county>`, `…:stalled_work:<county>` | yes, existing specs | `_claim_found` widened to every pressable claim kind (A4.4); `raise_toll` removed from `MOTION_KINDS` until tolls exist (A1.2) |
| finance (standing) | loan due/missed, geld pending, stalled work (with its abandon day) | yes | stalled work gets the courier warning (A2.9) |
| county trouble | the opening hook issue | **new** fixed kinds per hook (feud → `reconcile` / `dismiss_officer`; exposed → none, talk only) | no prompt-invented motions |
| justice | hall case to hear; caught-in-the-act grievance (lapse day = minted + 30, A2.4); reported deed unpressed (**no lapse — today's behaviour kept**; it leaves the docket after 90 days as "old news", still pressable by Accuse); wergild owed / owed to you (with due day); sanctuary seeker; by-face case (with put-offs left); sentenced in your gaol | new kinds: `press_case`, `pardon_case`, `release_sentence` | `pardon_case` is a decree-only verb before doom (A4.2) — council may advise; a pardon wrongs the victim's side by `stake_of`. **[R]** Sanctuary: word when it **starts**; its verbs are `pardon_case` (a case stands) or "Let the forty days run" |
| drama **[R]** | a feud thread aimed at the lord (A2.8) — known only once a beat has touched him or someone told him | new kind `settle_feud {thread_id}` — "Command the peace": resolves the thread (`outcome='lord_peace'`), cancels unstaged beats; the feuder's regard moves by `stake_of` | |
| statecraft | every pending instrument (match, alliance, call, peace, ransom, summons) | yes — new kind `answer_instrument {iid, choice}` | expiry made uniform: match 90d, alliance 90d (A2.3), call 45d, ransom none (the captor holds); **every lapse sends word** (A2.1-2.3); **[R]** the expiry checks move **above** the month-cursor guard so they run daily; a war's end voids its peace offers (A1.5) |
| dungeon | each prisoner without a fate | `prisoner_fate` (exists) | |
| military | lawful cause awaiting hearing; relief asked of you (later) | `press_claim` / `press_independence` (exist) | |
| petitions | B6 | per petition kind | |
| succession **[R]** | the succession clause of a **legitimised** child (A4.8) — raised when the church legitimises one, or from the child's dossier; for an atheist house, legitimation itself | new kind `succession_clause {cid, clause: 'full'\|'beaufort'}` → `order_heirs` ranks by age, or behind every trueborn sibling; the displaced heir and his mother take a grievance either way | never a standing matter for every bastard — only once legitimised or asked for |

Each new motion kind gets **five** parts **[R]**: a `proposal_line` and a `table_facts` entry (both feed
the councillors' vote prompt — **prompt text, Opus writes them**), a `motionText` case (fixing A1.7 for
the old ones too), an `apply_decision` branch, a `MOTION_SEAT` entry (replacing the binary
`MARSHAL_KINDS`, so overruling the table costs the regard of the seat the matter belongs to —
chancellor for diplomacy and justice, marshal for war, steward for money, chaplain for the succession
clause), and a probe line. **No kind enters `MOTION_KINDS` without all of them** (the `raise_toll` lesson).

### B6. Petitions (the one new source)

A petition is a soul asking the lord for something: the Span's `petition` / `seek_advancement` rolls
(today thrown away), and in live play an idle-engine **`petition`** intent for household and tenants
with a standing need (debt, a marriage, a post, redress against a named wrong — a fixed ask table, the
model voices it). **[R]** `span_pursuits._queue_petition` writes into `matters_state.petitions` instead of
the active span's dict (which the next span overwrites), as structured `{id, kind, actor_cid, target_cid,
amount_d, asked_day}` — the line is rendered from an authored table. `span_tables.py` is Opus-owned (its
own header says so): **Opus writes the petition kinds' lines into it before P6 is briefed.** Stored keyed `petition:<cid>:<day>`, cap 8 open, each with an
expiry (30 days) after which the petitioner's regard falls a little and he hears nothing. Answer:
Grant / Refuse / Put to the council / Not now. The petitioner **comes to the lord** (approach via the
word door, as the steward's elbow does) — that is where the parley chips live (B7).

New idle intent = an `INTENTS` entry (memory: `INTENTS` silently demotes any unlisted intent to brood),
the prompt text for the ask = **Opus**.

### B7. Where the lord meets matters (surfaces)

1. **The docket** — its own folio window, **"Before You"** (both pages are needed — see B7a), opened
   from the gloss card, from a "Before you" chip at the head of the Council window (N) (A4.3: N finally
   leads to council business), from a calendar deadline, and by its own key (pick a free one at build
   time; the HUD Council tab carries the due-soon count). Its pages are laid out in B7a.
2. **The gloss** — ONE aggregated card, key `matters`, "Three matters wait on you — the soonest falls
   due Thursday", action "Open the docket". Never one card per matter (the gloss has no cap and no
   scroll — A5). Re-pushed from the pulse, so it survives reload; dismissal stored per day server-side.
3. **The sitting** — the matter line becomes a **matter card** with chips (Put the motion / Decree /
   Not now); the "Put the proposal" chip becomes "From the agenda…" listing the tabled matters; after a
   decision the next agenda item is offered. **[R]** `/api/council/convene` reads the **live agenda first**
   and only falls back to the dawn-baked matter (A1.9); `/api/council/chair_motion` takes the next
   unheard agenda item before re-reading the baked line.
   **Absent council (A1.1, A1.10) [R]:** settles **only** motions carrying `from_agenda: true` (the lord
   tabled them — tabling is consent; "a council advises, it does not govern", `main.py` ~17146 and
   `plans/the-span.md`); dawn-seeded acute matters stay on the docket with an advisory minute ("The
   table would not decide it without you; it leaned for"). The same rule on **both** doors: the
   never-came path (`sit_without_lord`) and the walked-out path (`_rise_the_sitting(lord_present=False)`).
   Its verdict is the **majority of the votes it reports**, each vote cast through the stakes reader
   (B3) and the keyed die per councillor — never an independent 60 % roll. Applying runs on the tick
   thread inside its own short write, post-commit of the sitting's close, guarded and printing on
   failure (a failed apply leaves the item on the agenda with "the table's decision could not be
   carried out").
4. **Parley** — a matter whose `about` includes the interlocutor offers its verbs as a tagged chip group
   (the Accuse pattern, `pushTaggedChips`): the steward's elbow (A4.7: Pay it / Put it to the council /
   Not now), a petitioner, the wergild kin, a captor or envoy (ransom/peace, A4.5). Accuse folds in as
   the `deed:` matter's "Accuse" verb — same endpoint, no behaviour change.
5. **Calendar** — a deadline row links to its matter (opens the docket at it).
6. **HUD** — the Council tab carries a small count of open matters with a due date inside 7 days.

### B7a. The information design (user, 10-17: "as good as the parley window and the world wizard ...
the player isn't overwhelmed but has all the information available to make informed decisions")

The bar is the world wizard's book (gilt frame, small-caps kicker over the lozenge rule, chapter heading
with a drop-capped italic lede, labelled rows, roman-numeral stepper) and the parley folio. The docket is
a **folio window** (`folioWindow.ts` — the Letters/Rulers/Council/Prisoners skeleton and its book law:
it shows, the lord may act, it never prompts; an irreversible act is a two-step armed chip with its
answer written inline). The rule that keeps it from overwhelming: **one line per matter on the left,
everything about the chosen matter on the right — progressive disclosure, never a wall.**

**Left page — "Before you".**
- A one-sentence head, the steward's summary in fixed narration: "Five matters wait on you; two fall
  due before Sunday." Under it, the aims fold (P7) closed by default.
- **Banded by WHEN, not by system**, because "what must I do first" is the player's real question:
  *This week* · *Before the month is out* · *In good time* · *Set aside* (deferred; collapsed, a count).
  Within a band, soonest first.
- **Each row is one line:** a source glyph (seal = a letter/instrument, scales = justice, coin =
  treasury, sword = war, keys = a prisoner, scroll = a petition, crown = the succession), the matter's
  line, and right-aligned the due chip ("Thursday", "9 days", or nothing). Two tiny markers only: a gilt
  lozenge if it is **on the agenda** (with its number), and a face pip when one soul is the matter. A
  matter that falls due in ≤ 2 days has its due chip in the warning tone — the ONLY colour accent.
- A thin filter ribbon (All · Treasury · Justice · The realm · The household, each with a count),
  remembered per viewer; never hides a *This week* matter (those stay, dimmed, so nothing urgent can
  be filtered out of sight).
- **The agenda** is the second leaf of the left page (tab: "Before you" | "The agenda"): numbered,
  reorderable (up/down chips, not drag-only — keyboard and touch), with the next sitting's day and the
  sentence "The table hears these in order while it sits; what it does not reach waits for the next."

**Right page — the chosen matter, in full** (in this order, each block present only when it has
something to say):
1. Kicker (the source: "The Treasury", "Your court", "A letter from Leofric of Dunmoor") over the
   lozenge rule; the heading = the matter's line in the chapter style; raised and due dates beneath.
2. **The matter** — a drop-capped italic lede: what it is, in the source's own facts (the sum, the
   county, the charge and who brought it, the terms of the offer). Numbers stay words where the game's
   law says so (war score as a bar, regard as bands).
3. **Who stands where** — the stakes as faces in two short columns, *For* and *Against*, each with its
   reason in a few words ("her husband was the one slain"; "shared the takings"). Known-gated: what the
   lord could not know is a single line ("Someone at court gains by it.") — the information is
   *available*, never invented.
4. **If you let it lie** — the cost of ignoring, in italic, with its date.
5. **What you may do** — the verbs as chips, the primary one gilt: *Decree…* (opens its choices inline,
   e.g. the prisoner's fates, the instrument's answers), *Put to the council* (or "On the agenda, third
   — Wednesday's sitting"), *Hand it to <face> the Chancellor*, *Not now* (until the next council day;
   a small date choice). A verb that cannot be taken is shown disabled **with its reason inline**, never
   hidden. Irreversible decrees are two-step armed chips.
6. **What the council thinks** — once the matter has been to a sitting: the last division's tally as a
   bar and the chair's counsel line.
7. A foot link to the source's own book ("Open in the Letters window", "the Moot Roll", "the Economy
   book") for the full record.

**Elsewhere** — the gloss card is one line and one action ("Three matters wait on you — the soonest
falls due Thursday · Open the docket"); the sitting's strip shows the CURRENT matter as a compact card
of the same anatomy (heading, one-line lede, stakes as face pips, chips) with "From the agenda…" beside
it; parley chips are the matter's verbs as a tagged group, nothing more. The same glyphs, bands and
due-chip language everywhere, so a matter looks like the same object wherever the lord meets it.

**Proved by look-bench shots** (own ports) of: an empty docket, a busy one (≥ 12 matters across every
band), each matter kind's right page, the agenda leaf, the gloss card, the sitting's matter card, and
the parley chip group — Read and judged by Opus, then shown to the user beside a wizard page for
comparison before W2 is called done.

**The aims card** (A4.10) is the docket's sibling, not part of v1's build: phase 7 shows the player's
three `goals` in the dossier and as a fold on the docket ("What you want"). Tying matters to aims is a
later epic.

---

## Part C — phases, owners, gates

Every brief carries: the player's-eye line; "do not run npm/npx/tsc/any install/any *_probe.py"
(Gemini) or "run only your own probe(s), never run_probes --all" (Sonnet/Opus); "open the definition
before calling a function or writing a column" (memory `argon-builders-guess-the-schema`); guards must
print; the `already_attempted` field for any investigation. Probes are written per phase; the full
suite runs once, by me, before the merge.

| Phase | What | Owner | Probe |
|---|---|---|---|
| **P0 Reconnect** (backend, parallel by file; **[R]** only items that need no agenda) | A1.2 drop `raise_toll`; A1.5 void peace on war end; A1.6 fill `sentenced`; A1.8 `all_acute_matters` + qualified keys; A2.1-2.3 uniform expiry moved above the month cursor + lapse word; A2.6 sanctuary word at start; A2.9 stalled-work courier; A4.4 widen `_claim_found`; A3.8 catalogue span kinds; A5 confirm the server enforces the war-hearing gate, then delete `renderWar` | Flash for one-file edits with exact lines (A1.2, A3.8, A1.6, A2.6); Sonnet for A1.8, A2.x, A1.5 | `matters_reconnect_probe` |
| **P1 The docket** (backend) | `matters.py` adapters + derived ids + verbs; the agenda in `finance_state` replacing `proposal` (migration + facade); `GameState.matters_state` column; `/api/matters`, `/api/matters/act`; the pulse summary cache + `matters_epoch` | Sonnet (Opus reviews the Kuzu reads and the schema column) | `matters_probe` |
| **P2 SUPPORTS retrofit** | **readers first** (stake_of order, oath rail gate, witness_choice), then `GLAD_RULES` in `deeds.record`, the heir captured in `death_engine.kill`, gift learns, perjury beneficiary, the one stakes reader for council (widened only now), doom wrongs beneficiaries, crooked judge, the bounded back-fill doctor | **Opus** for `deeds.py` / `justice_engine.py` / `death_engine.py` queries; Sonnet for the doctor and council reader | `supports_retrofit_probe` (the heir never swears for the killer); re-run the `justice` / `council` / `death` probes it touches |
| **P3 Council** (needs P1) | absent council truth on both doors, verdict from votes (A1.1, A1.10); convene / chair_motion read the live agenda (A1.9); undecided returns to agenda (A1.3); matter card + agenda in the strip; new motion kinds (`press_case`, `pardon_case`, `release_sentence`, `answer_instrument`, `settle_feud`, `succession_clause`, hook kinds) each with all five parts; `MOTION_SEAT` | backend Sonnet; **`proposal_line` / `table_facts` text and the UI: Opus** | `council_matters_probe` + a scenario on `scenario_harness` (an absent sitting carries a **tabled** work → the work starts; an untabled acute matter → nothing spent) |
| **P4 Docket UI** | Council window leaf, gloss card, HUD count, calendar links, naming cleanup (A5) | **Opus** | look-bench shots of the docket + gloss, shown to the user before merge |
| **P5 Parley chips** | tagged matter chips (elbow, wergild kin, captor/envoy, Accuse folded in); the NPC's carried note after a chip | backend Sonnet; **carry-note text Opus** | `parley_matters_probe` (fake model) + live-LLM smoke |
| **P6 New sources** | justice matters (sanctuary, by-face, grievance lapse, wergild seek), feud threads, petitions (Span + live intent), the succession clause | Sonnet; **petition prompt + `span_tables` lines Opus, written before the brief** | `petitions_probe` |
| **P7 Aims fold** | goals in dossier + docket fold | **Opus** | look-bench |

Waves: **W1 = P0 ∥ P1, then P2** (backend only, mergeable alone — the world becomes honest and the
docket exists behind the API; P0 and P1 own disjoint files and run in parallel, P2 after because its
council reader joins P1's stakes); **W2 = P3 + P4** (the player sees it); **W3 = P5 + P6 + P7**.

Argon reviews this plan (gate one) and each wave's diff (gate two). The user hand-tests per wave.

---

## Part D — the player's eye (what they will try)

- **Table it twice / from two places** — same derived id → the agenda refuses the duplicate with a line.
- **Table it, then decree it from the docket before the sitting** — decree settles it; the agenda entry
  drops at the sitting with "already settled by your word".
- **Defer forever** — allowed; the source's own clock still runs, the card shows "falls due …" and what
  ignoring costs. Never a silent lapse: every lapse now sends word (A2).
- **Walk out of the sitting mid-motion** — the motion returns to the agenda (A1.3), the sitting rises by
  the existing `council_rise_check`.
- **A matter about himself** — a case against the lord cannot be tabled, decreed or pardoned by him; its
  verbs show disabled with "This is a charge against you — the shire hears it." He can still canvass
  oath-helpers (existing `ask_oath`).
- **Hand it to an officer who has a stake** — allowed (the lord may not know); the stake bends the
  officer's die exactly as the crooked auditor does. The docket shows the stake only if known.
- **No council seated / the seat empty** — "Put to the council" disabled with "No council sits — appoint
  one in the Council window"; "Hand it to …" disabled for an empty seat.
- **Two matters on the same soul** (a prisoner who is also accused) — two cards; resolving one re-validates
  the other.
- **Reload** — agenda, deferrals, petitions and the gloss card all come back from the server.
- **The Span** — matters that fall due during a span are decided by the delegation rule (the owning
  officer) and listed in the Chronicle, never silently lapsed.

## Part E — decisions for the user (my recommendation first)

1. **"Doom it yourself"** → **Hear it**: convene the hearing now if he is in his hall (the court stays a
   scene, the dice stay the server's), else first on the next moot. No summary doom outside a hearing.
2. **The absent council** → **applies what the lord tabled, defers the rest honestly** — on both the
   never-came and the walked-out doors, verdict from the votes. (Alternative: apply everything — the
   chair spends money and hangs prisoners without him; Argon and the Span plan both argue against.)
3. **Agenda size** → **DECIDED (user, 10-17): no cap.** Ordered by the lord; what a sitting does not
   reach carries over.
4. **Instigators** → **not in this epic**; beneficiaries by rule now (with the readers fixed first, so an
   heir is glad of a death without ever siding with the killer), instigator with the plots epic.
4b. **Reported deeds** → keep today's "never lapses" (they leave the docket after 90 days as old news,
   still pressable face to face). A caught-in-the-act grievance keeps its 30-day lapse, now shown.
5. **The docket's home** → **the Council window (N)** plus one gloss card; no new book.
6. **Expiries** → match and alliance offers 90 days, calls 45, ransom never (the captor holds) — and
   **every lapse sends word**.
7. **Petitions in live play** (B6) → **yes, in W3**; if the user would rather keep W3 small, the Span's
   petitions alone become matters and the live intent waits.
