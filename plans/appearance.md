# Appearance — pick your own body, and families that look like families

User asks (2026-09-28): an optional **Appearance** step in the world wizard with a control for
every physical field; a NEW field, **buttocks**; and **family resemblance for EVERY family**, so
relatives stay "in the same rough range" (pick skinny → the family is at most average). Weight
stays DERIVED. The user declined neck, hands and voice.

Builds on: the skin line (832db7f — `skin_line`, `skin_rolled`, `harmonise_*`), the kin-ages
wizard step (698a8fb — the template for a wizard step mirrored client/server), the dynasty face
(`portrait.dynasty_seed`). Investigations: Gemini a1 (wizard→forge), a2 (every reader of the
sheet), a3 (value tables and couplings).

## Laws (every phase)

- **`roll_physique`'s `physique:{cid}` stream is untouched** — no draw added, removed or moved.
  `skin_line_probe`'s golden hash must still pass. Every new decision draws from its OWN seed
  (`physique-seat:{cid}`, `resemble:{field}:{cid}`, …).
- **Rolled originals are kept** (generalise `skin_rolled` → one `rolled` map of every field a
  pass has changed), and every pass starts from them, so the passes are order-proof and
  idempotent, exactly like the skin line.
- **The trait outranks the sheet** (portrait.MARK_OVERRIDES): Albino, Giant, Dwarf, Hunchbacked,
  Strong/Frail win over a pick. The wizard greys the options a trait forbids.
- **The couplings hold after every change**: weight re-derived (height × shape × fat); waist from
  fat + shape; no gaunt face on a soft/stout-fat body, no round face on a gaunt one; bust within
  its body-fat band; children under 13 keep their child tables. ONE function
  (`reconcile(sheet, sex, age, traits)`) enforces them, called after picks and after resemblance.
- **One source of truth for the value lists**: physique.py exports the axis catalogue
  (ordinal scales in order, categorical sets, per-sex/age applicability). The wizard gets it from
  `/api/wizard/options`; nothing is hard-coded in TS.

## M1 — the sheet: buttocks, the catalogue, picks (backend/db/physique.py)

- `buttocks`: ordinal `flat, slight, average, round, full`. Rolled from `physique-seat:{cid}` AFTER
  the main roll, conditioned on body_fat and hips (and sex), like bust. Children get a narrow
  childish table. Old sheets without the key: every reader treats it as absent (says nothing).
- `AXES` catalogue (ordinal / categorical, applicability by sex and age) — also used by taste.py
  so the two cannot drift.
