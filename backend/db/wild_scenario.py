"""Headless HTTP wild scenario (Living Places epic 2, Open Country phase 1): the bubble and the way out.

At a wilderness place nothing ticked: the schedule pass returned at `_player_settlement`, the idle pulse
returned for anything but a fort, so no feet-lane stepped and a companion's follow tail never moved; and
walking out through /api/player/travel moved the lord alone. This boots REAL uvicorn on a world copy
(scenario_harness), stands the lord in a wilderness point's scene with a companion at his heels and a
soul in conversation with him who is NOT following, spends his time and pulses, walks him to the
landmark by /api/player/travel, and asserts:

  * the lord's scene answers `parent` = its POINT (the way out) over HTTP;
  * the tail is armed (/api/follow/request, the mechanical answer: no LLM) and holds across clock
    minutes and bare PULSES in the scene (the tick and the pulse both reach the wild bubble: no error
    in the log, the pulse answers the town's no-op shape with `needs`);
  * in a TWO-ROOM landmark a PULSE (which buys no time) crosses the tail from the room the lord left to
    the room he is in -- the feet lanes step on the pulse;
  * walking out by /api/player/travel carries the companion to the lord's new room (the move hook's
    carry: the answer says so before any pulse could have caught him up), and a parley member who is not
    following STAYS where she stood and drops from the talk, with a line that says so;
  * nobody who followed is left at the point; and the walk back carries him again.

No LLM is needed (no_llm=True): nothing here speaks (a forced parley's justification check falls back).

STAGING (before boot, on the copy only). The test world's landmarks stand far from their points, a walk
of hours; a synthetic Forest point and a Hunter's Cabin (two rooms, the old cascade or the planner) half
a map unit from it are raised under a real county, so the walk between them is a short one. A companion
the lord has met is warmed (opinion and trust 100) so the mechanical answer to "walk with me" is yes.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\wild_scenario.py [backend_dir] [work_dir] [port]
"""
import json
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

POINT = "loc_wbscn_point"
THICKET = "loc_wbscn_thicket"
CABIN = "loc_wbscn_cabin"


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


def stage(work_dir):
    """Raise the point and the cabin, pick the souls, warm the companion, set the clock. Returns a dict."""
    os.environ["SOVEREIGN_WORLD_DIR"] = work_dir   # layouts land in the copy
    from db import probe_harness as ph
    from db.generate_on_demand import _insert_nodes_edges, ensure_structure_interior
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    try:
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        county, cx, cy = rows("MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode) WHERE c.type = 'County' "
                              "AND p.type = 'Plains' RETURN c.id, p.x, p.y ORDER BY c.id, p.id")[0]
        # THE LOOK SPIKE (S1): a built landmark near its point IS that point's place (the point resolves to the
        # cabin's open ground), so the cabin stands under a point of its OWN, beside the wood: the walk between
        # two wild places is still a short one
        nodes = [
            {"id": POINT, "name": "Scenario Wood", "type": "Forest", "x": float(cx) + 0.2, "y": float(cy) + 0.2,
             "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0, "height": 30.0, "z_level": 0,
             "blob": None},
            {"id": THICKET, "name": "Scenario Thicket", "type": "Forest", "x": float(cx) + 0.55,
             "y": float(cy) + 0.5, "elevation": 1.0, "local_x": 50.0, "local_y": 50.0, "width": 30.0,
             "height": 30.0, "z_level": 0, "blob": None},
            {"id": CABIN, "name": "Scenario Hunter's Cabin", "type": "Structure", "x": float(cx) + 0.5,
             "y": float(cy) + 0.5, "elevation": 1.0, "local_x": 48.0, "local_y": 52.0, "width": 10.0,
             "height": 10.0, "z_level": 0,
             "blob": {"kind": "Hunter's Cabin", "charter_subcategory": "Hunter's Cabin"}}]
        edges = [{"type": "CONTAINS", "from": county, "to": POINT}, {"type": "CONTAINS", "from": county, "to": THICKET},
                 {"type": "CONTAINS", "from": THICKET, "to": CABIN}]
        _insert_nodes_edges(conn, nodes, edges)
        ensure_structure_interior(conn, CABIN)
        from db import open_country as oc
        oc.ensure_landmark_host(conn, CABIN)     # its open ground before the door: its entrance
        cabin_rooms = [r[0] for r in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                                          "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": CABIN})]
        assert len(cabin_rooms) >= 2, f"the cabin has {len(cabin_rooms)} rooms"
        import move_engine
        from db import sneak_state
        move_engine.configure(conn, lambda: {})     # a bare world copy: the engine reads the handle it was given
        front = move_engine.entrance_room_of(CABIN)
        back = next((r for r in sorted(sneak_state._adjacent_rooms(conn, front)) if r in cabin_rooms), None)
        assert front and back, f"the cabin's entrance {front} has no room one door away"
        journeys = rows("MATCH (g:GameState) RETURN g.journeys")[0][0] or ""
        cands = [r for r in rows(
            "MATCH (a:Character)-[:HAS_MET]-(p:Character {id: $p}) WHERE coalesce(a.is_placeholder, false) = false "
            "AND coalesce(a.is_dead, false) = false AND NOT 'Player' IN a.roles "
            "RETURN DISTINCT a.id, a.name ORDER BY a.id", {"p": pid}) if r[0] not in journeys]
        warm = []
        for cid, name in cands:
            o = rows("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(p:Character {id: $p}) RETURN r.score",
                     {"a": cid, "p": pid})
            t = rows("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(p:Character {id: $p}) RETURN r.score",
                     {"a": cid, "p": pid})
            if o and t:
                warm.append((cid, name))
        assert len(warm) >= 2, "no two met souls with opinion and trust edges toward the lord"
        (comp, comp_name), (talker, talker_name) = warm[0], warm[1]
        for cid in (comp, talker):
            conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) SET r.score = 100",
                         {"a": cid, "b": pid})
            conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = 100",
                         {"a": cid, "b": pid})
        conn.execute("MATCH (g:GameState) SET g.current_time = 600")   # ten o'clock: a day, no night bars
        return {"pid": pid, "comp": comp, "comp_name": comp_name, "talker": talker, "talker_name": talker_name,
                "cabin_rooms": cabin_rooms, "front": front, "back": back, "county": county}
    finally:
        ph.close_world(db, conn)


