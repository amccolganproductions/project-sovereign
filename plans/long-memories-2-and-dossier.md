# Long Memories 2.0 and the dossier

Drafted 2026-09-05 from two Gemini investigations (long-memory pipeline and its
readers; dossier payload, renderer and masking) plus the edge-memory engine as it
stands after Edge Memories 2.0.

## What is wrong, measured

- **The long memory is a form.** The whole-soul call asks for three named
  fields (`their_deed`, `outcome`, `verdict`) and `compose_memory_beats` joins
  them with a space (`llm_util.py:42-80`). Every soul's every memory is deed,
  cost, verdict, in that order, at that length. The beats were introduced
  because the field NAME primes the model: a field called `summary` gave 25.8%
  spectator openings, `their_deed` gave 0/24. That lesson stands; the fixed
  order and the three-sentence cap are what the player now reads as a pattern.
- **Nothing on the page shows a soul's own memories.** The dossier's
  `memories` query is anchored on the player holding a memory ABOUT the
  subject (`player_api.py:3124-3130`), so the player's own card lists nothing
  and no card lists a soul's `long_term` rows.
- **The dossier has grown by accretion.** Twenty sections in one column, the
  memories collapsed at the bottom; `physique` is sent and dropped by the
  client; `personality` and `badges.met` are received and never rendered; the
  player's own card labels his inner life "What they have told you of
  themselves".

## Design

### 1. The memory itself: two fields, one telling

Each long memory becomes **two texts from the same call**, as the edge memories
already are:

- `the_deed` — ONE sentence, the thing done, first person. Stored in
  `subjective_summary`. This is what every prompt reads: dialogue feeds up to 30
  memories per soul (`main.py:4633`), the idle brain truncates at 120/200
  characters (`idle_engine.py:1076,1354`), council reads six, the pair engine
  reads them as fixed events. Thirty five-sentence memories would be ~3,600
  words in the dialogue prompt; the one-liner stays.
- `perspective` — FIVE sentences in the rememberer's first person, as they would
  tell it to themselves on a sleepless night. Stored in `narrative` (the column
  Edge Memories added; `ensure_memory_node_narrative_column`). Read by the
  dossier and the intro slide.

The field names are deliberate: `the_deed` keeps the prime that killed the
spectator openings (and drops the `their_` that pulls toward third person);
`perspective` is the edge engine's own field (`edge_memory_engine.py:560`).
Not `telling`: it is already a `MEMORY_OUTCOMES` key and primes storytelling.
`summary` is not used anywhere.

### 2. The prompt: what carries over from the edge engine

