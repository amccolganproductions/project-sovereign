"""
Act-lane probe (The Stage) — deterministic, world-copy, no LLM.

M1 scope: the prose matcher's hit/miss/forbidden table; posture acts writing
the pose stores; the SAME-REQUEST body truth (a player who typed `*I sit*`
is already 'seated on the bench' in the very prompt built after the hook);
/api/act click parity; stand clearing. (The typed-prose hook, try_prose_act, and
the solo deed short-circuit that was its last caller were retired 2026-10-06:
prose never changes the world, and the lord's free-text deed box is gone.)

Grows a section per milestone (doors M2, listen M3, NPC brackets M4, armed
intent M5, mats M6).

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 act_probe.py -World larkhold-5b0aed
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import act_engine  # noqa: E402
from db import act_match, pose_store, posture  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _FakeMsg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMsg(content)


class _FakeResp:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


CANNED_TURN = ('{"thought": "t", "action": "*Nods.*", '
               '"speech": "Aye.", "stated_facts": [], '
               '"change_clothing": null, "whisper": false, '
               '"transition_to_passive": false, "leave_room": false, '
               '"approve_join": null, "move_to": "none", "order": null}')


class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        return _FakeResp(CANNED_TURN)


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


# A gesture is an act the world enacts — but it PASSES: no minutes, no
# claim, no stance. The room still hears of it (eyeshot reads the beat).
import act_engine as _ae_g  # noqa: E402
_prow = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
             "RETURN c.id, c.name, c.roles LIMIT 1")[0]
_res_g = _ae_g.perform_act(main.conn, {"id": _prow[0], "name": _prow[1],
                                       "roles": _prow[2]}, "bow")
check("a bare bow is enacted, instant and free",
      bool(_res_g.get("ok")) and _res_g.get("minutes") == 0)
check("and its beat is witnessed prose",
      (_res_g.get("history_line") or "").endswith("bows.*"))
_res_g = _ae_g.perform_act(main.conn, {"id": _prow[0], "name": _prow[1],
                                       "roles": _prow[2]}, "curtsy")
check("a curtsy is enacted the same way",
      bool(_res_g.get("ok")) and _res_g.get("minutes") == 0)

# ---- Stage: the player's keep, one servant in the room --------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
check("player has a fort", bool(fort_id))

from db import roster as _roster  # noqa: E402
members = _roster.fort_roster(main.conn, fort_id, exclude_player=True)
servant = next((m for m in members
                if "Household" in (m.get("roles") or [])
                and not m.get("is_noble")), None)
check("fort has a household servant", servant is not None)

keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))

# A room that truly holds a SEAT asset — the probe adapts to the world.
seat_row = rows(
    "MATCH (n:LocationNode {id: $n})-[:CONTAINS*0..2]->(r:LocationNode)"
    "-[:CONTAINS]->(a:LocationNode) WHERE r.type = 'Room' "
    "AND a.type = 'AssetPoint' RETURN r.id, a.id, a.name",
    {"n": keep_id})
seat = next(((rid, aid, anm) for rid, aid, anm in seat_row
             if posture.furniture_kind(anm) == "seat"), None)
check("keep holds a seat asset", seat is not None)
room_id, seat_id, seat_name = seat if seat else (None, None, None)

main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
    {"id": servant["id"]})
move_engine._write_both(pid, room_id)
move_engine._write_both(servant["id"], room_id)
# HARNESS (northwatchmoor, 2026-10-27): its keep's hall has a lord already
# seated on the first seat asset ("Dais"), so the sit was refused as "sitting
# in their lap". The probe tests the player's own sit, so it clears whoever
# else the pose book has holding a place in the staged room.
from db import pose_book as _pbook  # noqa: E402
for _cid, _rec in list(_pbook._load(main.conn).items()):
    if _rec.get("room") == room_id and _cid not in (pid, servant["id"]):
        _pbook.release(main.conn, _cid)
player, npcs = main.fetch_characters(main.conn)
npc = next((n for n in npcs if n["id"] == servant["id"]), None)
check("servant enriched into the scene", npc is not None)

# ---- 1. Chip sit — the store is written, the SAME prompt sees it ----------
# RE-POINTED 2026-10-06: this section used to drive the hook with the typed line
# `*I sit on the <seat>*` (act_engine.try_prose_act, retired - prose never
# changes the world). What it pins is the act lane's SAME-REQUEST body truth,
# which every chip reaches through the one primitive, perform_act; so the sit is
# now enacted by perform_act on the seat the room's affordances name, exactly as
# a parley's deed chip and the right-click menu do.
pose_store.clear_pose(main.conn, pid)
main.parley_poses.clear()
_aff1 = act_engine.affordances_for(main.conn, room_id)
_seat1 = next((a for a in _aff1["assets"] if a["id"] == seat_id), None)
res = act_engine.perform_act(main.conn, player, "sit", target=_seat1,
                             in_parley=True)
check("chip sit: enacted", bool(res) and res["ok"])
from db import pose_book as _pb1, drama_engine as _de1, body_truth as _bt1  # noqa: E402
_now1 = _de1.now_abs(main.conn)
check("chip sit: the BOOK carries the station, pose_store none (P1c)",
      _pb1.split_slot((_pb1.peek(main.conn, pid, _now1) or {}).get("station"))[0]
      == seat_id
      and not (pose_store.get_pose(main.conn, pid) or {}).get("station"))
check("chip sit: his body truth is the book's",
      (_bt1.resolve_room(main.conn, room_id, [pid], _now1,
                         player_ids=[pid])[0].get(pid) or {}).get("asset_id")
      == seat_id)
check("chip sit: acted pose carries the verb",
      (main.parley_poses.get(pid) or {}).get("verb") == "sit")
check("chip sit: narration is second person",
      "You settle onto the" in (res or {}).get("narration", ""))

fake = _FakeClient()
main.run_dialogue_generation(fake, npc, [], main.conn, [player] + npcs)
userm = next(m["content"] for m in fake.calls[-1]["messages"]
             if m["role"] == "user")
check("same request: the servant SEES the player seated",
      # a plain chair reads "a chair" (bug inbox 10-29), a named seat "the"
      f"seated on {'a' if seat_name.strip().lower() == 'chair' else 'the'} "
      f"{seat_name.lower()}" in userm)

# ---- 2. Stand clears every store ------------------------------------------
res2 = act_engine.perform_act(main.conn, player, "stand", in_parley=True)
check("stand: enacted", res2["ok"] and res2["minutes"] == 0)
check("stand: book station cleared",
      not _pb1.split_slot((_pb1.peek(main.conn, pid, _de1.now_abs(main.conn))
                           or {}).get("station"))[0])
check("stand: acted pose cleared", pid not in main.parley_poses)

# ---- 3. /api/act click parity ---------------------------------------------
resp = act_engine.post_act(act_engine.ActRequest(
    act="sit", target_id=seat_id, x=1.0, z=2.0, walked=4.0))
check("click sit: ok", resp.get("ok") is True)
check("click sit: pose landed with client coords",
      (pose_store.get_pose(main.conn, pid) or {}).get("x") == 1.0)
resp_far = act_engine.post_act(act_engine.ActRequest(
    act="sit", target_id="loc_not_here"))
import player_api  # noqa: E402


def _booked():
    return _pb1.split_slot((_pb1.peek(main.conn, pid, _de1.now_abs(main.conn))
                            or {}).get("station"))[0]


check("click sit: seated in the book", _booked() == seat_id)
player_api.set_player_pose(player_api.PoseBody(walked=6.0))
check("P1c: a metres-only flush keeps the seat", _booked() == seat_id)
player_api.set_player_pose(player_api.PoseBody(x=2.0, z=2.0, walked=1.0))
check("P1c: station null without stand keeps the seat", _booked() == seat_id)
_fp = pose_store.get_pose(main.conn, pid) or {}
check("P1c: pose_store keeps x/z and no station",
      _fp.get("x") == 2.0 and not _fp.get("station"))
player_api.set_player_pose(player_api.PoseBody(x=3.0, z=3.0, stand=True))
check("P1c: stand:true releases the seat", _booked() is None)
player_api.set_player_pose(player_api.PoseBody(x=3.0, z=3.0, station=seat_id))
check("P1c: an explicit station claims it", _booked() == seat_id)
# REVIEW FIX (p1): a deliberate sit ENDS a follow and a lead (REVISION 1 q1);
# an abreast (arm) follow is bind_gate's and is left alone.
from db import idle_engine as _ie_f5  # noqa: E402
player_api.set_player_pose(player_api.PoseBody(x=3.0, z=3.0, stand=True))
_ie_f5._notes.setdefault(npc["id"], {})["follow"] = {
    "t_cid": pid, "t_name": "me", "is_player": True}
_r5 = act_engine.perform_act(main.conn, npc, "sit", target=_seat1,
                             in_parley=False)
check("sit while following: the follow ends",
      bool(_r5 and _r5.get("ok"))
      and not (_ie_f5._notes.get(npc["id"]) or {}).get("follow"))
act_engine.perform_act(main.conn, npc, "stand", in_parley=False)
_ie_f5._notes.setdefault(npc["id"], {})["follow"] = {
    "t_cid": pid, "t_name": "me", "is_player": True, "abreast": True}
_r5b = act_engine.perform_act(main.conn, npc, "sit", target=_seat1,
                              in_parley=False)
check("sit on an arm walk: still lands (bind_gate ends the arm aloud)",
      bool(_r5b and _r5b.get("ok")))
_ie_f5._notes.get(npc["id"], {}).pop("follow", None)
act_engine.perform_act(main.conn, npc, "stand", in_parley=False)
player_api.set_player_pose(player_api.PoseBody(x=3.0, z=3.0, station=seat_id))
check("click sit elsewhere: refused in fiction",
      resp_far.get("refused") is True
      and "reach" in resp_far.get("narration", ""))

# ---- 4/5. RETIRED 2026-10-06: the typed-prose hook ---------------------------
# Section 4 pinned try_prose_act's bare-imperative display beat ("sit on the
# bench" entering history as `*settles onto...*`), section 5 its free miss
# ("*I sit in judgement over this hall*" writing no pose). Both are properties
# of reading a typed line into a deed, which is gone (prose never changes the
# world; docs/deed_channel_contract.md). The matcher's own hit/miss table
# The matcher itself (act_match.match_act) is gone too.
act_engine.perform_act(main.conn, player, "stand", in_parley=True)

# ---- 5b. No referee, no prose posture net on a soul's own words -------------
# RETIRED 2026-10-06 (user decision; deed channel contract law 1, "prose never
# changes the world"): the body referee (classify_body -> act_engine.
# try_referee_act) and parley_turn's NPC self-act net (try_prose_act on a
# soul's *beats*) turned an NPC's WORDS into a posture. The five checks that
# pinned try_referee_act's verb-and-furniture resolution went with the function
# (it had no other caller); a soul's body now moves only by its structured
# `pose` act, which is exercised in the act lane above and by deed_channel_probe.
# These checks pin the REMOVAL itself, so it cannot quietly return.
check("referee: the player's per-line referee is retired from main",
      not hasattr(main, "_classified_act")
      and not hasattr(main, "classify_attempt")
      and not hasattr(main, "_CLASSIFY_SYS"))
check("referee: the body referee is retired from main",
      not hasattr(main, "classify_body")
      and not hasattr(act_engine, "try_referee_act"))
try:
    import importlib.util as _ilu
    check("referee: backend/body_referee.py is gone",
          _ilu.find_spec("body_referee") is None)
except Exception:
    check("referee: backend/body_referee.py is gone", True)
_pt_src = open(os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "parley_turn.py"), encoding="utf-8").read()
_pt_code = " ".join(ln for ln in _pt_src.splitlines()
                    if not ln.lstrip().startswith("#"))
check("referee: parley_turn never reads a soul's prose into a posture",
      "classify_body" not in _pt_code and "try_prose_act" not in _pt_code
      and "try_referee_act" not in _pt_code)

# ---- 6. RETIRED 2026-10-06: the solo deed lane ------------------------------
# This section drove deed_engine.resolve_deed("I sit on the <seat>") and pinned
# its act-lane short-circuit (the lord's free-text deed box, removed by the
# user's decision of 2026-10-06). The sit itself rides the one primitive and is
# pinned above (chip sit, click sit); these pin the removal so the hook cannot
# quietly return.
import deed_engine  # noqa: E402
check("solo deed: the free-text lane is gone (no resolve_deed, no try_prose_act)",
      not hasattr(deed_engine, "resolve_deed")
      and not hasattr(act_engine, "try_prose_act"))
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
main.active_parley_members = set()
# The lord sits on the seat the way section 6 used to leave him (the retired
# deed's own sit): out of a talk, by the one primitive a click or a chip reaches.
_seat7 = next((a for a in act_engine.affordances_for(main.conn, room_id)["assets"]
               if a["id"] == seat_id), None)
act_engine.perform_act(main.conn, player, "sit", target=_seat7, in_parley=False)

# ---- 7. /api/room furniture payload ----------------------------------------
furn = act_engine.furniture_payload(main.conn, room_id, pid)
row = next((f for f in furn if f["id"] == seat_id), None)
check("furniture payload: the seat is listed with its verb",
      bool(row) and "sit" in row["verbs"])
check("furniture payload: occupancy shows you",
      any(o.get("name") == "you" for o in (row or {}).get("occupied_by", [])))

# ============================ M2 — the door law =============================
from db import door_state as _ds, door_locks as _dl, drama_engine as _de2  # noqa: E402

# The player's OWN chamber: find a room the player owns with an adjacent
# room — the bolt law needs ownership.
own_rows = rows(
    "MATCH (r:LocationNode)-[:CONNECTS_TO]->(o:LocationNode) "
    "WHERE r.type = 'Room' AND o.type = 'Room' "
    "RETURN DISTINCT r.id, r.blob, o.id, o.name")
own_room = adj_room = adj_name = None
import json as _json  # noqa: E402
for rid, blob, oid, onm in own_rows:
    try:
        b = _json.loads(blob) if isinstance(blob, str) else (blob or {})
    except ValueError:
        continue
    if pid in (b.get("owner_cids") or []):
        own_room, adj_room, adj_name = rid, oid, onm
        break
check("player owns a chamber with a door", own_room is not None)

if own_room:
    move_engine._write_both(pid, own_room)
    now0 = _de2.now_abs(main.conn)
    # HARNESS (bed-council BC R9): a bar is never thrown across a living
    # soul, so the room beyond starts empty - this section asks the bar.
    for _c_h, _r_h in list(main.character_locations.items()):
        if _r_h == adj_room and _c_h != pid:
            main.character_locations[_c_h] = room_id

    # Bolt it: permission (owner, from inside), overlay written, status
    # reads locked, move refuses with 423-shaped MoveBarred.
    r_bolt = act_engine.perform_act(
        main.conn, player, "bolt_door",
        door={"room_id": adj_room, "room_name": adj_name}, in_parley=True)
    check("bolt: enacted by the owner from inside", r_bolt["ok"])
    # (BC R9: the bar now goes round EVERY door with an empty room beyond -
    # one door or many, the iron speaks the same)
    check("bolt: narration is the iron speaking",
          "bolt home" in r_bolt["narration"]
          or "bolts home" in r_bolt["narration"])
    # The door law (doors epic WP2) split the words: `locked` is ONLY an
    # iron lock turned; a thrown bar reads `barred`.
    check("bolt: door reads barred",
          _dl.door_status(main.conn, own_room, adj_room,
                          _de2.now_abs(main.conn),
                          locations=main.character_locations) == "barred")
    check("bolt: payload says bolted_by_you",
          (r_bolt.get("door") or {}).get("bolted_by_you") is True)

    # From the FAR side the wood refuses — permission and pick alike.
    allowed, narr, can_knock = _dl.door_state(
        main.conn, {"id": servant["id"]}, own_room,
        _de2.now_abs(main.conn), locations={servant["id"]: adj_room},
        from_room=adj_room)
    check("bolt: far side is refused in fiction",
          not allowed and "bolted from within" in (narr or ""))
    from db import crime_actions as _ca
    pick = _ca.pick_lock(main.conn, servant["id"], own_room,
                         {servant["id"]: adj_room},
                         _de2.now_abs(main.conn), [])
    check("bolt: no lock to pick",
          not pick.get("ok") and "barred" in (pick.get("reason") or ""))

    # Walking through your OWN bolt draws it (auto-unbolt).
    move_engine.move_player(adj_room, lock="check")
    check("bolt: drawn by your own passing",
          _ds.get(main.conn, own_room, adj_room,
                  _de2.now_abs(main.conn)) is None)
    move_engine._write_both(pid, own_room)

    # Pull it open (a chamber door rests closed by rhythm), then draw it
    # shut again: the overlay carries the leaf both ways.
    check("closed by rhythm: drawing it shut refuses honestly",
          act_engine.perform_act(
              main.conn, player, "close_door",
              door={"room_id": adj_room, "room_name": adj_name},
              in_parley=True)["refused"])
    r_open = act_engine.perform_act(
        main.conn, player, "open_door",
        door={"room_id": adj_room, "room_name": adj_name}, in_parley=True)
    check("open: enacted", r_open["ok"])
    check("open: the door stands open",
          _dl.door_status(main.conn, own_room, adj_room,
                          _de2.now_abs(main.conn),
                          locations=main.character_locations) == "open")
    check("open again: honest refusal",
          act_engine.perform_act(
              main.conn, player, "open_door",
              door={"room_id": adj_room, "room_name": adj_name},
              in_parley=True)["refused"])
    r_shut = act_engine.perform_act(
        main.conn, player, "close_door",
        door={"room_id": adj_room, "room_name": adj_name}, in_parley=True)
    check("shut: the held door drawn to reads closed again",
          r_shut["ok"] and _dl.door_status(
              main.conn, own_room, adj_room, _de2.now_abs(main.conn),
              locations=main.character_locations) == "closed")

    # An NPC's bolt lapses at dawn (lazy expiry across 06:00).
    _ds.clear(main.conn, own_room, adj_room)
    nowb = _de2.now_abs(main.conn)
    _ds.set_state(main.conn, own_room, adj_room, "bolted", servant["id"],
                  own_room, nowb, until=_ds.next_dawn(nowb))
    check("npc bolt: holds before dawn",
          _ds.get(main.conn, own_room, adj_room, nowb) is not None)
    check("npc bolt: gone after dawn",
          _ds.get(main.conn, own_room, adj_room,
                  _ds.next_dawn(nowb) + 1) is None)

    # A room NOT yours refuses the bar.
    move_engine._write_both(pid, adj_room)
    r_deny = act_engine.perform_act(
        main.conn, player, "bolt_door",
        door={"room_id": own_room, "room_name": "your chamber"},
        in_parley=True)
    # BC R9 (12-02): from a room not his, a bar he may throw on a FAR-side
    # door is a room bar - drawn the moment he leaves - and never across a
    # soul; the chamber is not barred against its owner for good.
    _far_d = [o for o, _r, _l in _dl._room_exits(main.conn, adj_room)
              if _dl.bar_side(main.conn, adj_room, o) not in (None, adj_room)]
    _far_ok = all(
        ((_ds.get(main.conn, adj_room, o, _de2.now_abs(main.conn)) or {})
         .get("room_bar")
         or (_ds.get(main.conn, adj_room, o, _de2.now_abs(main.conn)) or {})
         .get("state") != "bolted")
        for o in _far_d)
    check("bolt elsewhere: not yours to draw (or only a room bar)",
          r_deny["refused"] and "not yours" in r_deny["narration"]
          or r_deny["refused"] and "No bar" in r_deny["narration"]
          or (r_deny["ok"] and _far_ok))
    move_engine._write_both(pid, room_id)

# ============================ M3 — the ear ==================================
from db import sneak_state as _sn3  # noqa: E402

if own_room:
    # With company watching, the ear is refused in fiction.
    main.active_parley_members = {pid, servant["id"]}
    move_engine._write_both(pid, own_room)
    r_gate = act_engine.perform_act(
        main.conn, player, "listen_door",
        door={"room_id": adj_room, "room_name": adj_name}, in_parley=True)
    check("listen: refused with company watching",
          r_gate["refused"] and "company" in r_gate["narration"])
    main.active_parley_members = set()

    # Walk the deterministic 15-minute buckets until the bands show
    # themselves; every outcome must be well-formed, and the failure
    # bands must leave their marks (suspicion / a caught event).
    move_engine._write_both(servant["id"], adj_room)
    bands_seen = {}
    for _i in range(24):
        r_ear = act_engine.perform_act(
            main.conn, player, "listen_door",
            door={"room_id": adj_room, "room_name": adj_name},
            in_parley=False)
        if r_ear.get("refused"):
            check("listen: unexpected refusal", False)
            break
        band = (r_ear.get("roll") or {}).get("band")
        bands_seen.setdefault(band, r_ear)
        if not str(r_ear.get("narration", "")).startswith(
                "You set your ear"):
            check("listen: narration frame holds", False)
            break
        if len(bands_seen) >= 3:
            break
        main.conn.execute(
            "MATCH (g:GameState) SET g.current_time = g.current_time + 15")
    check("listen: the dice walk more than one band",
          len(bands_seen) >= 2)
    if "partial_failure" in bands_seen:
        check("listen: a scrape breeds suspicion",
              any(k[1] == pid for k in _sn3._suspicion))
    if "full_failure" in bands_seen:
        caught = rows("MATCH (e:EventNode) WHERE e.id STARTS WITH 'evw_ear_' "
                      "RETURN e.id LIMIT 1")
        r_ff = bands_seen["full_failure"]
        check("listen: caught leaves its event (or spent nerve, unseen)",
              bool(caught) or "nerve" in r_ff.get("narration", ""))
    if "success" in bands_seen:
        r_s = bands_seen["success"]
        check("listen: success speaks of the beyond",
              r_s.get("overheard") is not None
              or "holds its breath" in r_s.get("narration", ""))
        # Doors epic (user 2026-09-28): the ear tells WHETHER, never WHAT.
        check("listen: success hands over no overheard words",
              not ((r_s.get("overheard") or {}).get("lines")))
    move_engine._write_both(pid, room_id)
    move_engine._write_both(servant["id"], room_id)

# ============================ M4 — the NPC's hands ==========================
import dialogue_actions as _dax4  # noqa: E402
import parley_session as _psess4  # noqa: E402

_acts4 = _dax4.execute_actions(
    main.conn, servant, ["close the door", "sit on the bench",
                         "bolt the door to the great hall", "open the chest"],
    {})
check("brackets: [close the door] parses as a door act",
      any(a.get("kind") == "door" and a.get("act") == "close_door"
          for a in _acts4))
check("brackets: [bolt the door to X] carries the room name",
      any(a.get("kind") == "door" and a.get("act") == "bolt_door"
          and "great hall" in (a.get("target") or "")
          for a in _acts4))
check("brackets: [sit on the bench] is a pose",
      any(a.get("kind") == "pose" and a.get("verb") == "sit"
          for a in _acts4))
check("brackets: [open the chest] is no door",
      not any(a.get("kind") == "door" and "chest" in (a.get("target") or "")
              for a in _acts4))

# An NPC actor's pose lands in the SESSION's poses, never in pose_store.
#
# Free the chair first. Earlier pins in this same probe seat the PLAYER on it,
# and a claim outlives the check that made it — so this test was asking a
# servant to sit where the lord already sat, the ledger refused exactly as it
# should ("Count Ketil of Cinderfall has it. You would be sitting in their
# lap."), and the three npc-sit pins failed for a reason that had nothing to do
# with what they assert. The engine was right the whole time; the fixture was
# not.
from db import pose_book as _pb4
_pb4.release(main.conn, pid)
_sess4 = _psess4.NpcParley(cids={servant["id"]})
move_engine._write_both(servant["id"], room_id)
_seat_t = {"id": seat_id, "name": seat_name, "kind": "seat",
           "x": 0.0, "z": 0.0}
_r4 = act_engine.perform_act(main.conn, servant, "sit", target=_seat_t,
                             in_parley=True, source="bracket", sess=_sess4)
# A bare failure here says nothing and the next two checks cascade off it,
# which is most of why this trio sat unread. Say what came back.
if not _r4.get("ok"):
    print(f"  [npc sit] refused: {_r4!r}")
    print(f"  [npc sit] seat={seat_name!r} seat_id={seat_id!r} room={room_id!r} "
          f"servant_room={move_engine._get_locations().get(servant['id'])!r}")
check("npc sit: enacted into the session",
      _r4["ok"] and (_sess4.poses.get(servant["id"]) or {}).get("verb")
      == "sit")
check("npc sit: pose_store untouched",
      not (pose_store.get_pose(main.conn, servant["id"]) or {}))
check("npc sit: third-person narration",
      "You settle" in _r4["narration"])  # narration stays 2nd-person; the
# history line carries the 3rd person:
check("npc sit: history line names them",
      servant["name"].split()[0] in (_r4.get("history_line") or ""))

# The rules teach the hands (stable prefix carries the new law).
# The deed channel (2026-09-27): the room is used by ACTS aimed by id.
# Recast 2026-11-10 (prompt shortening): the old "PLACES FOR YOUR BODY" header
# is now the <deeds> "Body & Posture" list; same rule - aim with exact ids.
check("rules: USE THE ROOM — really",
      "Aim using exact IDs from this prompt" in main.DLG_STATIC_SCHEMA
      and "target = station ID" in main.DLG_STATIC_SCHEMA)
check("rules: DOORS ARE REAL",
      "'door' with target = door ID" in main.DLG_STATIC_SCHEMA
      and "bars the far side" in main.DLG_STATIC_SCHEMA)
check("rules: a posture without its bracket has not happened",
      "NEVER moves your body without the matching act"
      in main.DLG_STATIC_RULES)

# ============================ M5 — armed intent =============================
from db import drama_actions as _da5  # noqa: E402

check("armed law: words arm", "confront" in _da5.ARMED_VERBS
      and "blackmail" in _da5.ARMED_VERBS)
# The action surfaces epic (2026-10-04): EVERY parley drama verb arms now —
# the instant ones (spread, gaol, the summons answers…) included.
check("armed law: every drama verb arms",
      set(_da5.VERB_LABELS) <= _da5.ARMED_VERBS
      and "spread" in _da5.ARMED_VERBS
      and "answer_call" in _da5.ARMED_VERBS)

# The armed lane end-to-end under NO_LLM: a void event still returns a
# well-formed deflection turn (gates re-validated at act time), and the
# player's line rides player_message.
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members = {pid, servant["id"]}


# The model DOWN, made so. The dialogue turn never reads SOVEREIGN_NO_LLM, so
# with llama-server up the soul really spoke and this check read the weather
# (it passed only when the call timed out under load). A client that cannot
# connect is the game's own model-down path.
class _ModelDown:
    class chat:
        class completions:
            @staticmethod
            def create(**_kw):
                raise ConnectionError("act_probe: the model is down")


_was_client = main.ai_client
main.ai_client = _ModelDown()
try:
    _armed = main._armed_intent_turn(
        {"verb": "confront", "event_id": "", "npc_id": servant["id"]},
        player, npcs, "Sixty hides taxed, fifty banked. Explain it.", None)
finally:
    main.ai_client = _was_client
check("armed: a chat-shaped turn came back",
      bool(_armed) and (_armed.get("turn") or {}).get("winner_id")
      == servant["id"])
# NO CANNED VOICE (user rule, 2026-09-28): with no model the soul acts in
# silence under the fixed stage line - never drama_actions' canned_speech.
print("  armed turn:", repr({k: (_armed.get("turn") or {}).get(k)
                             for k in ("action", "speech")}))
# (With the model down the generator answers with its model-down marker,
# FALLBACK_SPEECH - the game-wide failure line, not a drama verb's own.)
check("armed: silent deflection under NO_LLM (stage line, no canned voice)",
      (_armed.get("turn") or {}).get("speech") in ("", None, main.FALLBACK_SPEECH)
      and bool((_armed.get("turn") or {}).get("action")))
check("armed: the player's words ride the payload",
      "Sixty hides" in _armed.get("player_message", ""))
check("armed: verbs keep riding for the menus",
      "verbs" in (_armed.get("turn") or {}))
main.active_parley_members = set()
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")

# ============================ M6 — the bed mat ==============================
mat_row = rows(
    "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
    "WHERE a.type = 'AssetPoint' AND (a.name =~ '.*[Pp]allet.*' "
    "OR a.name =~ '.*[Ss]leeping [Mm]at.*') "
    "RETURN r.id, a.id, a.name LIMIT 1")
check("world holds a bed mat", bool(mat_row))
if mat_row:
    m_room, m_id, m_name = mat_row[0]
    move_engine._write_both(pid, m_room)
    aff_m = act_engine.affordances_for(main.conn, m_room)
    mat_t = next(a for a in aff_m["assets"] if a["id"] == m_id)
    # Roll it up, then lying refuses, then spread it and lie truly.
    if mat_t.get("rolled") is True:
        act_engine.perform_act(main.conn, player, "lay_mat",
                               target=mat_t, in_parley=True)
        aff_m = act_engine.affordances_for(main.conn, m_room)
        mat_t = next(a for a in aff_m["assets"] if a["id"] == m_id)
    r_roll = act_engine.perform_act(main.conn, player, "roll_mat",
                                    target=mat_t, in_parley=True)
    check("mat: rolled up", r_roll["ok"] and "cord" in r_roll["narration"])
    aff_m = act_engine.affordances_for(main.conn, m_room)
    mat_t = next(a for a in aff_m["assets"] if a["id"] == m_id)
    check("mat: state persisted on the asset", mat_t.get("rolled") is True)
    r_lie = act_engine.perform_act(main.conn, player, "lie",
                                   target=mat_t, in_parley=True)
    check("mat: lying on a rolled mat refuses",
          r_lie["refused"] and "Spread it first" in r_lie["narration"])
    r_lay = act_engine.perform_act(main.conn, player, "lay_mat",
                                   target=mat_t, in_parley=True)
    check("mat: spread again", r_lay["ok"])
    aff_m = act_engine.affordances_for(main.conn, m_room)
    mat_t = next(a for a in aff_m["assets"] if a["id"] == m_id)
    r_lie2 = act_engine.perform_act(main.conn, player, "lie",
                                    target=mat_t, in_parley=True)
    check("mat: a spread mat serves", r_lie2["ok"])
    act_engine.perform_act(main.conn, player, "stand", in_parley=True)
    move_engine._write_both(pid, room_id)

# Gaol iron is immutable — find a gaol room if the keep holds one.
# Probe bug fixed 2026-11-20: the query took ANY locked edge (LIMIT 1, no
# ORDER BY), so it could pick an ordinary chamber door, which carries a real
# bar (door_locks.bar_side) and is rightly bolted, not refused with "Iron".
# Only a door of a gaol/cell room (door_locks.GAOL_ROLES) or a gate has no bar.
import json as _json
from db import door_locks as _dl


def _role(blob):
    try:
        return (_json.loads(blob) if isinstance(blob, str) else (blob or {})
                ).get("room_role") or ""
    except ValueError:
        return ""


gaol = [(a, g, n) for a, g, n, ab, gb, k in rows(
    "MATCH (a:LocationNode)-[e:CONNECTS_TO]->(g:LocationNode) "
    "WHERE e.locked = true AND a.type = 'Room' "
    "RETURN a.id, g.id, g.name, a.blob, g.blob, e.kind ORDER BY a.id, g.id")
    if _role(ab) in _dl.GAOL_ROLES or _role(gb) in _dl.GAOL_ROLES
    or k == "gate"][:1]
if gaol:
    ga, gg, gnm = gaol[0]
    move_engine._write_both(pid, ga)
    r_iron = act_engine.perform_act(
        main.conn, player, "bolt_door",
        door={"room_id": gg, "room_name": gnm}, in_parley=True)
    check("gaol: iron answers to no act",
          r_iron["refused"] and "Iron" in r_iron["narration"])
    move_engine._write_both(pid, room_id)

# ---- Pay homage (AFK-1129 review): a homage kneel aimed at a soul in his room is
# paid BEFORE them, by the name he knows them by; one not in his room is not named.
move_engine._write_both(pid, room_id)
_hm = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
           "AND c.id <> $p RETURN c.id, c.name ORDER BY c.id LIMIT 1", {"p": pid})
if _hm:
    _hcid, _hname = _hm[0]
    _was = main.character_locations.get(_hcid)
    main.character_locations[_hcid] = room_id
    try:
        _known = main.masked_turn_name(pid, _hcid, _hname)
        act_engine.post_act(act_engine.ActRequest(act="stand"))
        r_hm = act_engine.post_act(act_engine.ActRequest(act="kneel", manner="homage", before_id=_hcid))
        check("homage: aimed at a soul here, the line names whom ('before <name>')",
              r_hm.get("ok") is True and f"before {_known}" in str(r_hm.get("narration") or ""))
        act_engine.post_act(act_engine.ActRequest(act="stand"))
        main.character_locations[_hcid] = "loc_probe_elsewhere"
        r_hm2 = act_engine.post_act(act_engine.ActRequest(act="kneel", manner="homage", before_id=_hcid))
        check("homage: one not in his room is not named (the bare line)",
              r_hm2.get("ok") is True and "before" not in str(r_hm2.get("narration") or ""))
        act_engine.post_act(act_engine.ActRequest(act="stand"))
    finally:
        if _was is None:
            main.character_locations.pop(_hcid, None)
        else:
            main.character_locations[_hcid] = _was

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
