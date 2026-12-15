"""Hold persist probe — a hold's lifecycle, its save/load, and the order of
a turn that accepts a hold AND moves the body (plans/intimate-poses.md,
review decision 1 and corrections 7-8; phase A2).

THE LAW THIS PINS
-----------------
  1. A HOLD AND A PLACEMENT NEVER SHARE A BODY. A hold beginning clears both
     bodies' placements and every placement aimed at either; a hold ending
     (end_pose, clear_held_poses, handshake.release, the pulse's break) leaves
     neither body with one. Placements of strangers are left alone.
  2. HOLDS SURVIVE A SAVE, WITH THEIR SCENE. idle_engine.snapshot_holds writes
     each hold once per pair (verb, nature, variant, variant_by, moved_by,
     partners, room, the lap, the furnishing it rides); scene_company carries
     them; restore_holds puts one back ONLY while it is still true — both
     alive, both in the room it was held in, the verb a legal bind, the shape
     allowed in that nature, the furnishing still theirs, its scene itself
     restored. Else it is dropped with `[hold] restore dropped: <reason>`.
  3. ACCEPT FIRST. A turn that accepts a hold (reply_to_offer accept / the
     player's `take`) AND moves the body (kneel ...) BEGINS the hold before
     the posture runs, so the posture goes through the bind table: a tender
     embrace + kneel -> the waist; an intimate one -> kneel_before_standing.
     The probe drives the real parley_turn.resolve_turn and the real
     main._execute_player_tokens — no reimplementation of the order.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe hold_persist_probe
"""
import contextlib
import copy
import io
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
import parley_turn     # noqa: E402
from db import pose_book             # noqa: E402
from db import handshake as hs       # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import scene_company as sc   # noqa: E402
from db import noble_travel          # noqa: E402
from db.ages import is_infant        # noqa: E402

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
# The stage: the player's keep room, three grown souls, a bench.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a keep room", bool(ROOM))
OTHER = next((r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
    "RETURN r.id ORDER BY r.id", {"r": ROOM})), "loc_elsewhere_probe")

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


_grown_all = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _grown(r[2])]
A, B, C = (s[0] for s in _grown_all[:3])
for _cid in (A, B, C):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, C, pid):
    pose_book.release(conn, _cid)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}
_names = {r[0]: r[1] for r in _grown_all}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": _names.get(cid, cid),
                              "roles": [], "role_desc": "someone"}


npcA, npcB, npcC = _npc(A), _npc(B), _npc(C)
NPCS = [npcA, npcB, npcC]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS

BENCH = {"id": "loc_holdpersistprobe_bench", "name": "Probe Bench"}


def now():
    return de.now_abs(conn)


def reset(members=(A,)):
    ie.clear_held_poses()
    for _c in (A, B, C):
        ie._notes.pop(_c, None)
    for _c in (A, B, C, pid):
        pose_book.release(conn, _c)
        main.character_locations[_c] = ROOM
    conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.intimacy_begun_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def plant_placements():
    """Floors first (a fresh floor hold drops placements aimed at its body),
    then: A in front of the lord, the lord beside A, B behind A, C beside B."""
    for c in (pid, A, B, C):
        pose_book.hold_floor(conn, c, ROOM, "stand", now())
    pose_book.set_place(conn, A, "front", ROOM, now(), pid)
    pose_book.set_place(conn, pid, "beside", ROOM, now(), A)
    pose_book.set_place(conn, B, "behind", ROOM, now(), A)
    pose_book.set_place(conn, C, "beside", ROOM, now(), B)


def placed(cid):
    return pose_book.place_of(pose_book._load(conn).get(cid))[0]


def entries(cid):
    return {k: v for k, v in (ie._held_poses.get(cid) or {}).items()
            if k != "changed_real"}


