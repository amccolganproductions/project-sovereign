# Macro economy — HANDOFF (written 2026-10-24 evening, before any compaction)

Read first: `plans/macro-economy.md` (design v1 + the BINDING v2 section + 14 + M7), memory
`economy-balance-sim-1024.md` and `long-runs-hold-pc-awake.md`. The user is AFK for the night:
"carry on until you are happy"; nothing merges without them.

## Branches / worktrees
- `econ-leftovers` (.claude/worktrees/econ-leftovers): harness v1 + span phantom fix + plan. Base of macro-econ.
- `macro-econ` (.claude/worktrees/macro-econ): THE EPIC. Commits: 641b4fe5 wave 1, 2a94b457 harness
  columns, 9b..(npc_debt_probe), d13f0a72 PC-awake (CLAUDE.md + harness), 5f26c94f wave 2 + M7,
  01f91b45 harness council_swaps wrapper fix.
- `probe-repin` (.claude/worktrees/probe-repin): 4d615dc4 — testbed -> northwatchmoor-81ea56, seven
  probes re-pinned (pass on both worlds). Merge with macro-econ at the gate.
- Sim snapshots (detached, never edit): macro-sim-w1 (2a94b457), macro-sim-w2 (01f91b45).

## Sim data (logs/balance/runs, main checkout; analysis script in the session scratchpad analyze.py —
## copy it to logs/balance/analyze.py if the scratchpad is gone)
- pre_* (1bb32 boot-cache world; 5 yrs): base, base2 (1 yr, identical = deterministic), stew, tax,
  notrade, focus (44 months). Findings in the memory file / below.
- pre2_base (protected src world, 3 yrs) = the pre-epic baseline for pre-vs-post comparison.
- w1_base (wave 1 only, 3 yrs): overshoot — every count rich (median x3.9), dukes bleeding, kings
  bankrupt -> fixed by "households by MEANS" (finance_engine._npc_household + fm.HOUSEHOLD_*).
- e_base / e_stew / e_tax / e_notrade (macro-sim-w2, 5 yrs): RUNNING since ~18:15 (relaunched after
  the council_swaps wrapper bug). ~2 h. These are the post-epic results.
- Launch: `logs/balance/launch.sh <tag> <variant> <years> [worktree]` (SRC = logs/balance/src/nwm).

## Pre-epic findings (5 years, NPC counts)
Median chest flat (16.8k->18.2k); top 10% x12; Gini 0.34->0.70; kings at 0 (clamp minted ~1.3k/mo);
dukes bleed; total coin x12.8 (cog margins: 45k d max per voyage); steward +-12% render (but NPC
finances ignored the council steward - bug); harsh tax backfires (+23% render, +83 unrest, -3.8k
gold); focus trade/stores both lose; notrade: median unchanged, mean -38k (ports); unrest calm,
NPC riots never armed; 11 wars, 5 holder changes.

## Open / next
1. Analyse e_* vs pre2_base (and variants vs e_base). Targets: a spread (some counties in debt/
   receivership, some rich), movement both ways, kings/dukes solvent-ish, risings RARE and earned
   (count `log:risings_log` events), steward/tax levers still matter, merchants no longer a mint.
   Tune knobs (fm.HOUSEHOLD_*, graft GRAFT_DIV/baseline, risings thresholds, ruler_ai LORDLY_*/
   ACUTE_*/AUDIT_*, PROD_DUES_PCT, MARGIN_CAP_PCT) and re-run if needed (2 h per round).
2. M7 live A/B agent running (realm_facts_live_smoke.py, llama-server from llama_runtime.json) —
   fix any parroting/leaking wording in realm_facts.py myself (prompt text is Opus's).
3. Gate: merge probe-repin into macro-econ; war_probe (non-soak) + the touched probes; then the FULL
   suite ONCE (`run_probes.py --all --soak` — war/finance/manpower epic) with llama-server UP and RAM
   checked, PC held awake. probe_finances G was 147/147 after the configure->ensure_schema fix.
4. Report artifact for the user (before/after charts) — load artifact-design + dataviz skills.
5. OPEN_ITEMS: delete "trade_catalog repeats prices" (already fixed) and the span_engine phantom
   item; add: NPC theft-at-70 not armed; player titles never rise (v1); winner does not move seat
   after a rising; NPC carts/cogs; merchants as NPC lenders; realm news to the player's household
   about a liege's bankruptcy (only depositions by letter); harness wrappers are fixed-arity.
6. Memory: update economy-balance-sim-1024.md with the outcome.

## Update 19:10
- e_* (01f91b45, harness wrapper fixed) running, done ~20:30. At 2 yrs: median count x2.07, 0 realms in
  debt, kings solvent (~6.5k), Gini 0.49, merchants 0.4M (was 4.1M), riots 6, pressure max 66, 4 claims,
  no rising yet; stew +-12% render; harsh tax +31% render/+39 unrest; notrade median RICHER (+5% render:
  robbed trains feed banditry).
- Tuning round 1 committed 092c6811 (hysteresis LORDLY_KEEP_MONTHS=2, HOUSEHOLD_SCALE_MAX 5, PROD_DUES 5%);
  t1_base (macro-sim-t1, 5 yrs) launched ~19:10 -> compare to e_base: want some realms indebted/bankrupt.
- M7 A/B done and fixed (e2b1201a); llama-server LEFT UP on :8080 for the gate suite (stop it after).
- --changed probe run on macro-econ (merged probe-repin): 229/232; fails = ruler_ai perf 1.26 s (load),
  dark/wild_menu timeouts (llama was down), span_probe 2400 s timeout (load) -> recheck at the gate solo.
- Perf question open: is the epic's daily pass slower (span_probe solo, base vs epic) — measure at gate.
