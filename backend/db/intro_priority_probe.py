"""
intro_priority_probe.py - the intro slides' reads while the opening day strikes behind them
(afk-1129 WP-SLIDES, bug 20261125-180309 "these slides now load so much slower": dossiers 9.5-11 s
and the room up to 45 s, queued on kuzu_stmt_cache's cache.lock behind the strike).

Runs offline on COPIES of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe intro_priority_probe

Each scenario runs in its OWN child process on its own fresh copy (one strike per process).
A "slide" is the kind of read a slide makes, on SLIDE_THREADS threads at once (the dossier, the
tree, the room): for 4 souls each, the sheet, faith, place, close kin and temp traits - timed as
the wall clock of all three, on the SAME connection the day-pass worker strikes on (as the
server's request threads share `_conn`). Offline this shows the leaf-lock share of the live stall
only: the live server also had the room's materialisation, enrichment warms and page warms on the
connection (slow_requests.log), which no probe here reproduces.

THE LAW UNDER TEST
------------------
  Q  QUIET      a slide with nothing else running (the yardstick)
  F  FIRST      during the strike, with the worker marked low (kuzu_stmt_cache FOREGROUND FIRST,
                tick_engine._dp_worker): a slide stays near the quiet one
  B  BEFORE     the same with the marking taken out (the old behaviour) - printed, not checked:
                the numbers to compare
  S  STARVE     slides back to back for STARVE_S: the worker keeps a share of the connection (its
                step-aside is bounded, then it runs _LOW_RUN_S), the strike finishes, and leaves
                the world the unhurried strike leaves (the slides only read)
  W  WORLD      the strike's world is the same with the marking as without (finance state, econ
                state, ledgers, every soul's and title's coin, strongboxes, letters)
  P  PREACH     faith_spread.first_askable (two batched reads) picks the same soul as the old
                per-soul location_of + preach_ok walk, for every soul tried, and reads less
"""
import datetime
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

START = datetime.date(1066, 1, 1)
STARVE_S = 10.0          # S: how long the foreground reads back to back
PREACH_CAP_S = 90.0      # P: the comparison's time budget
SLIDE_THREADS = 3       # a slide's concurrent reads


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ============================================================================ the children
def _prepare_strike(conn):
    """A 1st of the month this world has not struck, 14:00, finance cursor 0 (as
    opening_background_probe). -> (day, now_min)."""
    from db import finance_engine as fe
    last = max([int(fe._load_state(conn).get("day") or 0)] + [int(r[0] or 0) for r in _rows(
        conn, "MATCH (l:LedgerNode) RETURN max(l.day)")])
    day = datetime.date.fromordinal(max(last, START.toordinal()) + 1)
    while day.day != 1:
        day += datetime.timedelta(days=1)
    now_min = day.toordinal() * 1440 + 14 * 60
    conn.execute("MATCH (g:GameState) SET g.current_date = date($d), g.current_time = $t",
                 {"d": day.isoformat(), "t": now_min % 1440})
    st = fe._load_state(conn)
    st["day"] = 0
    fe._save_state(conn, st)
    # the beats, the word and the holds' sweep are lord_day_probe's; here they only add noise
    from db import account_cover, finance_elbow, petitions
    account_cover.queue = lambda *a, **k: True
    finance_elbow.pass_ = lambda *a: False
    finance_elbow.sweep_holds = lambda *a: None
    petitions.pass_ = lambda *a: False
    import types
    word = types.ModuleType("db.daily_word")
    word.pass_ = lambda *a: False
    sys.modules["db.daily_word"] = word
    import db as _dbpkg
    _dbpkg.daily_word = word
    return day, now_min


def _burst_cast(conn):
    return [r[0] for r in _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                      "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 8")]


