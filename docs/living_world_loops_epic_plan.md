# Epic 2: Living World Connections (The 7 Loops) — Swarm Execution Plan

> **Locked from `/grill-me` (2026-12-18)** following the Built Systems Audit (`living_world_audit_report.md`).
> **Prerequisite:** Stack cleanly onto `worldtick-clock` right after **Epic 1** ([docs/living_council_prompts_epic_plan.md](living_council_prompts_epic_plan.md)) merges green so zero parallel workers collide on `matters.py`, `idle_engine.py`, or `dialogue_dynamic_ext.py`.
> **Execution mode:** 4-wave `/swarm` (5 disjoint Wave 1 `workspace:"share"` builders -> Wave 2 thin `matters.py` / `idle_engine.py` registration glue & adversarial diff review -> Wave 3 live `llama-server` playthrough check -> Wave 4 `--tier core` 100% green + `npm.cmd run typecheck` merge gate onto `worldtick-clock`).

---

## 1. Strategic Goals & Non-Negotiable Invariants

This epic wires **all 7 high-leverage built-but-disconnected systems** into daily keep life, council meetings, letters, rumours, jealousy, justice, and war — turning thousands of lines of already-tested Kuzu/Python mechanics into living, player-facing emergent stories.

### Hard Invariants (Every Worker Must Enforce)
1. **Six truth oracles stay closed (`docs/OPEN_ITEMS.md:79,141`):** Gathering assassinations open zero-oracle `found_slain` inquiries (`*_unknown`); witch poppet discoveries never telepathically name the witch; `charge_names_doer` stays intact.
2. **Kuzu Laws (`AGENTS.md`):** Never insert a node with a `STRING` column `NULL` (`null_insert_probe`), never write `LIMIT 1` without `ORDER BY`, never use correlated `EXISTS{}`, never store mutable queues in `Structure.blob`, never open a live world DB read-write.
3. **Virtue Axis Law (`AGENTS.md`):** Every in-play esteem change (e.g., forgiving relief, wartime ward mercy/hostage, site injury `care`/`press`, breaking-point confession/strike) routes through `virtues.judge()`. `esteem_probe` & `deed_reaction_probe` must pass 100%.
4. **LLM Prompt Law (`AGENTS.md`):** Cap every new dynamic prompt cue (`last_break_day`, `penance_fasts`, `reproach`/`admires`/`excommunicated`, `vampire` sire/childe) to `1` compact sentence (`<= 2` sentences worst-case) with zero quoted sample lines.
5. **Coin Conservation & Determinism:** Relief, Customary Aids, and King's Fifteenth subsidies MUST conserve every penny (`coin_conservation_probe` green); every roll uses keyed `h01`/`crc32` hashes (never `random` on shared state).
6. **Worktree Hygiene (`sovereign-epic-swarm`):** Spawn builders with `workspace:"share"`. Never junction `.venv`, `worlds/`, `models/`, or `node_modules`. Clean all temp worlds before reporting; remove worktrees only via `tools/wt_clean.py`.

---

## 2. Locked Design Decisions (All 7 Loops)

### Loop 1 — Breaking Points (`affect.break_soul`) & Addiction `Withdrawal` (`temp_traits_engine`)
- **Make `affect.break_soul()` (`affect.py:170-220`) real when co-present souls exist:**
  - `confess`: pick 1 unrevealed shameful `Deed` where `cid` is actor (honouring confession seal) and teach co-present witnesses (`deeds.learn(..., "confessed")`) + send household `word.send_word` if overheard.
  - `strike`: against a hated/co-present adult, mint a real `assault`/`brawl` deed (or trigger a `fight` scuffle) and alert room witnesses.
  - `weep` / `freeze` / `collapse`: write a short witness memory for co-present souls and send household word if a councillor/kin shatters in the hall.
- **Read `last_break_day` (within 2 days):** Surface 1 compact volatile parley cue (`dialogue_dynamic_ext.py`) and a council-division cue (`council_division.voter_block`) so a recently shattered councillor visibly falters/abstains.
- **Wire `Withdrawal` (`temp_traits_engine.py:105-110`):** Add `+1` stress/hr while sober (`affect.hourly_tide`), `-1` roll penalty in `challenge.py`, and elevate drink-seeking / bottle-pilfering priority in `idle_engine.py` (hooked in Wave 2).

