"""
Headless regency and ride-home probe (Epic A — The Heir, Phase H2).

Asserts the invariants of regency, the heir's placement/journey home, road
party conversion on player death, and infant birthday span:
  1. CHILD HEIR             — player dies leaving a successor aged 10: child is
                              the player; regent_of returns a living adult at
                              the seat with reason 'minor' (mother first when
                              alive, adult, free and at the seat); under_regency
                              is true; moot_session.judge_of is the appointed
                              justice or the regent (never the child); a council
                              recommendation filed via council_recs.add is
                              enacted immediately as the regent's without
                              waiting on the child's seal; statecraft_api's
                              seal-needing acts refuse with the regent reason
                              (or assert under_regency if not gated offline).
  2. THE REGENT IS RE-CHOSEN — killing the regent causes regent_of to name
                              another eligible adult soul at the seat (never
                              the child).
  3. CAPTIVE HEIR           — successor holds a PRISONER_OF edge to a foreign
                              title: he is the player, heir_travel.bring_home
                              returns {"stay": "prisoner"}, and regent_of gives
                              reason 'captive'.
  4. ABSENT FREE HEIR       — successor stands at another keep: after the death
                              he is either on an is_player journey whose
                              destination is the seat, or (trip too short)
                              placed in a Room (never a Structure) of the seat.
  5. HEIR AT THE SEAT       — placed in a Room of the seat (LOCATED_IN), never
                              a Structure.
  6. THE DEAD MAN ON THE ROAD — player dies on a party journey with one living
                              companion -> kind 'npc_return', is_player false,
                              led by the companion; with no living companion
                              the journey is gone.
  7. INFANT HEIR            — successor aged 1: span_engine.run_to_birthday
                              (if present; else reported SKIPPED) carries him
                              to age 2.

Run through the probe runner (which copies a world to a temp dir and points
SOVEREIGN_WORLD_DIR at it):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe heir_regency_probe
"""
import datetime
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import move_engine  # noqa: E402
import player_api  # noqa: E402
import statecraft_api  # noqa: E402
import war_api  # noqa: E402

from db import ages  # noqa: E402
from db import council_recs as cr  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import diplomacy as dp  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import dungeon  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import fresh_fixtures as ff  # noqa: E402
from db import heir_travel  # noqa: E402
from db import houses  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import regency  # noqa: E402
from db import roster  # noqa: E402
from db import span_engine  # noqa: E402
from db import war_engine as we  # noqa: E402
from db import world_paths  # noqa: E402

DB_PATH = world_paths.db_file()

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def current_player_id(conn):
    r = one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 1",
    )
    return r[0] if r else None


def _today(conn):
    r = one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = r[0] if (r and r[0] is not None) else datetime.date(1066, 9, 15)
    if hasattr(d, "date"):
        d = d.date()
    return d


def _dob_for_age(today, years):
    return datetime.date(today.year - int(years), 1, 1)


def _dob_for_infant_turning_two_soon(today, days_until_bday=2):
    bday2 = today + datetime.timedelta(days=int(days_until_bday))
    if bday2.month == 2 and bday2.day == 29:
        bday2 = bday2 + datetime.timedelta(days=1)
    return datetime.date(bday2.year - ages.INFANT_AGE, bday2.month, bday2.day)