- `apply_picks(sheet, picks, sex, age, traits)`: sets the chosen fields, records them in
  `sheet["picked"]` (a list — the fields NO later pass may move), then `reconcile`. Rejects a pick
  a trait or a coupling forbids (the server's own gate; the wizard greys them first).
- `allowed(field, picks, sex, age, traits)` — the coupling rules as data, mirrored in TS for
  greying (the kin-ages pattern: `kinAges.ts` ↔ `db/kin_ages.py`).

## M2 — family resemblance, every family (physique.py, same call sites as the skin line)

One harmoniser pipeline replaces the skin line's own: from the rolled originals → resemblance →
skin line (the dark-hair rule last, so it always wins) → reconcile. Oldest first. Same hooks as
832db7f: the forge's in-memory pass, the whole-graph pass, births in play, placeholder and castle
households.

- **Ordinal fields** (height band, body_shape, body_fat, shoulders, chest, arms, hips, legs, feet,
  bust, buttocks): a child's value is clamped into [min(parents) − 1, max(parents) + 1] on the
  scale. With one known parent, ±1 of that parent. Siblings therefore share a band.
- **Categorical**: eye_colour and hair_colour — the child takes a parent's value with p≈0.75
  (seeded per child; which parent seeded per COUPLE, like dynasty_seed), else keeps its roll.
  face_shape, nose, jaw follow **the same favoured parent as `portrait.dynasty_seed`**, so the
  written face and the painted face agree. eye_shape, mouth, hair_texture: looser (p≈0.5).
- **Not inherited**: facial_hair, hair_length (choices), complexion marks (age).
- **The player is the anchor for what he picked**: picked fields never move, and they pull the
  OTHER way — his parents are clamped to ±1 of his pick before the downward pass, so his
  siblings and children follow. (Today's skin line would overwrite a picked complexion from
  unpicked parents; that is the bug to avoid.) A picked tanned skin sets the family line tanned.

## M3 — buttocks reaches its readers

- `describe_physique`: a lower-body clause — kept in its OWN segment so `portrait.compose` never
  puts it in the painter prompt (crown-to-waist framing; the bust rewording shows why).
- `taste.py`: added to the ordinal axes with a salience weight (hips' order).
- Ghost figures: `figure_of` → `FigureBundle.buttocks` → `ghostFigure.ts` posterior depth at the
  hip landmark (and `figureKey`). **Screenshot before/after** (look bench) before it lands.
- Enrichment canon lines (population_engine ~2725, main ~11272): **prompt text — Claude writes
  it**, not a builder. Names the field the way it already names shoulders/arms/waist.

## M4 — the wizard step (WorldWizard.ts, new appearance.ts, WorldsAPI.ts, world_params.py)

- An optional **Appearance** step (after The Soul — traits must be known to grey options), closed
  by default ("Advanced: choose how you look"). Every control starts at **Random**.
- Groups: Build (height, build, body fat, shoulders, chest, arms, waist, hips, legs, feet, bust ♀,
  buttocks), Face (face shape, eye shape, eye colour, nose, mouth, jaw), Colouring (skin, hair
  colour, length, texture), Facial hair ♂. Weight shown read-only, derived.
- Options grey out by `allowed()`; a trait that forces a field shows it locked with the reason.
- `world_params.PlayerParams.appearance` (dict) — **added to the validate() whitelist** (a key
  left off is silently dropped before the forge sees it). Validated against the catalogue.
- The forge applies picks right after the player's re-roll (population_engine ~4991), before the
  facial-hair stamp (write-once: a picked beard survives) and before the resemblance/skin passes.

## M5 — the lord's tastes (same optional wizard section)

User (2026-09-28): simple dropdowns for the PLAYER's attraction — **body type, age range, hair
colour** — that steer every lover pick at world-gen. Blank = today's code, untouched. The player
still holds no attraction edges (thin-souls law); these are forge-time preferences only.

- Controls: **Body type** (Any / Slender = slight·lean / Average / Broad = stocky·broad /
  Full-figured = soft·stout-fat body_fat — mapped onto body_shape + body_fat in physique.py, one
  mapping), **Age** (min and max, 16+, Any), **Hair** (Any / dark = black·dark-brown /
  brown = brown·chestnut / fair = fair·flaxen / red = auburn·red). `player.tastes` in world_params,
  whitelisted and validated.
- `tastes_fit(tastes, npc) -> (matches_all, score)` in ONE place. Used by all three player lover
  picks: `assign_player_bonds`' lover rank (~1480, `_rank`), the organic pass (~4231,
  `random.sample`), and `assign_secret_partners`' `_fit` for the player's own scandal partner
  (~1012–1044). Rule: candidates who match every set preference come first; if NONE match, the
  pick falls back to exactly today's ranking (a preference never costs him a lover the forge
  would have given). The Chaste/Lustful caps and every eligibility gate stay as they are.
- **Wives and concubines too (user, 2026-09-28).** They are GENERATED (generate_family), not
  picked from a pool: each generated wife/concubine of the player's household takes the
  preferred body type and hair as picks through M1's `apply_picks` (a body type maps to one
  body_shape + body_fat inside the group, seeded per soul), and her age is drawn inside the
  tastes' range unless kin-ages set it explicitly (kin-ages wins). Her parents (if generated)
  are then pulled by the anchor stage like the player's. Traits still outrank (Albino).

**M5 review decisions (Gemini, 2026-09-28) — override the bullets above:**
1. **Secret partner (`assign_secret_partners._fit`, ~1113):** tastes apply ONLY when the holder is
   the player; `_fit` stays a scalar (the `_fit(cands[0]) - 10` window needs it); a taste bonus is
   added only for candidates within 15 years, so generation still outranks looks — a mother never
   beats a near-age sibling again (cc9a78b, pinned in shared_secret_probe).
2. **Blank tastes are byte-identical:** the organic pass runs today's exact
   `random.sample(npcs_attracted_to_player, limit)` untouched when tastes are blank/all-Any (the
   global rng feeds every later NPC lover roll). With tastes: matching first; if fewer than
   `limit` match, take them all and sample the rest from the others; if none match, today's sample.
3. **assign_player_bonds `_rank`:** `(0 if matches_all else 1, -attraction, id)` — the leading 0
   for everyone when blank, so the order is today's; court precedence is kept (the rank applies
   within each stage).
4. `tastes_fit` clamps age_min ≥ 16; validate() enforces age_min ≥ 16, age_max ≥ age_min, and the
   enum values. Sheets are already harmonised when these picks run (harmonise_gen_skin precedes
   them) — keep it that way if M2 moves the pass.

## Review decisions (Gemini adversarial review, 2026-09-28) — these OVERRIDE the text above

1. **Anchor stage in BOTH passes.** The whole-graph pass runs oldest-first and would reset the
   player's parents to their rolled sheets. The unified harmoniser gets a Stage 0, in the
   in-memory AND the DB pass: every soul with `sheet["picked"]` pulls its parents to within ±1
   (categoricals: match) of each picked field, and the pulled fields are recorded on the parent
   (`sheet["anchored"]` → field: value) so the top-down pass treats them as fixed, never rolled.
