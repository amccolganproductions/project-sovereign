"""Headless HTTP scenario: the body authority drift detector (P4).

The client's idle pulse is gated off under navigator.webdriver, so the drift
check (POST /api/idle/pulse `bodies`, db/pose_drift) is driven here over HTTP
instead. Each step reads /api/room, builds the CLIENT'S snapshot from the
server's own answer (a client that drew exactly what it was told), and posts
it on a pulse: any `[pose_drift]` line then means the server contradicts
itself between two reads - the /api/room that drew the room and the quiet
pulse after it. Steps: a follower crossing two rooms; an NPC in the room as
the lord leaves and returns; the lord seated, then an embrace begun from the
chair and let go; an intimate hold faded; a bar-all, then a room change.

Model-less (SOVEREIGN_NO_LLM=1: the follow ask answers mechanically), probe
levers on (SOVEREIGN_PROBE=1: /api/dev/hold). A scenario, not a probe: it is
not in any run_probes tier (weekly by hand, never core).

Usage:
    <main>\\backend\\.venv\\Scripts\\python.exe backend\\db\\body_authority_scenario.py
"""
import os
import re
import shutil
import sys
import tempfile
import time

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED, FAILED, UNCHECKED, TAMPERED = [], [], [], []
STEPS = 11   # quiet_check calls in main()
_SEAT = re.compile(r"chair|stool|bench|settle", re.I)
_FAM = ("seat", "rest", "kneel")


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""), flush=True)


def _snap(pose):
    pose = pose or {}
    kind = pose.get("kind") or "stand"
    return [None if pose.get("on") else (pose.get("station_id") or None),
            kind if kind in _FAM else "stand", False]


def quiet_check(server, label, tries=8, tamper=False):
    """Draw the room as the client would, then pulse until one moved nothing
    (only such a pulse is checked) - re-reading the room after any that did.
    `tamper`: the lord's body is reported kneeling - the detector must cry."""
    for _ in range(tries):
        r = server.room() or {}
        bodies = {n["id"]: _snap(n.get("pose")) for n in r.get("npcs", [])}
        bodies[r["player"]["id"]] = _snap(r["player"].get("pose"))
        if tamper:
            bodies[r["player"]["id"]][1] = "kneel"
        time.sleep(1.6)                       # past PULSE_MIN_GAP_S
        p = server.post("/api/idle/pulse", {"bodies": bodies}) or {}
        got = p.get("pose_drift")
        if got is not None and tamper:
            TAMPERED.extend(got["drift"])
            check(f"{label}: a body drawn wrong IS reported", len(got["drift"]) == 1,
                  str(got["drift"]))
            return r
        if got is not None:
            check(f"{label}: no drift ({got['checked']} bodies)",
                  not got["drift"] and got["checked"] > 0, str(got["drift"]))
            return r
    # A busy room (a hall the household crosses every minute) may move
    # something on every pulse: the detector rightly stays out. Noted, not
    # failed - the run as a whole must still check most steps (main()).
    UNCHECKED.append(label)
    print(f"WARN {label}: no quiet pulse in {tries} (last refresh="
          f"{p.get('refresh')} scene={bool(p.get('scene_talk'))})", flush=True)
    return r


def _try(fn, *a):
    try:
        return fn(*a)
    except Exception as exc:
        return {"error": str(exc)}


def _src_db():
    """The probe testbed (main/backend/db/probe_testbed.json), as the runner
    picks it, unless SOVEREIGN_PROBE_SRC_DB / SOVEREIGN_WORLD_DIR say. Copied
    before anything opens it."""
    if os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.environ.get("SOVEREIGN_WORLD_DIR"):
        return ph.resolve_src_db(_BACKEND)
    import json
    main_root = sh.find_main_checkout(_BACKEND)
    with open(os.path.join(main_root, "backend", "db", "probe_testbed.json"),
              encoding="utf-8") as fh:
        wid = json.load(fh)["world_id"]
    return os.path.join(main_root, "backend", "worlds", wid, "world.kuzu")


def main():
    src_db = _src_db()
    # Under the probe runner's work dir when it gives one (its sweep cleans
    # it), and removed however the run ends (the scratch law).
    _wd = os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
    work = tempfile.mkdtemp(prefix="body_authority_scenario_",
                            dir=_wd if _wd and os.path.isdir(_wd) else None)
    try:
        _run(src_db, work)
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(work, ignore_errors=True)   # the world copy
    sys.exit(1 if FAILED else 0)


