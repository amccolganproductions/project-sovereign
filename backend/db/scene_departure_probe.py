"""P3.7 offline probe: leaving a scene and carrying it (departures, foot travel,
ride-talk interrupt, toll column keeper, Inn/County reload).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe scene_departure_probe

Covers:
  D1  _travel_set_out mid-talk with a mustered arm partner and an unmustered tail:
      parley closed (parley_closed True), hold released, pose_book clear, tails/leads
      ended, mustered partner rides while unmustered stays, and nobody is withdrawn
      "home" after the journey registered.
  D2  a refused _travel_set_out (not_yet 409) tears nothing down.
  D3  travel_continue from a halt tears down an open parley/hold/pose_book/tails and
      returns parley_closed True.
  D4  passage.embark / passage_embark mid-talk with an arm partner (R-W3 #9):
      refused for coin tears nothing down; funded embark puts her in the ship's party,
      releases her hold, closes the talk (parley_closed True), clears pose_book/tails.
  D5  /api/player/travel with a walker returns parley_kept True and re-points the pose
      to the new node (ref == final, no x/z); without a walker returns parley_kept False.
  D6  ride interrupt through /api/chat closes the talk ONCE (R-W3 #2: close_scene_memories
      and fire_reckoning each called once, ride block says parley_closed True,
      on_parley_exit records RIDE_CUT_SHORT_HOW) in both active and settled branches.
  D7  travel_column during a toll halt lists the keeper after the lord (present[0] == pid,
      R12) with enriched presence fields (G#32).
  D8  G#12 (4) Inn/County reload: P1.5's seat_lord_indoors keeps a lord saved with a pose
      on a non-Room County node (stands_where_saved).
"""
import contextlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

from fastapi import HTTPException  # noqa: E402
import main  # noqa: E402
import move_engine  # noqa: E402
import parley_turn as pt  # noqa: E402
import player_api  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
from db import (  # noqa: E402
    departure,
    drama_engine,
    idle_engine as ie,
    journey_runtime as jr,
    lieges,
    passage,
    pose_book,
    pose_store,
    purse,
    sea_lanes,
    tolls,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))
    return bool(cond)


def q_rows(query, params=None):
    res = main.conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _place(cid, node_id):
    main.conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": cid})
    main.conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node_id})
    main.character_locations[cid] = node_id


def _arm_follow(cid, name, pid, abreast=True):
    now = drama_engine.now_abs(main.conn)
    ie._note(cid)["follow"] = {
        "t_cid": pid, "t_name": "The Lord", "is_player": True,
        "seeker_name": name, "reason": "arm in arm" if abreast else "follow",
        "on_lost": "end", "stalls": 0, "started_min": now, "last_step_min": now,
        "last_step_tick": ie._pulse_tick["n"], "started_tick": ie._pulse_tick["n"],
        "abreast": abreast, "max_min": 9999,
    }


def _open_parley(pid, *cids):
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members.update([pid, *cids])
    main.session_history = main._when.RoomTranscript()


def _book_seat(cid, room_id):
    book = pose_book._load(main.conn)
    book[cid] = {"room": room_id, "station": f"probe_seat_{cid}",
                 "stance": "seated", "until": None}
    pose_book._save(main.conn, book)


def _has_seat(cid):
    return cid in pose_book._load(main.conn)


def _reset_scene(pid, *cids):
    main._clear_parley_state()
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
    ie._held_poses.clear()
    for cid in (pid, *cids):
        ie._notes.pop(cid, None)
        pose_book.release(main.conn, cid)
    tick_engine._save_journeys([])
    travel_api._save_pending(None)


def _pending_trip(pid, frm, to, to_name, comp_ids, depart_at, trip_id):
    row = {
        "v": 2, "trip_id": trip_id, "char_id": pid, "char_name": "The Lord",
        "from": frm, "to": to, "is_player": True, "state": "riding",
        "mode": "horse", "auto": False, "leg_index": 0, "provisions": 6,
        "minutes_total": 120, "minutes_done": 0, "delay_min": 0,
        "itinerary": [{"leg": 0, "day": 1, "road": "kings", "m0": 0, "m1": 120,
                       "f0": 0.0, "f1": 1.0, "stop": {"type": "arrive"}}],
        "party": {"leader": pid, "companions": list(comp_ids),
                  "knights": [], "guards": [], "carriage": False},
    }
    return {
        "trip_id": trip_id,
        "depart_at": depart_at,
        "to_name": to_name,
        "eta_days": 1,
        "gold_cost": 0,
        "muster": {"kind": "node", "node": frm, "name": "Muster"},
        "answers": {c: "yes" for c in comp_ids},
        "row": row,
    }


