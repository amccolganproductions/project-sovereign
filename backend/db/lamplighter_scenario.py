"""Headless HTTP scenario — the lamplighting beat reaches /api/tick.

db/lamplighter_probe.py proves the lamplighter's own logic by calling it
directly. This proves the WIRING: that tick_engine's per-minute schedule pass
calls it with the lord's live position, and that its line rides out in the
`events` of the /api/tick response — the list the client pushes onto the
event log (UIOverlay: `for (const e of t.events.slice(0, 6)) pushEvent(e)`).

The stage: a world copy, the clock set to a midwinter afternoon a few
minutes before civil dusk, no hand on any light in the chosen room. After
boot the lord is teleported into a room of his own keep whose lights the
household keeps (a hall, a common room or a chamber, with a window, with a
lightable fitting), and the lord's time is spent one minute at a time across
dusk. Exactly one tick must carry the dusk line, and it must be the tick
that lands ON dusk.

No LLM is needed: the beat is mechanical, and every tick is `skip_idle`.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\lamplighter_scenario.py
        [world.kuzu or world dir] [work_dir] [port]
Defaults: the probe testbed world (backend/db/probe_testbed.json in the main
checkout), a work dir under SOVEREIGN_PROBE_WORK_DIR or beside this file, and
port 8026 (never 8000).
"""
import datetime
import json
import os
import re
import shutil
import sys
from typing import List

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import world_clock  # noqa: E402
from db import lamplighter as ll  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []

DAY = datetime.date(1066, 12, 21)
LEAD_MIN = 4          # start this many minutes before dusk
PAST_MIN = 3          # and tick this far past it


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _default_src():
    main_root = sh.find_main_checkout(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return env
    tb = os.path.join(main_root, "backend", "db", "probe_testbed.json")
    try:
        with open(tb, "r", encoding="utf-8") as f:
            wid = json.load(f).get("world_id")
        cand = os.path.join(main_root, "backend", "worlds", wid, "world.kuzu")
        if os.path.exists(cand):
            return cand
    except Exception:
        pass
    return ph.resolve_src_db(_BACKEND)


_CLS_ORDER = {"hall": 0, "common": 1, "chamber": 2}


def pick_room(conn, pid):
    """A room of the lord's own keep whose lights the household keeps:
    (room_id, name, cls, [lightable names], [fitting ids])."""
    here = ph.rows(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id", {"p": pid})
    fort = None
    if here:
        f = ph.rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)"
                          "-[:CONTAINS]->(r:LocationNode {id: $r}) "
                          "WHERE f.type = 'Fortification' RETURN f.id "
                          "ORDER BY f.id LIMIT 1", {"r": here[0][0]})
        fort = f[0][0] if f else None
    if fort is None:
        f = ph.rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)"
                          "-[:CONTAINS]->(r:LocationNode) "
                          "WHERE f.type = 'Fortification' AND r.type = 'Room' "
                          "RETURN f.id ORDER BY f.id LIMIT 1")
        fort = f[0][0] if f else None
    assert fort, "no keep with rooms in this world"
    best = None
    for rid, rname, blob, z in ph.rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                  "(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob, r.z_level "
                  "ORDER BY r.id", {"f": fort}):
        meta = ls._meta_from(blob, z, rname)
        cls = ls.schedule_class(meta[0], meta[1], meta[3], bedroom=meta[4])
        aperture, outdoor = ls.room_aperture(meta[0], meta[1], meta[2])
        if cls not in _CLS_ORDER or outdoor or aperture < 0.5:
            continue
        lights = [x for x in ls.room_lights(conn, rid, outdoor=False)
                  if ls.is_lightable(x[1])]
        if not lights:
            continue
        key = (_CLS_ORDER[cls], rid)
        if best is None or key < best[0]:
            best = (key, rid, rname, cls, [x[1] for x in lights],
                    [x[0] for x in lights])
    assert best, "no hall, common room or chamber with a light in the keep"
    return best[1:]


def main() -> None:
    src = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else _default_src()
    if os.path.isdir(src):
        src = os.path.join(src, "world.kuzu")
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.dirname(
        os.path.abspath(__file__))
    work_dir = (os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2]
                else os.path.join(base, "lamplighter_scenario_tmp"))
    port = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3] else 8026
    print(f"[scenario] source world: {src}\n[scenario] work dir: {work_dir}\n"
          f"[scenario] port: {port}", flush=True)
    sh.copy_world(src, work_dir)

    dusk = world_clock.sun_times(DAY)["civil_dusk"]
    start = dusk - LEAD_MIN

    # --- Stage on the copy, before boot (Kuzu is single-writer) ------------
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        from db import schema
        schema.ensure_migrations(conn)
        pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                            "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
        room, rname, cls, names, fids = pick_room(conn, pid)
        print(f"[stage] {rname} ({room}), class {cls}, lights {names}",
              flush=True)
        for aid in fids:
            raw = ph.rows(conn, "MATCH (a:LocationNode {id: $id}) RETURN a.blob",
                          {"id": aid})[0][0]
            b = ls._blob(raw)
            for k in ("lit", "lit_at", "by", "relit_at"):
                b.pop(k, None)
            conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                         {"id": aid, "b": json.dumps(b)})
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = $t", {"d": DAY, "t": int(start)})
        for stmt in ("MATCH (g:GameState) SET g.pastime_state = ''",
                     "MATCH (g:GameState) SET g.sneaks = ''"):
            try:
                conn.execute(stmt)
            except Exception:
                pass
    finally:
        ph.close_world(db, conn)

    things = ll.plural_for(names)
    beat_rx = re.compile(
        r"^(?:.+ goes round lighting the %s\.|Someone comes through and "
        r"lights the %s\.)$" % (re.escape(things), re.escape(things)))
    dusk_s = f"{dusk // 60:02d}:{dusk % 60:02d}"

    with sh.ScenarioServer(_BACKEND, work_dir, port=port, probe=True,
                           no_llm=True) as server:
        check("the realm answers on a world copy", True)
        server.room()
        tp = server.get(f"/api/dev/teleport/{room}")
        check("the lord stands in the chosen room",
              bool(tp.get("ok")) and tp.get("room") == room, f"got {tp}")

        hits, seen_times, all_events = [], [], []
        for _ in range(LEAD_MIN + PAST_MIN):
            t = server.tick(1, skip_idle=True)
            seen_times.append(t.get("time"))
            evs = list(t.get("events") or [])
            all_events.extend((t.get("time"), e) for e in evs)
            for e in evs:
                if beat_rx.match(e or ""):
                    hits.append((t.get("time"), e))
        print(f"[scenario] ticks landed at {seen_times}", flush=True)
        for when, e in all_events:
            print(f"[events] {when}: {e}", flush=True)
        check("the clock crossed dusk a minute at a time",
              seen_times[:1] == [f"{(start + 1) // 60:02d}:{(start + 1) % 60:02d}"]
              and dusk_s in seen_times, f"times={seen_times}")
        check("exactly one dusk beat rode out in the tick events",
              len(hits) == 1, f"hits={hits}")
        check("...on the tick that landed on dusk",
              bool(hits) and hits[0][0] == dusk_s, f"hits={hits}")
        log = server.log_text()
        check("the server logged the beat for this room",
              f"[lamplighter] {room}:" in log)
        if FAILED:
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(60)}", flush=True)

    if not (len(sys.argv) > 2 and sys.argv[2]):
        shutil.rmtree(work_dir, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
