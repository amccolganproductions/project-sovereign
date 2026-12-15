# Clothes as values, garments as items — the plan (user-approved 2026-09-28)

## User decisions (binding)
- Clothing becomes STRUCTURED VALUES; the prose `Character.clothing` is DERIVED from them.
- Period: the 14th century (1300–1400) for everyone. The old deliberately-Tudor noble look
  (commit ae234c7: boned bodices, farthingales, slashed doublets) is retired.
- The catalogue must be COMPREHENSIVE (men, women, children, infants; every station; clergy of
  EVERY faith in `db/religion_catalog.py`; soldiers; servants and livery; mourning; night and
  undress; wearing nothing). Garment ids are stable: they will become 3D asset keys.
- Every person OWNS a wardrobe. NO ONE owns everything, and the poor never own the finest.
- GARMENTS ARE ITEMS: an `ItemNode` per garment, owned through `OWNS_ITEM`, so theft,
  planting, inheritance and (next epic) buying already work.
- Where kept: the owner's own chamber (its chest). A valet or page can pack garments to carry
  on a journey.
- The player dresses with chips: **Dress** (a slot-by-slot picker of what he owns and can
  reach), **Undress** (everything off, anywhere, in public too), **Dress again** (put back what he
  took off). NPCs get matching `dress` / `undress` acts over their own reachable wardrobe; the
  free-text `change_clothing` key and `extract_player_clothing_change` are removed.
- RECOGNITION: a person wearing a DISTINCTIVE garment that someone present owns: that owner's
  prompt says "{name} is wearing your {garment}." Distinctive = dyed (not a natural/undyed
  shade), or trimmed, or patterned, or a fabric of tier 2+. Plain undyed wool is never recognised.
- Buying (tailor/draper/mercer, the trade counter) is the NEXT epic — not this one. Sumptuary
  scandal is later still.
- The user will REROLL the world after this lands; old worlds still migrate via a doctor.

## Excluded on purpose
- The "judenhut" (a humiliation imposed on Jews by law) is NOT in the catalogue. Faith dress
  is each faith's own dress, never a mark imposed on it.
- No age term anywhere near violence (unrelated, but restated: this project never makes harm
  to children easier).

## Shape
- `backend/db/outfit_catalogue.py` — DATA: `SLOTS` (layer order), `CATALOGUE` (gid → slot,
  who-tags: sex / age band / station / faith / role, params with allowed values, allowed
  fabrics), `FABRICS`, `DYES`, `TRIMS` (each with a tier 0–4 and the words the prose uses),
  `SUMPTUARY` (station → max fabric / dye / trim tier), `WARDROBE_SIZE` (station → min/max
  count), `PRICE` (tier-based pence, for ItemNode.value).
  Start from the spike `spikes/mannequin/outfit_values.py` + the historian review (below).
- `backend/db/outfit_values.py` — LOGIC: `roll_worn(soul, rng)`, `roll_wardrobe(soul, rng)`
  (includes the worn set, capped by WARDROBE_SIZE, sumptuary-filtered, faith/role/sex/age
  filtered), `describe_outfit(worn)` (the derived sentence — orchestrator reviews its wording),
  `garment_phrase(inst)` (short noun phrase, e.g. an ItemNode name), `is_distinctive(inst)`.
  Seeded like physique: its own rng stream per soul (`outfit:{cid}`), deterministic.
- Storage:
  - `Character.outfit STRING` (JSON): `{"worn": {slot: instance}, "last": {...} | null,
    "minted": bool}`. An instance carries `item_id` once the wardrobe is minted.
  - Garment `ItemNode`: `name` = garment phrase, `value` = price in pence,
    `blob` = `{"kind": "garment", "values": {...}, "kept": "<room id>" | "carried" | "worn",
    "carrier": "<cid>" | null}`. Ownership = `OWNS_ITEM` (unchanged meaning).
  - ONE writer: `outfit_store.wear(conn, cid, worn)` writes `Character.outfit` AND the derived
    `Character.clothing` together (text == canvas; commit 03a3e2b's law). Nothing else may
    SET `c.clothing`.
- LAZY WARDROBE: at birth only the WORN values are rolled (cheap). `wardrobe.ensure(conn, cid)`
  mints the ItemNodes (worn set + the rest) the first time the wardrobe matters (a dress deed,
  a chest opened, packing, a theft). Deterministic from the seed, so it is the same whenever
  it happens. Mint in one pass with no DDL inside (Kuzu law).
- Chamber: the owner's home chamber (use the existing homes/bed resolver — find it, do not
  invent one); none → "carried".