def _mint_docks(settlement_id, tag):
    sid, rid = f"loc_p37_docks_{tag}", f"loc_p37_docks_{tag}_room"
    if q_rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": sid}):
        return sid, rid
    blob = json.dumps({"charter_category": "Function", "charter_subcategory": "Docks",
                       "parent_settlement_id": settlement_id, "local_x": 0.0, "local_y": 0.0,
                       "angle": 0.0})
    main.conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'Wharf & Docks', type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 20.0, height: 20.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', "
        "visual_buildings: '', visual_roads: ''})", {"id": sid, "blob": blob})
    main.conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'Quay', type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: '{}', footprint: '', "
        "visual_buildings: '', visual_roads: ''})", {"id": rid})
    main.conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                      "CREATE (a)-[:CONTAINS]->(b)", {"a": settlement_id, "b": sid})
    main.conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                      "CREATE (a)-[:CONTAINS]->(b)", {"a": sid, "b": rid})
    return sid, rid


def _mint_toll_house(county_id, keeper_cid):
    sid = "loc_p37_toll_house"
    if not q_rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": sid}):
        blob = json.dumps({"charter_category": "Toll", "charter_subcategory": "Toll House",
                           "county_id": county_id})
        main.conn.execute(
            "CREATE (s:LocationNode {id: $id, name: 'Probe Toll House', type: 'Structure', "
            "x: 0.0, y: 0.0, elevation: 0.0, local_x: 50.0, local_y: 50.0, "
            "width: 10.0, height: 10.0, z_level: 0, polygon: '', footprint: '', "
            "blob: $blob, visual_buildings: '', visual_roads: ''})",
            {"id": sid, "blob": blob})
        main.conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                          "CREATE (a)-[:CONTAINS]->(b)", {"a": county_id, "b": sid})
    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = list_concat(c.roles, ['Toll Keeper'])",
        {"id": keeper_cid})
    _place(keeper_cid, sid)
    return sid


def finish():
    print(f"\n=== {len(PASSED)} passed, {len(FAILED)} failed ===")
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1 if FAILED else 0)