def _run(src_db, work):
    sh.copy_world(src_db, work)
    db, conn = ph.open_world(os.path.join(work, "world.kuzu"))
    try:
        pid, fort = ph.world_ids(conn)
        chain = ph.fort_room_chain(conn, fort, want=3)
        home = hop = None
        for i, room in enumerate(chain):
            seats = ph.rows(conn, "MATCH (r:LocationNode {id: $r})-[:CONTAINS]->"
                            "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                            "RETURN a.id, a.name ORDER BY a.id", {"r": room})
            seat = next((a for a, n in seats if _SEAT.search(n or "")), None)
            if seat:
                home, hop = room, chain[i + 1] if i + 1 < len(chain) else chain[i - 1]
                break
        souls = ph.rows(conn, """
            MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure' AND NOT 'Player' IN c.roles
              AND coalesce(c.is_dead, false) = false
              AND coalesce(c.is_placeholder, false) = false
            RETURN c.id ORDER BY c.id LIMIT 12""", {"f": fort})
    finally:
        ph.close_world(db, conn)
    souls = [s[0] for s in souls]
    assert home and len(souls) >= 2, f"no seated room or souls: {chain} {souls}"
    stage = [("MATCH (g:GameState) SET g.current_time = 600", {})]
    for c in souls:   # warm regard: the follow ask answers yes, mechanically
        for rel in ("OPINION_OF", "TRUST_OF"):
            stage.append((f"MATCH (a:Character {{id: $a}})-[r:{rel}]->"
                          "(b:Character {id: $b}) SET r.score = 100", {"a": c, "b": pid}))
    sh.stage_cypher(work, stage)
    t0 = time.monotonic()
    with sh.ScenarioServer(_BACKEND, work, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        server.get(f"/api/dev/teleport/{home}")
        # Two grown souls the room lists (a babe is not in `npcs`).
        picked = []
        for c in souls:
            server.get(f"/api/dev/bring/{c}")
            if any(n["id"] == c for n in (server.room() or {}).get("npcs", [])):
                picked.append(c)
            if len(picked) == 2:
                break
        assert len(picked) == 2, f"no two grown souls to stage: {souls}"
        A, B = picked
        quiet_check(server, "start")
        quiet_check(server, "the detector can fail", tamper=True)
        server.get(f"/api/dev/bring/{A}")      # the pump may have walked her
        print("[stage] A:", server.get(f"/api/dev/where/{A}"), flush=True)

        # 1. a follower crossing two rooms
        f = _try(server.post, f"/api/follow/request/{A}", None)
        check("follow: accepted", bool(f.get("accepted")), str(f))
        for room in (hop, home):
            _try(server.post, "/api/room/travel", {"room_id": room})
            came = False
            for _ in range(5):                 # her tail steps on the pulse
                time.sleep(1.6)
                server.post("/api/idle/pulse", {})
                came = any(n["id"] == A for n in (server.room() or {}).get("npcs", []))
                if came:
                    break
            check(f"follow: she came into {room}", came)
            quiet_check(server, f"follow: into {room}")
        _try(server.post, f"/api/follow/release/{A}", None)

        # 2. an NPC in the room as the lord leaves and returns
        _try(server.post, "/api/room/travel", {"room_id": hop})
        quiet_check(server, "left the room")
        _try(server.post, "/api/room/travel", {"room_id": home})
        quiet_check(server, "returned")
        server.get(f"/api/dev/bring/{B}")

        # 3. the lord sits, then an embrace from the chair, then let go
        s = _try(server.post, "/api/act", {"act": "sit", "target_id": seat})
        quiet_check(server, "lord seated")
        server.get(f"/api/dev/bring/{B}")      # her hour may have walked her
        h = _try(server.get, f"/api/dev/hold/embrace/{B}")
        check("embrace: begun from the chair", bool(h.get("ok")), f"{s} {h}")
        quiet_check(server, "embrace held")
        _try(server.get, "/api/dev/hold/release/x")
        quiet_check(server, "embrace let go")

        # 4. an intimate hold, faded
        server.get(f"/api/dev/bring/{B}")
        h = _try(server.get, f"/api/dev/hold/embrace/{B}?nature=intimate")
        fd = _try(server.post, "/api/parley/fade_now", None)
        check("fade: ran", bool(h.get("ok")) and "error" not in fd, f"{h} {fd}")
        quiet_check(server, "after the fade")

        # 5. a bar-all, then a room change
        b = _try(server.post, "/api/act", {"act": "bolt_door", "door_to": hop})
        check("bar-all: barred", "error" not in b and b.get("ok", True) is not False, str(b))
        quiet_check(server, "barred in")
        _try(server.post, "/api/act", {"act": "unbolt_door", "door_to": hop})
        _try(server.post, "/api/room/travel", {"room_id": hop})
        quiet_check(server, "out of the barred room")

        check("most steps met a quiet pulse (the detector really ran)",
              STEPS - len(UNCHECKED) >= 7, f"unchecked: {UNCHECKED}")
        log = server.log_text()
        lines = [ln for ln in log.splitlines() if "[pose_drift]" in ln
                 and "skipped" not in ln and ln.strip() not in TAMPERED]
        check("the tampered body's line was printed",
              bool(TAMPERED) and TAMPERED[0] in log, str(TAMPERED))
        check("no [pose_drift] line in the server log", not lines, "\n".join(lines[:8]))
        skipped = [ln for ln in log.splitlines() if "[pose_drift]" in ln and "skipped" in ln]
        check("the detector never failed", not skipped, "\n".join(skipped[:4]))
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed "
          f"({time.monotonic() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
