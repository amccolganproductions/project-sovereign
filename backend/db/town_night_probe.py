"""Offline probe: the lord's company sleeps in its booked beds in a town (Living Towns WP-I).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_night_probe

The owner (2026-11-09): "We need to be sure these people are getting beds if I
decide to stay in the town, be it at an inn with me or whatever."

The sleep is driven through main.post_end_scene itself (no server, no model:
SOVEREIGN_NO_LLM and ai_client None), with main._company_to_bed wrapped as a
spy so the mid-night live map can be read at the minute the clock jumps.

  N1  with the best chamber rented at an inn in the town, the companion and the
      guard who rode in are in the Common Loft when the night begins; a soul of
      his company with NO booking never moves
  N2  in the morning they are in the house's common room, the lord in his
      chamber; her tail on him is still the one armed on arrival
  N3  resolve_schedule: by night she is Asleep in the loft; by day she is in
      the lord's company; the soul with no booking is never Asleep in the loft
  N4  in a Fortification nothing new runs (the helper returns {} without one
      booking read, and nobody moves) though her booking is still live
  N5  the lord alone (no company) sleeps as before
  N6  a second night with the booking expired puts nobody to bed (the lord on
      the taproom floor, no room rented, sleeps as he always has)

Passes on any world: the cast is found by shape (as town_arrival_probe), the
inn is planted in the first Settlement on the copy.
"""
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

import main  # noqa: E402
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import lodging as L  # noqa: E402
from db import schedule_model  # noqa: E402

PASSED, FAILED = [], []
INN_ID = "probe_wpi_inn"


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


def set_clock(minutes, date=None):
    if date is None:
        date = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    main.conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                      {"d": date, "t": int(minutes)})


def clock():
    return q_one("MATCH (g:GameState) RETURN g.current_date, g.current_time")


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
    journey_runtime.arrive_party(main.conn, j, main.character_locations.__setitem__, [])
    tick_engine._player_arrival(j, events=[])


def plant_inn(town):
    from db import generate_on_demand as gd
    from db import poi_generator as pg
    from db import venues
    if q_one("MATCH (s:LocationNode {id: $s}) RETURN s.id", {"s": INN_ID}):
        return INN_ID
    blob = {"charter_category": "Function", "charter_subcategory": "Inn",
            "parent_settlement_id": town, "local_x": 50.0, "local_y": 50.0, "angle": 0.0,
            "venue_kind": "coaching_inn", "venue_grade": "coaching_inn",
            "sign_name": venues.sign_name(INN_ID)}
    nodes = [{"id": INN_ID, "name": "Probe Night Inn", "type": "Structure", "x": 5.0, "y": 5.0,
              "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0,
              "height": 20.0, "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": town, "to": INN_ID}]
    pg.generate_house_interior(nodes, edges, INN_ID, "Inn", 50.0, 50.0, 15.0, 20.0, 0.0, 0.0,
                               town, venue_kind="coaching_inn")
    gd._insert_nodes_edges(main.conn, nodes, edges)
    return INN_ID


SPY = {"calls": 0, "abed": None, "locs": {}, "reads": 0}
_orig_to_bed = main._company_to_bed
_orig_booked = L.booked_room_of
WATCH = []


def _spy_booked(conn, cid, at_min=None):
    SPY["reads"] += 1
    return _orig_booked(conn, cid, at_min)


def _spy_to_bed(conn, pid, locations=None):
    SPY["calls"] += 1
    SPY["reads"] = 0
    L.booked_room_of = _spy_booked
    try:
        out = _orig_to_bed(conn, pid, locations)
    finally:
        L.booked_room_of = _orig_booked
    SPY["abed"] = out
    SPY["locs"] = {c: main.character_locations.get(c) for c in WATCH}
    return out


def sleep(**kw):
    SPY.update({"abed": None, "locs": {}})
    n0 = SPY["calls"]
    res = main.post_end_scene(main.EndSceneRequest(**kw))
    return res, SPY["calls"] - n0


