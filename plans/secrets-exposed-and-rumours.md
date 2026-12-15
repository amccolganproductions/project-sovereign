# Secrets exposed, and rumours worth chasing

**Status:** PLAN v2. 2026-09-07. v1 was reviewed adversarially and was wrong in
its foundations; every correction below is verified at file:line.
**Goal:** a rumour can be chased and found true *or false*, and a secret learned
in play changes what souls say. First customer: the opening incident.

## What v1 got wrong (all verified, do not re-assume)

1. **Secrets are ALREADY learned in play.** `reckoning.py:459` writes
   `_fam.ensure_fact(conn, who, about, key, via="reckoning", claim=quote)` when
   the parley referee reports a learned secret. `secret_store`'s docstring
   ("there is no mechanism for learning a secret in play") is **stale**. The gap
   is not the write — it is that this writer never touches `known_to`, and
   `ensure_fact` is **write-once per pair** (`familiarity.py:173-192`), so it
   would permanently block a later `expose()` between those two souls.
2. **`provable("secret")` cannot test a rumour.** `familiarity.py:344` —
   *"Truthiness only: a soul with ANY secret can have confessed one."* So a
   FALSE rumour about anyone holding any secret resolves TRUE. v1's whole
   falsity mechanism was vapour.
3. **Adding `secret` to `CLAIM_KEYS` is a no-op.** The gate is
   `if key not in FACTS and not (via == CLAIMED and key in CLAIM_KEYS)`
   (`familiarity.py:149`), and `secret` IS in `FACTS`, so claimed rows are
   already accepted.
4. **Dialogue does not read learned state at all.** `main.py:3455-3482` decides
   what an NPC knows with `zlib.crc32(...) % 100 < discovery_threshold`
   (40 for kin/lovers/friends, else 25). `known_to` and `KNOWS_FACT` are not
   consulted. Flipping a bit changes nothing anyone says.
5. **Per-item secret disclosure does not exist, deliberately.** `secret` is not
   in `MULTI_ITEM_KEYS` (`familiarity.py:113`), and `player_api.py:2989` joins
   all secrets into ONE string with a comment saying why. Learning the key
   reveals all of them.

## The correction that makes it work

**A rumour must be STRUCTURED, not prose.** Prose cannot be tested; a shape can.

    {kind: "Adulterer", about: <cid>, with: <cid|None>, since: <year|None>}

Truth is then an exact mechanical lookup: does `about` hold a secret entry whose
`kind` matches and whose `with` matches? That is the same shape `secret_store`
already stores (`kind`, `with`, `since`), so the test is a comparison, not a
semantic judgement — and a FALSE rumour is constructible, which is the whole
point.

## Milestones

**M0 — DROPPED (user, 2026-09-07).** A placeholder affair partner is fine: an
unenriched soul is still a real person, just one the world has not written yet.
The bug was never that Reynold de Valerius has no sheet — it was that nothing
let the player SEE him. Fixed instead by seeding the liege's house into
KNOWS_NAME and by the debug x-ray (commit "The lord knows his liege's house").

**M1 — DONE (2026-09-07).** `secret_store.truth_of(entries, kind, with_id)`, the
pure test, and `secret_truth_of(conn, holder, kind, with_id)`, the graph door
onto it. Returns the matching entry's index or None; no prose comparison ever.
Kindless entries (every world forged before `kind`) match nothing, a kindless
question is not a question, and a claim naming a partner is not satisfied by a
secret that names none. The forge was storing two kinds no claim could ever
name and now stores neither: a quiet secret carries the domain KEY (not the
descriptive line of examples the prompt gets), and a hidden faith carries its
religion id, where before it carried nothing at all. `secret_truth_probe.py`,
38 checks.

