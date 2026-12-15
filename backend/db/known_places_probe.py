"""Offline probe: P10 learned directory of strange towns (db/known_places.py,
db/realm_knowledge.py:mine_counties, world_api.py settlement payload + /learn +
presence-gated world_building entry).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe known_places_probe

Checks:
  KP1  Schema & store: GameState.known_places_state column exists (STRING DEFAULT ''),
       JSON shape is {player_id: {settlement_id: [sorted unique lot ints]}},
       per-player isolated.
  KP2  realm_knowledge.mine_counties(conn, viewer_id): empty for '', contains
       direct HOLDS_TITLE counties and DE_FACTO_VASSAL_OF vassal-chain counties,
       excludes foreign counties.
  KP3  known_places.knows_all: True in own & vassal counties, False in strange
       counties, and ALWAYS True for Fortification / castle_grounds layouts even
       in a strange county.
  KP4  known_places.learn: accepts all four how kinds ('sign'|'enter'|'told'|'trade'),
       sorts & deduplicates lots, is idempotent, and rejects bad how / bad lot
       types (bool, negative, string, out-of-bounds).
  KP5  world_api.world_settlement: carries 'known': {'all': bool, 'lots': [..]}
       (all=True in own realm and on castle grounds, all=False in strange town)
       and NEVER strips slot names/kinds/titles (3D hanging signs still need them).
  KP6  POST /api/world/settlement/{id}/learn (world_settlement_learn): refuses
       with {ok: False, not_here: True} and writes nothing when the player is
       away (another town / fort / road), succeeds when standing on the town's
       street OR inside a room of one of its buildings, works via both
       move_engine.player_inside and the headless CONTAINS fallback, and raises
       404/400 on bad settlement/type/how/lots/out-of-range lot.
  KP7  world_api.world_building: never learns a strange town's building when
       viewed from afar ("Look inside"), and learns its lot (how='enter') when
       the player is physically inside that settlement/building.
  KP8  County gained later (direct HOLDS_TITLE or DE_FACTO_VASSAL_OF): becomes
       fully known immediately through mine_counties with no migration, while
       preserving previously learned lots if lost again.
  KP9  Plain-data hooks for "Ask the way to <kind>" (unlearned_kinds, way_facts):
       empty in own realm, lists unlearned working kinds in a strange town, and
       way_facts returns direction/paces/landmark facts and marks the lot 'told'.
"""
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print(
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(
        ("PASS " if cond else "FAIL ")
        + name
        + (f" — {detail}" if detail and not cond else "")
    )


def _place_player(conn, locations, pid, node_id):
    locations[pid] = node_id
    conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": pid},
    )
    conn.execute(
        "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"id": pid, "lid": node_id},
    )


def _expect_http(fn, want_status):
    from fastapi import HTTPException

    try:
        got = fn()
        return False, f"expected HTTP {want_status}, got {got!r}"
    except HTTPException as exc:
        return exc.status_code == want_status, f"status={exc.status_code} detail={exc.detail!r}"


def _expect_val_err(fn):
    try:
        got = fn()
        return False, f"expected ValueError, got {got!r}"
    except ValueError:
        return True, ""


