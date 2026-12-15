# Bonds that matter: dated facts, the player's circle, and what the prompts say

Drafted 2026-09-05 from two Gemini audits (bond roll and tiers; what each
prompt lane says about a bond) and the forge order read directly.

## What is wrong, measured

- **Dated facts exist and nothing speaks them.** The graph holds every
  `dob`, every `died_on` and `death_cause`, and the secret store holds the
  year an affair began. The dialogue prompt carries only the moment, the
  speaker's own birthdate and memory dates; `secret_store.joined` strips
  `since`; nothing reads a parent's death year; there is no wedding date at
  all (the timeline reckons one on every read, `player_api._wedding_day`).
- **The player's circle is thin by construction.** Bonds are rolled in
  `insert_into_db` (~3594-3785), AFTER `tier_for_entry` (~4816) and after
  the whole-soul calls (~4873). Only the cross-court shortfall picks
  (~4600-4665, limits 1 lover / 1 rival / 1 friend, Lustful 2, Chaste 0)
  are forced eager and painted. An in-court lover, rival or friend who is
  not kin or council stays thin and unpainted. Cross-court bonds exist for
  the player only; nobody in his court ever knows a soul of another court
  except through marriage.
- **The met pool is small and the floors are high.** In-court candidates
  must cross ±80 opinion; with a court of a dozen, one of each is the usual
  yield. The old worlds' "3 lovers, 5 friends, 4 rivals" came from strangers.
- **The prompts under-use the bond.** Dialogue states it in one flat line
  per kind. The idle engine reads only IS_RIVAL (a grudge); IS_FRIEND and
  IS_LOVER are never read. Council division, gossip, secret discovery and
  pregnancy confiding ignore bonds entirely; there is no confiding mechanic.

## Design

### A. Life facts: one dated block, four readers

New module `backend/db/life_facts.py`:

- `wedding_day(a_id, a_dob, b_id, b_dob, first_child_dob)` — the reckoning
  now in `player_api._wedding_day`, moved here unchanged.
- `ensure_wed_column(conn)` — lazy `ALTER TABLE MARRIED_TO ADD wed DATE`
  (both directed rows carry it, like `matrilineal`).
- `stamp_weddings(conn)` — every MARRIED_TO row without `wed` gets the
  reckoned day. Called from the boot doctors (`world_doctors.py`, once per
  world) and at the forge after marriages are written.
- `facts_of(conn, cid, *, game_date, viewer=None)` → list of
  `{year, date, kind, line_first, line_third}`: born; married X (year);
  each child born; each parent/spouse/child death with year and cause; the
  affair's `since` (own only, never for a viewer). `line_first` is for the
  soul's own prompt ("In 1064 my father Walter died of the bloody flux"),
  `line_third` for a viewer's ("In 1064 her father Walter died…"). Names
  under the viewer's knowledge when `viewer` is given (same masking as the
  timeline).