**M2 — one exposure door.** `expose(conn, viewer, holder, index, via, source_id,
minute)` writes the `KNOWS_FACT` edge AND `add_knower` + `secret_store.write`
together so they cannot drift. Read the soul ONCE and pass the entries to the
pure `truth_of`; `secret_truth_of` throws its read away, so building on it reads
the same column twice.

**REOPENED (adversarial review, 2026-09-07). The safety argument below was
incomplete, and it was the only thing holding the decision up.** Write-once per
(pair, secret) is still the right shape — a per-key rule would make every later
`expose()` between two souls a silent no-op, because `reckoning.py:459` already
writes a `secret` row when the parley referee reports one. But "extra secret
rows are harmless because `learned_facts` returns `DISTINCT r.key`
(`familiarity.py:214`)" checked only two of the readers. Three more do not:

  - **`fact_rows` (`familiarity.py:278-292`) has no DISTINCT.** It returns one
    row per EDGE, and it is what feeds the dossier's ledger. Two secret edges
    put two rows in the ledger and make `CharacterCard.ts:1014` render *"What
    you know of them (17/16)"* — a counter above its own total. There is a
    spec on this: `game/test/dossier-facts-probe.spec.ts`.
  - **`disclosed_items` (`familiarity.py:256-278`) reads ONE edge**, with
    `_one(... WHERE r.key = $k ...)` and no `ORDER BY` — so with several secret
    rows it takes an arbitrary one's quote, and which one differs per world.
  - So M2 must either fix those two as part of itself, or keep one edge.

**AND THE HARDER HALF: `KNOWS_FACT` CANNOT SAY *WHICH* SECRET.** The table is
`(key, via, source_id, claim, learned_minute)` (`schema.py:206`). Every secret
edge has `key='secret'`, so nothing in the graph distinguishes the affair from
the debt, and no query can join an edge to an entry. M1's index addresses a
position in a list, which is fine to find a secret and mark it in the same
breath — it is not an identity to persist. `reckoning.py:459` already writes a
`secret` edge with no index at all, so the ledger and `known_to` desync the
moment both are live. **M2's first decision is therefore: give each secret a
stable id** — minted at the forge and by `add`, carried in the entry, and
written on the edge (`source_id` is taken; this wants its own column, or the
id folded into the key as `secret:<sid>` if a migration is to be avoided).
Until that is settled, M2 cannot be built as written.

**M3 — rumours.** A rumour is a claimed row carrying the STRUCTURED claim in
`r.claim` (JSON) plus `source_id`. `resolve_rumour()` calls M1: a match promotes
via M2; no match leaves the claim standing and marks the source a liar.

`since` IS NOT PART OF THE TEST and must not be passed to it. The stored value
is prose ("1064", or a season phrase), and comparing prose is the thing M1
exists to avoid. A rumour may carry a `since` for the telling; it is not what
makes it true. And the index M1 returns is an `int` whose commonest true value
is **0** — `resolve_rumour` must test `is None`, never truthiness, or the first
secret in every list brands an honest source a liar.

**M4 — the readers, or none of it exists.**
  - **dialogue** — `main.py:3455` must consult learned state BEFORE falling back
    to the crc32 roll. The hash stays as the floor (what a soul plausibly picked
    up); a learned fact is a certainty that overrides it. Parley prompt = trap
    file, Claude's own work.

    **TWO GUARDS SIT ABOVE IT (verified 2026-09-07).** That whole block is
    inside `if tier == 2:` (`main.py:3423`), so as written a learned secret
    would be speakable only about a soul the speaker knows *well* — every
    stranger and acquaintance stays mute about what they were plainly told.
    And the crc32 roll discovers a secret only as a SIDE EFFECT of rolling a
    hidden trait, so a soul with no hidden traits has no secret discoverable by
    the hash at all. The learned-state read belongs OUTSIDE the tier guard;
    this codebase's signature defect is a guard placed above a lane that
    needed to run.
  - **regard** — learning something damning moves opinion/trust/esteem.
  - **dossier** — the player sees who knows, and which of their own are out.
  - **per-item disclosure** — revisit `MULTI_ITEM_KEYS` for `secret`, against the
    deliberate one-string decision at `player_api.py:3056-3059` (the line moved;
    it was 2989 before the liege-house commit). Learning ONE of eight secrets
    must not reveal the other seven.

    **THIS CONTRADICTS M2 AS BOTH ARE WRITTEN (verified 2026-09-07).** Adding
    `secret` to `MULTI_ITEM_KEYS` changes what `ensure_fact` DOES: at
    `familiarity.py:182-192` a second disclosure on a multi-item key appends
    its quote to the existing edge and returns False *instead of creating a
    row* — the exact opposite of M2's one-row-per-secret model. Pick one. And
    `disclosed_items` FAILS OPEN by design (`familiarity.py:277`): quotes that
    match nothing show the whole list, which for secrets means all eight. The
    per-item filter it applies is a content-word overlap, and a secret's stored
    quote is long prose, so failing open is the LIKELY path, not the edge case.

