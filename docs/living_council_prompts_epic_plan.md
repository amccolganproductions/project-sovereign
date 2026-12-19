# Epic 1: Prompts, Idle Brain & Living Council — Swarm Execution Plan

> **Locked from `/grill-me` (2026-12-18)** following the 3-angle Living-World, Council & Prompt Audit and Crime Depth Epic merge (`77ae192c` on `worldtick-clock`).
> **Companion plan:** [docs/living_world_loops_epic_plan.md](living_world_loops_epic_plan.md) (Epic 2 — stacked cleanly right after Epic 1 merges green on `worldtick-clock` so zero builders collide on `matters.py` or `idle_engine.py`).
> **Execution mode:** Thorough 4-wave `/swarm` (5 disjoint Wave 1 `workspace:"share"` builders -> Wave 2 integration & adversarial diff review -> Wave 3 live `llama-server` soak & tune-retest -> Wave 4 `--tier core` 100% green + `npm.cmd run typecheck` merge gate onto `worldtick-clock`).

---

## 1. Strategic Goals & Non-Negotiable Invariants

This epic fixes every major blind spot in NPC idle brains and LLM prompts, rips out the remaining hidden decision RNG gates, transforms council offices from silent desk-warmers into active, trait-shaped actors (with fortnightly "Reports of the Table", modest discretionary purses, true outlying-county non-omniscience, and clean empty-council cancellation), and replaces instant Month-1 skimming catches with slow-burn Steward & Marshal corruption.

### Hard Invariants (Every Worker Must Enforce)
1. **Six truth oracles stay closed (`docs/OPEN_ITEMS.md:79,141`):** Never reveal hidden traits, ground-truth doers on `*_unknown` deeds, or live outlying-county secrets without an officer visit/patrol/courier; `charge_names_doer` stays intact.
2. **Kuzu Laws (`AGENTS.md`):** Never insert a node with a `STRING` column `NULL` (`null_insert_probe`), never write `LIMIT 1` without `ORDER BY`, never use correlated `EXISTS{}`, never store mutable queues in `Structure.blob`, and never open a live world DB read-write.
3. **Virtue Axis Law (`AGENTS.md`):** Route every in-play esteem change through `virtues.judge()`; never write `ESTEEM_OF` directly. Verify `esteem_probe` + `deed_reaction_probe`.
4. **LLM Prompt Law (`AGENTS.md`):** Zero quoted sample lines or quoted forbidden cliché lists; cap every dynamic prompt addition to `<= 2–3` short sentences; `json_object` responses MUST pass `thinking_budget_tokens: 0` + `extract_json_block`.
5. **Coin Conservation & Determinism:** Every discretionary purse outlay, trade deal, repair, informant payment, and Marshal wage skim MUST conserve coin (`coin_conservation_probe` 100% green) and use keyed `h01`/`crc32` hashes (never `random` on shared state).
6. **UI Scaling Law (`AGENTS.md`):** Any UI addition (`CouncilPanel.ts`) mounts under `#ui`, respects `--ui-scale` / `zoomOf` / no raw `vh`/`vw`, and passes worktree `tsc.cmd`.
7. **Worktree Hygiene (`sovereign-epic-swarm`):** Spawn builders with `workspace:"share"`. Never junction `.venv`, `worlds/`, `models/`, or `node_modules`. Clean all temp worlds before reporting; remove worktrees only via `tools/wt_clean.py`.

---

## 2. Locked Design Decisions

