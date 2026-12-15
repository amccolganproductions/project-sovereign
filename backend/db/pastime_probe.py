"""
Headless pastime probe (deed epic M5) — occupied waits, end to end.

Asserts what no screenshot can:
  1. BEGIN      — /api/pastime/begin prices the activity (keyword drift under
                  NO_LLM) and persists the blob in GameState.pastime_state.
  2. DRIFT      — post_tick applies pro-rated drift; fractional carry means
                  half-hour strides still land their due; completion fires
                  pastime_interrupt {kind: complete} on the closing stride.
  3. INTERRUPT  — a parley begun mid-span breaks the wait (kind: confronted).
  4. END        — /api/pastime/end returns a vignette, journals ONCE, clears
                  the blob; a second end is a benign no-op.
  (5. DEEDS — RETIRED 2026-10-06: "a deed clears an active pastime" and "a
                  long deed arms the handoff pastime after its own tick" were
                  properties of the lord's free-text solo deed box, which is
                  gone. No chip clears a pastime or arms a handoff, so there is
                  nothing left to pin; db.pastime_engine.begin_from_deed has no
                  caller now.)

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\pastime_probe.py
"""
import datetime
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "pastime_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# --- the live-main stub (this module IS __main__ in a standalone run) -------
# This probe stands in for main.py: mainref.live_main() will hand engines
# THIS module, so their reach for session_history / fetch_characters / the
# rest lands on the stubs below. Opt-in — without it live_main() returns
# None here, because __main__ alone is no longer proof (the gen child is
# __main__ too, and used to be mistaken for the server).
SOVEREIGN_MAIN_STUB = True

session_history = []
witnessed_history = {}
active_parley_members = set()
turns_since_last_speech = {}
is_whispering = False
character_locations = {}

_FETCH = {"player": None, "npcs": []}


def fetch_characters(conn):
    return _FETCH["player"], list(_FETCH["npcs"])


def _sneak_hidden(observer_id, cid, fort_id=None):
    return False


def get_relations(conn, a, b):
    return {"opinion": 0, "fear": 0, "trust": 0}


