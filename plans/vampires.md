# Vampires — thirst, the bite, the sun, the ageless body (2026-09-29)

User ask: "flesh out the vampire a tiny bit — a thirsty trait, a bite action for both players and NPCs".
Today `Vampire` is a hidden scandalous trait (traits.json :64/:112/:202) with no mechanics.

User decisions (binding; the second message REPLACES the earlier "turning only by a separate choice" deed):
- Vampires do not physically AGE; they have the STRONG trait; OUTDOORS BY DAY they get an ILLNESS trait.
- A bite is one of three, the biter's pick: TURN (the victim becomes a vampire), DRAIN (the victim survives, with an illness debuff for a day), KILL.
- Biting ANOTHER VAMPIRE only drains them (no kill, no turn).
- A CONSENSUAL bite (paired deed, like a kiss): no debuff, no crime.
- A NEW vampire is berserk for the first week (Lunatic, as a temp trait).
- A SEEN bite: the Vampire secret is exposed to witnesses AND it is a crime.
- It needs decent PROMPTS: the idle engine (NPC vampires), world gen (enrichment of vampire souls), dialogue, the player's line editor.

Laws: prose never changes the world (deeds are chips/acts, docs/deed_channel_contract.md); `crime_actions.murder` is the ONE death gate; needs columns go in `schema.POST_BIRTH_MIGRATIONS`; hidden traits reach the client only for the PLAYER's own soul; EVERY model-facing string is ORCHESTRATOR TEXT (builders leave a minimal factual placeholder constant marked `# ORCHESTRATOR TEXT` and list it); no new rng draw in an existing stream (physique_probe freezes the body stream).

One module `db/vampire.py` owns: `is_vampire(hidden_traits)`, `make_vampire(conn, cid, now_min, *, fresh)` (the ONE turning door: hidden trait Vampire, physical trait Strong (drop Frail-type conflicts), `turned_age` into the physique JSON, thirst seeded, and when `fresh` the 7-day Lunatic temp trait), `apparent_age(cid/rec, true_age)`.

## V1 — The body: ageless, Strong, the sun
- `turned_age` lives in the `Character.physique` JSON (like `twin_anchor`). Forge vampires: `turned_age = min(age, 18 + draw(0..17))` on their OWN stream `vampire:turned:{cid}`; turned in play: their age that day.
- Every AGE-DRIVEN look reads the apparent age: the portrait's painted age, physique's age-dependent words (greying, weathered, sagging), the description prose's age. Natural death of old age skips vampires (lifecycle). The dossier's "Aged N" stays the true age (a clue for the sharp-eyed — flag to the user).
- Forge: a soul dealt Vampire goes through `make_vampire(fresh=False)` (Strong + turned_age), not just the token.
- Sun: a vampire OUTDOORS in DAYLIGHT (world_clock.daylight; outdoors = fort grounds node, courtyard/outdoor posts, the road while travelling) gets a `Sun-sick` illness temp trait (lasting until a few hours after they are back indoors / dusk) — for NPCs and the player. NPC vampires' castle schedule keeps them indoors by day (castle_room_target: an outdoor target for a vampire in daylight → great hall / own chamber).

## V2 — Thirst (needs)
- `needs.py`: a 7th need `thirst`, present ONLY for vampires (read() returns None for mortals, as `love` does for children); full→empty in ~72 h; LEAGUE_FORCE["thirst"] = 34; activate/activate_player seed it; `feed(conn, cid, amount, now_min)` refills; daily_pass: thirst 0 → health loss (floor).
- Every loop over `_needs.NEEDS` (challenge._in_good_fettle, dumps, editor state) skips a None bar.
- `schema.POST_BIRTH_MIGRATIONS`: thirst columns with DEFAULTs.
- Player: needs dump / player_needs / line_editor carry thirst; HUDBar shows a 7th bar only when non-null; the HUD learns `is_vampire` for the PLAYER only.