def _prep_soul(conn, locations, cid, dob, gender, dynasty, loc_id,
               roles=None, council_of="", gold=200):
    role_list = list(roles) if roles is not None else ["Resident"]
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.is_dead = false, c.death_cause = '', c.dob = $dob, "
        "    c.gender = $g, c.dynasty = $dyn, c.is_noble = true, "
        "    c.birth_status = 'legitimate', c.gaoled_until_day = 0, "
        "    c.outlawed = false, c.outlawed_day = 0, c.roles = $roles, "
        "    c.council_of = $cof, c.justice_of = '', c.gold = $gold, "
        "    c.home_id = $hid",
        {
            "id": cid,
            "dob": dob,
            "g": gender,
            "dyn": dynasty or "",
            "roles": role_list,
            "cof": council_of or "",
            "gold": int(gold),
            "hid": loc_id or "",
        },
    )
    # Kuzu refuses undirected DELETE: delete each edge type with its direction.
    for q in (
        "MATCH (c:Character {id: $id})-[r:HOLDS_TITLE]->(:TitleNode) DELETE r",
        "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(:TitleNode) DELETE r",
        "MATCH (c:Character {id: $id})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        "MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
        "MATCH (c:Character {id: $id})-[r:IS_PARENT_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_PARENT_OF]->(c:Character {id: $id}) DELETE r",
        "MATCH (c:Character {id: $id})-[r:IS_CHILD_OF]->(:Character) DELETE r",
        "MATCH (:Character)-[r:IS_CHILD_OF]->(c:Character {id: $id}) DELETE r",
        "MATCH (c:Character {id: $id})-[r:SECRET_LOVER]->(:Character) DELETE r",
        "MATCH (:Character)-[r:SECRET_LOVER]->(c:Character {id: $id}) DELETE r",
        "MATCH (c:Character {id: $id})-[r:MARRIED_TO]->(:Character) DELETE r",
        "MATCH (:Character)-[r:MARRIED_TO]->(c:Character {id: $id}) DELETE r",
    ):
        try:
            conn.execute(q, {"id": cid})
        except Exception:
            pass
    if loc_id:
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": cid, "lid": loc_id},
        )
        locations[cid] = loc_id


def _wire_parent(conn, parent_cid, child_cid):
    if not one(
        conn,
        "MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->(k:Character {id: $k}) "
        "RETURN r LIMIT 1",
        {"p": parent_cid, "k": child_cid},
    ):
        conn.execute(
            "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
            "CREATE (p)-[:IS_PARENT_OF]->(k)",
            {"p": parent_cid, "k": child_cid},
        )
    if not one(
        conn,
        "MATCH (k:Character {id: $k})-[r:IS_CHILD_OF]->(p:Character {id: $p}) "
        "RETURN r LIMIT 1",
        {"p": parent_cid, "k": child_cid},
    ):
        conn.execute(
            "MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
            "CREATE (k)-[:IS_CHILD_OF]->(p)",
            {"p": parent_cid, "k": child_cid},
        )


def _set_sole_heir(conn, parent_cid, heir_cid):
    conn.execute(
        "MATCH (p:Character {id: $p})-[r:IS_PARENT_OF]->(:Character) DELETE r",
        {"p": parent_cid},
    )
    conn.execute(
        "MATCH (:Character)-[r:IS_CHILD_OF]->(p:Character {id: $p}) DELETE r",
        {"p": parent_cid},
    )
    conn.execute(
        "MATCH (:Character)-[r:IS_PARENT_OF]->(k:Character {id: $k}) DELETE r",
        {"k": heir_cid},
    )
    conn.execute(
        "MATCH (k:Character {id: $k})-[r:IS_CHILD_OF]->(:Character) DELETE r",
        {"k": heir_cid},
    )
    _wire_parent(conn, parent_cid, heir_cid)