def main():
    work = tempfile.mkdtemp(
        prefix="known_places_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        os.environ["SOVEREIGN_WORLD_DIR"] = work
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "known_places_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback

        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    if not PASSED and not FAILED:
        return 0
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    import move_engine
    import world_api
    from db import generate_on_demand as god
    from db import known_places as kp
    from db import outfit_store
    from db import realm_knowledge as rk

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    prows = rows(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"
    )
    if not prows:
        print("SKIP: world has no Player character")
        return
    pid = prows[0][0]

    county_rows = rows(
        "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE t.tier = 'Count' AND c.type = 'County' "
        "AND s.type IN ['Settlement', 'Village'] "
        "RETURN DISTINCT c.id, t.id, s.id, s.type ORDER BY c.id, t.id, s.id"
    )
    by_county = {}
    for cid, tid, sid, stype in county_rows:
        ent = by_county.setdefault(cid, {"tid": tid, "places": []})
        ent["places"].append((sid, stype))
    if len(by_county) < 2:
        print("SKIP: world has fewer than 2 counties with settlements or villages")
        return

    def _pick_place(places):
        for sid, stype in places:
            if stype == "Settlement":
                return sid
        return places[0][0]

    locations = {}
    move_engine.configure(conn, lambda: locations)
    world_api.configure(conn)

    # ---- KP1: schema & clean slate ------------------------------------------
    check(
        "KP1a GameState.known_places_state column added by configure",
        outfit_store.has_column(conn, "GameState", "known_places_state"),
    )
    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")

    # Stage one own county and one strange county on this copy if the world
    # starts with the player holding none or holding all of them.
    mine0 = rk.mine_counties(conn, pid)
    in_mine = sorted(c for c in by_county if c in mine0)
    out_mine = sorted(c for c in by_county if c not in mine0)

    if in_mine:
        own_county = in_mine[0]
    else:
        own_county = sorted(by_county)[0]
        own_tid0 = by_county[own_county]["tid"]
        conn.execute(
            "MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
            {"t": own_tid0},
        )
        conn.execute(
            "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
            {"p": pid, "t": own_tid0},
        )
        out_mine = [c for c in sorted(by_county) if c != own_county and c not in rk.mine_counties(conn, pid)]

    if out_mine:
        strange_county = out_mine[0]
    else:
        strange_county = [c for c in sorted(by_county) if c != own_county][0]
        s_tid0 = by_county[strange_county]["tid"]
        conn.execute(
            "MATCH (:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
            {"t": s_tid0},
        )
        conn.execute(
            "MATCH (:Character {id: $p})-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
            {"p": pid, "t": s_tid0},
        )

    own_tid = by_county[own_county]["tid"]
    strange_tid = by_county[strange_county]["tid"]
    own_sid = _pick_place(by_county[own_county]["places"])
    strange_sid = _pick_place(by_county[strange_county]["places"])

    fort_rows = rows(
        "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) "
        "WHERE c.type = 'County' AND f.type = 'Fortification' "
        "RETURN f.id, c.id ORDER BY c.id, f.id",
    )
    fort_rows.sort(key=lambda r: (0 if r[1] == strange_county else 1, r[0]))
    fort_id = fort_rows[0][0] if fort_rows else None

    # ---- KP2 & KP3: mine_counties and knows_all -----------------------------
    mine = rk.mine_counties(conn, pid)
    check(
        "KP2a mine_counties empty for blank viewer and returns own county for player",
        rk.mine_counties(conn, "") == set()
        and own_county in mine
        and strange_county not in mine,
        f"mine={sorted(mine)} own={own_county} strange={strange_county}",
    )
    check(
        "KP3a knows_all True in own county and False in strange county",
        kp.knows_all(conn, pid, own_sid) is True
        and kp.knows_all(conn, pid, strange_sid) is False,
    )
    check(
        "KP3b castle_grounds layouts are never gated even in a strange settlement",
        kp.knows_all(conn, pid, strange_sid, layout={"kind": "castle_grounds", "buildings": []}) is True,
    )
    if fort_id:
        check(
            "KP3c Fortification node knows_all is True even outside own realm",
            kp.knows_all(conn, pid, fort_id) is True,
        )

    # ---- KP4: learn, idempotence, per-player isolation, validation ----------
    got1 = kp.learn(conn, pid, strange_sid, [4, 1, 4], "sign")
    got2 = kp.learn(conn, pid, strange_sid, [1, 4], "sign")
    got3 = kp.learn(conn, pid, strange_sid, [2], "enter")
    got4 = kp.learn(conn, pid, strange_sid, [7], "told")
    got5 = kp.learn(conn, pid, strange_sid, [0], "trade")
    check(
        "KP4a learn accepts sign/enter/told/trade, sorts & deduplicates, and is idempotent",
        got1 == [1, 4]
        and got2 == [1, 4]
        and got3 == [1, 2, 4]
        and got4 == [1, 2, 4, 7]
        and got5 == [0, 1, 2, 4, 7]
        and kp.known_lots(conn, pid, strange_sid) == [0, 1, 2, 4, 7],
        f"got5={got5}",
    )

    other_pid = "ch_other_lord_probe"
    kp.learn(conn, other_pid, strange_sid, [3], "sign")
    raw_state = rows("MATCH (g:GameState) RETURN g.known_places_state")[0][0]
    parsed_state = json.loads(raw_state) if raw_state else {}
    check(
        "KP1b/KP4b GameState JSON shape is {player_id: {settlement_id: [lots]}} and isolated per player",
        isinstance(parsed_state, dict)
        and parsed_state.get(pid) == {strange_sid: [0, 1, 2, 4, 7]}
        and parsed_state.get(other_pid) == {strange_sid: [3]}
        and kp.known_lots(conn, other_pid, strange_sid) == [3]
        and kp.known_lots(conn, pid, strange_sid) == [0, 1, 2, 4, 7],
        f"state={parsed_state!r}",
    )

    for bad_label, bad_call in (
        ("bad how", lambda: kp.learn(conn, pid, strange_sid, [1], "rumour")),
        ("bool lot", lambda: kp.learn(conn, pid, strange_sid, [True], "sign")),
        ("negative lot", lambda: kp.learn(conn, pid, strange_sid, [-1], "sign")),
        ("string lot", lambda: kp.learn(conn, pid, strange_sid, ["1"], "sign")),
    ):
        ok_err, why_err = _expect_val_err(bad_call)
        check(f"KP4c learn rejects {bad_label}", ok_err, why_err)

    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")

    # ---- KP5: world_settlement payload carries known & keeps 3D sign names --
    _place_player(conn, locations, pid, own_sid)
    pay_own = world_api.world_settlement(own_sid)
    pay_strange = world_api.world_settlement(strange_sid)
    strange_blds = (pay_strange.get("layout") or {}).get("buildings") or []
    named_slots = [b for b in strange_blds if isinstance(b, dict) and b.get("name")]
    check(
        "KP5a world_settlement returns known={all: True, lots: []} for own settlement",
        pay_own.get("known") == {"all": True, "lots": []},
        f"known={pay_own.get('known')!r}",
    )
    check(
        "KP5b world_settlement returns known={all: False, lots: []} for unvisited strange settlement",
        pay_strange.get("known") == {"all": False, "lots": []},
        f"known={pay_strange.get('known')!r}",
    )
    check(
        "KP5c world_settlement does NOT strip slot name/kind/title on strange settlement",
        len(named_slots) > 0
        and all("kind" in b and "title" in b for b in strange_blds if isinstance(b, dict)),
        f"total={len(strange_blds)} named={len(named_slots)}",
    )

    enterable_idxs = [
        idx
        for idx, b in enumerate(strange_blds)
        if isinstance(b, dict) and b.get("shape") not in god.NON_ENTERABLE_SHAPES
    ]
    if not enterable_idxs:
        print("SKIP: strange settlement generated 0 enterable building lots")
        return
    lot_enter = enterable_idxs[0]
    lot_sign = enterable_idxs[1] if len(enterable_idxs) > 1 else enterable_idxs[0]
    lot_trade = enterable_idxs[2] if len(enterable_idxs) > 2 else lot_sign

    lot_mat = world_api.world_settlement_lot(strange_sid, lot_enter)
    enter_struct = lot_mat["structure_id"]
    room_rows = rows(
        "MATCH (b:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
        {"bid": enter_struct},
    )
    enter_room = room_rows[0][0] if room_rows else None

    # ---- KP6 & KP7: presence refusal from afar vs learning when present -----
    _place_player(conn, locations, pid, own_sid)
    check(
        "KP6a move_engine.player_inside is False when player stands in another settlement",
        move_engine.player_inside(strange_sid).get("present") is False,
    )
    ref_away = world_api.world_settlement_learn(
        strange_sid, {"lots": [lot_sign], "how": "sign"}
    )
    check(
        "KP6b /learn refuses when player is not in that settlement and writes nothing",
        ref_away.get("ok") is False
        and ref_away.get("not_here") is True
        and kp.known_lots(conn, pid, strange_sid) == [],
        f"ref_away={ref_away!r}",
    )
    if fort_id and fort_id != strange_sid:
        _place_player(conn, locations, pid, fort_id)
        ref_fort = world_api.world_settlement_learn(
            strange_sid, {"lots": [lot_sign], "how": "trade"}
        )
        check(
            "KP6c /learn also refuses when player stands at a fortification",
            ref_fort.get("ok") is False
            and ref_fort.get("not_here") is True
            and kp.known_lots(conn, pid, strange_sid) == [],
            f"ref_fort={ref_fort!r}",
        )

    _place_player(conn, locations, pid, own_sid)
    wb_afar = world_api.world_building(enter_struct)
    check(
        "KP7a world_building from afar serves payload without learning the lot",
        isinstance(wb_afar, dict)
        and (wb_afar.get("building") or {}).get("id") == enter_struct
        and kp.known_lots(conn, pid, strange_sid) == [],
        f"known_lots={kp.known_lots(conn, pid, strange_sid)}",
    )

    # Player walks into strange_sid street -> /learn succeeds and deduplicates
    _place_player(conn, locations, pid, strange_sid)
    ok_street = world_api.world_settlement_learn(
        strange_sid, {"lots": [lot_sign, lot_sign], "how": "sign"}
    )
    check(
        "KP6d /learn succeeds when player stands on strange settlement street",
        ok_street.get("ok") is True
        and ok_street.get("known") == {"all": False, "lots": [lot_sign]},
        f"ok_street={ok_street!r}",
    )
    ok_idem = world_api.world_settlement_learn(
        strange_sid, {"lots": [lot_sign], "how": "sign"}
    )
    check(
        "KP6e /learn is idempotent on repeated walk ticks",
        ok_idem.get("ok") is True
        and ok_idem.get("known") == {"all": False, "lots": [lot_sign]},
    )

    # Player stands inside a room of enter_struct in strange_sid -> both
    # world_building and /learn recognise presence via CONTAINS ancestry
    # F25: standing in the street of that town, loading the building's card learns nothing.
    _place_player(conn, locations, pid, strange_sid)
    before_street = kp.known_lots(conn, pid, strange_sid)
    world_api.world_building(enter_struct)
    check(
        "KP7b0 world_building from the STREET of the town does not learn the building's lot",
        kp.known_lots(conn, pid, strange_sid) == before_street
        and lot_enter not in kp.known_lots(conn, pid, strange_sid),
        f"before={before_street} after={kp.known_lots(conn, pid, strange_sid)}",
    )
    _place_player(conn, locations, pid, enter_room or enter_struct)
    wb_here = world_api.world_building(enter_struct)
    expected_after_enter = sorted({lot_sign, lot_enter})
    check(
        "KP7b world_building learns lot (how='enter') when player is physically in that settlement",
        isinstance(wb_here, dict)
        and kp.known_lots(conn, pid, strange_sid) == expected_after_enter,
        f"got={kp.known_lots(conn, pid, strange_sid)} expected={expected_after_enter}",
    )
    ok_room = world_api.world_settlement_learn(
        strange_sid, {"lots": [lot_trade], "how": "trade"}
    )
    expected_after_trade = sorted({lot_sign, lot_enter, lot_trade})
    check(
        "KP6f /learn succeeds when player stands inside a room of that settlement",
        ok_room.get("ok") is True
        and ok_room.get("known") == {"all": False, "lots": expected_after_trade},
        f"ok_room={ok_room!r}",
    )
    pay_after = world_api.world_settlement(strange_sid)
    check(
        "KP5d world_settlement reflects learned lots on reload",
        pay_after.get("known") == {"all": False, "lots": expected_after_trade},
        f"known={pay_after.get('known')!r}",
    )

    # Headless CONTAINS fallback when move_engine is unconfigured
    saved_get_locs = move_engine._get_locations
    try:
        move_engine._get_locations = None
        _place_player(conn, locations, pid, own_sid)
        fb_away = world_api.world_settlement_learn(
            strange_sid, {"lots": [0], "how": "sign"}
        )
        _place_player(conn, locations, pid, enter_room or strange_sid)
        fb_here = world_api.world_settlement_learn(
            strange_sid, {"lots": [lot_sign], "how": "sign"}
        )
        check(
            "KP6g headless CONTAINS fallback refuses when away and accepts when inside",
            fb_away.get("ok") is False
            and fb_away.get("not_here") is True
            and fb_here.get("ok") is True,
            f"fb_away={fb_away!r} fb_here={fb_here!r}",
        )
    finally:
        move_engine._get_locations = saved_get_locs

    # HTTP validation checks on /learn
    for bad_name, call, code in (
        (
            "missing settlement -> 404",
            lambda: world_api.world_settlement_learn(
                "loc_missing_settlement_probe", {"lots": [0], "how": "sign"}
            ),
            404,
        ),
        (
            "County node -> 400",
            lambda: world_api.world_settlement_learn(
                strange_county, {"lots": [0], "how": "sign"}
            ),
            400,
        ),
        (
            "invalid how -> 400",
            lambda: world_api.world_settlement_learn(
                strange_sid, {"lots": [0], "how": "spyglass"}
            ),
            400,
        ),
        (
            "None how -> 400",
            lambda: world_api.world_settlement_learn(
                strange_sid, {"lots": [0], "how": None}
            ),
            400,
        ),
        (
            "non-list lots -> 400",
            lambda: world_api.world_settlement_learn(
                strange_sid, {"lots": 0, "how": "sign"}
            ),
            400,
        ),
        (
            "bool lot -> 400",
            lambda: world_api.world_settlement_learn(
                strange_sid, {"lots": [False], "how": "sign"}
            ),
            400,
        ),
        (
            "out-of-range lot -> 400",
            lambda: world_api.world_settlement_learn(
                strange_sid, {"lots": [len(strange_blds) + 25], "how": "sign"}
            ),
            400,
        ),
    ):
        ok_h, why_h = _expect_http(call, code)
        check(f"KP6h /learn validation ({bad_name})", ok_h, why_h)

    # ---- KP8: county gained later (direct title & vassal chain) -------------
    old_holders = [
        r[0]
        for r in rows(
            "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id",
            {"t": strange_tid},
        )
    ]
    old_lieges = [
        r[0]
        for r in rows(
            "MATCH (t:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(l:TitleNode) RETURN l.id ORDER BY l.id",
            {"t": strange_tid},
        )
    ]
    try:
        # 1) Direct HOLDS_TITLE gain -> immediately known with no migration
        conn.execute(
            "MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
            {"t": strange_tid},
        )
        conn.execute(
            "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
            {"p": pid, "t": strange_tid},
        )
        pay_gained = world_api.world_settlement(strange_sid)
        check(
            "KP8a county gained via HOLDS_TITLE becomes fully known with no migration",
            strange_county in rk.mine_counties(conn, pid)
            and kp.knows_all(conn, pid, strange_sid) is True
            and (pay_gained.get("known") or {}).get("all") is True
            and (pay_gained.get("known") or {}).get("lots") == expected_after_trade,
            f"known={pay_gained.get('known')!r}",
        )

        # Restore holder, then test gaining strange_tid as a DE_FACTO_VASSAL_OF own_tid
        conn.execute(
            "MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
            {"t": strange_tid},
        )
        for h in old_holders:
            if h != pid:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                    {"c": h, "t": strange_tid},
                )
        conn.execute(
            "MATCH (:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
            {"t": strange_tid},
        )
        check(
            "KP8b losing the title restores all=False while keeping previously learned lots",
            kp.knows_all(conn, pid, strange_sid) is False
            and kp.known_lots(conn, pid, strange_sid) == expected_after_trade,
        )

        conn.execute(
            "MATCH (v:TitleNode {id: $v}), (l:TitleNode {id: $l}) "
            "CREATE (v)-[:DE_FACTO_VASSAL_OF]->(l)",
            {"v": strange_tid, "l": own_tid},
        )
        check(
            "KP8c county held by a de facto vassal is in mine_counties and knows_all is True",
            strange_county in rk.mine_counties(conn, pid)
            and kp.knows_all(conn, pid, strange_sid) is True,
        )
        # F24: the same edge on a title that won its independence is NOT his realm (the edge is
        # re-created from de jure at every boot; the stamp is the truth, as db/lieges.py reads it).
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 5", {"t": strange_tid})
        check(
            "KP8d a breakaway vassal (independent_since) is not in mine_counties though its edge lingers",
            strange_county not in rk.mine_counties(conn, pid)
            and kp.knows_all(conn, pid, strange_sid) is False,
        )
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 0", {"t": strange_tid})
    finally:
        conn.execute(
            "MATCH (:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
            {"t": strange_tid},
        )
        for lg in old_lieges:
            conn.execute(
                "MATCH (v:TitleNode {id: $v}), (l:TitleNode {id: $l}) "
                "CREATE (v)-[:DE_FACTO_VASSAL_OF]->(l)",
                {"v": strange_tid, "l": lg},
            )
        conn.execute(
            "MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r",
            {"t": strange_tid},
        )
        for h in old_holders:
            if h != pid:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                    {"c": h, "t": strange_tid},
                )

    # ---- KP9: plain-data hooks for "Ask the way to <kind>" ------------------
    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")
    check(
        "KP9a unlearned_kinds is empty in own realm",
        kp.unlearned_kinds(conn, pid, own_sid) == [],
    )
    kinds = kp.unlearned_kinds(conn, pid, strange_sid)
    if kinds:
        target_kind = kinds[0]
        facts = kp.way_facts(conn, pid, strange_sid, target_kind, learn_it=True)
        check(
            "KP9b way_facts returns structured bearing/paces and marks the lot learned as 'told'",
            facts.get("found") is True
            and facts.get("kind") == target_kind
            and isinstance(facts.get("lot"), int)
            and facts.get("landmark") in ("heart", "market_square", "town_middle")
            and isinstance(facts.get("paces"), int)
            and facts["lot"] in kp.known_lots(conn, pid, strange_sid),
            f"facts={facts!r}",
        )
    miss = kp.way_facts(conn, pid, strange_sid, "NoSuchTradeIn1066", learn_it=True)
    check(
        "KP9c way_facts returns found=False cleanly when kind does not exist",
        miss.get("found") is False,
        f"miss={miss!r}",
    )

    # ---- KP10: asking the way of a soul (Q2) - settle driven directly, no model --
    from db import deed_menu as dm
    from db import handshake as hs
    from db import merchant_stay as ms

    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")
    street_row = rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
        {"s": strange_sid},
    )
    kinds10 = kp.unlearned_kinds(conn, pid, strange_sid)
    souls = [r[0] for r in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 6")]
    if not street_row or not kinds10 or len(souls) < 4:
        check("KP10 setup: a strange town with a structure, an unfound kind and four souls", False,
              f"structure={street_row} kinds={kinds10} souls={len(souls)}")
        return
    struct_id = street_row[0][0]
    res_cid, fresh_cid, visit_cid, merch_cid = souls[:4]

    def _stand(cid, node_id):
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node_id})

    def _no_bed(cid):
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"id": cid})

    # a townsman whose home IS the town; a freshly raised town's soul with no home recorded at all
    # (no home_id, no bed) who merely stands in it; a visitor whose home lies in ANOTHER place; a
    # visiting merchant with no home recorded.
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h", {"id": res_cid, "h": strange_sid})
    for cid in (fresh_cid, merch_cid):
        conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = ''", {"id": cid})
        _no_bed(cid)
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h", {"id": visit_cid, "h": own_sid})
    for cid in souls[:4]:
        _stand(cid, struct_id)
    old_roles = rows("MATCH (c:Character {id: $id}) RETURN c.roles", {"id": merch_cid})[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                 {"id": merch_cid, "r": list(old_roles or []) + [ms.ROLE]})
    check(
        "KP10a is_town_resident: home here yes; no home recorded but standing here yes (a fresh "
        "town); home elsewhere no; a visiting merchant no; blank ids no",
        kp.is_town_resident(conn, res_cid, strange_sid) is True
        and kp.is_town_resident(conn, fresh_cid, strange_sid) is True
        and kp.is_town_resident(conn, visit_cid, strange_sid) is False
        and kp.is_town_resident(conn, merch_cid, strange_sid) is False
        and kp.is_town_resident(conn, res_cid, own_sid) is False
        and kp.is_town_resident(conn, "", strange_sid) is False,
        str([kp.is_town_resident(conn, c, strange_sid) for c in souls[:4]]),
    )
    check(
        "KP10b place_of_location: a street node is (town, ''), a building is (town, itself), "
        "a fort or nothing is ('', '')",
        kp.place_of_location(conn, strange_sid) == (strange_sid, "")
        and kp.place_of_location(conn, struct_id) == (strange_sid, struct_id)
        and kp.place_of_location(conn, "") == ("", "")
        and (not fort_id or kp.place_of_location(conn, fort_id) == ("", "")),
    )

    kind10 = kinds10[0]
    facts10 = kp.way_facts(conn, pid, strange_sid, kind10, learn_it=False)
    reach10 = {"verb": "ask_way", "target_cid": res_cid, "way_kind": facts10.get("kind"),
               "way_lot": facts10.get("lot"), "way_sid": strange_sid,
               "way_name": facts10.get("name"), "way_facts": facts10, "way_resident": True}
    lord = {"id": pid, "name": "The Lord"}
    asked = {"id": res_cid, "name": "A Townsman"}
    check(
        "KP10c way_facts(learn_it=False) learns nothing",
        facts10.get("found") is True and kp.known_lots(conn, pid, strange_sid) == [],
        str(facts10),
    )
    st_ref = hs.settle(conn, "ask_way", lord, asked, False, 0, locations={}, player_id=pid,
                       stake=reach10)
    check(
        "KP10d a refusal learns none and mints no deed",
        st_ref.get("done") is False and st_ref.get("learned_place") is None
        and kp.known_lots(conn, pid, strange_sid) == [],
        str(st_ref),
    )
    reach_vis = dict(reach10, target_cid=visit_cid, way_resident=kp.is_town_resident(conn, visit_cid, strange_sid))
    st_vis = hs.settle(conn, "ask_way", lord, {"id": visit_cid, "name": "A Stranger"}, True, 0,
                       locations={}, player_id=pid, stake=reach_vis)
    check(
        "KP10e a visitor's turn learns none (even an 'accept' that got past the grammar)",
        reach_vis["way_resident"] is False and st_vis.get("done") is False
        and st_vis.get("learned_place") is None and kp.known_lots(conn, pid, strange_sid) == [],
        str(st_vis),
    )
    menu_vis = {"people": [], "offer_to_me": {"from": pid, "what": "ask_way", "can_tell": False}}
    menu_res = {"people": [], "offer_to_me": {"from": pid, "what": "ask_way", "can_tell": True}}
    try:
        enum_vis = dm.turn_schema(menu_vis)["properties"]["reply_to_offer"]["enum"]
        enum_res = dm.turn_schema(menu_res)["properties"]["reply_to_offer"]["enum"]
    except Exception as exc:
        enum_vis = enum_res = f"turn_schema raised {exc!r}"
    check(
        "KP10f the grammar locks a visitor's reply_to_offer to decline; a resident may accept",
        list(enum_vis) == ["decline"] and list(enum_res) == ["accept", "decline"],
        f"vis={enum_vis} res={enum_res}",
    )
    before = kp.known_lots(conn, pid, strange_sid)
    st_acc = hs.settle(conn, "ask_way", lord, asked, True, 0, locations={}, player_id=pid,
                       stake=reach10)
    after = kp.known_lots(conn, pid, strange_sid)
    check(
        "KP10g a resident's acceptance learns exactly one place, and carries learned_place",
        st_acc.get("done") is True and st_acc.get("learned_place") == {
            "settlement_id": strange_sid, "lot": facts10["lot"]}
        and after == sorted(set(before) | {facts10["lot"]}) and len(after) == len(before) + 1,
        f"{st_acc} before={before} after={after}",
    )
    again = kp.unlearned_kinds(conn, pid, strange_sid)
    f2 = kp.way_facts(conn, pid, strange_sid, kind10, learn_it=False)
    check(
        "KP10h asked twice: the kind leaves the list once found, unless the town has a second of "
        "it, and then the next lot (never the same one) is the answer",
        (kind10 not in again and f2.get("found") is True and f2["lot"] in after)
        or (kind10 in again and f2.get("found") is True and f2["lot"] not in after),
        f"again={again} f2={f2}",
    )
    # inside the very place: the keeper is told it is here (and it is learned)
    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")
    _size, slots10 = kp._enriched_slots(conn, strange_sid)
    here_slot = next(((i, s, k) for i, s, w, k, _c in slots10 if w and s.get("structure_id")), None)
    if here_slot is None:
        check("KP10i a working lot with a structure to stand in", False)
    else:
        h_idx, h_slot, h_kind = here_slot
        fh = kp.way_facts(conn, pid, strange_sid, h_kind, learn_it=False,
                          here_structure_id=h_slot["structure_id"])
        check(
            "KP10i asked inside the very place: it is here (no bearing), the lot is that place",
            fh.get("found") is True and fh.get("in_here") is True and fh.get("lot") == h_idx
            and fh.get("direction") == "" and fh.get("paces") == 0,
            str(fh),
        )
        reach_h = {"verb": "ask_way", "way_kind": fh["kind"], "way_lot": fh["lot"],
                   "way_sid": strange_sid, "way_facts": fh, "way_resident": True}
        hs.settle(conn, "ask_way", lord, asked, True, 0, locations={}, player_id=pid, stake=reach_h)
        check("KP10j ...and the place is learned on his accepting answer",
              h_idx in kp.known_lots(conn, pid, strange_sid))
    # the chip must not appear when nothing is unlearned: own realm and a fully known town
    conn.execute("MATCH (g:GameState) SET g.known_places_state = ''")
    check("KP10k nothing unlearned in his own realm: no kinds to ask after",
          kp.unlearned_kinds(conn, pid, own_sid) == [])
    all_lots = [i for i, _s, w, _k, _c in slots10 if w]
    kp.learn(conn, pid, strange_sid, all_lots, "told")
    check("KP10l every working place found: no kinds left, the chip is not offered",
          kp.unlearned_kinds(conn, pid, strange_sid) == [])

    # ---- KP10m: residency excludes homeless travellers and trip company (F4-TALK #4)
    if not outfit_store.has_column(conn, "GameState", "journeys"):
        conn.execute("ALTER TABLE GameState ADD journeys STRING DEFAULT ''")
    if not outfit_store.has_column(conn, "GameState", "noble_visits"):
        conn.execute("ALTER TABLE GameState ADD noble_visits STRING DEFAULT ''")
    j_orig = rows("MATCH (g:GameState) RETURN coalesce(g.journeys, '')")[0][0]
    nv_orig = rows("MATCH (g:GameState) RETURN coalesce(g.noble_visits, '')")[0][0]
    try:
        j_party = [{"v": 2, "char_id": "ch_probe_ldr",
                    "party": {"leader": "ch_probe_ldr", "companions": [fresh_cid],
                              "knights": [], "guards": []}}]
        conn.execute("MATCH (g:GameState) SET g.journeys = $j, g.noble_visits = ''",
                     {"j": json.dumps(j_party)})
        res_trav_party = kp.is_town_resident(conn, fresh_cid, strange_sid)

        j_solo = [{"v": 2, "char_id": fresh_cid, "kind": "servant_errand",
                   "party": {"leader": fresh_cid, "companions": [],
                             "knights": [], "guards": []}}]
        conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": json.dumps(j_solo)})
        res_trav_solo = kp.is_town_resident(conn, fresh_cid, strange_sid)

        nv_trip = [{"id": "vis_probe_kp", "leader": "ch_probe_ldr",
                    "companions": [fresh_cid], "knights": [], "guards": []}]
        conn.execute("MATCH (g:GameState) SET g.journeys = '', g.noble_visits = $v",
                     {"v": json.dumps(nv_trip)})
        res_visit_comp = kp.is_town_resident(conn, fresh_cid, strange_sid)
    finally:
        conn.execute("MATCH (g:GameState) SET g.journeys = $j, g.noble_visits = $v",
                     {"j": j_orig or "", "v": nv_orig or ""})
    res_fresh_again = kp.is_town_resident(conn, fresh_cid, strange_sid)
    check(
        "KP10m is_town_resident: homeless soul on a journey or in another's trip company is not "
        "a resident; homeless fresh-town soul standing there still is",
        res_trav_party is False
        and res_trav_solo is False
        and res_visit_comp is False
        and res_fresh_again is True,
        f"party={res_trav_party} solo={res_trav_solo} visit={res_visit_comp} fresh={res_fresh_again}",
    )

    # ---- KP10n-q: closed door & purse gates on fetch_order arm/accept (F4-TALK #1, #2)
    import ast
    import datetime
    import parley_session as ps
    import parley_turn as pt
    import tick_engine
    from db import commissions as cm
    from db import death_engine, econ, econ_catalog as ec
    from db import errand_journey as ej
    from db import household_roles as hr
    from db import idle_engine as ie
    from db import knights, name_knowledge, probe_fixtures as pf, purse, religion
    from db import trade_engine as te
    from db.placeholder_generator import insert_placeholder_char

    with open(os.path.join(_BACKEND, "main.py"), "r", encoding="utf-8") as _mf:
        _mtree = ast.parse(_mf.read(), filename="main.py")
    _want_assigns = {
        "DOOR_SHUT_REFUSAL", "DOOR_SILL_REFUSAL",
        "_FETCH_SERVANT_ROLE_KEYS", "_FETCH_BARRED_ROLES",
        "_FETCH_ORDER_REFUSED", "_FETCH_ORDER_REFUSED_ELSE",
    }
    _want_defs = {
        "_has_open_orders", "_is_lords_castle", "_eligible_servants_in_talk",
        "_fetch_order_check", "_door_filter_tokens",
    }
    _picked = []
    for _node in _mtree.body:
        if isinstance(_node, ast.Assign) and any(
                isinstance(_t, ast.Name) and _t.id in _want_assigns
                for _t in _node.targets):
            _picked.append(_node)
        elif isinstance(_node, ast.FunctionDef) and _node.name in _want_defs:
            _picked.append(_node)
    probe_locs = {}
    probe_door = {}
    main_ns = {
        "json": json,
        "character_locations": probe_locs,
        "door_parley": probe_door,
        "_door_partner": lambda: probe_door.get("cid") or None,
        "_masked_name_of": lambda _viewer, cid: str(cid or "them"),
    }
    exec(compile(ast.fix_missing_locations(ast.Module(body=_picked, type_ignores=[])),
                 "main.py", "exec"), main_ns)

    ph.wire(conn)
    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    name_knowledge.ensure_schema(conn)
    econ.ensure_schema(conn)
    d_kp = datetime.date(1066, 4, 10)
    day_kp = d_kp.toordinal()
    est_kp = econ.load(conn)
    econ.ensure_seeded(conn, est_kp, day_kp, d_kp)
    econ.save(conn, est_kp)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": d_kp})
    tick_engine._save_journeys([])

    # Resolve the lord's OWN seat castle (servant_errand_probe's pattern; mine_counties includes
    # vassal counties, whose forts are NOT the lord's own castle).
    _top_tid_kp = knights.top_title_of(conn, pid)
    own_fort_id = (
        (knights.seat_fort_of(conn, _top_tid_kp, holder_cid=pid) if _top_tid_kp else "")
        or hr.fort_of(conn, pid)
        or knights.seat_fort_of(conn, pid)
    )
    if not own_fort_id:
        own_fort_id = "loc_probe_kp_fort"
        pf.create_full(conn, "LocationNode", {
            "id": own_fort_id, "name": "Probe Keep", "type": "Fortification", "blob": "{}"})
        conn.execute("MATCH (c:LocationNode {id: $c}), (f:LocationNode {id: $f}) "
                     "CREATE (c)-[:CONTAINS]->(f)", {"c": own_county, "f": own_fort_id})
    conn.execute("MATCH (c:Character {id: $p}) SET c.home_id = $f, c.gold = 50000",
                 {"p": pid, "f": own_fort_id})
    _place_player(conn, probe_locs, pid, own_fort_id)

    srv_cid = "ch_probe_kp_groom"
    insert_placeholder_char(conn, srv_cid, "Hob", datetime.date(1045, 3, 3), "Male",
                            is_noble=False, roles=["Resident", "Groom"], dynasty="")
    _stand(srv_cid, own_fort_id)
    probe_locs[srv_cid] = own_fort_id
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": srv_cid})

    shop_sid = "loc_probe_kp_scribe"
    pf.create_full(conn, "LocationNode", {
        "id": shop_sid, "name": "Inkhorn", "type": "Structure",
        "blob": json.dumps({"charter_subcategory": "Scribe",
                            "parent_settlement_id": strange_sid})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                 "CREATE (s)-[:CONTAINS]->(n)", {"s": strange_sid, "n": shop_sid})
    maker_cid = "ch_probe_kp_scribe"
    insert_placeholder_char(conn, maker_cid, "Brother Osric", datetime.date(1030, 5, 1), "Male",
                            is_noble=False, roles=["Resident", "Scribe"], dynasty="")
    _stand(maker_cid, shop_sid)
    ctxt_kp = te.shop_of(conn, shop_sid)
    if ctxt_kp and ctxt_kp.get("county"):
        est2 = econ.load(conn)
        crec2 = econ.county(est2, ctxt_kp["county"])
        for gk in ec.GOODS:
            crec2["stock"][gk] = max(float(crec2["stock"].get(gk, 0.0) or 0.0), 50.0)
        econ.reprice_county(est2, ctxt_kp["county"])
        econ.save(conn, est2)
    ctxt_kp = te.shop_of(conn, shop_sid)
    ctxt_kp["shop"]["till"] = max(int(ctxt_kp["shop"].get("till", 0)), 8000)
    ctxt_kp["blob"]["shop"] = ctxt_kp["shop"]
    te._save_blob(conn, shop_sid, ctxt_kp["blob"])

    ord_kp = {}
    for _off in range(7):
        _d_try = datetime.date.fromordinal(day_kp + _off)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600",
                     {"d": _d_try})
        ord_kp = cm.commission(conn, pid, shop_sid, {"g": "book_grammar"})
        if ord_kp.get("ok"):
            day_kp = _d_try.toordinal()
            break
    if not ord_kp.get("ok"):
        oid_kp = "comm_probe_kp_fallback"
        owed_kp = 120
        pf.create_full(conn, "EventNode", {
            "id": oid_kp, "description": "An order of a grammar at Inkhorn.",
            "type": "commission", "fort_id": "", "room_id": shop_sid,
            "room_name": "Inkhorn", "subject_id": pid, "target_id": maker_cid,
            "thread_id": "", "template_key": "commission", "state": "ready",
            "juiciness": 0, "is_public": False, "abs_minute": day_kp * 1440 + 540,
            "duration_min": 0, "created_date": datetime.date.fromordinal(day_kp),
            "rumor_t0": -1,
            "detail": json.dumps({
                "kind": "book", "book_key": "book_grammar", "phrase": "a grammar",
                "shop_sid": shop_sid, "shop_title": "Inkhorn", "settlement": strange_sid,
                "price": 240, "paid": 120, "due_day": day_kp, "ordered_day": day_kp,
                "maker": maker_cid, "maker_name": "Brother Osric",
            }),
        })
    else:
        oid_kp = str(ord_kp.get("order_id") or "")
        owed_kp = int(ord_kp.get("balance") or 0)

    # 1. Shut door refuses fetch_order arming, keeps ask_way speech allowed; open door allows arming;
    #    gate 1 (eligible servant) runs before gate 2 (door_shut) before gate 3 (no_order).
    srv_in_ej = srv_cid in {s.get("cid") for s in ej.eligible_servants(conn, pid, own_fort_id)}
    probe_door.clear()
    probe_door.update({"cid": res_cid, "door_open": False})
    why_inelig_shut, _ = main_ns["_fetch_order_check"](conn, {"id": pid}, res_cid, oid_kp)
    probe_door.clear()
    probe_door.update({"cid": srv_cid, "door_open": False})
    why_shut, row_shut = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, oid_kp)
    why_shut_no_ord, _ = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, "comm_no_such_order")
    kept_aw, ref_aw = main_ns["_door_filter_tokens"](
        [{"verb": "ask_way", "target_cid": srv_cid, "kind": kind10}], pid)
    probe_door["door_open"] = True
    why_open, row_open = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, oid_kp)
    probe_door.clear()
    check(
        "KP10n shut door refuses fetch_order arming (door_shut) while leaving ask_way allowed; "
        "open door permits fetch_order",
        bool(oid_kp) and owed_kp > 0 and srv_in_ej
        and why_inelig_shut == "not_eligible"
        and why_shut == "door_shut" and row_shut is None
        and why_shut_no_ord == "door_shut"
        and main_ns["_FETCH_ORDER_REFUSED"].get("door_shut") == main_ns["DOOR_SHUT_REFUSAL"]
        and len(kept_aw) == 1 and ref_aw == []
        and why_open == "" and isinstance(row_open, dict) and row_open.get("order_id") == oid_kp,
        f"elig={srv_in_ej} inelig_shut={why_inelig_shut} shut=({why_shut}, {row_shut}) "
        f"shut_no_ord={why_shut_no_ord} aw=({kept_aw}, {ref_aw}) open=({why_open}, {row_open})",
    )

    # 2A. Purse check when fetch_order is armed (gate 3 no_order precedes gate 4 short_coin)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = $g",
                 {"p": pid, "g": max(0, owed_kp - 1)})
    why_no_ord_poor, _ = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, "comm_no_such_order")
    why_poor, row_poor = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, oid_kp)
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    why_rich, row_rich = main_ns["_fetch_order_check"](conn, {"id": pid}, srv_cid, oid_kp)
    check(
        "KP10o arming fetch_order is refused (short_coin) when the lord's purse cannot meet owed",
        why_no_ord_poor == "no_order"
        and why_poor == "short_coin" and row_poor is None
        and bool(main_ns["_FETCH_ORDER_REFUSED"].get("short_coin"))
        and why_rich == "" and isinstance(row_rich, dict),
        f"no_ord={why_no_ord_poor} poor=({why_poor}, {row_poor}) rich=({why_rich}, {row_rich})",
    )

    # 1 & 2B. Settle path in parley_turn.resolve_turn (no model): shut door and spent purse
    player_rec = {"id": pid, "name": "The Lord", "roles": ["Player"], "role_desc": "Lord"}
    srv_rec = {"id": srv_cid, "name": "Hob", "roles": ["Resident", "Groom"], "role_desc": "Groom"}
    cmd_kp = {
        "target_cid": srv_cid,
        "target_name": "Hob",
        "proposal": {
            "do": "fetch_order",
            "place": "Strange Town",
            "place_id": strange_sid,
            "place_name": "Strange Town",
            "order_id": oid_kp,
            "order_what": str(ord_kp.get("phrase") or "order"),
            "order_shop": "Inkhorn",
            "who": None, "who_cid": None, "who_name": None, "minutes": None,
        },
    }

    class _StubMain:
        character_locations = probe_locs
        character_moods = {}
        door_parley = probe_door
        parley_stances = {}
        parley_door_lingerers = set()
        parley_entry_reason = {}
        _invite_engage = {}

        @staticmethod
        def _door_partner():
            return probe_door.get("cid") or None

        @staticmethod
        def _sneak_hidden(_a, _b):
            return False

        @staticmethod
        def ensure_has_met(_c, _a, _b):
            return None

        @staticmethod
        def set_mood(*_a, **_k):
            return True

        @staticmethod
        def _mood_now(_c):
            return day_kp * 1440 + 600

        @staticmethod
        def _lord_label_for(_cid, p):
            return (p or {}).get("name") or "the lord"

        @staticmethod
        def _destinations_for(*_a, **_k):
            return []

        @staticmethod
        def dialogue_time_cost(*_a, **_k):
            return 1

        @staticmethod
        def check_and_summarize_leavers(*_a, **_k):
            return None

        @staticmethod
        def run_dialogue_generation(*_a, **_k):
            return ("t", "", "At once, my lord.", {}, None, False, False, None, "none",
                    "probe prompt", None, {"order_response": "accept"})

    sess_shut = ps.NpcParley([pid, srv_cid])
    sess_shut.player_id = pid
    probe_door.clear()
    probe_door.update({"cid": srv_cid, "door_open": False})
    gold_before = purse.balance(conn, ("char", pid))
    turn_shut = pt.resolve_turn(
        _StubMain, conn, None, player_rec, [srv_rec], {srv_cid: srv_rec},
        [player_rec, srv_rec], srv_rec, {"bid": 10, "interrupt": False},
        actor=player_rec, source_text="Fetch my order.", trade_side_effects=False,
        full_brackets=True, sess=sess_shut, tag="probe", command=cmd_kp)
    probe_door.clear()
    deeds_shut = turn_shut.get("deeds") or []
    check(
        "KP10p settle through a shut door refuses fetch_order, moves no coin or journey, and "
        "emits a declined narration deed",
        turn_shut.get("leave_room") is False
        and srv_cid in sess_shut.members
        and purse.balance(conn, ("char", pid)) == gold_before
        and len(tick_engine._load_journeys()) == 0
        and any(d.get("style") == "declined" and "door" in (d.get("text") or "").lower()
                for d in deeds_shut),
        f"turn={turn_shut.get('leave_room')} deeds={deeds_shut}",
    )

    sess_poor = ps.NpcParley([pid, srv_cid])
    sess_poor.player_id = pid
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})
    ie._held_poses[srv_cid] = {"verb": "hold_hands", "partners": [srv_cid, pid], "nature": "tender"}
    ie._held_poses[pid] = {"verb": "hold_hands", "partners": [srv_cid, pid], "nature": "tender"}
    try:
        turn_poor = pt.resolve_turn(
            _StubMain, conn, None, player_rec, [srv_rec], {srv_cid: srv_rec},
            [player_rec, srv_rec], srv_rec, {"bid": 10, "interrupt": False},
            actor=player_rec, source_text="Fetch my order.", trade_side_effects=False,
            full_brackets=True, sess=sess_poor, tag="probe", command=cmd_kp)
        still_held = pid in ie.walking_hold_partners(srv_cid)
    finally:
        ie._held_poses.pop(srv_cid, None)
        ie._held_poses.pop(pid, None)
    deeds_poor = turn_poor.get("deeds") or []
    check(
        "KP10q when servant accepts but order_errand_accepted fails (purse spent meanwhile), "
        "turn_deeds carries declined narration and walking hold stays intact",
        turn_poor.get("leave_room") is False
        and srv_cid in sess_poor.members
        and still_held is True
        and len(tick_engine._load_journeys()) == 0
        and any(d.get("style") == "declined" and "purse" in (d.get("text") or "").lower()
                for d in deeds_poor),
        f"held={still_held} leave={turn_poor.get('leave_room')} deeds={deeds_poor}",
    )


if __name__ == "__main__":
    sys.exit(main())
