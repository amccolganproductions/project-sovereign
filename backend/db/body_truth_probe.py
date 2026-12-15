"""
Body-truth probe — the words and the wisp read ONE answer (db/body_truth).

THE BUG THIS PINS (playtest 2026-09-26)
---------------------------------------
An NPC's wisp lay on a bed while her parley text said she stood (and the
reverse), and a soul lying on one bed walked to ANOTHER bed and lay down
again. Causes: the turn's `pose` carried a bare asset id (the client always
found slot `:a`); a restated [lie on the bed] was a fresh claim every turn,
re-resolved by word overlap onto whichever bed came first; a mid-scene stance
masked the book in the prompt only; a chosen [stand] was simply released, so
the next room read sat her straight back down by her schedule.

THE LAWS
--------
1. /api/room's `pose` and the prompt's YOUR BODY line agree — for a seated, a
   lying, a bed-sharing (slot :b) and a standing soul.
2. A repeated same lie on the same bed is a NO-OP: binding unchanged, no
   second deed line in anyone's eyeshot, no minute billed.
3. Lying on a DIFFERENT bed releases the first (claim reports `moved_from`),
   and a restated generic "[lie on the bed]" keeps her on her own bed.
4. Slot :b round-trips: claim -> body_truth -> the act's and the turn's
   wire `station_id`, and `sharing` names the other half of the bed.
5. A furniture act clears a stale [approach]/[withdraw] stance — the scene's
   own map and the player-parley globals.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe body_truth_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import act_engine      # noqa: E402
import parley_session  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import act_match, body_truth, pose_book  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db.ages import is_infant      # noqa: E402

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


conn = main.conn

# ---------------------------------------------------------------------------
# The stage: the player's keep, four grown souls, and furniture we own.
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
check("the player stands in a keep room", bool(ROOM))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


souls = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id")
    if _grown(r[2])][:4]
A, B, C, D = (s[0] for s in souls)
NAME = {s[0]: s[1] for s in souls}
for _cid in (A, B, C, D):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, C, D, pid):
    pose_book.release(conn, _cid)
main.parley_stances.clear()
main.parley_poses.clear()

_made = [0]


def furnish(name):
    """A real AssetPoint in the room — /api/room and the prompt resolve the
    room's OWN assets, so a synthetic dict would never reach them."""
    _made[0] += 1
    aid = f"loc_bodytruthprobe_{_made[0]:02d}"
    probe_fixtures.create_cypher(conn,
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "n": name, "x": float(_made[0]),
         "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
                 "CREATE (r)-[:CONTAINS]->(a)", {"r": ROOM, "a": aid})
    return aid


BED1 = furnish("Probe Bed")
BED2 = furnish("Probe Bed")      # the SAME name: a word-overlap tie
BENCH = furnish("Probe Bench")
STOOL = furnish("Probe Stool")


def asset(aid):
    return next(a for a in act_engine.affordances_for(conn, ROOM)["assets"]
                if a["id"] == aid)


def soul(cid):
    return {"id": cid, "name": NAME[cid], "roles": []}


def act(cid, verb, aid=None, sess=None):
    return act_engine.perform_act(
        conn, soul(cid), verb, target=asset(aid) if aid else None,
        in_parley=True, source="bracket", sess=sess)


def rec(cid):
    return pose_book.get(conn, cid, de.now_abs(conn))


def deed_lines():
    return sum(len(v) for v in (main.witnessed_history or {}).values())


def clock():
    return rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]


# ---------------------------------------------------------------------------
# Set the bodies: A on the bench, B and C sharing bed 1, D on his feet.
# ---------------------------------------------------------------------------
rA = act(A, "sit", BENCH)
rB = act(B, "lie", BED1)
rC = act(C, "lie", BED1)
rD = act(D, "stand")
check("all four acts land", all(r.get("ok") for r in (rA, rB, rC, rD)))
check("B took slot :a, C squeezed in on :b",
      (rec(B) or {}).get("station") == f"{BED1}:a"
      and (rec(C) or {}).get("station") == f"{BED1}:b")

# ---------------------------------------------------------------------------
# 4. Slot :b round-trips (before anything moves).
# ---------------------------------------------------------------------------
check("the act's wire pose names the slot it booked (:b)",
      (rC.get("pose") or {}).get("station_id") == f"{BED1}:b"
      and (rC.get("pose") or {}).get("slot") == "b"
      and (rC.get("pose") or {}).get("asset_id") == BED1)
