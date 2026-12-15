# Vampire Span Autonomy & Fledgling Blood-Madness — Epic Plan

**Date:** 2026-12-13  
**Source:** Frosthold Chronicle playtest (`frosthold-486096`), Ledger **#21** (Span-time Fledgling Blood-Madness) & **#28** (Span-time NPC Vampire Autonomy)  
**Open Item:** `OI-4858` in `docs/OPEN_ITEMS.md`  
**Status:** Build-ready specification (user-approved decisions & adversarial review fixes locked)

---

## 1. Problem Statement

Three interlocking gaps break vampire gameplay across both **Span** (`POST /api/span/step`) and **Week-1 live play**:

1. **Blood-mad week is toothless in both live play and Span (#21):**
   - `vampire.make_vampire(..., fresh=True)` stamps `blood_mad_until = now_min + 7*1440`, adds `Lunatic`, and seeds `THIRST_FRESH = 50`. At standard `3.33/day` decay (`720h` full→empty), thirst only falls `50 → 26.7` across all 7 days — never reaching `"parched"` (`< 25`) or `"ravenous"` (`< 10`).
   - In **live play**, `_thirst_stirs` (`< 25`), `_thirst_wakes` (`<= 10`), and `_feed_reckless` (`Lunatic` + `ravenous`) never fire during Week 1, `blood_mad_until` is never read as an impulse, Hour-0 `vampire.state_lines` appends `STATE_FED` (*"You have fed, and for now the thirst is quiet."*), and Days 1–7 tell the LLM *"A faint thirst... it can wait for a better hour."*
   - In **Span**, spanning 7+ days lets `vampire.daily_pass` (`lifecycle_engine.py:426`) silently strip `blood_mad_until`/`Lunatic` with zero frenzy incidents, wakes, keep bites, or household whispers.
2. **Span-time NPC vampires are magically refilled instead of truly hunting (#28):**
   - `span_engine._span_npc_vampire_feed` (`span_engine.py:2824-2856`, called at `:3152`) currently refills anchored non-prisoner NPC vampires `+70` thirst out of thin air whenever `lvl <= 20..39` — with zero victims, wounds, witnesses, deeds, or cases (and silently feeds free blood-mad fledglings too).
   - Meanwhile `needs.daily_pass` (`needs.py:1387`) returns early on `if SPAN_SUSPEND: return` before `_thirst_daily` (`:1430`), so celled vampires at thirst `0` never suffer starvation HP loss during Span.
3. **Missing live & Span vampire-to-vampire blood-sharing + permanent arrest tyranny:**
   - Six barriers block a player sire from offering blood willingly to a fledgling in live play (`handshake.feeding_open`, `deed_menu.py`, `folioDeeds.ts`, missing sire-exposure on turning, and `vampire_parley_probe.py` pins).
   - Locking an innocent freshly turned fledgling in a dungeon cell via `dungeon.arrest` triggers permanent court/vassal/kin tyranny and a 90-day `unjust_arrest` gossip wave that does not lift when freed.
   - `crime_actions.bite` has no donor floor on vampire-to-vampire drain, always applies `Wounded`, and leaves willing `bite` deeds with `crime_key=""` which accidentally falls back to secular sev-7 `bite` across `deeds.press` (`deeds.py:5767`), `cases_api.py:387,1411`, `deeds_api.py:1434`, `justice_api.py:940`, `justice_engine.py:1043`, `matter_post.py:1354`, and `dungeon.py:3341,3408`.

**Explicit non-goal:** Zero 3D bite or neck-offer animations, poses, clips, or VFX exist today (`handshake.py:894-896,1661-1707`, `parley_turn.py:2081-2086`, `game/src/render/people/catalog.ts:60-113`, `emote_table.json`), and **none are added in this epic** (prose/UI/wound-card only).

---

## 2. Verified Codebase Facts

- **`backend/db/vampire.py`:** `VAMPIRE="Vampire"` (`:39`), `LUNATIC="Lunatic"` (`:41`), `BLOOD_MAD_DAYS=7` (`:42`), `BLOOD_MAD_KEY="blood_mad_until"` (`:45`), `SIRE_CID_KEY="sire_cid"` (`:47`), `THIRST_FRESH=50` (`:58`), `THIRST_SETTLED=100` (`:59`), `TURNED_BY_KEY="turned_by"` (`:61`), `STATE_FRESH` (`:83-86`), `STATE_FED` (`:92`), `secret_knowers` (`:225-276`), `state_lines(...)` (`:279-324`), `sire_info(conn, cid)` (`:327-359`), `awaken_dormant_due(conn, now_min)` (`:387-413`; turns age-14 dormant bloodlines `fresh=True, inherited=True, sire_cid=None`), `make_vampire(conn, cid, now_min, *, fresh, turned_age=None, turned_by=None, sire_cid=None, inherited=False)` (`:416-517`), `daily_pass(conn, now_min)` (`:520-557`, called from `lifecycle_engine.py:426`).
- **`backend/db/needs.py`:** `THIRST_FULL_HOURS=720` (`:429`), `THIRST_RATE=100.0/720` (`:431`), `THIRST_DANGER_AT=25` (`:432`), `THIRST_FORCE=10` (`:433`), `THIRST_STARVE_HEALTH=3` (`:434`), `THIRST_BANDS=(("sated",50),("thirsting",25),("parched",10),("ravenous",0))` (`:436-437`).
  - **Reader API:** `needs.read(conn, cid, now_min)` (`:318-327`) returns ONLY `{"energy": int}` or `None`. **Thirst MUST be read via `needs.thirst_level(conn_or_row, cid, now_min)` (`:491-506`)**, which is decoupled from `needs_live` (and returns stored flat `100` when `need_thirst_at <= 0`). `set_thirst` (`:521`), `feed` (`:531`), `_bank_thirst` (`:573`), `_thirst_daily` (`:583`), `daily_pass` (`:1365-1433`, early-returns on `if SPAN_SUSPEND: return` at `:1387`).
- **`backend/db/vampire_balance.py`:** `PREY_MIN_HEALTH=50` (`:20`), `TURN_MIN_TRUST=70` (`:21`), `TURN_MIN_OPINION=70` (`:22`), `KILL_DISLIKE_OPINION=-25` (`:23`), `is_berserk` (`:66`), `kill_block` (`:83`), `can_turn_target` (`:92`), `allowed_kind` (`:113`), `prey_block` (`:131`), `heat_active` (`:178`; live `crime_actions._hue` + DB `CaseNode` in `fort_id`/`county_id`), `target_regard` (`:224`), `willing_partner` (`:264`), `guard_kind` (`:299`), `unfit_prey` (`:315`), `note_bite` (`:341`).
- **`backend/db/crime_actions.py`:** `BITE_DRAIN_THIRST=70` (`:2041`), `BITE_TURN_THIRST=40` (`:2043`), `BITE_WOUND_SOURCE="bite"` (`:2048`), `_bite_locations` (`:2097-2116`; falls back to stale `main.character_locations` if `locations=None`!), `_expose_vampire` (`:2200-2256`), `bite(conn, biter_id, target_id, kind, room_id, now_min, events_out, blocked=None, willing=False, locations=None, victim_asleep=None)` (`:2411-2782`), `attempt_bite(...)` (`:2903-2973`; non-combat roll — returns `escalate_fight` flag without starting a live fight; `challenge._mod_violence` at `challenge.py:909-937` checks `verb_law._asleep` + `body_truth.resolve_room`).
- **`backend/db/idle_engine.py`:** `_FEED_CRUEL=frozenset({"Cruel","Sadistic"})` (`:19451`, `"Cruel"` absent from `traits.json`; `"Callous"` exists), `_FEED_GENTLE=frozenset({"Compassionate","Kind"})` (`:19452`), `_feed_kind` (`:19456-19492`), `_feed_reckless` (`:19495-19509`), `_thirst_wakes` (`:19512`), `_thirst_stirs` (`:19528-19552`), `_pick_willing_partner` (`:19624`), `_pick_prey` (`:19686-19798`), `_execute_feed` (`:19827`), `_feed_forced` (`:20039`), `FEED_CHOICE_TEXT` (`:5062-5064`).
- **`backend/db/handshake.py`, `deed_menu.py`, `presence_payload.py`, `game/src/ui/folioDeeds.ts`:** `knows_vampire` (`handshake.py:1596-1636`), `feeding_open` (`handshake.py:1639-1658`), `_settle_feeding` (`handshake.py:1661-1707`), `deed_menu.py:1520-1524`, `presence_payload.py:186-210`, `folioDeeds.ts:214-218`.
- **`backend/db/justice_model.py`, `justice_engine.py`, `deeds.py`, `cases_api.py`, `deeds_api.py`, `justice_api.py`, `matter_post.py`, `church_court.py`, `virtues.py`:** `CRIMES` (`justice_model.py:92-173`, `CHURCH_CLASS="church"` `:233`), `justice_engine._church_court_holds` (`:2650-2652`), `justice_engine.court_for` (`:2658`), `justice_engine.open_inquiry` (`:1043`), `deeds.law_of` (`deeds.py:423-478`), `deeds.press` (`deeds.py:5726-5825`, fallback bug `:5767`), `cases_api.py:387,1411`, `deeds_api.py:1434`, `justice_api.py:940`, `matter_post.py:1354`, `church_court.py:70` (`CHURCH_PENANCE_D`), `virtues.deed_virtues_for` (`virtues.py:289-290`: willing `bite` already returns `((), ("Zealous",))`). **6 probes hard-pin `len(deed_catalog.CATALOG) == 165`** (`esteem_probe.py:76`, `deed_reaction_probe.py:209`, `war_sabotage_probe.py:159`, `hunts_probe.py:170`, `living_keepers_pilgrims_probe.py:266`, `living_outlaws_maritime_probe.py:308`) — do NOT add a new deed kind.
- **`backend/db/dungeon.py`, `summons.py`, `word_spread.py`, `household_generator.py`:** `capture(conn, cid, captor_top, day, cause, ...)` (`dungeon.py:566`; **no `place=` kwarg** — auto-cells at player keep, leaves `place="seat"` for AI captors), `release` (`:756-807`), `room_overrides` (`:849-861`), `set_place` (`:874-907`), `rec_of(conn, cid, captor_cid="", adopt=True)` (`:2334-2355`), `_gaoler_of` (`:2800-2808`), `_lawful_arrest_cause` (`:3341,3408`), `arrest` (`:3527-3590`, saves at `:3548` before `:3565-3586`; calls `summons.on_unjust_arrest` `summons.py:88-94`). `word_spread.py` query sites: `_DEED_Q_BASE` (`:320`), `tell_odds` (`:610`), `carry` (`:1657`), `_pick_up` (`:1798`). `household_generator.ROLE_CATALOG` (`:62-221`) real keys: `guard`, `guard_sergeant`, `chambermaid`, `hall_servant`, `handmaid`, `page`, `steward`, `chamberlain`, `butler`, `laundress`. Note: prisoners are anchored `LOCATED_IN` the keep `Structure`, NOT the cell `Room` (`dungeon.py:540`).
- **`backend/db/word.py`, `tick_engine.py`, `span_engine.py`, `span_pursuits.py`, `game/src/ui/span/SpanBook.ts`:**
  - `word._FIRST_SUBJECT_IS_ACCUSED` (`word.py:115-118`), `word.send_word` (`:764-924`; `:862` drops word if `room_id` matches stale `main.character_locations[pid]`), `word.span_tell_due` (`:2133-2261`).
  - `tick_engine._run_day_passes_impl` (`tick_engine.py:4399-5020`; `lifecycle_engine.daily_pass` at `:4419`, `needs.daily_pass` at `:4474`, `off_screen_engine.daily_pass` at `:4819`).
  - `span_engine.py`: `DEFAULT_WAKES` (`:16`), `WAKE_LABELS` (`:29`), `_lord_abroad` (`:1458`), `begin` (`:1608`), `_check_wakes_after_day` (`:2033-2291`; `lord_dead` `:2036-2042`, `vampire_thirst` `:2044-2053`, Sections 1–6 `:2059-2291`, `cur_prisoner` `:2245`), `_finish` (`:2483`), `_span_npc_vampire_feed` (`:2824-2856`, called at `:3152`), `_pass_one_day` (`:2859-3013`, calls `run_day_passes` at `:2902`), `step` (`:3016`, headline append `:3218-3224`), `run_to_birthday` (`:3406-3555`, calls `_pass_one_day` at `:3476`).
  - `span_pursuits.build_chronicle_sections` (`span_pursuits.py:3179-3238`).
  - `SpanBook.ts`: `PLAIN_WAKES` (`:199-202`), `wakeTitle` (`:269-294`), `wakeIcon` (`:296-318`), `awaitWake` (`:1580-1660`).

---

## 3. Locked Design Specification

### 3.1 Week-1 Blood-Madness: Thirst Math, Live Autonomy & Prompts

1. **Lower fresh thirst + Week-1 3x burn (`vampire.py`, `needs.py`):**
   - Lower `vampire.THIRST_FRESH` from `50` to **`20`** (starts `"parched"` immediately; zero probes pin `THIRST_FRESH == 50`).
   - Add `BLOOD_MAD_THIRST_MULT = 3.0` in `needs.py` (`10.0 pts/day` total = base `3.333/day` + `6.667/day` extra while `blood_mad_until > now_min`; base settled `THIRST_FULL_HOURS = 720` is untouched, preserving `needs_probe`, `thirst_probe`, `vitals_endeavours_probe`, `vampire_night_probe`).
   - Implement exact piecewise integration in `needs.thirst_level(conn_or_row, cid, now_min)`:
     - `_thirst_row` and `_thirst_daily` include `c.physique` in their existing query (zero extra DB queries; hand-built probe dicts lacking `"physique"` default `until = 0` → bit-for-bit identical settled math).
     - For `at > 0` and `elapsed = max(0, now_i - at)`:
       `mad_min = max(0, min(now_i, until) - at)` if `until > at` else `0`;
       `spent = THIRST_RATE * (mad_min * BLOOD_MAD_THIRST_MULT + (elapsed - mad_min)) / 60.0`.
   - **Banking on expiry (`vampire.daily_pass`):** Before popping `BLOOD_MAD_KEY` from `c.physique` (`vampire.py:543`), call `needs._bank_thirst(conn, cid, now_min)` so Week-1 burn up to `until` is persisted and never retroactively erased.
   - **Resulting Week-1 cadence:** Turned at `thirst = 20` (`parched`) → hits `THIRST_FORCE = 10` at **+24h (Day 1)** → hits `0` (`ravenous`) at **+48h (Day 2)** if unfed. Locking a fledgling in a cell for 7 days requires ~2 sire blood-sharing visits (e.g. Day 1–2 and Day 4–5).
2. **Hidden true sire tracking & no-oracle Day-8 guard (`vampire.py`, `crime_actions.py`):**
   - Add `TRUE_SIRE_CID_KEY = "true_sire_cid"` in `vampire.py` and accept `true_sire_cid=None` in `make_vampire(...)`.
   - `crime_actions.bite(..., kind="turn")` ALWAYS passes `true_sire_cid=biter_id` (via `inspect.signature(_vamp.make_vampire)` guard for worktree isolation) even when the victim was asleep, hooded, or in the dark, while keeping `sire_cid` / `turned_by` strictly gated on `awake and known` so a victim never magically learns an unseen sire's name.
   - `crime_actions.bite(..., kind="turn")` also calls `_expose_vampire(conn, target_id, biter_id, now_min, via="saw")` so the sire immediately knows their turned fledgling is a vampire.
   - **No-oracle Day-8 guard (`vampire.secret_knowers`, `vampire.py:225-276`):** Exclude `true_sire = sheet.get(TRUE_SIRE_CID_KEY)` from `secret_knowers(conn, cid)` whenever `true_sire` is set, `sheet.get(SIRE_CID_KEY) != true_sire`, AND `not handshake.knows_vampire(conn, cid, true_sire)` — preventing an asleep/masked fledgling's Day-8 `state_lines` from leaking `"{biter_name} already knows what you are"` until the sire reveals themselves.
3. **Live play frenzy parity (`idle_engine.py`):**
   - Fix `_FEED_CRUEL = frozenset({"Callous", "Cruel", "Sadistic"})` (keeps `"Cruel"` so `vampire_feed_probe.py:107` stays green while matching real `traits.json` `"Callous"`) and keep `_FEED_GENTLE = frozenset({"Compassionate", "Kind"})`.
   - Extend `_feed_reckless(traits, thirst, *, berserk=False)` (2-arg probe-compatible with `vampire_feed_probe.py:343-349`): when `berserk=True`, return `True` whenever `thirst_band(thirst) in ("parched", "ravenous")` (`thirst < 25`); when `berserk=False`, preserve exact existing `"Lunatic" in traits and thirst_band(thirst) == "ravenous"` behavior. Pass `berserk=vampire_balance.is_berserk(phys, now_min)` from `_execute_feed` and `_feed_forced`.
   - In `_thirst_stirs` (`idle_engine.py:19528-19552`): also return `True` at night when `vampire_balance.is_berserk(phys, now_min)` and `thirst < 50` (settled `vampire_night_probe.py` has no `blood_mad_until` → 0 breakage).
4. **Week-1 blood-mad prompt wording (`vampire.py:83-92, 279-304`) — LLM Prompt Law check:**
   - Keep `idle_engine.FEED_CHOICE_TEXT` (`idle_engine.py:5062-5064`) **verbatim** (pinned by `vampire_feed_probe.py:90-92,487-491` and `idle_render_probe.py:66,141`).
   - In `vampire.state_lines`: during `blood_mad_until` (`left > 0`), suppress `STATE_FED` while `thirst is None or thirst < 70` (eliminating Hour-0 `thirst=20` and single-share `thirst=50` contradictions while preserving the 2026-09-29 regression guard in `vampire.py:88-91` for a fledgling who just fed to `>= 70`).
   - **Proposed exact `STATE_FRESH` (2 short sentences, zero quoted examples, zero parrotable quirky words, describes state & habit only):**
     > `"You were made a vampire {days}{by}; daylight sickens you outdoors, and in this first week the new hunger crowds out prudence. Your self-control is thin, and you are driven to feed recklessly rather than hold back."`
   - Confirmed: **zero** probes pin `STATE_FRESH`, `STATE_FED`, or `state_lines`.

---

### 3.2 Blood-Sharing Contract, Live Parley/UI & Pressable `blood_rite` Church Crime

1. **Lossy blood-sharing math & refusal feedback (`crime_actions.py`, `handshake.py`):**
   - Constants in `crime_actions.py`: `SHARE_DONOR_COST = 35`, `SHARE_RECIPIENT_GAIN = 30`, `SHARE_DONOR_FLOOR = 55` (strictly lossy: `-5` net per share eliminates perpetual-motion blood loops; donor stays safely above `THIRST_DANGER_AT = 25`).
   - In `crime_actions.bite(...)` when `willing=True and target_vampire`:
     - **Check donor floor BEFORE `_room_seers`** (right after `:2483`): read `donor_lvl = needs.thirst_level(conn, target_id, int(now_min))`. If `donor_lvl is None or donor_lvl < SHARE_DONOR_FLOOR`, return `_fail("not enough blood to spare", kind)` immediately.
     - In `handshake._settle_feeding` (`handshake.py:1693-1695`): when `(res or {}).get("reason") == "not enough blood to spare"`, emit a clear factual line `f"*{donor_nm} has too little blood to spare for {recip_nm}.*"` instead of generic `not_known`.
     - Apply `needs.feed(conn, target_id, -SHARE_DONOR_COST, int(now_min), kind="drain")` and `needs.feed(conn, biter_id, SHARE_RECIPIENT_GAIN, int(now_min), kind="drain")`.
     - **Suppress `Wounded` & `Drained`** ONLY when `willing and target_vampire` (willing mortal bites and unwilling vampire bites still apply Sev-1 `Wounded`, keeping `vampire_bite_probe.py:325,354` green).
     - **Unwilling vampire drain floor guard:** when `not willing and target_vampire`, clamp `taken = min(BITE_DRAIN_THIRST, donor_lvl)` if `donor_lvl is not None` else `BITE_DRAIN_THIRST` so draining an empty vampire creates no free blood.
     - **Exposure & Deed (no auto-CaseNode):** record `Deed(kind="bite", biter_id, partner_ids=[target_id], place_id=room_id or "", minute=int(now_min), crime_key=None, facts=["willing", "secret", "blood_share"])` — **reuses `kind="bite"` so `len(deed_catalog.CATALOG)` stays `165`**. Expose `biter_id` and `target_id` to each other, and for every bystander `obs` in `seers` check **`_identifies(conn, obs["cid"], biter_id, ...)` and `_identifies(conn, obs["cid"], target_id, ...)` SEPARATELY** so a masked/hooded vampire is never leaked to a witness who only recognized their partner. No automatic `CaseNode` is minted.
2. **Pressable low-severity church crime `blood_rite` & shared `effective_crime_key` (`justice_model.py`, `deeds.py`, `cases_api.py`, `deeds_api.py`, `justice_api.py`, `justice_engine.py`, `matter_post.py`, `dungeon.py`):**
   - Add to `justice_model.CRIMES`:
     `"blood_rite": {"class": "church", "bot": 0, "wite": 120, "oaths": 2, "severity": 3, "word": "unholy blood-drinking"}` (`severity >= 2` preserves `wrongs_probe.py:242-247`; `church_court.py:70` maps sev 3 → `72d` penance automatically via `justice_engine._church_court_holds:2650-2652` and `court_for:2658`).
   - In `deeds.law_of` (`deeds.py:442`), BEFORE `if fam_crime:` (`:444`):
     if `kind == "bite" and "willing" in facts`:
       if `"blood_share"` in facts: `_rid, strict = county_law(conn, county_id); return ("blood_rite", "church") if strict else ("", "")`
       else: return `("", "")` (willing mortal bites stay non-criminal).
   - **Shared `deeds.effective_crime_key(deed)` helper (`deeds.py`) — fixes ALL 7 falsy-`""` fallback sites:**
     - Returns `""` when `deed.get("kind") == "bite" and "willing" in (deed.get("facts") or ()) and not deed.get("crime_key")`; else `deed.get("crime_key") or KINDS.get(deed.get("kind") or "", ("", ""))[1]`.
     - Wire into all 7 fallback sites so tolerant-county willing blood-shares and mortal willing bites NEVER fall back to secular sev-7 `bite` or grant lawful arrest:
       - Builder B: `deeds.py:5767` (`press`), `cases_api.py:387,1411`, `deeds_api.py:1434`, `justice_api.py:940`, `justice_engine.py:1043` (`open_inquiry`), `matter_post.py:1354`.
       - Builder C: `dungeon.py:3341,3408` (`_lawful_arrest_cause`, guarded with `hasattr(deeds, "effective_crime_key")`).
   - Note: `virtues.deed_virtues_for("bite", ["willing", ...])` (`virtues.py:289-290`) already returns `((), ("Zealous",))`, and `_expose_vampire` on an identifying bystander also teaches the vampire `concealment` deed (sev-8 `heresy` in strict faiths) as in existing willing-bite rules.
3. **Live parley & UI unlocking (`handshake.py`, `deed_menu.py`, `presence_payload.py`, `folioDeeds.ts`, `vampire_parley_probe.py`):**
   - `handshake.knows_vampire(conn, viewer, subject)` (`:1596-1636`): add fail-soft sire fallback — if `subject`'s `physique` has `sire_cid == viewer` or `"true_sire_cid" == viewer` (literal fallback for worktree isolation), return `True` (covers existing pre-patch saves like Frosthold alongside `_expose_vampire` on new turnings; does not affect `vampire_parley_probe` `d4`/`d5`).
   - `handshake.feeding_open(conn, verb, offerer, answerer)` (`:1639-1658`):
     - `ask_drink`: `a_v and (not b_v or knows_vampire(conn, a_id, b_id))` (vampire may ask any mortal, or a known vampire to share blood).
     - `offer_neck`: `b_v and knows_vampire(conn, a_id, b_id)` (removes `not a_v` so a vampire sire may offer her throat to a known vampire fledgling!).
   - `deed_menu.py:1520-1524`: change `elif not speaker_vampire and _hs_v.feeding_open(...)` to an independent `if _hs_v.feeding_open(conn, "offer_neck", speaker, rec):` so vampire NPCs can both `ask_drink` and `offer_neck`.
   - `presence_payload.py:206-208`: already calls `handshake.knows_vampire(conn, pid, rn["id"])` unconditionally — verify only.
   - `game/src/ui/folioDeeds.ts:216-217`: change `offer_neck` predicate from `show: (c) => !c.playerVampire && c.knownVampire` to `show: (c) => c.knownVampire`. (Player lord holds castle keys via `door_locks.py:300-310` and steps inside the cell to share blood in the same room.)
   - Update `backend/db/vampire_parley_probe.py` (`c6`, `d6`/`d7`, `e4`) to assert vampire-to-vampire sharing works when known (and stays shut when unknown).

---

### 3.3 Reversible Arrest Tyranny (`dungeon.py`, `word_spread.py`)

Keep `dungeon.arrest(..., lawful=False)` tyrannical **at arrest** (preserving `plot_counterplay_probe.py` C.9–C.12 & `case_summons_probe.py`), and lift tyranny globally **only on genuine release**:

1. **`dungeon.arrest` (`dungeon.py:3542-3590`):**
   - Capture `unjust_did = summons.on_unjust_arrest(...)` at `:3565`.
   - Collect the exact sorted `kin_cids` and `court_cids` receiving `ARREST_TYRANNY_KIN_*` / `ARREST_TYRANNY_COURT_*` bumps (`:3569-3586`).
   - **Save ordering fix:** Because `save_state(conn, st)` currently runs at `:3548` *before* `:3565-3586`, write `rec["tyranny"] = {"captor": captor_cid, "unjust_deed": unjust_did or "", "kin": kin_cids, "court": court_cids}` and call `save_state(conn, st)` **AFTER** `:3586`.
2. **`dungeon.release` (`dungeon.py:756-807`):**
   - **Anti-exploit gate:** Reverse tyranny & absolve `unjust_arrest` **STRICTLY when `how in ("freed", "released", "acquitted", "pardoned")`** (NEVER on `"ransomed"`, `"banished"`, `"concubine"`, `"price"`, `"recruit"`, `"escaped"`, `"hostage_term"` — preventing arrest-and-extort tyranny laundering!).
   - When gated and `tyr = rec.get("tyranny")` is present with `tyr.get("captor")`:
     - Reverse recorded bumps on still-living characters: kin (`-ARREST_TYRANNY_KIN_OPINION`, `-ARREST_TYRANNY_KIN_TRUST`), court/vassals (`-ARREST_TYRANNY_COURT_OPINION`, `-ARREST_TYRANNY_COURT_TRUST`, `-ARREST_TYRANNY_COURT_FEAR`).
     - If `tyr.get("unjust_deed")`: call `deeds.set_outcome(conn, tyr["unjust_deed"], "released", absolved=True, absolved_by=tyr["captor"])` (immediately clears from `deeds.infamy` and open wrongs).
   - Victim retains personal memory (`mem_arrest_*`) and personal opinion/trust feelings; `_vacate_council` remains as-is.
3. **`word_spread.py` (all 4 Cypher `WHERE` sites):**
   - Add `AND NOT (d.kind = 'unjust_arrest' AND coalesce(d.absolved, false) = true)` to `_DEED_Q_BASE` (`:320`), `tell_odds` (`:610`), `carry` (`:1657`), AND `_pick_up` (`:1798`). Zero effect on any other deed kind or gossip probe.

---

### 3.4 New Module: `backend/db/vampire_span.py` (Line Budget: ≤ 380 lines)

Pure Python, deterministic (`zlib.crc32` keyed on `(cid, day_ord, ...)`), zero LLM calls, Kuzu-safe (no correlated `EXISTS{}`, every `LIMIT 1` has `ORDER BY`, uses `dungeon.rec_of(conn, cid, adopt=False)` — never cached `dungeon.confined`).

**Public contract (locked for parallel Builders D & E):**
```python
def daily_pass(conn, day_ord, events=None, *, is_span=False, allow_wakes=False, skip_fort=None) -> dict: ...
def drain_pending_wakes(conn, day_ord, *, hard=None) -> list[dict]: ...
def clear_pending_wakes(conn) -> None: ...
```

**Execution flow per day `d` (`for d in range(cursor + 1, day_ord + 1)`, clamped by `CATCHUP_MAX_DAYS = 14`; `cursor == 0` starts at `day_ord - 1`; replay-idempotent via `GameState.vampire_span_state["last_day"] >= day_ord`):**

- **Preceding-night timestamps:**
  - General frenzy/feeding window: `night_min(cid, d) = (d - 1) * 1440 + 19 * 60 + (crc32(f"vspan_t|{cid}|{d}") % (10 * 60))` (19:00–05:00 preceding night — strictly `<= landing_min` 08:00 so `word.span_tell_due` delivers same morning).
  - **Settled / heat-cautious sleeper window (`22:00..04:59`):** `(d - 1) * 1440 + 22 * 60 + (crc32(f"vspan_sl|{cid}|{d}") % (7 * 60))` so `verb_law._asleep(conn, target_id, night_min)` matches true night sleep hours (`challenge._mod_violence:909-937` returns awake at 19:00–21:59).
- **Single sorted vampire query:**
  `MATCH (c:Character) WHERE 'Vampire' IN coalesce(c.hidden_traits, []) AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles, c.physique, c.visible_traits, coalesce(c.need_thirst, 100), coalesce(c.need_thirst_at, 0), coalesce(c.health, 100) ORDER BY c.id`.
  Skip player (`"Player" in roles` or `cid == pid`) and travelling riders (`noble_travel.away_cids` / `schedule_model._journey_of`).
- **Confinement & fort lookup:** Read `rec = dungeon.rec_of(conn, cid, adopt=False)` + `is_held = bool(dungeon.edge_of(conn, cid))`.
  - Fort = `rec["fort"]` if `rec.get("fort")` else `post_engine.place_of_char(conn, cid)` (fallback `location_chain.fort_of_location`).
  - If `skip_fort` is set and `fort_id == skip_fort`: skip (live `idle_engine` owns the player's current fort on live midnight).
  - **AI-imprisoned (`is_held` with `place not in ("cell", "house")`, e.g. `place == "seat"`):** treated as contained/exempt from Span hunting (still subject to Span starvation HP toll if `thirst == 0`).
- **Synthetic night-schedule `locations` map per fort:**
  - NEVER pass `locations=None` to `crime_actions.bite` / `attempt_bite` (prevents reading stale `main.character_locations` or racing foreground ticks).
  - Build `{m_cid: room_id}` from DB `SLEEPS_AT` + `dungeon.room_overrides(conn, fort_id)` + night `castle_activity` (fallback to a keep `Room` or `fort_id` itself on unmaterialized AI forts), placing `biter_id` in `target_room`, and **excluding `pid`** so a Spanning player is never a phantom room witness.
- **Unwilling bite resolution (non-combat, `challenge._mod_violence`-safe):**
  - Compute `asleep = verb_law._asleep(conn, target_id, night_min)`.
  - On **unmaterialized AI forts** with no `Room` (`room_id == fort_id`) where `asleep` is True and no awake bystander shares `room_id`, call `crime_actions.bite(conn, cid, target_id, kind, room_id, night_min, events_out, willing=False, locations=synth_locs, victim_asleep=True)` directly (so remote sleepers don't wrongly fail due to missing bed furniture in `body_truth.resolve_room`).
  - Otherwise call `crime_actions.attempt_bite(conn, cid, target_id, kind, room_id, night_min, events_out, locations=synth_locs, victim_asleep=asleep, salt=f"vspan|{d}")` (auto-succeeds on lone sleepers, rolls challenge on awake prey without starting live `fight_api` combat) and call `vampire_balance.note_bite(conn, cid, res, night_min)` on landed bites.
- **Common prey safety fences (shared by Week-1 & settled hunting):** Exclude `cid`, `pid` (**NEVER bite player headless**), dead, `is_placeholder`, minors (`age is None or age < ages.ADULT_AGE`), other vampires, journey riders, `vampire_balance.unfit_prey(conn, cids, night_min)`, and celled prisoners (except cellmates sharing `rec["room"]`).
- **No-oracle lord-knowledge helper:** `player_knows_fledgling(conn, pid, cid, sire_id) = bool(pid and (sire_id == pid or (vampire.is_vampire_cid(conn, pid) and handshake.knows_vampire(conn, pid, cid))))` (used to gate sire-specific soft wakes and keep hard wakes/whispers oracle-free for unknowing/mortal lords).

#### A. Blood-Mad Fledglings (`blood_mad_until > night_min`, including age-14 dormant awakenings)
1. **Locked in a dungeon cell (`place == "cell"`):**
   - **Shared cellmate check (OI-4859 parity):** Find valid mortal prisoners sharing `rec["room"]`. If any exist, roll frenzy bite (`p = 0.55 + (0.20 if thirst <= 25 else 0.0)`) against a mortal cellmate (`kind="drain"`), emitting a `word.send_word` whisper + hard `fledgling_frenzy` wake (if in `player_seat` & `allow_wakes`, using non-oracle `ref=target_id` and neutral text if unseen & not `player_knows_fledgling`).
   - **Solitary cell (no mortal cellmates):** `hall_bite_p = 0.0`.
     - **NPC sire care:** Check `sire_id = sheet.get("true_sire_cid") or sheet.get("sire_cid")`. If `sire_id` is a living non-player vampire in the same fort (not confined in a cell) with live `needs.thirst_level(conn, sire_id, night_min) >= 60` and fledgling `thirst < 35`, resolve `crime_actions.bite(conn, cid, sire_id, "drain", cell_room, night_min, [], willing=True, locations={cid: cell_room, sire_id: cell_room})` (`-35 / +30` lossy share).
     - **Cell clamour (2-day cooldown per `cid` in `vampire_span_state["clamour_day"]`):** Roll `p = 0.20 + (0.15 if thirst <= 25 else 0.0)`. On hit in `player_seat`: find `gaoler = dungeon._gaoler_of(conn, fort_id)` (fallback steward/guard `!= cid`), bump `FEAR_OF(gaoler -> cid) +2` via `drama_engine._bump_edge` (when `gaoler` exists), and emit `word.send_word(..., facts=[...], subjects=[cid], origin_id=fort_id, room_id=None, bearer=gaoler_or_fallback, scope=word.HOUSEHOLD, kind="vampire_frenzy", at_minute=night_min)` — no secret oracle!
     - **Player-sire starving soft wake (strictly gated, no oracle):** ONLY if `allow_wakes` AND `fort_id == player_seat` AND `player_knows_fledgling(conn, pid, cid, sire_id)` AND live `thirst <= needs.THIRST_FORCE` (`10`): queue soft wake `{"day": d, "cid": cid, "ref": cid, "kind": "fledgling_frenzy", "hard": False, "stage": "empty" if thirst == 0 else "force", "text": "..."}`. (An unknowing/mortal lord gets only the non-oracle gaoler clamour whisper.)
2. **House arrest (`place == "house"`):**
   - Roll `p = 0.35 + (0.15 if thirst <= 35 else 0.0)`.
   - Target pool restricted by **real `ROLE_CATALOG` role keys (`household_generator.py:62-221`)**:
     `HOUSE_ARREST_PREY_ROLES = frozenset({"guard", "guard_sergeant", "chambermaid", "hall_servant", "handmaid", "page", "steward", "chamberlain", "butler", "laundress"})`.
   - Resolve `kind="drain"` via non-combat `attempt_bite` (`G5_berserk_drains`). On landed or missed awake lunge in `player_seat`: emit `word.send_word` + queue hard `fledgling_frenzy` wake (`hard=True`, oracle-safe `ref` & text).
3. **Free in the keep/hall:**
   - Roll `p = 0.55 + (0.20 if thirst <= 35 else 0.0)`.
   - Target pool: any valid adult mortal in `fort_id` (prefers lone/sleeping servants & courtiers). If **zero** valid mortal prey exist in `player_seat` and `thirst <= 25` (never bite player headless!), queue hard `fledgling_frenzy` wake (if `player_knows_fledgling`: warns she is prowling the empty hall; else neutral non-oracle warning of wild raving in the empty halls with `ref=cid` only if known else `""`).
   - Resolve `kind="drain"` via non-combat `attempt_bite`. On landed or missed awake lunge in `player_seat`:
     - Emit household whisper via `word.send_word(..., facts=[...], subjects=[target_id] if unseen else [cid, target_id], origin_id=fort_id, room_id=None, bearer=non_fledgling_bearer, scope=word.HOUSEHOLD, kind="vampire_frenzy", urgent=True, at_minute=night_min)` — uses `word.tok(target_id)` (never names biter on unseen bites, never picks fledgling as bearer!).
     - If `allow_wakes` and `fort_id == player_seat`: queue hard `fledgling_frenzy` wake (`hard=True`). When the bite was unseen AND `not player_knows_fledgling(conn, pid, cid, sire_id)`, set `ref=target_id` and strictly non-oracle factual text (*"A household soul was found pale and marked at the throat in the night."* — never naming `cid` or `"vampire"`/`"fledgling"`!).

#### B. Settled NPC Vampire Autonomy (#28 — non-berserk, not confined/imprisoned)
- **Scope:** Vampires in the player's fort PLUS all already-anchored vampires (`need_thirst_at > 0`). (Unanchored distant forge vampires with `need_thirst_at == 0` stay dormant as today.)
- **Fresh thirst re-read:** Re-read live `thirst = needs.thirst_level(conn, cid, night_min)` (never stale start-of-day `row_dict` — a sire who just shared `-35` blood in Step A may now qualify to hunt!).
- **Hunger trigger:** Hunt when `thirst <= 40` (or `thirst <= 25` while `vampire_balance.heat_active(conn, cid, fort_id, night_min)` is truthy).
- **Target & kind selection (natural caution, zero cooldown timers):**
  - If `traits & {"Compassionate", "Kind"}` and a `vampire_balance.willing_partner(conn, cid, cand)` exists in `fort_id`, resolve willing drain via `crime_actions.bite(..., "drain", ..., willing=True, locations=synth_locs)`.
  - Otherwise pick valid adult mortal prey in `fort_id` using the `22:00..04:59` sleeper window (under `heat_active`, sleeping prey only; otherwise prefer sleepers).
  - **Off-screen peasant/traveller fallback:** ONLY when `fort_id != player_seat` and `not is_held` and zero named valid mortal prey exist in `fort_id` → quiet `needs.feed(conn, cid, 70, night_min, kind="drain")` so remote vampires in empty villages don't inexplicably starve.
  - **Kind selection (matches live `idle_engine._feed_kind`):** default `"drain"`; `"kill"` when (`thirst < 10` OR `traits & {"Callous", "Cruel", "Sadistic"}` OR `regard["rival"]` OR `regard["opinion"] <= KILL_DISLIKE_OPINION`); `"turn"` ONLY on non-player NPC when `can_turn_target` passes and deterministic roll `h01 < 0.05`; always pass through `vampire_balance.guard_kind(...)` before resolving.

#### C. Span Starvation HP Toll (Post-Day-7 & Unfed Celled Vampires)
- ONLY when `is_span=True` (`needs.SPAN_SUSPEND == True`, where `needs.daily_pass` skips `_thirst_daily`): after Steps A & B, **re-read live `needs.thirst_level(conn, cid, night_min)`** (never stale start-of-day `row_dict`, so vampires who fed or received blood in Steps A/B are never falsely penalized!). For every living anchored non-player vampire still at `thirst == 0`, call `needs._health_drop(conn, cid, needs.THIRST_STARVE_HEALTH, now_min=night_min, fatal_cause="starved of blood")`.
- No default NPC wake for post-Day-7 settled celled vampires (existing `kin_death` wakes if close kin dies; general circle near-death wake deferred to new Open Item).

---

### 3.5 Tick, Span, Wake & Chronicle Wiring

1. **Single hook point (`backend/tick_engine.py:4415`):**
   - Call `vampire_span.daily_pass(_conn, day_ord, events, is_span=is_span, allow_wakes=allow_wakes, skip_fort=skip_fort)` (guarded with `try/except ImportError` for worktree isolation) inside `_run_day_passes_impl` **immediately BEFORE `lifecycle_engine.daily_pass` (`:4419`)** so Day-7 blood-madness rolls before `vampire.daily_pass` (`lifecycle_engine.py:426`) strips `blood_mad_until` and before `justice_engine` (`:4931`) / `word_spread` (`:4998`) run the same day.
   - **Exact Gating Matrix:**

| Caller | `needs.SPAN_SUSPEND` | `span_engine.is_open(conn)` | `skip_fort` | `allow_wakes` | Span starvation HP toll |
|---|---|---|---|---|---|
| `span_engine.step` → `_pass_one_day` (`:2902`) | `True` | `True` | `None` (ALL forts) | `True` | `True` |
| `span_engine.run_to_birthday` (`:3476`) | `True` | `False` | `None` (ALL forts) | `False` | `True` |
| Live midnight / `jump_to` / `/api/tick` (`_dp_worker`) | `False` | `False` | `None` if `word._lord_travelling(conn, pid)` else `word.lord_place(conn, pid)` | `False` | `False` (`needs.daily_pass` runs `_thirst_daily`) |

2. **Retire `_span_npc_vampire_feed` (`span_engine.py:2824-2856, 3152`):** Delete helper and call site (zero other callers/probes).
3. **Wake ordering & same-day capture safety (`span_engine.py`, `SpanBook.ts`):**
   - `fledgling_frenzy` is **always-on** (like `vampire_thirst` — NOT added to `DEFAULT_WAKES` or `WAKE_LABELS`).
   - Call `vampire_span.clear_pending_wakes(conn)` (under `try/except ImportError`) in `span_engine.begin()` (`:1608`) and `span_engine._finish()` (`:2483`); initialize `"seen_fledgling_starve": {}` in `open_span`.
   - In `_check_wakes_after_day` (`:2033-2291`):
     - **Drain on early returns:** Even when `lord_dead` (`:2036-2042`) or `vampire_thirst` (`:2046-2053`) early-returns, drain/discard `vampire_span.drain_pending_wakes(conn, new_day_ord)` so wakes never leak to later days or Spans.
     - **Run Sections 1–6 FIRST:** Let Sections 1–6 (`:2059-2291`) execute completely so `seen_pending`, `seen_unread_ids`, `letters_in`, `seen_wars`, `seen_attacks`, `seen_dead_targets`, `seen_kin`, `seen_sick_until`, and `prisoner` (`:2245`) all update accurately.
     - **Apply `fledgling_frenzy` AFTER Sections 1–6:**
       - Compute `abroad_or_held = _is_prisoner(conn, pid) or bool(open_span.get("prisoner")) or _lord_abroad(conn, pid)` (catches same-day captures!).
       - Drain `new_day_ord` wakes via `vampire_span.drain_pending_wakes(conn, new_day_ord)`. If `abroad_or_held`: discard all (no-omniscience / speed-of-word — letters arrive via `word.py` after 3 days).
       - **Hard wakes (`hard=True`, `may_carry_on: False`):** If `found_wake is None or found_wake.get("may_carry_on", True)`, promote merged same-day hard wake into `found_wake` (wins over any soft wake; yields to another same-day hard wake like siege/war/summons).
       - **Soft wakes (`hard=False`, `may_carry_on: True`):** Only if `found_wake is None`, `cid` is still alive, and `f"{cid}:{stage}"` is not in `open_span["seen_fledgling_starve"]`. Record latch key when fired so clicking **Carry On** silences `"force"` until `"empty"` (at most one re-wake at thirst 0).
   - **Client (`game/src/ui/span/SpanBook.ts`):**
     - Add `'fledgling_frenzy'` to `PLAIN_WAKES` (`:199-202`).
     - `wakeTitle(w)` (`:269-294`): `case 'fledgling_frenzy': return w.may_carry_on ? 'Your fledgling grows desperate' : 'A night attack in the keep';` (neutral hard title prevents leaking vampirism to an unknowing/mortal lord; sire/knower-gated soft wake keeps `'Your fledgling grows desperate'`).
     - `wakeIcon(w)` (`:296-318`): `case 'fledgling_frenzy': return 'moon';`. Mounts inside `#ui` via `BookShell` (fully UI-scaling compliant — zero portals, zero viewport-unit/pointer changes).
4. **Chronicle House routing (`span_engine.py:3222`, `span_pursuits.py:3218`):**
   - In `span_engine.py:3222-3223`, match `wake_text = (wake.get("text") or "")[:160]` when tagging `"house": True` on the appended headline dict for `wake.get("kind") == "fledgling_frenzy"`.
   - In `span_pursuits.build_chronicle_sections` (`:3218`): route `span.get("news")` items with `kind == "vampire_frenzy"` and `headlines` items with `hl.get("house")` into `house_lines` (deduped so line `:3223` excludes them from `realm_lines`).
5. **`word.py:115-118`:** Add `"vampire_frenzy"` to `_FIRST_SUBJECT_IS_ACCUSED`.

---

## 4. Kuzu Schema, Persistence & Law Compliance

- **Kuzu Law #10 (`STRING DEFAULT ''`):** Add `vampire_span_state STRING DEFAULT ''` to BOTH `CREATE NODE TABLE GameState` (`schema.py:63`) and `POST_BIRTH_MIGRATIONS` (`schema.py:140`):
  ```sql
  ALTER TABLE GameState ADD vampire_span_state STRING DEFAULT ''
  ```
- **Kuzu Law #13:** Zero custom keys written to `Structure.blob`.
- **Payload shape** (compact JSON in `GameState.vampire_span_state`, IDs + ints + terse factual text):
  ```json
  {"v": 1, "last_day": 389012, "clamour_day": {"cid": 389011}, "pending_wakes": [{"day": 389012, "cid": "...", "ref": "...", "kind": "fledgling_frenzy", "hard": true, "stage": "frenzy", "text": "..."}]}
  ```
- **Kuzu Laws #1 & #3:** No correlated `EXISTS{}` (set differences in Python); never assume `LOCATED_IN` nests (`CONTAINS` walked up/down; confined prisoners read cell room from `dungeon.rec_of(conn, cid, adopt=False)["room"]`).
- **Query Law:** Every `LIMIT 1` query in `vampire_span.py` and modified modules carries an explicit `ORDER BY`.
- **LLM Prompt Law:** Only prompt edit is `vampire.STATE_FRESH` (§3.1.4: 2 short sentences, zero quoted examples, zero parrotable words); `FEED_CHOICE_TEXT` stays untouched; all Span wake/whisper lines are terse factual third-person narration.

---

## 5. Disjoint Parallel Builder Ownership & Line Budgets

Every builder owns a strictly disjoint file set (zero overlapping files across parallel builders) and includes explicit pre-merge isolation guards so each worktree runs its targeted probes independently:

| Builder | Scope | Owned Files (Disjoint) | Line Budget | Targeted Probes |
|---|---|---|---|---|
| **Builder A (`vampire-core`)** | `THIRST_FRESH=20`, `TRUE_SIRE_CID_KEY`, Week-1 `STATE_FRESH` & `thirst < 70` `STATE_FED` suppress, Day-8 no-oracle `secret_knowers` guard, `_bank_thirst` on expiry; `needs.py` piecewise 3x blood-mad burn; `idle_engine.py` `_FEED_CRUEL`/`_feed_reckless(berserk=)`/`_thirst_stirs` | `backend/db/vampire.py`, `backend/db/needs.py`, `backend/db/idle_engine.py` | ≤ 150 lines | `vampire_body_probe`, `vampire_feed_probe`, `vampire_night_probe`, `thirst_probe`, `needs_probe`, `vitals_endeavours_probe` |
| **Builder B (`blood-sharing-law`)** | Lossy `-35/+30` sharing (`floor 55` checked pre-`_room_seers`), suppress `Wounded`/`Drained` on willing vamp share, separate per-party bystander `_identifies`, `true_sire_cid` (via `inspect.signature`) + sire exposure on turning; `blood_rite` church crime (`sev 3`) + `law_of` + shared `deeds.effective_crime_key` wired into 6 sites; live `offer_neck`/`ask_drink` + clear low-blood refusal + literal `"true_sire_cid"` sire fallback in `handshake.py` + `folioDeeds.ts` + `vampire_parley_probe` | `backend/db/crime_actions.py`, `backend/db/justice_model.py`, `backend/db/deeds.py`, `backend/cases_api.py`, `backend/deeds_api.py`, `backend/justice_api.py`, `backend/db/justice_engine.py`, `backend/db/matter_post.py`, `backend/db/handshake.py`, `backend/db/deed_menu.py`, `backend/db/presence_payload.py` *(verify-only)*, `game/src/ui/folioDeeds.ts`, `backend/db/vampire_parley_probe.py` | ≤ 240 lines | `vampire_bite_probe`, `vampire_parley_probe`, `church_court_probe`, `wrongs_probe`, `esteem_probe`, `deed_catalog_probe`, `deed_reaction_probe` + `tsc` |
| **Builder C (`dungeon-tyranny`)** | Snapshot tyranny kin/court/unjust_deed in `dungeon.arrest` (saved *after* `:3586`); gate tyranny reversal + `unjust_arrest` absolution in `dungeon.release` strictly on `how in ("freed","released","acquitted","pardoned")`; wire `deeds.effective_crime_key` (guarded with `hasattr`) into `dungeon.py:3341,3408`; skip absolved `unjust_arrest` in all 4 `word_spread.py` sites (`:320,:610,:1657,:1798`) | `backend/db/dungeon.py`, `backend/db/word_spread.py` | ≤ 110 lines | `plot_counterplay_probe`, `case_summons_probe`, `dungeon_probe`, `word_spread_probe` |
| **Builder D (`vampire-span-core`)** | `GameState.vampire_span_state` schema + migration; `word._FIRST_SUBJECT_IS_ACCUSED` (`"vampire_frenzy"`); full `vampire_span.py` engine (blood-mad cell/cellmate/house/free with real `ROLE_CATALOG` keys & no-oracle wakes, NPC sire care, settled Span hunting with `22:00..04:59` sleep window + unmaterialized-fort sleeper fallback + off-screen fallback, fresh thirst re-reads before B & C, Span starvation HP toll, wake queue) | `backend/db/schema.py`, `backend/db/word.py`, `backend/db/vampire_span.py` *(new)* | ≤ 380 lines (`vampire_span.py` ≤ 360) | `null_insert_probe`, `vampire_balance_probe` |
| **Builder E (`span-ui-wiring`)** | Hook `vampire_span.daily_pass` (`try/except ImportError`) in `tick_engine._run_day_passes_impl` (gating matrix); retire `_span_npc_vampire_feed`, drain on early returns, apply hard/soft `fledgling_frenzy` wakes AFTER Sections 1–6 with `abroad_or_held` same-day capture check & Carry-On latch in `span_engine.py`; Chronicle House routing in `span_pursuits.py`; `SpanBook.ts` UI | `backend/tick_engine.py`, `backend/db/span_engine.py`, `backend/db/span_pursuits.py`, `game/src/ui/span/SpanBook.ts` | ≤ 150 lines | `span_wakes_probe`, `span_enemies_events_probe` + `tsc` |
| **Builder F (`probes-docs`, post-merge of A–E)** | Write world-agnostic `vampire_span_probe.py`, register in `probe_tiers.json` (`core.parley`), add OI-4859 turning-bite `cry_out` exemption note to `docs/dungeon_living_cells_plan.md` | `backend/db/vampire_span_probe.py` *(new)*, `backend/db/probe_tiers.json`, `docs/dungeon_living_cells_plan.md` | ≤ 280 lines | `vampire_span_probe` |

*Tracker closure (coordinator on final merge):* close `OI-4858` in `docs/OPEN_ITEMS.md` & `docs/OPEN_ITEMS_RESOLVED.md`, and add new Open Item **"Circle member heading toward death (illness/injury/starvation) Span wake"** in `docs/OPEN_ITEMS.md`.

---

## 6. Probe & Verification Specs

New world-agnostic probe: **`backend/db/vampire_span_probe.py`** (registered in `probe_tiers.json` under `core.parley` right after `span_enemies_events_probe`):

1. **Week-1 fresh thirst, 3x burn, live frenzy & Day-8 no-oracle:** Turn mortal (`make_vampire(..., fresh=True, true_sire_cid=...)`) → assert `thirst == 20` (`parched`), `state_lines` omits `STATE_FED` below 70 (keeps it `>= 70`) and carries blood-mad line, +24h drops to `10` (`THIRST_FORCE`), live `_thirst_stirs` & `_feed_reckless(berserk=True)` trigger, Day-7 `vampire.daily_pass` banks thirst before stripping `blood_mad_until` & `Lunatic`, and an asleep-turned fledgling's `secret_knowers` excludes the hidden `true_sire_cid` on Day 8.
2. **Free fledgling blood-madness (#21) & no-oracle hard wakes:** Turn household NPC, step 7 days via `span_engine.step` → assert frenzy incident lands on an adult non-placeholder mortal (never child, never player headless), `fledgling_frenzy` hard wake triggers (and for an unknowing/mortal lord uses `ref=target_id` + non-oracle text), `Wounded`/`bite` deed + unseen `word.send_word(kind="vampire_frenzy")` household whisper route to Chronicle **House**.
3. **Solitary cell confinement, clamour cooldown, Carry-On latch & abroad/capture suppression:** Lock fresh fledgling in solitary cell (`dungeon.capture(conn, cid, top, day, "tyranny")` — auto-cells at player keep), step 7 days → assert 0 hall bites, cell clamour respects 2-day cooldown & bumps `FEAR_OF(gaoler -> fledgling) +2`, soft `fledgling_frenzy` wake fires at `<= 10` ONLY for sire/knower (never mortal/unknowing lord), Carry On mutes `"force"` until thirst `0` (`"empty"`), hard/soft wakes run after Sections 1–6 without skipping `seen_*` updates, and abroad/imprisoned (including same-day capture) player receives no instant wake.
4. **Shared cellmates & house arrest:** Lock fledgling in cell with mortal cellmate → assert cellmate can be frenzy-bitten; place fledgling under house arrest (`dungeon.apply_fate(..., "house_arrest")`) → assert frenzy targets only real `HOUSE_ARREST_PREY_ROLES`.
5. **NPC vampire Span hunting (#28), heat caution & unmaterialized AI forts:** Place anchored settled NPC vampire at `thirst = 20` → step 5 days → assert she hunts via `attempt_bite`/`bite`, thirst recovers `> 50`, open `bite`/`murder` `CaseNode` restricts to non-lethal sleepers (`22:00..04:59`), unmaterialized AI fort sleepers & prey-less non-player-fort vampires feed cleanly without false bed misses; verify `_span_npc_vampire_feed` is gone.
6. **Lossy sire↔fledgling sharing (`-35/+30`), live parley & `blood_rite` church crime:**
   - Willing vamp-to-vamp share from donor at `80` → donor `45`, recipient `+30`, zero `Wounded`/`Drained`; donor at `50` (`< 55` floor) refused before `_room_seers` with clear low-blood message in `handshake._settle_feeding`.
   - Witnessed willing blood-share checks bystander `_identifies` separately per vampire, mints **no** automatic `CaseNode`, records `Deed(kind="bite", facts=["willing","secret","blood_share"], crime_key="blood_rite", forum="church")` in strict county (pressable to `court="church"`), and stays unpressable (`effective_crime_key == ""` across `deeds.press`, `cases_api`, `deeds_api`, `justice_api`, `justice_engine`, `matter_post`, and `dungeon._lawful_arrest_cause`) in tolerant county.
   - Live `handshake.feeding_open("offer_neck", sire, fledgling)` and `knows_vampire(sire, fledgling)` return `True` even after a sleeping turn (`true_sire_cid` stored, `sire_cid` hidden from sleeping victim).
7. **Reversible arrest tyranny & anti-exploit gate:** Unjustly arrest household NPC via `dungeon.arrest` → verify tyranny court/vassal/kin bumps & `unjust_arrest` deed apply; verify `dungeon.release(..., "ransomed")` / `"banished"` / `"escaped"` does **NOT** lift tyranny; verify `dungeon.release(..., "freed")` / `"released"` reverts court/vassal/kin bumps to baseline and absolves `unjust_arrest` (skipped by all 4 `word_spread` queries), while victim keeps personal memory/feelings.
8. **Post-Day-7 celled starvation, fresh thirst re-reads, off-bubble live midnight & replay safety:** Settled celled vampire at `thirst == 0` loses `THIRST_STARVE_HEALTH = 3` HP/day during Span (no soft wake; vampires who fed in Steps A/B do NOT suffer Step C toll); live midnight (`SPAN_SUSPEND=False`) skips `word.lord_place` and runs off-bubble forts with `allow_wakes=False`; re-running `vampire_span.daily_pass` on same `day_ord` produces zero duplicate incidents/wakes.

**Merge gate:** `npm.cmd run typecheck` (or worktree `tsc`), targeted probes above + `vampire_span_probe` + `null_insert_probe`, adversarial combined diff review, and `--tier core` green on `worldtick-clock`.