- Migration: new columns in `schema.POST_BIRTH_MIGRATIONS` + birth schema; WORLD_REVISION 3 → 4
  with a MIGRATION doctor that rolls worn values for every living soul lacking them and
  re-derives `clothing`. (NB: the castle-grammar epic had planned to take revision 4 — it now
  takes 5; note it in the doctor's comment.)
- Retire the LLM as clothing author: world-gen / enrichment / population prompts stop asking for
  clothing (their prompt text is the orchestrator's to edit — the builder lists every site and
  the exact key/line, the orchestrator edits), and births roll values instead.
  `portrait.ensure_outfits` / `curated_garb` → read the values (the painter keeps reading the
  derived `Character.clothing`).
- Ageing: `level_up` swaps swaddling → child's frock → adult wear through `wear()` + a wardrobe
  re-roll at the thresholds (use `db/ages.py`).
- Station for dress: `outfit_store.station_of` must know every faith's clergy titles
  (`religion_catalog`), which it does not today (Imam, Rabbi, Perfect…).

## Review decisions (Gemini adversarial review, 2026-09-28 — binding amendments)
1. GARMENTS STAY OUT OF THE OTHER ITEM SYSTEMS. Every reader of `OWNS_ITEM` gets a garment
   filter unless named otherwise here:
   - `inventory_api._items_of` (the satchel) — filtered; AND its starter-kit test
     (`_ensure_starter_kit`, ~:94) must ignore garments, or a minted wardrobe permanently denies
     the lord his starter kit (signet, purse, knife, keys, map).
   - `trade_engine` counter_view / `_offer_for` / `sell` — garments are not sellable and not
     listed until the buying epic.
   - `player_api` dossier "Possessions you know of" (~:3340) — filtered.
   - `crime_actions.plant_item` — a garment may be planted only if it is `kept == "carried"` and
     not worn; planting sets its carrier.
   - `death_engine` inheritance (~:778) — garments DO pass to the heir (the user was promised
     this), EXCEPT the WORN set, which is buried with the dead (delete the worn items). Batch
     the moves (one query per edge kind, not per item).
   Put the filter in ONE helper (e.g. `outfit_store.GARMENT_FILTER` / a function) — never a
   string pasted into eight queries.
2. THE ONE WRITER. All eight current writers of `c.clothing` go through `outfit_store.wear()`
   or are removed: `deed_engine.py:~1343` (removed with its prompt key), `main.py:~18643`
   (the listener, deleted), `parley_turn.py:~2781` (`change_clothing` → the `dress` act, phase
   2), `player_api.py:~5115` (`/api/player/outfit`), `level_up.py:~141` (and its
   `ensure_outfits` call ~:136), `population_engine.py:~4413` (the lord's attendant),
   `portrait.py:~1050` (`ensure_outfits` must no longer write clothing), `main.py:~10861`
   (enrichment's Cypher must no longer SET clothing). A probe greps: zero `SET c.clothing`
   outside `wear()`.
3. THE CHAMBER is the soul's `SLEEPS_AT` room (`sleep_assign.py`; queried with `ORDER BY r.id
   LIMIT 1`). Resolver `outfit_store.wardrobe_home(conn, cid)`: dead → never mint; no edge but
   in a structure → run the existing sleep assignment and re-query; travelling (the edge is
   deleted on departure, `noble_travel.py:~596`) → the journey's origin keep bed; truly
   homeless/vagrant → the wardrobe clamps to 1–2 pieces, `kept: "carried"`. Dormitory
   servants share a room — fine (their chests are communal).
4. MIGRATION: the roller is BOTH a BIRTH doctor (runs in the forge before `stamp_current`, so a
   rerolled world is dressed) AND a MIGRATION doctor at revision 4 (old worlds). Per-row
   auto-commit writes like `physique.ensure_facial_hair`. `Character.outfit` AND
   `ItemNode.blob` go into the base schema AND `POST_BIRTH_MIGRATIONS` (blob exists today only
   as ad-hoc ALTERs in light_kit/post_engine).
5. RECOGNITION: built in `run_dialogue_generation`'s body block right after BODIES AROUND YOU;
   the wearer is named AS THE SPEAKER KNOWS THEM (`name_knowledge.perceived_player` /
   `perceived_npc`); never for a hidden (sneaking) wearer or in pitch dark. Wording is the
   orchestrator's (the builder leaves a marked placeholder function).
6. SMALL ONES:
   - `Character.outfit` keeps `station` and `descriptor` (derived from the worn set in
     `wear()`): `name_knowledge` and `sneak_state` read them for disguise and witnesses.
   - SLOTS ARE 1:1 (a picker can map slot → item): `under`, `body`, `armour`, `over`,
     `outer`, `head_under` (coif, arming cap, wimple), `head`, `legs`, `limb_armour` (a
     harness piece-set with params), `feet`, `girdle`, `blade`, `purse`, `hanging` (keys,
     paternoster, badge).
   - WORN item ids are deterministic and stamped AT BIRTH (e.g. `gar_<cid>_<slot>_<n>`); the
     lazy mint creates those exact items, never re-rolls the worn set.
   - Age comes from `c.dob` and the game date via `db/ages.py` (there is no age column).
   - `outfit_store.station_of` learns every faith's clergy titles from `religion_catalog`.

## The wardrobe UI (user-approved mockups, 2026-09-28: https://claude.ai/artifact/YMuiJgZ1UngWoCbsk86SvR)
The folio's look (the parley window's gilt frame, Cormorant SC headings, the dark leather
ground, right-edge panel at right: 11px). Four surfaces:
- A. THE WARDROBE (your chamber): a Dress | Pack for the road switch. Left: "On you now", one
  row per place, a silhouette in the garment's colour + the place's PLAIN name + the garment.
  Right: what you own for the chosen place — each card: silhouette (dye colour), PERIOD NAME
  first, the plain GLOSS in italics, then fabric · trim · cut; a tag: "worn now" / "chosen" /
  "in the chest" / "packed with <page>" (greyed, not selectable) / "at home" (greyed); a
  "No <place>" option. Under it, "As others will see you": the derived sentence for the chosen
  set. Buttons: Undress, Dress again (disabled until something was taken off), Put these on.
  Soft notes (never blocks) for odd choices, e.g. women's dress on a man, nothing under armour.
- B. PACK FOR THE ROAD (a page or valet present): the chest | the saddle-roll (capacity 6, a
  pip bar); what you wear always travels; the roll goes where the page goes.
- C. IN A PARLEY: the Do drawer gains Dress / Undress / Dress again tiles; they arm chips like
  any deed; Undress in company asks "Undress here, before <names>?" (Not here / Undress);
  Dress opens the wardrobe over the parley limited to what is worn, carried or reachable.
- D. SOMEONE ELSE'S CHEST (phase 3): a red-framed panel "<Name>'s chest", a theft warning
  naming who watches, each piece tagged "she would know it anywhere" (distinctive) or
  "plain: it could be anyone's"; Take; Close the lid.
PLACE LABELS (UI only; slot ids unchanged): shirt "Shirt or shift", smallclothes "Underwear",
body "Main garment", armour "Armour", over "Over the top", outer "Cloak or coat", head_under
"Cap or veil", head "Hat or hood", legs "Legs", limb_armour "Leg armour", feet "Shoes",
girdle/blade/purse/hanging grouped as "Belt and gear". Each place has a one-line explanation.
CATALOGUE gains `gloss` (a plain one-line description) and `shape` (one of ~20 silhouette
kinds: fitted, gown, short, shirt, braies, cloak, hooded cloak, kirtle, sideless, veil, hood,
hat, cap, hose, shoe, boot, girdle, blade, purse, armour...). The client draws the silhouette
from `shape` filled with the dye colour.

## Phases (builders)
1. **Values** — catalogue, logic, storage, one writer, lazy mint, migration + doctor, birth
   roll, LLM retired as author (sites listed for the orchestrator), ageing, station_of faith
   clergy, painter/dossier still reading the derived text. Probe: determinism, sumptuary
   (no commoner ever gets tier-3 cloth in 2000 rolls), wardrobe never the whole catalogue,
   faith/sex/age filters, describe_outfit shapes (incl. nothing worn, underwear only),
   the doctor, the mint (items + OWNS_ITEM + kept), one-writer (grep: no other SET c.clothing).
2. **Dressing** — player chips (Dress picker by slot over reachable owned garments; Undress;
   Dress again) in the folio's Do drawer + the keyword nudge; token `{verb:"dress", worn:{slot:
   item_id|null}}` / `{verb:"undress"}` / `{verb:"redress"}` executed in
   `_execute_player_tokens`; NPC `dress` / `undress` acts in the grammar (enum of the speaker's
   reachable garment aliases per slot) replacing `change_clothing`; delete
   `extract_player_clothing_change` and deed_engine's clothing key; `/api/player/outfit` and
   `OutfitPicker.ts` → values; the valet's "Help me dress" → the same picker; a history beat
   when someone dresses or undresses (wording the orchestrator's).
3. **Reach** — the valet/page packs a travel bundle (kept "carried", carrier = the valet);
   taking garments from another's chamber chest = theft through the existing theft path;
   the RECOGNITION line in the NPC prompt (wording the orchestrator's); inheritance verified.

## Historian review (Gemini, 2026-09-28) — the additions to make, by slot
UNDER: shirt, chemise, braies, breast band, arming gambeson (under armour), hair shirt, and
"bare" (nothing). BODY: doublet/pourpoint, peasant tunic, child's frock, cassock, alb; faith
dress — Muslim thobe, Norse kyrtill, Tengri deel, Slavic rubakha, Cathar black robe (and
Jewish, Orthodox dress: check the faiths list). OVER: closed surcoat, tabard, livery tabard,
cyclas, coat of plates, brigandine, breastplate, chasuble, work apron, jubba, Norse apron
dress, poneva, shaman coat. OUTER: gardecorps, cope, rason, mourning cloak, fur mantle. HEAD:
bascinet, kettle hat, great helm, arming cap, bycocket, straw hat, liripipe hood, crispinette,
barbe, mitre, priest's cap, klobuk, turban, kam hat, soroka, nightcap, plus coif, veil,
wimple, fillet, barbette as needed (NOT the judenhut). LEGS: stockings, joined hose, mail
chausses, greaves, poleyns. FEET: poulaines, pattens, turnshoes, riding boots, sabatons,
babouche, lapti, gutul. BELT (a list, several at once): girdle, purse/pouch, eating knife,
ballock and rondel daggers, paternoster, keys, knightly belt, baldric, livery badge.
Corrections: cotehardie sleeves tippet/buttoned, dagged trim, calf length; houppelande for all
ranks with bagpipe/funnel sleeves; kirtle ankle length, no ermine on a kirtle; hauberk is an
OVER layer (on a gambeson), haubergeon length; jupon dagged/heraldic; shoe toe lengths;
cloth-of-gold is a WEAVE (fabric) not a dye; linen "dyes" become shades (chalk white, natural
ecru); black split (sheep black t1, raven black t3); add brazilwood red, archil violet,
saffron; fabrics add fustian, worsted, russet, leather, canvas, damask, cloth-of-gold; mail
is an armour material, not a fabric.
