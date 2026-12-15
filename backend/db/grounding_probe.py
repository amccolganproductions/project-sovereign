"""
Grounding (2026-11-10): three facts the game held and the dialogue prompt never
stated. Each came from one playtest, checked against the log and replayed:

  G1. THE ROOM SHE IS IN, AND WHAT IT IS MADE OF. "Come to your solar," said in
      the solar; boots "on the stone" in a solar the player could see was
      floored with boards. The Location line now ends "You are in it now." on a
      soul's own block in a room (never on the road, in open country or out of
      doors, never on the neutral bid block), and an Underfoot line gives the
      room's STORED floor and walls in words - or nothing: never a raw key,
      never a guess, never for an open-air room.
  G2. WHO LEFT AND WHO CAME IN SINCE SHE LAST SPOKE. A page sent out as the
      talk began was "watching" in her next turns. A talk-scoped memory of the
      bodies present at her own last turn, against those present now: ONE line
      of fact before THE LAST EXCHANGES, for souls outside the talk; nothing on
      her first turn; gone the turn after; a member's own leave-taking (its own
      transcript beat) never repeated; a crowd named three deep, "and others";
      the same base on a retried build; cleared with the talk.
  G3. AN APPROACH IS A STATE. `approach` ends in the placement `place` front
      writes (standing before, facing), the body line says so, the menu stops
      offering `approach` at the one she stands close to (both ways) but not at
      anyone else, a second approach at them is nothing, and moving away (her
      pose, his walk, the other leaving) brings the offer back. The row an
      approach that DOES happen writes keeps its shape ("approach", "station").

No model, no network: the LLM is a fake. Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe grounding_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import parley_session  # noqa: E402
import player_api      # noqa: E402
import scene_context   # noqa: E402
import dialogue_actions as dax  # noqa: E402
import dialogue_dynamic_ext as ddx  # noqa: E402
import dialogue_dynamic_prompts as ddp  # noqa: E402
from db import deed_menu           # noqa: E402
from db import pose_book           # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import poi_generator       # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _turn(**extra):
    t = {"thought": "t", "acts": [], "voice": "normal", "speech": "Aye.",
         "beat": "", "feelings": [], "mood": None, "leave_room": False,
         "new_purpose": False, "resolve": None}
    t.update(extra)
    t.update({"order_response": None, "note_to_self": None})
    return t


# ---------------------------------------------------------------------------
# The cast: the lord in a room of his keep, grown souls to stand with him.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0a. the player stands in a room", bool(ROOM))
_keep_rooms = rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id",
    {"s": keep_id})
OTHER = next((r[0] for r in _keep_rooms if r[0] != ROOM), None)
check("0b. the keep has another room to walk out to", bool(OTHER))
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _is_grown(dob):
    try:
        return (_today - dob).days >= 20 * 365
    except Exception:
        return False


_grown = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _is_grown(r[2])]
check("0c. eight grown souls to cast", len(_grown) >= 8, str(len(_grown)))
CAST = [g[0] for g in _grown[:8]]
A, B, C = CAST[0], CAST[1], CAST[2]
CROWD = CAST[3:8]
for _c in CAST:
    move_engine._write_both(_c, ROOM)
    pose_book.release(conn, _c)
player, _npcs = main.fetch_characters(conn)
_by = {n["id"]: n for n in _npcs}


def npc_of(cid):
    g = next(x for x in _grown if x[0] == cid)
    return _by.get(cid) or {"id": cid, "name": g[1], "roles": [],
                            "role_desc": "someone"}


npcA, npcB, npcC = npc_of(A), npc_of(B), npc_of(C)
NAME = {c: npc_of(c)["name"] for c in CAST}
for _c in CAST:
    main.character_locations[_c] = OTHER      # all out; each scene calls its own in


# ===========================================================================
print("\n--- G1. the room she is in, and what it is made of ---")


def base(**kw):
    d = dict(room_name="Solar", structure_name="Frostholm Keep",
             settlement_name="Frostholm", is_outdoors=False, room_type="Room",
             room_role="", road_role=None, journey=None, objects=[],
             rooms_here=[], minute=600, date=None, residents=[],
             room_sleepers=[], is_public_building=False,
             player_is_resident=False, is_private_home=False, intrusion=None,
             arrived_uninvited=False, wild_building=False, fabric=None)
    d.update(kw)
    return d


def loc_line(block):
    return next((ln for ln in block.splitlines()
                 if ln.startswith("- Location:")), "")


_pl = {"name": "Lord Probe", "titles": [], "is_noble": True}
_np = {"id": "n1", "name": "Edda"}
_blk = scene_context.scene_prompt_block(base(), _pl, _np, include_time=False)
check("1a. a room's Location line ends 'You are in it now.'",
      loc_line(_blk) == "- Location: the Solar of Frostholm Keep, in Frostholm. "
      "You are in it now.", loc_line(_blk))
for _tag, _sc in (
        ("the road", base(road_role="column",
                          journey={"to_name": "Dunmere", "day": 1, "days": 2})),
        ("a road camp", base(road_role="camp", journey={})),
        ("open country", base(room_role="wild", structure_name="Tonsea Riverbank",
                              settlement_name="Tonsea")),
        ("out of doors", base(is_outdoors=True, room_name="the Bailey"))):
    _b = scene_context.scene_prompt_block(_sc, _pl, _np, include_time=False)
    check(f"1b. ...not on {_tag} (no room there)",
          "You are in it now." not in _b and loc_line(_b), loc_line(_b))
_b = scene_context.scene_prompt_block(base(), _pl, None, include_time=False)
check("1c. ...nor on the neutral (bid / director) block",
      "You are in it now." not in _b and loc_line(_b), loc_line(_b))
_b = scene_context.scene_prompt_block(
    base(room_type="Structure", room_name="Keep [1]"), _pl, _np,
    include_time=False)
check("1d. standing in the building itself: 'inside the Keep... You are in it now.'",
      loc_line(_b).endswith("You are in it now.")
      and "inside the Keep" in loc_line(_b), loc_line(_b))
_b = scene_context.scene_prompt_block(
    base(fabric={"floor": "wooden boards", "wall": "of stone"}), _pl, _np,
    include_time=False)
_ls = _b.splitlines()
_li = next((i for i, ln in enumerate(_ls) if ln.startswith("- Location:")), -1)
check("1e. the Underfoot line follows the Location line directly",
      _li >= 0 and _ls[_li + 1] == "- Underfoot: wooden boards. The walls are of stone.",
      str(_ls[_li:_li + 2]))
_b = scene_context.scene_prompt_block(
    base(fabric={"floor": "stone flags", "wall": None}), _pl, _np,
    include_time=False)
check("1f. walls with no words: the floor only, no wall sentence",
      "- Underfoot: stone flags.\n" in _b + "\n" and "The walls are" not in _b)
_b = scene_context.scene_prompt_block(base(), _pl, _np, include_time=False)
check("1g. no fabric, no Underfoot line", "Underfoot" not in _b)
_b = scene_context.scene_prompt_block(
    base(road_role="column", journey={}, fabric={"floor": "wooden boards",
                                                 "wall": "of stone"}),
    _pl, _np, include_time=False)
check("1h. never an Underfoot line on the road", "Underfoot" not in _b)

# room_fabric: the stored style's words, the generators' fallback, or nothing.
ROOF = next((r[0] for r in _keep_rooms
             if not deed_menu.ground_of(conn, r[0])[0]), None)
check("1-. (setup) the keep has a roofed room", bool(ROOF))


def fab(blob, name="Solar"):
    return scene_context.room_fabric(conn, ROOF, name, blob, keep_id,
                                     "Frostholm Keep")


check("1i. stored planks / stone walls -> wooden boards, of stone",
      fab({"style": {"floor": "planks", "wall": "stone", "kind": "bedroom"}})
      == {"floor": "wooden boards", "wall": "of stone"})
check("1j. stored stone floor / plaster -> stone flags, plastered",
      fab({"style": {"floor": "stone", "wall": "plaster", "kind": "kitchen"}})
      == {"floor": "stone flags", "wall": "plastered"})
check("1k. rushes, dirt, carpet have their words",
      [fab({"style": {"floor": f, "wall": "timber"}})["floor"]
       for f in ("rushes", "dirt", "carpet")]
      == ["rushes strewn over the floor", "beaten earth",
          "a carpet over the boards"])
check("1l. a wall KIT the client builds wins over the legacy finish",
      fab({"style": {"floor": "planks", "wall": "timber", "kit": "log"}})
      == {"floor": "wooden boards", "wall": "of logs"})
check("1m. ...an unknown kit is ignored (the legacy finish's words)",
      fab({"style": {"floor": "planks", "wall": "timber", "kit": "glass"}})
      == {"floor": "wooden boards", "wall": "of timber"})
_fb = fab({}, name="Solar")
_rs = poi_generator.room_style("Solar", "Frostholm Keep", 0)
check("1n. no stored style (an old world): the generators' own fallback",
      _fb is not None
      and _fb["floor"] == scene_context.FLOOR_WORDS[_rs["floor"]], str(_fb))
_orig_rs = poi_generator.room_style
try:
    poi_generator.room_style = lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("probe"))
    check("1o. no usable style and a fallback that cannot be called: nothing",
          fab({"style": {"floor": "marble", "wall": "stone"}}) is None)
    poi_generator.room_style = lambda *a, **k: {"floor": "marble",
                                                "wall": "glass", "kind": "x"}
    _f = fab({"style": {"floor": "marble"}})
    check("1p. a style with no words: nothing (no raw key, no guess)",
          _f is None, str(_f))
finally:
    poi_generator.room_style = _orig_rs
_orig_go = deed_menu.ground_of
try:
    deed_menu.ground_of = lambda *a, **k: (True, "ground")
    check("1q. an open-air room (ground_of, the body line's own test): nothing, "
          "whatever its stored floor",
          fab({"style": {"floor": "stone", "wall": "stone",
                         "kind": "hall"}}) is None)
finally:
    deed_menu.ground_of = _orig_go
check("1r. a wild scene's room: nothing",
      fab({"room_role": "wild", "style": {"floor": "dirt", "wall": "stone",
                                          "wild": True}}) is None)

# End to end on the world: the scene the dialogue prompt is built from.
main.character_locations[pid] = ROOF
_sc = scene_context.build_scene_context(conn, player, main.character_locations)
_blk = scene_context.scene_prompt_block(_sc, player, npcA, include_time=False)
_rb = next((r[2] for r in _keep_rooms if r[0] == ROOF), None)
try:
    _rbo = json.loads(_rb) if _rb else {}
except (TypeError, ValueError):
    _rbo = {}
_want = scene_context.room_fabric(conn, ROOF, _sc.get("room_name"), _rbo,
                                  _sc.get("structure_id"),
                                  _sc.get("structure_name"))
print(f"   {loc_line(_blk)}")
_ul = next((ln for ln in _blk.splitlines() if ln.startswith("- Underfoot:")), "")
print(f"   {_ul or '(no Underfoot line)'}")
check("1s. end to end: the keep room's prompt says she is in it",
      loc_line(_blk).endswith("You are in it now."), loc_line(_blk))
check("1t. ...and its Underfoot line is the room's own stored fabric",
      bool(_want) and _ul.startswith(f"- Underfoot: {_want['floor']}.")
      and (_want["wall"] is None or f"The walls are {_want['wall']}." in _ul),
      f"{_want} / {_ul}")
main.character_locations[pid] = ROOM

# ===========================================================================
print("\n--- G2. who left and who came in since she last spoke ---")


def place_in(*cids):
    for _c in CAST:
        main.character_locations[_c] = OTHER
    for _c in cids:
        main.character_locations[_c] = ROOM


def plan_for(npc, cast, hist):
    return main.run_dialogue_generation(
        _Fake(_turn()), npc, hist, conn, [player] + cast, defer_call=True)


def since_of(plan):
    up = getattr(plan, "user_prompt", "") or ""
    # The line is a bullet INSIDE the last exchanges ("- SINCE YOU LAST ...").
    return next((ln[2:] if ln.startswith("- ") else ln
                 for ln in up.splitlines()
                 if ln.lstrip("- ").startswith("SINCE YOU LAST SPOKE")), "")


from db import name_knowledge as _nk_g2  # noqa: E402
# Since 24ee7565 (masked names in bodies/ids for the unmet), SINCE YOU LAST SPOKE uses
# _present_labels, so A names a soul who leaves/enters only if she knows their name.
for _c_g2 in (B, C, *CROWD):
    _nk_g2.ensure_knows_name(conn, A, _c_g2, "probe", 0)

main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main._clear_parley_state()
main.active_parley_members = {pid, A}
place_in(A, B)
PN = player["name"]
H = [(PN, "Stay a moment.")]
p1 = plan_for(npcA, [npcA, npcB], H)
check("2a. her first turn of the talk: no SINCE YOU LAST SPOKE line",
      bool(getattr(p1, "user_prompt", "")) and since_of(p1) == "",
      since_of(p1))
check("2a'. ...and the room as she took it is remembered",
      B in ((main.parley_seen.get(A) or {}).get("named") or []))
H2 = H + [(npcA["name"], "As you wish, my lord."), (PN, "Speak freely.")]
place_in(A)                                    # the page is sent out
p2 = plan_for(npcA, [npcA], H2)
_want2 = f"SINCE YOU LAST SPOKE: {NAME[B]} left the room."
print(f"   {since_of(p2) or '(no line)'}")
check("2b. a bystander who left between her turns is named as having left",
      since_of(p2) == _want2, since_of(p2))
_up2 = p2.user_prompt
# ITS PLACE IS THE POINT. Above the block, her own earlier thought of a watcher
# was the last word on him and the 26B still spoke of the departed page in 21
# of 30 turns; after her own last entry, where it falls in time, in 5 of 30.
# (Her words also stand in the transcript above, so look in the block alone.)
_blk2 = _up2[_up2.index("THE LAST EXCHANGES"):] if "THE LAST EXCHANGES" in _up2 else ""
check("2c. ...INSIDE the last exchanges: after her own last line, before the lord's newest",
      bool(_blk2) and all(x in _blk2 for x in ("As you wish, my lord.", "- " + _want2, "Speak freely."))
      and _blk2.index("As you wish, my lord.") < _blk2.index("- " + _want2) < _blk2.index("Speak freely.")
      and _up2.count(_want2) == 1,
      _blk2[:700] or "(no block)")
p2b = plan_for(npcA, [npcA], H2)
check("2d. the same turn built twice (a retry) says it both times",
      since_of(p2b) == _want2, since_of(p2b))
H3 = H2 + [(npcA["name"], "Then I will."), (PN, "Go on.")]
p3 = plan_for(npcA, [npcA], H3)
check("2e. the turn after, the line is gone", since_of(p3) == "", since_of(p3))
place_in(A, C)
H4 = H3 + [(npcA["name"], "It is a hard thing."), (PN, "Say it.")]
p4 = plan_for(npcA, [npcA, npcC], H4)
check("2f. one who walks in is named as having come in",
      since_of(p4) == f"SINCE YOU LAST SPOKE: {NAME[C]} came in.", since_of(p4))
main.active_parley_members = {pid, A, C}
H5 = H4 + [(npcA["name"], "Very well."), (PN, "And you, sir?")]
plan_for(npcA, [npcA, npcC], H5)
place_in(A)
H6 = H5 + [(npcA["name"], "He has gone."), (PN, "So he has.")]
p6 = plan_for(npcA, [npcA], H6)
check("2g. a talk MEMBER's going is not repeated (her leave is its own beat)",
      since_of(p6) == "", since_of(p6))
main.active_parley_members = {pid, A}
place_in(A, *CROWD)
H7 = H6 + [(npcA["name"], "The hall fills."), (PN, "It does.")]
p7 = plan_for(npcA, [npcA] + [npc_of(c) for c in CROWD], H7)
_l7 = since_of(p7)
print(f"   {_l7 or '(no line)'}")
check("2h. a crowd is named three deep, then 'and others'",
      _l7.startswith("SINCE YOU LAST SPOKE: ")
      and _l7.endswith(" and others came in.")
      and sum(1 for c in CROWD if NAME[c] in _l7) == 3, _l7)
place_in(A, B)
main._clear_parley_state()
check("2i. the memory is cleared when the talk ends", main.parley_seen == {})
main.active_parley_members = {pid, A}
p8 = plan_for(npcA, [npcA, npcB], [(PN, "A new talk.")])
check("2j. ...so a new talk's first turn has no line", since_of(p8) == "")
check("2k. both homes of talk state carry the memory: the player's parley "
      "reads main's, a scene owns its own (empty when handed off)",
      parley_session.PlayerParley(main, pid).seen is main.parley_seen
      and parley_session.NpcParley([A, B]).seen == {})
main._clear_parley_state()

# ===========================================================================
print("\n--- G3. an approach is a state ---")


def placed(cid):
    return pose_book.place_of(pose_book._load(conn).get(cid))


def facing(cid):
    return pose_book.facing_of(pose_book._load(conn).get(cid))


def menu_for(npc, cast):
    return deed_menu.build_deed_menu(conn, npc, [player] + cast, None,
                                     locations=main.character_locations)


def approach_enum(menu):
    for v in deed_menu.act_variants(menu):
        if ((v.get("properties") or {}).get("verb") or {}).get("const") == "approach":
            return set(v["properties"]["target"].get("enum") or [])
    return set()


def reset3():
    ie.clear_held_poses()
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    place_in(A, B)
    main.character_locations[pid] = ROOM
    for _c in (A, B, pid):
        pose_book.release(conn, _c)
    main.active_parley_members = {pid, A}
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = [(PN, "Come here.")]
    main.witnessed_history = {}
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def a_turn(acts):
    return parley_turn.resolve_turn(
        main, conn, _Fake(_turn(acts=acts)), player, [npcA, npcB],
        {A: npcA, B: npcB}, [player, npcA, npcB], npcA,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Come here.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe")


reset3()
m0 = menu_for(npcA, [npcA, npcB])
B_AL = m0["alias_of"].get(B)
check("3-. (setup) before any step: approach is offered at the lord and at B",
      approach_enum(m0) == {"c0", B_AL}, str(approach_enum(m0)))
r0 = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "approach", "target": B_AL}]}, m0, tag="probe")
check("3a. an approach that happens keeps its row: ('approach', 'station')",
      [(r.get("verb"), r.get("kind")) for r in r0] == [("approach", "station")],
      str(r0))
t1 = a_turn([{"verb": "approach", "target": "c0"}])
check("3b. her approach at the lord: a step (move_to approach)",
      t1.get("move_to") == "approach", str(t1.get("move_to")))
check("3c. ...that ENDS before him: the placement `place` front writes",
      placed(A) == ("front", pid, False) and facing(A) == ("toward", pid),
      f"{placed(A)} {facing(A)}")
_pp = plan_for(npcA, [npcA, npcB], main.session_history)
_body = next((ln for ln in (_pp.user_prompt or "").splitlines()
              if ln.startswith("YOUR BODY RIGHT NOW")), "")
print(f"   {_body[:200]}")
check("3d. YOUR BODY RIGHT NOW says she stands before him",
      ", standing before " in _body, _body[:240])
check("3d'. ...and no longer 'standing at' the first table in the room (the old approach stance is gone)",
      "standing at the" not in _body and _body.count("standing") <= 2, _body[:240])
m1 = menu_for(npcA, [npcA, npcB])
check("3e. approach is no longer offered at the lord, still at B",
      approach_enum(m1) == {B_AL} and pid in (m1.get("near") or []),
      str(approach_enum(m1)))
ie._held_poses[A] = {"verb": "embrace", "partners": [A, B]}
_mh = menu_for(npcA, [npcA, npcB])
check("3e'. a soul in her arms (an embrace, no placement) is close too: no approach at B",
      B_AL not in approach_enum(_mh) and B in (_mh.get("near") or []), str(approach_enum(_mh)))
ie.clear_held_poses()
r1 = dax.execute_structured(conn, npcA, {"acts": [
    {"verb": "approach", "target": "c0"}]}, m1, tag="probe")
check("3f. a second approach at him on the json_object fallback: no row",
      r1 == [], str(r1))
r1g = dax.execute_structured(conn, npcA, {"grammar": "json_schema", "acts": [
    {"verb": "approach", "target": "c0"}]}, m1, tag="probe")
check("3g. ...and through the catch-all: refused, no row", r1g == [], str(r1g))
_hist_n = len(main.session_history)
t2 = a_turn([{"verb": "approach", "target": "c0"}])
check("3h. ...end to end: no step, the placement stands, no stage line",
      t2.get("move_to") != "approach" and placed(A) == ("front", pid, False)
      and not any("steps closer" in str(x)
                  for _s, x in list(main.session_history)[_hist_n:]),
      f"{t2.get('move_to')} {placed(A)}")
# Moving away brings the offer back: his walk across the room...
player_api._clear_placement_if_moved(pid, {"x": 0.0, "z": 0.0, "ref": "R"},
                                     3.0, 0.0, "R")
check("3i. the lord walks across the room: she stands before no one",
      placed(A)[0] is None, str(placed(A)))
check("3j. ...and approach at him is offered again",
      "c0" in approach_enum(menu_for(npcA, [npcA, npcB])))
# ...her own change of pose...
a_turn([{"verb": "approach", "target": "c0"}])
pose_book.hold_floor(conn, A, ROOM, "kneel", de.now_abs(conn))
check("3k. she kneels where she is: the placement goes, the offer is back",
      placed(A)[0] is None
      and "c0" in approach_enum(menu_for(npcA, [npcA, npcB])))
# ...an approach at someone else...
a_turn([{"verb": "approach", "target": "c0"}])
a_turn([{"verb": "approach", "target": B_AL}])
check("3l. an approach at someone else moves her placement to them",
      placed(A) == ("front", B, False)
      and approach_enum(menu_for(npcA, [npcA, npcB])) == {"c0"})
# ...and the other leaving the room.
main.character_locations[B] = OTHER
check("3m. the one she stood before leaves the room: no closeness counted",
      B not in (menu_for(npcA, [npcA]).get("near") or []))
main.character_locations[B] = ROOM
# Two-sided: HE stepped up to HER.
reset3()
pose_book.hold_floor(conn, B, ROOM, "stand", de.now_abs(conn))
pose_book.set_place(conn, B, "front", ROOM, de.now_abs(conn), A)
m2 = menu_for(npcA, [npcA, npcB])
check("3n. closeness is two-sided: B stands before her, she is not offered "
      "an approach at B", B_AL not in approach_enum(m2)
      and "c0" in approach_enum(m2), str(approach_enum(m2)))
pose_book.set_place(conn, pid, "beside", ROOM, de.now_abs(conn), A)
m3 = menu_for(npcA, [npcA, npcB])
check("3o. with nobody left to step up to, no approach is offered at all",
      approach_enum(m3) == set()
      and not any(((v.get("properties") or {}).get("verb") or {}).get("const")
                  == "approach" for v in deed_menu.act_variants(m3)))

# ---------------------------------------------------------------------------
reset3()
for _c in CAST + [pid]:
    pose_book.release(conn, _c)
main._clear_parley_state()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
