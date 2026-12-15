"""
OUTDOOR STREET SIGHT FOR NPC ACTS (Wave 4 / W4.4, G#16) - outside the lord's
earshot scope, an NPC's act on a town street or estate is seen within
earshot.SEEN_M (50 m) of the actor (or the live scene's talk_spot), not across
the whole town node.

Pinned here (db/eyeshot.who_sees, db/pda_reaction._candidates/_apply):
  (a)  A pair embraces on a town street, with souls planted via earshot.note_spots
       at 10 m, 45 m, 120 m and a sleeper at 5 m: only the 10 m and 45 m souls
       are pda candidates (sleepers stay excluded; same-node rows set no on_street).
  (a1b) When the actor is a member of a live pinned scene on the street, distance
       is measured from npc_scene.talk_spot() (the 50 m circle moves with it).
  (a2) The lord on the street at 40 m is listed by who_sees(..., include_player=True)
       (and omitted with include_player=False); at 60 m he is not listed.
  (a3) A witness on ANOTHER street node (bailey / linked fort / hamlet) 20 m from
       the pair is a pda candidate with on_street=True and adjacent=False; an
       indoor keep soul in the spot map is never a candidate; a forced 'leave'
       reaction calls pda_reaction._leave with HER room, never the pair's; and
       moving indoors before _apply skips the reaction.
  (b)  An unplaced actor (no spot) is seen by nobody (fail closed).
  (c)  NEGATIVES / regressions: a keep room indoors keeps the whole-room answer;
       inside earshot.scope(...) for the lord, the lord's scope governs and NO
       row carries on_street; with the lord as actor outside earshot.scope, the
       existing path is unchanged.

No LLM. Runs on a COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe street_sight_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ["SOVEREIGN_NO_LLM"] = "1"

import main  # noqa: E402
import move_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import eyeshot  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import lieges  # noqa: E402
from db import npc_scene  # noqa: E402
from db import order_engine  # noqa: E402
from db import pda_reaction as pda  # noqa: E402
from db import pose_store  # noqa: E402
from db import send_out  # noqa: E402
from db import sneak_state  # noqa: E402

PASSED, FAILED = [], []
conn = main.conn


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


class _FakeMain:
    def __init__(self):
        self.witnessed_history = {}
        self.active_parley_members = set()


def _find_street_node():
    for ntype in ("Settlement", "Village", "Fortification"):
        node = next(
            (n for (n,) in rows(
                "MATCH (l:LocationNode) WHERE l.type = $t RETURN l.id ORDER BY l.id",
                {"t": ntype})
             if npc_scene._street_town(conn, {"room": n})),
            None,
        )
        if node is not None:
            return node, ntype
    return None, None


def _rooms_of_fort(fort_id):
    out = [r for (r,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
        {"f": fort_id})]
    out += [r for (r,) in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
        {"f": fort_id})]
    return list(dict.fromkeys(out))


def run():
    main.ai_client = None
    main.active_parley_members.clear()
    if npc_scene.live():
        npc_scene.close("probe: clean slate")
    ie._held_poses.clear()
    pda.reset()
    earshot.clear()

    pid = lieges.player_id(conn)
    node, ntype = _find_street_node()
    fort = move_engine._home_fort(pid) if pid else None
    if fort is None:
        f_rows = rows("MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
                      "RETURN l.id ORDER BY l.id LIMIT 1")
        fort = f_rows[0][0] if f_rows else None
    fort_rooms = _rooms_of_fort(fort) if fort else []
    keep_room = next((r for r in fort_rooms if move_engine.grounds_of(r) is None), None)
    if keep_room is None:
        keep_room = next(
            (r for (r,) in rows("MATCH (l:LocationNode) WHERE l.type = 'Room' "
                                "RETURN l.id ORDER BY l.id")
             if move_engine.grounds_of(r) is None),
            None,
        )

    conn.execute("MATCH (g:GameState) SET g.current_time = 720")
    now_min = int(de.now_abs(conn))
    today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
    held_now = set(send_out._held_cids() or ())
    souls = [
        c for c, dob in rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id")
        if c not in held_now and dob and today.year - dob.year >= 18
        and not ie._is_infant_cid(conn, c, now_min)
    ][:6]

    check("substrate: lord, street node, keep room, six grown free souls",
          bool(pid and node and fort and keep_room and len(souls) == 6),
          f"pid={pid} node={node}({ntype}) fort={fort} keep={keep_room} n={len(souls)}")
    if not (pid and node and fort and keep_room and len(souls) == 6):
        return finish()

    a, b, w10, w45, w120, w_extra = souls
    for c in souls:
        order_engine.clear(conn, c)

    orig_pose = pose_store.get_pose(conn, pid)
    orig_obs = sneak_state._observer_state
    orig_scene = npc_scene._scene
    orig_link = move_engine.castle_link
    orig_ss = npc_scene.street_spots
    orig_pick = pda.server_pick
    orig_model = pda.model_available
    orig_leave = pda._leave
    ASLEEP = set()
    sneak_state._observer_state = lambda m, hour, day_key: {
        "asleep": m.get("cid") in ASLEEP, "on_watch": False}
    FM = _FakeMain()

    try:
        # ---- (a) Town street: 10 m and 45 m see; 120 m and sleeper do not ----
        locs = {a: node, b: node, w10: node, w45: node, w120: node, w_extra: node, pid: node}
        ASLEEP.clear()
        ASLEEP.add(w_extra)
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 200.0, "z": 0.0, "station": None})
        earshot.note_spots(node, now_min, [
            {"id": a, "x": 0.0, "z": 0.0},
            {"id": b, "x": 1.0, "z": 0.0},
            {"id": w10, "x": 10.0, "z": 0.0},
            {"id": w45, "x": 45.0, "z": 0.0},
            {"id": w120, "x": 120.0, "z": 0.0},
            {"id": w_extra, "x": 5.0, "z": 0.0},
        ])
        cands = pda._candidates(conn, node, a, b, locs, now_min, pid)
        cand_ids = {w["cid"] for w in cands}
        check("(a) town street embrace: only 10 m and 45 m are pda candidates (not 120 m or sleeper)",
              cand_ids == {w10, w45}, f"got={sorted(cand_ids)}")
        check("(a) same-node street witnesses carry no on_street flag",
              all("on_street" not in w for w in cands), str(cands))

        # ---- (a1b) Live scene talk_spot moves the 50 m circle ----
        ASLEEP.clear()
        npc_scene._scene = {
            "a": {"cid": a}, "b": {"cid": b}, "joiners": [],
            "room": node, "spot": (100.0, 0.0), "spot_room": node, "axis": 0.0,
        }
        seen_spot = eyeshot.who_sees(conn, node, a, locs, now_min, include_player=False)
        spot_ids = {w["cid"] for w in seen_spot}
        check("(a1b) live scene talk_spot at (100,0): 120 m sees; 10 m and 45 m do not",
              w120 in spot_ids and w10 not in spot_ids and w45 not in spot_ids,
              f"got={sorted(spot_ids)}")
        npc_scene._scene = None

        # ---- (a2) Lord on the street at 40 m vs 60 m ----
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 40.0, "z": 0.0, "station": None})
        seen40 = eyeshot.who_sees(conn, node, a, locs, now_min, include_player=True)
        seen40_np = eyeshot.who_sees(conn, node, a, locs, now_min, include_player=False)
        check("(a2) lord at 40 m listed when include_player=True",
              pid in {w["cid"] for w in seen40}, f"got={[w['cid'] for w in seen40]}")
        check("(a2) lord at 40 m omitted when include_player=False",
              pid not in {w["cid"] for w in seen40_np})
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 60.0, "z": 0.0, "station": None})
        seen60 = eyeshot.who_sees(conn, node, a, locs, now_min, include_player=True)
        check("(a2) lord at 60 m NOT listed when include_player=True",
              pid not in {w["cid"] for w in seen60}, f"got={[w['cid'] for w in seen60]}")

        # ---- (a3) Cross-node witness on another street node (bailey / hamlet) ----
        link_now = move_engine.castle_link(node)
        if isinstance(link_now, dict) and link_now.get("estate"):
            est_bailey = next((r for r in _rooms_of_fort(node)
                               if move_engine.grounds_of(r) == node), None)
            second_node = est_bailey or earshot._hamlet_id(node)
        else:
            linked_fort = (link_now.get("fort_id")
                           if isinstance(link_now, dict) and link_now.get("town_id") == node
                           else None)
            if linked_fort is None:
                linked_fort = fort
                move_engine.castle_link = lambda n: (
                    {"town_id": node, "fort_id": linked_fort, "feat": {}}
                    if n in (node, linked_fort) else None)
            lf_bailey = next((r for r in _rooms_of_fort(linked_fort)
                              if move_engine.grounds_of(r) == linked_fort), None)
            second_node = lf_bailey or linked_fort

        check("(a3) substrate: a second street node distinct from the pair's node",
              bool(second_node and second_node != node), f"second={second_node} node={node}")
        w_bailey, w_indoors = w10, w45
        locs_a3 = {a: node, b: node, w_bailey: second_node, w_indoors: keep_room}
        fake_spots = {
            a: (0.0, 0.0), b: (1.0, 0.0),
            w_bailey: (20.0, 0.0), w_indoors: (5.0, 0.0),
        }
        npc_scene.street_spots = lambda _c, _t, cids, _p, _l: (
            None, {c: fake_spots.get(c) for c in cids})
        cands_a3 = pda._candidates(conn, node, a, b, locs_a3, now_min, pid)
        check("(a3) cross-node street witness 20 m off is a pda candidate with on_street=True",
              len(cands_a3) == 1 and cands_a3[0]["cid"] == w_bailey
              and cands_a3[0].get("on_street") is True
              and cands_a3[0].get("adjacent") is False,
              str(cands_a3))
        check("(a3) indoor keep soul in lying spot map is NEVER a candidate",
              all(w["cid"] != w_indoors for w in cands_a3))

        leave_calls = []
        pda.reset()
        pda.model_available = lambda: False
        pda.server_pick = lambda *args, **kwargs: "leave"

        def _rec_leave(_conn, cid, name, rm, _locs, _now):
            leave_calls.append((cid, rm))
            return "elsewhere"

        pda._leave = _rec_leave
        pda.react(conn, a, b, "embrace", now_min, locations=locs_a3, player_id=pid, M=FM)
        check("(a3) forced leave calls _leave with HER room (second_node), never the pair's",
              leave_calls == [(w_bailey, second_node)], f"calls={leave_calls}")

        # Moving indoors before _apply runs skips the reaction
        leave_calls.clear()
        locs_moved = dict(locs_a3)
        locs_moved[w_bailey] = keep_room
        ev_stub = {"room": node, "room_name": "the square", "level": pda.LEVEL["embrace"],
                   "arrival": False, "stay": False, "a_name": "A", "b_name": "B"}
        prof_stub = {"cid": w_bailey, "name": "Witness", "w": cands_a3[0],
                     "at_room": second_node}
        applied = pda._apply(conn, FM, locs_moved, ev_stub, prof_stub,
                             "leave", "", "", "server", now_min, [])
        check("(a3) cross-node witness who stepped indoors before _apply is skipped",
              applied is None and not leave_calls, f"applied={applied} calls={leave_calls}")

        npc_scene.street_spots = orig_ss
        pda.server_pick = orig_pick
        pda.model_available = orig_model
        pda._leave = orig_leave

        # ---- (b) Unplaced actor: fail closed ----
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 5.0, "z": 0.0, "station": None})
        earshot.note_spots(node, now_min, [
            {"id": b, "x": 1.0, "z": 0.0},
            {"id": w10, "x": 10.0, "z": 0.0},
        ])
        seen_unplaced = eyeshot.who_sees(conn, node, a, locs, now_min, include_player=True)
        cands_unplaced = pda._candidates(conn, node, a, b, locs, now_min, pid)
        check("(b) unplaced actor: seen by nobody (fail closed)",
              seen_unplaced == [] and cands_unplaced == [],
              f"seen={seen_unplaced} cands={cands_unplaced}")

        # ---- (c) NEGATIVES / regressions ----
        # 1. Keep room indoors: whole-room answer, no on_street
        locs_in = {c: keep_room for c in (a, b, w10, w45, w120, pid)}
        seen_in = eyeshot.who_sees(conn, keep_room, a, locs_in, now_min, include_player=True)
        cands_in = pda._candidates(conn, keep_room, a, b, locs_in, now_min, pid)
        check("(c) keep room indoors: whole-room who_sees and pda candidates, no on_street",
              {w["cid"] for w in seen_in} == {b, w10, w45, w120, pid}
              and {w["cid"] for w in cands_in} == {w10, w45, w120}
              and all("on_street" not in w for w in seen_in),
              f"seen={sorted(w['cid'] for w in seen_in)}")

        # 2. Inside earshot.scope(...) for the lord: lord's scope governs, NO row has on_street
        # Place lord at (0,0), actor a at (40,0), w_extra at (80,0) (40 m from a, 80 m from lord),
        # w10 at (10,0), w45 at (45,0), w120 at (120,0), and w_bailey on second_node at (20,0).
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 0.0, "z": 0.0, "station": None})
        locs_scope = {a: node, b: node, w10: node, w45: node, w120: node,
                      w_extra: node, pid: node}
        scope_people = [
            {"id": a, "x": 40.0, "z": 0.0},
            {"id": b, "x": 41.0, "z": 0.0},
            {"id": w10, "x": 10.0, "z": 0.0},
            {"id": w45, "x": 45.0, "z": 0.0},
            {"id": w_extra, "x": 80.0, "z": 0.0},
            {"id": w120, "x": 120.0, "z": 0.0},
        ]
        # Only place w10 on second_node when move_engine.on_grounds recognises it for this street
        _lk_c = move_engine.castle_link(node)
        _fort_c = _lk_c.get("fort_id") if isinstance(_lk_c, dict) and _lk_c.get("town_id") == node else None
        if second_node != node and (move_engine.on_grounds(second_node, node)
                                    or (_fort_c and move_engine.on_grounds(second_node, _fort_c))):
            locs_scope[w10] = second_node
            scope_people[2] = {"id": w10, "x": 20.0, "z": 0.0, "bailey": True}
        earshot.note_spots(node, now_min, scope_people)
        with earshot.scope(conn, pid, locs_scope, members=lambda: set()) as ears:
            seen_sc = eyeshot.who_sees(conn, node, a, locs_scope, now_min, include_player=True)
            sc_ids = {w["cid"] for w in seen_sc}
            check("(c) earshot.scope active: lord's 50 m governs (80 m soul excluded though 40 m from actor)",
                  ears.mode == "street" and {b, w10, w45, pid} <= sc_ids
                  and w_extra not in sc_ids and w120 not in sc_ids,
                  f"mode={ears.mode} got={sorted(sc_ids)}")
            check("(c) earshot.scope active: NO row has on_street",
                  all("on_street" not in w for w in seen_sc), str(seen_sc))

        # 3. Lord as actor outside earshot.scope keeps today's whole-room path
        locs_lord = {a: node, b: node, w10: node, w45: node, w120: node, pid: node}
        earshot.note_spots(node, now_min, [
            {"id": a, "x": 5.0, "z": 0.0},
            {"id": b, "x": 10.0, "z": 0.0},
            {"id": w10, "x": 15.0, "z": 0.0},
            {"id": w45, "x": 45.0, "z": 0.0},
            {"id": w120, "x": 120.0, "z": 0.0},
        ])
        seen_lord = eyeshot.who_sees(conn, node, pid, locs_lord, now_min, include_player=True)
        check("(c) lord as actor outside earshot.scope keeps whole-room path (no on_street)",
              {a, b, w10, w45, w120} <= {w["cid"] for w in seen_lord}
              and all("on_street" not in w for w in seen_lord),
              f"got={sorted(w['cid'] for w in seen_lord)}")

        # ---- (d) B5 (C6): real npc_scene.street_spots across town + linked fort/bailey/hamlet ----
        # NO monkeypatch on npc_scene.street_spots: real earshot.note_spots drives it.
        pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                        "x": 15.0, "z": 0.0, "station": None})
        earshot.note_spots(node, now_min, [
            {"id": a, "x": 0.0, "z": 0.0},
            {"id": b, "x": 1.0, "z": 0.0},
            {"id": w10, "x": 20.0, "z": 0.0, "bailey": True},
            {"id": w120, "x": 300.0, "z": 0.0},
        ])
        locs_d = {a: node, b: node, w10: second_node, w120: node, pid: second_node}
        seen_d = eyeshot.who_sees(conn, node, a, locs_d, now_min, include_player=True)
        d_by_id = {w["cid"]: w for w in seen_d}
        check("(d) B5: real street_spots sees cross-node bailey witness and bailey lord within SEEN_M",
              w10 in d_by_id and d_by_id[w10].get("on_street") is True
              and pid in d_by_id and w120 not in d_by_id,
              f"seen={sorted(d_by_id)}")

        # Pair themselves on second_node (drawn fort / bailey / hamlet): _street_sight still fires
        locs_d2 = {a: second_node, b: second_node, w10: node, w120: node, pid: node}
        seen_d2 = eyeshot.who_sees(conn, second_node, a, locs_d2, now_min, include_player=True)
        d2_by_id = {w["cid"]: w for w in seen_d2}
        check("(d) B5: pair standing on drawn fort/bailey/hamlet sees nearby town soul, drops 300 m soul",
              w10 in d2_by_id and d2_by_id[w10].get("on_street") is True
              and pid in d2_by_id and w120 not in d2_by_id,
              f"seen={sorted(d2_by_id)}")

        # ---- (e) B6 (C7): pda_reaction lord_sees & cross-node witness room name ----
        import tick_engine as _te_e
        from db import decisions as _dec_e
        _orig_qa = _te_e.queue_ambient
        _orig_rec = _dec_e.record
        _qa_lines = []
        _rec_rows = []
        _te_e.queue_ambient = lambda lines: _qa_lines.extend(lines or [])
        _dec_e.record = lambda _c, cid_, kind_, data_, reason="": _rec_rows.append((cid_, kind_, data_))
        try:
            # 1. Lord on same Settlement node but 300 m off: ask=False (asked=0), no narration
            pda.reset()
            pda.server_pick = lambda *args, **kwargs: "look_away"
            pda.model_available = lambda: True
            pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                            "x": 300.0, "z": 0.0, "station": None})
            earshot.note_spots(node, now_min, [
                {"id": a, "x": 0.0, "z": 0.0},
                {"id": b, "x": 1.0, "z": 0.0},
                {"id": w10, "x": 10.0, "z": 0.0},
            ])
            locs_e1 = {a: node, b: node, w10: node, pid: node}
            res_e1 = pda.react(conn, a, b, "embrace", now_min, locations=locs_e1,
                               player_id=pid, M=FM)
            check("(e) B6: street PDA 300 m from lord on same node does not ask model or narrate",
                  res_e1.get("asked") == 0 and res_e1.get("server") == 1 and not _qa_lines,
                  f"res={res_e1} qa={_qa_lines}")

            # 2. Lord 15 m away on linked bailey (second_node != node): lord_sees=True, narrates,
            # and withdrawing bailey witness names second_node's room (not node's).
            _qa_lines.clear()
            _rec_rows.clear()
            pda.reset()
            pda.model_available = lambda: False
            pda.server_pick = lambda *args, **kwargs: "leave"
            pda._leave = lambda _c, _cid, _nm, _rm, _l, _now: "elsewhere"
            pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": node,
                                            "x": 15.0, "z": 0.0, "station": None})
            earshot.note_spots(node, now_min, [
                {"id": a, "x": 0.0, "z": 0.0},
                {"id": b, "x": 1.0, "z": 0.0},
                {"id": w10, "x": 20.0, "z": 0.0, "bailey": True},
            ])
            locs_e2 = {a: node, b: node, w10: second_node, pid: second_node}
            _c_e2, _ls_e2 = pda._candidates(conn, node, a, b, locs_e2, now_min, pid,
                                            with_lord_sees=True)
            res_e2 = pda.react(conn, a, b, "embrace", now_min, locations=locs_e2,
                               player_id=pid, M=FM)
            from db import send_out as _so_e
            _sec_name = pda._room_facts(conn, second_node)[0]
            _sec_place = _so_e.the(_sec_name)
            check("(e) B6: lord 15 m off on bailey sees street PDA and receives narration",
                  _ls_e2 is True and res_e2.get("server") == 1 and bool(_qa_lines),
                  f"lord_sees={_ls_e2} res={res_e2} qa={_qa_lines}")
            check("(e) B6: cross-node witness withdrawal records her own room name",
                  bool(_rec_rows) and _rec_rows[0][2].get("where") == _sec_name
                  and any(_sec_place in ln for ln in _qa_lines),
                  f"sec={_sec_name!r} place={_sec_place!r} rec={_rec_rows} qa={_qa_lines}")
        finally:
            _te_e.queue_ambient = _orig_qa
            _dec_e.record = _orig_rec
            pda._leave = orig_leave
            pda.server_pick = orig_pick
            pda.model_available = orig_model
    finally:
        sneak_state._observer_state = orig_obs
        npc_scene._scene = orig_scene
        move_engine.castle_link = orig_link
        npc_scene.street_spots = orig_ss
        pda.server_pick = orig_pick
        pda.model_available = orig_model
        pda._leave = orig_leave
        pda.reset()
        earshot.clear()
        if orig_pose is not None:
            pose_store.set_pose(conn, pid, orig_pose)
        else:
            pose_store.clear_pose(conn, pid)

    finish()


if __name__ == "__main__":
    run()