def where(server, cid):
    return (server.get(f"/api/dev/where/{cid}") or {}).get("room")


def main():
    backend_dir = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) \
        else _BACKEND
    work_dir = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else \
        os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="wild_scn_"),
                     "wild_scenario_world")
    port = int(sys.argv[3]) if len(sys.argv) > 3 else None
    src = _source_db(backend_dir)
    print(f"[scenario] source world db: {src}\n[scenario] copy: {work_dir}", flush=True)
    sh.copy_world(src, work_dir)
    st = stage(work_dir)
    pid, comp, talker = st["pid"], st["comp"], st["talker"]
    print(f"[scenario] companion {st['comp_name']} ({comp[:8]}), talker {st['talker_name']} ({talker[:8]}), "
          f"cabin rooms {len(st['cabin_rooms'])}", flush=True)

    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=240.0)
        check("the realm answers on a world copy", True)
        server.room()

        # ---- stand the lord in the point's scene, with two souls beside him ----------------
        t = server.get(f"/api/dev/teleport/{POINT}")
        scene_room = (t or {}).get("room")
        check("the lord stands in the scene of the wilderness point (place_player resolves a biome node)",
              bool(scene_room) and scene_room.startswith(POINT) and where(server, pid) == scene_room, f"{t}")
        b = server.get(f"/api/world/building/{POINT}")
        par = (b or {}).get("parent") or {}
        check("the scene's payload names the way out: `parent` is the POINT, typed, with its County",
              par.get("id") == POINT and par.get("type") == "Forest" and (par.get("county") or {}).get("id")
              == st["county"], f"{par}")
        cab = server.get(f"/api/world/building/{CABIN}") or {}
        check("...and the cabin's names its own point (the thicket it hosts), and it serves its land (terrain, "
              "wild_layout with the cabin's exterior)",
              (cab.get("parent") or {}).get("id") == THICKET
              and (cab.get("terrain") or {}).get("url") == f"/api/world/terrain/wild/{CABIN}/heightmap"
              and ((cab.get("wild_layout") or {}).get("landmark") or {}).get("kind") == "Hunter's Cabin",
              f"{cab.get('parent')} {cab.get('terrain')}")
        server.get(f"/api/dev/teleport/{POINT}")
        server.get(f"/api/dev/bring/{comp}")
        server.get(f"/api/dev/bring/{talker}")
        check("both souls stand in the scene with him",
              where(server, comp) == scene_room and where(server, talker) == scene_room)
        fr = server.post(f"/api/follow/request/{comp}", {}, timeout=60.0)
        check("the companion agrees to walk with him (the mechanical answer: warm regard)",
              bool((fr or {}).get("accepted")), f"{fr}")
        pr = server.post("/api/parley/initiate", {"npc_id": talker, "type": "forced", "opener": "A word."},
                         timeout=90.0)
        check("a soul who is NOT following is in conversation with him (a forced parley, the justification "
              "check falling back)", bool((pr or {}).get("accepted")), f"{pr}")

        def room_npcs():
            return {n.get("id"): n for n in (server.room() or {}).get("npcs") or []}

        npcs = room_npcs()
        check("/api/room: the companion is marked following_you, the talker is not",
              (npcs.get(comp) or {}).get("following_you") is True
              and (npcs.get(talker) or {}).get("following_you") is not True,
              f"{[(k[:8], v.get('following_you')) for k, v in npcs.items()]}")

        # ---- the scene: the clock and the pulse breathe, and the tail holds -------------------
        server.tick(2, skip_idle=True)
        p = server.pulse(3)
        npcs = room_npcs()
        check("the tail holds across a clock pass and three pulses in the scene (still at his heels)",
              (npcs.get(comp) or {}).get("following_you") is True and where(server, comp) == scene_room,
              f"{where(server, comp)}")
        check("the pulse in a wild place answers the town's no-op shape with `needs` (no pump, no roster)",
              (p or {}).get("idle") is False and "needs" in (p or {}) and (p or {}).get("throttled") is False,
              f"{sorted(p or {})}")

        # ---- walk to the cabin: the way OUT carries the company ---------------------------------
        out = server.post("/api/player/travel", {"target_id": CABIN}, timeout=90.0)
        cabin_front = where(server, pid)
        check("/api/player/travel walks him to the cabin (he stands in its entrance room)",
              cabin_front == st["front"] and (out or {}).get("journey") is None, f"{cabin_front} {out}")
        check("the companion came WITH him: carried in the same request (no pulse has run since)",
              where(server, comp) == cabin_front, f"{where(server, comp)} vs {cabin_front}")
        check("the soul who was not following STAYED in the scene, and the answer says she stays behind",
              where(server, talker) == scene_room
              and any("stays behind" in str(e) for e in (out or {}).get("events") or []),
              f"{where(server, talker)} {(out or {}).get('events')}")
        check("nobody who followed is left at the point (the only one still in the scene is the talker)",
              where(server, comp) != scene_room and where(server, talker) == scene_room)
        npcs = room_npcs()
        check("the companion still follows him in the cabin (the carry kept the tail)",
              (npcs.get(comp) or {}).get("following_you") is True)

        # ---- the lanes step on the PULSE: the lord crosses the cabin by the dev door (no carry) ----
        back = st["back"]          # one door from the entrance, where the tail stands
        server.get(f"/api/dev/teleport/{back}")
        check("the lord stands in the cabin's other room; his companion is left in the first",
              where(server, pid) == back and where(server, comp) == cabin_front,
              f"{where(server, pid)} {where(server, comp)}")
        crossed = False
        p = None
        for _i in range(4):
            # the server throttles the pulse to one pump per 5.0 s (PULSE_MIN_GAP_S): a pulse inside that
            # window is a no-op, so wait it out before each one
            time.sleep(5.3)
            p = server.pulse(1)
            if where(server, comp) == back:
                crossed = True
                break
        check("a bare PULSE (it buys no time) crosses the tail to the lord's room: the wild bubble steps the feet",
              crossed, f"{where(server, comp)} vs {back}")
        check("...and reports `refresh` the pulse it did (the client re-reads the room)",
              crossed and (p or {}).get("refresh") is True, f"{p}")

        # ---- and back out to the point --------------------------------------------------------------
        back_out = server.post("/api/player/travel", {"target_id": POINT}, timeout=90.0)
        now_room = where(server, pid)
        check("the walk back to the point stands him in its scene", now_room == scene_room, f"{now_room} {back_out}")
        check("the companion came with him again", where(server, comp) == scene_room,
              f"{where(server, comp)} vs {scene_room}")

        log = server.log_text()
        bad = [ln for ln in log.splitlines()
               if any(k in ln for k in ("[tick] wild", "[pulse] skipped", "[pulse] bubble movement",
                                        "[travel] party carry skipped", "[world] no way out named"))]
        check("the server log shows none of the bubble's failure prints", not bad, "\n".join(bad[:6]))
        if FAILED:
            print(f"[DIAGNOSIS] log tail:\n{server._log_tail(80)}", flush=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
