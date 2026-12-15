"""Offline probe: riding into a town with a companion (Living Towns WP-B).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_arrival_probe

The owner's bug inbox, 2026-11-09 (greyrockgard, Deepford Castle -> Deepford
Town with his sister Nichola): "my travel companion is not with me" in the
street, and later, in the Town Hall, "she is acting like this is her place".

  T1  arrival at a Settlement puts her on its grounds in the live map, and her
      HOME is untouched: the LOCATED_IN anchor (schedule_model._home_of and the
      fort roster both read it), home_id and SLEEPS_AT
  T2  /life (world_api.world_settlement_life, called directly) draws her a
      pace or two from the lord, at the gate and again after he walks; once her
      tail ends she leaves the moving ring (P3.3 G#15, SPEC_WAVE3) while staying
      drawn on the town street in his company and in journey_runtime.lord_company_at,
      standing by her own spot when he walks on (9a51be86: not pulled to his elbow)
  T3  entering a town building with the lord: she is a visitor (anchor, home,
      bed unchanged) and the household's walk-in reaction is never hers
  T4  the ride home: she is back under her own roof, anchor/home/bed/schedule
      exactly as before the trip; a second round trip changes nothing durable
  T5  regression: arrival at another lord's castle still anchors the company
      at that fort (its roster feeds and beds its guests), and the ride home
      re-anchors her inside her own fort
  T6  move_engine.seed_street runs its two plain candidate queries cleanly
      and is idempotent

Passes on any world: the cast is found by shape (a grown, sheeted soul anchored
in a building of the lord's home fort, with a bed), the town is the first
Settlement by id with a building that reads as somebody's home (a lot is
materialized on the copy when none does yet).
"""
import contextlib
import io
import math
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
import scene_context  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
import world_api  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import schedule_model  # noqa: E402
from db.pose_store import get_pose, set_pose  # noqa: E402
from db.town_arrival import approach_from_nodes, arrival_point  # noqa: E402
from db.roster import fort_roster  # noqa: E402

PASSED, FAILED = [], []
NEAR_M = 4.0   # "within a few metres of the lord"


def now_abs():
    from db import drama_engine
    return int(drama_engine.now_abs(main.conn))


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def q_rows(query, params=None):
    res = main.conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def q_one(query, params=None):
    r = q_rows(query, params)
    return r[0] if r else None


def durable(cid):
    """Everything that says where she LIVES (never where she stands)."""
    anc = q_one("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    bed = q_one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    hid = q_one("MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                {"id": cid})
    home = schedule_model._home_of(main.conn, cid)
    return {"anchor": anc[0] if anc else None,
            "bed": bed[0] if bed else None,
            "home_id": hid[0] if hid else None,
            "sched_home": (home or {}).get("id")}


def journey(pid, frm, to, companions, trip, guards=()):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions),
                      "knights": [], "guards": list(guards)}}


def arrive(j):
    """Both doors an arrival passes, in the game's own order (the tick's
    _advance_journeys and travel_api.ride_talk_advance alike)."""
    journey_runtime.arrive_party(main.conn, j, main.character_locations.__setitem__, [])
    tick_engine._player_arrival(j, events=[])


def life_xz(town, cid):
    people = world_api.world_settlement_life(town)["people"]
    row = next((p for p in people if p["id"] == cid), None)
    return (row["x"], row["z"], row) if row else (None, None, None)


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def life_layout(town):
    from db.generate_on_demand import load_cached_layout
    layout = world_api._serve_castle_grounds(town, load_cached_layout(town) or {})
    return layout, layout.get("size", 100)


def in_fort(node, fort):
    return bool(node) and fort in move_engine.ancestry(node)


