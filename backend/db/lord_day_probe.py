"""
lord_day_probe.py - the lord's day, driven from the idle pulse (db/lord_day.py).

Runs offline on a COPY of the world (no server, no model):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lord_day_probe

THE LAW UNDER TEST
------------------
  A  THE OPENING DAY  cursor 0 on an account day -> the account is struck once; a second
                      call does not strike again; a Span suspension holds it back
  B  THE GUARDS       Span flag / open Span / own parley / circle / sitting / pastime /
                      sneaking each block the beats (an unreadable guard is busy)
  C  THE SPACING      one beat, then none for BEAT_GAP_MIN; elbow first, else petition
  D  THE WORD         a daily_word that raises does not stop the rest
"""
import contextlib
import io
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import datetime  # noqa: E402

import main as m  # noqa: E402
import parley_session as ps  # noqa: E402

import db  # noqa: E402
from db import finance_elbow  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import lord_day  # noqa: E402
from db import needs  # noqa: E402
from db import pastime_engine as pt  # noqa: E402
from db import petitions  # noqa: E402
from db import probe_harness  # noqa: E402
from db import sneak_state  # noqa: E402
from db import span_engine  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue().splitlines()


probe_harness.assert_single_identity()
conn = m.conn

JAN1 = datetime.date(1066, 1, 1).toordinal()
NOW = JAN1 * 1440 + 14 * 60


def set_cursor(v):
    st = fe._load_state(conn)
    st["day"] = v
    fe._save_state(conn, st)


# ---- stubs: the two beats and the daily word record their calls -------------
calls = {"elbow": 0, "petition": 0, "word": 0}
answers = {"elbow": False, "petition": False}
real_fp, real_pp = finance_elbow.pass_, petitions.pass_
real_dp = fe.daily_pass
struck = []


def fake_elbow(c, ev, now):
    calls["elbow"] += 1
    return answers["elbow"]


def fake_petition(c, ev, now):
    calls["petition"] += 1
    return answers["petition"]


def counting_daily(c, today_ord, ev):
    struck.append(today_ord)
    return real_dp(c, today_ord, ev)


word_mod = types.ModuleType("db.daily_word")
word_mode = {"raise": False}


def fake_word(c, ev, now):
    calls["word"] += 1
    if word_mode["raise"]:
        raise RuntimeError("the word failed")
    return True


word_mod.pass_ = fake_word
real_word = sys.modules.get("db.daily_word")
real_word_attr = getattr(db, "daily_word", None)
sys.modules["db.daily_word"] = word_mod
db.daily_word = word_mod
finance_elbow.pass_, petitions.pass_, fe.daily_pass = fake_elbow, fake_petition, counting_daily


def reset():
    lord_day._last_beat["min"] = -10 ** 9
    calls.update(elbow=0, petition=0, word=0)
    answers.update(elbow=False, petition=False)