### A. Idle-Brain Blind Spots, Remaining Decision RNG Gates & Officer Bribes
- **Fix 3 critical idle-brain blind spots (`idle_engine.py`, `idle_render.py`, `snapshot_facts.py`, `current_thread.py`):**
  1. Compute self `current_mood` in `_snapshot_context` (`idle_engine.py:3996`) via `main.mood_for(...)` (matching bystanders at `4777`) instead of raw `main.character_moods.get(cid)` (usually `None`) — immediately activating `"Your mood:"` and feeding live `angry` mood into our deterministic `strike` / `begin_scheme` unlocks.
  2. Surface non-health temp traits (`Drunk`, `Tipsy`, `Grieving`, `Frustrated`, `Pregnant`), ailment `detail` (wound location), and `physical_traits` in `idle_render._who()` / `_body()` (currently silently dropped whenever `trait_play` is non-empty!).
  3. Add `ESTEEM_OF` (`score`, `admires`, `reproach`) to `snapshot_facts.gather` + `idle_render._feel_phrase()`, compute `ctx["jealousy"]` unconditionally (outside `if not grudge:`), wire it into `_scheme_offer_open`, and render a compact 1-line jealousy cue in `idle_render._body()` when `heat >= 35`.
- **Remove the remaining 4 decision RNG gates & upgrade `accost_on_entry`:**
  - Replace `_tale_offers` (`18440`), `_suspicion_offers` (`17979`), and `_gossip_offers` (`18240`) daily `_h01` coin flips with deterministic eligibility + cooldown + top-N juiciness ranking (let the LLM decide!).
  - Remove the blind 30% `poison_plot` coin flip in `_execute` `begin_scheme` (`15659`) so lethal plots only come from explicit `begin_plot` (`plot_keep`).
  - Make `accost_on_entry` (`8747`) driven by real relationship/state urgency (grudge, lover, high opinion, angry/jovial/drunk mood, low fear) with only a mild room-crowd pace cap so entering a room isn't 100% accosted.
- **Give non-accuser officer `bribe` real teeth (`idle_engine.py:18780-18866`, `idle_render.py:1167-1172`):**
  - Corruptible / non-Honest officer who takes a bribe actually suppresses/buries a finding or stalls the inquiry (reusing `cover_up` / `CaseNode.detail` conventions and minting a secret `bribery`/`complicity` trail); an `Honest`/`Just` officer refuses and calls `crime_actions.record_bribery`.
  - Fix `idle_render.py` bullets: `bribe` (coin cost + witness instant-press / officer bribery crime), `pick_lock` (iron lock + target room name + `housebreaking` crime + standing-room eyes + rattle), `steal`/`strike`/`enter_uninvited`/`listen_at_door` (eligible marks, court = moot or shire, steel lethality, felt-pickpocket fight risk, `listen_at_door` non-criminal status), `confront_person`, `gossip`, and clean up retired Sims bars (`hunger`/`social`/`ease`/`love`/`purpose` & sleep collapse) from `IDLE_BODY_AND_HEART` (`5131-5135`).
- **Fix JSON reliability & away roster:**
  - Fix `_decide_summons_llm` (`14820`: `max_tokens=220, thinking=120`) and `_decide_paternity_llm` (`14946`: `max_tokens=160, thinking=120`) to use `thinking_budget_tokens: 0`, `max_tokens=350/250`, and `extract_json_block`.
  - Fix `[actor] X: no resolve in` log truncation spam (`idle_engine.py:5943-5948`).
  - Extend `travelling_roster()` (`3138`) to include active `start_errand` / inspection / `knight_patrol` journeys (showing destination + rough ETA for official rides, and veiled `"out on business"` for secret Spymaster outings).