Everything below is prompt text (Claude's), replacing `MEMORY_PARTICULARS`'
three-beat structure. The dealt-slot law is kept; the fixed order goes.

- **A year, a place, a thing done, and what followed** — the same anchor the
  edge prompt uses, stated as what a history is MADE of, not as an order to
  write in.
- **Birth year on the profile** (landed today for the pair cards after three
  of three miscounts): the profile gains `born`, and `age_at` remains the
  field the date is derived from.
- **The dealt particular.** Each memory is dealt one `eye` slot from a new
  `MEMORY_EYES` dict (~14 noun phrases in the `_OBSERVABLES` shape: what the
  hands were doing, what was on the table, what the weather did, what was
  said afterward and by whom, what was owed…). The telling turns on it. Slot
  KINDS, never lines — the memory-prose law (`gen_style.py:325-330`).
- **No dealt opening.** A `MEMORY_OPENINGS` slot was drafted and cut in
  review: "on the weather" is the spectator opening `gen_style.py:170-176`
  measured, "on the other person's words" contradicts the no-other-party rule
  (`whole_soul.py:126`), and five dealt slots per memory is a form of its own.
  The pattern is broken by the eye slot and by letting the five sentences
  fall in whatever order the scene wants.
- **Keep**: `turns_on` (MEMORY_OBJECTS), `place`, `when`, the secret's deed
  memory, `age_at_since`, the positive phrasing, no examples, no bans
  (`gen_style.py:170-180`, commit 8c82198).
- **Drop**: `outcome_kind` and `verdict_stance` as separate dealt slots — they
  ARE the template. Their content survives as one line: "say what it cost or
  changed, and what you make of it now, in plain speech, somewhere in the
  telling, not at its end."
- **Count**: `SELF_MEMORIES` stays 2 at the forge (the call is at 42% of its
  slot; +~400 tokens is safe per the investigation, `population_engine.py:2335`).
  Raising it to 3 is a one-constant change to try after the prose is right.

### 3. The dossier: what the player sees

**Own card.** A new section **"What you remember"** — the player's own
`long_term` rows (narrative when present, else the deed) and his `journal`
rows from play, one dated list, newest first, prose paragraphs, not collapsed.
The inner-life rows get the heading **"What you know of yourself"**. Secret
faith joins the faith line as "…and in secret, X": a `secret_religion`
field, queried ONLY when `cid == pid`, `null` for everyone else (masking is
server-side, `CharacterCard.ts:66-68`). The own-card memory query filters
`memory_type IN ['long_term', 'journal']`: `plan`, `short_term` and
`edge_history` rows also hang off the player and must not list.

**Another soul's card.** Their own long memories are the inside of a person
and stay off the page; there is no mechanism today by which the player learns
one (`player_api.py:461`, `drama_engine.py:4046` mint the PLAYER's journal
rows). There is no door yet: memory-on-close writes rows for NPCs only
(`main.py:7920-8050`), never a player row about what was told. A later pass
can mint a player `journal` row (or a `KNOWS_FACT` key `memory:<id>`) when an
NPC recounts one; not this epic.

Add to another soul's card, all already public or already gated:

- `temp_traits` (Drunk, Wounded, Grieving) as a "Bearing" chip row,
  resolved through `temp_traits_engine.get_active_temp_traits` (the column is
  a JSON string with expiries, not a list). Gate on `seen_now or (close and
  tier >= 1)`, never `show_person`: `is_public_figure` would let the player
  watch a foreign ruler get drunk a hundred miles off. Own card: always.
- `physique` prose (sent, dropped) under Appearance.
- Who they serve (`council_of` / liege) as a standing chip.

Never: outlook, piety, sexuality, raw opinion numbers, the player's own
feelings (`player_api.py:3050-3052`), reactions/unravellings/identity
question, voice profile.

**Tidy-up.** Two columns like the intro slide: plate left (portrait, standing
chips, vital grid); page right (regard, appearance + attire +
bearing, what you remember, kin, possessions, ledger of facts/claims/
disclosures collapsed, whereabouts). Remove `personality` and `badges.met`
from the type. Keep: server-side masking only (`CharacterCard.ts:66-68`);
attraction row for kin stays in the dossier (`relationship_text.py:424-427`);
words not numbers for body (`7e40146`); `--vh`/`--vw` not viewport units;
`uiScale` the only lever.

## Phases and who does them

| # | Work | Files | Tier |
|---|------|-------|------|
| 0 | Adversarial review of this plan | — | Gemini |
| 1 | Prompt text: `MEMORY_PARTICULARS` rewrite, `MEMORY_EYES`, the schema block in `whole_soul.py`, the same text in `memory_gen.memory_system_prompt` | `gen_style.py`, `whole_soul.py`, `memory_gen.py` (prompt half — phase 2 owns the writer half; run 1 before 2, never concurrently) | Claude |
| 2 | Plumbing: `compose_memory_beats` takes `the_deed`+`perspective` (old triple still accepted for saved worlds); `clean_memory_shapes` keeps `narrative`, falling back to `summary`; `_write_memory_node` stores `narrative` and `write_parsed` calls `ensure_memory_node_narrative_column`; `build_memory_payload` deals `eye` and `born`; `_memories_naming` searches `narrative` too but hands the prompt the one-line summary; `memory_hygiene.daily_prune` protects `long_term` rows dated before `START_DATE` (by DATE, not importance — importance also ranks the dialogue's top 30); `memory_quality_check` audits the perspective; `memory_shape_probe` updated | `llm_util.py`, `memory_gen.py` (writer half), `edge_memory_engine.py`, `memory_hygiene.py`, `memory_quality_check.py`, probes | Opus |
| 3 | Dossier payload: `own_memories` query (own card, typed filter), `bearing` (active temp traits, gated), `secret_religion` (own only), `physique` kept; `personality`/`badges.met` dropped | `player_api.py` (Kuzu queries — Claude writes them, Opus wires), imports `temp_traits_engine` | Claude + Opus |
| 4 | Dossier renderer: two-column layout, new sections, own-card headings, `BackendAPI.ts` type | `CharacterCard.ts`, `BackendAPI.ts`, `theme.css` (`.char-card` lives there, not `menu.css`) | Opus |
| 5 | Intro slide already renders `narrative` (`IntroSlideshow.ts:584`); only the heading changes to "What you remember" on the player's own slide | `IntroSlideshow.ts` | Gemini (single file, stop rule) |
| 6 | Gate: typecheck; `run_probes.py --all`; forge a world; user live-tests | — | Claude + user |

## Review record

Gemini's adversarial pass (2026-09-05) verified five draft claims false and
the plan above carries its corrections: `BOND_STANDING.how_we_stand` is not
written by anything since the clean cut of 09-03 and its third sentence is
an unconfided thought (dropped); the edge engine's field is `perspective`,
not `telling`; memory-on-close mints no player row; `.char-card` is styled
in `theme.css`; the intro slide already renders `narrative`. One decision
was changed in the folding: prune protection is by date, not importance 9.

## Stop rules for every dispatch

- No npm/npx/tsc/pytest/probes inside a dispatch.
- Prompt text and Kuzu queries are not delegated.
- `compose_memory_beats` must still accept the old triple: saved worlds hold
  memories in that shape and the lazy `write_memories_for` path may meet a
  model that answers in it.
- `subjective_summary` stays ONE sentence: every prompt reader depends on it.
- No client-side unlocking; nulls arrive redacted from the server.