def captured(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        res = fn(*a, **kw)
    return res, buf.getvalue()


# ===========================================================================
# H1. A hold beginning clears placements: both bodies', and any aimed at them.
# ===========================================================================
reset()
plant_placements()
check("H1a. the placements stand before the hold",
      placed(A) == "front" and placed(pid) == "beside"
      and placed(B) == "behind" and placed(C) == "beside")
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
check("H1b. a hold begins: the lord's and her own placement are gone",
      placed(pid) is None and placed(A) is None)
check("H1c. ...and the one aimed AT her (B behind A) is gone too",
      placed(B) is None)
check("H1d. ...a stranger's placement (C beside B) is left alone",
      placed(C) == "beside")
check("H1e. ...and the hold itself is made", ie.pose_of(A) is not None)

# ===========================================================================
# H2. A hold ending leaves neither body with a placement (every teardown).
# ===========================================================================
for label, ender in (
    ("end_pose", lambda: ie.end_pose(conn, A, now(), reason="probe")),
    ("clear_held_poses(conn=)", lambda: ie.clear_held_poses(conn=conn)),
    ("handshake.release",
     lambda: hs.release(conn, pid, now(), player_id=pid)),
    ("the pulse's walk-apart break",
     lambda: ie._advance_poses(
         conn, fort_id, dict(main.character_locations, **{A: OTHER}), [],
         pid, [], now())),
):
    reset()
    ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
    plant_placements()          # placements leaked in during the hold
    ender()
    check(f"H2. {label}: the hold is over", ie.pose_of(A) is None
          and ie.pose_of(pid) is None)
    check(f"H2. {label}: neither body (nor anyone aimed at them) is left "
          f"placed",
          placed(pid) is None and placed(A) is None and placed(B) is None)
    check(f"H2. {label}: a stranger's placement is left alone",
          placed(C) == "beside")

# clear_held_poses WITHOUT a conn keeps its old meaning: memory only.
reset()
ie.begin_pose(conn, "kiss", [pid, A], now(), main.character_locations)
plant_placements()
ie.clear_held_poses()
check("H2b. clear_held_poses() with no conn empties memory and touches no "
      "book", not ie._held_poses and placed(A) == "front")

# ===========================================================================
# H3. Snapshot -> clear memory -> restore: the entry comes back identical.
# ===========================================================================
LOC = {pid: ROOM, A: ROOM}
SCENE = {pid, A}


def roundtrip(label, build):
    """build() makes the hold(s); the snapshot goes through JSON (the store
    is JSON on GameState), memory is wiped, restore must give the same
    entries back."""
    reset()
    build()
    before = {c: entries(c) for c in (pid, A)}
    snap = json.loads(json.dumps(ie.snapshot_holds(conn, now())))
    check(f"H3. {label}: snapshot once per pair", len(snap) == 1)
    ie.clear_held_poses()
    restored, out = captured(
        ie.restore_holds, conn, snap, now_min=now(), locations=LOC,
        scene=SCENE, alive={pid, A})
    after = {c: entries(c) for c in (pid, A)}
    check(f"H3. {label}: restored, identical entries on both bodies",
          len(restored) == 1 and before == after and bool(after[A]))
    check(f"H3. {label}: the restored line is printed",
          "[hold] restored:" in out and "between" in out)
    return snap[0], after


def _from_behind():
    ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
    ie.set_pose_variant(A, "from_behind", by=A, moved=pid)


s1, a1 = roundtrip("embrace + from_behind", _from_behind)
check("H3a. moved_by (the mover) and variant_by (the role) both ride",
      s1.get("moved_by") == pid and s1.get("variant_by") == A
      and a1[A].get("moved_by") == pid and a1[A].get("variant_by") == A
      and a1[A].get("variant") == "from_behind")


def _intimate_kneel():
    ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
    ie.set_pose_nature(A, "intimate")
    ie.set_pose_variant(A, "kneel_before_standing", by=A, moved=A)


s2, a2 = roundtrip("intimate + kneel_before_standing", _intimate_kneel)
check("H3b. the nature rides and the intimate shape is allowed back",
      s2.get("nature") == "intimate" and a2[A].get("nature") == "intimate"
      and a2[A].get("variant") == "kneel_before_standing")


def _lap_on_bench():
    ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
    pose_book.claim(conn, pid, ROOM, BENCH, "sit", now(), slot="a",
                    src="act", assets=[BENCH])
    ie.set_pose_variant(A, "lap_sideways", by=pid, on={A: pid}, moved=A)


s3, a3 = roundtrip("a lap on a bench", _lap_on_bench)
check("H3c. the lap and the furnishing it rides are recorded and kept",
      s3.get("on") == {A: pid} and a3[A].get("on") == pid
      and a3[pid].get("on") is None
      and (s3.get("rides") or {}).get(pid, {}).get("station"))

# A plain hold: variant None, nothing extra.
s4, a4 = roundtrip("a plain kiss", lambda: ie.begin_pose(
    conn, "kiss", [A, pid], now(), main.character_locations))
check("H3d. a plain hold carries no shape", s4.get("variant") is None
      and a4[A].get("variant") is None and a4[A].get("moved_by") is None)

# Restoring clears both bodies' placements (the hold is the one owner).
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
snap = json.loads(json.dumps(ie.snapshot_holds(conn, now())))
ie.clear_held_poses()
plant_placements()
captured(ie.restore_holds, conn, snap, now_min=now(), locations=LOC,
         scene=SCENE, alive={pid, A})
check("H3e. a restored hold clears both bodies' placements",
      ie.pose_of(A) is not None and placed(pid) is None
      and placed(A) is None and placed(B) is None)

# ===========================================================================
# H4. Restored only when valid; invalid -> dropped with a printed reason.
# ===========================================================================
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
BASE = json.loads(json.dumps(ie.snapshot_holds(conn, now())))
ie.clear_held_poses()


def drop_case(label, mutate=None, reason=None, locations=None, scene=None,
              alive=None, before=None):
    reset()
    if before:
        before()
    snap = copy.deepcopy(BASE)
    if mutate:
        mutate(snap[0])
    held_before = dict(ie._held_poses)
    restored, out = captured(
        ie.restore_holds, conn, snap, now_min=now(),
        locations=locations if locations is not None else LOC,
        scene=scene if scene is not None else SCENE,
        alive=alive if alive is not None else {pid, A})
    check(f"H4. {label}: nothing restored", restored == []
          and dict(ie._held_poses) == held_before)
    check(f"H4. {label}: `[hold] restore dropped` is printed"
          + (f" ({reason})" if reason else ""),
          "[hold] restore dropped:" in out
          and (reason is None or reason in out))


drop_case("the partner moved rooms", locations={pid: ROOM, A: OTHER},
          reason="is not in")
drop_case("the lord moved rooms", locations={pid: OTHER, A: ROOM},
          reason="is not in")
drop_case("the scene was not restored (partner not in it)",
          scene={pid}, reason="scene not restored")
drop_case("a partner is dead", alive={pid}, reason="not alive")
drop_case("the verb is no bind (hug)",
          mutate=lambda h: h.update(verb="hug"), reason="not a held bind")
drop_case("arm-in-arm is not a hold",
          mutate=lambda h: h.update(verb="arm"), reason="not a held bind")
drop_case("an unknown shape",
          mutate=lambda h: h.update(variant="levitate", variant_by=A),
          reason="unknown")
drop_case("a tender hold with an intimate-only shape",
          mutate=lambda h: h.update(variant="kneel_before_standing",
                                    variant_by=A, nature="tender"),
          reason="not allowed")
drop_case("an unknown nature",
          mutate=lambda h: h.update(nature="weird"), reason="unknown")
drop_case("a shape owned by a stranger",
          mutate=lambda h: h.update(variant="waist", variant_by=B),
          reason="no owner")
drop_case("a mover who is not of the pair",
          mutate=lambda h: h.update(moved_by=B), reason="not one of the pair")
drop_case("no pair at all", mutate=lambda h: h.update(partners=[pid]),
          reason="no pair")
drop_case("no room recorded", mutate=lambda h: h.update(room=""),
          reason="no room")


def _ride_gone(h):
    h.update(rides={pid: {"station": "loc_gone_bench:a", "slot": "a",
                          "verb": "sit"}})


drop_case("the furnishing it rode is no longer theirs", mutate=_ride_gone,
          reason="no longer rides")

# Already holding: restore never doubles a live hold.
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
live = {c: entries(c) for c in (pid, A)}
restored, out = captured(ie.restore_holds, conn, copy.deepcopy(BASE),
                         now_min=now(), locations=LOC, scene=SCENE,
                         alive={pid, A})
check("H4. a body already holding: the live hold is kept, the save dropped",
      restored == [] and live == {c: entries(c) for c in (pid, A)}
      and "already holds" in out)

# A hold restored, then a malformed entry among good ones: only it is lost.
reset()
restored, out = captured(
    ie.restore_holds, conn, [None, copy.deepcopy(BASE[0])], now_min=now(),
    locations=LOC, scene=SCENE, alive={pid, A})
check("H4. one malformed entry does not cost the good one",
      len(restored) == 1 and ie.pose_of(A) is not None
      and "malformed" in out)
reset()

# ===========================================================================
# H5. The scene_company path: the hold rides the company and returns WITH it.
# ===========================================================================


def save_company(holds, parley=(A,), room=None):
    return sc.snapshot_scene_company(
        room or ROOM, {pid, *parley}, {}, pid, now(),
        character_locations={pid: ROOM, A: ROOM, B: ROOM},
        conn=conn, holds=holds)


def store(raw):
    conn.execute("MATCH (g:GameState) SET g.scene_company = $v",
                 {"v": raw or ""})


def reload_company(room=None):
    """The boot/load door: the one restore_into main.py calls."""
    locs, members, turns = {}, set(), {}
    (out), printed = captured(
        sc.restore_into, conn, pid, room or ROOM, locs, members, turns, ie,
        session_history=[], character_moods={}, parley_stances={},
        parley_poses={}, parley_entry_reason={}, main_module=None,
        parley_votes={})
    sc.pop_restored_company()
    return members, printed


reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
ie.set_pose_variant(A, "from_behind", by=A, moved=pid)
want = {c: entries(c) for c in (pid, A)}
raw = save_company(ie.snapshot_holds(conn, now()))
saved = json.loads(raw)
check("H5a. the company snapshot carries the hold, once",
      len(saved.get("holds") or []) == 1
      and saved["holds"][0].get("moved_by") == pid)
store(raw)
ie.clear_held_poses()
members, printed = reload_company()
check("H5b. restore_into brings the hold back with its talk, identical",
      A in members and {c: entries(c) for c in (pid, A)} == want
      and "[hold] restored:" in printed)
store("")

# No talk to belong to: the hold is not saved (it ends with its scene).
reset()
ie.begin_pose(conn, "embrace", [pid, B], now(), main.character_locations)
raw = save_company(ie.snapshot_holds(conn, now()), parley=(A,))
check("H5c. a hold whose partner is NOT in the saved talk is never written "
      "(no orphan)", "holds" not in json.loads(raw))
raw = save_company(ie.snapshot_holds(conn, now()), parley=())
check("H5d. ...nor is one saved when no talk is open",
      raw is None or "holds" not in json.loads(raw))

# Old saves: no `holds` key restores none and does not stumble.
reset()
store(json.dumps({"room": ROOM, "parley": [A], "follow": {}, "present": [A],
                  "saved_min": now()}))
members, printed = reload_company()
check("H5e. an old save with no holds restores none",
      A in members and not ie._held_poses)
store("")

# Tampered: the talk was not restored (no parley), yet a hold rides: dropped.
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
tam = json.loads(save_company(ie.snapshot_holds(conn, now())))
tam["parley"], tam["present"] = [], []
ie.clear_held_poses()
store(json.dumps(tam))
members, printed = reload_company()
check("H5f. a hold whose scene was not restored comes back to nobody",
      not ie._held_poses and "[hold] restore dropped:" in printed
      and "scene not restored" in printed)
store("")

# Dead partner at load: the talk may come back; the hold does not.
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
tam = json.loads(save_company(ie.snapshot_holds(conn, now())))
tam["parley"] = [A]
tam["holds"][0]["partners"] = [pid, "ch_00000000_gone"]
ie.clear_held_poses()
store(json.dumps(tam))
members, printed = reload_company()
check("H5g. a hold naming someone not in the restored talk is dropped",
      not ie._held_poses and "[hold] restore dropped:" in printed)
store("")

# The lord is in another room at load: nothing of the company returns.
reset()
ie.begin_pose(conn, "embrace", [pid, A], now(), main.character_locations)
raw = save_company(ie.snapshot_holds(conn, now()))
ie.clear_held_poses()
store(raw)
members, printed = reload_company(room=OTHER)
check("H5h. the company's room is not the lord's now: the hold is dropped",
      not ie._held_poses and "[hold] restore dropped:" in printed)
store("")
reset()

# ===========================================================================
# H6. ACCEPT FIRST — through the real turn and the real token executor.
# ===========================================================================
import act_engine as _act_engine  # noqa: E402  (the module parley_turn calls)


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class BadRequestError(Exception):
    """Named like the OpenAI client's 400 (deed_channel_probe's): a server
    that refuses the schema, so the turn rides the json_object fallback."""


class _Fake:
    def __init__(self, *replies, refuse_schema=False):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                if refuse_schema and (kw.get("response_format") or {}).get(
                        "type") == "json_schema":
                    raise BadRequestError("failed to parse grammar")
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), speech="Aye.", beat="", reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": speech, "beat": beat,
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def player_reach(verb):
    return {"verb": verb, "target_cid": A, "target_name": npcA["name"],
            "actor_cid": pid, "actor_name": player["name"]}


