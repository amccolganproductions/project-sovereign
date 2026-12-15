"""Headless HTTP inn scenario (Living Inn C3 + E): a county inn breathes.

Before the venue bubble nothing ticked at a county Traveler's Inn: the pulse
returned unless the bubble was a Fortification, and the schedule pass returned
at _player_settlement because an inn's rooms sit under no Settlement, Village
or Fortification. This boots REAL uvicorn on a world copy (scenario_harness),
stands the lord in an inn's taproom at evening, drives the clock (/api/tick —
the pulse buys no time) and the pulse, and asserts:

  * tonight's patrons appear in the taproom on their keyed minutes and STAY
    across ticks and pulses (no flicker), listed by /api/room;
  * they are gone once their evening is over;
  * on a performer night /api/room carries {cid, instrument} for the player
    in the room, inside the set, and no performer outside it;
  * the castle bubble behaves as before: the pulse still pumps there
    (idle: true) while the inn's pulse stays the town's no-op (idle: false).

No LLM is needed (no_llm=True): nothing here speaks.

THE BUILD HALF (db/inn_catchment, `catchment_section`, run after the above on
its OWN world copy and two boots): walking into a county inn through
/api/world/poi builds the village within an evening's walk ONCE, on a
background thread, while the request returns at once and the server keeps
answering; no Town is built; a second entry builds nothing; and on an evening
chosen with venue_life after the build, the village's people sit in the inn's
taproom through their keyed spans (the King's Road draw, since a built village
keeps a tavern of its own).

STAGING (before boot, on the copy only). An inn's patrons live in the
settlements within an evening's walk that keep no tavern of their own, and in
a world that has materialised nothing near an inn that is a handful of souls
or none — an inn in empty country is quiet, honestly. So the copy is staged:
the inn is raised through the existing ensure path
(generate_on_demand.ensure_poi_structures), and ~150 thin adults of the
biggest materialised town are re-anchored on the nearest tavernless
settlement (as tow_scenario stages opinions). The evening is chosen with
venue_life itself so it has patrons and a performer.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\inn_scenario.py [backend_dir] [work_dir] [port]
"""
import datetime
import json
import math
import os
import sys
import tempfile
import time
from typing import List

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def _source_db(backend_dir):
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env:
        return env
    main = sh.find_main_checkout(os.path.join(backend_dir, "db"))
    with open(os.path.join(main, "backend", "db", "probe_testbed.json"), encoding="utf-8") as f:
        wid = json.load(f)["world_id"]
    return os.path.join(main, "backend", "worlds", wid, "world.kuzu")


def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def stage(work_dir):
    """Raise the inn, stage its catchment, pick the evening. Returns a dict."""
    os.environ["SOVEREIGN_WORLD_DIR"] = work_dir   # layouts land in the copy
    from db import probe_harness as ph
    from db import venue_life as vl
    from db.generate_on_demand import ensure_poi_structures
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        pid = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        vl.reset_caches()
        wv = vl.world_venues(conn)
        pts = {sid: (x, y) for sid, x, y in vl._settlement_points(conn)}
        towns = sorted(((_rows(conn, """
            MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' RETURN count(c)""", {"s": sid})[0][0], sid)
            for sid in wv["by_settlement"]), reverse=True)
        assert towns, "no materialised town with a tavern in this world"
        town = towns[0][1]
        town_venues = sorted(v["sid"] for v in wv["by_settlement"][town])
        inn_poi, near = None, None
        for poi, _n, px, py in _rows(conn, "MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                                           "RETURN p.id, p.name, p.x, p.y ORDER BY p.id"):
            cands = sorted((math.hypot(x - px, y - py), s) for s, (x, y) in pts.items())
            cands = [(d, s) for d, s in cands if d <= vl.WALK_BOUND_UNITS
                     and s not in wv["by_settlement"]]
            if cands:
                inn_poi, near = poi, cands[0][1]
                break
        assert inn_poi, "no county inn with a tavernless settlement within an evening's walk"
        structs = ensure_poi_structures(conn, inn_poi)
        vl.reset_caches()
        wv = vl.world_venues(conn)
        inn = next(s["id"] for s in structs if s["id"] in wv["by_sid"])
        movers = [r[0] for r in _rows(conn, """
            MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND coalesce(c.is_placeholder, false) = true
                  AND NOT b.id IN $v
            RETURN c.id ORDER BY c.id""", {"s": town, "v": town_venues})][:150]
        for c in movers:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": c})
            conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                         "CREATE (c)-[:LOCATED_IN]->(s)", {"c": c, "s": near})
        vl.reset_caches()
        today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0] \
            or datetime.date(1066, 3, 1)
        day, tn = None, None
        for k in range(1, 120):
            d = today + datetime.timedelta(days=k)
            t = vl.tonight_for_venue(conn, inn, d)
            if len(t["patrons"]) >= 2 and t["performer"]:
                day, tn = d, t
                break
        assert day, "no evening in 120 days with two patrons and a performer"
        fort_room = None
        from db.post_engine import place_of_char
        fort = place_of_char(conn, pid)
        fr = ph.fort_room_chain(conn, fort, want=2) if fort else None
        fort_room = fr[0] if fr else None
        first = min(e["arrive"] for e in tn["patrons"].values())
        start_min = max(16 * 60 + 30, first - 30)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": day, "t": start_min})
        return {"pid": pid, "inn_poi": inn_poi, "inn": inn, "taproom": tn["taproom"],
                "day": day, "patrons": tn["patrons"], "performer": tn["performer"],
                "start_min": start_min, "fort_room": fort_room, "near": near}
    finally:
        ph.close_world(db, conn)