try:
    # ===== A  THE OPENING DAY ===================================================
    print("\n--- A: the opening day ---")
    reset()
    set_cursor(0)
    r, _ = quiet(lord_day.pass_, conn, [], NOW)
    check("A cursor 0 on 1 Jan: the account is struck once, at today's ordinal",
          r["opening"] and struck == [JAN1], str((r, struck)))
    check("A the cursor now sits on today", int(fe._load_state(conn).get("day") or 0) == JAN1)
    r2, _ = quiet(lord_day.pass_, conn, [], NOW + 5)
    check("A a second call does not strike again", not r2["opening"] and struck == [JAN1],
          str((r2, struck)))
    check("A the word is offered on every pass", calls["word"] == 2 and r["word"], str(calls))

    reset()
    struck.clear()
    set_cursor(0)
    needs.SPAN_SUSPEND = True
    try:
        r, _ = quiet(lord_day.pass_, conn, [], NOW)
    finally:
        needs.SPAN_SUSPEND = False
    check("A a Span suspension holds the opening back", not r["opening"] and not struck,
          str((r, struck)))
    set_cursor(JAN1)                 # a save from day two: cursor set, nothing happens
    struck.clear()
    r, _ = quiet(lord_day.pass_, conn, [], NOW + 1440)
    check("A a save with a cursor already set does not re-strike", not r["opening"] and not struck)

    # ===== B  THE GUARDS ========================================================
    print("\n--- B: the guards ---")
    reset()
    answers["elbow"] = True
    r, _ = quiet(lord_day.pass_, conn, [], NOW)
    check("B free lord: the steward's beat is offered and lands",
          r["beat"] == "elbow" and calls["elbow"] == 1, str((r, calls)))

    def blocked(label, patch):
        reset()
        answers["elbow"] = answers["petition"] = True
        undo = patch()
        try:
            r, _ = quiet(lord_day.pass_, conn, [], NOW)
        finally:
            undo()
        check(f"B {label} blocks the beats",
              r["beat"] is None and calls["elbow"] == 0 and calls["petition"] == 0,
              str((r, calls)))

    def swap(obj, name, val):
        def go():
            old = getattr(obj, name)
            setattr(obj, name, val)
            return lambda: setattr(obj, name, old)
        return go

    blocked("SPAN_SUSPEND", swap(needs, "SPAN_SUSPEND", True))
    blocked("an open Span", swap(span_engine, "is_open", lambda c: True))
    blocked("the lord's own parley", swap(ps, "player_parley_busy", lambda: True))
    blocked("a circle", swap(ps, "multi_live", lambda *a: True))
    blocked("a live sitting", swap(ps, "formal_state", lambda: {"live": True}))
    blocked("a pastime", swap(pt, "active", lambda c: {"kind": "x"}))
    blocked("sneaking", swap(sneak_state, "is_sneaking", lambda c, cid: True))

    def boom(*a, **k):
        raise RuntimeError("guard unreadable")
    blocked("an unreadable guard (treated as busy)", swap(pt, "active", boom))

    # ===== C  THE SPACING =======================================================
    print("\n--- C: the spacing ---")
    reset()
    answers["petition"] = True
    r, _ = quiet(lord_day.pass_, conn, [], NOW)
    check("C elbow quiet -> the petitioner walks up", r["beat"] == "petition"
          and calls["elbow"] == 1 and calls["petition"] == 1, str((r, calls)))
    r, _ = quiet(lord_day.pass_, conn, [], NOW + 30)
    check("C a second beat within 90 minutes is blocked", r["beat"] is None
          and calls["petition"] == 1, str((r, calls)))
    r, _ = quiet(lord_day.pass_, conn, [], NOW + lord_day.BEAT_GAP_MIN)
    check("C after the gap a beat is offered again", r["beat"] == "petition", str(r))
    reset()
    r, _ = quiet(lord_day.pass_, conn, [], NOW)
    check("C nothing to say -> no beat and no spacing stamped",
          r["beat"] is None and lord_day._last_beat["min"] < 0, str(r))

    # ===== D  THE WORD ==========================================================
    print("\n--- D: a failing daily word ---")
    reset()
    struck.clear()
    set_cursor(0)
    answers["elbow"] = True
    word_mode["raise"] = True
    r, lines = quiet(lord_day.pass_, conn, [], NOW)
    check("D the failed word is printed and the account and the beat still ran",
          r["opening"] and r["beat"] == "elbow" and not r["word"]
          and any("daily word skipped" in ln for ln in lines), str((r, lines)))

    # ===== E  EVERY BUBBLE (P3.5: town global pass + grounds walk-up) ===========
    print("\n--- E: town global pass and fort grounds walk-up ---")
    import tick_engine  # noqa: E402
    from db import idle_engine as ie  # noqa: E402
    from db import post_engine  # noqa: E402
    from db import word as _word_e  # noqa: E402
    pid = lord_day._player_id(conn)
    t_res = conn.execute(
        "MATCH (s:LocationNode {type: 'Settlement'}) RETURN s.id ORDER BY s.id LIMIT 1")
    town_id = t_res.get_next()[0] if t_res.has_next() else None
    assert pid and town_id, f"need player and settlement ({pid}, {town_id})"

    # E1: in a town, main.idle_pulse runs pass_global (daily word + sweep_holds)
    # and does NOT run pass_walkups.
    reset()
    word_mode["raise"] = False
    answers["elbow"] = answers["petition"] = True
    sweep_hits = []
    real_sweep = finance_elbow.sweep_holds
    orig_ploc = m.character_locations.get(pid)
    orig_pulse_t = m._last_pulse["t"]
    orig_ai = getattr(m, "ai_client", None)

    def counting_sweep(c, now_min):
        sweep_hits.append(int(now_min))
        return real_sweep(c, now_min)

    finance_elbow.sweep_holds = counting_sweep
    try:
        m.ai_client = None
        m.character_locations[pid] = town_id
        m._last_pulse["t"] = 0.0
        pr, _ = quiet(m.idle_pulse, m.IdlePulseRequest())
    finally:
        m.ai_client = orig_ai
        finance_elbow.sweep_holds = real_sweep
        m._last_pulse["t"] = orig_pulse_t
        if orig_ploc is None:
            m.character_locations.pop(pid, None)
        else:
            m.character_locations[pid] = orig_ploc
    check("E1 in a town: idle_pulse runs daily_word and sweep_holds, skips walk-ups",
          calls["word"] == 1 and len(sweep_hits) == 1
          and calls["elbow"] == 0 and calls["petition"] == 0,
          f"calls={calls} sweeps={sweep_hits} out={pr}")

    # E2: on his fort's grounds, finance_elbow._walk_up stages the steward onto
    # the grounds (and refuses when the lord stands away in a town).
    fort = post_engine.place_of_char(conn, pid)
    r_res = conn.execute(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
        "RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort}) if fort else None
    keep_room = (r_res.get_next()[0] if (r_res and r_res.has_next()) else fort)
    s_res = conn.execute(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")
    stew_cid = s_res.get_next()[0] if s_res.has_next() else None
    assert fort and stew_cid, f"need player fort and steward candidate ({fort}, {stew_cid})"
    locs = tick_engine._get_locations()
    orig_pl = locs.get(pid)
    orig_sl = locs.get(stew_cid)
    orig_app = dict(ie._live_approaches)
    orig_hailed = dict(ie._hailed)
    orig_carry = dict(getattr(_word_e, "_carrying", {}) or {})
    real_carrier = finance_elbow._carrier_cid
    real_stage = ie._stage_arrival
    real_save = fe._save_state
    staged_rooms = []

    def fake_stage(c, ctx, decision, locations, player_id, events_out,
                   room, cordial, now_min, ttl_s=None):
        staged_rooms.append((ctx["cid"], room))
        return "seek_player"

    finance_elbow._carrier_cid = lambda c, st, p, t, off: stew_cid
    ie._stage_arrival = fake_stage
    fe._save_state = lambda c, st: None
    ie._live_approaches.clear()
    ie._hailed.clear()
    if hasattr(_word_e, "_carrying"):
        _word_e._carrying.clear()
    try:
        ask = {"key": "probe_grounds_ask", "kind": "test", "args": {},
               "why": "steward grounds check", "latch_at_delivery": True}
        locs[pid] = fort
        locs[stew_cid] = keep_room
        ok_grounds, _ = quiet(finance_elbow._walk_up, conn, fe, {}, pid,
                              ask, "t_probe", NOW, [], {}, JAN1)
        locs[pid] = town_id
        locs[stew_cid] = keep_room
        ok_town, _ = quiet(finance_elbow._walk_up, conn, fe, {}, pid,
                           {**ask, "key": "probe_town_ask"}, "t_probe",
                           NOW, [], {}, JAN1)
    finally:
        finance_elbow._carrier_cid = real_carrier
        ie._stage_arrival = real_stage
        fe._save_state = real_save
        ie._live_approaches.clear()
        ie._live_approaches.update(orig_app)
        ie._hailed.clear()
        ie._hailed.update(orig_hailed)
        if hasattr(_word_e, "_carrying"):
            _word_e._carrying.clear()
            _word_e._carrying.update(orig_carry)
        if orig_pl is None:
            locs.pop(pid, None)
        else:
            locs[pid] = orig_pl
        if orig_sl is None:
            locs.pop(stew_cid, None)
        else:
            locs[stew_cid] = orig_sl
    check("E2 on his grounds: steward walks up onto the fort node; in town refused",
          ok_grounds is True and staged_rooms == [(stew_cid, fort)]
          and ok_town is False,
          f"grounds={ok_grounds} town={ok_town} staged={staged_rooms}")
finally:
    finance_elbow.pass_, petitions.pass_, fe.daily_pass = real_fp, real_pp, real_dp
    if real_word is None:
        sys.modules.pop("db.daily_word", None)
    else:
        sys.modules["db.daily_word"] = real_word
    if real_word_attr is None:
        if hasattr(db, "daily_word"):
            del db.daily_word
    else:
        db.daily_word = real_word_attr

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