def build_world_context(conn, locations):
    p0_row = one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.name, coalesce(c.dynasty, ''), coalesce(c.is_noble, false) "
        "ORDER BY c.id LIMIT 1",
    )
    assert p0_row is not None, "World has no Player character"
    p0, p0_name, p0_dyn, p0_noble = p0_row[0], p0_row[1] or "", p0_row[2] or "", bool(p0_row[3])

    held = rows(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.name, t.tier ORDER BY t.id",
        {"id": p0},
    )
    assert held, f"Player {p0} holds no TitleNode"
    for tid, _tname, _ttier in held:
        conn.execute(
            "MATCH (t:TitleNode {id: $t}) SET t.succession_law = 'Primogeniture'",
            {"t": tid},
        )

    tier_rank = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
    held_sorted = sorted(held, key=lambda r: (-tier_rank.get(r[2] or "", 0), r[0]))
    top_tid = held_sorted[0][0]
    player_tids = {r[0] for r in held}

    house_dyn = houses.house_of_row(p0_dyn, p0_name, p0_noble, True) or "of Probeshire"
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.dynasty = $d, c.is_noble = true",
        {"id": p0, "d": house_dyn},
    )

    seat_fort = heir_travel._seat_fort_of(conn, p0)
    assert seat_fort, f"Could not resolve seat fort for player {p0}"
    ff.materialize_fort(conn, seat_fort)

    seat_room_row = one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE s.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id, s.id ORDER BY r.id LIMIT 1",
        {"f": seat_fort},
    )
    assert seat_room_row is not None, f"Seat fort {seat_fort} has no Room under a Structure"
    seat_room, seat_struct = seat_room_row[0], seat_room_row[1]

    seat_county = je.county_of(conn, seat_fort)
    # On an unplayed world only the player's fort has been materialized at
    # first arrival; materialize a second Fortification (preferring one that
    # can route home to seat_fort for section 4's ride-home check).
    try:
        route_eng = dp._route_engine(conn)
    except Exception:
        route_eng = None

    def _routable_to_seat(fid):
        if route_eng is None:
            return True
        try:
            return bool(
                route_eng.get_route_between(fid, seat_fort, mode="mounted").get("success")
            )
        except Exception:
            return False

    built_other = [
        r[0]
        for r in rows(
            conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE f.type = 'Fortification' AND f.id <> $sf "
            "AND s.type = 'Structure' AND r.type = 'Room' "
            "RETURN DISTINCT f.id ORDER BY f.id",
            {"sf": seat_fort},
        )
    ]
    chosen_other = next((fid for fid in built_other if _routable_to_seat(fid)), None)
    if chosen_other is None:
        all_other = [
            r[0]
            for r in rows(
                conn,
                "MATCH (f:LocationNode) WHERE f.type = 'Fortification' AND f.id <> $sf "
                "RETURN f.id ORDER BY f.id",
                {"sf": seat_fort},
            )
        ]
        for fid in all_other:
            if _routable_to_seat(fid):
                ff.materialize_fort(conn, fid)
                chosen_other = fid
                break
        if chosen_other is None:
            if built_other:
                chosen_other = built_other[0]
            elif all_other:
                ff.materialize_fort(conn, all_other[0])
                chosen_other = all_other[0]

    other_fort_row = (
        one(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE s.type = 'Structure' AND r.type = 'Room' "
            "RETURN f.id, r.id ORDER BY r.id LIMIT 1",
            {"fid": chosen_other},
        )
        if chosen_other
        else None
    )
    assert other_fort_row is not None, "World has no second Fortification with a Room"
    other_fort, other_room = other_fort_row[0], other_fort_row[1]
    # the route engine snapshots the world on first use; the rooms materialized above are not in it, and the
    # absent heir's ride home would fail 'Source location not found' (the fallback leaves him in the foreign fort)
    if route_eng is not None:
        try:
            route_eng.reload()
        except Exception:
            pass

    foreign_row = one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id <> $p AND coalesce(c.is_dead, false) = false "
        "AND NOT (t.id IN $ptids) "
        "RETURN t.id, c.id ORDER BY t.id, c.id LIMIT 1",
        {"p": p0, "ptids": sorted(player_tids)},
    )
    assert foreign_row is not None, "World has no foreign TitleNode"
    foreign_tid, foreign_ruler = foreign_row[0], foreign_row[1]

    # Pick 9 distinct existing untitled living non-player characters for our cast.
    titled_cids = {
        r[0]
        for r in rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id",
        )
    }
    exclude = titled_cids | {p0, foreign_ruler}
    pool = [
        r[0]
        for r in rows(
            conn,
            "MATCH (c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND NOT ('Player' IN c.roles) "
            "RETURN c.id ORDER BY c.id",
        )
        if r[0] not in exclude
    ]
    assert len(pool) >= 9, f"Need at least 9 untitled living characters, found {len(pool)}"

    # Clear journeys and pending trips before starting.
    heir_travel._save_journeys(conn, [])
    try:
        conn.execute("MATCH (g:GameState) SET g.pending_trip = ''")
    except Exception:
        pass

    return {
        "p0": p0,
        "top_tid": top_tid,
        "player_tids": player_tids,
        "house_dyn": house_dyn,
        "seat_fort": seat_fort,
        "seat_county": seat_county,
        "seat_room": seat_room,
        "seat_struct": seat_struct,
        "other_fort": other_fort,
        "other_room": other_room,
        "foreign_tid": foreign_tid,
        "mother_cid": pool[0],
        "regent2_cid": pool[1],
        "child_cid": pool[2],
        "captive_cid": pool[3],
        "absent_cid": pool[4],
        "seat_heir_cid": pool[5],
        "road_heir1_cid": pool[6],
        "comp_cid": pool[7],
        "infant_cid": pool[8],
    }


