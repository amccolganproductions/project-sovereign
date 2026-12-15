# wg-tweaks — world-gen playtest fixes (2026-09-29)

User playtest of world ferncrossholt-bce629. Investigations by Gemini (six parallel read-only dispatches).

## T1 — Realm intro slide shows the counties it names (client + intro payload)
- `player_api._build_intro_slides`: the "realm" slide carries `county_id` (own) and `neighbour_ids` — the SAME neighbour list (same order, same [:6] cap) whose names the slide text was written from. The prompt dossier string must not change.
- `IntroSlide` type gets the two optional fields.
- OverworldTier exposes an intro focus API: switch to COUNTIES map mode, show county name labels ONLY for own + named neighbours, highlight their borders (own gold as now, neighbours a lighter ribbon), frame the camera to fit them. Clearing it restores the prior map mode and all labels, and disposes the intro meshes. The permanent home outline/seat ring/label are never touched.
- IntroSlideshow: entering the realm slide applies it; leaving the slide (next/back/skip/finish) clears it.

## T2 — Lover-child secret and memory prose (PROMPT WORK — Claude)
- `lover_child.SECRET_CHILD_SYSTEM` invites the model to invent where the child is kept, with an example role ("a shepherd's widow") — the no-example-lines law, and the invented place contradicts the engine (the child lives at the lord's seat). The prompt gets the child's REAL residence and the parents' faith.
- `edge_memory_engine` card passes only "Faith: <name>"; it gets the faith's moral/holy vocabulary (`religion_catalog.faith_moral_block`) so a pagan's memory has no sin/priests.

## T3 — Nobody loiters in the council hall; small children stay in the nursery
- `schedule_model.family_hour` 12-17 returns "council" (comment: THE ONE LINE THAT EMPTIED THE SOLAR — the solar holds one room). New: the family's afternoon is spread per soul across the day rooms the fort HAS (great_hall + LEISURE_ROLES present in the pools), hashed on the soul (a page hashes its owner, as now). Never back to the solar. Callers without pools get great_hall. The council hall is for councillors (advisor role, the sitting's summons) only.
- Children under NO_MEMORY_AGE (db/ages.py) never follow the family day: waking hours in the nursery pool if the fort has one, else their own bed room (the Children's Chamber). `castle_room_target` must stay a pure function shared by the live pass and the drama past-hour oracle, so ages reach it through the same pool-load both paths already make.

## T4 — Identical twins
- Per birth, each same-sex group of 2+ rolls ONCE on its own stream `twin:identical:<sorted ids>`; < 0.8 → identical.
- Identical: the followers' physique sheet is the anchor's (the lord when he is in the group, else the eldest/lowest id), written AFTER kin harmonisation so it cannot drift. Congenital look traits (Beautiful/Handsome, Ugly, Albino...) copy; afflictions (Blind, scars, lame...) do not.
- The first twin's finished prose goes to the second as canon (rule 7b) ONLY for identical twins; fraternal twins are described from their own sheets.
- Identical twins share the portrait seed (no per-soul face-sport for the follower).
- The body stream is FROZEN (physique_probe): no draw added to `physique:{cid}`.
- The identical flag persists on the soul.

## T5 — Lustful women show a low neckline
- Ragna: tabard (no neckline) over rubakha (no neckline) → only "close-fitted", and the painter's tail says "the shoulders covered by a linen chemise". Leofflaed: fur mantle over close-fitted rubakha.
- For a Lustful adult woman: the faith-essential coin does not force a faith garment that offers no low neckline when a general one does; a non-open-front over-layer with no neckline is not chosen when another candidate exists; `_ensure_cut` sets the low neck for a woman even when the garment is already close-fitted. Men unchanged (close fitting). Nobody else's roll moves.
- Painter (Claude): the anti-strap tail does not cover the shoulders when the garb is low-necked.

## T6 — Portrait eyes and makeup (PAINTER PROMPT — Claude)
- Blind: `_face_clause` drops "round clouded" (no "eyes" word) — the milky-white clouding must reach the opening subject phrase.
- Vampire (a hidden trait; hidden traits never reach the canvas): a narrow, deliberate exception — red eyes, user's request.
- Lustful: heavy makeup (kohl, rouge) as positive tokens; the negative is inert at CFG 1.

## Review decisions (Gemini adversarial review, 2026-09-29) — binding
1. T3: `build_castle_pools` stays a 2-tuple room loader (7 callers unpack it). `castle_room_target` gains an optional `age=None`; tick_engine passes the age it already computes (~:769-773), drama_engine passes `m.get("age")` where it reconstructs (~:1318, :1915). Callers without an age keep today's behaviour.
2. T3: `family_hour(hour, day_key)` keeps its signature and a real room-role answer for its six external callers (door_answer, idle_engine x2 (duty prose "by the {role}"), needs, sneak_state, main); the per-soul spread happens INSIDE `castle_room_target`, where cid and by_role exist. Its 12-17 answer for callers without pools becomes "great_hall" (not "council").
3. T3: the nursery rule is for INFANT_AGE <= age < NO_MEMORY_AGE only; infants stay in tick_engine's skip set. Fallback when the fort has no nursery: the child's own bed room ONLY if it is not a solar/lord's bedchamber (infants' beds sit in the mother's chamber) — else the great hall with the family. SLEEPS_AT re-anchoring at age 2 is OUT of scope (OPEN_ITEMS).
4. T4: in-play twin births (`lifecycle_engine._give_birth`, the `|t2` delivery) get the same identical roll and copy; level_up at age 2 must not re-roll a follower's looks apart from its anchor.
5. T4: the copy overwrites the follower's `rolled` and `skin_rolled` too and records `twin_anchor`; `harmonise_sheets` treats a follower as locked to its anchor on every pass (it runs at population_engine ~:5650, in _settle_lover_child ~:5879, and harmonise_skin_lines_db ~:5049).
6. T4: the flag persists INSIDE the `Character.physique` JSON (`twin_anchor: <anchor id>`) — no new column, no migration.
7. T4: `portrait.dynasty_seed` (and portrait_engine ~:676) return the anchor's seed for a follower — founder twins (no graph parents) and the face-sport roll included.
8. T1: the realm slide follows interior spotlights, so it arrives via an async `goto('overworld', ...)`. The focus rides the TierParams (`introRealmFocus: {countyId, neighbourIds}`) and OverworldTier applies it at the END of create (after its own default map-mode apply and camera focus); when already in the overworld, IntroSlideshow calls the live tier's method. Clearing works from either path.
9. T1: ids are LocationNode ids — `county_id` = the capital LocationNode id (`cap["id"]`), `neighbour_ids` = `r["capital"]["id"]` for the SAME neighbour rows, same [:6]. `realm["neighbours"]` stays a list of strings (the dossier text must not change).
10. T1: a frozen intro payload (GameState.intro_payload, older worlds) lacks the ids — no ids, no focus; today's view.
11. T5: `_ensure_cut` for an adult woman sets the low neck even when the garment is already close-fitted (the early return at ~:859 skipped it).
12. T5: the faith coin in `_tiered` is ALWAYS drawn; for a Lustful adult woman whose faith tier offers no low neckline while the general tier does, the general tier is used. An OPTIONAL over-garment that is not open-front and offers no neckline (tabard) is not worn by a Lustful adult woman at all — if it is the only candidate, the slot stays empty.