### B. Parley Prompt, Grammar & LLM Prompt Law Repair
- **`eat` & `offer_drink` (`deed_menu.py:2269`, `dialogue_prompts.py:306`):** Add `can_eat` gating + `_act("eat")` in `deed_menu.py` matching `dialogue_actions.py:2222-2246`, and document `'offer_drink'` in `dialogue_prompts.py`.
- **`command` rank filter (`deed_menu.py:2248`, `dialogue_prompts.py:303`):** Filter `cmd_targets` via `_commander_outranks` so non-nobles/peers don't see `command`; clarify parley refusal.
- **Council `vote` & `leave_room` (`deed_menu.py:2687, 2701`, `dialogue_dynamic_prompts.py:423`):** Lock `props["vote"] = {"type": "null"}` unless `menu.get("division_live")`; suppress `(set leave_room true)` during formal sittings.
- **`blackmail` & `slander` (`dialogue_dynamic_ext.py:1344-1366`, `rumours.py:47-65`):** Parameterize `{target_name}`/`{pronoun}` on `DYN_MENU_BLACKMAIL_HOLDER`, warn that unwhispered demands with third parties record `extorted`; note on target prompt that compliance buys temporary silence (not erasure) and refusal presses/exposes; clarify `invent_tale`/`bring_tale` `slander` crime.
- **Action nuance & Law #1–#3 cleanup:** Clarify `touch` (unilateral, `caress` romantic sight/jealousy), `offer` (`intercourse` requires intimate hold), `whisper` (heard by all talk members), `break_up` (ends bond, not permanent bar), `undress` (witness scandal). Remove pink-elephant `"You are with child"` from `DYN_PREG_UNAWARE` (`372`), replace quoted samples in `DYN_PREG_SUSPECT_*` (`354-367`) and `reckoning.py:92-94`, replace quoted modern AI clichés in `dialogue_prompts.py:55-75` with habit descriptions, and cap volatile menu reminder stacking in `deed_menu.menu_prompt_lines`.

### C. Living Council Rhythm, Fortnightly Reports & Empty-Sitting Cancellation
- **Chancellor eve-of-sitting empty-agenda check (`council_session.py`, `matters.py`, `word.py`, `bearer.py`):**
  - On non-report Mon/Wed sittings with `0` actionable matters and `0` fresh trip reports (ignoring stale worldgen `standing_matter`), Chancellor sends a soul-voiced letter (or morning walk-up when home) stamped with `council_check:<ev_id>` (`cancel_sitting` -> `EventNode.state = 'cancelled'` + `word.lapse_council_word()`, vs `hold_sitting` -> "Let it sit — I have business").
  - Fix `sit_without_lord` (`council_session.py:3592-3690`) to skip `_tell_absent` and coin-flip `dooms_without_you` when `0` structured items exist.
- **Fortnightly "Reports of the Table" & Per-Office Briefing Slate (`council_briefing.py`, `finance_facts.py`):**
  - Every 14 days (1st council day of each fortnight), sitting opens with concise per-office reports (`<= 2` short fact sentences per seated officer!) summarizing trips, county status, and discretionary purse outlays/hires.
  - Wire **Marshal** active wars (`war_view.card`, `perceived_side_ratio`, sieges, fatigue, ally calls, manpower, patrol debriefs), **Steward** town fortune/camps/burnt quarters (`town_growth.news_lines`), works/injuries (`construction_jobs`), estate larder (`estate_yields`), dated county stores, **Chaplain** new `office == "chaplain"` branch (public faith split only, fervor, heresy/church court, conversion missions), **Chancellor** dynastic/heir/marriage/audit status, **Spymaster** war intents/home watch/book espionage.
  - Promote **Master of Works** in `OFFICE_PRECEDENCE` (`council_session.py:160-171`) and raise Marshal/Spymaster formal role-fact trim `4 -> 5`.
- **Tableable Strategic Motions (`matters.py`, `council_division.py`):** Enable tabling `war_counsel` (active war / `sure` threat), `town_relief` (`FORTUNE_FAILING` burnt/camp town), and `order_inspection` (dispatch officer to stale outlying county/border).

### D. Active Councillors, Domestic Inspections, True Outlying Non-Omniscience & Discretionary Purses
- **4 Domestic Inspection Missions + Autonomous Routine Rotation (`council_inspections.py`, `officer_missions.py`):**
  - `inspect_county` (Steward — town/reeve/stores/works/estate), `inspect_garrison` / `border_recon` (Marshal — walls/manpower/bandits/frontier hosts), `circuit_eyre` (Chancellor — county rolls/unrest/Steward cross-check), `pastoral_visitation` (Chaplain — parishes/faith/alms/church court), plus covert Spymaster town/border outings (`public=False`).
  - Reuses `noble_travel.start_errand` (cross-county) + `errand_journey._leg_row` (seat-county). Diligent/competent officers **autonomously rotate routine county visits** so the player never faces tedious double-checking, while Lazy/Craven ones slack off.
