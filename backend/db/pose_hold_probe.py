"""
Pose hold probe — held joint poses (hug/embrace, kiss, dance) hold across
pulses until broken by motion, death, story override or journey.

THE LAW THIS PINS
-----------------
Paired deeds become held joint poses in process memory (_held_poses).
Stationary souls hold the pose across pulses. Moving a soul breaks the pose
for both participants cleanly with no orphaned state. Arm-in-arm rides the
follow note and is synthesised by pose_of / counted by arm_partners_of.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 pose_hold_probe.py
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
B = named[1] if len(named) > 1 else named[0]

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
move_engine._write_both(B, room)
now_min = de.now_abs(main.conn)

# ---------------------------------------------------------------------------
# 1. begin_pose writes symmetric entries; pose_of answers for BOTH cids.
# ---------------------------------------------------------------------------
ie.clear_held_poses()
ie.begin_pose(main.conn, "hug", [A, B], now_min, main.character_locations)
check("begin_pose writes entry for A", A in ie._held_poses)
check("begin_pose writes entry for B", B in ie._held_poses)
p_a = ie.pose_of(A)
p_b = ie.pose_of(B)
check("pose_of(A) returns hug with partner B",
      bool(p_a and p_a.get("verb") == "hug" and p_a.get("partners") == [B]))
check("pose_of(B) returns hug with partner A",
      bool(p_b and p_b.get("verb") == "hug" and p_b.get("partners") == [A]))
check("active_posers includes A and B",
      ie.active_posers() == {A, B})

# ---------------------------------------------------------------------------
# 2. begin_pose refuses verb 'arm' (raises ValueError).
# ---------------------------------------------------------------------------
arm_refused = False
try:
    ie.begin_pose(main.conn, "arm", [A, B], now_min, main.character_locations)
except ValueError:
    arm_refused = True
check("begin_pose refuses verb 'arm'", arm_refused)

# ---------------------------------------------------------------------------
# 3. Stationary souls hold the pose across a pulse pass.
# ---------------------------------------------------------------------------
events_hold = []
ie._advance_poses(main.conn, fort_id, main.character_locations, [], pid,
                  events_hold, now_min)
check("stationary pose survives pulse for A",
      bool(ie.pose_of(A) and ie.pose_of(A).get("verb") == "hug"))
check("stationary pose survives pulse for B",
      bool(ie.pose_of(B) and ie.pose_of(B).get("verb") == "hug"))
check("no break events emitted while holding", len(events_hold) == 0)

# ---------------------------------------------------------------------------
# 4. Moving ONE soul breaks the pose for BOTH; no feed line; no orphans.
# ---------------------------------------------------------------------------
other_rooms = [r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
    "RETURN r.id LIMIT 5", {"r": room})]
other_room = other_rooms[0] if other_rooms else "other_room"
move_engine._write_both(A, other_room)

events_break = []
ie._advance_poses(main.conn, fort_id, main.character_locations, [], pid,
                  events_break, now_min)
check("moving soul A breaks pose for A", ie.pose_of(A) is None)
check("moving soul A breaks pose for B", ie.pose_of(B) is None)
# No feed line (2026-09-23): a pose breaking is SEEN if the lord is there
# and unknown if he is not — the old "(A and B step apart.)" narrated it
# across the keep.
check("break appends no feed line (no omniscient narration)",
      len(events_break) == 0)
check("_held_poses has no orphaned entries", len(ie._held_poses) == 0)

# ---------------------------------------------------------------------------
# 5. end_pose on a non-posed cid returns None and changes nothing.
# ---------------------------------------------------------------------------
res_none = ie.end_pose(main.conn, A, now_min, reason="probe non-posed")
check("end_pose on non-posed cid returns None", res_none is None)

# ---------------------------------------------------------------------------
# 6. clear_held_poses empties the store.
# ---------------------------------------------------------------------------
move_engine._write_both(A, room)
ie.begin_pose(main.conn, "kiss", [A, B], now_min, main.character_locations)
check("pose entered before clear", len(ie._held_poses) == 2)
ie.clear_held_poses()
check("clear_held_poses empties the store", len(ie._held_poses) == 0)
check("pose_of returns None after clear",
      ie.pose_of(A) is None and ie.pose_of(B) is None)

# ---------------------------------------------------------------------------
# 7. pose_of synthesises {"verb":"arm"} from an abreast follow note.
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

check("an offered arm, taken, settles done", r.get("done") is True)
p_arm = ie.pose_of(A)
check("pose_of synthesises verb 'arm' from abreast note",
      bool(p_arm and p_arm.get("verb") == "arm" and p_arm.get("partners") == [pid]))

# ---------------------------------------------------------------------------
# 8. arm_partners_of counts 1 after arming, 0 after teardown.
# ---------------------------------------------------------------------------
check("arm_partners_of counts 1 after arming", ie.arm_partners_of(pid) == 1)
ie._end_follow(main.conn, A, now_min, note="probe arm end")
check("arm_partners_of counts 0 after teardown", ie.arm_partners_of(pid) == 0)
check("pose_of(A) returns None after follow teardown", ie.pose_of(A) is None)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
