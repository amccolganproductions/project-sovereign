# Household roles — the council's families and the lady's chamber (spec v1, 2026-10-14)

## The ask (user, 2026-10-14)

Give the councillors' families roles. Ladies-in-waiting should serve someone, and the dossier should
say whom ("Lady-in-waiting to Lady Ysolde"). Officers and their kin stay COMMONERS in the data and
read as **gentle-born** (user chose option A: `is_noble` stays false, so the noble attendant law does
not mint a page or handmaid for each of them).

## What exists (Gemini read r4, 2026-10-14)

- Officers are `is_noble = false` (`population_engine.generate_court` ~1069; `household_generator`
  `ensure_castle_household` ~2118 sets noble only for rank `courtier`), unless hired from the liege's
  kin (20 %). Their spouses and children inherit commoner, `roles = []` (`generate_family`), and live
  in the officer's chamber on trundle beds (`generate_rulers` phase 2c ~1280-1311).
- `lady_in_waiting` exists in `ROLE_CATALOG` (`household_generator.py:66`, noble, rank courtier, 0-4 by
  keep tier) but **serves no one**: no `serves_cid`, no mistress pick. Her schedule says "Attending the
  lady" (`schedule_model.py:96`) but `castle_room_target` (~529-536) keys only page and handmaid to a
  charge, so she wanders the family rooms on her own id. And the noble attendant law
  (`ensure_noble_attendants`, ~649-698) gives HER a handmaid.
- `Character.serves_cid` (STRING) already records page → noble and handmaid → noble lady.
- The dossier shows a generic "Serves {lord}" chip from `council_of` / `serves_cid`
  (`player_api._character_dossier_impl` ~4606-4622, gated by `show_person`).
- No squire, no fostering, no companion role.

## The roles

All recorded with the EXISTING `serves_cid` column (no new column; one store) plus a role string in
`Character.roles` (a new `ROLE_CATALOG` entry where the role is new). Every pick is keyed (crc32 of the
world seed + cid), so a rebuilt world deals the same.

**The lady's chain** (who "the lady" is): the lord's wife → his mother → his eldest daughter aged 12+
→ his eldest sister at court → none.

1. **Lady-in-waiting** — serves the lady of the chain (`serves_cid`). If the chain is empty, she
   serves the eldest noble woman resident in the keep; if there is none, the quota is not filled for a
   NEW world (no ladies with nobody to wait on). A lady-in-waiting is EXEMPT from the noble attendant
   law (she is the attendant; she gets no handmaid).
2. **The officer's wife** — fills a lady-in-waiting place before a stranger is minted (the quota counts
   her); role `lady_in_waiting`, `serves_cid` = the lady. With no lady (the chain empty), role
   `keeper_of_linen` (new: "Keeper of the linen", workroom the linen/laundry room if the keep has one,
   else none), `serves_cid` empty.
3. **The officer's son**: aged 11-16 → offered FIRST to the noble attendant law as a **page** (the law
   picks him before a local recruit when one fits the charge's sex and age rules). Aged 17-21 →
   **squire** (new role "Squire", rank low, sleeps where pages sleep) serving a household knight
   (`serves_cid`; the knight with the fewest squires, keyed tie-break); no knight → the marshal. Under
   11 → no role (a child in his mother's charge).
4. **The officer's daughter**: aged 11-16 → offered first to the attendant law as a **handmaid** when a
   noble lady needs one. Otherwise, aged 7-16 → **companion** (new role "Companion", rank low) serving,
   in order: the lord's daughter nearest her age → the lady of the chain (a damsel of her chamber) →
   none, in which case she stays in her mother's charge (no role). Aged 17+ unmarried → a
   lady-in-waiting place if the lady exists, else no role.
5. Kin of the chaplain do not exist (celibate); kin of an officer hired from the liege's own family are
   the lord's kin and keep their noble standing — this spec does not touch them.

## Where the roles live

- **World gen**: `household_generator` (the catalog entries, the quota counting the officer's wife, the
  attendant law's candidate preference and the lady-in-waiting exemption) and wherever phase 2c homes
  the officer's kin. New worlds get it all.
- **Existing worlds**: a world doctor in `backend/db/world_doctors.py` (idempotent, runs at boot like
  the others) assigns mistresses to existing ladies-in-waiting and roles to existing officer kin by the
  same rules. It NEVER deletes or mints a soul and never removes an existing handmaid (an existing
  lady-in-waiting's handmaid keeps serving her; the exemption applies to new worlds).
- **Re-pointing** (one helper, `household_roles.reassign(conn, dead_or_departed_cid)`): when a mistress
  or a knight dies (`death_engine.kill`, after its own scrubbing) or a lady leaves the keep by marriage,
  every soul whose `serves_cid` was hers or his is re-pointed by the same chain; a companion whose
  charge is gone takes the next in her chain. Pages and handmaids keep whatever the attendant law does
  today (do not change it).
- **Schedule**: `schedule_model.castle_room_target` keys a lady-in-waiting, a companion and a squire to
  their charge (`serves_cid`) the way it keys a page and a handmaid, so she is in the lady's rooms in
  the lady's hours. Keeper of the linen works in her workroom.
- **Dossier**: the server's `serves` string becomes role-specific — "Lady-in-waiting to Lady X",
  "Companion to Lady Y", "Squire to Sir Z", "Page to Lord W", "Handmaid to Lady V", and the existing
  "Serves Lord X" for a councillor. The name is the charge's name as the lord knows it (the same
  name-knowledge mask the dossier already applies to a named person; a stranger reads "a lady of the
  house"). Same gate as today (`show_person`). An officer's household (an officer, his spouse, his
  children) shows a **"Gentle-born"** standing chip where a noble shows "Noble" — the dossier only; the
  prompts are not touched in this build (OPEN_ITEMS).

## Laws (every brief restates them)

Kuzu law 10 (every CREATE writes every STRING column; no new column here — `serves_cid` exists); no
`LIMIT 1` without `ORDER BY`; set difference in Python; keyed dice only; one store (`serves_cid` + roles,
nothing parallel); no prompt text changes; never mint HAS_MET; the minor fence is untouched (a child's
service role is not a bond).

## Verification

- `household_roles_probe` (offline, a fresh world copy + an existing world copy): every lady-in-waiting
  has a living mistress in the chain or the documented empty case; officer wives fill lady places
  first; a son 11-16 is a page before a local recruit; a squire serves a knight or the marshal; a
  companion's charge is the nearest-age daughter, else the lady; killing the mistress re-points her
  attendants; the doctor is idempotent (run twice = same graph); no soul minted or deleted by the
  doctor; the dossier `serves` strings.
- The user's hand-test: walk the keep in the afternoon — the ladies are with the lady; open the
  steward's wife's dossier.