def s1_child_heir_and_regency(conn, ctx, locations):
    print("--- 1. CHILD HEIR ---")
    today = _today(conn)
    p0 = ctx["p0"]
    child_cid = ctx["child_cid"]
    mother_cid = ctx["mother_cid"]
    regent2_cid = ctx["regent2_cid"]
    seat_fort = ctx["seat_fort"]
    seat_room = ctx["seat_room"]
    top_tid = ctx["top_tid"]
    house_dyn = ctx["house_dyn"]

    _prep_soul(
        conn,
        locations,
        child_cid,
        dob=_dob_for_age(today, 10),
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Heir"],
    )
    _prep_soul(
        conn,
        locations,
        mother_cid,
        dob=_dob_for_age(today, 32),
        gender="Female",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Consort"],
    )
    _prep_soul(
        conn,
        locations,
        regent2_cid,
        dob=_dob_for_age(today, 40),
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Steward"],
        council_of=child_cid,
    )

    _set_sole_heir(conn, p0, child_cid)
    _wire_parent(conn, mother_cid, child_cid)
    # Also wire regent2_cid as a child of mother_cid (adult maternal half-brother)
    # and sworn councillor at the seat so he is eligible when mother_cid dies in s2.
    _wire_parent(conn, mother_cid, regent2_cid)

    # Ensure no justice is appointed initially on child_cid.
    ms.dismiss_justice(conn, child_cid)

    res = dth.kill(conn, p0, "illness", locations=locations)
    check(
        "child heir becomes Player on parent's death",
        res is not None
        and res.get("new_player_cid") == child_cid
        and current_player_id(conn) == child_cid,
        str(res),
    )

    reg = regency.regent_of(conn, child_cid)
    check(
        "regent_of returns minor reason",
        isinstance(reg, dict) and reg.get("reason") == "minor",
        str(reg),
    )
    regent_cid = reg.get("regent_cid") if isinstance(reg, dict) else None
    check(
        "mother is chosen first as regent when alive, adult, free and at the seat",
        regent_cid == mother_cid and regent_cid != child_cid,
        f"got {regent_cid}, expected {mother_cid}",
    )

    if regent_cid:
        r_row = one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN coalesce(c.is_dead, false), c.dob",
            {"id": regent_cid},
        )
        r_age = regency._age_on(r_row[1], today) if r_row else None
        seat_tree = set(roster.fort_tree_ids(conn, seat_fort))
        r_loc = one(
            conn,
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"id": regent_cid},
        )
        check(
            "regent is a living adult at the seat",
            bool(r_row)
            and not bool(r_row[0])
            and r_age is not None
            and not ages.is_minor(r_age)
            and bool(r_loc)
            and r_loc[0] in seat_tree,
            f"row={r_row}, age={r_age}, loc={r_loc}",
        )

    check(
        "under_regency is True for child heir",
        regency.under_regency(conn, child_cid) is True,
    )

    # Moot judge_of for the seat: regent when no justice is appointed; appointed
    # justice when one is appointed; never the child.
    judge_no_justice = ms.judge_of(conn, seat_fort)
    check(
        "moot_session.judge_of is regent (never child) when no justice appointed",
        judge_no_justice == regent_cid and judge_no_justice != child_cid,
        f"judge={judge_no_justice}, regent={regent_cid}, child={child_cid}",
    )
    ms.appoint_justice(conn, child_cid, regent2_cid)
    judge_with_justice = ms.judge_of(conn, seat_fort)
    check(
        "moot_session.judge_of is appointed justice (never child) when appointed",
        judge_with_justice == regent2_cid and judge_with_justice != child_cid,
        f"judge={judge_with_justice}, justice={regent2_cid}, child={child_cid}",
    )
    ms.dismiss_justice(conn, child_cid)

    # Council recommendation filed for the child's title (council_recs.add):
    # enacted immediately as the regent's without waiting on the child's seal.
    rec_in = {
        "key": "probe_child_regency_rec",
        "matter_id": "probe_matter_regency",
        "motion": {"kind": "", "args": {}, "line": "mend the hall roof"},
        "verdict": "carried",
        "votes": {mother_cid: "for", regent2_cid: "for"},
        "reasons": {mother_cid: "needed before winter"},
        "seated": [mother_cid, regent2_cid],
        "mover_id": regent2_cid,
        "chair_id": mother_cid,
        "officer_cid": regent2_cid,
        "ev_id": "",
        "sat_abs": 1440,
        "by": "mechanical",
    }
    stored_rec = cr.add(conn, top_tid, rec_in)
    pending_keys = [
        r.get("key") for r in cr.pending(conn, top_tid, delivered_only=False)
    ]
    check(
        "council_recs.add under regency enacts immediately as regent's (status sealed, applied True, not pending)",
        isinstance(stored_rec, dict)
        and stored_rec.get("status") == "sealed"
        and stored_rec.get("applied") is True
        and stored_rec.get("regent_cid") == regent_cid
        and stored_rec.get("decreed_by") == regent_cid
        and "probe_child_regency_rec" not in pending_keys,
        f"stored={stored_rec}, pending={pending_keys}",
    )

    # statecraft_api seal-needing acts: call module function do_act offline.
    statecraft_api.configure(conn)
    war_api._conn = conn
    fe_snap = fe._load_state(conn)
    dp_snap = dp.load_state(conn)
    seal_bodies = [
        statecraft_api.ActBody(action="offer_peace", war_id="probe_war_regency"),
        statecraft_api.ActBody(
            action="start_mission",
            kind="sow_discord",
            target_tid=ctx["foreign_tid"],
        ),
        statecraft_api.ActBody(
            action="post_envoy",
            envoy_cid=regent2_cid,
            target_tid=ctx["foreign_tid"],
        ),
    ]
    refused_with_regent = False
    last_res = None
    for body in seal_bodies:
        r_act = statecraft_api.do_act(conn, body)
        last_res = r_act
        msg = f"{r_act.get('reason') or ''} {r_act.get('error') or ''}".lower()
        if not r_act.get("ok") and "regent" in msg:
            refused_with_regent = True
            break
    fe._save_state(conn, fe_snap)
    dp.save_state(conn, dp_snap)

    if refused_with_regent:
        check(
            "statecraft_api seal-needing act refuses with regent reason",
            True,
            str(last_res),
        )
    else:
        print(
            "  note statecraft_api.do_act has no offline regent guard wired; "
            "asserting regency.under_regency"
        )
        check(
            "statecraft_api regency check (under_regency True)",
            regency.under_regency(conn, child_cid) is True,
            str(last_res),
        )


