"""Room-entry preload probe (the room-entry epic).

/api/room's adjacent_presence rows carry, per same-storey neighbour, a
`preload` list (db/room_preload) the client places at the threshold. This
probe holds it to its laws, on a world copy, in-process:

  1. SHAPE      — every same-storey neighbour with people (open or closed
                  door) carries a preload; another storey carries none.
  2. READ-ONLY  — building a preload never writes the pose book
                  (pose_book.peek; the get() it replaced evicted and saved).
  3. PARITY     — walk into each preloaded neighbour: the room's own roster
                  shows the SAME souls with the same masked name, the same
                  figure-or-none (never a body the HAS_MET rule withholds) and
                  the same station binding the preload promised.
  4. COST       — /api/room with the preload on vs off (SOVEREIGN_NO_PRELOAD,
                  read per request), alternated in one process; the medians
                  are printed for the report (not asserted: machine-bound).

Run: backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe room_preload_probe
"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        print(f"FAIL {label}" + (f" -- {detail}" if detail else ""))


def _payload(resp):
    if isinstance(resp, dict):
        return resp
    body = getattr(resp, "body", None)
    return json.loads(body) if body else {}


def main():
    import main as m
    import move_engine
    import player_api
    import world_api
    from db import pose_book, room_preload

    conn = m.conn
    pid = move_engine.player_id()
    home = player_api._home_fort_of(pid)
    check("substrate: the lord has a home fort", bool(home), str(home))
    if not home:
        return _done()
    fort = home["id"]
    s = world_api.world_settlement(fort)
    blds = (s.get("layout") or {}).get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if b.get("name") == "Keep"), None)
    check("substrate: the fort has a Keep lot", idx is not None)
    if idx is None:
        return _done()
    keep = world_api.world_settlement_lot(fort, idx)["structure_id"]
    world_api.world_building(keep)
    m.dev_teleport(fort)
    t = m.travel_to_room(m.TravelRequest(room_id=keep))
    t = _payload(t)
    here = m.character_locations.get(pid)
    check("substrate: the lord stands inside the keep", bool(here), str(t)[:200])

    zres = conn.execute(
        "MATCH (s:LocationNode {id: $k})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.z_level", {"k": keep})
    z = {}
    while zres.has_next():
        rid, zl = zres.get_next()
        z[rid] = zl

    # A small tour: the entrance and up to three peopled neighbours.
    toured = 0
    timings_on, timings_off = [], []
    parity_rooms = 0
    for _step in range(4):
        here = m.character_locations.get(pid)
        os.environ.pop("SOVEREIGN_NO_PRELOAD", None)
        r = _payload(m.get_room_details())
        rows = r.get("adjacent_presence") or []
        # 1. SHAPE
        for a in rows:
            same = z.get(a["room_id"]) == z.get(here)
            peopled = a.get("cue") not in (None, "none")
            if not same:
                check(f"no preload for another storey ({a['room_name']})",
                      not a.get("preload"))
            elif (peopled and a.get("door") in ("open", "closed")
                  and not a.get("via_room")):
                # A 2-hop row (via_room, hops 2: sight carried across open
                # air, c2b0be0f) is seen, never entered on this read, so it
                # carries no preload by design (main.py: `not _via`).
                check(f"a peopled same-storey neighbour carries a preload ({a['room_name']}, "
                      f"door {a.get('door')})", bool(a.get("preload")),
                      f"cue={a.get('cue')}")
        # Party: nobody walking with him is preloaded anywhere.
        party = {n["id"] for n in r.get("npcs") or []
                 if n.get("following_you") or n.get("serves_you") or n.get("in_attendance")
                 or n.get("leading_you")}
        leaked = [p["id"] for a in rows for p in (a.get("preload") or []) if p["id"] in party]
        check("his own party is never preloaded", not leaked, str(leaked))

        # 2. READ-ONLY: a fresh build of every preload leaves the book alone.
        before = conn.execute("MATCH (g:GameState) RETURN g.pose_book").get_next()[0]
        dirty0 = pose_book._DIRTY["n"]
        room_preload._MEMO.clear()
        for a in rows:
            if a.get("preload"):
                room_preload.preload_for_room(conn, m, pid, a["room_id"])
        after = conn.execute("MATCH (g:GameState) RETURN g.pose_book").get_next()[0]
        check("building the preloads wrote nothing to the pose book",
              before == after and pose_book._DIRTY["n"] == dirty0)

        # 4. COST, alternated (memo cleared each time: the cold cost).
        for _ in range(6):
            room_preload._MEMO.clear()
            os.environ["SOVEREIGN_NO_PRELOAD"] = "1"
            t0 = time.perf_counter()
            m.get_room_details()
            timings_off.append((time.perf_counter() - t0) * 1000)
            os.environ.pop("SOVEREIGN_NO_PRELOAD", None)
            room_preload._MEMO.clear()
            t0 = time.perf_counter()
            m.get_room_details()
            timings_on.append((time.perf_counter() - t0) * 1000)

        # 3. PARITY: walk into the busiest preloaded neighbour.
        cand = [a for a in rows if a.get("preload") and a["room_id"] not in _seen]
        cand.sort(key=lambda a: (-len(a["preload"]), a["room_id"]))
        if not cand:
            break
        a = cand[0]
        _seen.add(here)
        _seen.add(a["room_id"])
        pre = {p["id"]: p for p in a["preload"]}
        m.travel_to_room(m.TravelRequest(room_id=a["room_id"]))
        roster = _payload(m.get_room_details())
        if roster.get("player_room") != a["room_id"]:
            check(f"walked into {a['room_name']}", False, roster.get("player_room"))
            break
        toured += 1
        parity_rooms += 1
        got = {n["id"]: n for n in roster.get("npcs") or []}
        # The walk takes game minutes and the souls of the keep keep moving while the lord walks (a
        # nursemaid minding the children, a jester, a servant on an errand): one who has since LEFT the
        # room is rightly not in its roster. The law is that nobody still standing there is missing.
        missing = [pre[c]["name"] for c in pre
                   if c not in got and m.character_locations.get(c) == a["room_id"]]
        check(f"{a['room_name']}: every preloaded soul is in the room's roster",
              not missing, str(missing))
        for cid, p in pre.items():
            n = got.get(cid)
            if not n:
                continue
            check(f"{a['room_name']}/{p['name']}: same masked name",
                  p["name"] == n["name"], f"preload {p['name']!r} vs roster {n['name']!r}")
            check(f"{a['room_name']}/{p['name']}: figure only where the roster gives one",
                  (p.get("figure") is None) == (n.get("figure") is None),
                  f"preload {bool(p.get('figure'))} vs roster {bool(n.get('figure'))}")
            # Since 8f6512f7 / bug inbox 10-20 EVERY soul is a body (an unmet
            # child with no figure was drawn adult-sized), so an unmet soul HAS
            # a figure; the law that remains is that it leaks nothing: no exact
            # age and no face, only the compact faceless bundle.
            _pf = p.get("figure")
            check(f"{a['room_name']}/{p['name']}: an unmet soul's figure leaks no age or face",
                  n.get("met") or _pf is None
                  or ("age" not in _pf and "head" not in _pf and "face" not in _pf
                      and "age_bucket" in _pf))
            ps = (p.get("pose") or {}).get("station_id")
            ns = (n.get("pose") or {}).get("station_id")
            check(f"{a['room_name']}/{p['name']}: same station binding",
                  ps == ns, f"preload {ps} vs roster {ns}")
            check(f"{a['room_name']}/{p['name']}: same in-attendance mark (corner shadows)",
                  bool(p.get("in_attendance")) == bool(n.get("in_attendance")),
                  f"preload {p.get('in_attendance')} vs roster {n.get('in_attendance')}")
            check(f"{a['room_name']}/{p['name']}: same posture word",
                  p.get("posture") == n.get("posture"),
                  f"preload {p.get('posture')} vs roster {n.get('posture')}")
    check("the tour entered at least one preloaded room", parity_rooms > 0)
    if timings_on:
        med_on = statistics.median(timings_on)
        med_off = statistics.median(timings_off)
        print(f"COST /api/room median: preload ON {med_on:.1f} ms, OFF {med_off:.1f} ms, "
              f"added {med_on - med_off:+.1f} ms (n={len(timings_on)} each, cold memo, "
              f"{toured} rooms toured)")
    return _done()


_seen = set()


def _done():
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