def _slide(conn, cast, now_min):
    """One slide: its reads come on SLIDE_THREADS request threads at once (the dossier, the tree,
    the room, as IntroSlideshow fires them), each a burst over half the cast. -> the wall time."""
    import threading
    half = (len(cast) + 1) // 2
    parts = [cast[i % 2 * half:(i % 2 + 1) * half] or cast for i in range(SLIDE_THREADS)]
    ts = [threading.Thread(target=_burst, args=(conn, p, now_min)) for p in parts]
    t0 = time.monotonic()
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return time.monotonic() - t0


def _burst(conn, cast, now_min):
    from db import kin, life_deeds, religion, temp_traits_engine as tte
    t0 = time.monotonic()
    for cid in cast:
        _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, c.roles, c.visible_traits",
              {"c": cid})
        religion.religion_of(conn, cid)
        life_deeds.location_of(conn, cid)
        kin.close_kin(conn, cid, include_self=False)
        tte.get_active_temp_traits(conn, cid, now_min)
    return time.monotonic() - t0


def child_slides(mode, world, out_path):
    import kuzu_stmt_cache as ksc
    ksc.install()
    if mode == "before":
        ksc.set_low_priority = lambda on: False      # the worker never marks itself: the old way
    import kuzu
    import threading
    worker_n = [0]                                    # statements the day-pass worker ran
    real_exec = kuzu.Connection.execute

    def _counting(self, *a, **k):
        if threading.current_thread().name == "day-passes":
            worker_n[0] += 1
        return real_exec(self, *a, **k)
    kuzu.Connection.execute = _counting
    from db import probe_harness
    db, conn = probe_harness.open_world(world)
    out = {"mode": mode}
    try:
        day, now_min = _prepare_strike(conn)
        out["strike_day"] = day.toordinal()
        cast = _burst_cast(conn)
        out["cast"] = len(cast)
        _burst(conn, cast, now_min)                   # warm: statements prepared, lazy schema run
        out["quiet"] = [_slide(conn, cast, now_min) for _ in range(5)]
        import tick_engine
        tick_engine.configure(conn, None, lambda: {})
        tick_engine.ASYNC_DAY_PASSES = True
        from db import lord_day
        t0 = time.monotonic()
        out["r1"] = lord_day.start_opening(conn, "intro")
        during = []
        hammer_end = t0 + STARVE_S
        hammer_n0 = worker_n[0]
        while tick_engine._dp_queue:
            during.append(_slide(conn, cast, now_min))
            if mode == "starve" and time.monotonic() < hammer_end:
                continue                              # back to back: the foreground never pauses
            if mode == "starve" and "hammer_s" not in out:
                out["hammer_s"] = time.monotonic() - t0
                out["hammer_worker_stmts"] = worker_n[0] - hammer_n0
                out["hammer_bursts"] = len(during)
            time.sleep(0.25)                          # a slide's reads come in bursts, then the player reads
        out["idle"] = tick_engine.wait_day_passes(timeout=900)
        out["strike_s"] = time.monotonic() - t0
        out["worker_stmts"] = worker_n[0]
        out["during"] = during
        from db.opening_background_probe import _snapshot
        out["snap"] = _snapshot(conn)
        out["after"] = [_slide(conn, cast, now_min) for _ in range(3)]
    finally:
        _te = sys.modules.get("tick_engine")
        if _te is not None:
            _te.wait_day_passes(timeout=900)          # never close the copy under a running strike
        probe_harness.close_world(db, conn)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, default=str)