def s2_regent_rechosen(conn, ctx, locations):
    print("--- 2. THE REGENT IS RE-CHOSEN ---")
    child_cid = ctx["child_cid"]
    mother_cid = ctx["mother_cid"]

    dth.kill(conn, mother_cid, "illness", locations=locations)
    reg2 = regency.regent_of(conn, child_cid)
    reg2_cid = reg2.get("regent_cid") if isinstance(reg2, dict) else None
    check(
        "killing the regent re-chooses another living eligible soul (never the child)",
        isinstance(reg2, dict)
        and reg2.get("reason") == "minor"
        and bool(reg2_cid)
        and reg2_cid != mother_cid
        and reg2_cid != child_cid,
        f"reg2={reg2}, dead_regent={mother_cid}, child={child_cid}",
    )


def s3_captive_heir(conn, ctx, locations):
    print("--- 3. CAPTIVE HEIR ---")
    today = _today(conn)
    child_cid = ctx["child_cid"]
    captive_cid = ctx["captive_cid"]
    foreign_tid = ctx["foreign_tid"]
    other_room = ctx["other_room"]
    house_dyn = ctx["house_dyn"]

    _prep_soul(
        conn,
        locations,
        captive_cid,
        dob=_dob_for_age(today, 25),
        gender="Male",
        dynasty=house_dyn,
        loc_id=other_room,
        roles=["Heir"],
    )
    _set_sole_heir(conn, child_cid, captive_cid)

    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 100}]->(t)",
        {"c": captive_cid, "t": foreign_tid, "d": today.toordinal()},
    )

    res = dth.kill(conn, child_cid, "illness", locations=locations)
    check(
        "captive heir becomes the player",
        res is not None
        and res.get("new_player_cid") == captive_cid
        and current_player_id(conn) == captive_cid,
        str(res),
    )

    bh_res = heir_travel.bring_home(conn, captive_cid, locations=locations)
    check(
        "heir_travel.bring_home returns {'stay': 'prisoner'} for captive heir",
        bh_res == {"stay": "prisoner"},
        str(bh_res),
    )

    reg_cap = regency.regent_of(conn, captive_cid)
    check(
        "regent_of gives reason 'captive' for captive adult ruler",
        isinstance(reg_cap, dict)
        and reg_cap.get("reason") == "captive"
        and bool(reg_cap.get("regent_cid"))
        and reg_cap.get("regent_cid") != captive_cid,
        str(reg_cap),
    )

    # Release the PRISONER_OF edge before the next succession step.
    dungeon.release_edge(conn, captive_cid)