### Loop 2 — Feudal Statecraft Unlocked for the Player (`feudal_dues.py`, `subsidy.py`, `protection.py`, `matters.py`)
- **Inheritance Relief (`feudal_dues.py:252, 332`):** Surface `finance_state["relief_due"]` as a player Matter: *Collect instalments* vs *Forgive relief* (`feudal_dues.forgive_relief`, `+10` opinion + `virtues.judge()` `Forgiving`/`Generous`).
- **Customary Aids (`feudal_dues.py:612`, `OI-2163`):** Trigger council-tableable player Matter on eldest son dubbing, eldest daughter marriage, or player ransom demand: *Ask customary aid* (`feudal_dues.ask_aid`) vs *Spare your vassals*.
- **King's Fifteenth Subsidy (`subsidy.py:98, 164`, `OI-2164`):** When `subsidy.causes_for(conn, pid, ...)` is non-empty for a player King/Emperor, expose a council-tableable motion calling `subsidy.ask` (rich/greedy councillors resist in debate).
- **Neighbours Begging for Protection (`protection.py:24-25, 170-172`, `OI-2180`):** Remove player exclusion as protector; instead of silent `swear()`, queue a `diplomacy.send("protection_offer", ...)` letter & Matter so desperate independent Counts/Dukes ask to swear fealty under the player's banner (*Accept vassal + border friction* vs *Refuse*).

### Loop 3 — Living Fosterage & Wards (`contracts.py`, `kin_abroad.py`, `lifecycle_engine.py`, `war_engine.py`, `dungeon.py`)
- **Quarterly `fosterage_step` (`lifecycle_engine.py` reading `kin_abroad.py:205-248`):**
  - Grow the ward's skill matching their foster parent's strongest skill (`skills.add_skill`), build `OPINION_OF`/`TRUST_OF`/`IS_FRIEND` with foster kin, and send an annual `post_engine` letter home to a player parent (flagging a dilemma if a cruel or different-faith guardian is shaping the child).
  - At age 16 (`ADULT_AGE`), send a coming-of-age letter/Matter to recall the ward home (`noble_travel`), take them into `service`, or propose a foster-sibling match.
- **Political Hostage / War Deterrence (`war_engine.py`, `dungeon.py`):**
  - Add strong AI hesitation in `war_engine.py` before attacking a ruler holding one's own child as a ward.
  - When war breaks out while the player holds an enemy ruler's child as a ward, open a Matter dilemma: *Honourably send the ward home* (`Honest`/`Compassionate` via `virtues.judge()`) vs *Commit them to the cells as hostage* (`dungeon.capture`).

### Loop 4 — Gatherings -> Jealousy, Rumour Warfare & Murder Inquiries (`tournaments.py`, `hunts.py`, `jealousy_heat.py`, `rumours.py`, `case_trail.py`)
- **Public Tournament Favours & Hunt Trysts -> Jealousy:**
  - `tournaments.bestow_favour` (`tournaments.py:300-308`): mint a public `favour` deed + sight memory for co-present spouses/lovers so `jealousy_heat` spikes immediately — and let a burning jealous entrant issue `challenge_tilt(..., outrance=True)`.
  - `jealousy_heat._deed_evidence` (`jealousy_heat.py:284-330`): recognise `concealment` + `hunt_slip_away` so spotted hunt trysts add real jealousy heat.
  - Feed `jealousy_heat.rival_heats` into `rumours.invent_daily` (`rumours.py:17-23`) so burning romantic rivals invent slanderous tales against each other.
- **Gathering Assassinations -> Zero-Oracle Murder Inquiries:**
  - On filed-lance assassination (`tournaments.py:232-238`) or covert hunt ambush (`hunts.py:281-287`), mint an unnamed-doer `murder`/`assault` deed, lay `case_trail` clues (filed lance / unmarked fletching), and open a real `found_slain` inquiry (`case_trail.found_slain` / `justice_engine.open_inquiry`).

### Loop 5 — `virtues.py` Grace/Disillusion Flips & `excommunicated` Teeth (`virtues.py`, `council_division.py`, `swearing.py`, `alliances.py`, `contracts.py`)
- **Remembered Esteem Flips (`virtues.py:840-846`):** On `"grace"` (envier won over -> admires) or `"disillusion:*"` (admirer betrayed -> fall), write a 1-sentence high-importance `MemoryNode` (`importance=8`) on `knower` about `actor`; if `actor` is the player and `knower` is in the player's circle, nudge a household word / talk cue.
- **Council, Fealty & Alliance Teeth:**
  - Add 1 compact cue line to `council_division.voter_block` (`810-846`) when the voter holds `reproach` (envy) or `admires` toward the motion's mover/subject, or when a pious/clergy voter sits under an `excommunicated` lord.
  - Add `"envious"` (`reproach`) and `"excommunicated_lord"` tags to `swearing._why_tags` (`995-1009`) and apply an excommunication acceptance penalty in `alliances.py` and `contracts.py` for pious same-faith rulers.