def stage_catchment(work_dir):
    """Pick a county inn with an unbuilt village within an evening's walk (no
    staging of souls: the build under test makes them). Returns a dict."""
    os.environ["SOVEREIGN_WORLD_DIR"] = work_dir
    from db import probe_harness as ph
    from db import inn_catchment as ic
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        for poi, name in _rows(conn, "MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                                     "RETURN p.id, p.name ORDER BY p.id"):
            todo = ic.buildable(conn, poi)
            if todo:
                return {"inn_poi": poi, "inn_name": name, "village": todo[0][0],
                        "village_name": todo[0][1], "all": [t[0] for t in todo],
                        "built_before": _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                                                    "(b:LocationNode) WHERE b.type = 'Structure' "
                                                    "RETURN count(b)", {"s": todo[0][0]})[0][0]}
        return None
    finally:
        ph.close_world(db, conn)


def stage_catchment_evening(work_dir, st):
    """After the build: choose the evening (venue_life itself decides it) on
    which the inn seats people of the built village, and set the clock."""
    os.environ["SOVEREIGN_WORLD_DIR"] = work_dir
    from db import probe_harness as ph
    from db import venue_life as vl
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        vl.reset_caches()
        wv = vl.world_venues(conn)
        inn = None
        for s in _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                             "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"p": st["inn_poi"]}):
            if s[0] in wv["by_sid"]:
                inn = s[0]
                break
        if inn is None:
            return None
        today = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0] \
            or datetime.date(1066, 3, 1)
        best = None     # the busiest evening in 60 days for the village's people
        for k in range(1, 61):
            d = today + datetime.timedelta(days=k)
            t = vl.tonight_for_venue(conn, inn, d)
            mine = {c: e for c, e in t["patrons"].items() if e["settlement"] == st["village"]}
            if mine and (best is None or len(mine) > len(best[2])):
                best = (d, t["taproom"], mine)
        if best is None:
            return None
        d, taproom, mine = best
        first = min(e["arrive"] for e in mine.values())
        start_min = max(16 * 60 + 30, first - 30)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": d, "t": start_min})
        keeps = bool(wv["by_settlement"].get(st["village"]))
        return {"inn": inn, "taproom": taproom, "day": d, "mine": mine,
                "start_min": start_min, "keeps_tavern": keeps,
                "pid": _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                                   "RETURN c.id ORDER BY c.id")[0][0]}
    finally:
        ph.close_world(db, conn)


