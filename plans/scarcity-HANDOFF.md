# Scarcity — HANDOFF (2026-10-24 night)

## >>> 10-26 EVENING: the scarcity thread ENDS here. Read this first in any new thread.
**Branch `scarcity`** (on `macro-econ`), worktree `.claude/worktrees/scarcity`. NOTHING is merged: the user
merges. The user runs the full suite (`run_probes.py --all --soak`, with llama-server up) before bed, then
hand-tests.

**What landed since 9a010a70 (fix1)**, newest first:
- c3a89db4 Economy book: your barns (Stores tab).
- 5eb6b8b2 Lords sell their barn surplus. The player's `barn_sales` envelope (keep / surplus_12 /
  surplus_6) and a Sell now.
- f80eb657 Multure in kind (1/16 of ground grain to the lord's barn); chartered market dues 15%; the
  bolder survey (x1.5 step, 12/24/36-month intervals).
- f0a89ad9 balance_sim's render wrapper takes `*a, **kw`. s12 was invalid without it.
- b8070ddc Argon's v2.19 diff review fixes.
- cb8c0a2b v2.19 P3: the survey, NPC tallage, misers spend, NPC usury; contentment raises output; the
  court table pays the folk; the UI.
- 73576edb v2.19 P1+P2: the market belongs to its folk (dues to the lord); outlets for the rich.
- c423a9af Argon's overnight review fixes.
- 877f13cb War ambition P2.
- 08c28b33 The overnight batch: holy sites, war ambition P1, the bread fix, the comb reviews.

**Sims (logs/balance/runs; summaries: `logs/scarcity/tools/s8_summary.py`, `who_holds.py`, `misers.py`,
`flows.py`):**

| run | title gold | county chest med | riots | wars | note |
|---|---|---|---|---|---|
| s10 | x0.48 | 1,399 | 43 | 1 | the commons double-taxed |
| s11 | x0.24 | 34 | 15 | 8 | the bread fix: commons fine, lords broke |
| s12b | x0.41 | 838 | 13 | 1 | v2.19 |
| s13 | x0.45 | 968 | 15 | 1 | multure etc.; famine worse (grain rotting in barns) |
| s14 | x0.43-0.47 | ~940 | 15-17 | 1-2 | barn sales run (98 barns stamped) but barns still hold ~72.7k sacks; famine unchanged (36-37 months) |

**s14 diagnosis: grain sits in the lords' barns while their counties go hungry.** A barn sells only what its
county's folk need AND can pay for. The hungry counties are the poor ones, and their folk cannot pay. The
counties that can pay are full. So the multure grain stays in the barns, the lords gain little and famine
does not ease.

**The next levers, for the next thread** (the user's call):
1. **A tax on bread** (the user's named fallback).
2. **Barn grain sold cheaper when the county is hungry,** at a dearth price the folk can meet: still real
   coin, and a lord who sells to the starving at a fair price earns their goodwill.
3. **NPC lords open their barns in famine** more readily (the open-barn edict exists; tune the AI's
   reach for it). Relief earns opinion and calms unrest.

The wars stay stalled while the lords are poor: ambitions die at the war-chest stage.

- **Coin is flat** (x1.5 is the month-1 seed).
- **The open balance question is the lords' income.** If s14 still shows them declining, the user's
  next lever is a TAX ON BREAD.
- **Wars stall when the lords are poor:** ambitions die at the war-chest stage.

**Plans for OTHER threads:**
- `plans/war-ambition.md`: P1-P2 built; **P3a/P3/P4/P5** (intel staffs, delivered reports, ruler
  knowledge in talk, the UI, the warning). Revisions 1 and 2 are binding.
- `plans/ways-up.md`: D1-D7 with Revision 1, and **D3 revised** (yield, pasture, room); sizes noted.
- The v2.16 exiled houses: the user's own thread.

**Known open items:** `docs/OPEN_ITEMS.md`, SCARCITY section (today's block at the top).

**Memory:** `low-memory-is-commit-not-ram.md`. Overnight runs stack beyond the probe gate; one heavy
probe at a time while sims run.


## >>> LATE NIGHT 10-25: fix1 COMMITTED (9a010a70). s10 sims and Argon's diff review RUNNING. Read this first.

**The s9 finding:** total coin x5.97 in five years. The land render was minted, and its counterweight
(household wages paid to nobody) now reaches real purses. Summary: `logs/scarcity/s9_summary.txt`.
The Opus review (`logs/scarcity/review/OPUS_REVIEW.md`) found 13 findings, all fixed in 9a010a70.

**USER decisions (10-25 night):**
- The folk pay the render and tallage. Only mines, exports and stakes mint.
- A pilgrimage needs a reason. BUILT.
- Holy sites (plan v2.18 B) APPROVED.
- War ambition (`plans/war-ambition.md`, rev 1 after Argon, with intel staffs, kin letters and
  delivered reports) accepted as a plan.
- BOTH are built AFTER s10.

**Running now:**
- s10_base, s10_stew, s10_tax: snapshot `.claude/worktrees/macro-sim-s10` = 9a010a70; output
  `logs/balance/runs/s10_*`; ~65 min each.
- Argon's diff review: `logs/scarcity/fix1/argon_out.json`.

**Next:**
1. Analyse s10 with `s8_summary.py` and `flows.py` (both in the scratchpad), against s8 and s9.
   Targets:
   - total coin x0.8-1.5;
   - how many counties are poverty-short;
   - riots;
   - wars per year;
   - the attackers' win share;
   - pilgrimages (now rarer).
2. Fix Argon's findings.
3. Holy sites, then war ambition (each with an Argon plan review and a diff review).
4. Then the full suite ONCE (`--all --soak`), with llama-server up.

**Open:** OPEN_ITEMS SCARCITY "fix1 leftovers": render modifiers now redistribute rather than create
(a content county should EARN more).

## >>> USER 10-25 evening: NO FABLE review for now (waiting for Fable 5.5). The whole-economy adversarial
## review before the gate is done by an OPUS agent instead (`Agent` with `model: opus`; it may use Gemini Flash
## readers for code reading). Same scope as the Fable notes below.

## >>> UPDATE: night 10-25 <<<
- **Committed:**
  - P5 B-WANTS + the hoard hook: d2134150 (probe_finances 148, coin_conservation 207, death 73).
  - The dossier concerns UI: 720de237.
  - UI fixes: c57aa0c7.
- **ALL of today's UI is SCREENSHOT-VERIFIED** (game/test/out/ui-shots5..8): the castles, vignettes, parley
  Gifts/Invite, Debts, and the dossier concerns.
- **RUNNING:** sims s9_base/stew/tax (snapshot macro-sim-s9 = c57aa0c7, src nwm_s2, s7's skips). The waiter
  is task bfn2kpohv.
- **NEXT:**
  1. The s9 summary to logs/scarcity/s9_summary.txt.
  2. The OPUS review (`Agent` model opus, brief logs/scarcity/brief_opus_review.md), with Flash readers
     allowed.
  3. Fix its findings.
  4. The full suite --all --soak (llama up).
  5. The report to the user.
- The world has no wine anywhere, so every gentle soul's dossier says "no wine to be had". Worth a look
  in the review.

## >>> UPDATE ~late 10-25 <<<
- **Committed since 22:00:**
  - v2.17 castellans 9e87edd6 (probe_finances 148/148)
  - the grain buy pays the seller c31413c7
  - the kin gift through the one gift door 51820d15
  - UI:
    - units on goods (68ae4580)
    - goods icons (ecd83dd4)
    - works vignettes (735d82de)
    - the castles UI (2ad3b6e9)
    - the chips (5bdb7776)
  - B-CHIPS backend 5f8db7e5
  - OPEN_ITEMS 40a64545
  - future epic "works appear in the world" (fe4deeca)
- **The user caught a stale answer:** the player acts ONLY by CHIPS (no typed line, no referee for the
  player since 9df23789 / e2caa09c).
  - Memory `player-acts-by-chips-only` was written, and 8 older memories were marked superseded.
  - Flash audit: logs/scarcity/flash_chips_out.json.
  - The four lost actions are restored:
    - Give coin and Give a thing (Offer → Gifts, as handshake offers);
    - Invite to join us (Offer → Friendly);
    - Repay what you owe (Matters).
  - Borrow/lend in talk, trade in a parley and Show an item are in OPEN_ITEMS.
- **SCREENSHOTS PENDING:**
  - the castles UI and the vignettes in-game (ui_shots now stages a second county; run with
    LB_ECON_MONTH=1);
  - the parley chips (they need a live talk).
- **RUNNING:** Sonnet B-WANTS (P5). Its files are uncommitted in the tree: soul_spend.py,
  finance_engine.py, player_api.py and coin_conservation_probe.py.
- **NEXT:**
  1. Audit P5 and commit.
  2. The dossier "concerns" UI (mine).
  3. Screenshots.
  4. The 5-year sim s9 and its levers.
  5. The OPUS whole-economy review (user: NOT Fable).
  6. The full suite --all --soak with llama up.
  7. The report to the user.

## >>> UPDATE ~22:00 (10-25) <<<
- **P4 committed dd3d318d** (probe_finances 148/148; coin_conservation 129/129).
- **UI dc33b4ed: SCREENSHOT-VERIFIED** (game/test/out/ui-shots3): the kin roll, who was paid, the folk,
  the market. Run: `LB_ECON_MONTH=1 look_bench --state w3ui --script game/tools/ui_shots.mjs`; it
  strikes six weeks on the copy.
- **RUNNING:** Sonnet **B-CASTLES** (v2.17; brief logs/scarcity/brief_v217_castellans.md).
- **NEXT:**
  1. Audit B-CASTLES, run probe_finances, commit.
  2. The castellan UI (mine).
  3. P5 B-WANTS (brief written: logs/scarcity/brief_p5_wants.md).
  4. The dossier "concerns" UI (mine).
  5. The 5-year sim (s9) and its levers.
  6. The OPUS whole-economy review.
  7. The full suite --all --soak with llama up.
  8. The report to the user (and the empty Dashboard artifact).
- **s9 note:** the folk wage share is 0.5. One staged county paid out £6 17s on bread against a
  £3 7s wage, living off its seed purse. Watch folk_short in the sim.

## >>> UPDATE ~20:00 (10-25) <<<
- **P3 committed 3418f289** (probe_finances 148/148: the wages check is now quota-as-floor plus lines
  == paid, to the penny).
- **UI commits 49e7bb8f + ae0e67c0** (mine; typecheck clean; NOT YET SCREENSHOTTED, shoot with the P4 UI
  batch):
  - the Household tab's "Who was paid", arrears and sent home;
  - the Stores tab's common folk block;
  - lender capacity and the no-lender note;
  - market lot part-sale or to-stores;
  - the Trade tab's market month;
  - "Goods sold abroad" in the coffers;
  - the dead dues line removed.
- **RUNNING:** Sonnet **B-PORTIONS** (P4; brief logs/scarcity/brief_p4_portions.md).
- **NEXT:**
  1. Audit P4.
  2. The kin roll UI on the Household tab, then SCREENSHOT the whole UI batch (ui_shots.mjs needs a world
     that has struck a month under the new code).
  3. v2.17: castellans, barns, wages spread.
  4. P5 wants/goals.
  5. The 5-year sim.
  6. The OPUS whole-economy review.
  7. The full suite.
- The player's household bill rose 520 → 845 a month in the probe world: named staff the quota counted 0
  are now paid. The user knows; the sim decides.
- `backend/db/zzx_probe.py` (untracked) appeared during P4; it is probably B-PORTIONS' scratch. Check
  before committing.

## >>> UPDATE ~18:00 (10-25) <<<
- **P2 committed be44d174** (probe_finances 147/147: the median-treasury drift is FIXED by folk_d).
  Plan v2.16, houses in exile: APPROVED, but the user builds it in a NEW thread after this lands.
- **RUNNING:**
  - Sonnet **B-WAGES** (P3; brief logs/scarcity/brief_p3_wages.md).
  - Flash on the multi-county house bug: logs/scarcity/flash_multicounty_out.json.
- **NEXT:**
  1. Audit and commit P3.
  2. Plan v2.17 (c10421f4): a lord feeds all his counties. Flash confirmed coin pooling is fine; the
     bug is the food render stripped to the top seat's barn. Build it after P3 (finance_engine).
  3. P4 portions engine (Sonnet) + the Household tab (me).
  4. P5 wants/goals.
  5. The 5-year sim.
  6. The FABLE review (user).
  7. The full suite.

## >>> UPDATE ~17:00 (10-25) — USER: a FABLE adversarial review before the gate <<<
- **User:** once I am happy with the 5-year sim (after P5), run a **Fable agent** (`Agent` with
  `model: fable`) for an adversarial check of the WHOLE economy (macro-econ + scarcity + v2.13-15).
  It may dispatch Gemini Flash readers for the code reading. That happens BEFORE the full probe
  suite.
- **Things to give the Fable reviewer** (from the s8 war check):
  1. **Wars have nearly vanished**, and the decline tracks the epics:

     | Run | Wars declared in 5 years |
     |---|---|
     | pre_base | 11 |
     | e_base | 10 |
     | s5 | 4 |
     | s7 | 5 |
     | s8 | 3 |

     In s8 all three came in the first month, and none were declared after 1066. Suspect the war
     AI's affordability check against leaner chests.
  2. **Attackers almost always lose.** s8 scores: −65, −21, −13, −34. pre_base: 10 of 10 negative.
     s7 had two at +65. No land changed hands by war in s8. Check what a won war actually transfers.
  3. **A ruler with two counties does not share coin between them.** At the end of s8, County of
     Fieldness had a chest of 3 and unrest 100, while the same lord's East Wold held 2,218. Check
     whether a house pools its counties' chests or fails to.
  4. Both sides of a war drain their chests (e.g. duchy_3 3,883 → 59), then recover over about 2
     years; nobody went into debt over it.

## >>> UPDATE ~16:00 (10-25) <<<
- Committed:
  - estates e8b1f539 (coin_conservation 40/40);
  - the catch-up fix 50dbef5d (probe_finances 146/147; the only failure left is the known ×0.21
    median drift).
- **RUNNING:** Sonnet **B-FOLK** (v2.15 P2: folk_d/church_d, recipients not burns, the town's food
  paid from folk_d, folk wages, poverty → unrest). Brief: logs/scarcity/brief_p2_folk.md.
- Then: P3 wages_pay + remittances; P4 portions + the Household tab (mine); P5 wants/goals; a sim;
  the gate.

## >>> UPDATE ~15:00 (10-25) <<<
- The Argon review of v2.14 is done (logs/scarcity/argon_v214_out.json: 5 blockers, 4 highs); its
  decisions are adopted as plan v2.15 (7b368dac), with my calls on the kin cases.
- **RUNNING:**
  - the Sonnet catch-up fixer (daily≠jump; I forwarded Argon finding 5's lead: econ clobbered by
    merchant_travel/cogs daily_step and matches.ai_month);
  - Sonnet **B-ESTATES** (v2.15 D: death_engine fallback heirs + escheat; declare_outlaw check).
- **NEXT, after both land:**
  - P2 folk_d/church_d;
  - P3 wages_pay;
  - P4 portions + the Household tab (UI is mine);
  - P5 wants/goals;
  - the 5-year sim, then the gate.

## >>> UPDATE ~14:30 (10-25) <<<
- **s8 DONE** (logs/balance/runs/s8_{base,stew,tax}; summary script logs/scarcity/../scratchpad
  s8_summary.py; report CSVs in scratchpad/report_s8).
  - Total coin ×1.40, down from ×5.00. Titles 617k → 371k; merchants 0 → 204k (pooling).
  - Count chest median 3.9k → 2.65k, p10 711, p90 4.9k. The hubs are gone: s7's p90 was 28k.
  - Unrest median 20 / p90 69; 9 riots. 23 realms were ever indebted (s7: 8), 0 bankrupt. Famine is
    the same as s7 (max 16 counties).
  - Minted by transfers: only 9k, all stakes. Burned: 354k, of which feasts are 265k and still burn to
    nowhere (now in v2.14).
  - Levers: a good steward +8% render, a poor one −20%. Harsh tax +24% render but +68 unrest; light
    tax −19% render, −12 unrest.
- **RUNNING:**
  - Argon review of v2.14: logs/scarcity/argon_v214_out.json (task b7cw6qkwj, 40-minute timeout).
  - The Sonnet agent on probe_finances daily≠jump (worktree scarcity; probe_finances only).
- Plan v2.14 commits: 9ebbc582, fe0bb73f (remittances home), 7f1b4443 (s8 evidence).

## >>> UPDATE ~13:00 (10-25) <<<
- **Commits:** B-TRADE2 6cf33dc0 (+ my removal of the dead production-dues lines in finance_engine);
  plan v2.14 9ebbc582 (the user asked: wages to people, kin portions, people spend, the exits).
  Conservation probes green.
- **probe_finances: 145/147.** The catch-up check is still daily≠jump (real; the next Sonnet job, lead
  below), and NEW: the median treasury falls ×0.20 in 3 years. Wages leave the map now that trade
  mints nothing; v2.14 addresses this.
- **s8 RUNNING:** base/stew/tax, snapshot macro-sim-s8 = 6cf33dc0, with s7's skips (`--skip
  affect,herald,justice_engine,needs,off_screen_engine`). Logs go to logs/balance/runs/s8_*.log; the
  waiter is task bkuzr9gvj.
- **NEXT:**
  1. s8 analysis + report.
  2. A Sonnet job on the daily≠jump bug.
  3. An Argon review of v2.14, then build it.
  4. The UI fields from B-LEAKS and B-TRADE2: loan capacity, sell notes, trade month, the dead "dues
     awaiting".

## >>> UPDATE ~11:45 (10-25) <<<
- span_probe fixed and committed (659893fd, 168/168).
- **B-LEAKS committed 091e5ab4** (audited; coin_conservation_probe 27/27, all its probes green).
  `trade_dues_probe` is left uncommitted, shared with B-TRADE2: its section 1 is B-LEAKS's.
- **TODO after B-TRADE2:**
  - Tidy the dead `prod_dues` reads in finance_engine (~937-954, ~1170) and the stale "workshop dues"
    in graft.py's docstring.
  - Decide whether merchant_travel.pay_route_tolls should go through tolls.credit_treasury, so the
    banditry/graft skim applies to merchants too.
  - Check finance_policy.py:590/607 (the steward's trade focus): the temporary purse = budget, then
    restore. It nets out only if stake_d equals what the new sponsor pays.
  - Look at finance_engine SET gold sites 1484/1809/2070/2072.
- **Small mints still open** (not fixed): war_field.py:1816 (battle spoils from nothing),
  knights_make.py:1867 (a dismissed knight's month beyond what the title holds; cap it at `moved`),
  crime_actions.py:1271/1275 (the tithing fine), trade_engine.py:345 `_seed_merchant_wealth` (one-time
  per shop master).
- **UI for me:**
  - The loan view shows `no_lender_note`, plus `capacity_d` / `lender_short` per offer.
  - `sell_lot` results: `to_stores`, `lots_left`, `note`.
  - counter_view lot sellables: `to_stores`, `lots_taken`, and `offer_d` 0 with `refused`.
- **probe_finances daily≠jump:** Flash timed out at 25 min with no answer.
  - My read: both paths walk every day in `fe.daily_pass` (section G, probe_finances.py:810-854), and
    `_run_month` → `fsw.after_commit` → `npc_sinks.month` runs on each 1st in BOTH.
  - The differences: the jump holds ONE `state`/`econ` in memory across 130 days, while daily reloads
    them each day. So the suspect is a module inside the month that loads and saves its own copy of
    finance_state or econ, which the outer save then clobbers (or vice versa). Candidates:
    feasts.wedding_notices, religion_mechanics.endow, merchant_purse.month_step, and anything
    reading `today_ord` (the jump target) instead of `d_ord`.
  - Rerun it after B-TRADE2 lands; the run overlapped its edits. If it still fails, give it to Sonnet
    with this lead.
- Judgement call to tell the user: a player's own shop tills now draw on his chest weekly ("A shop's
  till restocked" / "A shop's takings" ledger lines).

## >>> UPDATE ~11:15 (10-25) <<<
- **The user said YES to fixing the other leaks.** Sonnet **B-LEAKS** is running (brief
  `logs/scarcity/brief_leaks.md`). It covers: production dues (double count, or in kind), tolls paid by
  the payer, lenders lending only what they hold, fines from the culprit, market sales paid by the
  county title, and a sweep listing other coin sources. New `coin_conservation_probe`.
  - It must NOT touch B-TRADE2's files. It lists under `Blockers:` the toll callers in
    merchant_travel/cogs/carts and the dead `prod_dues` reads in finance_engine; I wire those after
    both builders finish.
- **span_probe:** all 4 non-first feast bands failed because the feast's ledger key is host+day, so
  later bands on the same day were replays that paid 0. Fixed in the probe: each feast band gets
  start_day + 100×band. Rerun logs to logs/scarcity_span3.txt.
- ruler_ai_probe PASSES when run alone.
- **probe_finances: 146/147. The catch-up check FAILS (daily ≠ jump).** NPC feasts and endowments
  diverge between the two paths: the daily run has an extra endowment, and chests and stress differ.
  - This is real. Flash is reading why (`logs/scarcity/flash_catchup_out.json`).
  - Caveat: the run overlapped with B-TRADE2 editing merchant_travel.py.
  - Fix it after both builders finish; it is probably in finance_sweep.after_commit / npc_sinks.

## >>> LATEST: 2026-10-25 ~10:30 — READ THIS BLOCK FIRST <<<
**Binding user rules this morning:**
- "Nothing merges without the user."
- "Capping doesn't seem like a natural solution ... goes against the ethos of the game." Balance
  comes from natural mechanisms (who pays whom), never caps. Memory: `natural-mechanisms-not-caps.md`.
- Do NOT restart the keep-awake holds (they were killed for memory pressure) unless the user asks.

**State of the branch:** `scarcity` (built on `macro-econ` f06bba8b). HEAD 230086a4 (tuning 5), plus
c3f1b10d (the RNG stream fix: `finance_model.stream_roll` + LEGACY_RNG_RANGES, used in generator.py and
population_engine.py) and 8550c53a (the opening_hook probe sets `weather.DROUGHT_MULT=1.0`).
Uncommitted: `backend/db/span_probe.py` (pops `finance_state["sinks"]["hist"][pid]` per band, because
the feast bands ran on the same day and hit the new same-day/diminishing rule) and this file.

**The gate** (`--all --soak`, logs/scarcity_gate.txt): 348 probes, 6 NEW-fail, 3 crashed. Fixed:
lover_child/kin_ages (RNG stream), opening_hook. `intent`/`dark`/`wild_menu` pass alone (load).
Reruns logging to logs/scarcity_span2.txt, scarcity_ruler_ai.txt (1.42 s > 1 s perf under load) and
scarcity_finances.txt (the soak timed out at 2400 s under load). Waiter task `beiqu2coh` may be dead
after compaction: just grep those three logs for `^\[1/1\]` / `NEW FAIL`. Commit span_probe once it passes.

**In flight: B-TRADE2 (Sonnet agent a3406134a55829b2c, "Make trade pay its way").** Brief:
`logs/scarcity/brief_trade2.md`. The merchant BUYS from the origin Count title, and the destination
title buys from him keeping its dues. No minted margin or dues; MARGIN_CAP_PCT goes. Lots are trimmed to
what the buyer can afford. Merchants get a small starting stake. Carts and cogs follow the same rule, and
outland sales leave the map. The player's ledger gets "Goods bought at market" / "Goods sold abroad".
New `trade_conservation` probe. If the agent has died, check `git status` in the worktree and its
output file (tasks/a3406134a55829b2c.output in the session temp dir) before restarting anything.
After it lands: AUDIT every `purse.transfer(conn, None, ...)` in its diff (no mint may remain in
trade), run its probes, commit, then sim s8 (snapshot macro-sim-s8, src logs/balance/src/nwm_s2,
reseeded). Expect total coin to stay ×1–1.5 (s7 was ×5), and no county taking tens of thousands a
month in dues (s7: Liding 41–61k against a 757 render).

**OPEN QUESTION to the user (asked, NOT yet answered):** "Shall I widen the trade builder's brief to
cover dues in kind, tolls paid from purses, and lenders lending only what they hold?" The answer I
gave listed:
- Mints by design: the land render, tallage/geld (`finance_policy.py:946`), and silver/gold/gem
  mine render.
- Mint leaks:
  1. trade (being fixed now);
  2. workshop production dues, 5% credited to the lord with nobody paying (fix: dues in kind into
     the lord's store);
  3. tolls (`tolls.py:210` transfer from None; fix: travellers or merchants pay from their purses,
     the penniless pass free);
  4. player loans from the abbey, a neighbour or a burgess, whose principal is minted (fix: lenders
     lend only what they hold);
  5. court fines (`justice_engine.py:530`; check whether the culprit pays);
  6. merchants' starting stakes (small; keep).
- Still unclassified: `finance_works.py:771/889/893`, `castle_grounds.py:771`, `venue_menu.py:250`
  (probably refunds).
- Clamps to revisit with natural mechanisms:
  - MARGIN_CAP_PCT (going);
  - the wants render modifier, held at ±10%;
  - the wants unrest clamp [−4, +3];
  - MAX_TRAINS = counties//3 (perf);
  - peddlers at 1 lot a week, LIFELINE_PER_MONTH 10 / 8 lots, feast food at most 15% of the store;
  - the seed-corn floor of 0.6;
  - HOUSEHOLD_SCALE_MIN/MAX 0.35–5×;
  - the drain floor of 0.5 (inherited).
- Rates I would keep: the rot above 11 months of grain, the price range 0.25–4×, merchants spending 4%
  a month, a project loan of at most half the cost.
- My suggestion: fold 2–4 into the trade fix and check fines. Then let s8 show which clamps still bind
  and replace those with natural mechanisms.

**Still to do (in order):**
1. B-TRADE2 audit + commit.
2. Whatever the user decides on 2–4.
3. Sim s8 (+ stew/tax levers).
4. The report.
5. The morning hand-test list.
6. Stop llama.

- llama-server is up (PID 43168); `taskkill /f /im llama-server.exe` when the gate work is done.
- **Report dashboard:** https://claude.ai/artifact/Ub26c6ejwgX56u2DZtxVHd, still EMPTY; its watch
  stopped after the user's re-login. Data script: scratchpad report_data.py (args: runs out pre_base
  e_base <final> <final_stew> <final_tax> e_stew e_tax). Page: scratchpad dash_index.html. Load the
  artifact-capabilities skill, upload the CSVs as assets, then write_db `dash/meta`, `datasets/*` and
  `files/index.html`. Scratchpad = C:\Users\afoot\AppData\Local\Temp\claude\C--Users-afoot-Documents-Project-Sovereign\c4becb46-f626-4540-bae0-ed902e0fe5bd\scratchpad
  (also forge.py). COPIES of all three are in the worktree's logs/scarcity/ (10:35).
- **Fresh world for the hand-test:** hollowmerescarcity-31ba0f (MAIN worlds; open it with scarcity
  code). It was forged BEFORE B-TRADE2, so re-forge after (scratchpad forge.py) if merchant stakes need
  seeding at mint.
- **s7_base numbers** (tunings 1–5):
  - Count chest median 3.9k→4.6k, p90 ×4.5, Gini 0.72.
  - Coin 638k→3.19M (titles 1.66M, merchants 850k).
  - Famine in 12–18 counties pre-harvest.
  - Unrest median 5 / p90 80, 10 riots.
  - 8 realms ever indebted, 0 bankrupt (too rare).
  - Works: 31 counties built none, 40 one.

## USER WENT TO BED ~00:10 (10-25). Mandate: "All phases + gate" — build P2-P6 INCLUDING the UI,
## sim + tune after each, then the full suite ONCE (--all --soak, llama up) over macro-econ+scarcity.
## NOTHING MERGES. Generate a FRESH test world with the new rules for the hand-test, WITHOUT
## replacing the active world. Morning: report + hand-test list. PC held awake 14h from ~00:10.
- s1_base early (20 months): FOOD TOO HARSH (43/99 famine pre-harvest 1067, grain 771k->39k, tools
  1690->10, iron ->1). Planned retune after P2: HARVEST_SACKS_PER_WORKER 14 -> ~20 (seed 15% + rot
  ~8% ate a margin that was ~0), bog iron (river/wetland counties a low-grade iron deposit as a
  county resource at econ seed) + more hill ore, tools wear 0.3 -> ~0.15/100. Coin x1.2 at 20 mo
  (good), wool/salt flat (good).
- B-LAND done (P2 land) then resumed for: a mill at every county SEAT (+ the native trade) and no
  masters for level-0 rows / needs_bind ignores level 0. B-LAND also edited econ_step.py and
  econ_facts.py (outside its list; audit).

## Update ~06:30 (10-25)
- UI verified by screenshots (game/test/out/ui-shots, ui_shots.mjs committed 31c75801); tunings 4
  (b16159dc: staple wear down, staples unrest +1/0/0/-1/-2) and 5 (230086a4: household 0.75, reserve 3).
- RUNNING: THE GATE (`run_probes.py --all --soak` from this worktree, llama restarted from
  llama_runtime.json - it had died after the forge) -> logs/scarcity_gate.txt; sims s7_base (tuning 5)
  + s6_stew/s6_tax (tuning 4 levers) - waiter b4ugq672h.
- REPORT: Dashboard artifact https://claude.ai/artifact/Ub26c6ejwgX56u2DZtxVHd (created, empty).
  Data script scratchpad/report_data.py (args: runs out pre_base e_base s7_base s6_stew s6_tax e_stew
  e_tax), page scratchpad/dash_index.html. Upload CSVs as assets, write datasets + files/index.html.
- Fresh world forged: hollowmerescarcity-31ba0f (MAIN worlds; open with scarcity code).

## Update ~04:00 (10-25)
- ALL PHASES BUILT + COMMITTED: P5 8de046e0, P3 e1b63ae6, P4 2816cded, P6 backend b7283e3f, PERF r1
  caf86bcd (-21%) + r2 862637a7 (-19% default), UI 1-6 (works, stores/wants, borrow, feasts/weddings,
  dowry, Rulers intel + own-realm sight + lifeline offer) up to 0a9a1d6e, realm_facts ed559b80,
  OPEN_ITEMS fe81fa77, tuning 2 44500394 (seat crafts, staple bonus, storms /8, lifeline x3,
  merchant_purse spend), tuning 3 0089b58e (bog iron worked day 1, wood-fire smelting, saltern first).
- RUNNING: s5_base/s5_stew/s5_tax (snapshot macro-sim-s5 = 0089b58e, src nwm_s2) - waiter bu035kkht;
  screenshot agent (game/tools/ui_shots.mjs -> game/test/out/ui-shots/, ports 8016/5180); forge of a
  fresh world "Hollowmere Scarcity" into MAIN worlds (scratchpad forge.py; not activated).
- s3 (P1-P5) at 2.2 yrs: sinks took ~270k (titles 685k vs 956k no-sinks); unrest median 31/p90 70
  because no salt/cloth/tools/iron existed anywhere -> tunings 2-3.
- NEXT: read the shots + fix UI; s5 analysis + tune; the GATE (`run_probes.py --all --soak` from
  this worktree, llama up, ONCE); the report artifact; memory; morning summary.

## s2_base DONE (P2 + tuning 1; before P3's softer staples) — findings, tune after B-INTEL
- Lords right: title gold flat 617k -> 631k; count median 3.9k -> 3.0k; gini 0.58; 12 ever in
  debt, 0 bankrupt; dukes poor (11k -> 4.3k). Riots 31 at the end, riot-months 818 (staples +4;
  softened in P3 -> judge in s3).
- THE HOARD = SHIPMASTERS: 26 living hold 651k (max 142k); 197 DEAD shipmasters (storms: winter
  4%/sailing day) hold 421k stranded. TODO (cogs.py, after B-INTEL): (a) storm risk ~1/8
  (winter 0.5%, shoulder 0.25%, calm 0.06%); (b) merchant/shipmaster/carter monthly spend: ~4% of
  purse above a 2,400d stake, half burned (household/crew), half to the lord where he lives
  (transfer) - new merchant_purse.py hooked monthly; (c) dead traders' purses to heirs or burned.

## Update ~02:15 (10-25)
- COMMITTED since: 8de046e0 P5 loans; caf86bcd PERF r1 (-21% sim); e1b63ae6 P3 wants (+ loan
  routes + _seat_fort memo); 2816cded P4 sinks; da63672b deed labels; UI 1-5 (5f1be7d9 works
  instalments, c58849c1 stores wants/untapped, 69d3575a borrow-for-a-work + debts, 8ca4d4eb
  feasts/weddings/endowments on the Household tab, aa8f852b dowry in the match offer); ed559b80
  realm_facts loan + feast lines (mine, prompt text).
- RUNNING: B-INTEL (P6 backend, brief logs/scarcity/brief_p6.md), PERF r2 (lifecycle/post/
  deed_record/drama/affect - it is ALSO editing deeds.py/religion.py/kin.py: audit), sims s2_base
  (P2+tuning1, near done), s3_base + s3_nosinks (snapshot macro-sim-s3 = da63672b, P1-P5 + perf).
- TODO after B-INTEL: P6 UI (Rulers intel report incl. secret, own-realm bands on Demesne/Roads,
  lifeline offer, econ map wants), visual check of ALL UI (screens), OPEN_ITEMS (knighting feast
  free, contracts.lane_proposal prompt lacks dowry, player-accept-dowry no chest check, stale
  MAX_TRAINS / merchant-lender lines), fresh test world, the gate.

## Update ~01:30 (10-25)
- P2 committed: 61d99fc2 (B-LAND land/harbours/mines + seat mill + no level-0 masters), 68c06aa8
  (B-COST costs/instalments/NPC payback/start chests/world_reseed), 31b20ba4 (my loose ends: keyed
  chest roll at world-gen, cog price 6500, wording, per-ore mine tracks), 803e68fe TUNING 1
  (harvest 20 sacks/hand, tools wear 0.15, bog iron 70% of river counties w/o iron + 35% hill veins).
- s1_base STOPPED at 2.7 yrs (famine finding enough). s2_base RUNNING: snapshot macro-sim-s2 =
  803e68fe on RESEEDED world logs/balance/src/nwm_s2 (world_reseed: title gold 2.50M -> 0.60M,
  count mean 4,554d, 2 old money, 3 indebted). Launch with SRC=... env (launch.sh honours SRC).
- PERF builder (Sonnet) RUNNING: pass-scoped memo for household_roles/kin/religion/deeds readers,
  deeds._learn batching, stmt-cache misses; must prove byte-identical 30-day sim (after-run in its
  own temp worktree). Measurement: scratchpad qprof.py + qprof_report.txt (execute = 88% of wall;
  finance_engine.daily_pass = 60% of the t2 sim).
- P3 B-WANTS + P4 B-SINKS RUNNING (Sonnet), brief logs/scarcity/brief_p3p4.md. Then P5 loans
  (ruler_ai, npc_debt, finance_loans, merchant lenders), P6 (mine: v2.8 intel, v2.11 own realm,
  v2.12 steward asks, all UI), fresh test world, the gate.

## Update ~23:40
- P1 DONE + committed: 7ff41256 (B-ECON econ core + harness), 882d24c4 (B-TRADE perf/trade + my
  weather/span lean-row fixes + trade_dues 1a). Open notes: player sponsor stake still goes to
  the market warden (a transfer, not a mint - left); outland lifeline charges the player's county
  automatically (rare; no consent UI); OPEN_ITEMS lines ~30-31, ~72 (MAX_TRAINS / margins) stale -
  delete at the end.
- Sim s1_base (snapshot macro-sim-s1 = 882d24c4, 5 yrs) RUNNING; compare with t2_base (done:
  12 realms ever indebted, coin x2.1, top-quartile corruption 55 vs 46, dukes still bleed).
- P2 builders RUNNING (Sonnet): B-LAND + B-COST, brief logs/scarcity/brief_p2.md (seam: sea_lanes
  ports/potential_ports/invalidate, mine rows + ec.mine_yield_mult). B-COST writes
  backend/db/world_reseed.py -> use it on a COPY of logs/balance/src/nwm for the s2 sim source.
- v2.11 (own realm through the council) PROPOSED, awaiting the user's yes.

## Update ~22:40
- Plan v2 BINDING (6e1da768) + v2.10 user answers (07be0181) committed; amendments below are FOLDED IN.
- P0+P1 building NOW in this worktree, two Sonnet agents (no commits; I audit + commit):
  B-ECON (v2.1 food + v2.2 consumption/throttles/prices; owns econ_step, econ_catalog, econ,
  manpower, finance_engine, finance_works, finance_military, trade_engine, weather) and
  B-TRADE (P0 perf measure + route cache/journeys store, v2.3 trains/NPC sponsor/sponsor mint/
  peddlers.py, v2.10#3 scarcity imports; owns merchant_travel, cogs, carts, ruler_ai,
  finance_sweep, tick_engine, journey_runtime, peddlers). Common rules: logs/scarcity/brief_common.md.
- Harness (mine, uncommitted until audit): balance_sim.py writes all-goods prices.csv (+target)
  and county_econ.csv (store months, seed, goods_met, arable, industries).
- After audit: commit, snapshot worktree (macro-sim-s1), 5-yr sim vs t2_base; tune; then P2.
- PC keep-awake 8h started ~22:40.

State: plan v1 committed (plans/scarcity-and-investment.md, 35ccd36e). Argon review of v1 RUNNING
(scratchpad inv/argon_out.json; brief inv/argon_brief.txt). Flash reads A-G done (scratchpad
inv/out_*.txt; A works costs, B world-gen freebies, C loans, D commodity demand, E feasts/
marriages, F merchants/sponsor, G councillor reports). macro-econ (f06bba8b) is NOT merged; this
branch sits on it. Sim t2_base (tuning round 2, macro-sim-t2 = e8b85ec1) running in logs/balance/runs.

## Amendments for plan v2 (user, after v1 was written) — fold in with Argon's findings
1. S3 trains: PERF FIRST. GameState.journeys is ONE JSON blob loaded/saved every tick
   (merchant_travel.py:201-212, tick_engine.py:488-622); _carriage_itinerary re-runs Dijkstra per
   candidate spawn and per return (merchant_travel.py:674-685, 1030, 1787; only failures cached).
   Cache routes; store journeys so a tick does not rewrite them all; THEN raise MAX_TRAINS.
2. NPC realms sponsor trains/carts (user: "Can realms not sponsor additional trains?"). ruler_ai
   never takes `trade` focus (ruler_ai.py:125, 780, 788) and never builds cogs.
3. Close the sponsor mint: sponsor return = cargo value x want_mult 1.0-1.4 MINTED
   (merchant_travel.py:1775-1784), no dues/cap. Make it pay dues and obey the margin cap.
4. Intelligence (user: put the scarcity facts in the chancellor's/spymaster's reports):
   embassy (KNOWN, band words) adds the trade picture - gluts, shortages, wants, food band;
   spy report (REAL figures, realm_knowledge.snapshot_figures :636-706) adds stores in months,
   prices of the wanted/short goods, the realm's debt status. Economy map mode (finance_api.py:
   428-451) shows wants at KNOWN. NPCs already spy/embassy (officer_missions.ai_month :1475-1538,
   5%/mo, 2 world-wide) - an NPC sponsor could read REAL knowledge of a market... decide.
5. Spymaster SECRETS (user: chancellor = official picture, spymaster = secrets and dirt): small
   phase if a clean door exists - dungeon._torture_yield (dungeon.py:1634-1655) already hands a
   captor a fresh KNOWS_RUMOR of the captive's; a spy mission could yield one secret about the
   target ruler/court through the deeds knower door (check memory recollection-and-deed-review /
   esteem-flags: virtues.judge, knowers). If the door is messy -> OPEN_ITEMS with the sketch.
6. Scale (user): most projects take MONTHS; the bite is saving/loan. Feasts + marriages MAJORLY
   expensive (coin AND food). Idle buildings first; reroll worlds.
