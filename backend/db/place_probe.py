"""
Place probe — the wheel's Pose tab (2026-10-07): a body stands in front of,
behind or beside another, or, when the two lie together, lies so.

THE ONE DOOR is db/bind_gate.place; the player's `place` token, an NPC's
structured `place` act and the parley turn all go through it. What this pins:

  P1  the six fixed narration lines, exactly (bind_rules.place_line), and the
      three vocabularies (bind_rules, dialogue_actions, the grammar's enum)
      agree
  P2  STANDING: front / behind / beside set the record (place, place_to,
      place_lying False) and the facing (front and behind face the target,
      beside clears it); the actor who sat or lay RISES first
  P3  the player's token does the same, the verdict is `done`, the deed line
      rides `out["deeds"]` and the beats, and a refusal rides as a declined deed
  P4  body_truth emits place / place_to / place_lying — and only while the
      target is in the same room; the book drops a placement whose target
      left (drop_moved_floor_holds, release_on_move), got a fresh record
      (hold_floor, claim) or released
  P5  while HELD (2026-10-09): a place with a same-named shift in the hold's
      context BECOMES that shift (no placement written); with no counterpart
      it ends the hold then places; refused 'held' only for a coupling, an
      arm turn-away and a minor-barred lying place. Also refused: no target /
      target elsewhere; the target LYING
      while the actor does not lie with them (and on another bed)
  P6  LYING: both on one bed (a chosen lie, or a sleeper the server laid
      there) or both lying on the bare floor: beside keeps both bodies where
      they are; front / behind are refused with a minor party (the fence) and
      allowed between grown souls (front turns the back, behind faces)
  P7  clearing: a station claimed, a walk (approach, moved), a blow (struck
      and striker, the player's token too), a follow, the lord's pose post
      that moves him > 0.3 m (and not inside the staging grace)
  P8  deed_menu offers `place` with the right enum (all three; none held;
      `beside` alone for a lying speaker beside a barred soul); dialogue_actions
      parses `place` (and drops what the menu did not offer) and folds
      `stroke` into `caress` (structured and bracket)
  P9  the real turn: an NPC's `place` act files its deed for the box and the
      record once, and the turn payload carries `place`

The LLM is a fake that returns canned structured turns. Runs on a COPY of the
world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe place_probe
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import player_api      # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import bind_gate, bind_rules, body_truth, deed_menu, pose_book  # noqa: E402,E501
from db import contact_engine as ce  # noqa: E402
from db import drama_engine as de   # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import when as _when        # noqa: E402
from db.ages import is_infant       # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=None):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)
    if not cond and detail is not None:
        print("     got: " + (detail if isinstance(detail, str)
                              else repr(detail)))


conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


NOW = de.now_abs(conn)

# ---------------------------------------------------------------------------
# The stage: the player's keep room and two grown souls.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
ELSEWHERE = f"{ROOM}_elsewhere_probe"
check("0. the player stands in a keep room", bool(ROOM))
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 18 * 365 \
            and (_today - dob).days <= 40 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.pregnant_due IS NULL "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:2]
A, B = (s[0] for s in souls)
for _cid in (A, B):
    move_engine._write_both(_cid, ROOM)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, nm):
    return by_id.get(cid) or {"id": cid, "name": nm, "roles": [],
                              "role_desc": "someone"}


nA, nB = _npc(A, souls[0][1]), _npc(B, souls[1][1])
NPCS = [nA, nB]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
PNAME = player["name"]
ANAME, BNAME = nA["name"], nB["name"]

BED1 = {"id": "loc_place_bed1", "name": "Probe Bed"}
BED2 = {"id": "loc_place_bed2", "name": "Probe Bed"}
BENCH = {"id": "loc_place_bench", "name": "Probe Bench"}
ASSETS = [BED1, BED2, BENCH]


def reset():
    ie.clear_held_poses()
    for _c in (A, B, pid):
        ie._notes.pop(_c, None)
        pose_book.release(conn, _c)
        main.character_locations[_c] = ROOM
    main.parley_stances.clear()
    main.parley_poses.clear()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}


def rec(cid):
    return pose_book._load(conn).get(cid) or {}


def placed(cid):
    r = rec(cid)
    return (r.get("place"), r.get("place_to"), bool(r.get("place_lying")))


def facing(cid):
    return pose_book.facing_of(rec(cid))


def lie(cid, bed, slot, verb="lie", src="act"):
    return pose_book.claim(conn, cid, ROOM, bed, verb, NOW, slot=slot,
                           src=src, assets=ASSETS)


def truths():
    t, _bound = body_truth.resolve_room(
        conn, ROOM, [A, B, pid], NOW, M=main, assets=ASSETS,
        player_ids=[pid])
    return t


def place(actor, do, target):
    return bind_gate.place(conn, actor, do, target, now_min=NOW,
                           player_id=pid)


def refused(res, narration=None):
    return (res.get("refused") is True and res.get("ok") is False
            and (narration is None or res.get("narration") == narration))


def tokens(toks):
    out = {}
    res = main._execute_player_tokens(conn, player, NPCS, toks, NOW, out=out)
    return res, out


def verdict(res, verb, outcome):
    return any(v.get("verb") == verb and v.get("outcome") == outcome
               for v in res[5])


# ===========================================================================
# P1. The fixed lines, and the three vocabularies.
# ===========================================================================
check("P1a. the six narration lines, exactly",
      [bind_rules.place_line(d, lying, "A", "B")
       for lying in (False, True) for d in ("front", "behind", "beside")]
      == ["*A steps in front of B.*", "*A steps behind B.*",
          "*A comes to stand at B's side.*",
          "*A settles close before B, back turned to B.*",
          "*A settles close behind B.*", "*A lies at B's side.*"])
check("P1b. PLACE_DOS = front, behind, beside, and the executor's mirror "
      "agrees",
      bind_rules.PLACE_DOS == ("front", "behind", "beside")
      and tuple(dax._PLACE_DOS) == bind_rules.PLACE_DOS
      and tuple(pose_book.PLACES) == bind_rules.PLACE_DOS)

# ===========================================================================
# P2. STANDING (the NPC door: bind_gate.place).
# ===========================================================================
reset()
r = place(nA, "behind", B)
check("P2a. A behind B: ok, the record says behind / B / not lying",
      r.get("ok") and placed(A) == ("behind", B, False))
check("P2b. ...she faces him (toward B), and the line is the fixed one",
      facing(A) == ("toward", B)
      and r.get("lines") == [bind_rules.place_line("behind", False, ANAME,
                                                   BNAME)]
      and r.get("act") == "place" and r.get("place_lying") is False)
check("P2c. ...the deed rides as a done deed under her id",
      [(d.get("who"), d.get("style")) for d in r.get("deeds") or []]
      == [(A, "done")])
reset()
r = place(nA, "front", B)
check("P2d. A in front of B: placed, facing toward B",
      r.get("ok") and placed(A) == ("front", B, False)
      and facing(A) == ("toward", B))
reset()
pose_book.set_facing(conn, A, "away", ROOM, NOW, to=B)
r = place(nA, "beside", B)
check("P2e. A beside B: placed, the facing CLEARED (B's own heading)",
      r.get("ok") and placed(A) == ("beside", B, False)
      and facing(A) == (None, None))

# A who sat RISES: the floor hold carries the placement.
reset()
pose_book.claim(conn, A, ROOM, BENCH, "sit", NOW, slot="a", src="act",
                assets=ASSETS)
check("P2f. (setup) A sits on the bench",
      rec(A).get("verb") == "sit" and bool(rec(A).get("station")))
r = place(nA, "behind", B)
check("P2g. A who sat rises to stand to be placed: no station, verb stand",
      r.get("ok") and rec(A).get("verb") == "stand"
      and not rec(A).get("station") and placed(A)[0] == "behind")
# A seated target is fine.
reset()
pose_book.claim(conn, B, ROOM, BENCH, "sit", NOW, slot="a", src="act",
                assets=ASSETS)
r = place(nA, "beside", B)
check("P2h. a seated target is fine: A comes to stand beside him",
      r.get("ok") and placed(A) == ("beside", B, False))
# The player as the target; the unknown do; self.
reset()
r = place(nA, "front", pid)
check("P2i. the lord can be the target", r.get("ok")
      and placed(A) == ("front", pid, False))
reset()
check("P2j. an unknown do, no target, oneself: refused, nothing written",
      refused(place(nA, "above", B)) and refused(place(nA, "front", None))
      and refused(place(nA, "front", A)) and placed(A)[0] is None)

# ===========================================================================
# P3. The PLAYER's token.
# ===========================================================================
for do in ("behind", "front", "beside"):
    reset()
    res, out = tokens([{"verb": "place", "do": do, "target_cid": A}])
    want_f = (None, None) if do == "beside" else ("toward", A)
    check(f"P3a. the lord's place {do} A: done, the record and facing set",
          verdict(res, "place", "done") and placed(pid) == (do, A, False)
          and facing(pid) == want_f)
    check(f"P3b. ...{do}: the fixed line in the beats and the box's deeds",
          bind_rules.place_line(do, False, PNAME, ANAME) in res[0]
          and any(d.get("who") == pid and d.get("style") == "done"
                  for d in out.get("deeds") or []))
reset()
res, out = tokens([{"verb": "place", "do": "behind", "target_cid": "no_such"}])
check("P3c. a target not in the room: impossible, nothing written",
      verdict(res, "place", "impossible") and placed(pid)[0] is None)
reset()
ie.begin_pose(conn, "embrace", [pid, A], NOW, main.character_locations)
res, out = tokens([{"verb": "place", "do": "behind", "target_cid": A}])
check("P3d. held in an embrace WITH A, the lord's place behind A (a "
      "same-named shift in the hold's context): it BECOMES the shift - done, "
      "no placement written, the hold took from_behind held by A, the "
      "shift's deed rides the box",
      verdict(res, "shift", "done") and placed(pid)[0] is None
      and (ie.pose_of(pid) or {}).get("variant") == "from_behind"
      and (ie.pose_of(pid) or {}).get("variant_by") == A
      and (ie.pose_of(pid) or {}).get("moved_by") == pid
      and any(d.get("who") == pid and d.get("style") == "done"
              for d in out.get("deeds") or []),
      {"verdicts": res[5], "placed": placed(pid), "pose": ie.pose_of(pid),
       "deeds": out.get("deeds")})
reset()
ie.begin_pose(conn, "embrace", [pid, A], NOW, main.character_locations)
res, out = tokens([{"verb": "place", "do": "behind", "target_cid": B}])
check("P3d2. held with A, the lord's place behind B (no counterpart): the "
      "hold ENDS, then he is placed - done, the hold-end line before the "
      "placement line in the beats",
      verdict(res, "place", "done") and placed(pid) == ("behind", B, False)
      and not ie.pose_of(pid) and not ie.pose_of(A)
      and len(res[0]) >= 2
      and res[0][-1] == bind_rules.place_line("behind", False, PNAME, BNAME),
      {"verdicts": res[5], "beats": res[0], "placed": placed(pid),
       "pose": ie.pose_of(pid)})
reset()
ie.begin_pose(conn, "embrace", [pid, A], NOW, main.character_locations)
ie.set_pose_nature(pid, "coupling")
res, out = tokens([{"verb": "place", "do": "behind", "target_cid": B}])
check("P3d3. a COUPLING + a place with no counterpart: 'Not while you are "
      "held.', impossible, the refusal rides the box as a DECLINED deed, "
      "the coupling stands",
      verdict(res, "place", "impossible") and placed(pid)[0] is None
      and bool(ie.pose_of(pid))
      and any(d.get("style") == "declined"
              and bind_rules.place_refusal("held").strip("*")
              in (d.get("text") or "")
              for d in out.get("deeds") or []),
      {"verdicts": res[5], "placed": placed(pid), "pose": ie.pose_of(pid),
       "deeds": out.get("deeds")})
check("P3e. place is a BODY MOVE under the turn law (one a line)",
      main._is_body_move({"verb": "place", "do": "behind"}))
reset()
res, out = tokens([{"verb": "stroke", "target_cid": A}])
check("P3f. a stale client's `stroke` token is read as the caress it folds "
      "into (verdict caress, no 'strokes' beat)",
      verdict(res, "caress", "done") and not verdict(res, "stroke", "done")
      and any("caresses" in (b or "") for b in res[0])
      and not any("strokes" in (b or "") for b in res[0]))

# ===========================================================================
# P4. body_truth emits it - only while the target is in the same room.
# ===========================================================================
reset()
place(nA, "behind", B)
t = truths()
check("P4a. body_truth: place / place_to / place_lying on the placed body",
      (t[A].get("place"), t[A].get("place_to"), t[A].get("place_lying"))
      == ("behind", B, False)
      and (t[A].get("facing"), t[A].get("facing_to")) == ("toward", B))
check("P4b. ...and nothing on the others", t[B].get("place") is None
      and t[B].get("place_to") is None and t[B].get("place_lying") is False
      and t[pid].get("place") is None)
check("P4c. ...the wire's pose carries the three fields",
      all(k in body_truth.wire_pose(t[A])
          for k in ("place", "place_to", "place_lying")))
main.character_locations[B] = ELSEWHERE
check("P4d. the target gone from the room: body_truth reads no placement",
      truths()[A].get("place") is None)
main.character_locations[B] = ROOM
check("P4e. ...back in the room it reads again (the book was not touched)",
      truths()[A].get("place") == "behind")

# The book drops the placement when the TARGET moves or changes.
reset()
place(nA, "behind", B)
pose_book.hold_floor(conn, B, ROOM, "stand", NOW)
place(nA, "behind", B)
main.character_locations[B] = ELSEWHERE
dropped = pose_book.drop_moved_floor_holds(conn, main.character_locations)
check("P4f. the target's floor hold dropped as he left: the placement aimed "
      "at him goes with it", B in dropped and placed(A)[0] is None)
main.character_locations[B] = ROOM
reset()
place(nA, "behind", B)
pose_book.release_on_move(conn, B, ELSEWHERE)
check("P4g. release_on_move: the target moved rooms, the placement dropped",
      placed(A)[0] is None)
reset()
place(nA, "behind", B)
pose_book.release_on_move(conn, B, ROOM)
check("P4h. ...but a 'move' within the same room spares it",
      placed(A)[0] == "behind")
reset()
place(nA, "behind", B)
pose_book.hold_floor(conn, B, ROOM, "stand", NOW)
check("P4i. the target's record REPLACED (hold_floor): the placement goes",
      placed(A)[0] is None)
reset()
place(nA, "behind", B)
pose_book.claim(conn, B, ROOM, BENCH, "sit", NOW, slot="a", src="act",
                assets=ASSETS)
check("P4j. ...and by a station claim", placed(A)[0] is None)
reset()
place(nA, "behind", B)
pose_book.release(conn, B)
check("P4k. ...and by a release", placed(A)[0] is None)
reset()
place(nA, "behind", B)
pose_book.clear_placements_to(conn, B)
check("P4l. clear_placements_to drops what points at him",
      placed(A)[0] is None)

# ===========================================================================
# P5. Refusals.
# ===========================================================================
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
r = place(nA, "behind", B)
check("P5a. A held in an embrace WITH B, place behind B (a same-named shift in "
      "the hold's context): it BECOMES the shift - act shift, place / "
      "place_to None, no placement written, the hold took from_behind "
      "held by B (the one stepped behind holds)",
      r.get("ok") and r.get("act") == "shift" and r.get("place") is None
      and r.get("place_to") is None and placed(A)[0] is None
      and (ie.pose_of(A) or {}).get("variant") == "from_behind"
      and (ie.pose_of(A) or {}).get("variant_by") == B
      and (ie.pose_of(A) or {}).get("moved_by") == A,
      {"result": {k: r.get(k) for k in ("ok", "act", "place", "place_to",
                                        "refusal", "lines")},
       "placed": placed(A), "pose": ie.pose_of(A)})
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
r = place(nA, "behind", pid)
check("P5a2. A held with B, place behind the LORD (no counterpart: he is not "
      "her partner): the hold ENDS through the proper path, then she is "
      "placed - one call, act place, the hold-end line first and the "
      "placement line last, the hold gone for both",
      r.get("ok") and r.get("act") == "place"
      and placed(A) == ("behind", pid, False)
      and not ie.pose_of(A) and not ie.pose_of(B)
      and len(r.get("lines") or []) >= 2
      and (r.get("lines") or [""])[-1]
      == bind_rules.place_line("behind", False, ANAME, PNAME)
      and bool((r.get("bind") or {}).get("pose_broken")),
      {"result": {k: r.get(k) for k in ("ok", "act", "place", "place_to",
                                        "refusal", "lines")},
       "placed": placed(A), "pose_A": ie.pose_of(A),
       "pose_B": ie.pose_of(B),
       "broken": (r.get("bind") or {}).get("pose_broken")})
reset()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
ie.set_pose_nature(A, "coupling")
r = place(nA, "behind", pid)
check("P5a3. a COUPLING + a place with no counterpart: refused 'held' "
      "(the finish / withdraw roll is never bypassed), the coupling stands, "
      "nothing written",
      refused(r, bind_rules.place_refusal("held"))
      and r.get("refusal") == "held" and bool(ie.pose_of(A))
      and placed(A)[0] is None,
      {"result": {k: r.get(k) for k in ("ok", "refused", "refusal",
                                        "narration")},
       "placed": placed(A), "pose_A": ie.pose_of(A)})
# An ARM hold (walking arm in arm) + a lying `front` (a turn of the back):
# the third refused-'held' case.
reset()
lie(pid, BED1, "a")
lie(A, BED1, "b")
ie._notes.setdefault(A, {})["follow"] = {"abreast": True, "t_cid": pid}
r = place(player, "front", A)
check("P5a4. an ARM hold lying together + a place front (turning the back "
      "on the arm): refused 'held', nothing written",
      r.get("refused") is True and r.get("refusal") == "held"
      and placed(pid)[0] is None,
      {"result": {k: r.get(k) for k in ("ok", "refused", "refusal",
                                        "narration")},
       "placed": placed(pid)})
ie._notes.pop(A, None)
ie.clear_held_poses()
reset()
main.character_locations[B] = ELSEWHERE
r = place(nA, "behind", B)
check("P5b. a target in another room: refused, nothing written",
      refused(r, "No one by that name stands within reach.")
      and placed(A)[0] is None and not rec(A))
main.character_locations[B] = ROOM
reset()
lie(B, BED1, "a")
r = place(nA, "beside", B)
check("P5c. B lies abed and A stands: refused (the Lie-beside offer is the "
      "consent door), A's body untouched",
      refused(r, "They lie abed, and you do not lie with them.")
      and placed(A)[0] is None and not rec(A))
reset()
lie(A, BED1, "a")
lie(B, BED2, "a")
r = place(nA, "beside", B)
check("P5d. both lie, but on different beds: refused, A still abed",
      refused(r) and placed(A)[0] is None
      and rec(A).get("verb") == "lie" and bool(rec(A).get("station")))

# ===========================================================================
# P6. LYING together.
# ===========================================================================
reset()
lie(A, BED1, "a")
lie(B, BED1, "b")
before = dict(rec(A))
r = place(nA, "beside", B)
check("P6a. both on one bed, beside: ok, lying, A stays in her slot",
      r.get("ok") and r.get("place_lying") is True
      and placed(A) == ("beside", B, True)
      and rec(A).get("station") == before.get("station")
      and rec(A).get("verb") == "lie"
      and r.get("lines") == [bind_rules.place_line("beside", True, ANAME,
                                                   BNAME)])
check("P6b. ...beside clears the facing", facing(A) == (None, None))
check("P6c. ...body_truth reads place_lying True",
      truths()[A].get("place_lying") is True
      and truths()[A].get("place") == "beside")
for do, want in (("front", "away"), ("behind", "toward")):
    reset()
    lie(A, BED1, "a")
    lie(B, BED1, "b")
    r = place(nA, do, B)
    check(f"P6d. two grown souls abed, {do}: ok, lying, facing {want}",
          r.get("ok") and placed(A) == (do, B, True)
          and facing(A) == (want, B) and rec(A).get("verb") == "lie")
# A sleeper the server laid on the bed (no verb at all) is lying too.
reset()
lie(A, BED1, "a")
pose_book.claim(conn, B, ROOM, BED1, None, NOW, slot="b", src="assigned",
                assets=ASSETS)
check("P6e. (setup) B's record has no verb at all",
      rec(B).get("verb") is None)
r = place(nA, "behind", B)
check("P6f. ...and still counts as lying: A lies behind her",
      r.get("ok") and placed(A) == ("behind", B, True))
# The bare floor: both LIE there.
reset()
pose_book.hold_floor(conn, A, ROOM, "lie", NOW, ground="floor")
pose_book.hold_floor(conn, B, ROOM, "lie", NOW, ground="floor")
r = place(nA, "beside", B)
check("P6g. both lying on the bare floor: lying beside, still on the floor",
      r.get("ok") and placed(A) == ("beside", B, True)
      and rec(A).get("verb") == "lie" and rec(A).get("ground") == "floor")
# Two who merely SIT on the floor do not lie: A rises.
reset()
pose_book.hold_floor(conn, A, ROOM, "sit", NOW, ground="floor")
pose_book.hold_floor(conn, B, ROOM, "sit", NOW, ground="floor")
r = place(nA, "beside", B)
check("P6h. two sitting on the floor are not lying: A rises and stands "
      "beside", r.get("ok") and placed(A) == ("beside", B, False)
      and rec(A).get("verb") == "stand")
# A lies, B stands: A rises.
reset()
lie(A, BED1, "a")
pose_book.hold_floor(conn, B, ROOM, "stand", NOW)
r = place(nA, "behind", B)
check("P6i. A abed and B on his feet: A rises (floor hold, no bed) and "
      "stands behind him",
      r.get("ok") and placed(A) == ("behind", B, False)
      and rec(A).get("verb") == "stand" and not rec(A).get("station"))

# THE MINOR FENCE: B a child. Lying front/behind refused; beside allowed.
_b_dob = rows("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": B})[0][0]
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
             {"id": B, "d": _today.replace(year=_today.year - 10, day=1)})
try:
    check("P6j. (setup) B is barred for romance", ce.romance_barred(conn, A, B))
    for do in ("front", "behind"):
        reset()
        lie(A, BED1, "a")
        lie(B, BED1, "b")
        r = place(nA, do, B)
        check(f"P6k. abed with a child, {do}: refused 'That is not for a "
              f"child.', A unmoved",
              refused(r, ce.BARRED_LINE.strip("*"))
              and placed(A)[0] is None and rec(A).get("verb") == "lie"
              and bool(rec(A).get("station")))
    reset()
    lie(A, BED1, "a")
    lie(B, BED1, "b")
    r = place(nA, "beside", B)
    check("P6l. ...beside a child on a shared bed is allowed (they already "
          "share it)", r.get("ok") and placed(A) == ("beside", B, True))
    reset()
    r = place(nA, "behind", B)
    check("P6m. STANDING behind a child is no romance: allowed",
          r.get("ok") and placed(A) == ("behind", B, False))
    # deed_menu: a lying speaker beside a barred soul is offered `beside`
    # alone; a standing one all three.
    def place_variants(menu):
        out = []
        for v in deed_menu.act_variants(menu):
            props = v.get("properties") or {}
            if (props.get("verb") or {}).get("const") == "place":
                out.append(v)
        return out

    reset()
    lie(A, BED1, "a")
    mlie = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                     locations=main.character_locations)
    pv = place_variants(mlie)
    check("P8a. a lying speaker with a child in the room: `place` offers "
          "`beside` alone",
          len(pv) == 1 and list(pv[0]["properties"]["do"]["enum"])
          == ["beside"] and mlie.get("place_dos") == ["beside"])
    reset()
    mstand = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                       locations=main.character_locations)
    check("P8b. a standing speaker is offered all three, in order",
          mstand.get("place_dos") == ["front", "behind", "beside"])
finally:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": B, "d": _b_dob})

# ===========================================================================
# P7. Clearing.
# ===========================================================================
reset()
place(nA, "behind", B)
pose_book.claim(conn, A, ROOM, BENCH, "sit", NOW, slot="a", src="act",
                assets=ASSETS)
check("P7a. the actor claiming a station clears her own placement",
      placed(A)[0] is None)
reset()
place(nA, "behind", B)
bind_gate.moved(conn, nA, "walk", NOW)
check("P7b. a walk (bind_gate.moved) clears it, held or not",
      placed(A)[0] is None)
reset()
pose_book.hold_floor(conn, A, ROOM, "stand", NOW)
place(nB, "front", A)
pose_book.set_place(conn, A, "beside", ROOM, NOW, pid)
check("P7c. (setup) B stands in front of A, A beside the lord",
      placed(B) == ("front", A, False) and placed(A) == ("beside", pid, False))
bind_gate.moved(conn, nA, "leave", NOW)
check("P7c. leaving the room clears hers and what was aimed at her",
      placed(A)[0] is None and placed(B)[0] is None)
reset()
place(nB, "beside", pid)
place(nA, "behind", B)
bind_gate.moved(conn, nA, "strike", NOW)
bind_gate.struck(conn, B, NOW)
check("P7d. a blow: the striker's and the struck soul's placements are "
      "cleared (bind_gate.moved strike + struck)",
      placed(A)[0] is None and placed(B)[0] is None)
reset()
place(nA, "front", pid)
res, out = tokens([{"verb": "slap", "target_cid": A}])
check("P7e. the lord's slap clears the struck soul's placement (the token "
      "path)", verdict(res, "slap", "done") and placed(A)[0] is None)
reset()
place(nA, "behind", B)
got = ie._begin_follow(conn, fort_id, A, ANAME,
                       {"is_player": True, "cid": pid, "name": PNAME},
                       main.character_locations, [], pid, None, NOW,
                       reason="probe", on_lost="brood")
check("P7f. falling in behind someone (idle_engine._begin_follow, the one "
      "door of every tail) clears the follower's placement",
      str(got).startswith("follow") and placed(A)[0] is None)
ie._notes.pop(A, None)

# The lord's own pose post (player_api.set_player_pose).
reset()
place(player, "behind", A)
check("P7g. (setup) the lord stands behind A", placed(pid)[0] == "behind")
player_api._clear_placement_if_moved(
    pid, {"x": 0.0, "z": 0.0, "ref": "R"}, 3.0, 0.0, "R")
check("P7h. a walk of his own moments after taking a place ends it (no "
      "grace: his staging walk posts with keep_place instead)",
      placed(pid)[0] is None)
place(player, "behind", A)
_bk = pose_book._load(conn)
_bk[pid]["place_at"] = time.time() - 600
pose_book._save(conn, _bk)
player_api._clear_placement_if_moved(
    pid, {"x": 0.0, "z": 0.0, "ref": "R"}, 0.1, 0.0, "R")
check("P7i. ...a post that moves him 0.1 m is no walk", placed(pid)[0]
      == "behind")
player_api._clear_placement_if_moved(
    pid, {"x": None, "z": None, "ref": "R"}, 5.0, 5.0, "R")
check("P7j. ...a first post (no stored position) is no walk",
      placed(pid)[0] == "behind")
player_api._clear_placement_if_moved(
    pid, {"x": 0.0, "z": 0.0, "ref": "R"}, 1.0, 0.0, "R")
check("P7k. ...a post > 0.3 m from the stored one, after the grace, clears "
      "his placement", placed(pid)[0] is None)

import inspect  # noqa: E402
check("P7l. /api/pose takes an optional `keep_place` (default off) and "
      "set_player_pose skips the walk-off clear when it is set (the client's "
      "own placement walk posts the meter on its way to the spot)",
      player_api.PoseBody().keep_place is False
      and player_api.PoseBody(keep_place=True).keep_place is True
      and "if not body.keep_place" in inspect.getsource(
          player_api.set_player_pose))

# ===========================================================================
# P8 (cont). The grammar and the executor.
# ===========================================================================
reset()
_m = deed_menu.build_deed_menu(conn, nA, ALL, None,
                               locations=main.character_locations)
B_AL = deed_menu.alias_for(_m, B)
PLAYER_AL = deed_menu.alias_for(_m, pid)
pvs = [v for v in deed_menu.act_variants(_m)
       if ((v.get("properties") or {}).get("verb") or {}).get("const")
       == "place"]
_tg = {(_m.get("alias") or {}).get(a, a)
       for a in (pvs[0]["properties"]["target"].get("enum") or [])} \
    if pvs else set()
check("P8c. the grammar: one `place` variant, do = front, behind, beside, "
      "over the souls within reach (B and the lord), every key required",
      len(pvs) == 1
      and list(pvs[0]["properties"]["do"]["enum"])
      == ["front", "behind", "beside"]
      and {B, pid} <= _tg and "do" in pvs[0]["required"]
      and "target" in pvs[0]["required"])
check("P8d. TOUCH_DOS no longer offers stroke: touch, peck, caress",
      deed_menu.TOUCH_DOS == ("touch", "peck", "caress")
      and deed_menu.touch_dos() == ["touch", "peck", "caress"]
      and deed_menu.touch_dos(barred=True) == ["touch", "peck"])
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
_mh = deed_menu.build_deed_menu(conn, nA, ALL, None,
                                locations=main.character_locations)
check("P8e. a HELD speaker is not offered `place` at all",
      _mh.get("place_dos") == []
      and not [v for v in deed_menu.act_variants(_mh)
               if ((v.get("properties") or {}).get("verb") or {}).get(
                   "const") == "place"])
ie.clear_held_poses()


def run_acts(menu, speaker, acts):
    return dax.execute_structured(conn, speaker, {"acts": acts}, menu)


got = [r for r in run_acts(_m, nA, [{"verb": "place", "do": "behind",
                                     "target": B_AL}])
       if r.get("kind") == "place"]
check("P8f. execute_structured parses a `place` act: kind place, do, the "
      "REAL target id",
      len(got) == 1 and got[0].get("ok") is True
      and got[0].get("do") == "behind" and got[0].get("target_id") == B)
check("P8g. ...an unknown `do` and an unknown target are dropped",
      not [r for r in run_acts(_m, nA, [
          {"verb": "place", "do": "above", "target": B_AL},
          {"verb": "place", "do": "behind", "target": "zz99"}])
          if r.get("kind") == "place"])
_mn = dict(_m)
_mn["place_dos"] = ["beside"]
check("P8h. ...and a `do` the menu did not offer (a lying speaker's "
      "front) is dropped by the executor's second fence",
      not [r for r in run_acts(_mn, nA, [{"verb": "place", "do": "front",
                                          "target": B_AL}])
           if r.get("kind") == "place"]
      and [r for r in run_acts(_mn, nA, [{"verb": "place", "do": "beside",
                                          "target": B_AL}])
           if r.get("kind") == "place"])
got = [r for r in run_acts(_m, nA, [{"verb": "touch", "target": B_AL,
                                     "do": "stroke"}])
       if r.get("kind") == "contact"]
check("P8i. a structured touch with do=stroke is read as the caress",
      len(got) == 1 and got[0].get("verb") == "caress")
got = [r for r in dax.execute_actions(
    conn, nA, [f"stroke {BNAME}"], {BNAME: B, "player": pid})
    if r.get("kind") == "contact"]
check("P8j. a bracketed [stroke X] is read as the caress too",
      len(got) == 1 and got[0].get("verb") == "caress")

# ===========================================================================
# P9. The real turn.
# ===========================================================================


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye, my lord."):
    return {"thought": "t", "acts": list(acts), "speech": speech,
            "beat": "", "feelings": [], "mood": None, "voice": "normal",
            "leave_room": False, "order": None, "resolve": None,
            "order_response": None, "note_to_self": None,
            "stated_facts": {}, "change_clothing": None}


def turn(reply, winner=nA):
    return parley_turn.resolve_turn(
        main, conn, _Fake(reply), player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Well?", trade_side_effects=False,
        full_brackets=True, sniff_acts=False, tag="probe")


def fresh_talk():
    reset()
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = _when.Transcript()
    main.session_history.append((PNAME, "Come here."))
    main.witnessed_history = _when.WitnessBook()


def in_record(text):
    return sum(str(t).count(text) for _s, t in main.session_history)


PLACE_B = {"verb": "place", "do": "behind", "target": B_AL}
fresh_talk()
t9 = turn(structured(acts=[PLACE_B]))
_ltxt = f"{ANAME} steps behind {BNAME}."
check("P9a. the turn payload carries place: {cid, do, to, place_lying}",
      t9.get("place") == {"cid": A, "do": "behind", "to": B,
                          "place_lying": False})
check("P9b. ...the record is written: A behind B, facing toward",
      placed(A) == ("behind", B, False) and facing(A) == ("toward", B)
      and (t9.get("facing") or {}).get("facing") == "toward")
check("P9c. ...the deed rides the box ONCE and the record ONCE",
      len([d for d in t9.get("deeds") or []
           if d.get("style") == "done" and _ltxt in (d.get("text") or "")])
      == 1 and in_record(_ltxt) == 1)
fresh_talk()
t9 = turn(structured(acts=[{"verb": "place", "do": "beside",
                            "target": PLAYER_AL}]))
check("P9d. beside the lord: payload place beside, facing None",
      (t9.get("place") or {}).get("do") == "beside"
      and (t9.get("place") or {}).get("to") == pid
      and t9.get("facing") is None)
fresh_talk()
ie.begin_pose(conn, "embrace", [A, B], NOW, main.character_locations)
t9 = turn(structured(acts=[PLACE_B]))
check("P9e. a HELD speaker's place act does nothing: no payload, no record, "
      "no deed", t9.get("place") is None and placed(A)[0] is None
      and in_record(_ltxt) == 0)
ie.clear_held_poses()
# An approach AFTER a placement ends it; both in one turn, the placement wins.
fresh_talk()
place(nA, "behind", B)
t9 = turn(structured(acts=[{"verb": "approach", "target": PLAYER_AL}]))
# GROUNDING (2026-11-10): an approach now ENDS before the one she stepped to
# (the placement `place` front writes), so the old placement goes and the new
# one is hers: before the lord, no longer behind B.
check("P9f. an NPC's approach (a walk) clears her standing placement - and "
      "ends standing before the one she stepped to",
      placed(A) == ("front", pid, False))
fresh_talk()
t9 = turn(structured(acts=[{"verb": "approach", "target": PLAYER_AL},
                           PLACE_B]))
check("P9g. approach + place in one turn: the placement stands, the walk is "
      "superseded", placed(A) == ("behind", B, False)
      and t9.get("move_to") != "approach")
fresh_talk()
t9 = turn(structured(acts=[PLACE_B,
                           {"verb": "approach", "target": PLAYER_AL}]))
check("P9h. ...in either order", placed(A) == ("behind", B, False))

# ---------------------------------------------------------------------------
reset()
ie.clear_held_poses()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