def run():
    conn = main.conn
    main.ai_client = None
    pid = lieges.player_id(conn)
    home_fort = move_engine._home_fort(pid) if pid else None
    npcs = q_rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "RETURN c.id, c.name ORDER BY c.id LIMIT 6")
    towns = q_rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
        "RETURN l.id, l.name ORDER BY l.id LIMIT 4")
    if not pid or not home_fort or len(npcs) < 4 or len(towns) < 2:
        print("SKIP: insufficient world fixtures for scene_departure_probe")
        sys.exit(0)

    A_id, A_name = npcs[0]
    B_id, B_name = npcs[1]
    C_id, _C_name = npcs[2]
    D_id, _D_name = npcs[3]
    town_a, town_a_name = towns[0]
    town_b, town_b_name = towns[1]
    now = travel_api._abs_now()

    # Ensure no siege blocks set_out / continue on this copy
    conn.execute("MATCH (w:WarNode) SET w.status = 'ended'")

    # -----------------------------------------------------------------------
    # D1 + D2: _travel_set_out (refused vs committed)
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, B_id)
    _place(pid, town_a)
    _place(A_id, town_a)
    _place(B_id, town_a)
    _open_parley(pid, A_id)
    _arm_follow(A_id, A_name, pid, abreast=True)
    _arm_follow(B_id, B_name, pid, abreast=False)
    _book_seat(pid, town_a)
    _book_seat(A_id, town_a)

    # D2: refused set_out (not_yet) tears NOTHING down
    travel_api._save_pending(
        _pending_trip(pid, town_a, town_b, town_b_name, [A_id], now + 180, "p37_refused"))
    refused_code = None
    try:
        travel_api._travel_set_out(travel_api.SetOutBody())
    except HTTPException as exc:
        refused_code = exc.status_code
    check("D2 refused set_out returns 409 not_yet", refused_code == 409)
    check("D2 refused set_out leaves parley open",
          A_id in main.active_parley_members)
    check("D2 refused set_out leaves arm hold and tails intact",
          A_id in ie.player_tails(parked=True) and B_id in ie.player_tails(parked=True))
    check("D2 refused set_out leaves pose_book intact",
          _has_seat(pid) and _has_seat(A_id))

    # D1: committed set_out mid-talk with mustered arm partner A and unmustered tail B
    order_log = []
    orig_send_home = travel_api._send_left_behind_home
    orig_reg = tick_engine.register_journey

    def _spy_send_home(row, p_id):
        order_log.append("send_left_behind_home")
        return orig_send_home(row, p_id)

    def _spy_reg(row):
        order_log.append("register_journey")
        return orig_reg(row)

    travel_api._save_pending(
        _pending_trip(pid, town_a, town_b, town_b_name, [A_id], now - 10, "p37_set_out"))
    travel_api._send_left_behind_home = _spy_send_home
    tick_engine.register_journey = _spy_reg
    try:
        res_so = travel_api._travel_set_out(travel_api.SetOutBody())
    finally:
        travel_api._send_left_behind_home = orig_send_home
        tick_engine.register_journey = orig_reg

    j_so = travel_api._player_journey()
    check("D1 set_out succeeds and reports parley_closed True",
          bool(res_so.get("ok")) and res_so.get("parley_closed") is True, str(res_so))
    check("D1 parley is closed after set_out",
          not main.active_parley_members
          and q_rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "solo")
    check("D1 arm hold and all tails are released",
          not ie.walking_holds_of(pid) and not ie.player_tails(parked=True))
    check("D1 pose_book bookings of the departing party are released",
          not _has_seat(pid) and not _has_seat(A_id))
    check("D1 mustered partner A rides, unmustered B stays behind",
          bool(j_so) and A_id in (j_so["party"].get("companions") or [])
          and B_id not in (j_so["party"].get("companions") or []))
    check("D1 nobody is withdrawn home after register_journey",
          order_log == ["send_left_behind_home", "register_journey"], str(order_log))

    # -----------------------------------------------------------------------
    # D3: travel_continue tears down open halt scene
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, B_id)
    j_halt = {
        "v": 2, "trip_id": "p37_cont", "char_id": pid, "char_name": "The Lord",
        "from": town_a, "to": town_b, "is_player": True, "state": "at_stop",
        "mode": "horse", "auto": False, "leg_index": 0, "provisions": 6,
        "minutes_total": 240, "minutes_done": 120, "delay_min": 0,
        "itinerary": [
            {"leg": 0, "day": 1, "road": "kings", "m0": 0, "m1": 120,
             "f0": 0.0, "f1": 0.5, "stop": {"type": "camp", "name": "Roadside"}},
            {"leg": 1, "day": 2, "road": "kings", "m0": 120, "m1": 240,
             "f0": 0.5, "f1": 1.0, "stop": {"type": "arrive"}},
        ],
        "party": {"leader": pid, "companions": [A_id], "knights": [], "guards": []},
    }
    tick_engine.register_journey(j_halt)
    travel_api.ensure_camp(conn)
    _place(pid, travel_api.CAMP_ROOM_ID)
    _place(A_id, travel_api.CAMP_ROOM_ID)
    _open_parley(pid, A_id)
    _arm_follow(A_id, A_name, pid, abreast=True)
    _book_seat(pid, travel_api.CAMP_ROOM_ID)
    _book_seat(A_id, travel_api.CAMP_ROOM_ID)

    res_cn = travel_api.travel_continue(travel_api.ContinueBody(inn_supper=False))
    check("D3 travel_continue reports parley_closed True",
          bool(res_cn.get("ok")) and res_cn.get("parley_closed") is True, str(res_cn))
    check("D3 travel_continue closes parley, releases holds/tails/seats",
          not main.active_parley_members and not ie.walking_holds_of(pid)
          and not ie.player_tails(parked=True)
          and not _has_seat(pid) and not _has_seat(A_id))

    # -----------------------------------------------------------------------
    # D4: passage.embark / passage_embark (R-W3 #9)
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, B_id)
    ports = sea_lanes.ports(conn)
    by_comp = {}
    for s_id, info in sorted(ports.items()):
        by_comp.setdefault(info["component"], []).append(s_id)
    port_pair = None
    for comp_key in sorted(by_comp, key=lambda k: (-len(by_comp[k]), str(k))):
        ms = by_comp[comp_key]
        if len(ms) >= 2:
            for pa_id in ms[:6]:
                for pb_id in ms[:12]:
                    if pa_id != pb_id and sea_lanes.itinerary(conn, pa_id, pb_id):
                        port_pair = (pa_id, pb_id)
                        break
                if port_pair:
                    break
        if port_pair:
            break
    if port_pair:
        src_port, dst_port = port_pair
        docks_sid, docks_room = _mint_docks(src_port, "p37")
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.roles = list_concat(c.roles, ['Dockmaster'])",
            {"id": C_id})
        _place(C_id, docks_sid)
        _place(pid, docks_room)
        _place(A_id, docks_room)
        _open_parley(pid, A_id)
        _arm_follow(A_id, A_name, pid, abreast=True)
        _book_seat(pid, docks_room)
        _book_seat(A_id, docks_room)
        old_gold = purse.balance(conn, ("char", pid))
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 0", {"id": pid})

        # Refused for coin: tears NOTHING down
        r_nocoin = passage.embark(conn, pid, dst_port, structure_id=docks_sid)
        check("D4 embark refused for coin returns no_coin",
              not r_nocoin.get("ok") and r_nocoin.get("reason") == "no_coin", str(r_nocoin))
        check("D4 refused embark leaves parley, arm hold, and seats standing",
              A_id in main.active_parley_members
              and A_id in ie.player_tails(parked=True)
              and _has_seat(pid) and _has_seat(A_id))

        # Funded embark through route: arm partner boards AND hold/parley/seats torn down
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 50000", {"id": pid})
        r_em = travel_api.passage_embark(
            travel_api.EmbarkBody(dest_id=dst_port, structure_id=docks_sid))
        j_em = travel_api._player_journey()
        ship_party = (set((j_em or {}).get("party", {}).get("companions") or ())
                      | set((j_em or {}).get("party", {}).get("knights") or ()))
        check("D4 passage_embark succeeds with parley_closed True",
              bool(r_em.get("ok")) and r_em.get("parley_closed") is True, str(r_em))
        check("D4 arm partner A boarded the ship", A_id in ship_party, str(ship_party))
        check("D4 embark closed parley, released arm hold, cleared seats/tails",
              not main.active_parley_members and not ie.walking_holds_of(pid)
              and not ie.player_tails(parked=True)
              and not _has_seat(pid) and not _has_seat(A_id))
        conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g",
                     {"id": pid, "g": int(old_gold)})
    else:
        print("NOTE: skipping D4 embark checks (world has no pair of coastal ports on one sea)")

    # -----------------------------------------------------------------------
    # D5: /api/player/travel parley_kept + pose re-point (no x/z)
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, B_id)
    keep_rooms = [
        r[0] for r in q_rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 10", {"f": home_fort})
        if not move_engine._town_grounds_of(r[0])
    ]
    if keep_rooms:
        keep_room = keep_rooms[0]
        _place(pid, keep_room)
        _place(A_id, keep_room)
        pose_store.set_pose(conn, pid, {"kind": "room", "ref": keep_room,
                                        "x": 11.5, "z": 22.5, "walk_carry_m": 0.0})
        _open_parley(pid, A_id)
        _arm_follow(A_id, A_name, pid, abreast=False)
        res_tr = player_api.player_travel(
            player_api.PlayerTravelBody(target_id=home_fort, mode="foot"))
        new_pose = pose_store.get_pose(conn, pid) or {}
        check("D5 /api/player/travel with walker returns parley_kept True",
              res_tr.get("parley_kept") is True, str(res_tr.get("parley_kept")))
        check("D5 pose is re-pointed to new node with no x/z",
              new_pose.get("ref") == home_fort
              and "x" not in new_pose and "z" not in new_pose
              and new_pose.get("kind") == "settlement", str(new_pose))
        # Now travel back with NO walker -> parley_kept False
        _reset_scene(pid, A_id)
        _place(pid, home_fort)
        res_tr2 = player_api.player_travel(
            player_api.PlayerTravelBody(target_id=keep_room, mode="foot"))
        pose2 = pose_store.get_pose(conn, pid) or {}
        check("D5 /api/player/travel without walker returns parley_kept False",
              res_tr2.get("parley_kept") is False, str(res_tr2.get("parley_kept")))
        check("D5 pose re-points to room node with kind 'room' and no x/z",
              pose2.get("ref") == keep_room and pose2.get("kind") == "room"
              and "x" not in pose2 and "z" not in pose2, str(pose2))

    # -----------------------------------------------------------------------
    # D6: Ride interrupt through /api/chat closes ONCE (R-W3 #2)
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, B_id)
    conn.execute("MATCH (g:GameState) SET g.current_time = 540")
    travel_api.ensure_column(conn)
    j_ride = {
        "v": 2, "trip_id": "p37_ride_int", "char_id": pid, "char_name": "The Lord",
        "from": home_fort, "to": town_a, "is_player": True, "state": "riding",
        "mode": "horse", "auto": False, "leg_index": 0, "provisions": 6,
        "minutes_total": 120, "minutes_done": 55, "delay_min": 0,
        "itinerary": [
            {"leg": 0, "day": 1, "road": "kings", "m0": 0, "m1": 60,
             "f0": 0.0, "f1": 0.5, "stop": {"type": "camp", "name": "Wayside"}},
            {"leg": 1, "day": 2, "road": "kings", "m0": 60, "m1": 120,
             "f0": 0.5, "f1": 1.0, "stop": {"type": "arrive"}},
        ],
        "party": {"leader": pid, "companions": [A_id], "knights": [], "guards": []},
    }
    tick_engine.register_journey(j_ride)
    _place(pid, travel_api.COLUMN_ROOM_ID)
    _place(A_id, travel_api.COLUMN_ROOM_ID)
    _open_parley(pid, A_id)

    close_counts = {"mem": 0, "reck": 0}
    orig_csm, orig_fr = main.close_scene_memories, main.fire_reckoning
    orig_sel, orig_res = pt.select_speaker, pt.resolve_turn

    def _spy_csm(*a, **kw):
        close_counts["mem"] += 1
        return orig_csm(*a, **kw)

    def _spy_fr(*a, **kw):
        close_counts["reck"] += 1
        return orig_fr(*a, **kw)

    def _stub_select(*a, **kw):
        return {"winning_id": A_id, "highest_bid": 80,
                "bids": {A_id: {"score": 80, "motive": "reply"}},
                "bidding_prompt": "", "settled": False}

    def _stub_resolve(*a, **kw):
        return {
            "speech": "We make good time.", "roll": None,
            "end_parley_requested": False, "display_action": "",
            "display_speech": "We make good time.", "move_to": None,
            "leave_room": False, "emote": None, "actions": [],
            "deeds": [], "roster_events": [], "deep_prompt": "",
            "thought": "",
        }

    main.close_scene_memories = _spy_csm
    main.fire_reckoning = _spy_fr
    pt.select_speaker = _stub_select
    pt.resolve_turn = _stub_resolve
    ie.set_paused(True)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            chat_out = main.post_chat_turn(main.ChatRequest(message="How far to the halt?"))
    finally:
        ie.set_paused(False)
        main.close_scene_memories = orig_csm
        main.fire_reckoning = orig_fr
        pt.select_speaker = orig_sel
        pt.resolve_turn = orig_res

    jr_blk = chat_out.get("journey_ride") or {}
    check("D6 ride interrupt sets interrupted and parley_closed True",
          jr_blk.get("interrupted") is True and jr_blk.get("parley_closed") is True,
          str(jr_blk))
    check("D6 close_scene_memories and fire_reckoning each called ONCE",
          close_counts["mem"] == 1 and close_counts["reck"] == 1, str(close_counts))
    check("D6 parley is closed after interrupted ride turn",
          not main.active_parley_members
          and q_rows("MATCH (g:GameState) RETURN g.current_mode")[0][0] == "solo")
    check("D6 on_parley_exit recorded RIDE_CUT_SHORT_HOW",
          (ie._note(A_id).get("last_parley") or {}).get("how") == departure.RIDE_CUT_SHORT_HOW,
          str(ie._note(A_id).get("last_parley")))

    # Settled branch on an interrupted ride: also closes ONCE and marks parley_closed
    _reset_scene(pid, A_id)
    conn.execute("MATCH (g:GameState) SET g.current_time = 540")
    j_ride2 = json.loads(json.dumps(j_ride))
    j_ride2.update({"trip_id": "p37_ride_int2", "state": "riding",
                    "minutes_done": 55, "leg_index": 0, "delay_min": 0,
                    "pending_event": None})
    tick_engine.register_journey(j_ride2)
    _place(pid, travel_api.COLUMN_ROOM_ID)
    _place(A_id, travel_api.COLUMN_ROOM_ID)
    _open_parley(pid, A_id)
    # Past lull tolerance so the low-bid turn enters the settled branch (not the lull branch).
    main.parley_lull_streak = main.PARLEY_LULL_TOLERANCE
    close_counts = {"mem": 0, "reck": 0}
    main.close_scene_memories = _spy_csm
    main.fire_reckoning = _spy_fr
    pt.select_speaker = lambda *a, **kw: {
        "winning_id": None, "highest_bid": -1, "bids": {},
        "bidding_prompt": "", "settled": True}
    ie.set_paused(True)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            chat_settled = main.post_chat_turn(main.ChatRequest(message="Quiet road."))
    finally:
        ie.set_paused(False)
        main.close_scene_memories = orig_csm
        main.fire_reckoning = orig_fr
        pt.select_speaker = orig_sel
    jr_s = chat_settled.get("journey_ride") or {}
    check("D6 settled branch on interrupted ride marks parley_closed and closes ONCE",
          chat_settled.get("settled") is True
          and jr_s.get("interrupted") is True and jr_s.get("parley_closed") is True
          and close_counts["mem"] == 1 and close_counts["reck"] == 1,
          str((chat_settled.get("settled"), jr_s, close_counts)))

    # -----------------------------------------------------------------------
    # D7: travel_column at a toll halt lists the keeper after the lord (G#32)
    # -----------------------------------------------------------------------
    _reset_scene(pid, A_id, D_id)
    county_rows = q_rows(
        "MATCH (c:LocationNode) WHERE c.type = 'County' "
        "RETURN c.id ORDER BY c.id LIMIT 1")
    if county_rows:
        toll_sid = _mint_toll_house(county_rows[0][0], D_id)
        j_toll = {
            "v": 2, "trip_id": "p37_toll", "char_id": pid, "char_name": "The Lord",
            "from": home_fort, "to": town_a, "is_player": True, "state": "event",
            "mode": "horse", "auto": False, "leg_index": 0, "provisions": 6,
            "minutes_total": 120, "minutes_done": 30, "delay_min": 0,
            "itinerary": [{"leg": 0, "day": 1, "road": "kings", "m0": 0, "m1": 120,
                           "f0": 0.0, "f1": 1.0, "stop": {"type": "arrive"}}],
            "party": {"leader": pid, "companions": [A_id], "knights": [], "guards": []},
            "pending_event": {
                "etype": "tollgate",
                "data": {"id": toll_sid, "name": "Probe Toll House",
                         "county_id": county_rows[0][0], "rate": 6},
            },
        }
        tick_engine.register_journey(j_toll)
        col = travel_api.travel_column(travel_api.ColumnBody(on=True))
        pres = col.get("present") or []
        pres_ids = [r["id"] for r in pres]
        k_id = (col.get("keeper") or {}).get("id")
        k_row = next((r for r in pres if r["id"] == k_id), None)
        r_row = next((r for r in pres if r["id"] == A_id), None)
        enrich_keys = {
            "following_you", "following_cid", "abreast", "pose_with",
            "hold", "leading_you", "lead", "in_earshot", "bearing", "top_role",
        }
        check("D7 toll column keeps lord at present[0] (R12)",
              bool(pres) and pres[0]["id"] == pid, str(pres_ids))
        check("D7 toll column appends keeper after the riders",
              bool(k_id) and k_id in pres_ids[1:] and pres_ids[-1] == k_id,
              str((k_id, pres_ids)))
        check("D7 keeper row is enriched by presence_payload (same keys as rider)",
              isinstance(k_row, dict) and isinstance(r_row, dict)
              and enrich_keys <= set(k_row.keys())
              and enrich_keys <= set(r_row.keys())
              and k_row.get("in_earshot") is True
              and "figure" in k_row and "body" in k_row,
              str((sorted(k_row.keys()) if isinstance(k_row, dict) else k_row,
                   sorted(r_row.keys()) if isinstance(r_row, dict) else r_row)))

    # -----------------------------------------------------------------------
    # D8: G#12 (4) Inn/County reload - P1.5 first-boot-only seat_lord_indoors
    # -----------------------------------------------------------------------
    _reset_scene(pid)
    if county_rows:
        county_id = county_rows[0][0]
        move_engine._write_both(pid, county_id)
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": county_id})
        said = main.seat_lord_indoors(conn)
        cur = q_rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id", {"p": pid})
        check("D8 County reload with ref-only pose stays stands_where_saved",
              said == "stands_where_saved" and bool(cur) and cur[0][0] == county_id,
              str((said, cur)))

    finish()


if __name__ == "__main__":
    run()