## V3 — The bite: one resolution, the player's doors
- `crime_actions.bite(conn, biter, target, kind, room_id, now_min, events_out, blocked=None, willing=False)` — the ONE bite resolution. kind ∈ drain | kill | turn.
  - target is a vampire → forced to drain; the target's thirst drops by what was taken; no illness.
  - drain: biter thirst +70; victim health −15 (floor) and a `Drained` illness temp trait for 1 day (none if willing).
  - kill: biter thirst → 100; the victim dies through `crime_actions.murder` (the death gate).
  - turn: biter thirst +40; victim → `vampire.make_vampire(fresh=True)`.
  - EVERY bite (willing ones and vampire-on-vampire included; user 2026-09-29): the victim gets `Wounded` for 3 days (4320 min), `source="bite"`, `detail="a bite at the throat"`. The dialogue card (soul.py ~:298, today a generic "painful injury ... agony") shows the detail when present, so the soul speaks of a torn throat, not of agony in general. Bite wounds are EXEMPT from the untreated-wound fatality roll (temp_traits_engine ~:238) — a love-bite does not kill by infection (orchestrator default, user may reverse).
  - The victim's long_term memory (no LLM): awake → names the biter and what was done; asleep → wakes marked, the biter unknown (turn/drain).
- In a parley: Attempt tile `bite` (folioDeeds) with the three stakes drain / kill / turn, shown ONLY to a vampire player; dice via `challenge.CHALLENGE_RULES["bite"]` (hostile, might-like; asleep/restrained = easy); `parley_turn._settle_bite` → crime_actions.bite (victim never in `blocked`; company is).
- Out of a parley: right-click "Feed on them" (InteriorTier, underhanded group beside "Draw steel on them"), vampire player only, a submenu drain / kill / turn → `/api/crime/bite`.

## V4 — The consensual bite
- A paired deed `offer_neck`, built like the kiss (offer → reply_to_offer): a vampire asks to drink, or a soul offers their neck to a vampire. Accepted → crime_actions.bite(willing=True, kind=drain or turn — the offer names which): no dice, no debuff, no crime, no exposure beyond the partner (KNOWS_FACT on the Vampire secret for them), a small opinion gain. Player and NPC both (deed_menu acts).

## V5 — Seen, known, tried
- An unwilling bite seen by anyone in sight (sneak_state.catch_sneaker, kind 'biting') → each witness learns the Vampire secret (secret_store.add_knower + familiarity KNOWS_FACT) and a hue is raised as murder's is; the victim, if awake, knows too.
- `justice_model.CRIMES["bite"]` — a real crime kind (penalties between theft and murder); a witnessed or victim-named bite opens a case; kill is murder (as now); turn is a bite.
- The exposed secret travels by the existing gossip path.

## V6 — NPC vampires
- idle_engine: intent `feed` in INTENTS and the static schema; `_needs_forced_lane` forces `feed` below the thirst force line (vampires only); prey = a sleeping or lone soul in reach at night (bespoke picker; `_seekable` untouched); kind: drain by default, turn/kill by nature (orchestrator decides the rule); resolution through crime_actions.bite. A Lunatic fresh vampire feeds recklessly (no lone/asleep requirement). The PLAYER is never bitten headless — it becomes an approach parley.
- In a parley a vampire NPC's structured `acts` may include `bite` (deed_menu variant, reach-gated) and `offer_neck`; the player as victim of an unwilling NPC bite: drain or turn only — never kill (the player never dies headless of an NPC act).

## V7 — Prompts (ORCHESTRATOR)
- idle engine: a vampire soul's nature and thirst band in its state; the `feed` intent's guidance.
- world gen: enrichment of a vampire soul (its secret, its memories, its description) knows what it is, and its apparent age.
- dialogue: a vampire NPC knows its nature, its thirst, the sun; victims remember.
- the player's line editor: a parched vampire player.

