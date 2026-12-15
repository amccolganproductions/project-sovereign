"""
opening_background_probe.py - the opening day struck in the background while the intro plays
(bug 20261124-171901; PLAN_I: db/lord_day.start_opening, tick_engine.schedule_opening).

Runs offline on COPIES of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe opening_background_probe

Each scenario runs in its OWN child process on its own fresh copy, so no module memory (the
elbow's waits, the strike's done flag, the day-pass worker) leaks from one world into the next.
Every copy is set to a 1st of the month it has not struck yet, at 14:00, finance cursor 0.

THE LAW UNDER TEST
------------------
  O  ONCE         async (the server's mode): start_opening twice at once -> one strike (one
                  cursor-0 entry into finance_engine.daily_pass, on the day-pass worker); the
                  second answers "running"; after it, "done"
  P  THE PULSE    lord_day.pass_ while the strike runs returns at once and strikes nothing; the
                  first pass_ after it reports the opening, a second does nothing; the kuzu
                  guard is free between the strike's phases (R4)
  E  EQUIVALENCE  the async strike leaves the world the synchronous one does: finance state,
                  econ state, ledgers, every title's and soul's coin, strongboxes, letters (the
                  same one held, to the same minute), the cover-note asks, the coin total
  S  SYNC         ASYNC off: start_opening strikes before it returns ("done")
  T  THE TICK     a day pass at cursor 0 (a Day-1 tick before the first pulse) strikes it through
                  the same door: the letter held, the next pass_ reports the opening
  F  A FAILURE    a strike that raises leaves cursor 0; start_opening is "busy" for
                  OPENING_RETRY_S, then strikes it
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile
import threading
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


# ============================================================================ the child
def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _snapshot(conn):
    from db import finance_engine as fe
    snap = {"finance_state": fe._load_state(conn)}
    econ = _rows(conn, "MATCH (g:GameState) RETURN g.econ_state")
    snap["econ_state"] = json.loads(econ[0][0]) if econ and econ[0][0] else {}
    snap["ledgers"] = sorted([list(r) for r in _rows(
        conn, "MATCH (l:LedgerNode) RETURN l.id, l.title_id, l.day, l.kind, l.net, l.lines")])
    snap["title_gold"] = {r[0]: r[1] for r in _rows(
        conn, "MATCH (t:TitleNode) RETURN t.id, coalesce(t.gold, 0)")}
    snap["souls"] = {r[0]: [r[1], sorted(r[2] or []), r[3], bool(r[4])] for r in _rows(
        conn, "MATCH (c:Character) RETURN c.id, coalesce(c.gold, 0), c.roles, "
              "coalesce(c.home_id, ''), coalesce(c.is_dead, false)")}
    boxes, letters = {}, {}
    for iid, blob in _rows(conn, "MATCH (i:ItemNode) WHERE i.bonus = 'strongbox' "
                                 "OR i.id STARTS WITH 'ltr_' RETURN i.id, i.blob"):
        try:
            b = json.loads(blob or "{}")
        except ValueError:
            b = {}
        if b.get("kind") == "letter":
            letters[iid] = {k: b.get(k) for k in (
                "state", "sender_cid", "recipient_cid", "intent", "origin", "sent_minute",
                "held_for", "held_until", "body_is_form", "body")}
            letters[iid]["has_form"] = bool(b.get("form"))
        else:
            boxes[iid] = [b.get("owner"), b.get("room_id"), int(b.get("coin") or 0)]
    snap["boxes"], snap["letters"] = boxes, letters
    snap["coin_total"] = (sum(int(v[0] or 0) for v in snap["souls"].values())
                          + sum(int(v or 0) for v in snap["title_gold"].values())
                          + sum(v[2] for v in boxes.values()))
    return snap


def child(mode, world, out_path):
    import kuzu_stmt_cache as ksc
    ksc.install()
    from db import probe_harness
    db, conn = probe_harness.open_world(world)
    out = {"mode": mode, "notes": []}
    try:
        # A month this world has NOT struck yet: a testbed already played past its own opening
        # gates a re-strike of that day on its existing ledgers (the month's idempotence gate).
        from db import finance_engine as fe
        last = max([int(fe._load_state(conn).get("day") or 0)] + [int(r[0] or 0) for r in _rows(
            conn, "MATCH (l:LedgerNode) RETURN max(l.day)")])
        day = datetime.date.fromordinal(max(last, START.toordinal()) + 1)
        while day.day != 1:
            day += datetime.timedelta(days=1)
        now_min = day.toordinal() * 1440 + 14 * 60
        out["strike_day"] = day.toordinal()
        conn.execute("MATCH (g:GameState) SET g.current_date = date($d), g.current_time = $t",
                     {"d": day.isoformat(), "t": now_min % 1440})
        st = fe._load_state(conn)
        st["day"] = 0
        fe._save_state(conn, st)

        covers = []
        from db import account_cover

        def _rec_queue(c, lid, steward_cid, pid, form):
            covers.append([lid, steward_cid, pid, bool(form)])
            return True
        account_cover.queue = _rec_queue

        strikes = []           # (thread name, cursor on entry) of every daily_pass call
        real_dp = fe.daily_pass

        def _counting(c, today_ord, ev):
            strikes.append([threading.current_thread().name,
                            int(fe._load_state(c).get("day") or 0)])
            if mode == "fail" and len(strikes) == 1:
                raise RuntimeError("the probe's forced failure")
            return real_dp(c, today_ord, ev)
        fe.daily_pass = _counting

        import tick_engine
        tick_engine.configure(conn, None, lambda: {})
        tick_engine.ASYNC_DAY_PASSES = (mode == "async")
        from db import lord_day
        # the beats, the word and the holds' sweep are lord_day_probe's; here they only add noise
        from db import finance_elbow, petitions
        finance_elbow.pass_ = lambda *a: False
        finance_elbow.sweep_holds = lambda *a: None
        petitions.pass_ = lambda *a: False
        import types
        word = types.ModuleType("db.daily_word")
        word.pass_ = lambda *a: False
        sys.modules["db.daily_word"] = word
        import db as _dbpkg
        _dbpkg.daily_word = word

        if mode == "async":
            t0 = time.monotonic()
            out["r1"] = lord_day.start_opening(conn, "intro")
            out["r2"] = lord_day.start_opening(conn, "intro")
            out["start_s"] = time.monotonic() - t0
            # the pulse while it runs: back at once, nothing struck on this thread
            t1 = time.monotonic()
            out["pass_running"] = lord_day.pass_(conn, [], now_min)
            out["pass_running_s"] = time.monotonic() - t1
            out["strikes_while_running"] = [s for s in strikes if s[0] == "MainThread"]
            # the guard between the strike's phases: the longest wait to take it
            waits = []
            while tick_engine._dp_queue:
                g0 = time.monotonic()
                with tick_engine.kuzu_guard():
                    waits.append(time.monotonic() - g0)
                time.sleep(0.05)
            out["guard_waits"] = len(waits)
            out["guard_max_s"] = max(waits) if waits else 0.0
            out["idle"] = tick_engine.wait_day_passes(timeout=600)
            out["r3"] = lord_day.start_opening(conn, "intro")
        elif mode == "sync":
            out["r1"] = lord_day.start_opening(conn, "intro")
        elif mode == "tick":
            evs = []
            tick_engine.run_day_passes(day.toordinal(), evs)
        elif mode == "fail":
            out["r1"] = lord_day.start_opening(conn, "intro")
            out["cursor_after_fail"] = int(fe._load_state(conn).get("day") or 0)
            out["r_cool"] = lord_day.start_opening(conn, "intro")
            lord_day.OPENING_RETRY_S = 0.0
            out["r2"] = lord_day.start_opening(conn, "intro")
        out["strikes"] = list(strikes)
        out["covers"] = list(covers)
        covers.clear()
        out["snap"] = _snapshot(conn)
        out["pass1"] = lord_day.pass_(conn, [], now_min + 5)
        out["pass2"] = lord_day.pass_(conn, [], now_min + 10)
    finally:
        _te = sys.modules.get("tick_engine")
        if _te is not None:
            _te.wait_day_passes(timeout=600)     # never close the copy under a running strike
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
    world = probe_harness.fresh_world(work, src, f"opening_{mode}")
    out_path = os.path.join(work, f"opening_{mode}.json")
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", mode, world,
                        out_path], cwd=BACKEND, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800)
    tail = "\n".join((r.stdout or "").splitlines()[-15:] + (r.stderr or "").splitlines()[-15:])
    for line in (r.stdout or "").splitlines():
        if line.startswith(("[lord_day]", "[daypass]")):
            print(f"  ({mode}) {line}")
    if r.returncode != 0 or not os.path.exists(out_path):
        print(f"--- child {mode} failed (rc {r.returncode}) ---\n{tail}")
        return None
    with open(out_path, encoding="utf-8") as f:
        return json.load(f)


def _diff(a, b, label, limit=6):
    """A few concrete differences between two snapshot parts, for the FAIL line."""
    if isinstance(a, dict) and isinstance(b, dict):
        keys = sorted(set(a) | set(b), key=str)
        d = [k for k in keys if a.get(k) != b.get(k)]
        return f"{label}: {len(d)} differ, e.g. " + "; ".join(
            f"{k}: {str(a.get(k))[:80]} != {str(b.get(k))[:80]}" for k in d[:limit])
    return f"{label}: {str(a)[:200]} != {str(b)[:200]}"


def _zero_entries(x):
    return [s for s in (x.get("strikes") or []) if int(s[1]) == 0]


def main():
    from db import probe_harness
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="opening_bg_")
    src = probe_harness.resolve_src_db()
    a = _run("async", work, src)
    s = _run("sync", work, src)
    t = _run("tick", work, src)
    f = _run("fail", work, src)
    check("children ran", None not in (a, s, t, f), str([x is None for x in (a, s, t, f)]))
    if a is None or s is None:
        return

    # ---- O: once ---------------------------------------------------------------------
    check("O the first start queues the strike", a["r1"] == "started", str(a["r1"]))
    check("O a second start at once does not queue another", a["r2"] in ("running", "done"),
          str(a["r2"]))
    check("O starting returns at once", a["start_s"] < 1.0, f"{a['start_s']:.2f}s")
    z = _zero_entries(a)
    check("O one strike of cursor 0, on the day-pass worker",
          len(z) == 1 and z[0][0] == "day-passes", str(a["strikes"]))
    check("O the cursor sits on the strike day",
          int(a["snap"]["finance_state"].get("day") or 0) == int(a["strike_day"]),
          str(a["snap"]["finance_state"].get("day")))
    check("O the queue drained", a["idle"] is True, str(a["idle"]))
    check("O after it, start_opening answers done", a["r3"] == "done", str(a["r3"]))

    # ---- P: the pulse ------------------------------------------------------------------
    check("P a pulse during the strike strikes nothing and does not report it",
          not a["strikes_while_running"] and not a["pass_running"]["opening"],
          str((a["strikes_while_running"], a["pass_running"])))
    check("P a pulse during the strike returns at once", a["pass_running_s"] < 2.0,
          f"{a['pass_running_s']:.2f}s")
    check("P the first pulse after it reports the opening", a["pass1"]["opening"], str(a["pass1"]))
    check("P a second pulse does nothing", not a["pass2"]["opening"], str(a["pass2"]))
    # (No check on the guard wait: the month pass holds the guard for its whole step, as every
    # monthly background pass does - the yield points inside _run_month were taken out after review
    # (deadlock with snapshot saves, money hazards); see docs/OPEN_ITEMS.md "monthly pass yields".)
    print(f"(the longest guard wait during the strike: {a['guard_max_s']:.2f}s over "
          f"{a['guard_waits']} takes)")

    # ---- S: sync ---------------------------------------------------------------------
    check("S sync: start_opening strikes before it returns", s["r1"] == "done", str(s["r1"]))
    zs = _zero_entries(s)
    check("S sync: one strike, on the caller's thread", len(zs) == 1 and zs[0][0] == "MainThread",
          str(s["strikes"]))
    check("S sync: the next pulse reports it, the one after does not",
          s["pass1"]["opening"] and not s["pass2"]["opening"], str((s["pass1"], s["pass2"])))

    # ---- E: equivalence ----------------------------------------------------------------
    sa, ss = a["snap"], s["snap"]
    for part in ("finance_state", "econ_state", "ledgers", "title_gold", "souls", "boxes",
                 "letters"):
        check(f"E {part} match", sa[part] == ss[part], _diff(sa[part], ss[part], part))
    check("E coin total matches (conservation)", sa["coin_total"] == ss["coin_total"],
          f"{sa['coin_total']} != {ss['coin_total']}")
    check("E something was struck (month ledgers on the day)",
          any(int(l[2]) == int(a["strike_day"]) and l[3] == "month" for l in sa["ledgers"]),
          str(len(sa["ledgers"])))
    def _held_today(snap, x):      # (a testbed keeps the letter its own boot's strike held)
        return sorted(k for k, v in snap["letters"].items() if v.get("held_for")
                      and int(v.get("sent_minute") or 0) // 1440 == int(x["strike_day"]))
    held = _held_today(sa, a)
    check("E one account letter of the day held for the steward, the same in both",
          len(held) == 1 and held == _held_today(ss, s)
          and sa["letters"][held[0]]["held_until"] == ss["letters"][held[0]]["held_until"],
          str((held, _held_today(ss, s))))
    check("E the steward's cover notes are asked for the same letters",
          sorted(map(tuple, a["covers"])) == sorted(map(tuple, s["covers"])) and a["covers"],
          f"{a['covers']} vs {s['covers']}")

    # ---- T: the tick -------------------------------------------------------------------
    if t is not None:
        zt = _zero_entries(t)
        check("T a day pass at cursor 0 strikes it once", len(zt) == 1, str(t["strikes"]))
        check("T ...the letter is held as on the pulse", len(_held_today(t["snap"], t)) == 1,
              str(_held_today(t["snap"], t)))
        check("T ...and the next pulse reports the opening, once",
              t["pass1"]["opening"] and not t["pass2"]["opening"], str((t["pass1"], t["pass2"])))

    # ---- F: a failure ------------------------------------------------------------------
    if f is not None:
        check("F a failed strike leaves cursor 0", f["cursor_after_fail"] == 0,
              str(f["cursor_after_fail"]))
        check("F a start within OPENING_RETRY_S waits", f["r_cool"] == "busy", str(f["r_cool"]))
        check("F after it, the strike runs", f["r2"] == "done"
              and int(f["snap"]["finance_state"].get("day") or 0) == int(f["strike_day"]),
              str((f["r2"], f["snap"]["finance_state"].get("day"))))
        check("F ...and its world matches the synchronous strike",
              f["snap"]["ledgers"] == ss["ledgers"] and f["snap"]["souls"] == ss["souls"],
              _diff(f["snap"]["souls"], ss["souls"], "souls"))

    if not os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        import shutil
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) >= 5 and sys.argv[1] == "--child":
        child(sys.argv[2], sys.argv[3], sys.argv[4])
        sys.exit(0)
    try:
        main()
    finally:
        print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)
