# Kin ages in the "forge your own" family — plan

User ask (2026-09-28): in the wizard's custom family ("forge your own"), let the player pick the age of
EVERY relative. Twin is fixed at the player's age. The wizard greys out impossible ages (a mother of 36
cannot have a child over 20). Two siblings picked at the same age become twins; three at one age are
triplets; FOUR at one age (quadruplets) are forbidden. Father has NO upper age limit.

## Payload (all new fields optional; null / missing = "Random", fate rolls it as today)

`params.player.family_custom` gains:
- `father_age: int|null`, `mother_age: int|null`
- `brother_ages: (int|null)[]` (length == brothers), `sister_ages: (int|null)[]` (length == sisters)
- `child_ages: (int|null)[]` (length == children)

`params.player.household` gains:
- `wife_ages: (int|null)[]` (length == extra_wives), `concubine_ages: (int|null)[]` (length == concubines)

Spouse age stays `params.player.spouse.age` (already exists; forge() already commits it).

## THE RULES (one law, two mirrors: backend `backend/db/kin_ages.py`, client `game/src/ui/menu/kinAges.ts`)

P = player age. BROOD = multiset {P} + every chosen sibling age + (P again if the twin chip is brother/sister).
Random (null) ages are not in the brood.

R1. Per-age cap: no age appears more than 3 times in BROOD (the player counts). Same rule for chosen child ages.
R2. Mother chosen (M): every b in BROOD satisfies M-45 <= b <= M-16.
R3. Father chosen (F): every b in BROOD satisfies b <= F-16. No upper limit on F (stepper max 100).
R4. Mother NOT chosen: max(BROOD) - min(BROOD) <= 29 (so some mother could have borne them all).
R5. Children, each chosen C: 0 <= C <= P-16. If the player is Female: also C >= P-45.
    If the player is Male and married: some wife with a KNOWN age (spouse.age, or a chosen wife_ages entry)
    has w-45 <= C <= w-16. Unmarried male: only C <= P-16.
R6. Spouse, extra wives, concubines: 16..70 (existing bound).
R7. Ages are integers. Siblings 0..100, children 0..P-16, parents per R2/R3.

A value is ENABLED in the UI iff the whole draft is valid with that value in place (brute-force over the
stepper range is fine — ranges are < 100 values, fields < 25).

## Backend (population_engine family builder, custom path only; other presets must behave exactly as now)

B1. Father random: `father_age = maxB + randint(16,45)` where maxB = max(BROOD). With no chosen siblings
    maxB == P, so non-custom worlds are unchanged. Chosen: use it.
B2. Mother random: `maxB + 17 + int(22*u**1.6)`, then `min(that, minB + 45)`. Chosen: use it.
B3. Chosen siblings first, grouped by age. Age == P: dob = anchor.dob. Else one dob from
    `_spaced_dob(A, A, births, required=True)` shared by the whole group. Every member of a birth is
    `_mark_twins`-ed with every OTHER member of that birth (anchor included when A == P). No TWIN_CHANCE roll
    for a chosen sibling. The wizard twin chip still adds one at P (existing 2b block).