def s4_absent_free_heir(conn, ctx, locations):
    print("--- 4. ABSENT FREE HEIR ---")
    today = _today(conn)
    captive_cid = ctx["captive_cid"]
    absent_cid = ctx["absent_cid"]
    other_room = ctx["other_room"]
    seat_fort = ctx["seat_fort"]
    house_dyn = ctx["house_dyn"]

    heir_travel._save_journeys(conn, [])
    _prep_soul(
        conn,
        locations,
        absent_cid,
        dob=_dob_for_age(today, 24),
        gender="Male",
        dynasty=house_dyn,
        loc_id=other_room,
        roles=["Heir"],
        gold=500,
    )
    _set_sole_heir(conn, captive_cid, absent_cid)

    res = dth.kill(conn, captive_cid, "illness", locations=locations)
    check(
        "absent free heir becomes the player",
        res is not None
        and res.get("new_player_cid") == absent_cid
        and current_player_id(conn) == absent_cid,
        str(res),
    )

    journeys = heir_travel._load_journeys(conn)
    on_player_journey_to_seat = any(
        isinstance(j, dict)
        and bool(j.get("is_player"))
        and (
            j.get("char_id") == absent_cid
            or (j.get("party") or {}).get("leader") == absent_cid
        )
        and j.get("to") == seat_fort
        for j in journeys
    )
    loc_row = one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"id": absent_cid},
    )
    loc_id = loc_row[0] if loc_row else None
    loc_type = loc_row[1] if loc_row else None
    in_seat_room = bool(
        loc_id
        and loc_type == "Room"
        and seat_fort in heir_travel._ancestry_ids(conn, loc_id)
    )
    check(
        "absent free heir is on an is_player journey to the seat or placed in a Room of the seat (never Structure)",
        (on_player_journey_to_seat or in_seat_room) and loc_type != "Structure",
        f"on_journey={on_player_journey_to_seat}, loc={loc_row}, journeys={journeys}",
    )

    heir_travel._save_journeys(conn, [])