## Review decisions (Gemini, 2026-09-29) — binding
R1. `NEEDS` stays the six mortal needs; `VAMPIRE_NEEDS = ("thirst",)` beside it. Every existing loop over NEEDS is untouched (challenge._in_good_fettle, needs ~:872-884 banking, ~:926-929 NEED_TRAITS indexing). Thirst has its own read/decay/feed functions and joins the needs DUMP only for a vampire.
R2. No temp-trait expiry hook exists (expired entries are silently filtered, temp_traits_engine ~:236) and the player's temp traits never tick there (~:207). Turning is IMMEDIATE (the bite's `turn`). Anything with an end date is checked by `vampire.daily_pass` / a pulse check, never by expiry.
R3. The berserk week: `Lunatic` is stamped into `visible_traits` (mien, dress lapses and dialogue personality read only permanent traits — main.py ~:7003, portrait ~:287) with `blood_mad_until` recorded in the physique JSON; `vampire.daily_pass` removes it after 7 days unless the soul was Lunatic before turning (`was_lunatic` recorded).
R4. Apparent age is substituted in TWO choke points: `physique.describe_physique` (~:2584) and `portrait.compose` (~:1281), from `turned_age` in the physique JSON (`vampire.apparent_age`).
R5. Old age: the lifecycle daily census (~:249-254) skips vampires (no old-age death, no age illness).
R6. Consensual feeding is two handshake verbs: `offer_neck` (a mortal offers to a vampire) and `ask_drink` (a vampire asks a mortal) — contact_engine.HANDSHAKE_WHATS, dialogue_actions._OFFER_WHATS (~:725), deed_menu.OFFER_WHATS (~:83), ONE_TURN_VERBS; intercepted at the head of handshake ~:371 into `crime_actions.bite(willing=True, kind="drain")` BEFORE any pose begins. A willing bite is always a drain (no illness, but Wounded — below).
R7. The room payload's `player` gets `is_vampire` (main.py ~:16140-16160) — the right-click menu reads `roster.player.is_vampire`.
R8. `Tile` (folioDeeds ~:16) gets an optional predicate; DialoguePanel (~:2349) filters ATTEMPT_TILES by it (bite shown only to a vampire player).
R9. `justice_model.CRIMES["bite"]`: class "blood", court "shire", bot 240, wite 480, oaths 5, word "drawing of blood".
R10. `crime_actions.bite` tests the room's bystanders AND the conscious victim as witnesses (sneak_state.catch_sneaker, kind 'biting'); secret_store.add_knower is in-memory only — a load/add/`secret_store.write` wrapper persists it; plus familiarity's reveal for KNOWS_FACT.
R11. familiarity.disclosed_items (~:252-257) fails OPEN on a paraphrase mismatch — "Vampire" is never disclosed by that fail-open path; only a KNOWS_FACT naming the Vampire secret shows it.
R12. The forced `feed` lane resolves its prey BEFORE `_execute` (the forced lane passes target None today, ~:7184) with a bespoke picker that sees sleeping souls (`_seekable` hides them, ~:1748 — untouched).
R13. `castle_room_target` gains `is_vampire=False`; tick_engine passes it (pre-fetched hidden traits); in daylight an outdoor target becomes indoors.
R14. `turned_age` from `random.Random(f"vampire:turned:{cid}")`, outside roll_physique (the frozen body stream).
R15 (user, 2026-09-29): EVERY bite — willing and vampire-on-vampire included — gives the victim `Wounded` for 3 days (4320 min), `source="bite"`, `detail="a bite at the throat"`; the temp card shows the detail; bite wounds are exempt from the untreated-wound fatality roll.

## Contracts between builders (names are binding)
- `db/vampire.py` (builder C): `is_vampire(hidden_traits) -> bool`; `make_vampire(conn, cid, now_min, *, fresh: bool, turned_age=None)` — the ONE turning door (hidden trait Vampire; physical trait Strong, removing Frail/Weak-type conflicts; `turned_age` (default: true age that day) into physique JSON; thirst seeded via `needs.set_thirst(conn, cid, 50, now_min)` when fresh, 100 otherwise; fresh → Lunatic + `blood_mad_until`/`was_lunatic` per R3); `apparent_age(physique, true_age) -> int`; `daily_pass(conn, now_min)` (R3 clean-up; builder A adds the sun later).
- `needs` (builder B): `thirst_level(conn_or_row, cid, now_min) -> int|None` (None for mortals); `set_thirst(conn, cid, value, now_min)`; `feed(conn, cid, delta, now_min)` (delta may be negative — a drained vampire); `THIRST_FORCE = 34`.
- `crime_actions.bite(conn, biter_id, target_id, kind, room_id, now_min, events_out, blocked=None, willing=False) -> dict` (builder C) — kind "drain"|"kill"|"turn"; returns {"ok", "kind" (after forcing), "died", "turned", "witnesses", "reason"}. Refuses "kill" when the target is the player and the biter is an NPC; forces "drain" on a vampire target and when willing.
- `BackendAPI.ts` is builder E's ONLY: it adds `is_vampire?` to the room payload player and PlayerHud player, the needs type's `thirst?`, and `crimeBite(targetId, kind)`. Anyone else needing a type lists it under Blockers.
- Every model-facing string: a placeholder constant marked `# ORCHESTRATOR TEXT` (listed in the summary). The orchestrator writes them after.