B4. Random siblings as now, but the TWIN_CHANCE pick only chooses among births that have < 3 members
    (anchor's birth counts the anchor + its twins). No quadruplets from any path.
B5. Chosen children: same grouping/twin law as B3 on `own_births`; a group shares one gen_coparent_id,
    picked by `_pick_coparent(C, i)` for the group's first child. Random children as now, TWIN_CHANCE capped at 3.
B6. wife_ages[i] / concubine_ages[i] replace the respective roll when not null.
B7. `world_params.validate()` calls `kin_ages.check(player) -> list[str]` and rejects a draft with any error
    (same error style as the existing validate failures). Array lengths must match counts.

## Client (WorldWizard.ts kinBuilder + renderRuler household block)

C1. Each relative gets an age stepper that can show "Random" (null). From Random, `+` goes to the lowest
    ENABLED value >= default, `-` to the highest ENABLED value <= default (defaults: parents P+25, siblings P,
    children max(0,P-20), wives/concubines P). A small "random" reset button returns it to null. Steppers skip
    disabled values; at the end of the enabled range the button is dimmed (reuse `wz-chip-dim` look).
C2. Father/Mother rows: existing "lives" toggle + age stepper. Brothers/Sisters count steppers: one age row per
    person ("Brother 1", ...). Twin chips unchanged; when a twin is chosen show "Twin — {P} (your own age)"
    read-only. Siblings sharing an age show a "twin"/"triplet" tag (with the player too, when age == P).
C3. Children: one age row per child. Extra wives and concubines (Step II household block): one age row each.
C4. Counts shrinking trims the arrays; growing pads with null.
C5. If the player later changes P/gender/marital state, invalid picks are flagged (red) and `validateStep` on the
    House step blocks Next with a message naming them. No silent clearing.
C6. Review step prints the chosen ages (Random where null). "Roll the Dice" leaves every kin age null.
C7. WorldsAPI.ts NewWorldRequest type gains the fields.

## Tests
- Backend builder writes `backend/db/kin_ages_probe.py` (offline, no LLM): calls the family builder with chosen
  ages and asserts exact ages; same-age siblings share a dob and each lists the others in twin_ids; a sibling at
  P becomes the player's twin; triplets allowed; a random mother satisfies R2 for a chosen older sister; every
  rule R1–R5 rejects its bad case through validate(); a non-custom family still rolls (smoke). Runs only that
  probe plus gen_dead_probe.
- Client: tsc by me; hand-test by the user (feel).

## Decisions after adversarial review (2026-09-28) — these OVERRIDE anything above

D1. `world_params.validate()` rebuilds family_custom / household by whitelist. The new fields MUST be copied
    through the clean dicts (arrays trimmed/padded to the counts, entries int or None) or they are silently lost.
D2. Chosen births and spacing: a chosen (required) birth at age A must satisfy `_age_on_start(dob) == A`
    (window = the full year of age, not only 300 days). Before relaxing the gap, DETERMINISTICALLY sweep that
    window for the first day >= BIRTH_GAP_DAYS from every existing birth in the womb; relax (60, then 1) only
    if no such day exists. Place chosen groups oldest first, then the random siblings. The non-required
    (random-preset) path of `_spaced_dob` is unchanged.
D3. ONE twin-marking law: every soul joining a birth is `_mark_twins`-ed with EVERY existing member of that
    birth (anchor included). Applies to chosen siblings, the twin chip block 2b, and the random TWIN_CHANCE path
    for siblings AND children, and the TWIN_CHANCE pick only considers births with < 3 members. Implement as one
    helper; never mark with a single member only.
D4. R5 uses the spouse age the wizard DISPLAYS: `spouse.age ?? P` (forge() commits exactly that).
    SUPERSEDED 2026-09-30 (user: the consort's age should "start on random like the others"): the wizard's
    consort age starts on fate and forge() sends null; both mirrors read null as Random, and a fate-parent
    child no known-age wife could bear is the Random consort's (her span rule; the forge fits her —
    `kin_ages.unborne_for_random_consort`). A number shown is still the number forged.
D5. Female anchor: `_pick_coparent` returns the husband only if `husband.age - 16 >= child_age`, else None.
    R5 for a female player: 0 <= C <= P-16 and C >= P-45; the husband's age does not gate the child.
D6. A dead parent ("lives" unticked) keeps the same age rules; the stepper label reads e.g.
    "Mother — would be N now". The number is the age she would be at the start date.
D7. The twin chip is an enabled/disabled control under R1 like any stepper value (dim when it would make 4).
D8. Wife / concubine ages live on the Ruler step (household block); validateStep for that step checks R6 for
    them; the House step checks R1–R5 (R5 reads the wives' ages from the draft).
D9. EVERY change in population_engine is gated so that non-custom presets, liege families and courtier
    households (custom=None / household without the new keys) behave exactly as before.
D10. Out of scope (the orchestrator files it in docs/OPEN_ITEMS.md): triplets are described as "twins" by
    `_twin_of`, the family-circle `twin: bool`, and FamilyTree.ts.