def child_preach(world, out_path):
    import kuzu
    import kuzu_stmt_cache as ksc
    ksc.install()
    from db import probe_harness
    db, conn = probe_harness.open_world(world)
    out = {"mode": "preach"}
    try:
        from db import faith_spread as fs, life_deeds
        h01 = fs.religion.h01
        count = [0]
        real_exec = kuzu.Connection.execute

        def _counting(self, *a, **k):
            count[0] += 1
            return real_exec(self, *a, **k)
        kuzu.Connection.execute = _counting

        def old_first(cid, month, day_ord, keep):     # the walk before WP-SLIDES, verbatim
            for t in sorted(fs.circle_of(conn, cid), key=lambda x: (h01(f"preach|tgt|{cid}|{month}|{x}"), x)):
                if keep and life_deeds.location_of(conn, t) in keep:
                    continue
                if not fs.preach_ok(conn, cid, t, day_ord):
                    continue
                return t
            return ""

        day_ord = int(fs._today(conn))
        month = day_ord // 30
        pk = fs.player_keep(conn)
        # every preacher the month's query would reach, then a spread of other souls (the faithful
        # whose kin keep their faith, the faithless, the lone)
        preachers = [r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "AND ('Zealous' IN c.visible_traits OR 'Zealous' IN c.hidden_traits) "
                  "RETURN DISTINCT c.id ORDER BY c.id LIMIT 25")]
        others = [r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id")]
        others = others[::max(1, len(others) // 25)][:25]
        tried = sorted(set(preachers) | set(others))
        # a keep that holds somebody of each circle as well (the skip path), besides the player's
        some_locs = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                                               "WHERE c.id IN $ids RETURN l.id", {"ids": tried})}
        keeps = [("player", set(pk)), ("wide", set(sorted(some_locs)[::3]) | set(pk))]
        diffs, n, picked = [], 0, 0
        t_old = t_new = 0.0
        q_old = q_new = 0
        cap = time.monotonic() + PREACH_CAP_S         # the runner's 600 s: stop comparing, keep what ran
        for kname, keep in keeps:
            for cid in tried:
                if time.monotonic() > cap:
                    break
                for m in (month,):
                    c0, s0 = count[0], time.monotonic()
                    a = old_first(cid, m, day_ord, keep)
                    t_old += time.monotonic() - s0
                    q_old += count[0] - c0
                    c0, s0 = count[0], time.monotonic()
                    b = fs.first_askable(conn, cid, m, day_ord, keep)
                    t_new += time.monotonic() - s0
                    q_new += count[0] - c0
                    n += 1
                    picked += bool(a)
                    if a != b:
                        diffs.append([kname, cid, m, a, b])
        out.update({"tried": n, "picked": picked, "diffs": diffs[:10], "n_diffs": len(diffs),
                    "preachers": len(preachers), "t_old": t_old, "t_new": t_new,
                    "q_old": q_old, "q_new": q_new})
        c0, s0 = count[0], time.monotonic()
        out["month"] = [list(x) for x in fs.preach_month(conn, day_ord, month)]
        out["month_s"] = time.monotonic() - s0
        out["month_q"] = count[0] - c0
        kuzu.Connection.execute = real_exec
    finally:
        probe_harness.close_world(db, conn)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, default=str)


# ============================================================================ the parent
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def _run(mode, work, src):
    from db import probe_harness
    world = probe_harness.fresh_world(work, src, f"intro_{mode}")
    out_path = os.path.join(work, f"intro_{mode}.json")
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", mode, world, out_path],
                       cwd=BACKEND, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=2400)
    print(f"  ({mode}) child ran {time.monotonic() - t0:.0f}s", flush=True)
    tail = "\n".join((r.stdout or "").splitlines()[-15:] + (r.stderr or "").splitlines()[-15:])
    for line in (r.stdout or "").splitlines():
        if line.startswith(("[lord_day]", "[daypass]", "[kuzu_stmt_cache]")):
            print(f"  ({mode}) {line}")
    if r.returncode != 0 or not os.path.exists(out_path):
        print(f"--- child {mode} failed (rc {r.returncode}) ---\n{tail}")
        return None
    with open(out_path, encoding="utf-8") as f:
        return json.load(f)


def _stats(xs):
    if not xs:
        return "none"
    return (f"n={len(xs)} median {statistics.median(xs) * 1000:.0f} ms, "
            f"max {max(xs) * 1000:.0f} ms")