## Builders
- A (after T4 lands): vampire.apparent_age wiring in physique.describe_physique + portrait.compose; lifecycle census skip; schedule_model is_vampire daylight redirect + tick_engine passing it; sun-sickness (tick_engine/travel) calling vampire.daily_pass's sibling; world-gen: a soul dealt Vampire goes through make_vampire(fresh=False, turned_age from R14) (generator/population_engine).
- B: needs thirst (R1), schema POST_BIRTH_MIGRATIONS, player_needs, player_api needs dump + HUD is_vampire, line_editor state, HUDBar 7th bar.
- C: db/vampire.py, crime_actions.bite (+ R10, R15), justice_model (R9), secret_store wrapper, familiarity (R11), sneak_state 'biting', temp_traits_engine (R15 fatality exemption + detail on the card).
- D: challenge.CHALLENGE_RULES["bite"] (stakes drain/kill/turn), parley_turn._settle_bite, handshake/contact_engine/dialogue_actions/deed_menu (R6 verbs; the NPC `bite` act variant for vampire NPCs; execute_structured routing), folioDeeds + DialoguePanel (R8).
- E: main.py (/api/crime/bite, room payload is_vampire), BackendAPI.ts, InteriorTier right-click "Feed on them" (drain / kill / turn submenu), idle_engine (`feed` intent, forced lane R12, prey picker, never the player headless → approach parley).

## V8 — Balance for NPC vampires (user 2026-09-29: "I don't want the AI to kill off the whole household in quick succession") — proposed, user may tune
Baseline: drain (+70) from the force line (34) refills; decay 72 h → one feed per ~2 days per vampire.
G1. An NPC vampire kills at most once per 30 days (per-vampire cooldown, in the physique JSON or a column); otherwise the kill becomes a drain.
G2. Per castle: at most one NPC-bite death per 14 days, however many vampires live there.
G3. Prey already Wounded/Drained by a bite, or under 50 health, is skipped.
G4. Turning: one per NPC vampire per 60 days; never while the vampire is in its own berserk week; a world cap — vampires never exceed 2% of the living population.
G5. A berserk (Lunatic) newborn NPC feeds recklessly but only drains.
G6. A vampire seen biting in the last 7 days takes only sleepers.
The PLAYER is exempt from all of G1-G6. All six are named constants.
Verification: a scenario run (scenario_harness, world copy, 1-2 NPC vampires, ~14 in-game days) with a table of bites / kills / turnings / witnesses / cases for the user.

## V9 — Every bite rolls; failure costs a day (user, 2026-09-29)
User: "every route should have a chance of succeeding and starts a parley anyway, even if done through the right click, just so there is a description of what happens, e.g. success or not, whether they saw it was you or not. For the idle engine, it should be similar. ... give them a one day cooldown on a failure, same for player." Decisions: NPC-NPC bites open a scene ONLY if the player is there (else silent: memories, wounds, witnesses); difficulties stay as they are (BITE_STAKES drain average / turn hard / kill very_hard; might mods; sleeper with nobody awake = automatic; in arms +20; vampire target -25).
- ONE roll for every unwilling bite: challenge.roll_challenge(ctype "bite", the stake's tier) — the parley Attempt already does; the right-click, the idle engine (model-chosen and forced) and an NPC's in-parley `bite` act now do too. Bands: success = the chosen kind; partial success = a drain only; partial/full failure = no bite, the victim remembers the attempt (knows who if they identify the biter), a sting as violence has.
- FAILURE COOLDOWN: a failed unwilling bite (partial or full failure) bars that biter from ANY unwilling bite for 24 game hours — player and NPC alike (a stamp in the physique JSON, `bite_fail_until`; the player's tile and menu entry show it barred; the server refuses).
- RIGHT-CLICK "Feed on them": opens (or joins) a parley with the target with the Bite attempt armed at the chosen stake and sent at once (an empty send is a silent deed), so the roll, the outcome and the NPC's reply play out in the parley like the Attempt chip. A target asleep with nobody awake: no parley can open with a sleeper — the direct path stays, automatic success, but it returns a narration line of what happened (fixed narration, not a soul's voice).
- IDLE ENGINE: `_execute_feed` rolls; when the PLAYER is in the room, the outcome plays as a short watched NPC scene between biter and victim seeded with the outcome as its premise (npc_scene; the premise text is ORCHESTRATOR TEXT); otherwise silent. The player as target: still never headless (approach -> parley), and in the parley the NPC's `bite` act ROLLS (the NPC attempt dice path, not a direct crime_actions.bite).