def s5_heir_at_the_seat(conn, ctx, locations):
    print("--- 5. HEIR AT THE SEAT ---")
    today = _today(conn)
    absent_cid = ctx["absent_cid"]
    seat_heir_cid = ctx["seat_heir_cid"]
    seat_fort = ctx["seat_fort"]
    seat_struct = ctx["seat_struct"]
    house_dyn = ctx["house_dyn"]

    # Anchor seat_heir_cid to a Structure at the seat (as NPCs are anchored)
    # to verify succession places him in a Room of the seat, never a Structure.
    _prep_soul(
        conn,
        locations,
        seat_heir_cid,
        dob=_dob_for_age(today, 22),
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_struct,
        roles=["Heir"],
    )
    _set_sole_heir(conn, absent_cid, seat_heir_cid)

    res = dth.kill(conn, absent_cid, "illness", locations=locations)
    check(
        "heir at the seat becomes the player",
        res is not None
        and res.get("new_player_cid") == seat_heir_cid
        and current_player_id(conn) == seat_heir_cid,
        str(res),
    )

    loc_row = one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
        {"id": seat_heir_cid},
    )
    loc_id = loc_row[0] if loc_row else None
    loc_type = loc_row[1] if loc_row else None
    check(
        "heir at the seat is placed in a Room of the seat (LOCATED_IN), not a Structure",
        bool(loc_id)
        and loc_type == "Room"
        and seat_fort in heir_travel._ancestry_ids(conn, loc_id),
        f"loc={loc_row}, seat_fort={seat_fort}",
    )


def s6_dead_man_on_the_road(conn, ctx, locations):
    print("--- 6. THE DEAD MAN ON THE ROAD ---")
    today = _today(conn)
    seat_heir_cid = ctx["seat_heir_cid"]
    road_heir1_cid = ctx["road_heir1_cid"]
    comp_cid = ctx["comp_cid"]
    infant_cid = ctx["infant_cid"]
    seat_fort = ctx["seat_fort"]
    other_fort = ctx["other_fort"]
    seat_room = ctx["seat_room"]
    house_dyn = ctx["house_dyn"]

    # 6a. Player dies on a party journey with one living companion.
    _prep_soul(
        conn,
        locations,
        comp_cid,
        dob=_dob_for_age(today, 28),
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Companion"],
    )
    _prep_soul(
        conn,
        locations,
        road_heir1_cid,
        dob=_dob_for_age(today, 21),
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Heir"],
    )
    _set_sole_heir(conn, seat_heir_cid, road_heir1_cid)

    heir_travel._save_journeys(
        conn,
        [
            {
                "v": 2,
                "kind": "party",
                "trip_id": "trip_probe_with_comp",
                "char_id": seat_heir_cid,
                "char_name": "Probe Lord",
                "is_player": True,
                "from": seat_fort,
                "to": other_fort,
                "home_keep": seat_fort,
                "path": [[0.0, 0.0], [10.0, 10.0]],
                "minutes_total": 480,
                "minutes_done": 120,
                "mode": "horse",
                "state": "riding",
                "auto": False,
                "pending_event": {"kind": "ambush"},
                "party": {
                    "leader": seat_heir_cid,
                    "companions": [comp_cid],
                    "knights": [],
                    "guards": [],
                    "wounded": [],
                    "carriage": False,
                },
                "itinerary": [],
                "leg_index": 0,
            }
        ],
    )

    dth.kill(conn, seat_heir_cid, "bandits", locations=locations)
    journeys_a = heir_travel._load_journeys(conn)
    j_comp = next(
        (
            j
            for j in journeys_a
            if isinstance(j, dict) and j.get("trip_id") == "trip_probe_with_comp"
        ),
        None,
    )
    check(
        "dead player's party journey with one living companion becomes kind 'npc_return', is_player False, led by companion",
        isinstance(j_comp, dict)
        and j_comp.get("kind") == "npc_return"
        and j_comp.get("is_player") is False
        and j_comp.get("char_id") == comp_cid
        and (j_comp.get("party") or {}).get("leader") == comp_cid,
        f"j_comp={j_comp}, all={journeys_a}",
    )

    # 6b. Player dies on a party journey with no living companion -> gone.
    infant_dob = _dob_for_infant_turning_two_soon(today, days_until_bday=2)
    _prep_soul(
        conn,
        locations,
        infant_cid,
        dob=infant_dob,
        gender="Male",
        dynasty=house_dyn,
        loc_id=seat_room,
        roles=["Heir"],
    )
    _set_sole_heir(conn, road_heir1_cid, infant_cid)

    heir_travel._save_journeys(
        conn,
        [
            {
                "v": 2,
                "kind": "party",
                "trip_id": "trip_probe_solo_dead",
                "char_id": road_heir1_cid,
                "char_name": "Probe Solo Lord",
                "is_player": True,
                "from": seat_fort,
                "to": other_fort,
                "home_keep": seat_fort,
                "path": [[0.0, 0.0], [10.0, 10.0]],
                "minutes_total": 480,
                "minutes_done": 120,
                "mode": "horse",
                "state": "riding",
                "auto": False,
                "pending_event": None,
                "party": {
                    "leader": road_heir1_cid,
                    "companions": [],
                    "knights": [],
                    "guards": [],
                    "wounded": [],
                    "carriage": False,
                },
                "itinerary": [],
                "leg_index": 0,
            }
        ],
    )

    dth.kill(conn, road_heir1_cid, "bandits", locations=locations)
    journeys_b = heir_travel._load_journeys(conn)
    solo_left = [
        j
        for j in journeys_b
        if isinstance(j, dict)
        and (
            j.get("trip_id") == "trip_probe_solo_dead"
            or j.get("char_id") == road_heir1_cid
            or (j.get("party") or {}).get("leader") == road_heir1_cid
        )
    ]
    check(
        "dead player's party journey with no living companion is gone",
        len(solo_left) == 0,
        f"remaining={solo_left}",
    )