def main():
    from db import probe_harness
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="intro_prio_")
    src = probe_harness.resolve_src_db()
    first = _run("first", work, src)
    before = _run("before", work, src)
    starve = _run("starve", work, src)
    preach = _run("preach", work, src)
    check("children ran", None not in (first, before, starve, preach),
          str([x is None for x in (first, before, starve, preach)]))

    if first is not None:
        q = statistics.median(first["quiet"])
        print(f"(Q quiet burst ({first['cast']} souls): {_stats(first['quiet'])})")
        print(f"(F during the strike, worker marked low: {_stats(first['during'])}; "
              f"strike {first['strike_s']:.1f}s)")
        check("F the strike was queued and finished", first["r1"] == "started" and first["idle"],
              str((first["r1"], first["idle"])))
        check("F some bursts ran during the strike", len(first["during"]) >= 1, str(first["during"]))
        if first["during"]:
            med = statistics.median(first["during"])
            # near the quiet burst: the worker is out of the way between its statements; one
            # in-flight worker statement per burst start and the poll granularity are the slack
            check("F a slide burst during the strike stays near the quiet one",
                  med <= max(4.0 * q, q + 0.25), f"median {med:.3f}s vs quiet {q:.3f}s")
    if before is not None:
        print(f"(B during the strike, the old way (no marking): {_stats(before['during'])}; "
              f"strike {before['strike_s']:.1f}s)")
        check("B the strike was queued and finished", before["r1"] == "started" and before["idle"],
              str((before["r1"], before["idle"])))
    if starve is not None:
        print(f"(S bursts, back to back for {STARVE_S:.0f}s then spaced: {_stats(starve['during'])}; "
              f"strike {starve['strike_s']:.1f}s)")
        check("S the strike finishes under back-to-back foreground reads", starve["idle"] is True
              and starve["r1"] == "started", str((starve["r1"], starve["idle"])))
        if "hammer_s" in starve and before is not None and before["strike_s"] > 0:
            base = before["worker_stmts"] / before["strike_s"]
            got = starve["hammer_worker_stmts"] / max(starve["hammer_s"], 1e-6)
            print(f"(S the worker's statements/s: {got:.0f} under the back-to-back reads "
                  f"({starve['hammer_bursts']} bursts in {starve['hammer_s']:.1f}s), "
                  f"{base:.0f} unhurried)")
            # its share under a foreground that never pauses: _LOW_RUN_S of every
            # _LOW_WAIT_MAX_S + _LOW_RUN_S in theory; measured ~8-13% (it still contends for the lock)
            check("S the worker keeps a share under back-to-back reads (never starved)",
                  got >= 0.04 * base, f"{got:.0f}/s vs {base:.0f}/s unhurried")
    if first is not None and before is not None:
        for part in ("finance_state", "econ_state", "ledgers", "title_gold", "souls", "boxes",
                     "letters"):
            check(f"W {part}: the same with the marking as without",
                  first["snap"][part] == before["snap"][part], part)
            if starve is not None:
                check(f"W {part}: the same under back-to-back reads",
                      starve["snap"][part] == before["snap"][part], part)
    if preach is not None:
        print(f"(P {preach['tried']} walks ({preach['preachers']} Zealous preachers among the souls), "
              f"{preach['picked']} found a soul to ask; old walk {preach['q_old']} statements "
              f"{preach['t_old']:.2f}s, batched {preach['q_new']} statements {preach['t_new']:.2f}s; "
              f"the month's pass {preach['month_q']} statements {preach['month_s']:.2f}s)")
        check("P the batched walk picks the same soul as the old one, every time",
              preach["n_diffs"] == 0, f"{preach['n_diffs']} differ, e.g. {preach['diffs']}")
        check("P the batched walk reads no more than the old one", preach["q_new"] <= preach["q_old"],
              f"{preach['q_new']} > {preach['q_old']}")

    if not os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        import shutil
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "--child":
        if sys.argv[2] == "preach":
            child_preach(sys.argv[3], sys.argv[4])
        else:
            child_slides(sys.argv[2], sys.argv[3], sys.argv[4])
        sys.exit(0)
    try:
        main()
    finally:
        print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
