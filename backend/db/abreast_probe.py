"""
Abreast probe — arm-in-arm is the TAIL LANE wearing different shoes.

THE LAW THIS PINS
-----------------
Taking an offered arm arms the same follow (tail) lane a follow-request
does — the carry law, the one-lane-per-soul discipline and the teardown all
inherited — plus one flag, `abreast`, that only changes the client's
staging (at the side, not the heel). No second pointer, no second clock:
the trailer_cid scars are not re-earned here.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 abreast_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
from db import idle_engine as ie      # noqa: E402
from db import contact_engine as ce   # noqa: E402
from db import drama_engine as de     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id LIMIT 4")]
A = named[0]

from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
move_engine._write_both(A, room)
now_min = de.now_abs(main.conn)

# ---------------------------------------------------------------------------
# 1. Taking the arm arms the tail lane, abreast-flagged.
# ---------------------------------------------------------------------------
ie._notes.pop(A, None)
# An offered arm, TAKEN (deed channel A2: the handshake settle — the one
# door every answered offer passes; /api/contact no longer asks anyone).
from db import handshake as hs  # noqa: E402
_pl, _np = main.fetch_characters(main.conn)
_tgt = next((n for n in _np if n["id"] == A), {"id": A, "name": "A",
                                                 "roles": []})
r = hs.settle(main.conn, "arm", _pl, _tgt, True, now_min,
              locations=main.character_locations, player_id=pid)

check("the arm is accepted", r.get("done") is True)
check("the tail lane armed", A in ie.player_tails())
check("...wearing the abreast flag", ie.abreast_of(A) is True)
check("a plain tail does not wear it",
      ie.abreast_of(pid) is False)

# ---------------------------------------------------------------------------
# 2. The room roster tells the client which choreography to run.
# ---------------------------------------------------------------------------
_room_payload = main.get_room_details()
_row = next((n for n in (_room_payload.get("npcs") or [])
             if n.get("id") == A), None)
check("the roster carries abreast for the partner",
      bool(_row and _row.get("abreast") is True))

# ---------------------------------------------------------------------------
# 3. One gait per soul: the teardown is the tail's own, nothing extra.
# ---------------------------------------------------------------------------
ie._end_follow(main.conn, A, now_min, note="probe: the walk ends")
check("the tail teardown clears the whole walk",
      A not in ie.player_tails() and ie.abreast_of(A) is False)

# A fresh follow WITHOUT the arm stays a heel-walk.
_res2 = ie._begin_follow(
    main.conn, fort_id, A, "Probe Soul",
    {"is_player": True, "cid": pid, "name": "The Lord"},
    main.character_locations, [], pid, None, now_min,
    reason="probe plain tail")
check("a plain follow arms unflagged",
      str(_res2).startswith("follow") and ie.abreast_of(A) is False)
ie._end_follow(main.conn, A, now_min, note="probe: done")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