def private_home_room(town, pid, cid):
    """A room of a town building that reads as somebody's home (residents
    abed under its roof), as (structure, room). Materializes lots on the copy
    when the town has none built yet."""
    player = main.fetch_characters(main.conn)[0]

    def _try():
        for (sid,) in q_rows(
                "MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"t": town}):
            room = move_engine.entrance_room_of(sid)
            if not room:
                continue
            main.character_locations[pid] = room
            sc = scene_context.build_scene_context(main.conn, player,
                                                   main.character_locations)
            if sc.get("intrusion") and not sc.get("player_is_resident"):
                return sid, room
            print(f"[probe] {sid} not a home to intrude on: intrusion="
                  f"{sc.get('intrusion')} resident={sc.get('player_is_resident')} "
                  f"public={sc.get('is_public_building')} name={sc.get('structure_name')}")
        return None

    found = _try()
    if found:
        return found
    from db.generate_on_demand import materialize_single_lot
    for idx in range(24):
        try:
            materialize_single_lot(main.conn, town, idx)
        except (ValueError, LookupError):
            break
        except Exception as exc:
            print(f"[probe] lot {idx} skipped: {exc}")
            continue
        found = _try()
        if found:
            return found
    # Mint the fixture on the copy: a townsman abed under the first roof
    # with a door makes it a home (scene_context's residents are SLEEPS_AT).
    sid = q_one("MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"t": town})
    room = move_engine.entrance_room_of(sid[0]) if sid else None
    abed = {r[0] for r in q_rows("MATCH (c:Character)-[:SLEEPS_AT]->(:LocationNode) "
                                 "RETURN DISTINCT c.id")}
    who = next(([c] for (c,) in q_rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND c.id <> $c "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"c": cid}) if c not in abed), None)
    if room and who:
        main.conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                          "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": who[0], "r": room})
        print(f"[probe] minted a resident {who[0]} abed in {room}")
        return _try()
    return None


def run():
    conn = main.conn
    main.ai_client = None          # canned lines only; never a model
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    tick_engine._save_journeys([])

    # The companion, by shape: grown, sheeted, anchored in a BUILDING of the
    # home fort (not on its node), with a bed.
    comp, comp_name = None, None
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    for cid, name, dob in q_rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
            "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN DISTINCT c.id, c.name, c.dob ORDER BY c.id", {"f": home_fort}):
        if dob and today and (today.year - dob.year) >= 18:
            comp, comp_name = cid, name
            break
    check("substrate: a household companion", bool(comp), f"fort={home_fort}")
    if not comp:
        return finish()

    county = q_one("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                   "RETURN c.id ORDER BY c.id LIMIT 1", {"f": home_fort})
    town = q_one("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1",
                 {"c": county[0]}) if county else None
    town = town or q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                         "RETURN s.id ORDER BY s.id LIMIT 1")
    town = town[0] if town else None
    check("substrate: a Settlement to ride to", bool(town))
    if not town:
        return finish()
    # The gate is read off the drawn layout (the lord's first visit draws it).
    from db.generate_on_demand import ensure_layout_geometry
    ensure_layout_geometry(conn, town)
    her_roof = move_engine.structure_of(durable(comp)["anchor"]) or durable(comp)["anchor"]
    # The ride home ends at the LORD's own keep (his bed's roof), which need
    # not be the building she lives in: a knight's lodging, a tower.
    _lbed = q_one("MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                  "RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid})
    keep = (move_engine.structure_of(_lbed[0]) if _lbed else None) or her_roof
    print(f"[probe] the lord's keep {keep}; her roof {her_roof}")

    # Start at home: the lord in his keep, the companion at her post.
    move_engine.place_player(keep)
    home_live = move_engine.entrance_room_of(her_roof) or her_roof
    main.character_locations[comp] = home_live
    before = durable(comp)
    sched_before = schedule_model.resolve_schedule(conn, comp)
    print(f"[probe] companion {comp_name} ({comp}) home {before}; town {town}")
    check("substrate: her anchor lies in a building of the home fort",
          in_fort(before["anchor"], home_fort) and before["anchor"] != home_fort,
          str(before))

    for lap in (1, 2):
        tag = f"[lap {lap}] "
        # ---------------- T1: into the town ----------------
        ie._notes.pop(comp, None)
        arrive(journey(pid, home_fort, town, [comp], f"wpb_out_{lap}"))
        live = main.character_locations.get(comp)
        check(tag + "T1 the lord stands on the town's grounds",
              move_engine.on_grounds(main.character_locations.get(pid), town),
              str(main.character_locations.get(pid)))
        check(tag + "T1 she stands on the town's grounds (live map)",
              move_engine.on_grounds(live, town), str(live))
        now = durable(comp)
        check(tag + "T1 her LOCATED_IN anchor travelled with her to the town",
              now["anchor"] == town or in_fort(now["anchor"], town),
              f"anchor={now['anchor']} town={town}")
        check(tag + "T1 home_id and bed unchanged",
              now["home_id"] == before["home_id"] and now["bed"] == before["bed"], str(now))
        check(tag + "T1 her bed and home_id are unchanged",
              now["bed"] == before["bed"] and now["home_id"] == before["home_id"],
              f"{now} vs {before}")
        sched_t1 = schedule_model.resolve_schedule(conn, comp) or {}
        check(tag + "T1 her schedule is the lord's company in the town",
              sched_t1.get("activity") == schedule_model.AWAY_ACTIVITY
              and (sched_t1.get("node") or {}).get("id") == town,
              str(sched_t1))
        check(tag + "T1 away with the lord she is off her own fort's roster",
              comp not in {r["id"] for r in fort_roster(conn, home_fort, exclude_player=True)})
        check(tag + "T1 she is at the lord's heels (a tail was armed)",
              comp in ie.player_tails())

        # ---------------- T2: /life beside the lord ----------------
        # W5: arriving at a town writes the lord's pose at the GATE - the
        # outermost end of the road he came by (db/town_arrival) - not the
        # castle moat's fallback (size/2, size*0.22), which stood him
        # "in the middle of nowhere" 680 m from the stables.
        layout, size = life_layout(town)
        _pose = get_pose(conn, pid)
        check(tag + "T2 the arrival wrote a settlement pose at the town",
              bool(_pose) and _pose.get("kind") == "settlement"
              and _pose.get("ref") == town, str(_pose))
        spot = ((float(_pose["x"]), float(_pose["z"])) if _pose else (size / 2, size * 0.22))
        _mid = (size / 2.0, size / 2.0)
        _appr = approach_from_nodes(conn, home_fort, town)
        check(tag + "T2 the gate is at the town's edge, not its middle (the old fallback)",
              dist(spot, _mid) >= 0.3 * (size / 2.0)
              and dist(spot, (size / 2, size * 0.22)) > 1.0, f"{spot} size {size}")
        if _appr:
            check(tag + "T2 the gate is on the side the party came from",
                  (spot[0] - _mid[0]) * _appr[0] + (spot[1] - _mid[1]) * _appr[1] > 0,
                  f"spot {spot} approach {_appr}")
        _pay = world_api.world_settlement(town)
        _arr = _pay.get("arrival") or {}
        check(tag + "T2 the settlement payload ships the same arrival point",
              abs(_arr.get("x", -1) - spot[0]) < 0.01 and abs(_arr.get("z", -1) - spot[1]) < 0.01,
              f"{_arr} vs {spot}")
        x, z, row = life_xz(town, comp)
        check(tag + "T2 /life draws her", row is not None)
        if row is not None:
            check(tag + f"T2 /life puts her within {NEAR_M} m of the lord at the gate",
                  dist((x, z), spot) <= NEAR_M, f"her ({x:.1f},{z:.1f}) lord {spot}")
        walked = (spot[0] + 23.0, spot[1] - 17.0)
        set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": walked[0],
                             "z": walked[1], "station": None, "walk_carry_m": 0})
        x, z, row = life_xz(town, comp)
        check(tag + "T2 after the lord walks, /life still puts her beside him",
              row is not None and dist((x, z), walked) <= NEAR_M,
              f"her ({x},{z}) lord {walked}")
        # (P3.3 G#15, SPEC_WAVE3): "A voiced companion/knight stands in the moving ring only
        # while her tail/hold is live; 'Bid them stay' (follow_release) lets her go." Once her
        # tail ends she leaves the moving ring (not glued to the lord's elbow), while staying
        # drawn on the street in his company (`AWAY_ACTIVITY`) and in `lord_company_at`.
        ie._end_follow(conn, comp, now_abs(), note="probe: the tail ends")
        x, z, row = life_xz(town, comp)
        from db import earshot as _ear_t2
        check(tag + "T2 with the tail ended she leaves the moving ring but stays on the street in his company",
              row is not None
              and comp not in (_ear_t2._RING.get(town) or ())
              and comp in journey_runtime.lord_company_at(conn, town, locations=main.character_locations)
              and row.get("activity") == schedule_model.AWAY_ACTIVITY,
              f"row={row and {k: row[k] for k in ('x', 'z', 'activity')}} ring={_ear_t2._RING.get(town)}")
        walked2 = (walked[0] + 35.0, walked[1] + 25.0)
        set_pose(conn, pid, {"kind": "settlement", "ref": town, "x": walked2[0],
                             "z": walked2[1], "station": None, "walk_carry_m": 0})
        x2, z2, row2 = life_xz(town, comp)
        check(tag + "T2 with the tail ended she stands on the street by her own spot (not pulled to his elbow)",
              row is not None and row.get("activity") == schedule_model.AWAY_ACTIVITY
              and row2 is not None and (x2, z2) == (x, z),
              f"row={row and {k: row[k] for k in ('x', 'z', 'activity')}} after={row2 and (x2, z2)}")

        # T2c: a second arrival from the OTHER side lands at that side's road.
        if lap == 1 and _appr:
            far, far_dot = None, 1.0
            for (nid,) in q_rows("MATCH (n:LocationNode) WHERE n.type IN "
                                 "['Settlement', 'Village', 'Fortification'] "
                                 "AND n.id <> $t RETURN n.id ORDER BY n.id", {"t": town}):
                v = approach_from_nodes(conn, nid, town)
                if v and v[0] * _appr[0] + v[1] * _appr[1] < far_dot:
                    far, far_dot = nid, v[0] * _appr[0] + v[1] * _appr[1]
            check("T2c substrate: a place on the far side of the town", far is not None and far_dot < 0,
                  f"{far} {far_dot}")
            if far is not None and far_dot < 0:
                first_gate = spot
                move_engine.place_player(keep)
                ie._notes.pop(comp, None)
                arrive(journey(pid, far, town, [comp], "wpb_far_side"))
                _p2 = get_pose(conn, pid) or {}
                _v2 = approach_from_nodes(conn, far, town)
                _g2 = (float(_p2.get("x", -1)), float(_p2.get("z", -1)))
                check("T2c the second arrival stands at a different gate",
                      dist(_g2, first_gate) > 50.0, f"{_g2} vs {first_gate}")
                check("T2c ...on the side that party came from",
                      (_g2[0] - _mid[0]) * _v2[0] + (_g2[1] - _mid[1]) * _v2[1] > 0,
                      f"{_g2} approach {_v2}")
                _x2, _z2, _row2 = life_xz(town, comp)
                check("T2c ...with her beside him there",
                      _row2 is not None and dist((_x2, _z2), _g2) <= NEAR_M,
                      f"her ({_x2},{_z2}) lord {_g2}")
                ie._end_follow(conn, comp, now_abs(), note="probe: far side done")
                spot = _g2

        # ---------------- T3: into a town building with him ----------------
        if lap == 1:
            found = private_home_room(town, pid, comp)
            check("T3 substrate: a town building that reads as somebody's home", bool(found))
        if found:
            sid, room = found
            move_engine.place_player(room)
            for other, loc in list(main.character_locations.items()):
                if loc == room and other not in (pid, comp):
                    main.character_locations[other] = town   # stepped out
            main.character_locations[comp] = room   # the threshold placement
            _bf = ie._begin_follow(conn, None, comp, comp_name,
                                   {"cid": pid, "name": "The Lord", "is_player": True},
                                   main.character_locations, None, pid, None, now_abs(),
                                   reason="probe: walks in with you")
            check(tag + "T3 substrate: she walks in at his heels (a tail)",
                  comp in ie.player_tails(), str(_bf))
            now = durable(comp)
            check(tag + "T3 inside the building she is a visitor: bed and home_id unchanged, anchor still the town's",
                  now["bed"] == before["bed"] and now["home_id"] == before["home_id"]
                  and (now["anchor"] == town or in_fort(now["anchor"], town))
                  and now["anchor"] != keep and not in_fort(now["anchor"], home_fort),
                  f"{now} vs {before}")
            sched_t3 = schedule_model.resolve_schedule(conn, comp) or {}
            sched_t3_nid = (sched_t3.get("node") or {}).get("id")
            check(tag + "T3 her schedule is still the lord's company, never the town building as home",
                  sched_t3.get("activity") == schedule_model.AWAY_ACTIVITY
                  and sched_t3_nid == town and sched_t3_nid != sid,
                  f"sched={sched_t3} sid={sid}")
            scene_context._confrontations.clear()
            scene_context.note_arrival(room, 0)
            payload = main.get_room_details()
            ev = payload.get("entry_event") or {}
            check(tag + "T3 the walk-in reaction is never hers (she came in with him)",
                  ev.get("npc_id") != comp, str(ev)[:200])
            main.active_parley_members = set()
            conn.execute("MATCH (g:GameState) SET g.current_mode = 'explore'")
            ie._end_follow(conn, comp, now_abs(), note="probe: out again")
            move_engine.place_player(town)
            main.character_locations[comp] = town

        # ---------------- T4: the ride home ----------------
        ie._notes.pop(comp, None)
        arrive(journey(pid, town, keep, [comp], f"wpb_home_{lap}"))
        ie._end_follow(conn, comp, now_abs(), note="probe: home")
        now = durable(comp)
        check(tag + "T4 home again: anchor, home_id, bed and schedule home exactly as before",
              now == before, f"{now} vs {before}")
        check(tag + "T4 she stands under her own roof",
              in_fort(main.character_locations.get(comp), home_fort),
              str(main.character_locations.get(comp)))
        main.character_locations[comp] = home_live
        sched_after = schedule_model.resolve_schedule(conn, comp)
        check(tag + "T4 her schedule reads as it did before the trip",
              sched_after == sched_before, f"{sched_after} vs {sched_before}")

    # ---------------- THE COMPANY STAYS HIS COMPANY ----------------
    _saved_locs = dict(main.character_locations)
    _guards = travel_api._guards_of(travel_api._fort_roster(home_fort))
    guard = next((r[0] for r in _guards if r[0] != comp), None)
    ie._notes.pop(comp, None)
    if guard:
        ie._notes.pop(guard, None)
    arrive(journey(pid, home_fort, town, [comp], "wpb_company",
                   guards=[guard] if guard else ()))

    # N1: _return_escort finds the party in the town via the live map.
    esc = travel_api._return_escort(pid, town)
    esc_comps = [r[0] for r in (esc or {}).get("companions", ())]
    esc_guards = [r[0] for r in (esc or {}).get("guards", ())]
    check("N1 _return_escort in the town returns the lord's party",
          esc is not None and comp in esc_comps, str(esc))
    if guard:
        check("N1 _return_escort in the town includes the guard who rode in",
              guard in esc_guards, str(esc))

    # N2: town arrival arms COMPANY_AWAY_FOLLOW_MIN on her follow note.
    f_note = ie._note(comp).get("follow") or {}
    check("N2 her town arrival follow carries COMPANY_AWAY_FOLLOW_MIN",
          f_note.get("max_min") == journey_runtime.COMPANY_AWAY_FOLLOW_MIN,
          str(f_note))
    check("N2 she is in active_followers()",
          comp in ie.active_followers(), str(ie.active_followers()))

    # N3: _street_home_sweep while the lord is in the town leaves his company.
    tick_engine._street_home_sweep(town, main.character_locations, set(),
                                   now_abs(), force=True)
    check("N3 _street_home_sweep with the lord in town leaves the companion in town",
          main.character_locations.get(comp) == town,
          str(main.character_locations.get(comp)))
    if guard:
        check("N3 _street_home_sweep with the lord in town leaves the guard in town",
              main.character_locations.get(guard) == town,
              str(main.character_locations.get(guard)))

    # N4: after her tail ends, _street_home_sweep still leaves her while he is in town.
    ie._end_follow(conn, comp, now_abs(), note="probe: company tail ends")
    tick_engine._street_home_sweep(town, main.character_locations, set(),
                                   now_abs(), force=True)
    check("N4 with her follow ended and the lord still in town, she stays in town",
          main.character_locations.get(comp) == town,
          str(main.character_locations.get(comp)))

    # N5: once the lord's live location leaves the town, a companion left behind stays there.
    main.character_locations[pid] = keep
    tick_engine._street_home_sweep(town, main.character_locations, set(),
                                   now_abs(), force=True)
    check("N5 left behind in the town she stays there (no teleport)",
          main.character_locations.get(comp) == town,
          str(main.character_locations.get(comp)))
    if guard:
        check("N5 left behind in the town the guard stays there (no teleport)",
              main.character_locations.get(guard) == town,
              str(main.character_locations.get(guard)))

    # R1: on a load, ensure_character_locations places her at her town anchor, not her keep bed.
    main.character_locations[pid] = town
    _prev_comp_live = main.character_locations.pop(comp, None)
    main.ensure_character_locations({"id": pid}, [{"id": comp}])
    _r1_live = main.character_locations.get(comp)
    _r1_now = durable(comp)
    check("R1 a load puts her in the town, not in her keep bed",
          _r1_live == _r1_now["anchor"] and _r1_live == town
          and _r1_live != before["bed"],
          f"live={_r1_live} anchor={_r1_now['anchor']} bed={before['bed']}")
    if _prev_comp_live is not None:
        main.character_locations[comp] = _prev_comp_live

    move_engine.place_player(keep)
    main.character_locations.clear()
    main.character_locations.update(_saved_locs)
    ie._notes.pop(comp, None)
    if guard:
        ie._notes.pop(guard, None)

    # ---------------- T5: another lord's castle (regression) ----------------
    fort_a = None
    for (fid,) in q_rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                         "RETURN f.id ORDER BY f.id"):
        if fid != home_fort:
            fort_a = fid
            break
    check("T5 substrate: another lord's castle", bool(fort_a))
    if fort_a:
        ie._notes.pop(comp, None)
        arrive(journey(pid, home_fort, fort_a, [comp], "wpb_castle"))
        _pl = main.character_locations.get(pid)
        print(f"[probe] T5 fort_a={fort_a} lord at {_pl} "
              f"({move_engine.node_type(_pl)}) chain={move_engine.ancestry(_pl)}")
        # (the gate, or wherever the house's hospitality then took him in:
        # arrivals.on_player_arrival may lodge the party in the keep)
        check("T5 the lord is at the visited castle",
              in_fort(_pl, fort_a), str(_pl))
        check("T5 the company is anchored at the visited castle, as before",
              in_fort(durable(comp)["anchor"], fort_a), str(durable(comp)))
        check("T5 ...and stands there in the live map",
              in_fort(main.character_locations.get(comp), fort_a),
              str(main.character_locations.get(comp)))
        ie._end_follow(conn, comp, now_abs(), note="probe: castle")
        ie._notes.pop(comp, None)
        arrive(journey(pid, fort_a, keep, [comp], "wpb_castle_home"))
        ie._end_follow(conn, comp, now_abs(), note="probe: home from the castle")
        now = durable(comp)
        check("T5 home from the castle she is anchored inside her own fort again",
              in_fort(now["anchor"], home_fort) and now["anchor"] != home_fort, str(now))

    # ---------------- T7: a trip bound for a BUILDING in the town (review 2026-11-12) ---------
    import json as _json
    from db.town_arrival import last_trip_approach
    _bld = q_one("MATCH (s:LocationNode {id: $t})-[:CONTAINS]->(b:LocationNode) "
                 "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"t": town})
    if _bld:
        def _trip(to):
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t",
                         {"t": _json.dumps({"trip_id": "t7", "from": home_fort, "to": to,
                                            "mode": "horse", "companions": [], "knights": [],
                                            "guards": []})})
        _trip(town)
        _ap_town = last_trip_approach(conn, town)
        _trip(_bld[0])
        _ap_bld = last_trip_approach(conn, town)
        _other = q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' AND s.id <> $t "
                       "RETURN s.id ORDER BY s.id LIMIT 1", {"t": town})
        _ap_far = last_trip_approach(conn, _other[0]) if _other else None
        check("T7 substrate: the trip to the town itself has an approach", _ap_town is not None,
              str(_ap_town))
        check("T7 a trip bound for a building in the town approaches from the same side",
              _ap_bld is not None and _ap_bld == _ap_town, f"{_ap_bld} vs {_ap_town}")
        check("T7 ...but never the approach of ANOTHER town", _ap_far is None, str(_ap_far))
    else:
        check("T7 substrate: a building in the town", False, town)

    # ---------------- T6: seed_street ----------------
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        n1 = move_engine.seed_street(town)
        n2 = move_engine.seed_street(town)
    out = buf.getvalue()
    check("T6 seed_street runs its candidate queries cleanly",
          "outdoor seeding skipped" not in out, out[-300:])
    check("T6 seed_street is idempotent", isinstance(n1, int) and n2 == 0, f"{n1}, {n2}")

    tick_engine._save_journeys([])
    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
