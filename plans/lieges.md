# Anyone's liege — derived, never stamped (2026-10-18)

## The problem

World generation stamps the role `"Liege"` into `Character.roles` once, on the player's liege
(`population_engine.py` `realm.add(liege, role="Liege")`, Count and Duke starts). Nothing ever
moves it: succession (`death_engine.py` ~536) gives the heir `Ruler` + tier but not `Liege`;
`titles.transfer` moves HOLDS_TITLE and never touches roles; independence deletes the de facto
edge and leaves the role. So after the liege dies, is usurped, loses his duchy by charter, or
the player wins independence, every reader of the role is wrong: the dialogue prompt calls a
deposed man "the high sovereign ruler", the new duke is a "Courtier", his house's names are
never learned, the HUD chip sits on a corpse.

Besides the role, about a dozen code sites derive SOME character's liege on their own, and they
disagree (dead holders returned, an arbitrary held title used, a noble who holds a county and
its duchy "visits his liege" = himself).

## The one door: `backend/db/lieges.py` (written)

- `top_title(conn, cid)` — highest held tier (death_engine.TIER_ORDER), then lowest id.
- `liege_title_of(conn, cid)` — the DE_FACTO liege of the top title, or None.
- `holder_of(conn, tid)` — living holder (death_engine.alive), lowest id.
- `liege_of(conn, cid)` — holder_of(liege_title_of(cid)), never cid himself, or None.
- `lieges_of(conn, cids=None)` — {cid: liege} in three queries, for in-memory loops.
- `player_liege(conn)`.

None = unlanded (whom a courtier SERVES is council_of / serves_cid — a different relation,
untouched), a crowned head / independent lord, or an empty liege seat. The realm TOP (geld,
war summons, prisoner's realm, tolls) is a different question and is NOT moved onto this door.

## Concerns, by file ownership (each builder touches only its files)

### C1 — retire the stamped role (Sonnet A)
- New worlds: the gen-time liege is written to the DB with roles `["Ruler", <tier>]` like every
  minted ruler (generate_rulers' `roles=["Ruler", tier]`). The IN-MEMORY realm role "Liege"
  stays — world-gen code (population_engine ~1858, 4855, 5197, 6526, 6557; enrich_tier 62)
  keys on it and is correct at gen time.
- Existing worlds: one idempotent boot pass (in the world doctors, beside the other role/
  schema doctors) rewrites every DB `roles` list holding "Liege": drop "Liege"; if the soul
  holds a living title add "Ruler" and his top title's tier if missing. No other world repair.
- "Liege" as a RULER MARKER becomes "Ruler": `eyeshot.py:226`, `council_engine.py:87/280/777`,
  `prompt_editor_api.py:178`, `enrich_tier.py:38` COURT_ROLES (keep "Liege" harmlessly or swap;
  "Ruler" must qualify), `player_api.py:47` COUNCIL_ROLES (check every reader of COUNCIL_ROLES
  first; main.py:20306 subtracts "Liege" from it). `schedule_model.RULER_ROLES` and
  `outfit_store._RULER_ROLES` already hold Ruler/tier names — leave them.
- Display filters that only drop "Liege" from a list (main.py 4341/4992/5186,
  masked_presence.CONTAINER_ROLES, snapshot_facts, soul.py 542, player_api 1177/1200) stay: a
  no-op once the role is gone.
- The client chips (`CharacterCard.ts:939`, `HUDBar.ts:1571`) render `roles` from the payload.
  FACADE: the dossier and circle/known payloads append "Liege" to the roles they SEND for the
  soul who is `player_liege` (and only him), so the chip moves with the title. Client unchanged.

### C2 — readers of "the player's liege" by role (split)
- Opus (me), backend/main.py — every site feeds the dialogue prompt: 3166 fetch_characters,
  4169 / 4225 / 4346 / 4934 get_known_facts_about_others. Detect by `c["id"] == player_liege`.
  Prompt TEXT unchanged except 4934's hardcoded "Duke" -> the liege's own style.
- Sonnet A: `council_engine.py:76` stamp_legacy_council_of, `generate_rulers.py:972`
  ensure_noble_matches, `player_api.py:2020` _ensure_liege_house_names -> `lieges.player_liege`.

### C3 — direct-liege derivations onto the door (Sonnet B)
`player_hud` is A's file (player_api); B owns: `noble_travel._liege_of`,
`household_generator.py:1292/2578`, `justice_engine._county_lord`, `titles.petition_charter`
(its `_holder` returns the dead), `military_api._lord_block` / ~513, `rulers_api.build_index`
`nearest` (multi-title player gets his own duchy). Title-based callers (a duchy's liege) use
the title form: the DE_FACTO liege of THAT title + `lieges.holder_of`; DE_JURE fallback kept
where it exists today (charter). `player_api.player_hud` (Sonnet A) -> `liege_title_of` +
`holder_of`.

### C4 — the probe `backend/db/lieges_probe.py` (Sonnet A)
On a world copy: count/duke/king/independent; multi-title (county + duchy) answers to the
duchy's liege; dead liege -> None until succession, then the heir; charter transfer moves it;
independence clears it; batch == single for every soul; the boot pass rewrites "Liege" ->
Ruler + tier and is idempotent; no DB role "Liege" left; the HUD / dossier facade puts the
chip on the derived liege only.

## Revised after the Argon plan review (2026-10-18) — these override the sections above

- NO boot migration. Old worlds keep the stamped "Liege" in their data as an inert legacy
  marker (the user: do not repair old worlds); no reader may treat it as "the player's liege".
  Ruler-marker sets keep "Liege" beside "Ruler" so old worlds' gen liege stays a ruler.
- New worlds write the gen liege's DB roles as ["Ruler", <tier>]; the in-memory realm role
  "Liege" is unchanged (world-gen keys on it, and ensure_noble_matches' first-head rule).
- The display facade STRIPS any stored "Liege" and PREPENDS a derived one (clients slice
  role chips to 2-3). Applied in player_api._circle_row and the dossier payload.
- The dossier's `on_council` closeness (COUNCIL_ROLES holds "Liege") becomes "on council OR
  is the derived player liege", so the liege's dossier reads exactly as before.
- lieges.py: same-tier tie -> the player's anchor title, then the title whose land holds the
  soul's home, then id; a title with independent_since > 0 has no liege.
- generate_rulers._mirror_vassalage mirrors only titles with NO de facto liege (it re-added a
  war-repointed vassal's old lord at every boot).
- main.py (Opus): a placeholder heir who becomes liege gets an id+name stand-in, so the
  prompt does not fall back to the player's court/realm; the connection summary uses the
  lord's and the liege's own style instead of fixed "Count"/"Duke".
- (The review's `military_api._liege_has_active_war` does not exist — a phantom. The real
  "walks from every held title, so a duke is his own liege" sites were
  household_generator._player_and_circle and rulers_api.build_index; both moved.)
- Title-based readers (duchy charter, court fine) go through `lieges.title_liege(tid)`, which
  honours a won independence; the charter keeps its DE_JURE fallback.

## Not in scope (OPEN_ITEMS)
- "Ruler"/tier roles go stale the same way for ANY deposed ruler (a role is not a title).
- serves_cid / council_of still point at a dead lord (pages serve corpses).
- Realm-top derivations' own dead-holder checks (finance geld LIMIT 1, justice is moved).

## Player's eye
After a succession the new duke is "Liege (Duke)" in his dossier and the prompt, his house's
names are known, the HUD liege line and the chip move to him; a count who takes his duke's
duchy by charter now answers to the king, and the old duke is a lord without a seat; an
independent lord has no liege anywhere.
