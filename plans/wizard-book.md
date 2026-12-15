# Wizard book — the real wizard in C's clothes, plus who the children are by, plus the lover's child

User, 2026-09-29: "I really love C" (mockup C, "The Book": two-page spread, 11 short pages, no inner
scroll, live genogram on the Kin page). Changes asked:
1. **Who each child is by** (a faith with further wives and concubines: the child names a mother).
2. **A bastard child with whoever the forge rolls as the lord's lover.** A choice in Forge Your Own; in the
   Large Family and Full Hearth presets a ~10% chance. If it happens it is an extra secret held by both
   parents, or public knowledge: 50/50.
3. **Soul page:** use mockup A's opposed-pair capsules (Chaste | Lustful, gold check on the pick), not C's
   wrapped pills. Mockup A's capsule style also for the Marks of Birth rows.
4. **The right-hand page's text must be tidied like the left** (labels, "each may be 5-34" notes, the
   brother/sister/child rows, footnote): one label size, one note size, aligned baselines, one row rhythm.
Dropped by the user: presets picking more spouses/concubines (the player picks them on the Ruler step).

Reference designs (job tmp, also in the private gallery artifact): mockup C `mockups/C-book/index.html`
(118 KB, self-contained, has the ported kin rules and the genogram); mockup A `mockups/A-charter/index.html`
(capsule style). `design_language.md` holds the folio tokens and the hazards list.

## Payload additions (all optional; null / absent = fate, as today)
`params.player.family_custom`:
- `child_parents: (null | "spouse" | "wife:K" | "concubine:K" | "lover")[]`, one per child.
  `wife:K` = the K-th FURTHER wife (1-based), `concubine:K` = the K-th concubine (1-based). A female lord
  may only name `"spouse"` (her husband) or `"lover"` or null. At most ONE child is `"lover"`.
- `lover_child_known: null | "public" | "secret"` (null = 50/50 by fate). Meaningful only when a child is `"lover"`.
No top-level flag for presets: Large Family and Full Hearth (`large_family`, `both_parents_alive`) roll the
lover's child on the backend at 10%; every other preset does not.

