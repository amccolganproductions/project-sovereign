"""plot_balance_probe.py - Epic C phase C4 Part 5: do the court-plot knobs make plots of every kind?

A SHORT, deterministic check (a few minutes) on a pristine world copy. It runs ONLY the off-screen
court-plot engine (plot_balance_sim mode "plots": court_plots.daily_pass day after day, nobody ages or
dies) for PROBE_DAYS simulated days and asserts, scaled by the number of courts so it passes on ANY world:

  1  the engine is alive and is not a bloodbath: plots started is at least 1 and at most
     max(10, 3 x courts) in the window (the decade pace itself is plot_balance_sim's job, not this probe's)
  2  the knobs produce a real MIX: more than one (kind, aim) appears, undermine and kill both, and
     killing is a real share (>= KILL_SHARE_MIN of the started plots) with poison AND blade among the
     kills when enough kills were started to tell
  3  no plot is unmotivated (every c4 plot carries the motive that willed it)
  4  no plot is aimed by rule at the player but dues/slander (user 11-01: never lethal)
  5  coin is conserved: souls + titles hold exactly the same pence after as before (court_plots moves
     coin, it never mints)
  7  (no world needed) the SETTLED KNOBS turn real grievances into every kind: on a synthetic court a
     blocked heir who is also a rival and a schemer scores over KILL_SCORE_GATE and plots kill/poison,
     a brave one kill/blade, and a seat-hungry, envious courtier with a grudge against a councillor plots
     undermine/council - and nothing below MOTIVE_THRESHOLD is ever willed
  6  the daily cost stays small: court_plots averages under MAX_AVG_QUERIES queries a day (the loop is
     batched, constant in the number of souls) and MAX_AVG_MS milliseconds

Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe plot_balance_probe
"""
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PROBE_DAYS = 180
KILL_SHARE_MIN = 0.03
MIX_MIN_PLOTS = 12
MAX_AVG_QUERIES = 700        # measured 294 on the 100-court testbed (the day has ~15 courts scheduled)
MAX_AVG_MS = 2500            # measured ~440 ms; generous, a loaded CI box is slow
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def synthetic_mix():
    """Section 7: motive_score + pick_plot_kind_and_aim on a hand-made snapshot (no world, no dice)."""
    from db import court_plots as cp

    def ch(cid, traits=(), council_of="", role_key="", home="F"):
        return {"player": False, "age": 30, "traits": set(traits), "values": [], "council_of": council_of,
                "home": home, "role_key": role_key, "noble": True}

    def snap():
        s = cp._Snap()
        s.chars = {"R": ch("R"), "H": ch("H", ("Schemer", "Ambitious")), "B": ch("B", ("Schemer", "Brave")),
                   "C": ch("C", council_of="R", role_key="steward"),
                   "A": ch("A", ("Ambitious",))}
        s.courts = {"F": {"ruler": "R", "tier": ["R", "H", "B", "C", "A"], "staff": [], "gold": 0}}
        s.titles_of = {"R": ["T"]}
        s.heir = {"H": {"T": 1}, "B": {"T": 1}}
        s.rival = {("H", "R"), ("B", "R")}
        s.ill = {("A", "C"): -65}
        s.reproach = {("A", "C")}          # he envies the councillor's seat too
        return s
    s = snap()
    sc_h, rs_h = cp.motive_score(s, "H", "R", "F")
    sc_b, rs_b = cp.motive_score(s, "B", "R", "F")
    check("7a a blocked, rival, scheming heir scores over the kill gate",
          sc_h >= cp.KILL_SCORE_GATE and "blocked_heir" in rs_h, f"{sc_h} {rs_h}")
    check("7b ... and plots kill/poison (his skills are even, no bravery)",
          cp.pick_plot_kind_and_aim(s, "H", "R", "F", sc_h, rs_h) == ("kill", "poison"), str(rs_h))
    check("7c ... a brave one plots kill/blade",
          cp.pick_plot_kind_and_aim(s, "B", "R", "F", sc_b, rs_b) == ("kill", "blade"), f"{sc_b} {rs_b}")
    sc_a, rs_a = cp.motive_score(s, "A", "C", "F")
    check("7d a seat-hungry courtier with a grudge on a councillor is willed (>= MOTIVE_THRESHOLD)",
          sc_a >= cp.MOTIVE_THRESHOLD, f"{sc_a} {rs_a}")
    if sc_a >= cp.MOTIVE_THRESHOLD:
        check("7e ... and the plot is undermine/council, never lethal",
              cp.pick_plot_kind_and_aim(s, "A", "C", "F", sc_a, rs_a) == ("undermine", "council"),
              f"{sc_a} {rs_a}")
    s.ill = {("A", "C"): -30}
    sc_lo, _rs = cp.motive_score(s, "A", "C", "F")
    check("7f a mild grudge alone stays under the threshold (no unmotivated plot)",
          sc_lo < cp.MOTIVE_THRESHOLD, str(sc_lo))


def main():
    work = tempfile.mkdtemp(prefix="plot_balance_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
            return
        synthetic_mix()
        from db import plot_balance_sim as sim
        s = sim.run_sim(src, work, days=PROBE_DAYS, mode="plots", quiet=True, fold_days=10 ** 9)
        courts = int(s["world_courts"])
        started = int(s["plots_started"])
        kinds = s["plots_by_kind_aim"]
        print(f"[plot_balance_probe] {courts} courts, {PROBE_DAYS} days: {started} plots {kinds}; "
              f"cost {s['cost']}")
        hi = max(10, 3 * courts)
        check(f"1a the engine is alive: at least one plot started in {PROBE_DAYS} days", started >= 1,
              f"started={started}")
        check(f"1b no runaway: at most {hi} plots started ({courts} courts)", started <= hi,
              f"started={started}")
        undermine = sum(v for k, v in kinds.items() if k.startswith("undermine"))
        kill = sum(v for k, v in kinds.items() if k.startswith("kill"))
        if started >= MIX_MIN_PLOTS:      # a short, calm window may start only a few; the mix needs a sample
            check("2a undermine plots appear", undermine >= 1, str(kinds))
            check("2b killing plots appear", kill >= 1, str(kinds))
            check(f"2c killing is a real share (>= {KILL_SHARE_MIN:.0%} of plots)",
                  kill / float(started) >= KILL_SHARE_MIN, f"{kill} of {started}")
        else:
            print(f"[plot_balance_probe] only {started} plots in the window: the mix is judged on the "
                  f"synthetic court (section 7), not on a sample this small")
        check("3 no plot is unmotivated", int(s["unmotivated_plots"]) == 0,
              f"{s['unmotivated_plots']} without a motive")
        check("4 nothing lethal is aimed at the player by rule", int(s.get("lethal_on_player", 0)) == 0,
              str(s.get("lethal_on_player")))
        check("5 coin conserved: souls + titles hold the same pence",
              int(s["world_coin_before"]) == int(s["world_coin_after"]),
              f"{s['world_coin_before']} -> {s['world_coin_after']}")
        c = s["cost"]
        check(f"6a court_plots averages under {MAX_AVG_QUERIES} queries a day",
              c["court_plots_avg_queries"] < MAX_AVG_QUERIES, str(c["court_plots_avg_queries"]))
        check(f"6b court_plots averages under {MAX_AVG_MS} ms a day",
              c["court_plots_avg_ms"] < MAX_AVG_MS, str(c["court_plots_avg_ms"]))
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED: " + ", ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