- **True Outlying-County Non-Omniscience (`poi_reports.py`) & `knight_patrol` Debrief (`knights.py:3051`):**
  - Seat county refreshes via in-keep officers/town walks; outlying held counties refresh **only** when a councillor rides there, a `knight_patrol` returns (hooking `knights.py:3051` to record observed towns/camps/bandit clashes/border hosts instead of discarding them!), a courier arrives (`carriers.py`), or the lord visits. Counties unvisited `> 60` days report *"no word since <date>"*. Dishonest Stewards soften bad news (`softened=True`) until a Chancellor `circuit_eyre` or player visit catches them.
- **Modest Discretionary Office Purse (coin-conserving!):**
  - Capped fortnightly discretionary allowance per office (Steward urgent repairs / bargain grain-timber trades / clerk-bailiff scouting; Marshal watch supplies / knight-guard scouting; Chaplain emergency alms / scribe-clergy scouting; Spymaster local informant coin; Chancellor envoy/match scouting). Every outlay is coin-conserved and logged into `office_actions` for the fortnightly "Reports of the Table"; big commitments still wait for the lord's seal.
- **Away Visibility (`statecraft_api.py`, `CouncilPanel.ts`):** Display clear seat away status (`"Inspecting Wychhope (~2d)"` vs `"Out on business"` for secret Spymaster rides) under `#ui` obeying all 4 UI scaling rules.