def advance_time(conn, minutes):
    res = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not res.has_next():
        return None, None
    row = res.get_next()
    g_date, g_time = row[0], row[1] if row[1] is not None else 480
    total = g_time + minutes
    new_date = g_date + datetime.timedelta(days=total // 1440)
    new_time = total % 1440
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": new_date, "t": new_time})
    return new_date, new_time


def stat(conn, pid, key):
    return rows(conn, f"MATCH (c:Character {{id: $id}}) RETURN c.{key}",
                {"id": pid})[0][0] or 0


def set_stat(conn, pid, key, val):
    conn.execute(f"MATCH (c:Character {{id: $id}}) SET c.{key} = $v",
                 {"id": pid, "v": int(val)})


def main():
    print(f"source world: {SRC_DB}")
    db, conn = open_world(fresh_world("pastime"))
    try:
        import tick_engine
        from db import pastime_engine as pe
        tick_engine.configure(conn, None, lambda: character_locations)
        pe.configure(conn, None)
        import player_api
        player_api._conn = conn

        pid, pname = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                                "RETURN c.id, c.name")[0]
        player = {"id": pid, "name": pname, "role_desc": "Lord",
                  "stress": 50, "piety": 50, "health": 50, "gold": 100}
        _FETCH["player"] = player
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo', "
                     "g.current_time = 480")

        # ---- 1. BEGIN --------------------------------------------------------
        r = pe.post_pastime_begin(pe.PastimeBeginRequest(
            activity="train at arms in the yard", minutes=240))
        check("begin: ok with a priced plan", r.get("ok") is True)
        blob = pe.active(conn)
        check("begin: blob persisted", bool(blob) and blob["planned_minutes"] == 240)
        check("begin: keyword drift priced",
              blob["drift_per_hour"] == {"health": 1, "stress": 1})

        # ---- 2. DRIFT + COMPLETION -------------------------------------------
        # calm-tide: the hourly stress tide would pull him toward his resting point
        # across these strides; this probe pins the PASTIME's own drift, so the tide
        # is held still here (stress_tide_probe pins the tide).
        from db import affect as _aff_pt
        _aff_pt.hourly_tide = lambda *a, **k: 0
        set_stat(conn, pid, "health", 50)
        set_stat(conn, pid, "stress", 50)
        # This drift read 51, not 54, for weeks: the first stride of a fresh
        # process took a night's stress off at nine in the morning, because
        # affect.daily_decay's cursor lived only in memory. It lives in the
        # save since 2026-09-22, so no arming is needed (deed_probe pins it).
        interrupts = []
        for _ in range(4):
            out = tick_engine.post_tick(tick_engine.TickRequest(minutes=60))
            interrupts.append(out.get("pastime_interrupt"))
        check("drift: four hours of training landed",
              stat(conn, pid, "health") == 54 and stat(conn, pid, "stress") == 54)
        check("drift: quiet strides stay quiet",
              interrupts[0] is None and interrupts[1] is None and interrupts[2] is None)
        check("drift: completion fires on the closing stride",
              (interrupts[3] or {}).get("kind") == "complete")

        # ---- 4. END (order: close this one before the carry case) ------------
        end = pe.post_pastime_end(pe.PastimeEndRequest(interrupted=False))
        check("end: a vignette rides back", bool(end.get("vignette")))
        check("end: the blob is cleared", pe.active(conn) is None)
        check("end: the hours were journalled",
              bool(rows(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                        {"id": f"mem_j_{pid}_{blob['id']}"})))
        end2 = pe.post_pastime_end(pe.PastimeEndRequest(interrupted=False))
        check("end: a second end is a benign no-op", end2.get("idle") is True)

        # ---- 2b. FRACTIONAL CARRY --------------------------------------------
        pe.post_pastime_begin(pe.PastimeBeginRequest(
            activity="read the chronicle by the window", minutes=60))
        set_stat(conn, pid, "stress", 50)
        tick_engine.post_tick(tick_engine.TickRequest(minutes=30))
        after_half = stat(conn, pid, "stress")
        tick_engine.post_tick(tick_engine.TickRequest(minutes=30))
        check("carry: half an hour banks, the hour lands",
              after_half == 50 and stat(conn, pid, "stress") == 49)
        pe.post_pastime_end(pe.PastimeEndRequest(interrupted=False))

        # ---- 3. CONFRONTED ----------------------------------------------------
        pe.post_pastime_begin(pe.PastimeBeginRequest(
            activity="train at arms in the yard", minutes=240))
        # A parley is its MEMBERS, not the mode flag: since 1cd65cb an empty
        # parley reads as solo, so a save made mid-conversation cannot break
        # every night's sleep as "confronted". The probe set only the flag and
        # the engine rightly shrugged — so someone has to be in it.
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
        active_parley_members.add("probe_interlocutor")
        try:
            out = tick_engine.post_tick(tick_engine.TickRequest(minutes=60))
        finally:
            active_parley_members.discard("probe_interlocutor")
        check("interrupt: a parley breaks the span",
              (out.get("pastime_interrupt") or {}).get("kind") == "confronted")
        conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
        pe.post_pastime_end(pe.PastimeEndRequest(interrupted=True))

        # ---- 5. DEEDS x PASTIMES: RETIRED (see the docstring) ------------------
        # Two checks stood here - "a deed breaks the occupied wait" and "a long
        # deed arms the handoff pastime" - both driven by deed_engine.resolve_deed,
        # the lord's free-text solo deed box (removed 2026-10-06, user decision).

    finally:
        try:
            conn.close()
            db.close()
        except Exception:
            pass

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for name in FAILED:
            print("  FAILED: " + name)
        sys.exit(1)


if __name__ == "__main__":
    main()