**M5 — the opening incident.** `County.blob['issue']` becomes an incident:
`hook`, `at_stake` (`council_session.ensure_matter` reads the same field — "one
truth, two mouths" must survive), and real soul ids. A rumour at the edge of
breaking is one kind; word from a real neighbour, an arrival (letters are real
`ltr_` items), a death or a body are others. **NOT steered by `scandal_level`** —
that dial sets how many secrets souls carry and nothing else (user, 2026-09-07).

**FIVE READERS INTERPOLATE THAT FIELD STRAIGHT INTO PROSE (verified
2026-09-07)** — `player_api.py:1928` and `:2003` into the player's own chronicle
text, `council_session.py:512` into an EventNode description, `main.py:5162`
into an LLM system prompt. Hand any of them a dict and the player reads
`{'hook': ...}`. Every reader must be moved to the new shape in the same change
that writes it, and the old string shape must still load — worlds on disk have
one.

## Hazards

- No example lines in the incident prompt; the model parrots quoted samples.
- Every name the incident uses must be validated as a soul that EXISTS. A
  placeholder is fine and is not a failure — an unenriched soul is still a real
  person (user, 2026-09-07); the debug x-ray is how you look at one.
- `known_to` in a JSON string column cannot be queried; the edge leads, the list
  is the denormalised copy the forge-time card split reads.
- The intro chronicle freezes only when ALL slides are produced — no sixth key.
- `ensure_fact` is monotonic and write-once by design. Do not make it
  overwritable to solve M2; that rule protects the confidant count
  (`FACTS_FOR_INNER = 5`) from being farmed.
- **A `via` that reads `seeded` is DELETED ON THE NEXT BOOT** when the edge
  points at a placeholder with no HAS_MET — `name_knowledge.repair_placeholder_
  leak`, called from `main.py:582`. The liege-house seeding shipped with
  `via='seeded'`, so it un-did itself on reload and the chart drew empty again;
  fixed to `via='liege-house'`, the way `household_generator.py:1030` already
  dodges the same doctor. Any future seeding of names for UNWRITTEN souls —
  which is most of what this epic wants to reveal — must pick its own `via`.
- **`LIMIT 1` with no `ORDER BY` on the county lookup**, at
  `council_session.py:462` and `main.py:2577`. Both feed M5's field. Kuzu
  returns insertion order, which differs per world, so a county with two
  matching rows resolves differently in two places that must agree — the "one
  truth, two mouths" rule is exactly what this breaks.
- **The index is an `int` and its commonest true value is `0`.** Test it with
  `is None`. A falsy zero has already cost this codebase a mechanic once
  (the justice epic).
- `truth_of` is only as good as the `kind` the forge wrote. Three sources feed
  it — a hidden trait, a domain key, a hidden faith — and any FOURTH kind of
  secret minted later must be given a comparable token, or it silently becomes
  a secret no rumour can be about.