### Loop 6 — Faith, Confession, Fasting & Relics (`confession.py`, `pilgrimage_vows.py`, `drama_engine.py`, `keep_table.py`, `feasts.py`)
- **Live Chapel Confession Narration (`drama_engine.py:4590`, `confession.py:115, 332`):** Capture `chapel_confession_beat`'s return dict using live `character_locations` (not static `LOCATED_IN`) and emit `narration` into the room feed when the player stands in the chapel (feeding overheard sins cleanly into Deeds/Matters).
- **`penance_fasts` Live Loop (`confession.py:217, 305`, `keep_table.py`, `feasts.py`):** Check active fasts at table/feasts (breaking fast voids penance; keeping fast earns modest `Temperate`/`Zealous` bump) + 1 compact volatile prompt cue while fasting.
- **Confession Seal Pressure, Pilgrim Badges & Stolen Relics:** Expose a dark `try_break_seal` hook for Spymasters/blackmailers investigating a sealed deed held by a Deceitful priest; give `has_pilgrim_badge` a subtle pious regard cue with clergy/Zealous NPCs; on `pilgrimage_vows.steal_shrine_relic`, notify the county church head to open a sacrilege inquiry and send a furious bishop's letter.

### Loop 7 — Countryside Crises & Occult Undercurrents (`outlaw_sites.py`, `construction_jobs.py`, `laundry_engine.py`, `witch_social.py`, `vampire.py`)
- **Outlaw Hideouts & Work-Site / Laundry Crises:**
  - Surface known active county `Bandit Hideout` / `Smuggler's Cove` sites as Matter helpers (*Ride out* / *Dispatch Marshal & knights* / *Parley or take a cut* via `parley_bribe_or_extort`).
  - Wire `construction_jobs.daily_site_pass` injuries (`:335`, `resolve_injury('care' | 'press')`) and `laundry_engine` `station_jobs.on_stall` to `word.send_word` / Matter helpers so the Foreman/Steward brings site injuries & keep staffing snags to court.
- **Autonomous NPC Witches & Age-14 Vampire Awakening:**
  - Add a rare monthly NPC-to-NPC step in `witch_social.daily_witch_pass` reusing `npc_accepts_craft_offer` + `commission_craft` and `form_or_join_coven`, plus zero-oracle bedside `Wax Hex Poppet` discovery by chambermaids/searchers as a Matter helper.
  - In `vampire.awaken_dormant_due` (`:436`), fire an urgent household `word.send_word` when a player's child or household youth awakens blood-mad at 14, and add 1 compact sire/childe clause to `vampire.state_lines`.

---

## 3. Swarm Execution Architecture

### Wave 1 — 5 Strictly Disjoint Parallel Builders (`workspace:"share"`)

