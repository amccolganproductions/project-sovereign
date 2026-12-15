"""The trail: those who stay behind know which way a soul went.

User, 2026-10-12: when someone leaves a room the people in it should know where
they went, so a seeker asking bystanders can follow the trail room by room.
`_note_departures` writes, for each soul who changed room between two pump
passes, a sighting of the mover in the NEW room for every bystander left in the
OLD one (awake, with light, mover not hidden). `_ask_about` then hands that on
as a lead.

Headless (NO_LLM), deterministic. Run on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe trail_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import idle_engine as ie  # noqa: E402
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

# A chain of rooms A - B - C by door.
A = B = C = None
for (rid,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort}):
    for nb in sorted(sneak_state._adjacent_rooms(conn, rid)):
        far = [x for x in sorted(sneak_state._adjacent_rooms(conn, nb))
               if x not in (rid, nb)]
        if far:
            A, B, C = rid, nb, far[0]
            break
    if A:
        break
assert A, "no A-B-C door chain in the fort"

T, P1, P2, S = "trail-target", "trail-p1", "trail-p2", "trail-seeker"
NOON = (600000 // 1440) * 1440 + 12 * 60   # noon, a day well past day 1
ie._last_seen.clear()


def member(cid, servant=True):
    return {"cid": cid, "is_placeholder": servant}


# Real rooms can be windowless and pitch at noon; the light gate has its own
# check (T8), so the rest of the probe holds the light fixed.
_real_light = ie._light_level
ie._light_level = lambda c, r, m, t: "lit"

roster = [member(c) for c in (P1, P2, S)] + [member(T, servant=False)]

# T and P1 in A, T walks to B.
prev = {T: A, P1: A, S: A}
now = {T: B, P1: A, S: A}
n = ie._note_departures(conn, prev, now, NOON, roster, None, set())
check("T1 a bystander holds a sighting of the mover in the room he went to",
     ie._recall_sighting(P1, T) == (B, NOON), f"got {ie._recall_sighting(P1, T)}")
check("T1b the seeker, also left behind, saw it too (n == 2)", n == 2, f"n={n}")

# S forgets (she was not watching): only P1's word is the trail.
ie._last_seen.pop(S, None)
lead = ie._ask_about(conn, S, True, member(P1), T, now, NOON)
check("T2 the seeker in A asks P1 and gets lead B", lead == B, f"got {lead}")

# T walks on to C; P2 stands in B.
prev2 = {T: B, P2: B, S: B}
now2 = {T: C, P2: B, S: B}
ie._last_seen.pop(S, None)
ie._note_departures(conn, prev2, now2, NOON + 1, roster, None, set())
lead2 = ie._ask_about(conn, S, True, member(P2), T, now2, NOON + 1)
check("T3 the seeker in B asks P2 and gets lead C", lead2 == C,
      f"got {lead2}")

# Souls who went along are covered by the ordinary sweep, not written here.
ie._last_seen.clear()
ie._note_departures(conn, {T: A, P1: A}, {T: B, P1: B}, NOON, roster, None,
                    set())
check("T4 someone who moved with the mover is not a bystander",
      ie._recall_sighting(P1, T) is None)

# The player is never a mover here (move_engine / main write his departure).
ie._last_seen.clear()
ie._note_departures(conn, {"lord": A, P1: A}, {"lord": B, P1: A}, NOON,
                    roster, "lord", set())
check("T5 the player is not a mover here",
      ie._recall_sighting(P1, "lord") is None)

# A sneaker is never seen leaving.
ie._last_seen.clear()
ie._note_departures(conn, prev, now, NOON, roster, None, {T})
check("T6 a sneaking mover leaves no trail",
      ie._recall_sighting(P1, T) is None)

# Asleep: records nothing.
ie._last_seen.clear()
_real_asleep = ie._is_asleep
ie._is_asleep = lambda m, h, d: m.get("cid") == P1
try:
    ie._note_departures(conn, prev, now, NOON, roster, None, set())
finally:
    ie._is_asleep = _real_asleep
check("T7 a sleeper records nothing", ie._recall_sighting(P1, T) is None)
check("T7b the waking seeker beside her still does",
      ie._recall_sighting(S, T) == (B, NOON))

# Darkness: records nothing.
ie._last_seen.clear()
ie._light_level = lambda c, r, m, t: "pitch"
try:
    ie._note_departures(conn, prev, now, NOON, roster, None, set())
finally:
    ie._light_level = lambda c, r, m, t: "lit"
check("T8 a room too dark to see in records nothing",
      ie._recall_sighting(P1, T) is None)

# Staff are never stored as targets; a soul who did not move leaves nothing.
ie._last_seen.clear()
ie._note_departures(conn, {P2: A, P1: A}, {P2: B, P1: A}, NOON, roster, None,
                    set())
check("T9 a servant leaving is not noted (staff are not targets)",
      ie._recall_sighting(P1, P2) is None)
ie._note_departures(conn, {T: A, P1: A}, {T: A, P1: A}, NOON, roster, None,
                    set())
check("T10 nobody moved, nothing written", ie._recall_sighting(P1, T) is None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
