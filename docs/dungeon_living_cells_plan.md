# Dungeon Living Cells & Overcrowding — Epic Plan

**Date:** 2026-12-13  
**Source:** Frosthold Chronicle playtest (`frosthold-486096`), Ledger **#22** (Living Cells — Prisoner ↔ Gaoler Interaction) & **#29** (Dungeon Capacity & Overcrowding)  
**Open Item:** `OI-4859` in `docs/OPEN_ITEMS.md`

---

## 1. Problem Statement

Two dungeon gaps broke immersion and strategic stakes during the Frosthold playthrough:

1. **Silent "blood-bag" prisoners (#22):** Prisoner Bjorn MacDuff was bitten twice in `Third Cell` with weeping fang marks — even holding a severity-7 `shire` grievance against Duke Hakon — yet never cried out to the gaolers, leaked a rumour or secret, or tried to bribe a guard to smuggle a letter or unlock his cell. Because prisoners have no daily interaction with their gaolers, holding an abused witness in a cell is zero-risk.
2. **Unbounded dungeon stuffing (#29):** During the War of Independence, Frosthold's Dungeon swelled from `1 → 10 → 19 → 33` captives crammed into 4 cells + Gaol passage with zero per-cell capacity limits, overcrowding warnings, breakout-risk escalation, upkeep pressure, or war-captive overflow handling.

---

## 2. Verified Codebase Facts

- **`backend/db/dungeon.py`:**
  - `PRISONER_OF (Character -> TitleNode, war_id, since_day, ransom)` is the ONE edge; `capture`, `release`, `release_edge` are the ONE door.
  - `GameState.dungeon_state` (`STRING DEFAULT ''`) stores `{"v": 1, "p": {...}, "banished": {...}, "esc": {...}, "tidings": [...], "month": int}`.
  - `daily_step(conn, day_ord, events)` (line 3157): called daily by `tick_engine._run_day_passes_impl` (line 4701); fires escape alarms daily, and runs `_bite`, `escape_odds`, `escape`, and `_ai_fate` once per month.
  - `_gaoler_of(conn, fort)` (line 2792): locates the fort's gaoler from `roster.fort_roster`.
  - `escape_odds(conn, cid, rec, month)` (line 2832): already computes `ESCAPE_P = {"cell": 0.02, "house": 0.06, "seat": 0.03}`, `bribe` when `purse_ >= 240`, `lock`, `help`, `slip`, and halves odds when `_spymaster_at_home`.
- **`backend/db/crime_actions.py`:** `pick_cell(conn, fort_id, cid, locations)` (line 696) places nobles alone in empty cells and commoners in the least-crowded non-noble cell with **no headcount cap**, falling back to the gaol passage only when every cell holds a noble.
- **`backend/db/war_engine.py:6971`, `war_field.py:468`, `war_leaguer.py:2381`:** All war captures flow through `dungeon.capture(..., cause="war")`.
- **`backend/db/deeds.py` & `backend/db/word.py`:** `deeds.learn(conn, knower, deed_id, via, ...)` (line 1200; enforces per-hearer belief `'heard'` vs `'certain'`, honouring the six-truth-oracles rule) and `word.send_word(...)` (line 764) spread household rumours. `DEED_VIRTUES["bribery"]` already exists in `db/virtues.py`.
- **`backend/db/captain.py`:** `watch_factor` measures keep guard vigilance.

---

## 3. Design

### 3.1 New Module: `backend/db/dungeon_cells.py` (Line budget: ≤ 350 lines)

Pure Python, deterministic (`zlib.crc32`-keyed per `(cid, day_ord)`), zero LLM calls. Invoked once per day from `dungeon.daily_step(conn, day_ord, events)` under a monotonic `st["cell_day"]` cursor.

### 3.2 Living Cells: Prisoner ↔ Gaoler Interaction (#22)

Each day, for every living prisoner held in a fort with a gaoler (`_gaoler_of(conn, fort)` or a fallback guard), if `day_ord - rec.get("last_cell_act", 0) >= 3` (3-day per-prisoner cooldown), evaluate up to **one** interaction in priority order:

1. **Cry Out About Secret Crimes / Bites (`cry_out`):**
   - **Eligibility:** Prisoner has a `KNOWS_DEED` on the captor or a visitor for a severe crime (`bite`, `prisoner_tortured`, `murder`, `poison`) not yet cried to this gaoler (`rec["cried"]`), OR holds an active `Wounded`/`Drained` mark with `source == "bite"`.
   - **Cross-epic note (OI-4858):** `dungeon_cells.py` exempts NPC vampire prisoners from `cry_out`, cellmate gossip, and secret-leaking over their own turning `bite` mark or `bite` deed (`victim_id == cid`), keeping mortal prisoners and explicit `player_captive_act` cries unchanged.
   - **Guard Skepticism Roll (NO OMNISCIENCE):** The gaoler never automatically believes a prisoner's accusation. Compute `belief_score` (0–100) from:
     - *Physical / corroborating evidence:* fresh `bite` mark on prisoner (`+35`), second prisoner crying the same crime (`+20`), existing household rumour (`+15`).
     - *Guard loyalty & nature:* `OPINION_OF(gaoler, captor) >= 30` (`-25`), `<= -20` (`+20`); `Trusting` (`+15`) vs `Cynical`/`Callous` (`-20`); `Zealous` (`+10` for Vampire/Witch/Heretic claims).
     - *Prisoner credibility:* `is_noble` (`+10`), `Honest` (`+10`) vs `Lunatic`/`Deceitful` (`-25`).
   - **Three outcomes (never an omniscient truth oracle):**
     - `score < 35` (**Dismissed**): Gaoler scoffs and tells the prisoner to hold his tongue. No deed taught; prisoner's `OPINION_OF(gaoler)` drops `-5`.
     - `35 <= score < 70` (**Whisper / Doubt**): Gaoler learns the deed strictly as `via="told"` (`belief='heard'`, never `certain` — preserving `deeds._resolve_word` and `charge_names_doer` laws) and emits a cautious household rumour via `word.send_word(..., scope=word.HOUSEHOLD, kind="cell_whisper")`.
     - `score >= 70` (**Alarmed Report**): Gaoler learns the deed (`via="told"`), reports it to the Captain of the Guard / Steward (or Court Priest for `bite`), and triggers a household `word.send_word(..., urgent=True)` so whispers reach the hall and court.
2. **Leak Rumours & Secrets (`leak_secret`):**
   - **Eligibility:** Prisoner holds `OPINION_OF(captor) <= -20` and knows a secret (`KNOWS_DEED` or `KNOWS_FACT` with `key in ("hidden_trait", "secret")`) about the captor or a household member not yet shared with the gaoler.
   - **Resolution:** Deterministic roll (`p = 0.25`, `+0.15` if `Vengeful`/`Deceitful`). Passes through `deeds.learn(conn, gaoler, deed_id, via="told")` (or `familiarity.ensure_fact(..., via="claimed")`, never `"saw"`) and feeds `word_spread.daily_pass` naturally.
3. **Interactive Bribe Attempt (`bribe_gaoler`):**
   - **Eligibility:** Prisoner has `purse >= 120d` (or wealthy kin) and `day_ord - rec.get("bribe_day", 0) >= 14`.
   - **Offer choice:** If the prisoner holds a severe grievance or secret about the captor and `purse < 240d`, offers `120d` to **smuggle a letter** to his liege/kin (`post_engine`); if `purse >= 240d`, offers `240d` to **loosen his cell lock** (immediately granting a bonus escape roll via `dungeon.escape(..., method="bribe")` or `+0.15` to next escape).
   - **Gaoler corruption check:** Driven by gaoler's `greed`, `Deceitful`/`Arbitrary` vs `Honest`/`Loyal`, and `OPINION_OF(gaoler, captor)`:
     - **Refuses & reports:** Gaoler informs the lord via `word.send_word(..., kind="bribe_reported")`; lord's `TRUST_OF` gaoler `+3`; prisoner's `bribe_day` stamped.
     - **Accepts:** Coin moves via `purse.transfer`; mints a hidden `bribery` deed (`DEED_VIRTUES["bribery"]` already registered in `virtues.py`); executes the smuggled letter or loosened lock.

### 3.3 Dungeon Capacity & Overcrowding (#29)

1. **Authoritative Capacity Helper (`dungeon.capacity_of(conn, fort_id)`):**
   - `CELL_CAP_NOBLE = 1` (nobles never share a cell).
   - `CELL_CAP_COMMONER = 3` (max 3 commoners per cell).
   - `GAOL_PASSAGE_CAP = 4` (emergency chained overflow in the gaol passage).
   - Total fort capacity = `(num_cells * CELL_CAP_COMMONER) + GAOL_PASSAGE_CAP` (noble-adjusted: each noble occupies a full cell's 3-slot share).
   - Update `crime_actions.pick_cell` to enforce `len(inside[r]) < CELL_CAP_COMMONER` for shared commoner cells before spilling to the gaol passage, and return `(room_id, name, overflow_bool)` (or keep the 2-tuple signature for backwards compatibility and expose `pick_cell_ex` / compute `overflow` in `dungeon._place_in_keep`).
2. **Overcrowding Pressure Tiers (`load_ratio = effective_slots / total_cap`):**
   - `<= 1.0` (**Normal**): baseline behaviour.
   - `1.0 < load_ratio <= 1.5` (**Crowded**):
     - Steward/Gaoler sends a `word.send_word` warning (throttled once per 14 days via `st["warn_day"][fort]`).
     - `escape_odds` multiplied by `1.5×`.
     - Monthly `_bite` health/sickness attrition extends to crowded commoners (`-3` health, floor `30`).
     - Monthly upkeep charge of `2d` per overflow prisoner via `purse.transfer` (extra rations/watchmen).
   - `> 1.5` (**Packed / Riot Risk**):
     - Span wake `dungeon_overcrowded` (`may_carry_on: True`, throttled once per 7 days).
     - `escape_odds` multiplied by `2.5×`, plus a **mass-breakout roll** in `dungeon.daily_step` (checked weekly when `load_ratio > 1.5`, scaled down by `captain.watch_factor`): on trigger, `min(4, overflow)` captives break out together under one shared alarm (`word.send_word(..., urgent=True)`).
3. **War-Captive Overflow Handling (`dungeon.capture`):**
   - When `cause == "war"` pushes a fort over `1.25×` capacity:
     - **Priority retention:** Rulers, heirs, nobles, and officers with `ransom > 0` always claim cells (displacing a low-value commoner to overflow if needed).
     - **AI captors:** Excess commoner war captives are automatically paroled on oath (`release(..., "paroled")`) once over `1.25×` cap so AI dungeons never bloat.
     - **Player captor:** Excess commoner war captives trigger an actionable Steward `word` notice and surface a bulk **"Parole commoner overflow"** action in `/api/dungeon` (alongside the new `capacity` summary object: `{"held", "cap", "cells", "status": "normal|crowded|packed", "overflow"}`).

---

## 4. Kuzu Schema & Persistence Notes

- **Zero new DDL required:** All new state rides inside existing `GameState.dungeon_state` (`STRING DEFAULT ''`, Kuzu Law #10 & #13):
  - Top-level: `"cell_day": <int>`, `"warn_day": {fort_id: <int>}`, `"riot_day": {fort_id: <int>}`.
  - Per-prisoner (`st["p"][cid]`): `"cell_act": <int>`, `"bribe_day": <int>`, `"cried": [<deed_id>, ...]` (capped at 5 recent ids to keep `dungeon_state` compact).
- **Never store in `Structure.blob`** (Kuzu Law #13).
- **Query Law:** Every `LIMIT 1` query uses `ORDER BY`.
- **No-omniscience & Esteem Law:** All prisoner-told accusations enter via `deeds.learn(..., via="told")` (`belief='heard'`) or `familiarity.ensure_fact(..., via="claimed")`, never `"saw"`/`"certain"`. All esteem changes route through `virtues.judge()`.

---

## 5. Implementation Phases

| Phase | Owner / Scope | Files Touched | Line Budget |
|---|---|---|---|
| **P1: Capacity & Cell Placement** | Add `capacity_of`, `CELL_CAP_COMMONER = 3`, `GAOL_PASSAGE_CAP = 4`, `pick_cell` cap enforcement, and `capacity` payload on `GET /api/dungeon` | `backend/db/crime_actions.py`, `backend/db/dungeon.py` | ~110 lines |
| **P2: Living Cells Engine (`dungeon_cells.py`)** | Implement daily `cry_out` (with skepticism roll), `leak_secret`, and `bribe_gaoler` (refuse+report vs accept+`bribery` deed) | `backend/db/dungeon_cells.py` (new) | ≤ 350 lines |
| **P3: Overcrowding, Breakouts & War Overflow** | Wire `dungeon_cells.daily_step` into `dungeon.daily_step`; add `escape_odds` crowding multipliers, mass-breakout roll, war-captive overflow parole, and `dungeon_overcrowded` Span wake | `backend/db/dungeon.py`, `backend/db/span_engine.py` | ~120 lines |
| **P4: Probes & Verification** | Write `backend/db/dungeon_living_cells_probe.py` and register in `probe_tiers.json` (`core`) | `backend/db/dungeon_living_cells_probe.py` (new), `backend/db/probe_tiers.json` | ≤ 240 lines |

---

## 6. Probe & Verification Specs

New probe: **`backend/db/dungeon_living_cells_probe.py`** (runs via `run_probes.py --probe dungeon_living_cells_probe`, world-agnostic fixture):

1. **Cry-out skepticism roll (#22):** Bite a celled prisoner (`crime_actions.bite`) so they have a `bite` deed + `Wounded` mark:
   - With a high-loyalty Cynical gaoler and no marks → assert accusation is **dismissed** (gaoler does not learn deed).
   - With weeping `bite` marks + low-loyalty gaoler → assert gaoler learns deed with `belief='heard'` (never `'certain'`) and emits a `cell_whisper` / alarmed report via `word`.
2. **Secret leak (#22):** Give a resentful prisoner a known secret about a courtier → step 4 days → assert gaoler learns it via `"told"`/`"claimed"` and respects the 3-day cooldown.
3. **Bribe attempt (#22):** Test both an Honest/Loyal gaoler (refuses, reports via `word`, no coin transferred) and a Greedy/Deceitful gaoler (accepts, `purse.transfer` moves coin, `bribery` deed minted).
4. **Capacity & overcrowding (#29):** Capture captives past `total_cap` and `1.5× total_cap` → assert `capacity_of` reports `crowded` then `packed`, `escape_odds` scales by `1.5×` / `2.5×`, nobles stay alone in cells, and AI war-captive overflow auto-paroles excess commoners while retaining high-value nobles.
5. **Replay idempotency:** Re-running `dungeon.daily_step` on the same `day_ord` produces zero duplicate cries, bribes, or breakouts.

**Regression gate:** `dungeon_living_cells_probe`, `dungeon_probe`, `captor_price_probe`, `belief_probe`, `span_wakes_probe`, `null_insert_probe`, plus `--tier core` before merge.