| Worker | Scope | Disjoint Owned Files | Net Prod Line Budget | Required Targeted Probes |
|---|---|---|---|---|
| `breaks-and-virtues` | Loop 1 (`affect.break_soul` real confess/strike/witnesses, `last_break_day` cues, `Withdrawal` stress/rolls) + Loop 5 (`virtues` grace/disillusion memories, `reproach`/`admires`/`excommunicated` in council, swearing, alliances) *(SOLE owner of `virtues.py` & `dialogue_dynamic_ext.py`!)* | `backend/db/affect.py`, `backend/db/temp_traits_engine.py`, `backend/db/challenge.py`, `backend/db/virtues.py`, `backend/db/swearing.py`, `backend/db/alliances.py`, `backend/db/council_division.py`, `backend/dialogue_dynamic_ext.py` (+ probes) | <= 340 lines | `feelings_cap_probe`, `temp_traits_probe`, `esteem_probe`, `deed_reaction_probe`, `swearing_probe`, `division_probe`, new `breaks_virtues_probe`, `null_insert_probe` |
| `feudal-statecraft` | Loop 2 (player Relief collect/forgive, Customary Aids, King's Fifteenth in council, `protection` neighbours begging for player's banner) *(SOLE owner of `matters.py` in Wave 1!)* | `backend/db/feudal_dues.py`, `backend/db/subsidy.py`, `backend/db/protection.py`, `backend/db/matters.py` (+ probes) | <= 320 lines | `feudal_dues_probe`, `subsidy_probe`, `protection_probe`, `war_feudal_levers_probe`, `coin_conservation_probe`, new `feudal_player_probe`, `null_insert_probe` |
| `fosterage-wards` | Loop 3 (quarterly ward skill/bond growth, annual letters, age-16 graduation/recall/match Matter helper, war deterrence & wartime ward-hostage dilemma) + `contracts.py` excommunication penalty | `backend/db/contracts.py`, `backend/db/kin_abroad.py`, `backend/db/lifecycle_engine.py`, `backend/db/war_engine.py`, `backend/db/dungeon.py` (+ probes) | <= 300 lines | `war_want_probe`, `war_rate_probe`, `dungeon_living_cells_probe`, new `fosterage_wards_probe`, `null_insert_probe` |
| `gatherings-jealousy` | Loop 4 (`bestow_favour` & `hunt_slip_away` -> `jealousy_heat` + `outrance` rival challenges + `rumours.invent_daily`; tournament/hunt assassinations -> zero-oracle `found_slain` inquiries + `case_trail`) | `backend/db/tournaments.py`, `backend/db/hunts.py`, `backend/db/jealousy_heat.py`, `backend/db/rumours.py`, `backend/db/case_trail.py` (+ probes) | <= 300 lines | `tournaments_probe`, `hunts_probe`, `jealousy_heat_probe`, `case_trail_probe`, `case_npc_tales_probe`, new `gatherings_drama_probe`, `null_insert_probe` |
| `faith-countryside-occult` | Loop 6 (live `chapel_confession_beat`, `penance_fasts` at tables/feasts, `try_break_seal` hook, `has_pilgrim_badge`, stolen `shrine_relic` sacrilege) + Loop 7 (outlaw hideouts, work-site injury & laundry stall notifications, autonomous NPC witches/poppet discovery, age-14 vampire awakening alarm + sire/childe line) | `backend/db/confession.py`, `backend/db/pilgrimage_vows.py`, `backend/db/drama_engine.py`, `backend/db/keep_table.py`, `backend/db/feasts.py`, `backend/db/outlaw_sites.py`, `backend/db/construction_jobs.py`, `backend/db/laundry_engine.py`, `backend/db/witch_social.py`, `backend/db/vampire.py` (+ probes) | <= 380 lines | `confession_probe`, `living_keepers_pilgrims_probe`, `keep_food_feast_probe`, `living_outlaws_maritime_probe`, `living_construction_probe`, `station_jobs_laundry_probe`, `witch_experience_probe`, `vampire_span_probe`, new `living_loops_probe`, `null_insert_probe` |

### Wave 2 — Integration (`matters.py` / `idle_engine.py` / `officer_missions.py` Glue) & Adversarial Diff Review
1. Merge all 5 Wave 1 branches into `integrator` and wire the narrow registration hooks (~40–60 lines total):
   - Register Loop 3 (ward graduation/hostage) and Loop 7 (outlaw hideout, work-site injury, laundry stall, bedside poppet) Matter adapters in `matters.py`.
   - Wire Loop 1 `Withdrawal` drink/bottle boost into `idle_engine.py` and Loop 6 `try_break_seal` into `officer_missions.py` / `blackmail.py` + `penance_fasts` compact cue into `dialogue_dynamic_ext.py`.
2. Run **ONE adversarial diff review** (`reviewer`, read-only) auditing truth oracles (`found_slain`, `hex_poppet`), Kuzu Law #10, Virtue Axis, coin conservation, station/laundry invariants, and prompt caps. Fix and pin every blocker.

### Wave 3 — Live `llama-server` Emergent Loop Verification
- Run a focused live `llama-server` soak on a copied world verifying zero tracebacks/500s, clean `damage_scan`, compact prompt sizes, and live triggering of key connected loops (breaking point, tournament/hunt jealousy & inquiry, feudal/ward matters, chapel confession, and outlaw/injury alerts), cleaning up all temp worlds and stopping `llama-server`.

### Wave 4 — Final Merge Gate to `worldtick-clock`
1. `cd game; npm.cmd run typecheck` -> exit `0`.
2. Promote the 5 new epic probes (`breaks_virtues_probe`, `feudal_player_probe`, `fosterage_wards_probe`, `gatherings_drama_probe`, `living_loops_probe`) to `backend/db/probe_tiers.json` (`core`).
3. `backend\.venv\Scripts\python.exe backend\db\run_probes.py --tier core -j 8` -> **100% GREEN** (`0` NEW-fail, `0` Crashed, `0` Skipped).
4. Close matching `OI-*` entries (`OI-2163`, `OI-2164`, `OI-2180`, etc.) in `docs/OPEN_ITEMS.md` & `docs/OPEN_ITEMS_RESOLVED.md`; run `tools/wt_clean.py --apply --force --prune-branches`; leave `master` untouched.