tC = body_truth.body_truth(conn, C, None, M=main, is_player=False)
check("body_truth reads C on bed 1 slot :b, lying",
      tC and tC["station_id"] == f"{BED1}:b" and tC["slot"] == "b"
      and tC["posture"] == "rest" and tC["verb"] == "lie")
check("sharing: C's truth names B, the other half of the bed",
      tC and tC["sharing"] == [B])
check("the turn's wire pose (body_truth.wire_pose) keeps :b and drops the "
      "prompt dict",
      (body_truth.wire_pose(tC) or {}).get("station_id") == f"{BED1}:b"
      and "state" not in (body_truth.wire_pose(tC) or {}))

# ---------------------------------------------------------------------------
# 1. The roster and the prompt say the same body.
# ---------------------------------------------------------------------------
payload = main.get_room_details()
by_id = {n["id"]: n for n in payload.get("npcs") or []}
check("all four stand in the roster", all(c in by_id for c in (A, B, C, D)))


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]


_CANNED = ('{"thought": "", "action": "", "speech": "Aye.", '
           '"stated_facts": [], "change_clothing": null, "whisper": false, '
           '"transition_to_passive": false, "leave_room": false, '
           '"approve_join": null, "move_to": "none"}')


class _Fake:
    def __init__(self):
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(_CANNED)
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


player, npcs = main.fetch_characters(conn)


def own_body_line(cid):
    npc = next((n for n in npcs if n["id"] == cid), None)
    if npc is None:
        return ""
    fake = _Fake()
    try:
        main.run_dialogue_generation(fake, npc, [], conn, [player] + npcs)
    except Exception as exc:
        print(f"[probe] dialogue build for {cid} raised: {exc}")
        return ""
    if not fake.calls:
        return ""
    msgs = fake.calls[-1]["messages"]
    userm = next((m["content"] for m in msgs if m["role"] == "user"), "")
    # The header's exact text and the sentence after the phrase were
    # reworded in the 2026-11-10 shortening ("you are " and ". This is a ..."
    # went); the CONCEPT is the phrase between the header and its next sentence.
    seg = userm.split("YOUR BODY RIGHT NOW — ", 1)
    return seg[1].split(". ", 1)[0] if len(seg) > 1 else ""


WANT = {
    A: ("seat", f"{BENCH}:", "seated on the probe bench"),
    B: ("rest", f"{BED1}:a", "lying on the probe bed"),
    C: ("rest", f"{BED1}:b", "lying on the probe bed"),
    D: ("stand", None, "standing"),
}
for cid, (kind, sid, phrase) in WANT.items():
    rp = (by_id.get(cid) or {}).get("pose") or {}
    line = own_body_line(cid)
    tag = {A: "seated", B: "lying", C: "bed-sharing :b", D: "standing"}[cid]
    check(f"{tag}: roster kind is {kind}", rp.get("kind") == kind)
    if sid is None:
        check(f"{tag}: roster names no furnishing", rp.get("station_id") is None)
    elif sid.endswith(":"):
        check(f"{tag}: roster names the bench, slot-qualified",
              str(rp.get("station_id") or "").startswith(sid))
    else:
        check(f"{tag}: roster station_id is {sid.split('_')[-1]}",
              rp.get("station_id") == sid)
    check(f"{tag}: prompt body says '{phrase}' (got {line!r})",
          line.startswith(phrase))
check("standing: D's hold is the BOOK's (bound), not a schedule guess — "
      "the room read did not sit him back down",
      ((by_id.get(D) or {}).get("pose") or {}).get("source") == "bound"
      and (rec(D) or {}).get("verb") == "stand")
check("bed-sharing: the roster's `sharing` names the other half",
      ((by_id.get(B) or {}).get("pose") or {}).get("sharing") == [C]
      and ((by_id.get(C) or {}).get("pose") or {}).get("sharing") == [B])

# ---------------------------------------------------------------------------
# 2. A repeated same lie on the same bed is a no-op.
# ---------------------------------------------------------------------------
_before_rec = dict(rec(C) or {})
_before_lines = deed_lines()
_before_clock = clock()
rC2 = act(C, "lie", BED1)
check("the repeat succeeds as a no-op", rC2.get("ok") is True
      and rC2.get("note") == "already_posed")
check("...binding unchanged (same station, same since)",
      (rec(C) or {}).get("station") == _before_rec.get("station")
      and (rec(C) or {}).get("since") == _before_rec.get("since"))
check("...no second deed line in anyone's eyeshot",
      rC2.get("history_line") is None and deed_lines() == _before_lines)
check("...no minute billed", rC2.get("minutes") == 0
      and clock() == _before_clock)