Readers: the dialogue prompt's own-identity block (beside `Born:`, main.py
~3113) gets `THE YEARS: ` + first-person lines; the idle snapshot gets a
`years` list of the same lines; the timeline's life section is rebuilt from
`facts_of` (no second reckoning); the pair engine's kin section adds the
marriage year. The affair line goes to the dialogue prompt ONLY where the
secret itself already goes (the speaker's own secret block), so no new door
opens on a secret.

### B. The dealt tables

- `_RIVALRY_GROUNDS` gains the unmaterial half: years of small provocations
  and nothing one could name; a thing said before the whole hall; a jest
  that cut and was laughed at; a manner that grates, and always has; a boast
  nobody believed; a courtesy withheld in front of the court; the same
  argument every feast. Keep the material half.
- Coin is dealt in three tables at once. `MEMORY_OBJECTS` keeps no coin key
  (it never had one — its "food" stays); `EDGE_DEALINGS` keeps "coin";
  `_SECRET_DOMAINS` keeps "coin". No change beyond the grounds: the overlap
  the user feels is the model's own reach, and the dealt place per memory
  (phase 1 today) is the cure for the hayloft.

### C. The player's circle, chosen before the tier pass

Replace the shortfall block (~4600-4665) with `assign_player_bonds(realm,
player, chars)`, same position (after `build_gen_met`, before
`tier_for_entry`):

1. **Wants**, from the player's visible traits:
   lovers 0 Chaste / 2 Lustful / else 1; friends 2 Gregarious / 0 Shy / else 1;
   rivals 2 if any of Wrathful, Ambitious, Paranoid / 0 Forgiving / else 1.
   These are MINIMUMS the forge fills, and also the caps of the forced fill;
   organic in-court bonds above them still form under the writers' ±80 rule.
2. **Fill order per kind**: in-court met souls first, ranked by the score
   (lover: attraction with `lover_half_eligible`; friend: opinion ≥ 50;
   rival: opinion ≤ -50 — a softer floor than ±80, because a forced bond is
   the best available, not a stranger), then foreign nobles (as today),
   declared met. Deterministic rng per kind as today.
3. Record `realm.player_bonds = [(cid, kind, name)]` and append the
   not-yet-met picks to `gen_met_extra` as today.
4. The tier override loop (~4826) forces EAGER for every `player_bonds`
   soul; `_intro_cast` (~4088) appends them.
5. `insert_into_db` writes the player's edges FROM `realm.player_bonds`
   (one direction, NPC→player, as today), then runs the organic ±80 pass for
   the player's remaining met souls, then the NPC-NPC pass unchanged. The
   old shortfall code goes.

**NPC cross-court bonds.** After the player's, `assign_court_bonds`: each
EAGER soul of the player's court (kin, council) may take ONE cross-court
friend or rival among foreign souls with mutual |opinion| ≥ 60, realm
budget 6, deterministic; the pair is declared met and the foreign soul
stays THIN (an in-law's shape: a connection, not a sheet). Written by the
existing NPC-NPC pass because the met gate is now satisfied.

### D. What the prompts say, balanced by trait

All prompt text is Claude's. The bond line in dialogue
(`get_connection_context`, main.py ~2882-2910) becomes the bond plus ONE
trait-coloured clause, chosen mechanically from the speaker's visible
traits (no example lines; noun-phrase stances the model writes to):

- rival: Wrathful → open hostility; Deceitful → a smiling enmity; Forgiving
  → a rivalry the speaker would end if the other let it; Craven → an enemy
  the speaker avoids; Ambitious → a rival for standing; Just → a rival
  fought by the rules; default → a rival watched for weakness.
- friend: Gregarious → company sought daily; Loyal → a friend defended
  before others; Trusting → a friend told things; Paranoid → a friend still
  tested; Shy → the one person spoken to freely; default → mutual confidence.
- lover: Lustful → the body first; Chaste (an affair against their own
  nature) → guilt in it; Zealous → a sin carried; default as today.

Also: the rival's birthday is a day of note ("your rival X turns N") as the
friend's and lover's are; the rivalry's dealt ground (from the pair
memory's `moments`, or re-dealt with the same seed) rides the line.

### E. Mechanics that read the bond

- **Idle engine** (`_snapshot_context` ~1221-1400, rules ~1700-1810):
  IS_FRIEND → `friends: [names]` in the user JSON, the friend tagged "your
  friend" when in the room, guidance that a friend is whom one seeks for
  company and news; IS_LOVER → `lover: name`, tagged, `seek_intimacy` and
  `begin_courtship` guidance prefer the lover; the rival's grudge carries
  the dealt ground instead of "old rivalry".
- **Council division** (`_voter_dossier`, main.py ~11577): the voter's bond
  with the mover and with the player as one line each.
- **Secret discovery** (main.py ~3306-3326): threshold 40 for a friend or
  lover as for kin (25 otherwise).
- **Gossip** (`drama_engine.gossip_block` ~4228): friends first in the
  audience ordering; a rival's secret is the juiciest.
- **Confiding**: NOT this epic (no mechanic exists; `known_to` stays a
  placeholder). Named here so nobody thinks the threshold change is it.

## Phases

| # | Work | Files | Tier |
|---|------|-------|------|
| 0 | Adversarial review | — | Gemini |
| 1 | `life_facts.py` + wed column + doctor + timeline/pair-engine readers; `player_api._wedding_day` removed | `db/life_facts.py`, `db/world_doctors.py`, `db/schema.py` (comment only), `player_api.py` (timeline part), `db/edge_memory_engine.py` (kin line) | Opus |
| 2 | Tables + all prompt text: rivalry grounds, dialogue bond clause by trait, idle guidance lines, council bond line, the `THE YEARS` block text | `db/gen_style.py`, `db/edge_memory_engine.py`, `main.py` (text only), `db/idle_engine.py` (text only) | Claude |
| 3 | The forge: `assign_player_bonds`, `assign_court_bonds`, tier override, cast, `insert_into_db` writes from the record, at the forge `stamp_weddings` | `db/population_engine.py`, `db/enrich_tier.py` | Opus |
| 4 | Readers: dialogue `THE YEARS` + `since` line wiring, idle friend/lover reads, council voter bonds, secret threshold, gossip ordering | `main.py`, `db/idle_engine.py`, `db/drama_engine.py` | Opus |
| 5 | Gate: bond probes, intro_bonds_probe, memory probes, drama probe; a forge; the user's live test | — | Claude + user |

Phase 2 must land before 4 (4 wires text 2 writes). Phases 1 and 3 touch
population_engine only at the forge's wedding stamp; 3 owns that file.

## Stop rules

- No npm/npx/tsc/pytest/probes inside a dispatch.
- Prompt text is Claude's; Kuzu queries in main.py are Claude's.
- `lover_half_eligible` (16+, attraction, opinion ≥ -20) and the
  no-infant gate stay exactly; the met gate stays: every forced pair is
  DECLARED met, never written unmet.
- The secret's `since` reaches the prompt only where the secret text
  already does.
- Wedding day: one rule, `life_facts.wedding_day`, never a second reckoning.

## Review record (Gemini, 2026-09-05) — nine decisions, all taken

1. `assign_player_bonds` also sets `relationships_map` (`is_friend`/`is_rival`/
   `is_lover`) for its picks so the enrichment prompt knows the bond, and
   `insert_into_db` EXCLUDES recorded picks from the organic ±80 player loop
   (Kuzu is a multigraph: a second CREATE is a duplicate edge). A recorded
   lover is never also written as a friend.
2. ±50 forced floors stand. `familiarity.settle_bonds` breaks at 0/0 and
   forgives at 40/25, and is not called by any tick today (probe-only).
3. `assign_court_bonds` early-returns when no foreign court exists (a king
   start maps every soul to the player). Foreign partners stay THIN; the
   dialogue's dossier pool drops placeholders (`main.py:2661`), so the bonded
   thin soul must be named in `connection_lines` by exemption; the pair
   engine skips placeholder pairs (`edge_memory_engine.py:1217`) — no shared
   history until warmed, by design.
4. `wed DATE` goes on WIDOW_OF too, and `death_engine` (~794) copies `r.wed`
   when it severs MARRIED_TO. `CONCUBINE_OF.since` already exists.
   `stamp_weddings` runs after IS_PARENT_OF and MARRIED_TO are written, and
   matches `WHERE r.wed IS NULL`.
5. `THE YEARS:` is the speaker's OWN profile only (cached side), never a
   third-person block per attendee (a room of ten would add ~1,000 tokens).
   The affair's `since` is NOT a life fact: it rides inside the secret text
   only (`secret_store` formatting), where the secret rules already hold.
6. Trait clauses are BEHAVIOURAL habits ("you keep your bitterness behind
   formal courtesy"), never noun-phrase tags, which the model would paste.
7. Idle: seekable friends and the lover join `people` (so
   `people_on_your_mind` carries them and `_resolve_target` can resolve
   them); any new `friends`/`lover` key excludes people away or far; both go
   into `_resolve_target`'s pool.
8. An IS_RIVAL row is ADDED to `_KIN_BDAY_QUERIES` (none exists). Gossip has
   no audience ordering; instead `drama_engine` boosts a rumour's juiciness
   when its subject is the hearer's rival.
9. Phases are serialised by FILE: forge-side files (A) and prompt-side files
   (B) never overlap, and within B the text lands before the wiring.

Consolidated ownership:
- **A (Opus, forge side)**: `db/life_facts.py`, `db/world_doctors.py`,
  `db/schema.py`, `db/death_engine.py`, `db/population_engine.py`,
  `db/enrich_tier.py`, `player_api.py` (timeline reads `facts_of`;
  `_wedding_day` removed).
- **B1 (Claude, text)**: `main.py` bond stances + THE YEARS wording,
  `db/idle_engine.py` guidance lines, `db/edge_memory_engine.py` grounds.
- **B2 (Opus, wiring, after B1)**: `main.py` (THE YEARS, placeholder
  exemption, rival birthday, secret threshold, council voter bond lines),
  `db/idle_engine.py` (friend/lover reads, pool, tags, grudge ground),
  `db/drama_engine.py` (juiciness).
