"""
road_traffic.py - measure the NPC noble roads and carried news over N game days.

Not a probe. Runs the real, non-LLM day passes headless on a COPY of a booted
world (the way balance_sim.py drives them: it borrows balance_sim's connection,
engine configuration and --skip pass switches) and counts, per game day:

  * noble journeys put on the road, by kind: random 'npc_visit' (the old decider
    and kin/errand picks that still leave at once), visit-record trips (a visit
    that was proposed -> agreed, or came unannounced), unannounced rides,
    errands/missions, return trips ('npc_return'), seekers
  * arrivals per castle (noble_travel.on_arrival / on_return_arrival)
  * visits proposed / agreed / declined / lapsed / other terminal states
  * word_spread.carry calls by a traveller and the deeds learnt through them

Every counter is a runtime wrapper on a module attribute; modules that do not
exist on an older commit (visits, correspondence) are simply skipped, so the same
script runs unchanged on the base commit. Output: <out>/daily.csv, summary.json,
arrivals.csv.

    python backend/db/road_traffic.py --src <booted world.kuzu> --out <dir> --days 90

Use the venv python of the main checkout, cwd = the checkout's backend/. The
source is COPIED; delete <out> when done.
"""
import argparse
import csv
import datetime
import importlib
import json
import os
import shutil
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)
sys.path.insert(0, HERE)
os.environ["SOVEREIGN_NO_LLM"] = "1"

KINDS = ["visit_random", "visit_record", "unannounced", "errand", "seeker",
         "return", "other"]
COLS = ["day", "date"] + KINDS + [
    "arrivals", "return_arrivals", "proposed", "agreed", "declined", "lapsed",
    "other_terminal", "propose_calls", "propose_ok", "carry_calls",
    "carry_deeds_told", "carry_calls_told", "post_carry_calls",
    "post_carry_deeds_told", "post_carry_calls_told", "on_road_end", "live_visits_end"]


class Meter:
    def __init__(self):
        self.cur = {}
        self.arrivals = {}          # castle -> count
        self.unann = False
        self.post = False
        self.total = {}

    def bump(self, k, n=1):
        self.cur[k] = self.cur.get(k, 0) + n
        self.total[k] = self.total.get(k, 0) + n


M = Meter()


def wrap(mod, attr, make):
    try:
        orig = getattr(mod, attr)
    except AttributeError:
        return False
    setattr(mod, attr, make(orig))
    return True


