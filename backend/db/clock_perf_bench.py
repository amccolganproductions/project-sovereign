"""
What a tick actually COSTS — the number the stride policy rests on.

world_clock fires one schedule pass per game minute for player-scale advances
and strides the long ones. Whether that is affordable is an empirical question,
not an opinion: measure one pass in a busy keep, then read the stride
thresholds (DISCRETE_MAX_MIN / RAPID_* / SLEEP_STRIDE_MIN) off the answer.

Writes clock_perf_latest.json under SOVEREIGN_PROBE_WORK_DIR when set, else beside
this file. A BENCH, not a probe: it measures and asserts nothing, so since 2026-10-05
its name keeps it out of run_probes.py discovery (it used to count as a 0/0 PASS).

    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \
        clock_perf_bench.py -World larkhold-5b0aed
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import tick_engine  # noqa: E402
import world_clock  # noqa: E402


class QueryCounter:
    """Count Kuzu round-trips by wrapping the shared connection's execute."""

    def __init__(self):
        self.n = 0
        self._orig = None

    def __enter__(self):
        orig = main.conn.execute

        def counting(*a, **k):
            self.n += 1
            return orig(*a, **k)

        try:
            main.conn.execute = counting
            self._orig = orig
        except Exception:
            self._orig = None
        return self

    def __exit__(self, *exc):
        if self._orig is not None:
            main.conn.execute = self._orig
        return False


def set_clock(minutes):
    main.conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                      {"t": int(minutes)})


def stage(pid, fort):
    from db.generate_on_demand import ensure_poi_structures
    import world_api
    for s in (ensure_poi_structures(main.conn, fort) or []):
        sid = s.get("id") if isinstance(s, dict) else s
        if sid:
            try:
                world_api.world_building(sid)
            except Exception:
                pass
    from db import sneak_state
    rooms = [r[0] for r in rows("""
        MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
              -[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room'
        RETURN r.id ORDER BY r.id""", {"f": fort})]
    if rooms:
        main.dev_teleport(rooms[0])
    from db import drama_engine as de
    de.BUBBLE_FORT["id"] = fort
    return len(rooms)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def measure_pass(heavy, ambience, reps=5):
    """ms and Kuzu queries for ONE one-minute pass in the current bubble."""
    set_clock(600)
    tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=heavy,
                               ambience=ambience, lanes_timeout_s=None)
    times = []
    queries = 0
    for i in range(reps):
        set_clock(600 + i)
        with QueryCounter() as qc:
            t0 = time.perf_counter()
            tick_engine._schedule_pass(1, [], dispatch_idle=False,
                                       heavy=heavy, ambience=ambience,
                                       lanes_timeout_s=None)
            times.append((time.perf_counter() - t0) * 1000.0)
        queries = qc.n
    times.sort()
    return {"ms_median": round(times[len(times) // 2], 1),
            "ms_max": round(times[-1], 1), "queries": queries}


def measure_advance(minutes):
    set_clock(480)
    strides = world_clock.plan_ticks(minutes)
    t0 = time.perf_counter()
    w = world_clock.advance(main.conn, minutes, reason="tick",
                            dispatch_idle=False, lanes_timeout_s=None)
    ms = (time.perf_counter() - t0) * 1000.0
    return {"minutes": minutes, "passes": len(strides),
            "ms": round(ms, 1), "moved": w["moved"]}


def measure_lock_wait():
    """A walk must return promptly even while a pulse squats on the pump."""
    from db import idle_engine as ie
    set_clock(600)
    release = threading.Event()

    def squat():
        with ie._PUMP_LOCK:
            release.wait(3.0)

    t = threading.Thread(target=squat, daemon=True)
    t.start()
    time.sleep(0.15)
    t0 = time.perf_counter()
    w = world_clock.advance(main.conn, 12, reason="walk", dispatch_idle=False,
                            lanes_timeout_s=world_clock.PUMP_WAIT["walk"])
    ms = (time.perf_counter() - t0) * 1000.0
    release.set()
    t.join(timeout=5.0)
    return {"ms": round(ms, 1), "budget_s": world_clock.PUMP_WAIT["walk"],
            "deferred": w["lanes_deferred"], "minutes_still_spent": w["minutes"]}


def run():
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
               "RETURN c.id")[0][0]
    fort = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                "RETURN f.id ORDER BY f.id LIMIT 1")[0][0]
    n_rooms = stage(pid, fort)
    souls = rows("""
        MATCH (c:Character)-[:LOCATED_IN]->(x:LocationNode)
        WHERE x.id = $f OR EXISTS {
            MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(x) }
        RETURN count(c)""", {"f": fort})
    n_souls = souls[0][0] if souls else 0
    print(f"[perf] keep: {n_rooms} rooms, ~{n_souls} souls in the bubble")

    out = {"rooms": n_rooms, "souls": n_souls, "passes": {}, "advances": [],
           "policy": {
               "DISCRETE_MAX_MIN": world_clock.DISCRETE_MAX_MIN,
               "RAPID_MAX_MIN": world_clock.RAPID_MAX_MIN,
               "RAPID_STRIDE_MIN": world_clock.RAPID_STRIDE_MIN,
               "SLEEP_STRIDE_MIN": world_clock.SLEEP_STRIDE_MIN,
               "MAX_PASSES_PER_CALL": world_clock.MAX_PASSES_PER_CALL,
           }}

    print()
    print("--- one one-minute pass, by phase ---")
    for heavy in (True, False):
        for amb in (True, False):
            key = f"heavy={heavy},ambience={amb}"
            m = measure_pass(heavy, amb)
            out["passes"][key] = m
            print(f"  {key:26s} {m['ms_median']:7.1f}ms median "
                  f"({m['ms_max']:.1f} max, {m['queries']} queries)")

    print()
    print("--- world_clock.advance, end to end ---")
    for m in (1, 2, 4, 12, 30, 60, 180, 480, 1440):
        r = measure_advance(m)
        out["advances"].append(r)
        per = r["ms"] / max(1, r["passes"])
        print(f"  {r['minutes']:5d} min -> {r['passes']:3d} passes  "
              f"{r['ms']:8.1f}ms total ({per:6.1f}ms/pass), "
              f"{r['moved']} moved")

    print()
    print("--- the lock budget ---")
    lw = measure_lock_wait()
    out["lock_wait"] = lw
    print(f"  a 12-minute walk against a 3s squatter: {lw['ms']:.1f}ms "
          f"(budget {lw['budget_s']}s), deferred={lw['deferred']}, "
          f"minutes still spent={lw['minutes_still_spent']}")

    dest = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.dirname(__file__), "clock_perf_latest.json")
    with open(dest, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print()
    print(f"[perf] wrote {dest}")

    # A soft verdict, so a regression is loud without failing the run.
    walk12 = next((a for a in out["advances"] if a["minutes"] == 12), None)
    sleep = next((a for a in out["advances"] if a["minutes"] == 480), None)
    print()
    if walk12:
        verdict = "OK" if walk12["ms"] < 1500 else "SLOW"
        print(f"[verdict] a 12-minute walk costs {walk12['ms']:.0f}ms "
              f"({walk12['passes']} discrete ticks) — {verdict}")
    if sleep:
        verdict = "OK" if sleep["ms"] < 3000 else "SLOW"
        print(f"[verdict] a night's sleep costs {sleep['ms']:.0f}ms "
              f"({sleep['passes']} strided passes) — {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(run())