def catchment_section(backend_dir, base_work, port):
    """THE BUILD HALF, over HTTP (db/inn_catchment): walking into a county inn
    builds the village within an evening's walk once, in the background, off
    the request; that evening the inn has patrons from it; a second entry
    builds nothing. Two boots on one world copy (the build is random — uuid
    souls — so the evening can only be chosen after it)."""
    work = base_work + "_catchment"
    src = _source_db(backend_dir)
    sh.copy_world(src, work)
    st = stage_catchment(work)
    check("catchment substrate: an inn with an unbuilt village within an evening's walk", bool(st))
    if not st:
        return
    print(f"[scenario] catchment: inn {st['inn_name']} ({st['inn_poi']}), village "
          f"{st['village_name']} ({st['village']}), {st['built_before']} structures before", flush=True)

    def built_lines(server):
        return [ln for ln in server.log_text().splitlines() if "[inn_catchment] built" in ln]

    with sh.ScenarioServer(backend_dir, work, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        t0 = time.time()
        r = server.get(f"/api/world/poi/{st['inn_poi']}")
        call_s = time.time() - t0
        check("catchment: the inn answers with its structures, fast (the build is off the request)",
              bool((r or {}).get("structures")) and call_s < 6.0, f"{call_s:.1f}s {r}")
        t_h = time.time()
        h = server.get("/api/health")
        check("catchment: the server answers a poll while the village builds",
              (h or {}).get("status") == "ok" and time.time() - t_h < 5.0)
        deadline = time.time() + 180.0
        while time.time() < deadline and not built_lines(server):
            time.sleep(1.0)
        lines = built_lines(server)
        check("catchment: the background thread built the village once",
              len(lines) == len(st["all"]), f"{lines}")
        for ln in lines:
            print(f"[scenario] {ln}", flush=True)
        r2 = server.get(f"/api/world/poi/{st['inn_poi']}")
        time.sleep(4.0)
        check("catchment: a second entry builds nothing (no new build line)",
              len(built_lines(server)) == len(lines) and bool((r2 or {}).get("structures")),
              f"{built_lines(server)}")
        log = server.log_text()
        check("catchment: no Town was built for it (no 'Generating on-demand layout for Settlement')",
              "on-demand layout for Settlement" not in log)
    ev = stage_catchment_evening(work, st)
    check("catchment: an evening in 60 days on which the inn seats the village's people", bool(ev))
    if not ev:
        return
    mine = ev["mine"]
    print(f"[scenario] catchment evening {ev['day']}: {len(mine)} of the village at the inn "
          f"(village keeps a tavern: {ev['keeps_tavern']})", flush=True)
    clock = [ev["start_min"]]
    with sh.ScenarioServer(backend_dir, work, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        server.room()
        server.get(f"/api/dev/teleport/{ev['taproom']}")
        w = server.get(f"/api/dev/where/{ev['pid']}")
        check("catchment: the lord stands in the inn's taproom", (w or {}).get("room") == ev["taproom"],
              f"{w}")
        seen = {}
        end = max(e["leave"] for e in mine.values()) + 20
        while clock[0] < end:
            server.tick(10)
            clock[0] += 10
            ids = {n.get("id") for n in (server.room() or {}).get("npcs") or []}
            for cid in mine:
                seen.setdefault(cid, []).append((clock[0], cid in ids))
        for cid, e in sorted(mine.items()):
            inside = [here for m, here in seen[cid] if e["arrive"] + 10 <= m < e["leave"]]
            outside = [here for m, here in seen[cid] if m >= e["leave"] + 1 or m < e["arrive"]]
            if inside:
                check(f"catchment: the village's {cid[:8]} is in the taproom through their evening",
                      all(inside), f"{seen[cid]}")
            check(f"catchment: ...and not outside it ({cid[:8]})", not any(outside), f"{seen[cid]}")
        check("catchment: at least one of the village's people was seen at the inn",
              any(here for cid in mine for _m, here in seen[cid]))
        if FAILED:
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(60)}", flush=True)


def main():
    backend_dir = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) \
        else _BACKEND
    work_dir = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else \
        os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="inn_scn_"),
                     "inn_scenario_world")
    port = int(sys.argv[3]) if len(sys.argv) > 3 else None
    src = _source_db(backend_dir)
    print(f"[scenario] source world db: {src}\n[scenario] copy: {work_dir}", flush=True)
    sh.copy_world(src, work_dir)
    st = stage(work_dir)
    pats = st["patrons"]
    perf = st["performer"]
    print(f"[scenario] inn {st['inn']} taproom {st['taproom']} on {st['day']}: "
          f"{len(pats)} patrons, performer {perf}", flush=True)

    clock = [st["start_min"]]

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        check("the realm answers on a world copy", True)
        server.room()
        r = server.get(f"/api/world/poi/{st['inn_poi']}")
        check("the inn is ensured (idempotent) through /api/world/poi",
              any(s.get("id") == st["inn"] for s in (r or {}).get("structures", [])), f"{r}")
        server.get(f"/api/dev/teleport/{st['taproom']}")
        w = server.get(f"/api/dev/where/{st['pid']}")
        check("the lord stands in the inn's taproom", (w or {}).get("room") == st["taproom"], f"{w}")

        def present():
            rm = server.room() or {}
            return {n.get("id") for n in rm.get("npcs") or []}, rm

        def advance(minutes):
            server.tick(minutes)
            clock[0] += minutes

        seen = {}      # cid -> list of (minute, here?)
        perf_seen = []
        end = max(e["leave"] for e in pats.values()) + 20
        while clock[0] < end:
            advance(10)
            ids, rm = present()
            for cid, e in pats.items():
                seen.setdefault(cid, []).append((clock[0], cid in ids))
            if perf:
                perf_seen.append((clock[0], rm.get("performer")))
            if not st.get("pulsed") and any(e["arrive"] + 10 <= clock[0] < e["leave"] - 30
                                            for e in pats.values()):
                # Pulses buy no time: the patrons in the room must still be there.
                before = ids
                p = None
                for _i in range(3):
                    p = server.pulse(1)
                    time.sleep(5.2)
                after, _rm = present()
                stay = {c for c, e in pats.items() if e["arrive"] <= clock[0] < e["leave"]}
                check("patrons in their span stay across three pulses",
                      bool(stay) and stay <= before and stay <= after,
                      f"stay={sorted(stay)} before={sorted(before & set(pats))} "
                      f"after={sorted(after & set(pats))}")
                check("the inn's pulse is the town's no-op (no pump outside a castle)",
                      (p or {}).get("idle") is False, f"{p}")
                st["pulsed"] = True
        for cid, e in sorted(pats.items()):
            inside = [here for m, here in seen[cid] if e["arrive"] <= m < e["leave"]]
            outside = [here for m, here in seen[cid] if m >= e["leave"] + 1 or m < e["arrive"]]
            check(f"patron {cid[:8]} is in the taproom at every look inside "
                  f"{e['arrive'] // 60:02d}:{e['arrive'] % 60:02d}-"
                  f"{e['leave'] // 60:02d}:{e['leave'] % 60:02d}",
                  bool(inside) and all(inside), f"{seen[cid]}")
            check(f"patron {cid[:8]} is not there outside their span",
                  not any(outside), f"{seen[cid]}")
        if perf:
            inset = [p for m, p in perf_seen if perf["start"] <= m < perf["end"]]
            outset = [p for m, p in perf_seen if m >= perf["end"] or m < perf["start"]]
            want = {"cid": perf["cid"], "instrument": perf["instrument"]}
            check("/api/room names the performer and instrument inside the set",
                  bool(inset) and all(p == want for p in inset), f"{perf_seen}")
            check("...and no performer outside it", not any(outset), f"{perf_seen}")

        if st["fort_room"]:
            server.get(f"/api/dev/teleport/{st['fort_room']}")
            server.tick(2)
            time.sleep(5.2)
            p = server.pulse(1)
            rm = server.room() or {}
            check("the castle bubble still pumps on the pulse (idle: true)",
                  (p or {}).get("idle") is True, f"{p}")
            check("the castle room payload still answers, with the performer key",
                  "npcs" in rm and "performer" in rm, f"{list(rm)[:12]}")
        else:
            check("substrate: the lord's fort has rooms", False)

        if FAILED:
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(60)}", flush=True)

    # The build half (db/inn_catchment): its own world copy, its own two boots.
    catchment_section(backend_dir, work_dir, port)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