def npc_turn(fake, reach=None):
    return parley_turn.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, npcA,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Come here.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


# The order spy: hold beginnings and body acts, in the order they happen.
ORDER = []
_orig_begin = ie.begin_pose
_orig_perform = _act_engine.perform_act


def _spy_begin(conn_, verb, cids, *a, **kw):
    ORDER.append(("begin", verb))
    return _orig_begin(conn_, verb, cids, *a, **kw)


def _spy_perform(conn_, actor, act, *a, **kw):
    ORDER.append(("act", act))
    return _orig_perform(conn_, actor, act, *a, **kw)


ie.begin_pose = _spy_begin
_act_engine.perform_act = _spy_perform
try:
    def first(kind, what):
        return next((i for i, o in enumerate(ORDER) if o == (kind, what)),
                    None)

    # THE VERB FENCE (2026-11-10): a BARE kneel (target null) is no deed the
    # grammar offers (the bare kneel retired 11-08: a kneel names the floor),
    # so under json_schema the server drops it as the fence always would
    # have. The json_object FALLBACK still reads it, and these turns, which
    # pin the same-turn ORDER and not the lane, ride it (refuse_schema).
    # --- 6a. her turn: reply accept + kneel, a TENDER embrace -> the waist.
    reset()
    del ORDER[:]
    t6a = npc_turn(_Fake(structured(
        acts=[{"verb": "kneel", "target": None}], reply="accept"),
        refuse_schema=True),
        reach=player_reach("embrace"))
    _b, _k = first("begin", "embrace"), first("act", "kneel")
    check("H6a. the hold BEGAN before her kneel ran",
          _b is not None and _k is not None and _b < _k)
    pa = ie.pose_of(A) or {}
    check("H6b. accept + kneel in a tender embrace: still embracing, "
          "variant waist, hers",
          pa.get("verb") == "embrace" and pa.get("variant") == "waist"
          and pa.get("variant_by") == A and pa.get("nature") == "tender")
    check("H6c. ...and she is kneeling (the posture survived the hold)",
          (pose_book.get(conn, A, now()) or {}).get("verb") == "kneel")
    check("H6d. ...the hold rides the wire as engaged, with its shape",
          (t6a.get("pose_engaged") or {}).get("variant") == "waist")

    # --- 6e. her turn: reply accept + kneel, an INTIMATE embrace.
    reset()
    del ORDER[:]
    npc_turn(_Fake(structured(
        acts=[{"verb": "kneel", "target": None}], reply="accept"),
        refuse_schema=True),
        reach=player_reach("be_intimate"))
    _b, _k = first("begin", "embrace"), first("act", "kneel")
    check("H6e. (intimate) the hold BEGAN before her kneel ran",
          _b is not None and _k is not None and _b < _k)
    pa = ie.pose_of(A) or {}
    check("H6f. accept + kneel in an intimate embrace: kneel_before_standing",
          pa.get("variant") == "kneel_before_standing"
          and pa.get("variant_by") == A and pa.get("nature") == "intimate")

    # --- 6g. a kneel with NO accept is still a bare floor kneel (order of
    # everything else is left as it was).
    reset()
    del ORDER[:]
    npc_turn(_Fake(structured(acts=[{"verb": "kneel", "target": None}]),
                   refuse_schema=True))
    check("H6g. a kneel with no hold in the turn runs as ever, no hold",
          ie.pose_of(A) is None and first("begin", "embrace") is None
          and (pose_book.get(conn, A, now()) or {}).get("verb") == "kneel")

    # --- 6h. her turn: a DECLINE and a kneel: no hold, the kneel stands.
    reset()
    del ORDER[:]
    npc_turn(_Fake(structured(
        acts=[{"verb": "kneel", "target": None}], reply="decline"),
        refuse_schema=True),
        reach=player_reach("embrace"))
    check("H6h. decline + kneel: nothing binds, she kneels bare",
          ie.pose_of(A) is None
          and (pose_book.get(conn, A, now()) or {}).get("verb") == "kneel")

    # --- 6i. the PLAYER's one send: kneel THEN take her offer.
    def player_send(offer_verb, toks):
        reset()
        del ORDER[:]
        main._pending_reach["offer"] = {"verb": offer_verb, "from_cid": A,
                                        "from_name": npcA["name"]}
        out = {}
        res = main._execute_player_tokens(conn, player, NPCS, toks, now(),
                                          out=out)
        return res, out

    _res, _out = player_send(
        "embrace", [{"verb": "kneel"}, {"verb": "take", "target_cid": A}])
    _b, _k = first("begin", "embrace"), first("act", "kneel")
    check("H6i. his hold BEGAN before his kneel ran (kneel listed first)",
          _b is not None and _k is not None and _b < _k)
    pp = ie.pose_of(pid) or {}
    check("H6j. his kneel + her tender embrace: variant waist, his",
          pp.get("verb") == "embrace" and pp.get("variant") == "waist"
          and pp.get("variant_by") == pid
          and (pose_book.get(conn, pid, now()) or {}).get("verb") == "kneel")

    _res, _out = player_send(
        "be_intimate", [{"verb": "kneel"}, {"verb": "take", "target_cid": A}])
    pp = ie.pose_of(pid) or {}
    check("H6k. his kneel + her intimate embrace: kneel_before_standing",
          pp.get("variant") == "kneel_before_standing"
          and pp.get("variant_by") == pid and pp.get("nature") == "intimate")

    # --- 6l. take first, kneel second: same result (the order he typed).
    _res, _out = player_send(
        "embrace", [{"verb": "take", "target_cid": A}, {"verb": "kneel"}])
    pp = ie.pose_of(pid) or {}
    check("H6l. take THEN kneel: the same waist (nothing reordered)",
          pp.get("variant") == "waist" and pp.get("variant_by") == pid)