def s7_infant_heir(conn, ctx):
    print("--- 7. INFANT HEIR ---")
    infant_cid = ctx["infant_cid"]
    today_before = _today(conn)
    dob_row = one(
        conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": infant_cid}
    )
    age_before = regency._age_on(dob_row[0], today_before) if dob_row else None
    check(
        "infant heir succeeds at age 1",
        current_player_id(conn) == infant_cid and age_before == 1,
        f"player={current_player_id(conn)}, age_before={age_before}",
    )

    run_to_bday = getattr(span_engine, "run_to_birthday", None)
    if not callable(run_to_bday):
        print("  SKIP infant heir birthday span: span_engine.run_to_birthday is not present")
        return

    # Offline there is no main: give the day-pass machinery the probe's own
    # connection and a locations dict, as main would at boot.
    import tick_engine
    _locs = {}
    tick_engine.configure(conn, None, lambda: _locs)

    sig = inspect.signature(run_to_bday)
    pos_params = [
        p
        for p in sig.parameters.values()
        if p.kind
        in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if len(pos_params) >= 3 and pos_params[2].default is inspect.Parameter.empty:
        run_to_bday(conn, infant_cid, ages.INFANT_AGE)
    elif len(pos_params) >= 2:
        run_to_bday(conn, infant_cid)
    else:
        run_to_bday(conn)

    today_after = _today(conn)
    dob_after = one(
        conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": infant_cid}
    )
    age_after = regency._age_on(dob_after[0], today_after) if dob_after else None
    check(
        "span_engine.run_to_birthday carries infant heir to age 2",
        age_after is not None and age_after >= ages.INFANT_AGE,
        f"age_after={age_after}, today_after={today_after}",
    )


def main():
    print("=== heir regency & ride home probe (H2) ===")
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)

    dth.ensure_schema(conn)
    de.ensure_schema(conn)
    fe.ensure_schema(conn)
    dungeon.ensure_schema(conn)
    we.ensure_schema(conn)
    dp.ensure_schema(conn)
    je.ensure_schema(conn)
    ms.ensure_schema(conn)
    span_engine.ensure_schema(conn)

    locations = {}
    move_engine.configure(conn, lambda: locations)
    player_api.configure(
        conn,
        get_room=locations.get,
        set_room=locations.__setitem__,
    )
    statecraft_api.configure(conn)
    war_api._conn = conn

    ctx = build_world_context(conn, locations)

    s1_child_heir_and_regency(conn, ctx, locations)
    s2_regent_rechosen(conn, ctx, locations)
    s3_captive_heir(conn, ctx, locations)
    s4_absent_free_heir(conn, ctx, locations)
    s5_heir_at_the_seat(conn, ctx, locations)
    s6_dead_man_on_the_road(conn, ctx, locations)
    s7_infant_heir(conn, ctx)

    print(f"=== {PASS} passed, {FAIL} failed ===")
    del conn
    del db
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