## The rules (extend the kin-age law; ONE law, two mirrors: `backend/db/kin_ages.py`, `game/src/ui/menu/kinAges.ts`)
Existing R1-R7 stay. Add:
- **R8 (a child's mother).** A chosen child age C by a named woman W: if W's age A is known (spouse:
  `spouse.age ?? P`, wife: `household.wife_ages[K-1]`, concubine: `household.concubine_ages[K-1]`), then
  `A-45 <= C <= A-16`. If A is Random, no window applies, but the chosen ages of ALL her children must span
  at most 29 years, and the forge fits her age to them (below).
- **R9 (one womb).** Children who share an age share a mother: they may not name different women; a null joins
  the named one.
- **R10 (the lover's child).** Its age is not chosen (fate, in the lover's window): `child_ages[i]` for a
  `"lover"` child must be null. Its parent is rolled by the forge, so no window can be shown.
- **R5 keeps for FATE children** (the pool is the spouse and further wives — concubines never take a fate
  child). A named parent replaces the R5 check for that child.
- A named woman must exist: `spouse` needs a married lord; `wife:K` needs `K <= extra_wives` and
  `concubine:K` needs `K <= concubines`, AFTER the faith's clamp (`wives_max`, `concubine_cap`). Validate against
  the cleaned counts, as the kin-age check already does.
- A female lord's named husband: the child's age is not gated by his age (D5 stands: he is named the father
  only if he was 16 at the birth, else the child is his mother's alone).

## Backend
**B1 — a named mother** (`backend/db/population_engine.py` `generate_family`, `world_params.py`, `kin_ages.py`):
- A chosen child's `gen_coparent_id` is the named woman. Twins/triplets share it (R9). Fate children keep
  `_pick_coparent` exactly.
- Concubines are minted AFTER the children today, so a child cannot name one. Only when a chosen child names a
  concubine (custom preset only) mint the concubines FIRST; in every other family the order and every roll stay
  as they are (`GOLDEN_D9` in `kin_ages_probe.py` must not move).
- A named woman whose age is Random is fitted to her children: her age = clamp(rolled, max(C)+16, min(C)+45);
  the roll is still drawn so later rolls stay put.
- **birth_status.** Worldgen hardcodes `birth_status='legitimate'` for every child (`population_engine.py`
  ~:942). A child whose co-parent is a CONCUBINE is `'concubine_born'` (the value live play already uses,
  `lifecycle_engine.py` ~:1073); the lover's child is `'bastard'` (new value). Carry it on the child
  (`gen_birth_status`) and write it where the hardcode is.
- `'bastard'` behaves EXACTLY like `'concubine_born'` wherever the code branches on the latter
  (`death_engine.order_heirs`/`_kids_of`, `religion_mechanics` legitimize petition ~:20, :77, :664, :675;
  grep `concubine_born` for the full set). A legitimized bastard becomes `'legitimized'` as now.

**B2 — the lover's child** (NEW `backend/db/lover_child.py`; hook in `population_engine.py` between
`assign_player_bonds` (~:5451) and `assign_secret_partners` (~:5499)):
- Triggers: (a) custom with a `"lover"` child; (b) preset in {`large_family`, `both_parents_alive`}:
  `random.Random(f"lover_child:{player.id}").random() < 0.10`. Its OWN seeded rng — nothing shared with
  `generate_family`, so no other roll moves and `GOLDEN_D9` holds.
- The lover: the player's first rolled lover from `realm.player_bonds`. None rolled + (a): pick the best-ranked
  eligible soul by the same rank function and make the bond; if nobody is eligible, drop the child and log it.
  None rolled + (b): no child.
- Eligible pair: one of the two is a woman in her window (`age-45 <= C <= age-16`), the other a man at least 16
  years older than the child; the lord >= 17; a same-sex pair has no child. (A female lord bears it; a male
  lord's lover bears it.)
- The child: gender and age drawn from its own rng, age inside the mother's window and no older than the lord
  minus 16; dob through the same spacing rule as other births of that womb. Added to the realm as
  `relation='Child', relative_to=player`, `gen_coparent_id=lover.id`, `gen_birth_status='bastard'`. It is named by the
  same naming pass the other family souls go through (the pass has already run: name it the same way, do not
  invent a second name source).
- Known: `mode` = `"public"` | `"secret"` | null → `rng.random() < 0.5` picks secret. **Public**: nothing else.
  The child is on both parents' trees like any child, marked bastard; the court knows it.
  **Secret**: both parents get the hidden-trait token `"Secret Child"` and a `secret_child` dict
  `{other_id, other_name, child_id, child_name, child_gender, child_age}` on each. `"Secret Child"` is NOT in
  any dealt catalogue (`traits.json` hidden lists) and NOT in the wizard's Secrets drawer; only its dossier
  description is added (orchestrator writes it).
- The secret's words: an ADDITIONAL entry in each parent's secret LIST (`db/secret_store.py`): `kind='Secret Child'`,
  `with=<other parent id>`, text written by the model in ONE small dedicated call per parent after enrichment,
  told the other parent's name, the child's name, sex and age. The prompt text is the orchestrator's; the
  builder wires the call and the fallback. In a no-model run (probes, `SOVEREIGN_NO_LLM`) the entry text is a plain
  factual sentence built from the names (data, not voice).
- `secret_partner` is NOT reused (it is single-valued and the two-way pass drops a soul's second trait when he
  already has one — that would erase a lord's own chosen `Incestuous`).
- **IN ADDITION, NEVER INSTEAD (user, 2026-09-29, said twice).** The child's secret is an EXTRA secret for both
  parents on top of whatever the wizard chose or the server rolled. It must never replace, displace, drop or
  reorder an existing hidden trait, `secret_partner`, dealt secret text or the enrichment's own secret; the lord
  who picked `Incestuous` still has it, with its partner and its prose, AND the child secret. It does not count
  against the wizard's hidden-trait pick limit, does not use up the lover's or the lord's "one two-way secret"
  slot, and is appended to the secret list AFTER the enrichment has written that soul's own secret (the write at
  ~:2897 assigns the list, so append after it, never before). Pin it in the probe: a lord with `Incestuous` + a
  secret lover's child ends with BOTH secrets, both traits, and the incest partner unchanged.
- Visibility of the child follows the existing knowledge tiers (a secret child on the lord's OWN tree is
  shown to him; for anyone else the usual fog-of-war rules apply).

## Client (`game/src/ui/menu/`)
Replace the wizard's view layer with the book. Keep: the module's public API (constructor/opts/onForge/onClose),
the draft shape, `/api/wizard/options`, `create()` + progress, per-step validation texts, dice semantics ("Roll
the Dice" fills only what is empty, per-field dice reroll one field), `kinAges.ts` (extended for R8-R10).
New: `game/src/ui/menu/book/` — a shell (frame, page registry, folio strip, navigation, locking, validation
footer, scaling by uiScale) and ONE FILE PER PAGE so builders can own pages in parallel:
The Realm · Your Faith · The Lord · The Consort · The Household · The Family · The Kin · The Soul (Character /
Buried truths / Your story) · The Body (Build / Face / Colouring / Marks) · The Tastes · The Seal.
- Tokens: the folio `--fo-*` tokens live on `#ui`, the wizard is in `#menu` — hoist or redeclare them under a
  scoped wizard root. `.wz-*`, `.mm-*` are SHARED with Settings/Load/Saves: add new scoped classes, do not
  restyle them.
- **Kin page additions.** Each child row gets a "by" control: Fate · Consort · Wife 2.. · Concubine 1.. ·
  Lover (only one). The genogram draws the household's women beside the lord (consort, further wives,
  concubines, and the lover as a dashed "by fate" node) with each child hung from its mother's node; the lover's
  child is dashed and marked "bastard". A "Lover's child" choice (Secret / Public / Leave to fate) appears when one
  child is by the lover. The age control of a lover's child is disabled: "fate, in her window".
- **Soul page:** mockup A's capsules (one capsule per opposed pair, joined, gold fill + check on the pick, the
  chosen trait dims its opposite), the four picks counter, "Marks of fate" with the same cap note. Marks of Birth
  and the body marks in the same capsule style.
- **Right page typography:** one section-label size, one note size, one row height and baseline grid, notes
  under their own control, the same rhythm on every page.
- Live defect to fix on the way: `rolls.hidden = true` loses to `.wz-chips{display:flex}` (the dynasty rolls).
- `game/test/menu-probe.spec.ts` pins `.wz-frame`, `.wz-foot`, `.wz-body`, button names Next / Roll the Dice /
  Forge the World, Widowed, Unwed, scroll retention and Escape-backs-out: update the spec to the book, keep the
  behaviours.

## Phases (Opus builds; Gemini reviews and does file:line work; orchestrator owns prompt text, audits, verdict)
0. Mockup v2 (Sonnet): C plus the new Kin-page controls, the A-style Soul page, the tidied right page.
1. Backend B1 then B2 (sequential: both touch `population_engine.py` / `world_params.py`).
2. Client shell + page contract + Realm/Faith/Lord pages, draft/validation/forge ported.
3. In parallel, by file ownership: (a) Consort/Household/Family/Kin pages + genogram; (b) Soul/Body/Tastes pages;
   (c) Seal page + `menu-probe.spec.ts` + ultrawide/uiScale + hoisted tokens.
4. Orchestrator: full probe suite once; tsc; screenshot pass of every page; user hand-test. Merge only when asked.

## DECISIONS AFTER ADVERSARIAL REVIEW (2026-09-29) — these OVERRIDE anything above

**Backend B1 (a named mother)**
- E1. `world_params.validate()` rebuilds `family_custom` by whitelist: `child_parents` and `lover_child_known` MUST be
  copied through the clean dict (trimmed/padded to the children count; entries `None` or one of the accepted
  strings), and every `wife:K` / `concubine:K` checked against the CLEANED `extra_wives` / `concubines` (after the
  faith clamp). A key not carried is silently lost (this bit kin ages once).
- E2. R8 and a null `spouse.age`: the real wizard always commits the displayed consort age (`spouse.age ?? P`,
  `forge()`), so `kinAges.ts` keeps reading `spouse.age ?? P`. The SERVER treats a null `spouse.age` (a non-wizard
  caller) as Random-age: the fit rule applies (her age is fitted to her children). The forge rolls a null spouse age as
  `anchor.age + randint(-5, 5)`, not P — keep that roll, then fit.
  (2026-09-30: the wizard now SENDS null for a consort age left to fate — the Consort page uses the further
  wives' age row, die and all — so both mirrors read null as Random; see kin-ages.md D4.)
- E3. A female lord who EXPLICITLY names her husband (`"spouse"`) for a child is honoured: a known husband age H needs
  `H - 16 >= C`; a Random husband is fitted to `max(rolled, maxC + 16)`. D5's "drop him if under 16" applies to FATE
  children only.
- E4. Persisting `birth_status`: the column is NOT in the base `schema.py` DDL, `stmt_char` does not insert it, and
  `death_engine.ensure_schema` adds it post-commit. The `population_engine.py:~942` hardcode is an in-memory dict for heir
  ordering and must read `getattr(c, "gen_birth_status", "legitimate")`. To PERSIST it: after `ensure_schema` has run in
  `insert_into_db`, `SET c.birth_status = ...` for each soul whose `gen_birth_status != 'legitimate'` — no base-schema
  change. `'concubine_born'` for a child whose co-parent is a concubine.
- E5. **Succession loophole.** `death_engine.order_heirs` keeps a child when `birth_status != "concubine_born"` (~:197), so a new
  `'bastard'` would inherit under every law. Rewrite the branch as a SET test: a child whose status is in
  {`concubine_born`, `bastard`} is ineligible unless the law is the concubine-inclusive one (as today), and
  `legitimized` is eligible. Every other branch on `concubine_born` (grep across backend: `religion_mechanics.py` ~:20, :77,
  :664-685, `lifecycle_engine.py` ~:933/:1073, `religion_probe.py`) gets the same twin. Pin in `religion_probe`.
- E6. R9 refusal and fit rules exactly as above; add: the fit clamp for a Random-age woman must leave her within
  `[16, 70]` (the wizard's consort bound); if her children's chosen ages cannot fit (span > 29) `validate()` already refused.

**Backend B2 (the lover's child)**
- E7. Hook stays in the pipeline (between `assign_player_bonds` and `assign_secret_partners`), NEVER inside `generate_family`
  (`GOLDEN_D9`). The child is added AFTER the naming pass, skin/facial-hair harmonisation, `parent_map`, `realm.gen_met` and
  `relationships_map` were built, so the hook must settle it exactly as the other family children were: name it through the
  same naming path, give it its physique sheet with the family resemblance/skin harmoniser (`physique.harmonise_child_sheet`
  or whatever the pass uses — rerun the whole-realm harmoniser only if it is idempotent, otherwise settle the one soul),
  add it to `parent_map`, `realm.gen_met`, and `relationships_map` with the same default relationship dicts a family child
  has, and to `_gen_parent_links`' inputs. A probe forges through the whole pipeline and asserts it is indistinguishable
  from a family child (named, sheeted, met, parent edges to BOTH parents, in the family map).
- E8. The mother's other births are not in scope of `generate_family`'s `own_births`: scan `realm.characters` for the
  mother's existing children (by `gen_coparent_id` / relation) and space the dob at least `BIRTH_GAP_DAYS`, relaxing to
  60 days for an explicit custom request; never 1 day. Impossible → drop and log.
- E9. **"Secret Child" is NOT added to `hidden_traits` before enrichment.** Pass 3 picks `_kind = _hidden[0]` when a soul has
  no two-way trait (~:2875) and would ask the model for a generic secret for it, and then the dedicated call would add a
  second. Keep the `secret_child` dict on the soul through enrichment; add the trait token and the secret-list entry AFTER
  Pass 3. Also make `_kind` selection and the profile's hidden-trait list SKIP `"Secret Child"`.
- E10. **The enrichment secret write must MERGE.** `char.secret = _secrets.dump([...])` (~:2897) assigns the whole list, so any
  later (lazy) enrichment of the lover would ERASE an existing `'Secret Child'` entry. Read the soul's existing list first
  and keep every entry of `kind == 'Secret Child'`. (This is "in addition, never instead" for the lazily-enriched lover.)
- E11. Preset roll key: follow `assign_secret_partners`' convention — `random.Random(f"lover_child:{player.id}")`.
- E12. `IS_PARENT_OF` / `IS_CHILD_OF` are written to BOTH parents at genesis even for a secret child (the graph cannot hide an
  edge); secrecy is the secret entry and the knowledge tiers.
- E13. Out of scope (goes to OPEN_ITEMS): `main.py` ~:4266 reveals the soul's WHOLE secret list at once when the crc32 gate
  opens one secret; a per-kind reveal would be better.

## Explicit non-goals
Presets rolling spouses/concubines; prose callers of `_twin_of` (OPEN_ITEMS); a "lover" that changes who the lord
courts in play; the age of a lover's child being pickable.
