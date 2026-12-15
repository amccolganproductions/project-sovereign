"""A seeker who finds the room empty changes her mind; sightings survive a load.

Live play 10-07: Nesta sought the lord she had just stood beside and could not
find him. Two gaps: (1) an empty room never refuted the belief that sent her
there, so `_believe_room` kept answering the room she stood in and she froze
until the hunt timed out; (2) `_last_seen` was memory only, wiped by a reload.

Headless (NO_LLM), deterministic. Run on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe seek_belief_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import idle_engine as ie  # noqa: E402
from db import sightings_store  # noqa: E402
from db import sneak_state  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402

_wd = os.environ.get("SOVEREIGN_WORLD_DIR")
DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
           else os.path.join(os.path.dirname(__file__), "kuzu_data"))
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


fort, _staff = pick_fort(conn)
assert fort, "no staffed fort found"

# A room of this fort with at least two doors, so a sweep has somewhere to go.
room = None
for (rid,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}):
    if len(sneak_state._adjacent_rooms(conn, rid)) >= 2:
        room = rid
        break
assert room, "no room with two doors in the fort"
adj = list(sneak_state._adjacent_rooms(conn, room))
there = adj[0]

seeker, target = "seek-probe-seeker", "seek-probe-target"
now = 12 * 60 + 600000
locations = {seeker: room}           # the target is nowhere she can see
ie._last_seen.pop(seeker, None)
ie._note_sighting(seeker, target, there, now - 10)

# --- B1: no refutation passed, the ladder is unchanged ----------------------
got = ie._believe_room(conn, fort, seeker, room, target, locations, {}, now)
check("B1 without refuted, a fresh sighting is the guess",
      got == (there, "memory"), f"got {got}")

# --- B2: she looked there AFTER the sighting: not there, then -------------
refuted = {there: now - 5}
got = ie._believe_room(conn, fort, seeker, room, target, locations, {}, now,
                       refuted=refuted)
check("B2 a room found empty after the sighting is not guessed again",
      got[0] != there, f"got {got}")
check("B2b and the ladder still answers something",
      got[0] is not None, f"got {got}")

# --- B3: a NEWER lead beats the refutation ---------------------------------
ie._note_sighting(seeker, target, there, now - 1)
got = ie._believe_room(conn, fort, seeker, room, target, locations, {}, now,
                       refuted=refuted)
check("B3 a sighting newer than the empty look wins",
      got == (there, "memory"), f"got {got}")

# --- B4: once memory and the rota are spent, she sweeps nearby -------------
ie._last_seen.pop(seeker, None)
refuted = {room: now}
seen_sweep = None
for _ in range(12):
    got = ie._believe_room(conn, fort, seeker, room, target, locations, {},
                           now, refuted=refuted)
    if got[1] == "sweep":
        seen_sweep = got[0]
        break
    if not got[0]:
        break
    refuted[got[0]] = now      # she looked there too, and found nobody
check("B4 a spent ladder falls to the sweep rung", bool(seen_sweep),
      f"last {got}")
check("B4b the sweep never offers a room already found empty, or her own",
      seen_sweep not in refuted and seen_sweep != room, f"got {seen_sweep}")
check("B4c the sweep's room is reachable by door",
      ie._first_step(conn, room, seen_sweep) is not None, f"got {seen_sweep}")

# --- B5: sightings survive a save and a load --------------------------------
ie._last_seen.clear()
ie._note_sighting(seeker, target, there, now - 10)
ie._note_sighting(seeker, "seek-probe-old", there,
                  now - ie.LAST_SEEN_FRESH_MIN - 5)
blob = sightings_store.snapshot(now)
check("B5 the snapshot is a non-empty string", isinstance(blob, str) and blob)
conn.execute("MATCH (g:GameState) SET g.last_seen = $v", {"v": blob or ""})
back = rows("MATCH (g:GameState) RETURN g.last_seen")
check("B5b GameState.last_seen holds it", bool(back) and back[0][0] == blob,
      f"got {back}")
ie._last_seen.clear()
n = sightings_store.restore(back[0][0] if back else "")
check("B5c the fresh sighting comes back after a load",
      ie._recall_sighting(seeker, target) == (there, now - 10) and n == 1,
      f"n={n} got {ie._recall_sighting(seeker, target)}")
check("B5d a stale one was not worth keeping",
      ie._recall_sighting(seeker, "seek-probe-old") is None)

# --- B6: an empty store and a damaged blob are harmless ---------------------
ie._last_seen.clear()
check("B6 an empty store snapshots as '' (never NULL)",
      sightings_store.snapshot(now) == "")
check("B6b a damaged blob restores nothing and does not raise",
      sightings_store.restore("{not json") == 0
      and sightings_store.restore('{"a": {"b": ["r", "x"]}}') == 0
      and sightings_store.restore("[1,2]") == 0)

# --- B7: the budget counts rooms SEARCHED, not corridors crossed ------------
# 35f3a9b: SEEK_MAX_ROOMS used to be spent on every room WALKED, so a quarry
# more than five doors off was never found. `looks` ticks only when a step
# lands on the room she was heading for (or a door refuses the guess).
from collections import deque  # noqa: E402


def _bfs(src):
    # A room a plain seeker cannot enter (a gaol's locked cell, a barred
    # chamber) is not part of the walkable map: which rooms a keep has differs
    # world to world, and the longest door path used to end in a cell behind
    # the gaol's lock, where the hunt rightly refuses the door (the probe
    # failed on worldtick-clock itself in such a world).
    dist, prev, q = {src: 0}, {}, deque([src])
    while q:
        r = q.popleft()
        for n in sneak_state._adjacent_rooms(conn, r):
            if n not in dist and ie._door_allows(
                    conn, "seek-far-seeker", n, 12 * 60 + 600000, {}):
                dist[n], prev[n] = dist[r] + 1, r
                q.append(n)
    return dist, prev


best = (0, None, None)
for (rid,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}):
    d, _p = _bfs(rid)
    far = max(d.items(), key=lambda kv: (kv[1], kv[0]))
    if far[1] > best[0]:
        best = (far[1], rid, far[0])
        if far[1] >= 7:
            break
PATH_LEN, FAR_A, FAR_B = best
print(f"longest door path in the fort: {PATH_LEN} ({FAR_A} -> {FAR_B})")
check("B7 the world has a door path longer than the whole seek budget",
      PATH_LEN > ie.SEEK_MAX_ROOMS, f"longest path {PATH_LEN}")

S7, Q7 = "seek-far-seeker", "seek-far-quarry"
ROSTER7 = [{"cid": S7, "name": "Farseeker", "is_placeholder": True}]
T0 = 12 * 60 + 600000
ie._light_level = lambda c, r, m, t: "lit"
RESULT = {"found": 0, "giveup": 0}
_real_found, _real_giveup = ie._finish_found, ie._finish_giveup


def _fake_found(conn_, fort_id, cid, name, s, *a, **k):
    ie._note(cid).pop("search", None)
    RESULT["found"] += 1
    return "seek:found"


def _fake_giveup(conn_, cid, name, s, *a, **k):
    ie._note(cid).pop("search", None)
    RESULT["giveup"] += 1
    return "seek:giveup"


ie._finish_found, ie._finish_giveup = _fake_found, _fake_giveup


def hunt(start, quarry_room, sighted_in, max_passes, trace=None):
    """Drive _advance_searches one pass per game minute; return (passes, s, loc)."""
    ie._notes.clear()
    ie._last_seen.clear()
    RESULT.update(found=0, giveup=0)
    loc = {S7: start}
    if quarry_room:
        loc[Q7] = quarry_room
    if sighted_in:
        ie._note_sighting(S7, Q7, sighted_in, T0 - 1)
    s = {"t_cid": Q7, "t_name": "the far one", "is_player": False,
         "hostile": False, "opening": None, "tone": None,
         "seeker_name": "Farseeker", "seeker_noble": False, "why": None,
         "reasoning": None, "flags": None, "rooms": [], "asked": [],
         "steps": 0, "refuted": {}, "max_rooms": None, "trailer_cid": None,
         "trailer_name": None, "last_step_min": T0 - 10, "started_min": T0,
         "last_step_tick": -1, "started_tick": ie._pulse_tick["n"]}
    ie._note(S7)["search"] = s
    n = 0
    while n < max_passes and ie._note(S7).get("search"):
        n += 1
        ie._pulse_tick["n"] += 1
        ie._advance_searches(conn, fort, loc, ROSTER7, "seek-far-player",
                             [], T0 + n)
        if trace is not None:
            trace.append((loc[S7], s.get("steps", 0), s.get("looks", 0)))
    return n, s, loc


trace = []
n7, s7, loc7 = hunt(FAR_A, FAR_B, FAR_B, ie.SEEK_MAX_MIN + 5, trace)
check("B7b a quarry past the budget's reach IS found, not given up on",
      RESULT["found"] == 1 and RESULT["giveup"] == 0,
      f"{RESULT} steps={s7.get('steps')} looks={s7.get('looks')} "
      f"in {n7} passes, at {loc7[S7]} want {FAR_B}")
check("B7c she walked more rooms than the seek budget allows",
      s7.get("steps", 0) > ie.SEEK_MAX_ROOMS, f"steps={s7.get('steps')}")
check("B7d the rooms walked equal the door path (a shortest route)",
      s7.get("steps") == PATH_LEN, f"steps={s7.get('steps')} path={PATH_LEN}")
check("B7e looks stayed within budget the whole way",
      all(t[2] <= ie.SEEK_MAX_ROOMS for t in trace), f"{trace}")

# --- B8: transit rooms are not looks; the guessed room is -------------------
trace = []
_d8, _p8 = _bfs(FAR_A)
near = next((r for r, d in sorted(_d8.items()) if d == 2), None)
hunt(FAR_A, FAR_B, FAR_B, ie.SEEK_MAX_MIN + 5, trace)
check("B8 passing through intermediate rooms did not tick looks",
      len(trace) >= 2 and all(t[2] == 0 for t in trace[:-1]), f"{trace}")
check("B8b arriving at the guessed room did tick looks",
      bool(trace) and trace[-1][0] == FAR_B and trace[-1][2] == 1,
      f"{trace}")
if near:
    trace = []
    hunt(FAR_A, near, near, 6, trace)
    check("B8c a two-door hunt: first hop is a transit (0 looks), second a look",
          [t[2] for t in trace[:2]] == [0, 1], f"{trace}")

# --- B9: a hunt with nothing to find still ends, never hunts forever --------
LIMIT = ie.SEEK_MAX_MIN + 5
n9, s9, _l9 = hunt(FAR_A, None, None, LIMIT)
check("B9 no sighting and no quarry anywhere: the hunt ends in a giveup",
      RESULT["giveup"] == 1 and RESULT["found"] == 0 and n9 < LIMIT,
      f"{RESULT} passes={n9}")
n9b, s9b, _l9b = hunt(FAR_A, None, "no-such-room-anywhere", LIMIT)
check("B9b a belief pointing at an unreachable room still ends in a giveup",
      RESULT["giveup"] == 1 and RESULT["found"] == 0 and n9b < LIMIT,
      f"{RESULT} passes={n9b}")
check("B9c a giveup arrives within the SEEK_MAX_MIN wall",
      max(n9, n9b) <= ie.SEEK_MAX_MIN + 1, f"{n9}, {n9b}")

ie._finish_found, ie._finish_giveup = _real_found, _real_giveup

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