check("...and the pose it echoes still names :b",
      (rC2.get("pose") or {}).get("station_id") == f"{BED1}:b"
      and (rC2.get("pose") or {}).get("noop") is True)
check("a restated stand is a no-op too",
      act(D, "stand").get("note") == "already_posed")

# ---------------------------------------------------------------------------
# 3. Lie on a DIFFERENT bed: the first is released, and a restatement sticks.
# ---------------------------------------------------------------------------
_c_move = pose_book.claim(conn, B, ROOM, asset(BED2), "lie", de.now_abs(conn),
                          assets=act_engine.affordances_for(conn, ROOM)["assets"])
check("claim reports the binding it replaced", _c_move.get("ok")
      and _c_move.get("moved_from") == f"{BED1}:a"
      and _c_move.get("station") == f"{BED2}:a")
_occ = pose_book.occupants(conn, ROOM, de.now_abs(conn))
check("bed 1 no longer holds B", B not in [c for c, _s in _occ.get(BED1, [])])
check("bed 2 holds B", B in [c for c, _s in _occ.get(BED2, [])])
# A generic bracket on HER bed, a different verb, with the near half now
# FREE: she keeps her own half (claim alone would hand her :a).
check("bed 1's near half is free", all(s != "a" for _c, s in _occ.get(BED1, [])))
rC3 = act(C, "sit", BED1)
check("[sit on the bed] from slot :b keeps :b with :a free, and changes "
      "the verb", rC3.get("ok") and (rec(C) or {}).get("station") == f"{BED1}:b"
      and (rec(C) or {}).get("verb") == "sit"
      and (rC3.get("pose") or {}).get("station_id") == f"{BED1}:b")
act(C, "lie", BED1)
# Through the act lane too: B back to bed 1 is a narrated move.
_lines0 = deed_lines()
rB2 = act(B, "lie", BED1)
check("the act lane moves B back to bed 1 with a deed line",
      rB2.get("ok") and rB2.get("note") is None
      and (rec(B) or {}).get("station", "").startswith(BED1)
      and rB2.get("history_line"))
check("...and bed 2 is empty again",
      B not in [c for c, _s in pose_book.occupants(
          conn, ROOM, de.now_abs(conn)).get(BED2, [])])
act(B, "lie", BED2)
_assets = act_engine.affordances_for(conn, ROOM)["assets"]
_ordered = [a for a in _assets if a["id"] == BED1] \
    + [a for a in _assets if a["id"] != BED1]
_naive = act_match.resolve_asset("the probe bed", _ordered, want_stance="rest")
_sticky = act_match.resolve_asset(
    "the probe bed", act_engine.held_first(conn, B, _ordered),
    want_stance="rest")
check("the tie is real: first-in-list wins without held_first",
      (_naive or {}).get("id") == BED1)
check("held_first keeps a restated [lie on the probe bed] on HER bed",
      (_sticky or {}).get("id") == BED2)
check("...and so it is a no-op, not a walk across the room",
      act_engine.perform_act(conn, soul(B), "lie", target=_sticky,
                             in_parley=True, source="bracket")
      .get("note") == "already_posed")

# ---------------------------------------------------------------------------
# 5. A furniture act clears a stale stance.
# ---------------------------------------------------------------------------
# What parley_turn's stance record does for an [approach]: the stance, her
# acted pose dropped, and a floor hold in the book.
main.parley_stances[A] = "approach"
main.parley_poses.pop(A, None)
pose_book.hold_floor(conn, A, ROOM, "stand", de.now_abs(conn), src="bracket")
tA_masked = body_truth.body_truth(conn, A, None, M=main, is_player=False)
check("a stance masks the book (the newer word): A reads standing",
      tA_masked and tA_masked["source"] == "stance"
      and tA_masked["posture"] == "stand")
act(A, "sit", STOOL)
check("the furniture act cleared the global stance",
      A not in main.parley_stances)
tA = body_truth.body_truth(conn, A, None, M=main, is_player=False)
check("...and the book answers again: seated on the stool",
      tA and tA["source"] == "bound" and tA["posture"] == "seat"
      and tA["station_id"] == STOOL
      and tA["state"]["phrase"].startswith("seated on the probe stool"))
bg = parley_session.NpcParley([A, B])
bg.stances[A] = "door"
main.parley_stances[A] = "approach"
act(A, "sit", BENCH, sess=bg)
check("in a background scene: the scene's stance AND the global fallback "
      "are both cleared", A not in bg.stances
      and A not in main.parley_stances)

for _cid in (A, B, C, D):
    pose_book.release(conn, _cid)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