finally:
    ie.begin_pose = _orig_begin
    _act_engine.perform_act = _orig_perform
    main._pending_reach["offer"] = None

# --- The pure ordering helper: only the answering take moves, only ahead of
# a posture; everything else keeps its place.
offer = {"verb": "embrace", "from_cid": A, "from_name": "x"}
K = {"verb": "kneel"}
T = {"verb": "take", "target_cid": A}
L = {"verb": "let_go"}
E = {"verb": "emote"}
F = {"verb": "face", "do": "away", "target_cid": A}
check("H6m. kneel, take -> take, kneel",
      main._accept_before_posture([K, T], offer) == [T, K])
check("H6n. no offer pending: the list is untouched",
      main._accept_before_posture([K, T], None) == [K, T])
check("H6o. no take in the list: untouched",
      main._accept_before_posture([K, F], offer) == [K, F])
check("H6p. take already first: untouched",
      main._accept_before_posture([T, K], offer) == [T, K])
check("H6q. a let_go listed before the take still runs first",
      main._accept_before_posture([L, K, T], offer) == [L, T, K])
check("H6r. a non-posture token ahead of the take keeps its place",
      main._accept_before_posture([E, T], offer) == [E, T])
check("H6s. a take aimed at someone ELSE does not answer her offer",
      main._accept_before_posture(
          [K, {"verb": "take", "target_cid": B}], offer)
      == [K, {"verb": "take", "target_cid": B}])
check("H6t. every other token keeps its relative order",
      main._accept_before_posture([E, K, F, T, E], offer)
      == [E, T, K, F, E])

reset()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for n in FAILED:
        print("  - " + n)
sys.exit(1 if FAILED else 0)