def install():
    import tick_engine
    from db import noble_travel as nt

    def mk_reg(orig):
        def w(row, *a, **k):
            try:
                kind = str(row.get("kind", "")) if isinstance(row, dict) else ""
                if kind.startswith("npc_") or row.get("seeker") or row.get("mission_id"):
                    if M.unann:
                        k_ = "unannounced"
                    elif nt._mission_of(row):
                        k_ = "errand"
                    elif nt._seek_of(row):
                        k_ = "seeker"
                    elif kind == "npc_return":
                        k_ = "return"
                    elif row.get("visit_id"):
                        k_ = "visit_record"
                    elif kind == "npc_visit":
                        k_ = "visit_random"
                    else:
                        k_ = "other"
                    M.bump(k_)
            except Exception as exc:
                M.bump("other")
                print(f"[road_traffic] classify skipped: {exc!r}")
            return orig(row, *a, **k)
        return w
    wrap(tick_engine, "register_journey", mk_reg)

    def mk_arr(key):
        def mk(orig):
            def w(conn, j, *a, **k):
                try:
                    M.bump(key)
                    to = str(j.get("to", "?"))
                    M.arrivals[to] = M.arrivals.get(to, 0) + 1
                except Exception:
                    pass
                return orig(conn, j, *a, **k)
            return w
        return mk
    wrap(nt, "on_arrival", mk_arr("arrivals"))
    wrap(nt, "on_return_arrival", mk_arr("return_arrivals"))

    try:
        from db import visits
    except Exception as exc:
        visits = None
        print(f"[road_traffic] no visits module here: {exc!r}")
    if visits is not None:
        def mk_unann(orig):
            def w(*a, **k):
                M.unann = True
                try:
                    return orig(*a, **k)
                finally:
                    M.unann = False
            return w
        wrap(visits, "ride_unannounced", mk_unann)

        def mk_create(orig):
            def w(*a, **k):
                r = orig(*a, **k)
                if r and not M.unann:      # an unannounced ride is minted agreed-at-once, not proposed
                    M.bump("proposed")
                return r
            return w
        wrap(visits, "create", mk_create)

        def mk_agree(orig):
            def w(conn, visit_id, *a, **k):
                r = orig(conn, visit_id, *a, **k)
                if r and not M.unann:
                    M.bump("agreed")
                return r
            return w
        wrap(visits, "agree", mk_agree)

        def mk_term(orig):
            def w(conn, v, state, why="", *a, **k):
                key = {"declined": "declined", "lapsed": "lapsed"}.get(
                    state, "other_terminal")
                M.bump(key)
                return orig(conn, v, state, why, *a, **k)
            return w
        wrap(visits, "_terminal", mk_term)

    try:
        from db import correspondence
        def mk_prop(orig):
            def w(*a, **k):
                M.bump("propose_calls")
                r = orig(*a, **k)
                if r:
                    M.bump("propose_ok")
                return r
            return w
        wrap(correspondence, "propose_visit", mk_prop)
    except Exception as exc:
        print(f"[road_traffic] no correspondence.propose_visit: {exc!r}")

    try:
        from db import correspondence as _corr

        def mk_plan(orig):
            def w(*a, **k):
                _corr.LAST_REFUSAL["why"] = ""
                r = orig(*a, **k)
                M.bump("plan_ok" if r else "plan_refused_" + (_corr.LAST_REFUSAL["why"] or "?"))
                return r
            return w
        wrap(_corr, "plan_visit", mk_plan)

        def mk_hand(orig):
            def w(*a, **k):
                _corr.LAST_REFUSAL["why"] = ""
                M.bump("ruler_picks")
                r = orig(*a, **k)
                if r:
                    M.bump("ruler_pick_ok")
                else:
                    M.bump("ruler_pick_fail_" + (_corr.LAST_REFUSAL["why"] or "budget_or_other"))
                    try:
                        with open(os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "..", "refusals.csv"), "a") as rf:
                            rf.write(",".join(str(x) for x in (a[3], a[0][:8], a[1][:8], a[2], _corr.LAST_REFUSAL["why"])) + "\n")
                    except Exception:
                        pass
                return r
            return w
        wrap(nt, "_hand_to_letters", mk_hand)
    except Exception as exc:
        print(f"[road_traffic] refusal counters skipped: {exc!r}")

    from db import word_spread

    def mk_carry(orig):
        def w(*a, **k):
            n = orig(*a, **k)
            p = "post_" if M.post else ""
            M.bump(p + "carry_calls")
            if n:
                M.bump(p + "carry_deeds_told", int(n))
                M.bump(p + "carry_calls_told")
            return n
        return w
    wrap(word_spread, "carry", mk_carry)

    try:
        from db import post_engine

        def mk_post(orig):
            def w(*a, **k):
                M.post = True
                try:
                    return orig(*a, **k)
                finally:
                    M.post = False
            return w
        wrap(post_engine, "on_rider_arrival", mk_post)
    except Exception as exc:
        print(f"[road_traffic] no post_engine: {exc!r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--days", type=int, default=90)
    ap.add_argument("--skip", default="off_screen_engine,justice_engine,affect,herald,needs")
    a = ap.parse_args()
    try:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    except Exception:
        pass
    out = os.path.abspath(a.out)
    if os.path.exists(os.path.join(out, "world")):
        sys.exit("refusing: world exists")
    os.makedirs(os.path.join(out, "world"))
    dst = os.path.join(out, "world", "world.kuzu")
    shutil.copy2(a.src, dst)
    if os.path.exists(a.src + ".wal"):
        shutil.copy2(a.src + ".wal", dst + ".wal")
    os.environ["SOVEREIGN_WORLD_DIR"] = os.path.join(out, "world")

    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
    import balance_sim as bs
    conn = bs.ReopenableConn(dst)
    sim = bs.Sim(types.SimpleNamespace(
        out=out, variant="base", skip=a.skip, years=0, days=a.days,
        split_seed="rt", src=a.src))
    sim.configure_engines(conn)
    sim.install_pass_timers()
    install()

    import tick_engine
    gs = bs.rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    start = bs.date_of(gs[0][0])
    seed_fn = None
    t0 = time.time()
    rows_out = []
    f = open(os.path.join(out, "daily.csv"), "w", newline="", encoding="utf-8")
    w = csv.DictWriter(f, COLS)
    w.writeheader()
    for i in range(1, a.days + 1):
        day = start + datetime.timedelta(days=i)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 480",
                     {"d": day})
        M.cur = {}
        # The road MOVES (what /api/tick does between day passes): run_day_passes alone only
        # DEPARTS journeys - arrivals, stays and returns come from _advance_journeys. Without this
        # step the base commit's trips never land (6 trips filled MAX_ACTIVE_TRIPS for 90 days).
        # 12 strides of 2 hours across the day, clock written to each stride's end.
        for k in range(1, 13):
            conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                         {"t": min(120 * k, 1439)})
            try:
                tick_engine._advance_journeys(120, [])
            except Exception as exc:
                print(f"[road_traffic] _advance_journeys raised on {day}: {exc!r}")
        conn.execute("MATCH (g:GameState) SET g.current_time = 480")
        try:
            tick_engine.run_day_passes(day.toordinal(), [])
        except Exception as exc:
            print(f"[road_traffic] run_day_passes raised on {day}: {exc!r}")
        row = {"day": i, "date": str(day)}
        for k in COLS[2:]:
            row[k] = M.cur.get(k, 0)
        try:
            row["on_road_end"] = len(tick_engine._load_journeys())
        except Exception:
            row["on_road_end"] = -1
        try:
            from db import visits
            row["live_visits_end"] = len(visits._all_live(conn))
        except Exception:
            row["live_visits_end"] = -1
        w.writerow(row)
        f.flush()
        rows_out.append(row)
        if i % 10 == 0:
            print(f"[road_traffic] day {i} {day} elapsed {time.time() - t0:.0f}s "
                  f"total {json.dumps(M.total)}", flush=True)
        if i % 30 == 0:
            conn.reopen()
    f.close()
    with open(os.path.join(out, "arrivals.csv"), "w", newline="", encoding="utf-8") as af:
        aw = csv.writer(af)
        aw.writerow(["castle", "arrivals"])
        for k, v in sorted(M.arrivals.items(), key=lambda kv: -kv[1]):
            aw.writerow([k, v])
    summary = {"days": a.days, "start": str(start), "wall_s": round(time.time() - t0),
               "totals": M.total, "castles_with_arrivals": len(M.arrivals),
               "max_arrivals_one_castle": max(M.arrivals.values()) if M.arrivals else 0,
               "peak_on_road": max((r["on_road_end"] for r in rows_out), default=0),
               "mean_on_road": round(sum(r["on_road_end"] for r in rows_out)
                                     / max(1, len(rows_out)), 2)}
    with open(os.path.join(out, "summary.json"), "w", encoding="utf-8") as sf:
        json.dump(summary, sf, indent=1)
    print("[road_traffic] SUMMARY " + json.dumps(summary), flush=True)
    conn.close()


if __name__ == "__main__":
    main()