### E. Slow-Burn Corruption, Officer Alibis & Ambiguous Shortfall Mysteries
- **Fix instant Month-1 skim detection (`finance_audit.py:70, 390`, `council_intel.py:65, 415`):**
  - Replace `finance_audit.py`'s per-soul `P_EYE = 0.25` witness loop (`1 - 0.75^8 = 90%` instant catch!) with a single low monthly leak roll (`~0.10–0.14`, damped by the officer's Intrigue/Stewardship, keyed `h01`) that yields a **zero-oracle `*_unknown` shortfall signal** rather than naming the culprit outright unless someone physically caught them red-handed or uncovered the `hidden_tally`.
  - Lower `council_intel.py` `CULPRIT_BASE` (`0.15 -> 0.06`, opposed by the officer's Intrigue); early Spymaster whispers flag *"coin is leaking from <County>'s renders / garrison payroll"* (`told_unknown`) before naming a suspect, keeping genuine mystery across months.
- **Plausible Cover Stories / Alibis (Ambiguity Between Skimming, Theft, Bandits, Crooked Reeves & Commodity Spoilage):**
  - Every skimming Steward or wage-pocketing Marshal stamps a **deterministic plausible cover story (`alibi`)** into the books/fortnightly report (Steward: *"bandits struck the Wychhope render cart"*, *"bad harvest / reeve came up short"*, *"damp/weevil spoilage in the granary"*, *"poor market price on surplus wool/grain"*, *"repair overrun on the mill"*; Marshal: *"extra watchmen hired for road bandits"*, *"lost mounts & broken harness"*, *"garrison sick-pay"*).
  - **Commodity skimming (off-the-books sales):** Instead of only clipping the cash render line every month, dishonest Stewards can also skim by quietly diverting surplus county store/estate commodities (`grain_sack`, `flour_sack`, `ale_cask`, `fish_barrel`, wool/timber via `carts.py` / `econ_state` stores), booking the loss as *"spoilage / poor price"* while pocketing the real sale coin (100% coin-conserved + `hidden_tally` entry).
  - **Physical ground-truth trails (Reeve ledgers & Bandit memories):**
    - **Reeve's own receipt roll (`render_ride.py` `town_reports` 6-month history):** Keep a 6-month per-town receipt ledger (`delivered_d`, `robbed_d`, `mkey`) owned by each town Reeve so cross-checking with the Reeve shows the exact sum handed to the Steward's clerk.
    - **Real bandit witness memories (`render_ride.py:400`, `carts.py` / `outlaw_sites.py`):** Whenever bandits *actually* strike a render ride or county trade cart, write a first-person `MemoryNode` (and keep the `Deed` / road robbery record) on the robbed Reeve / Carter / Courier. If bandits truly struck, the witness remembers it; if the Steward invented a bandit alibi, the Reeve & Carter have zero bandit memory and clean receipts!
  - **Zero-oracle first discovery (`*_unknown`) & cracking the alibi:**
    - Missing coin or missing grain/stores first surfaces as an **ambiguous shortfall inquiry (`*_unknown`)** — genuinely indistinguishable at face value from real `outlaw_sites` banditry, a crooked `reeves.py` reeve, common strongbox `theft`, real spoilage, or an inside skim.
    - A Chancellor `circuit_eyre` / Reeve receipt check, Carter/Market Warden word (contradicting *"spoilage"* or *"bandits"*), Muster Roll headcount check (contradicting Marshal ghost soldiers), or chamber `search` uncovering `hidden_tally` cracks the alibi on the Case Board. Accusing someone before breaking the alibi risks `thin_proof` tyranny blowback!
- **Marshal Ghost-Soldier / Army-Wage & Discretionary-Purse Skimming (`finance_military.py`, `finance_engine.py`, `cooked_books.py`):**
  - Dishonest/Greedy Marshals can quietly pocket `8–15%` of monthly retinue/garrison wages (coin-conserved into Marshal's purse + secret `embezzlement` deed + `muster_roll`/`hidden_tally` mismatch + written alibi), and corrupt officers can skim from discretionary purses — quietly draining coffers for months until the alibi cracks.

---

## 3. Swarm Execution Architecture

### Wave 1 — 5 Strictly Disjoint Parallel Builders (`workspace:"share"`)

| Worker | Scope | Disjoint Owned Files | Net Prod Line Budget | Required Targeted Probes |
|---|---|---|---|---|
| `idle-brain-repair` | 3 idle-brain blind spots (`mood_for`, temp/physical traits, `ESTEEM_OF`+`jealousy`), remove 4 RNG gates + state `accost`, officer `bribe` teeth, idle prompt fixes, summons/paternity JSON fix, `travelling_roster` | `backend/db/idle_engine.py`, `backend/db/idle_render.py`, `backend/db/snapshot_facts.py`, `backend/db/current_thread.py` (+ probes) | <= 350 lines | `calm_b2_probe`, `idle_loops_probe`, `idle_hotfix_probe`, `npc_crime_probe`, `jealousy_heat_probe`, `case_npc_tales_probe`, `plot_counterplay_probe`, new `idle_brain_probe`, `null_insert_probe` |
| `parley-prompt-law` | `eat`/`offer_drink`, `command` rank filter, council `vote` grammar lock + `leave_room`, `blackmail`/`slander`/action nuance, `DYN_PREG_UNAWARE`, cliché/example cleanup *(SOLE owner of prompt/deed registries!)* | `backend/dialogue_prompts.py`, `backend/dialogue_dynamic_ext.py`, `backend/dialogue_dynamic_prompts.py`, `backend/dialogue_actions.py`, `backend/db/deed_menu.py`, `backend/db/rumours.py`, `backend/db/reckoning.py`, `backend/parley_turn.py` (+ probes) | <= 280 lines | `deed_channel_probe`, `player_chips_probe`, `parley_first_probe`, `blackmail_parley_probe`, `division_probe`, `esteem_probe`, `deed_reaction_probe`, new `prompt_truth_probe`, `null_insert_probe` |
| `council-rhythm-agenda` | Chancellor empty-agenda ask/cancel (`cancelled`), fortnightly "Reports of the Table", per-office briefing slate (+ Chaplain, Marshal wars, Master of Works precedence), tableable strategic motions | `backend/db/council_session.py`, `backend/db/council_division.py`, `backend/db/council_absent.py`, `backend/db/finance_facts.py`, `backend/db/matters.py`, `backend/db/word.py`, `backend/db/bearer.py`, NEW `backend/db/council_briefing.py` (+ probes) | <= 380 lines | `council_absent_driver_probe`, `council_minutes_probe`, `council_door_probe`, `council_fiscal_probe`, `council_recs_probe`, `word_probe`, new `living_council_probe`, `null_insert_probe` |
| `active-councillors` | 4 domestic inspection missions + autonomous routine rotation, true outlying non-omniscience in `poi_reports`, `knight_patrol` debrief, discretionary office purses, `CouncilPanel.ts` away status | `backend/db/officer_missions.py`, `backend/db/poi_reports.py`, `backend/db/knights.py`, `backend/db/noble_travel.py`, `backend/db/errand_journey.py`, `backend/statecraft_api.py`, `game/src/ui/CouncilPanel.ts`, NEW `backend/db/council_inspections.py` (+ probes) | <= 380 lines | `knights_probe`, `officer_proposals_probe`, `statecraft_books_probe`, `book_espionage_probe`, new `active_councillors_probe`, `null_insert_probe` (+ worktree `tsc.cmd`) |
| `slowburn-corruption` | Fix `finance_audit` per-soul `P_EYE` & `council_intel` instant catch, add officer alibis & ambiguous `*_unknown` shortfall inquiries (bandits/reeve/theft/spoilage/skim), add Reeve 6-month receipt roll + bandit witness `MemoryNode`s on reeves/carters, add commodity-sale skimming + Marshal army-wage & discretionary-purse skimming | `backend/db/finance_audit.py`, `backend/db/council_intel.py`, `backend/db/cooked_books.py`, `backend/db/finance_military.py`, `backend/db/finance_engine.py`, `backend/db/render_ride.py`, `backend/db/carts.py` (+ probes) | <= 380 lines | `audit_probe`, `cooked_books_probe`, `intel_probe`, `carts_probe`, `coin_conservation_probe`, new `slowburn_corruption_probe`, `null_insert_probe` |

### Wave 2 — Integration (`main.py` ~15-line convene/idle glue) & Adversarial Diff Review
1. Merge all 5 Wave 1 branches into an `integrator` `share` workspace and wire the tiny cross-slice hooks (`main.py` council convene passing `council_briefing` & `office_actions`; `idle_engine.py` calling `council_inspections.maybe_autonomous_errand`).
2. Run **ONE adversarial diff review** (`reviewer`, read-only) checking Six Truth Oracles, Kuzu Law #10, coin conservation, Virtue Axis, LLM Prompt Law, UI scaling on `CouncilPanel.ts`, and `CaseNode`/`GameState` JSON clobbering. Fix every blocker and pin a regression assertion.

### Wave 3 — Live `llama-server` (`Gemma-4-26B-A4B`) Verification Soak
- Boot a copied world on an ephemeral port (NEVER `:8000`) with `llama-server` on `:8080`, verify:
  - Idle NPCs visibly reflect live `mood_for`, `Drunk`/`Grieving`/`Pregnant`, `ESTEEM_OF`, and `jealousy_heat` with zero `no resolve in` spam and zero summons/paternity JSON truncations.
  - Empty Mon/Wed council sends Chancellor ask-to-cancel letter -> cancelling suppresses summons & `_tell_absent`.
  - Fortnightly report sitting opens cleanly with Marshal war/patrol, Steward town/works/discretionary outlay, and Chaplain faith briefings; away councillor shows clean `travelling_roster` + `CouncilPanel` status.
  - Stop `llama-server` and delete all temp worlds afterwards.

### Wave 4 — Final Merge Gate to `worldtick-clock`
1. `cd game; npm.cmd run typecheck` -> exit `0`.
2. Promote the 5 new epic probes (`idle_brain_probe`, `prompt_truth_probe`, `living_council_probe`, `active_councillors_probe`, `slowburn_corruption_probe`) to `backend/db/probe_tiers.json` (`core`).
3. `backend\.venv\Scripts\python.exe backend\db\run_probes.py --tier core -j 8` -> **100% GREEN** (`0` NEW-fail, `0` Crashed, `0` Skipped).
4. Close matching items in `docs/OPEN_ITEMS.md` & record in `docs/OPEN_ITEMS_RESOLVED.md`; run `tools/wt_clean.py --apply --force --prune-branches`; leave `master` untouched.
