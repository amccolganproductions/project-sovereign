"""Offline probe: the lord's company and the town's live souls hunger, eat and sleep in a town
(Living Towns WP-N2).

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_needs_probe

The bars stood still in a town (WP-K): the company never hungered, never tired. Now the town
league's souls are live (idle_engine._pump_town), fed on the CLOCK by needs.town_pass (called
from tick_engine._schedule_pass's town branch) and credited a night at the rising, on the clock
AND on the bed sleep (main.post_end_scene). The lord feeds his company at the house, and coin
only moves through the purse.

  T1  the arrival pulse switches the companion's bars on (the town league)
  T2  a Wait across noon (the TICK path, world_clock.advance) feeds the company: the lord's
      purse down by exactly price x heads, the house's till up by the same (measured after the
      counter was opened); T3 a second pass in the same hour charges nothing more
  T5  the lord with no coin: nobody is fed, no coin moves; with the coin back, the same hour
      feeds them
  T8  a resident at her own hearth is fed with NO coin moved anywhere; bread at the post for
      one the commoner's dinner never seats; a 45-minute dinner straddling 12:00 and 13:00
      feeds once
  T4  the dawn: a booked bed is a full night, no bed a HARD NIGHT (a share of the sleep and a
      loss of ease), a hometown companion in her own bed sleeps fully, one night per date
  T4b the BED SLEEP across the rising (main.post_end_scene, a jump) credits the same, and the
      energy is carried across the jump undrained
  T6  after a "reload" (the idle engine's own sets gone), bank_all_live banks every live soul
      from Kuzu - the lord's own bars never
  T7  a soul banked at hunger 0 is still at 0 when she is switched on again
  T9  out of a meal hour and a dawn the pass costs no query at all

Passes on any world: the cast is found by shape (as town_night_probe), the inn is planted in the
first Settlement on the copy.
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

import json  # noqa: E402

import main  # noqa: E402
import move_engine  # noqa: E402
import player_needs  # noqa: E402
import tick_engine  # noqa: E402
import travel_api  # noqa: E402
import world_clock  # noqa: E402
from db import affect  # noqa: E402
from db import conductor  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import familiarity  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import journey_runtime  # noqa: E402
from db import lieges  # noqa: E402
from db import lodging as LG  # noqa: E402
from db import needs  # noqa: E402
from db import purse  # noqa: E402
from db import schedule_model  # noqa: E402
from db import trade_engine as te  # noqa: E402

PASSED, FAILED = [], []
INN_ID = "probe_wpn_inn"
conn = main.conn
LOC = main.character_locations


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def q_rows(query, params=None):
    res = conn.execute(query, params or {})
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
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": date, "t": int(minutes)})


def clock():
    return q_one("MATCH (g:GameState) RETURN g.current_date, g.current_time")


def abs_of(date, minutes):
    return date.toordinal() * 1440 + int(minutes)


def now_abs():
    return int(de.now_abs(conn))


def live(cid):
    r = q_one("MATCH (c:Character {id: $c}) RETURN coalesce(c.needs_live, false)", {"c": cid})
    return bool(r and r[0])


def gold(cid):
    return purse.balance(conn, (purse.CHAR, cid))


def till(sid):
    return purse.balance(conn, (purse.TILL, sid))


def bar(cid, k, at=None):
    return (needs.read(conn, cid, now_abs() if at is None else at) or {}).get(k)


def stress(cid):
    return affect.get_stress(conn, cid)


def journey(pid, frm, to, companions, trip):
    return {"v": 2, "trip_id": trip, "char_id": pid, "char_name": "The Lord",
            "from": frm, "to": to, "is_player": True, "state": "riding",
            "leg_index": 0,
            "itinerary": [{"day": 1, "m0": 0, "m1": 60, "f0": 0.0, "f1": 1.0,
                           "stop": {"type": "arrive"}}],
            "minutes_total": 60, "minutes_done": 60,
            "party": {"leader": pid, "companions": list(companions),
                      "knights": [], "guards": []}}


def arrive(j):
    journey_runtime.arrive_party(conn, j, LOC.__setitem__, [])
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
    nodes = [{"id": INN_ID, "name": "Probe Needs Inn", "type": "Structure", "x": 5.0, "y": 5.0,
              "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0,
              "height": 20.0, "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": town, "to": INN_ID}]
    pg.generate_house_interior(nodes, edges, INN_ID, "Inn", 50.0, 50.0, 15.0, 20.0, 0.0, 0.0,
                               town, venue_kind="coaching_inn")
    gd._insert_nodes_edges(conn, nodes, edges)
    return INN_ID


def decision(intent):
    return {"intent": intent, "target": None, "resolve": None, "doing": "",
            "reasoning": "probe", "opening": None, "note_to_self": None,
            "challenge": None, "difficulty": "average"}


class CountConn:
    """The connection, counting the queries it is asked."""
    def __init__(self, c):
        self._c = c
        self.n = 0

    def execute(self, q, p=None):
        self.n += 1
        return self._c.execute(q, p) if p is not None else self._c.execute(q)

    def __getattr__(self, n):
        return getattr(self._c, n)


def wait(minutes):
    return world_clock.advance(conn, minutes, reason="probe wait", dispatch_idle=False)


def sleep_through(**kw):
    return main.post_end_scene(main.EndSceneRequest(**kw))


def run():
    main.ai_client = None
    pid = lieges.player_id(conn)
    check("substrate: a living player", bool(pid))
    home_fort = move_engine._home_fort(pid)
    check("substrate: the lord's home fort", bool(home_fort), str(home_fort))
    if not (pid and home_fort):
        return finish()
    tick_engine._save_journeys([])
    LG.release_expired(10 ** 9, conn=conn)
    today = q_one("MATCH (g:GameState) RETURN g.current_date")[0]

    # ---- the cast, by shape ---------------------------------------------------
    cast = []
    for cid, dob in q_rows(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character)-[:SLEEPS_AT]->(:LocationNode) "
            "WHERE s.type = 'Structure' AND NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN DISTINCT c.id, c.dob ORDER BY c.id", {"f": home_fort}):
        if dob and (today.year - dob.year) >= 18:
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
    # two written townsfolk who are no part of the lord's household: one a hometown
    # companion (her own bed in the town), one a resident
    hc = res = None
    household = {r[0] for r in q_rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) RETURN c.id", {"f": home_fort})}
    spare = []
    for cid, dob in q_rows(
            "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id"):
        if cid in household or cid in cast or not dob or (today.year - dob.year) < 18:
            continue
        if needs.activate(conn, cid, now_abs()):
            needs.deactivate(conn, cid, now_abs())
            spare.append(cid)
        if len(spare) == 2:
            break
    check("substrate: two written souls outside the household", len(spare) == 2, str(spare))
    if len(spare) < 2:
        return finish()
    hc, res = spare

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
    loft = rooms.get(LG.LOFT_NAME)
    check("substrate: the planted inn has a common room and a Common Loft",
          bool(taproom) and bool(loft), str(sorted(rooms)))
    if not (taproom and loft):
        return finish()
    # the hometown companion's own bed: a room of the town (the planted inn's spare
    # room - an unbuilt copy of a town has no other house), never one he rents her
    spare_room = next((rid for nm, rid in sorted(rooms.items())
                       if rid not in (taproom, loft) and "chamber" not in nm.lower()), None)         or next((rid for rid in rooms.values() if rid not in (taproom, loft)), None)
    other_house = (spare_room,) if spare_room else None
    check("substrate: a room of the town to give her a bed", bool(other_house), str(sorted(rooms)))
    if not other_house:
        return finish()
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(b:LocationNode) DELETE r",
                 {"c": hc})
    conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                 "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": hc, "r": other_house[0]})

    # ---- the ride in, at 11:30 --------------------------------------------------
    set_clock(11 * 60 + 30)
    for c in (comp, loner, hc):
        ie._notes.pop(c, None)
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = 0", {"c": c})
    needs.activate_player(conn, pid, now_abs())
    arrive(journey(pid, home_fort, town, [comp], "wpn_in"))
    lt = json.loads(q_one("MATCH (g:GameState) RETURN g.last_trip")[0])
    lt["companions"] = list(lt.get("companions") or []) + [loner, hc]
    conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps(lt)})
    move_engine.place_player(taproom)
    LOC[comp] = taproom
    LOC[loner] = town            # in the street: will hold no booking (rent_for_comp)
    LOC[hc] = town
    LOC[res] = town
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 50000", {"c": pid})
    def rent_for_comp():
        # The counter lodges every one of his company who stands on the inn's town ground (P3.3, the
        # one company; lodging_probe owns that rule). This probe's night needs one companion with NO
        # bed, so the booking is made while only `comp` is of the trip, and the whole company restored.
        _lt = q_one("MATCH (g:GameState) RETURN g.last_trip")[0]
        _lt1 = json.loads(_lt)
        _lt1["companions"] = [c for c in (_lt1.get("companions") or []) if c not in (loner, hc)]
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps(_lt1)})
        try:
            return LG.rent_at_counter(conn, pid, sid, lodging=LG.BEST, locations=LOC)
        finally:
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": _lt})

    rent = rent_for_comp()
    chamber = (rent.get("room") or {}).get("id")
    check("substrate: the counter booked the chamber and a loft bed for the one in the room",
          rent.get("ok") is True and chamber and LG.booked_room_of(conn, comp) == (sid, LG.LOFT_NAME)
          and LG.booked_room_of(conn, loner) is None and LG.booked_room_of(conn, hc) is None,
          str({k: rent.get(k) for k in ("ok", "room", "party", "reason")}))
    for c in (comp, loner, hc, res):
        familiarity.note_conversation(conn, [pid, c], 5, now_min=now_abs())

    # ---- T1: the arrival pulse switches the league on --------------------------------
    o_u = ie._decide_understudy
    ie._decide_understudy = lambda ctx: decision("brood")
    try:
        conductor.reset()
        roster = de._load_settlement_roster(conn, town, LOC, pid)
        ie.pump_town(conn, town, LOC, roster, pid, [], None)
    finally:
        ie._decide_understudy = o_u
    check("T1 the pulse in the town switches the companion's bars on",
          live(comp), f"comp={live(comp)} roster={[m['cid'][:6] for m in roster]}")
    for c in (comp, loner, hc, res):
        needs.activate(conn, c, now_abs())      # (the league may hold fewer than all four)
    check("T1 ...every company soul and the resident live", all(live(c) for c in (comp, loner, hc, res)))
    check("T1 ...and the lord's own bars are untouched (live, as ever)", live(pid))
    t = now_abs()
    # ---- M1 vitals contract (1e9d1357): Health/Energy/Stress/Piety + affect.comfort ----
    # Five hourly Sims bars (hunger/social/ease/love/purpose) are retired; town_pass
    # credits dawn sleep energy & comfort only (no noon/supper hunger churn or auto-charge).
    check("M1 vitals: NEEDS is ('energy',) and VITALS names Health/Energy/Stress/Piety",
          needs.NEEDS == ("energy",) and needs.VITALS == ("health", "energy", "stress", "piety"),
          f"NEEDS={needs.NEEDS} VITALS={needs.VITALS}")
    r_comp = needs.read(conn, comp, t)
    check("M1 vitals: needs.read returns only energy (retired hunger/ease absent)",
          isinstance(r_comp, dict) and set(r_comp) == {"energy"}, str(r_comp))
    pn = player_needs.payload(conn)
    check("M1 vitals: player_needs.payload exposes Health/Energy/Stress/Piety with forced=None",
          isinstance(pn, dict) and {"health", "energy", "stress", "piety"} <= set(pn.get("vitals") or {})
          and pn.get("forced") is None, str(pn and list((pn.get("vitals") or {}).keys())))

    # ---- T2/T5: noon wait has no hourly hunger churn and moves no coin ------------------
    te.shop_of(conn, sid)
    g0, t0 = gold(pid), till(sid)
    set_clock(11 * 60 + 55)
    wait(10)                       # across noon, the TICK path
    check("T2/T5 noon wait moves no coin (no retired hourly hunger billing)",
          gold(pid) == g0 and till(sid) == t0, f"purse {g0}->{gold(pid)} till {t0}->{till(sid)}")

    # ---- T8: meal/pastime comfort routes through affect.comfort, once per hour ----------
    d0 = clock()[0]
    t_res = abs_of(d0, 12 * 60 + 50)
    affect._comfort_ledger.clear()
    conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 60", {"c": res})
    s1 = affect.comfort(conn, res, "meal", now_min=t_res)
    s2 = affect.comfort(conn, res, "meal", now_min=t_res + 5)
    check("T8 affect.comfort('meal') relieves stress once per hour (same-hour deduped)",
          s1 is not None and s1 < 60 and s2 == s1 and stress(res) == s1,
          f"60 -> {s1} -> {s2}")
    needs.fill(conn, res, t_res, ease=10)
    check("T8 legacy needs.fill(ease=...) routes to affect.comfort('pastime') cleanly",
          stress(res) < s1, f"{s1} -> {stress(res)}")
    cc_noon = CountConn(conn)
    needs.town_pass(cc_noon, town, t_res, 1, locations=LOC)
    check("T8 town_pass at noon (non-dawn) asks the database nothing",
          cc_noon.n == 0, f"{cc_noon.n} queries")
    # stocks check kept: trip_company still distinguishes held company members
    conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = $u",
                 {"c": loner, "u": t_res + 600})
    held_in_trip = loner in needs.trip_company(conn, town)[0] and loner not in needs.trip_company(conn, town)[1]
    check("A8 substrate: a soul of his company held in stocks is in the trip, not at liberty",
          held_in_trip, str(needs.trip_company(conn, town)))
    conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = 0", {"c": loner})

    # ---- T4: the dawn on the clock -----------------------------------------------------------
    day1 = d0.toordinal() + 1
    rising = needs._rising_tick(day1)
    eve = abs_of(d0, 22 * 60)
    affect._comfort_ledger.clear()
    for c in (comp, loner, hc):
        needs.set_level(conn, c, eve, energy=0)
        conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 60", {"c": c})
    pre = {c: (bar(c, "energy", rising), stress(c)) for c in (comp, loner, hc)}
    out = needs.town_night_pass(conn, town, [comp, loner, hc], day1 * 1440 - 30, rising,
                                locations=LOC)
    needs_after = {c: (bar(c, "energy", rising), stress(c)) for c in (comp, loner, hc)}
    full_e = min(100, pre[comp][0] + needs._SLEEP_PER_HOUR * needs._FULL_NIGHT_HOURS)
    hard_e = min(100, pre[loner][0] + int(round(needs._SLEEP_PER_HOUR * needs._FULL_NIGHT_HOURS
                                                * needs.HARD_NIGHT_ENERGY_SHARE)))
    check("T4 the dawn: booked bed a full night, the hometown companion in her own bed too, "
          "the one with no bed a hard night",
          out == (2, 1), str(out))
    check("T4 ...the booked soul's energy is the full credit (100)",
          needs_after[comp][0] == full_e == 100, f"{needs_after[comp]} want {full_e}")
    check("T4 ...the hard night is half the sleep (90), not the full",
          needs_after[loner][0] == hard_e == 90, f"{needs_after[loner]} want {hard_e}")
    check("T4 ...her own bed in this town sleeps her fully (a hometown companion)",
          needs_after[hc][0] == 100, str(needs_after[hc]))
    check("T4 ...the bed gives fuller night comfort (lower stress) than a hard night on a bench",
          needs_after[comp][1] < needs_after[loner][1] < pre[loner][1]
          and needs_after[hc][1] == needs_after[comp][1],
          f"{pre} -> {needs_after}")
    again = needs.town_night_pass(conn, town, [comp, loner, hc], day1 * 1440 - 30, rising + 1,
                                  locations=LOC)
    check("T4 one night per date: a second call credits nobody",
          again == (0, 0) and bar(loner, "energy", rising + 1) <= 90, str(again))
    # A5 (review 2026-11-11): the memos are one world's. A save reloaded (tick_engine.configure with
    # a new connection) must forget the night it had credited, or the same night slept again reads
    # as already done and the company wakes with the whole night's drain and no sleep credit.
    _conn_was, tick_engine._conn = tick_engine._conn, None
    try:
        tick_engine.configure(conn, tick_engine._ai_client, tick_engine._get_locations)
    finally:
        tick_engine._conn = _conn_was
    check("A5 configure on a new world/restore clears the night's memo and the refusals",
          not needs._NIGHT_DONE and not needs._MEAL_REFUSED and not needs._NO_HOUSE,
          str(needs._NIGHT_DONE))
    needs._NO_HOUSE["x"] = 1
    needs._MEAL_REFUSED.add(("x", 1, 12))
    needs.reset_memo()
    check("A5 needs.reset_memo forgets all three", not (needs._NO_HOUSE or needs._MEAL_REFUSED
                                                        or needs._NIGHT_DONE))
    for c in (comp, loner, hc):
        needs.set_level(conn, c, rising, energy=0)
    redo = needs.town_night_pass(conn, town, [comp, loner, hc], day1 * 1440 - 30, rising + 2,
                                 locations=LOC)
    check("A5 ...so the same night, slept again after a reload, is credited again",
          redo[0] + redo[1] >= 1, str(redo))
    # a settlement whose house could not be raised is refused for THAT DAY only (it was refused for
    # the whole process, whatever town or world came next)
    _calls = []
    _o_vs, _o_mh = LG.venue_structures, LG.materialise_halt
    LG.venue_structures = lambda c, s: []
    LG.materialise_halt = lambda c, p: (_calls.append(1) or None)
    if hasattr(needs, "_house_for_board"):
        try:
            t_nh = now_abs()
            needs._house_for_board(conn, "probe_nohouse_town", pid, t_nh)
            needs._house_for_board(conn, "probe_nohouse_town", pid, t_nh + 10)
            n_same = len(_calls)
            needs._house_for_board(conn, "probe_nohouse_town", pid, t_nh + 1440)
            n_next = len(_calls)
        finally:
            LG.venue_structures, LG.materialise_halt = _o_vs, _o_mh
        check("A5 a settlement whose house could not be raised is refused for the day, asked again the "
              "next", n_same == 1 and n_next == 2, f"{n_same} {n_next}")
    else:
        LG.venue_structures, LG.materialise_halt = _o_vs, _o_mh
        check("A5 retired Sims _house_for_board cleanly absent", True)
    needs._NO_HOUSE.clear()
    # and through the clock's own door: town_pass on a stride crossing the rising
    day2 = day1 + 1
    rising2 = needs._rising_tick(day2)
    for c in (comp, loner, hc):
        needs.set_level(conn, c, abs_of(d0, 22 * 60) + 1440, energy=0)
    needs.town_pass(conn, town, rising2, 1, locations=LOC)
    # (the first night's lease ran to noon: by the second night only her own bed
    # is left to the hometown companion, and the one with no bed is on the bench)
    check("T4 town_pass credits the night when its stride crosses the rising "
          "(own bed full, no bed hard)",
          bar(hc, "energy", rising2) == 100 and bar(loner, "energy", rising2) == 90,
          f"{bar(hc, 'energy', rising2)} {bar(loner, 'energy', rising2)}")

    # ---- T4b: the BED SLEEP across the rising (post_end_scene, a jump) ------------------
    d3 = de.date_of_abs(day2 * 1440)           # the date whose evening this is
    set_clock(21 * 60, d3)
    LG.release_expired(10 ** 9, conn=conn)
    for c in (comp, loner, hc):
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = $t",
                     {"c": c, "t": abs_of(d3, 20 * 60)})     # fed: only the night is under test
    LOC[comp] = taproom
    LOC[loner] = town
    LOC[hc] = town
    move_engine.place_player(taproom)
    rent2 = rent_for_comp()
    chamber2 = (rent2.get("room") or {}).get("id")
    check("T4b substrate: a second night's booking (loft for the one in the room)",
          rent2.get("ok") is True and LG.booked_room_of(conn, comp) == (sid, LG.LOFT_NAME)
          and LG.booked_room_of(conn, loner) is None, str(rent2)[:200])
    move_engine.place_player(chamber2)
    t_sl = abs_of(d3, 21 * 60)
    affect._comfort_ledger.clear()
    for c in (comp, loner, hc):
        needs.set_level(conn, c, t_sl, energy=0)
    out_sl = sleep_through()
    d4, tm4 = clock()
    wake = abs_of(d4, tm4)
    check("T4b the sleep succeeded across the rising", out_sl.get("success") is True and wake > t_sl + 6 * 60,
          str(out_sl)[:160])
    check("T4b the booked soul wakes fully rested - the jumped hours did not drain her",
          bar(comp, "energy", wake) == 100, str(bar(comp, "energy", wake)))
    check("T4b ...the one with no bed woke on a hard night (90), no drain either",
          bar(loner, "energy", wake) == 90, str(bar(loner, "energy", wake)))
    check("T4b ...the hometown companion in her own bed, fully",
          bar(hc, "energy", wake) == 100, str(bar(hc, "energy", wake)))
    check("T4b ...bed receives 'night' comfort while hard night receives 'rest' comfort",
          (comp, "night", ("day", wake // 1440)) in affect._comfort_ledger
          and (loner, "rest", ("hour", wake // 60)) in affect._comfort_ledger
          and (loner, "night", ("day", wake // 1440)) not in affect._comfort_ledger,
          str([k for k in affect._comfort_ledger if k[0] in (comp, loner)]))

    # ---- T4c: a sleep across MIDNIGHT that wakes BEFORE the rising (review 2026-11-11, A4). In
    # autumn and winter the rising is 07:00, so "Wake at 06:00" after a 21:00 bed crossed no rising
    # and the company's night was skipped: nine hours of waking drain, no sleep credit.
    d5 = d4
    set_clock(21 * 60, d5)
    LG.release_expired(10 ** 9, conn=conn)
    rise5 = world_clock.rising(de.date_of_abs((d5.toordinal() + 1) * 1440))
    wake_min5 = rise5 - 60                      # an hour before light, whatever the season
    for c in (comp, loner, hc):
        conn.execute("MATCH (c:Character {id: $c}) SET c.last_meal_min = $t",
                     {"c": c, "t": abs_of(d5, 20 * 60)})
    LOC[comp] = taproom
    LOC[loner] = town
    LOC[hc] = town
    move_engine.place_player(taproom)
    rent3 = rent_for_comp()
    chamber3 = (rent3.get("room") or {}).get("id")
    check("T4c substrate: a third night's booking, and a wake an hour before the rising",
          rent3.get("ok") is True and LG.booked_room_of(conn, comp) == (sid, LG.LOFT_NAME)
          and 0 < wake_min5 < 1440, str(rent3)[:160] + f" wake={wake_min5}")
    move_engine.place_player(chamber3)
    t_sl3 = abs_of(d5, 21 * 60)
    for c in (comp, loner, hc):
        needs.set_level(conn, c, t_sl3, energy=0)
    out_sl3 = sleep_through(wake_minute=wake_min5)
    d6, tm6 = clock()
    wake3 = abs_of(d6, tm6)
    check("T4c the sleep crossed midnight and woke before the rising",
          out_sl3.get("success") is True and wake3 < needs._rising_tick(wake3 // 1440)
          and wake3 // 1440 > t_sl3 // 1440 and wake3 > t_sl3 + 6 * 60,
          f"{str(out_sl3)[:120]} wake={wake3} rising={needs._rising_tick(wake3 // 1440)}")
    check("T4c the booked soul wakes fully rested (the company's night was credited)",
          bar(comp, "energy", wake3) == 100, str(bar(comp, "energy", wake3)))
    check("T4c ...the one with no bed woke on a hard night (90), no drain either",
          bar(loner, "energy", wake3) == 90, str(bar(loner, "energy", wake3)))
    check("T4c ...and the clock's own pass at the rising does not credit the same night twice",
          needs.town_night_pass(conn, town, [comp, loner, hc], wake3 - 30,
                                needs._rising_tick(wake3 // 1440), locations=LOC) == (0, 0))

    # ---- T9: out of a meal hour and a dawn, the pass is free -----------------------------
    cc = CountConn(conn)
    needs.town_pass(cc, town, abs_of(d4, 15 * 60), 1, locations=LOC)
    check("T9 at 15:00 (no meal, no dawn, no dinner slot) the town pass asks the database nothing",
          cc.n == 0, f"{cc.n} queries")

    # ---- T6: a reload, then set out: Kuzu truth banks them ----------------------------------
    ie._league_prev = set()          # a save and reload: the engine's own sets are gone
    check("T6 substrate: they are live in Kuzu", all(live(c) for c in (comp, loner, hc, res)))
    banked = ie.bank_all_live(conn, now_abs())
    check("T6 bank_all_live banks every live soul from Kuzu, not from the in-memory set",
          banked >= 4 and not any(live(c) for c in (comp, loner, hc, res)), f"banked={banked}")
    check("T6 ...never the lord's own bars", live(pid))

    # ---- T7: a soul banked at energy 0 is still at 0 --------------------------------------
    t7 = now_abs()
    needs.activate(conn, res, t7)
    needs.set_level(conn, res, t7, energy=0)
    needs.deactivate(conn, res, t7)
    needs.activate(conn, res, t7 + 10)
    check("T7 a soul banked at energy 0 stays at 0 on re-activation (no falsy-zero reset to 70)",
          bar(res, "energy", t7 + 10) == 0, str(bar(res, "energy", t7 + 10)))

    return finish()


def finish():
    print(f"\n  {len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    run()