2. **The lower-body clause never reaches the painter.** `portrait.compose` slices
   `describe_physique(...).split("; ")[:4]`; an extra segment would land in `head`. describe
   gains a structured form (named segments); compose takes build/torso/head/face_marks BY NAME
   and drops lower_body. The flat string for prose keeps its old four segments first.
3. **Resemblance is gated by domain.** Skip bust for males and girls under 14, facial_hair
   entirely (a choice). Height: clamp the ADULT-equivalent (`height_cm / _growth(age)`), then
   re-scale. Every clamped ordinal and face mark is then intersected with the child's own
   (sex, age) table (no gaunt under 10, child nose/jaw tables under 13, child buttocks table).
4. **world_params: from_json too.** `from_json` copies keys by name — add `appearance` and
   `tastes` there, in the dataclass, in validate()'s rebuilt dict, and in WorldsAPI.ts.
5. **Fate cannot contradict a pick.** When physical traits are left to fate, a fate trait that
   contradicts a pick is excluded from the draw (Albino vs picked non-white hair/skin/eyes;
   Giant/Dwarf vs a picked ordinary height; Hunchbacked vs picked shoulders). Rename Step IV's
   existing "Appearance" trait picker to "Marks of Birth". Homely/Hideous grey the face marks.
6. **Weight noise.** `reconcile` re-derives weight ONLY when height, shape or fat changed, with
   noise from `physique:weight:{cid}`; an untouched sheet is byte-identical.
7. **Facial hair pick overwrites** the stamp roll_physique already made (the write-once check is
   for stamps, not picks); stripped for women and boys under 15.
8. **taste.py:** adding buttocks to the weighted axes shifts every soul's type draw — accepted
   for new worlds; `taste_probe` pins are re-baselined, its structural checks (lover-gate
   ratio, zero-mean ramp) must stay green. **ghostFigure:** `buttocks?` on FigureBundle, and a
   missing value defaults to 'average' before any arithmetic or `figureKey` (no NaN).
9. **Pipeline order per soul:** rolled originals → apply_picks → anchors → resemblance →
   skin line (reads the POST-resemblance sheet; never touches picked hair/skin) → reconcile.

## Contract between the wizard and the server (fixed before the build splits)

`GET /api/wizard/options` gains:
- `appearance_axes`: `[{key, label, group: 'build'|'face'|'colouring'|'facial_hair',
  kind: 'ordinal'|'categorical', values: [...ordered], sexes: ['Male','Female'],
  min_age: int|null}]` — from physique.AXES; `weight_kg` is NOT an axis.
- `appearance_rules`: the coupling/trait bans as data the client evaluates for greying, e.g.
  `[{if: {field, in: [...]}, ban: {field, values: [...]}, reason}]` and
  `[{trait, locks: {field: value}, reason}]` — the server's `allowed()` evaluates the SAME rows,
  so the two cannot drift (no hand-mirrored TS logic).
- `tastes`: `{body_types: [{key, label}], hair: [{key, label}], age_min: 16}`.

`NewWorldRequest.player` gains `appearance?: Record<string, string | number>` (height as cm)
and `tastes?: {body_type?: string, hair?: string, age_min?: number, age_max?: number}`.
Absent or 'random'/'any' = today's behaviour.

## Tests

- `appearance_probe`: golden hash unchanged; picks survive the whole forge; every coupling holds
  on picked and resembled sheets; ordinal family bands hold for every parent/child pair on a
  forged world; the player's parents sit within ±1 of each pick; a sheet without `buttocks`
  passes through every reader; idempotent (a second pass changes nothing).
- `skin_line_probe` updated for the unified pipeline, still green.
- Client: tsc; a screenshot of the wizard step and a look-bench before/after of a figure.
- Full `run_probes.py --all` once, at the end, by the orchestrator.

## M6 — follow-up, after the epic lands (Claude writes it: prompt text)

User (2026-09-28): in a ONE-ON-ONE parley the NPC sees EVERY field of the person before them
and knows its OWN type/anti-type, so it may remark on a feature it likes or dislikes.
- Only when the talk is the player and one NPC. A plain factual list of the other's sheet
  (build, height, shoulders, chest, arms, waist, hips, legs, bust or facial hair, buttocks, face,
  colouring) — from the structured describe_physique (M3), respecting the dark/identity masks.
- The NPC's own taste sheet (taste.py type + anti-type) as private knowledge. Permission, never
  an instruction; NO example lines (the model parrots them); no canned voice.
- Gaps in the player's own tastes are NOT filled: the player holds no attraction by design; his
  three wizard tastes filter forge picks, everything else falls to the existing ranking.

## Out of scope

Existing worlds (no doctor — reroll); the mannequin branches; neck/hands/voice (declined).
