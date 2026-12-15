"""
Player-bracket probe — the lord speaks in brackets too, and poses obey.

THE LAWS THIS PINS
------------------
The player's token executor (composer epic): an emote rides the payload; a
mean verb lands as impact, BREAKS the struck soul's held pose, and costs
stress; a clicked station token claims THAT exact station; a pose verb
becomes the reach — and a reach at a posed soul is refused by the pose
itself ("no free arm" for a full pair of arms). An NPC's pending reach at
the player is taken by a [take …] token or lapses after one player turn.
The parley close clears stationary poses and SPARES arm-in-arm.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 player_bracket_probe.py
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
import act_engine      # noqa: E402
import dialogue_actions as da  # noqa: E402
from db import idle_engine as ie      # noqa: E402
from db import contact_engine as ce   # noqa: E402
from db import drama_engine as de     # noqa: E402
from db import pose_book              # noqa: E402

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
player_row = None
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id LIMIT 6")]
A, B, C = named[0], named[1], named[2]

from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
for cid in (A, B, C):
    move_engine._write_both(cid, room)
player_row, npcs = main.fetch_characters(main.conn)
now_min = de.now_abs(main.conn)

# ---------------------------------------------------------------------------
# 1. The parser: answer and release tokens are their own kinds.
# ---------------------------------------------------------------------------
_sp = {"id": A, "name": "Probe Soul"}
_c1, _r1 = da.parse_and_strip("Come here. [take the embrace]")
_res1 = da.execute_actions(main.conn, _sp, _r1, {})
check("[take …] parses as pose_answer",
      any(a.get("kind") == "pose_answer" and a.get("accept") for a in _res1))
_c2, _r2 = da.parse_and_strip("Enough. [let go]")
_res2 = da.execute_actions(main.conn, _sp, _r2, {})
check("[let go] parses as pose_release",
      any(a.get("kind") == "pose_release" for a in _res2))
_c3, _r3 = da.parse_and_strip("A kiss then. [kiss Fiona]")
_res3 = da.execute_actions(main.conn, _sp, _r3, {"Fiona": B})
check("[kiss X] is a HANDSHAKE now, not a landed contact",
      any(a.get("kind") == "handshake" and a.get("verb") == "kiss"
          for a in _res3))
check("the stripped line keeps the words",
      _c3.strip().startswith("A kiss then."))

# ---------------------------------------------------------------------------
# 2. The executor: emote / mean / station / reach.
# ---------------------------------------------------------------------------
ie._held_poses.clear()
beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
    main.conn, player_row, npcs, [{"verb": "nod"}], now_min)
check("an emote token rides the payload", emote == "nod"
      and act is None and reach is None)

# Mean verb: breaks the target's pose and lands with stress.
ie.begin_pose(main.conn, "hug", [A, B], now_min, main.character_locations)
from db import affect as _affect  # noqa: E402
_felt = []
_orig_feel = _affect.feel


def _spy_feel(conn_, cid_, **kw):
    _felt.append((cid_, kw.get("stress")))
    return _orig_feel(conn_, cid_, **kw)


_affect.feel = _spy_feel
try:
    beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
        main.conn, player_row, npcs, [{"verb": "push", "target_cid": A}],
        now_min)
finally:
    _affect.feel = _orig_feel
check("a blow breaks the struck soul's pose",
      ie.pose_of(A) is None and ie.pose_of(B) is None)
check("...with the break beat before the blow's",
      len(beats) == 2 and "step apart" in beats[0] and "shoves" in beats[1])
check("...and the stress paid", any(c == A and s == 6 for c, s in _felt))
check("...and a staging block for the player's own body",
      (pcontact or {}).get("violent") is True)

# A clicked station token claims THAT station.
_aff = act_engine.affordances_for(main.conn, room)
_seat = next((a for a in _aff["assets"]
              if any(k in (a.get("name") or "").lower()
                     for k in ("chair", "bench", "stool", "throne"))), None)
if _seat:
    pose_book.release(main.conn, pid)
    beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
        main.conn, player_row, npcs,
        [{"verb": "sit", "target_id": _seat["id"]}], now_min)
    _occ = pose_book.occupants(main.conn, room, now_min)
    check("a clicked [sit] claims the EXACT station",
          act is not None and any(c == pid for c, _s in
                                  (_occ.get(_seat["id"]) or [])))
    pose_book.release(main.conn, pid)
else:
    print("   (no seat asset in this room — exact-claim check skipped)")

# A reach at a POSED soul is refused by the pose itself.
ie.begin_pose(main.conn, "hug", [A, B], now_min, main.character_locations)
beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
    main.conn, player_row, npcs, [{"verb": "kiss", "target_cid": A}],
    now_min)
check("a reach at a posed soul is refused, not asked",
      reach is None and any("arms" in b for b in beats))
ie.clear_held_poses()

# A free soul's reach arms cleanly.
beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
    main.conn, player_row, npcs, [{"verb": "hug", "target_cid": A}],
    now_min)
check("a reach at a free soul becomes THE reach",
      (reach or {}).get("verb") == "hug"
      and (reach or {}).get("target_cid") == A)

# ---------------------------------------------------------------------------
# 3. The pending NPC reach: taken by token, or lapsed after one turn.
# ---------------------------------------------------------------------------
# An EMBRACE (the lasting bind): since deed channel A2 a hug plays for its
# one turn and releases itself, so it holds no pose to find here.
main._pending_reach["offer"] = {"verb": "embrace", "from_cid": A,
                                "from_name": "Probe Soul"}
beats, emote, act, reach, pcontact, _verdicts, _lead_started = main._execute_player_tokens(
    main.conn, player_row, npcs, [{"verb": "take"}], now_min)
check("[take …] enters the pose with the offerer",
      (ie.pose_of(pid) or {}).get("verb") == "embrace"
      and A in (ie.pose_of(pid) or {}).get("partners", []))
check("...and the offer is consumed", main._pending_reach["offer"] is None)
ie.clear_held_poses()

main._pending_reach["offer"] = {"verb": "kiss", "from_cid": A,
                                "from_name": "Probe Soul"}
_lapse, _lapse_verdict = main._lapse_pending_reach(player_row, npcs)
check("an untaken offer lapses with a beat",
      _lapse is not None and main._pending_reach["offer"] is None)

# ---------------------------------------------------------------------------
# 4. The close: every hold dies with the talk - the arm too (CHANGED BY
#    plans/walk-together.md law 7, 2026-10-11: the arm used to survive).
# ---------------------------------------------------------------------------
ie.begin_pose(main.conn, "dance", [A, B], now_min, main.character_locations)
ie._notes.pop(C, None)
_res_arm = ie._begin_follow(
    main.conn, fort_id, C, "Probe Third",
    {"is_player": True, "cid": pid, "name": "The Lord"},
    main.character_locations, [], pid, None, now_min,
    reason="probe arm", abreast=True)
# bf1107 B-SCENE-1: a close ends only the holds of ITS OWN talk's members (a
# hold between souls outside the talk is not that talk's to end), so the
# dancer A is a member of the talk that closes; B's dance elsewhere is not.
main.active_parley_members.add(A)
main._clear_parley_state()
check("the close clears the dance", ie.pose_of(A) is None)
check("...and ends the arm-in-arm too (law 7: no hold without a talk)",
      ie.pose_of(C) is None)
ie._end_follow(main.conn, C, now_min, note="probe done")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