def run():
    conn = main.conn
    main.ai_client = None
    main._company_to_bed = _spy_to_bed
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    tick_engine._save_journeys([])
    L.release_expired(10 ** 9, conn=conn)

    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]
    cast = []
    for cid, dob in q_rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
            "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN DISTINCT c.id, c.dob ORDER BY c.id", {"f": home_fort}):
        if dob and today and (today.year - dob.year) >= 18:
            cast.append(cid)
        if len(cast) == 2:
            break
    check("substrate: two grown household souls", len(cast) == 2, str(cast))
    if len(cast) < 2:
        return finish()
    comp, loner = cast
    # (inn-arrival W1) the counter now places a company by KIND: a servant sleeps in the
    # Common Loft, a knight or a noble in a chamber. This probe is about a booked bed at
    # night, and its companion is booked into the loft, so she is a servant here.
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Footman'], c.is_noble = false",
                 {"c": comp})
    guards = travel_api._guards_of(travel_api._fort_roster(home_fort))
    guard = next((r[0] for r in guards if r[0] not in cast), None)
    check("substrate: a guard of the home fort", bool(guard))

    town = q_one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                 "RETURN s.id ORDER BY s.id LIMIT 1")
    town = town[0] if town else None
    check("substrate: a Settlement", bool(town))
    if not town:
        return finish()
    sid = plant_inn(town)
    rooms = {r[1]: r[0] for r in q_rows(
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"s": sid})}
    taproom = travel_api._social_room(sid)
    loft = rooms.get(L.LOFT_NAME)
    check("substrate: the planted inn has a common room and a Common Loft",
          bool(taproom) and bool(loft) and taproom != loft, str(sorted(rooms)))
    if not (taproom and loft):
        return finish()

    # ---- the ride in, at dusk ----
    set_clock(20 * 60)
    company = [comp] + ([guard] if guard else [])
    for c in company:
        ie._notes.pop(c, None)
    arrive(journey(pid, home_fort, town, [comp], "wpi_in", guards=[guard] if guard else ()))
    tail0 = dict(ie._note(comp).get("follow") or {})
    check("substrate: she rode in with a tail on him", tail0.get("is_player") is True, str(tail0))
    move_engine.place_player(taproom)
    main.character_locations[comp] = taproom          # at his heels
    WATCH[:] = [comp, loner] + ([guard] if guard else [])

    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000", {"c": pid})
    res = L.rent_at_counter(conn, pid, sid, lodging=L.BEST,
                            locations=main.character_locations)
    chamber = (res.get("room") or {}).get("id")
    check("substrate: the counter booked his chamber and loft beds for the company",
          res.get("ok") is True and chamber and chamber != loft
          and all(L.booked_room_of(conn, c) == (sid, L.LOFT_NAME) for c in company),
          str({k: res.get(k) for k in ("ok", "room", "party", "applied", "reason")}))
    # a third soul of his company, who has NO booking, stands in the street
    lt_raw = q_one("MATCH (g:GameState) RETURN g.last_trip")[0]
    lt = json.loads(lt_raw)
    lt["companions"] = list(lt.get("companions") or []) + [loner]
    lt_with_loner = json.dumps(lt)
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": lt_with_loner})
    main.character_locations[loner] = town
    check("substrate: the third soul holds no booking", L.booked_room_of(conn, loner) is None)
    move_engine.place_player(chamber)
    set_clock(21 * 60)

    # ---- N1/N2: the night ----
    out, ncalls = sleep()
    check("N1 the sleep succeeded and woke him at 08:00",
          out.get("success") is True and out.get("woke_at") == 480, str(out)[:200])
    abed = SPY["abed"] or {}
    check("N1 the company with booked beds went to bed",
          ncalls == 1 and set(abed) == set(company) and SPY["reads"] >= len(company),
          f"calls={ncalls} abed={abed} reads={SPY['reads']}")
    check("N1 at nightfall the companion lies in the Common Loft (live map)",
          SPY["locs"].get(comp) == loft, str(SPY["locs"]))
    if guard:
        check("N1 ...and the guard too", SPY["locs"].get(guard) == loft, str(SPY["locs"]))
    check("N1 the soul with no booking never moved",
          SPY["locs"].get(loner) == town and main.character_locations.get(loner) == town,
          f"{SPY['locs'].get(loner)} / {main.character_locations.get(loner)}")
    check("N2 in the morning she is in the common room",
          main.character_locations.get(comp) == taproom,
          f"{main.character_locations.get(comp)} want {taproom}")
    if guard:
        check("N2 ...and the guard", main.character_locations.get(guard) == taproom,
              str(main.character_locations.get(guard)))
    check("N2 the lord wakes in his chamber", main.character_locations.get(pid) == chamber,
          str(main.character_locations.get(pid)))
    tail1 = ie._note(comp).get("follow") or {}
    check("N2 she is still his follower, the same tail (not re-armed)",
          comp in ie.player_tails() and tail1.get("started_min") == tail0.get("started_min"),
          f"{tail1} vs {tail0}")

    # ---- N3: the schedule agrees ----
    d1, t1 = clock()
    set_clock(2 * 60, d1)       # the small hours of the night just slept
    s_night = schedule_model.resolve_schedule(conn, comp) or {}
    s_loner = schedule_model.resolve_schedule(conn, loner) or {}
    set_clock(t1, d1)
    s_day = schedule_model.resolve_schedule(conn, comp) or {}
    check("N3 by night her schedule is Asleep in the Common Loft",
          s_night.get("activity") == "Asleep" and (s_night.get("node") or {}).get("id") == loft,
          str(s_night))
    check("N3 by day she is in the lord's company in the town",
          s_day.get("activity") == schedule_model.AWAY_ACTIVITY
          and (s_day.get("node") or {}).get("id") == town, str(s_day))
    check("N3 the soul with no booking is never Asleep in the loft",
          (s_loner.get("node") or {}).get("id") != loft, str(s_loner))

    # ---- N4: a Fortification: nothing new runs ----
    keep_room = q_one("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
                      "-[:CONTAINS]->(r:LocationNode) WHERE s.type = 'Structure' "
                      "AND r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": home_fort})
    if keep_room:
        move_engine.place_player(keep_room[0])
    main.character_locations[comp] = taproom
    set_clock(9 * 60, d1)       # the lease still runs to noon
    before = {c: main.character_locations.get(c) for c in WATCH}
    out, ncalls = sleep(wake_minute=11 * 60)
    check("N4 substrate: the lord slept in his castle",
          out.get("success") is True and keep_room is not None, str(keep_room))
    check("N4 in a Fortification the company's beds run nothing (live booking ignored)",
          ncalls == 1 and SPY["abed"] == {} and SPY["locs"] == before
          and SPY["reads"] == 0,
          f"abed={SPY['abed']} reads={SPY['reads']} locs={SPY['locs']} before={before}")

    # ---- N5: the lord alone ----
    move_engine.place_player(chamber)
    conn.execute("MATCH (g:GameState) SET g.last_trip = ''")
    before = {c: main.character_locations.get(c) for c in WATCH}
    out, ncalls = sleep(wake_minute=11 * 60 + 30)
    check("N5 the lord alone sleeps as before (nobody put to bed, he wakes where he lay)",
          out.get("success") is True and out.get("woke_at") == 11 * 60 + 30
          and SPY["abed"] == {} and main.character_locations.get(pid) == chamber
          and {c: main.character_locations.get(c) for c in WATCH} == before,
          f"{str(out)[:120]} abed={SPY['abed']}")

    # ---- N7/N8 (G#22): she shares his chamber, on his heel ----
    from db import pose_book as pb
    from db import posture as po
    import act_engine
    _beds = [a for a in act_engine.affordances_for(conn, chamber)["assets"]
             if po.furniture_kind(a.get("name")) == "rest"
             and a.get("rolled") is not True]
    check("N7 substrate: his chamber has a bed", bool(_beds))
    if _beds:
        main.character_locations[comp] = chamber
        ie._begin_follow(conn, None, comp, "Companion",
                         {"cid": pid, "name": "The Lord", "is_player": True},
                         main.character_locations, None, pid, None,
                         L.now_abs(conn), reason="probe: N7 on his heel")

        def _book(src, verb=None):
            pb.release(conn, comp)
            return pb.claim(conn, comp, chamber, _beds[0], verb, L.now_abs(conn),
                            src=src, assets=_beds).get("ok")

        def _kind():
            return (pb.resolve_room(conn, chamber, [comp], L.now_abs(conn),
                                    activity_of={comp: "Asleep"})
                    .get(comp) or {}).get("kind")

        # N8: at 03:00 the walking-lane rule does not stand a sleeping tail
        set_clock(3 * 60, d1)
        check("N8 substrate: her tail makes her 'on the move', her bed booked",
              comp in pb._on_the_move([comp]) and _book("assigned"))
        check("N8 at 03:00, on his heel in his chamber, she stays abed",
              _kind() == "rest" and pb.peek(conn, comp, L.now_abs(conn)),
              str(pb.peek(conn, comp, L.now_abs(conn))))
        set_clock(12 * 60, d1)
        _book("assigned")
        check("N8 ...while by day the same tail is on her feet (unchanged)",
              _kind() == "stand" and not pb.peek(conn, comp, L.now_abs(conn)))

        # N7: she lay down beside him (an act: no end); a night wake keeps it,
        # the morning's releases it
        set_clock(21 * 60, d1)
        _book("act", "lie")
        out, _n = sleep(wake_minute=23 * 60, forced=True)
        _r7 = pb.peek(conn, comp, L.now_abs(conn)) or {}
        check("N7 woken at 23:00 she still lies in his bed",
              out.get("success") is True and _r7.get("src") == "act",
              f"{str(out)[:120]} {_r7}")
        out, _n = sleep(forced=True)
        check("N7 woken into the day, her bed is released",
              out.get("success") is True and out.get("woke_at") == 480
              and not pb.peek(conn, comp, L.now_abs(conn)),
              f"{str(out)[:120]} {pb.peek(conn, comp, L.now_abs(conn))}")
        pb.release(conn, comp)
        ie._end_follow(conn, comp, L.now_abs(conn), note="probe: N7 end tail")
        d1, _t = clock()

    # ---- N6: a second night, the booking expired ----
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": lt_with_loner})
    move_engine.place_player(taproom)           # no room rented: the taproom floor
    main.character_locations[comp] = town
    if guard:
        main.character_locations[guard] = town
    set_clock(21 * 60, d1)
    check("N6 substrate: the lease has run out",
          all(L.booked_room_of(conn, c) is None for c in company))
    before = {c: main.character_locations.get(c) for c in WATCH}
    out, ncalls = sleep()
    check("N6 with the booking expired nobody is put to bed",
          out.get("success") is True and SPY["abed"] == {}
          and SPY["locs"] == before
          and {c: main.character_locations.get(c) for c in WATCH} == before,
          f"abed={SPY['abed']} locs={SPY['locs']} before={before}")
    print(f"[probe] N6 the floor night: woke_at={out.get('woke_at')} "
          f"from {d1} 21:00 to {clock()}")

    # ---- RV1..RV4: review 2026-11-10 (loft rising + gaoled company) ----
    d2, _ = clock()
    set_clock(18 * 60, d2)
    L.release_expired(10 ** 9, conn=conn)
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": lt_raw})
    move_engine.place_player(taproom)
    for c in company:
        main.character_locations[c] = taproom

    # RV1: one Common Loft booking for the lord and his company; the lord wakes
    # in the loft; with no company member on his heel, all rise to the taproom.
    res_rv1 = L.rent_at_counter(conn, pid, sid, room_name=L.LOFT_NAME,
                                locations=main.character_locations)
    loft_rid = L.room_id_of(conn, sid, L.LOFT_NAME)
    bk_rv1 = res_rv1.get("booking") or {}
    check("RV1 the lord takes the Common Loft for himself and his company in one booking",
          res_rv1.get("ok") is True and loft_rid == loft
          and bk_rv1.get("room_name") == L.LOFT_NAME
          and set(bk_rv1.get("party") or ()) == ({pid} | set(company))
          and all(L.booked_room_of(conn, c) == (sid, L.LOFT_NAME)
                  for c in [pid] + company),
          str(res_rv1))
    move_engine.place_player(loft)
    abed_rv1 = main._company_to_bed(conn, pid)
    check("RV1 _company_to_bed puts the company in the Common Loft",
          set(abed_rv1) == set(company)
          and all(main.character_locations.get(c) == loft for c in company),
          f"abed={abed_rv1} locs={{c: main.character_locations.get(c) for c in company}}")
    for c in company:
        if c in ie.active_followers():
            ie._end_follow(conn, c, L.now_abs(conn), note="probe: RV1 clear tail")
    check("RV1 active_followers holds none of the company",
          not (ie.active_followers() & set(company)),
          str(ie.active_followers()))
    rose_rv1 = main._company_rises(conn, pid, abed_rv1)
    check("RV1 _company_rises moves every company member to the common room and returns their count",
          rose_rv1 == len(company)
          and all(main.character_locations.get(c) == taproom for c in company)
          and main.character_locations.get(pid) == loft,
          f"rose={rose_rv1} locs={{c: main.character_locations.get(c) for c in company}}")

    # RV2: the same night again, with one company member on the lord's heel.
    others = [c for c in company if c != comp]
    move_engine.place_player(taproom)
    for c in company:
        main.character_locations[c] = taproom
    comp_name = (q_one("MATCH (c:Character {id: $id}) RETURN c.name",
                       {"id": comp}) or [comp])[0]
    bf_rv2 = ie._begin_follow(
        conn, None, comp, comp_name,
        {"cid": pid, "name": "The Lord", "is_player": True},
        main.character_locations, None, pid, None, L.now_abs(conn),
        reason="probe: RV2 on his heel")
    move_engine.place_player(loft)
    abed_rv2 = main._company_to_bed(conn, pid)
    check("RV2 one company member has a live tail on the lord in the loft",
          bf_rv2 == "follow:begin" and comp in ie.active_followers()
          and not (ie.active_followers() & set(others))
          and set(abed_rv2) == set(company)
          and all(main.character_locations.get(c) == loft for c in company),
          f"bf={bf_rv2} followers={ie.active_followers()} abed={abed_rv2}")
    rose_rv2 = main._company_rises(conn, pid, abed_rv2)
    check("RV2 after _company_rises the tailed member stays in the loft and the others go to the common room",
          rose_rv2 == len(others)
          and main.character_locations.get(comp) == loft
          and all(main.character_locations.get(c) == taproom for c in others),
          f"rose={rose_rv2} comp={main.character_locations.get(comp)} "
          f"others={{c: main.character_locations.get(c) for c in others}}")
    ie._end_follow(conn, comp, L.now_abs(conn), note="probe: RV2 end tail")
    check("RV2 her tail is ended afterwards",
          comp not in ie.active_followers(), str(ie.active_followers()))

    # RV3 & RV4: a company member held by the law (gaoled_until_day > 0).
    main.character_locations[comp] = town
    for c in others:
        main.character_locations[c] = taproom
    s_rv4_before = schedule_model.resolve_schedule(conn, comp) or {}
    gaol_day = int(d2.toordinal()) + 5
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d",
                 {"id": comp, "d": gaol_day})
    abed_rv3_gaol = main._company_to_bed(conn, pid)
    check("RV3 while gaoled_until_day > 0, _company_to_bed omits her and leaves her location unchanged",
          comp not in journey_runtime.company_at_liberty(conn, company)
          and comp not in abed_rv3_gaol
          and main.character_locations.get(comp) == town,
          f"abed={abed_rv3_gaol} loc={main.character_locations.get(comp)}")
    away_rv4_gaol = schedule_model._away_with_lord(conn, comp)
    s_rv4_gaol = schedule_model.resolve_schedule(conn, comp) or {}
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0",
                 {"id": comp})
    abed_rv3_free = main._company_to_bed(conn, pid)
    check("RV3 once gaoled_until_day is 0 again, the next _company_to_bed call beds her",
          comp in journey_runtime.company_at_liberty(conn, company)
          and comp in abed_rv3_free
          and abed_rv3_free[comp].get("room") == loft
          and main.character_locations.get(comp) == loft,
          f"abed={abed_rv3_free} loc={main.character_locations.get(comp)}")
    s_rv4_after = schedule_model.resolve_schedule(conn, comp) or {}
    check("RV4 while gaoled her schedule is not AWAY_ACTIVITY; back at liberty it matches what it was before",
          away_rv4_gaol is None
          and s_rv4_gaol.get("activity") != schedule_model.AWAY_ACTIVITY
          and s_rv4_before.get("activity") == schedule_model.AWAY_ACTIVITY
          and s_rv4_after == s_rv4_before,
          f"before={s_rv4_before} gaoled={s_rv4_gaol} after={s_rv4_after}")

    tick_engine._save_journeys([])
    L.release_expired(10 ** 9, conn=conn)
    return finish()


def finish():
    main._company_to_bed = _orig_to_bed
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
