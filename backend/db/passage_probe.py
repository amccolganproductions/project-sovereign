"""TAKE SHIP offline probe (towns M2/P4, 2026-11-13): the lord's passage from the Docks of one active
port to another, as an ordinary v2 journey row (mode "ship", by_sea True).

Covered on a pristine world copy, through the real functions and endpoints called as functions
(no HTTP, no LLM). The world supplies two active ports on the same waters (SKIP, printed, when it has
fewer); the probe MINTS the rest on its copy - a Docks structure with a Dockmaster at the departure
port, and a companion standing at the quay with a last_trip behind him:

  * REFUSALS, each with a plain reason and nothing moved: not inside a Docks; a Docks that is not
    in an active port (a river or lake town); a port with no dockmaster present; no coin;
    a destination that is no port; boarding twice / while already on a journey;
  * the gate's OPEN answer: the port, the dockmaster, the party, and every other port on the same
    waters with sailing days and the fare for his party (per head per sailing day);
  * EMBARK: the fare moves lord -> dockmaster and the two figures agree to the penny; the row is
    a self-sufficient v2 journey (mode ship, by_sea, itinerary, passage record) with the companion
    aboard; a night embark waits for first light;
  * THE SHIP'S DAY: no noon rest (a sea leg sails its own 480 minutes in 480 wall minutes), no
    break-camp hour at the dawn; the night halt seats the party in the DECK room, never the roadside
    camp; talk on deck is accepted where the column is; amend / edit-route is refused at sea with
    a reason; the ordinary land planner will not take mode "ship";
  * ARRIVAL: the party steps off at the destination (LOCATED_IN), last_trip keeps the company and
    says by_sea, no horse (mounted_here False), and town_arrival lands him at the Docks slot of a
    layout that has one, else the road mouth nearest the water (never a stables yard);
  * SEA RISK for a passenger (passage.roll_sea_risk): a mild storm costs a day; the worse roll
    casts the party ashore at a coastal town of these waters, wounded and alive, the voyage ended
    there (through the real tick); pirates take a third of the coin carried, to the road's own sink;
    never a death;
  * SAVE / LOAD mid-voyage: the row survives a JSON round trip and still sails to arrival.

NO_LLM only.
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

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


def _status_of(fn, *a, **kw):
    """(status_code, detail) of an HTTPException, or (200, result)."""
    from fastapi import HTTPException
    try:
        return 200, fn(*a, **kw)
    except HTTPException as e:
        return e.status_code, e.detail


def _q(conn, q, p=None):
    return ph.rows(conn, q, p)


def _gold(conn, cid):
    from db import purse
    return purse.balance(conn, ("char", cid))


def _set_gold(conn, cid, n):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = $g", {"id": cid, "g": int(n)})


def _place(conn, locations, cid, node):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": node})
    locations[cid] = node


def _abs_now(conn):
    d = _q(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
    return d[0].toordinal() * 1440 + int(d[1] or 0)


def _next_day(conn):
    import datetime
    d = _q(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d + datetime.timedelta(days=1)})


def _mint_docks(conn, settlement_id, tag):
    """A Docks Structure (and its one Room) in `settlement_id`, shaped as the charter's own
    (blob.charter_subcategory, parent_settlement_id); every STRING column written."""
    sid, rid = f"loc_probe_docks_{tag}", f"loc_probe_docks_{tag}_room"
    if _q(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": sid}):
        return sid, rid
    blob = json.dumps({"charter_category": "Function", "charter_subcategory": "Docks",
                       "parent_settlement_id": settlement_id, "local_x": 0.0, "local_y": 0.0,
                       "angle": 0.0})
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: 'Wharf & Docks', type: 'Structure', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 20.0, height: 20.0, z_level: 0, polygon: '[]', blob: $blob, footprint: '', "
        "visual_buildings: '', visual_roads: ''})", {"id": sid, "blob": blob})
    conn.execute(
        "CREATE (r:LocationNode {id: $id, name: 'Quay', type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: '{}', footprint: '', "
        "visual_buildings: '', visual_roads: ''})", {"id": rid})
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                 "CREATE (a)-[:CONTAINS]->(b)", {"a": settlement_id, "b": sid})
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                 "CREATE (a)-[:CONTAINS]->(b)", {"a": sid, "b": rid})
    return sid, rid


def _make_dockmaster(conn, locations, cid, structure_id):
    conn.execute("MATCH (c:Character {id: $id}) SET c.roles = list_concat(c.roles, ['Dockmaster'])",
                 {"id": cid})
    _place(conn, locations, cid, structure_id)


def _pick_ports(conn, sl):
    """(src, dst, days) - two active ports on one sea, the farthest apart (most sailing days) among
    the first few pairs, so a night at sea exists when the world has one."""
    ports = sl.ports(conn)
    by_comp = {}
    for sid, info in sorted(ports.items()):
        by_comp.setdefault(info["component"], []).append(sid)
    best = None
    for comp in sorted(by_comp, key=lambda c: (-len(by_comp[c]), str(c))):
        members = by_comp[comp]
        if len(members) < 2:
            continue
        for a in members[:6]:
            for b in members[:12]:
                if a == b:
                    continue
                itin = sl.itinerary(conn, a, b)
                if itin and (best is None or len(itin["legs"]) > best[2]):
                    best = (a, b, len(itin["legs"]))
        if best:
            break
    return best


def run(conn):
    import tick_engine
    import travel_api as ta
    from db import cogs, journey_runtime as jr, passage, purse, sea_lanes as sl, town_arrival

    locations = ph.wire(conn)
    import player_api
    from db.travel_routing import RouteEngine
    engine = RouteEngine(conn)
    player_api.configure(conn, engine, get_room=locations.get, set_room=locations.__setitem__)
    ta.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    pid = ph.world_ids(conn)[0]

    picked = _pick_ports(conn, sl)
    if not picked:
        print(f"SKIP: world has {len(sl.ports(conn))} active port(s) and no two on the same waters; "
              "supply a coastal world")
        return
    src, dst, days = picked
    print(f"ports: {src} -> {dst} ({days} sailing day(s)); {len(sl.ports(conn))} active ports")
    # The dice are not under test in the main run: no storm and no pirates unless a case forces one.
    real_storm, real_pirate = cogs._storm_prob, cogs.PIRATE_PROB
    cogs._storm_prob = lambda d: 0.0
    cogs.PIRATE_PROB = 0.0

    chars = [r[0] for r in _q(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                                    "AND coalesce(c.is_dead, false) = false "
                                    "RETURN c.id ORDER BY c.id LIMIT 4")]
    comp, master_cid, spare = chars[0], chars[1], chars[2]
    docks_sid, docks_room = _mint_docks(conn, src, "a")
    _make_dockmaster(conn, locations, master_cid, docks_sid)

    def reset(gold=5000, at_room=True, last_trip=True):
        tick_engine._save_journeys([])
        ta._save_pending(None)
        _set_gold(conn, pid, gold)
        _place(conn, locations, pid, docks_room if at_room else src)
        _place(conn, locations, comp, docks_room)
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps(
            {"trip_id": "t0", "from": "x", "to": src, "mode": "horse", "by_sea": False,
             "companions": [comp] if last_trip else [], "knights": [], "guards": []})})

    ph.set_clock(conn, 9 * 60)

    # ---- the refusals ------------------------------------------------------------------------
    reset(at_room=False)
    o = passage.options(conn, pid)
    check("R1 outside the Docks: refused, plain reason, no destinations",
          not o["ok"] and o["reason"] == "not_in_docks" and o["message"] and not o["destinations"], str(o))
    code, det = _status_of(ta.passage_embark, ta.EmbarkBody(dest_id=dst))
    g_before = _gold(conn, pid)
    check("R1 ...and the embark door is a 409 and no coin moves",
          code == 409 and det.get("reason") == "not_in_docks" and _gold(conn, pid) == g_before,
          f"{code} {det}")

    # A Docks in a town that is no active port (a river or lake dock).
    non_port = next((r[0] for r in _q(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                                            "RETURN s.id ORDER BY s.id")
                     if r[0] not in sl.ports(conn)), None)
    if non_port:
        np_sid, np_room = _mint_docks(conn, non_port, "river")
        _make_dockmaster(conn, locations, spare, np_sid)
        _place(conn, locations, pid, np_room)
        o = passage.options(conn, pid)
        check("R2 a Docks that is no seaport: refused with the reason, not a silent list",
              not o["ok"] and o["reason"] == "not_a_port" and "port" in (o["message"] or "").lower(), str(o))
        r = passage.embark(conn, pid, dst)
        check("R2 ...embark refused, nothing sailed", not r["ok"] and r["reason"] == "not_a_port"
              and tick_engine._load_journeys() == [], str(r))
    else:
        print("NOTE: every settlement of this world is a port; the not-a-port case did not run")

    # A real port whose Docks has no dockmaster standing in it.
    others = [s for s in sorted(sl.ports(conn)) if s not in (src,)]
    empty_port = others[0]
    e_sid, e_room = _mint_docks(conn, empty_port, "empty")
    _place(conn, locations, pid, e_room)
    o = passage.options(conn, pid)
    check("R3 no dockmaster present: refused", not o["ok"] and o["reason"] == "no_dockmaster", str(o))

    reset(gold=0)
    o = passage.options(conn, pid)
    check("R4 no coin: the panel still lists the voyages, each marked unaffordable",
          o["ok"] and o["destinations"] and not any(d["can_afford"] for d in o["destinations"]), str(o)[:300])
    g_master = _gold(conn, master_cid)
    r = passage.embark(conn, pid, dst)
    check("R4 ...and the embark is refused, nothing moved, nothing sailed",
          not r["ok"] and r["reason"] == "no_coin" and _gold(conn, master_cid) == g_master
          and tick_engine._load_journeys() == [], str(r))

    reset()
    r = passage.embark(conn, pid, "no_such_place")
    check("R5 a destination that is no port: refused", not r["ok"] and r["reason"] == "dest_not_a_port", str(r))
    if non_port:
        r = passage.embark(conn, pid, non_port)
        check("R5 ...nor is a town that is not a port any more (not an active port)",
              not r["ok"] and r["reason"] == "dest_not_a_port", str(r))
    r = passage.embark(conn, pid, src)
    check("R5 ...nor the port he stands in", not r["ok"] and r["reason"] == "no_destination", str(r))

    # ---- the open gate -----------------------------------------------------------------------
    reset()
    o = passage.options(conn, pid)
    row_d = next((d for d in o["destinations"] if d["id"] == dst), None)
    check("O1 inside the Docks of an active port with the dockmaster: open", o["ok"], str(o)[:300])
    check("O1 ...the dockmaster is named, the party is him and his companion",
          o["master"] and o["master"]["id"] == master_cid and o["party"]["size"] == 2
          and o["party"]["companions"] == [comp], str(o["party"]))
    check("O1 ...every other port of these waters is listed, never the port itself",
          row_d is not None and all(d["id"] != src for d in o["destinations"])
          and all(sl.same_waters(conn, src, d["id"]) for d in o["destinations"]),
          str([d["id"] for d in o["destinations"]]))
    check("O1 ...the fare is per head per sailing day",
          row_d["fare"] == passage.FARE_PER_HEAD_DAY * row_d["days"] * 2 and row_d["days"] == days,
          str(row_d))

    # ---- embark: the fare, the row ------------------------------------------------------------
    lord0, master0 = _gold(conn, pid), _gold(conn, master_cid)
    res = passage.embark(conn, pid, dst)
    check("E1 embark succeeds", res.get("ok"), str(res))
    fare = res.get("fare", 0)
    check("E1 coin is conserved: the lord's loss is the dockmaster's gain, to the penny",
          fare == row_d["fare"] and lord0 - _gold(conn, pid) == fare
          and _gold(conn, master_cid) - master0 == fare, f"{fare} {lord0}->{_gold(conn, pid)} "
                                                       f"{master0}->{_gold(conn, master_cid)}")
    j = ta._player_journey()
    check("E2 the voyage is an ordinary v2 party journey, mode ship, by_sea",
          j and j.get("v") == 2 and j.get("kind") == "party" and j.get("mode") == "ship"
          and j.get("by_sea") is True and j.get("is_player") and j["from"] == src and j["to"] == dst,
          str({k: (j or {}).get(k) for k in ("v", "kind", "mode", "by_sea", "from", "to")}))
    check("E2 ...with the companion aboard, a sea itinerary and a self-sufficient passage record",
          comp in j["party"]["companions"] and j["itinerary"] and j["itinerary"][-1]["stop"]["type"] == "arrive"
          and all(l.get("road") == "sea" for l in j["itinerary"]) and len(j["path"]) >= 2
          and j["passage"]["fare"] == fare and j["passage"]["master"] == master_cid
          and j["provisions"] >= len(jr.party_cids(j)), str(j.get("passage")))
    check("E2 ...daytime embark sails at once", j["delay_min"] == 0, str(j["delay_min"]))

    g1, m1 = _gold(conn, pid), _gold(conn, master_cid)
    r2 = passage.embark(conn, pid, dst)
    code, det = _status_of(ta.passage_embark, ta.EmbarkBody(dest_id=dst))
    check("E3 boarding twice is refused (409 on the door), and no second fare moves",
          not r2["ok"] and r2["reason"] == "on_the_road" and code == 409
          and _gold(conn, pid) == g1 and _gold(conn, master_cid) == m1, f"{r2} {code} {det}")
    code, det = _status_of(ta.plan_confirm, ta.PlanBody(target_id=dst, mode="ship"))
    check("E3 ...and the land planner will not plan over a voyage", code != 200, f"{code} {det}")
    pc, pplan = _status_of(ta._build_plan, ta.PlanBody(target_id=dst, mode="ship"))
    check("E3 ...nor is 'ship' a mode the land planner takes (it falls back to horse)",
          pc != 200 or pplan.get("mode") == "horse", str(pc))

    # ---- the ship's day -----------------------------------------------------------------------
    sd = json.loads(json.dumps(j))      # SAVE / LOAD: the row is the whole voyage
    check("S1 the row survives a save (JSON round trip) whole",
          sd == j and sd["itinerary"][0]["m1"] > 0)

    jj = tick_engine._load_journeys()[0]
    events = []
    leg0 = jj["itinerary"][0]
    # 07:00 sails: the first sailing day must take its own minutes in wall minutes - no noon hour.
    clock_end = (7 * 60 + int(leg0["m1"] - leg0["m0"])) % 1440
    st = jr.advance_party(jj, int(leg0["m1"] - leg0["m0"]), events, clock_end, conn=conn)
    if days >= 2:
        check("S2 a sailing day is sailed in its own minutes: no noon rest, halted at dusk",
              st == "stopped" and abs(jj["minutes_done"] - leg0["m1"]) < 0.6
              and jj.get("noon_rest_leg") is None and not any("horses" in e for e in events),
              f"{st} done={jj['minutes_done']} of {leg0['m1']} noon={jj.get('noon_rest_leg')} {events}")
        check("S2 ...and the halt reads as a ship's, not a camp's",
              any("ship" in e for e in events) and not any("beside the road" in e for e in events), str(events))
        tick_engine.register_journey(jj)
        ph.set_clock(conn, 21 * 60)
        stop = ta.travel_stop()
        check("S3 the night at sea seats the party on the DECK, not the roadside camp",
              stop["room_id"] == ta.DECK_ROOM_ID and stop["building_id"] == ta.DECK_STRUCT_ID
              and locations.get(pid) == ta.DECK_ROOM_ID and locations.get(comp) == ta.DECK_ROOM_ID
              and not stop["inn"], str(stop)[:300])
        check("S3 ...the deck is a real Room of a real Structure, made once",
              _q(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode {id: $r}) "
                       "WHERE r.type = 'Room' RETURN r.id",
                 {"s": ta.DECK_STRUCT_ID, "r": ta.DECK_ROOM_ID})
              and not _q(conn, "MATCH (l:LocationNode {id: 'loc_travel_camp'}) RETURN l.id"),
              "deck missing, or a camp was made")
        code, det = _status_of(ta.plan_amend_preview, ta.AmendBody(target_id=src))
        check("S4 edit route is refused at sea with a reason",
              code == 409 and det.get("reason") == "at_sea", f"{code} {det}")
        code, det = _status_of(ta.plan_amend_current)
        check("S4 ...also the 'current road' view", code == 409 and det.get("reason") == "at_sea", f"{code} {det}")
        cont = ta.travel_continue(ta.ContinueBody())
        # slept to 06:00 from 21:00: 9 h, and NO break-camp hour on top.
        check("S5 dawn at sea: the sails go up at the wake, no tents to strike",
              abs(cont["sleep_minutes"] - 9 * 60) < 0.6, str(cont["sleep_minutes"]))
        check("S5 ...the night's journal line says sea",
              any("night at sea" in (r[0] or "") for r in _q(
                  conn, "MATCH (m:MemoryNode) WHERE m.subjective_summary = 'A night at sea.' "
                        "RETURN m.subjective_summary")), "no 'A night at sea.' memory")
        jj = ta._player_journey()
        check("S5 ...the party is back 'on the road' (the live map), the stash returned",
              locations.get(pid) == jj["from"] and not jj.get("stash_rooms"), str(locations.get(pid)))
    else:
        print("NOTE: the only port pair of this world is a one-day sail; the night-at-sea cases "
              "were driven on a forced halt below")
        tick_engine.register_journey(jj)

    # Talk on deck: accepted where the column is.
    jj = ta._player_journey()
    jj["state"] = "riding"
    jj["delay_min"] = 0
    tick_engine.register_journey(jj)
    col = ta.travel_column(ta.ColumnBody(on=True))
    check("T1 talk on deck: the column door seats the party in the DECK room",
          col["ok"] and col["room_id"] == ta.DECK_ROOM_ID and col["at_sea"]
          and locations.get(pid) == ta.DECK_ROOM_ID, str(col)[:300])
    check("T1 ...and the ride-and-talk gate accepts the deck as the column", ta.is_riding_and_talking())
    ta.travel_column(ta.ColumnBody(on=False))
    check("T1 ...dismounting sends them back to the voyage", not ta.is_riding_and_talking()
          and locations.get(pid) != ta.DECK_ROOM_ID)

    if days < 2:
        # A one-day crossing never halts: force a night to prove the deck seating anyway.
        jj = ta._player_journey()
        jj["state"] = "at_stop"
        jj["itinerary"][0]["stop"] = {"type": "camp", "name": "At sea", "x": 0.0, "y": 0.0, "detour_min": 0}
        tick_engine.register_journey(jj)
        stop = ta.travel_stop()
        check("S3 (forced halt) the night at sea seats the party on the DECK",
              stop["room_id"] == ta.DECK_ROOM_ID and locations.get(pid) == ta.DECK_ROOM_ID, str(stop)[:200])
        code, det = _status_of(ta.plan_amend_preview, ta.AmendBody(target_id=src))
        check("S4 (forced halt) edit route is refused at sea",
              code == 409 and det.get("reason") == "at_sea", f"{code} {det}")
        jj = ta._player_journey()
        jj["state"] = "riding"
        jj["itinerary"][0]["stop"] = {"type": "arrive"}
        ta._unstash_party(jj)
        tick_engine.register_journey(jj)

    # ---- the rest of the voyage, then the landing ---------------------------------------------
    jj = ta._player_journey()
    jj["state"] = "riding"
    jj["delay_min"] = 0
    events = []
    guard = 0
    status = "riding"
    while status not in ("arrived",) and guard < 50:
        guard += 1
        status = jr.advance_party(jj, 120, events, (13 * 60 + guard * 120) % 1440, conn=conn)
        if status == "stopped":
            jj["state"] = "riding"
            jj["leg_index"] = int(jj["leg_index"]) + 1
            jj["delay_min"] = 0
    check("L1 the voyage sails to arrival", status == "arrived", f"{status} after {guard} strides")
    tick_engine._save_journeys([])          # what the tick does on arrival
    jr.arrive_party(conn, jj, locations.__setitem__, events)
    tick_engine._player_arrival(jj, events)
    loc = _q(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
             {"id": pid})
    check("L2 he steps ashore at the destination (LOCATED_IN), as does the companion",
          loc and loc[0][0] == dst and _q(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                                                "(l:LocationNode {id: $l}) RETURN c.id", {"id": comp, "l": dst}),
          str(loc))
    lt = ta._last_trip()
    check("L3 last_trip keeps the company and says by sea (knights/guards kept)",
          lt and lt["mode"] == "ship" and lt.get("by_sea") is True and comp in lt["companions"]
          and "knights" in lt and "guards" in lt and lt["to"] == dst, str(lt))
    check("L3 ...no horse: mounted_here is False for a ship, even in his own seat town",
          town_arrival.mounted_here(conn, dst) is False
          and town_arrival.mounted_here(conn, dst, seat_id=dst) is False)
    esc = ta._return_escort(pid, dst)
    check("L3 ...and he can ride on from the far port with the party he sailed with (no not_at_seat)",
          esc is not None and comp in [r[0] for r in esc["companions"]], str(esc))
    appr = town_arrival.last_trip_approach(conn, dst)
    check("L4 the arrival approach is the water side, marked by sea",
          appr is not None and getattr(appr, "by_sea", False), str(appr))
    size = 1500.0
    roads = [{"x1": 750, "z1": 1480, "x2": 750, "z2": 750, "type": "kings_road"}]
    docks_layout = {"size": size, "roads": roads, "buildings": [
        {"name": "Stables", "x": 780, "z": 1380}, {"name": "Docks", "x": 750, "z": 120, "w": 20, "l": 30}]}
    a = town_arrival.arrival_point(docks_layout, appr)
    check("L4 a town with a Docks slot: he lands on its quay, not at the gate, not in the stables yard",
          a["at"] == "docks" and abs(a["z"] - 120) < 40 and abs(a["x"] - 750) < 40, str(a))
    nodocks = {"size": size, "roads": roads + [{"x1": 750, "z1": 20, "x2": 750, "z2": 700, "type": "track"}],
               "buildings": [{"name": "Stables", "x": 780, "z": 1380}]}
    a2 = town_arrival.arrival_point(nodocks, town_arrival.SeaApproach((0.0, -1.0)))
    check("L4 no Docks slot: the road mouth nearest the water (north here), never the stables yard",
          a2["at"] == "gate" and a2["z"] < 200, str(a2))
    a3 = town_arrival.arrival_point(nodocks, (0.0, 1.0))
    check("L4 (control) the same town by land still lands at the stables", a3["at"] == "stables", str(a3))

    # ---- a night embark waits for first light --------------------------------------------------
    reset()
    ph.set_clock(conn, 23 * 60)
    res = passage.embark(conn, pid, dst, now_min=23 * 60)
    j = ta._player_journey()
    check("N1 embarking at night: the ship waits at the quay for first light",
          res["ok"] and abs(j["delay_min"] - 7 * 60) < 0.6, f"{res.get('ok')} {(j or {}).get('delay_min')}")
    ph.set_clock(conn, 9 * 60)

    # ---- sea risk -----------------------------------------------------------------------------
    cogs._storm_prob, cogs.PIRATE_PROB = real_storm, real_pirate
    reset()
    passage.embark(conn, pid, dst)
    j = ta._player_journey()
    day = 700000
    d0 = j["delay_min"]
    ev = []
    j["force_storm"] = True
    # force_storm alone still rolls the 25% pax_storm_worse hash (world-dependent via trip_id);
    # pin STORM_ASHORE_SHARE to 0 for K1's mild-storm case, as F7 does below.
    _real_share = passage.STORM_ASHORE_SHARE
    passage.STORM_ASHORE_SHARE = 0.0
    try:
        risk = passage.roll_sea_risk(conn, j, day, ev)
    finally:
        passage.STORM_ASHORE_SHARE = _real_share
    check("K1 a mild storm costs a day and nothing else",
          risk == "delayed" and j["delay_min"] - d0 == passage.STORM_DELAY_MIN and j["to"] == dst
          and not j["party"]["wounded"], f"{risk} {j['delay_min']}")
    j["force_storm"] = False
    j["force_ashore"] = True
    j["force_storm"] = True
    risk = passage.roll_sea_risk(conn, j, day, ev)
    shore = j["to"]
    check("K2 the worse storm casts the party ashore at a coastal town of these waters, all hurt",
          risk == "ashore" and j.get("cast_ashore") and shore in sl.potential_ports(conn)
          and sl.same_waters(conn, src, shore) and pid in j["party"]["wounded"]
          and comp in j["party"]["wounded"], f"{risk} {shore} {j['party']['wounded']}")
    tick_engine.register_journey(j)
    conn.execute("MATCH (c:Character {id: $id}) SET c.health = 100", {"id": pid})
    # through the REAL tick: the stride after a forced wreck arrives the journey at the shore
    j = ta._player_journey()
    j["to"] = dst
    j.pop("cast_ashore", None)
    j["party"]["wounded"] = []
    j["force_storm"] = True
    j["force_ashore"] = True
    j["sea_risk_day"] = None
    j["delay_min"] = 0          # (K1's lost day is not under test here: the roll comes where she SAILS)
    j["sails_abs"] = _abs_now(conn) - 3 * 1440      # F13: she cast off three days ago
    tick_engine.register_journey(j)
    ev = []
    tick_engine._advance_journeys(30, ev)
    health = _q(conn, "MATCH (c:Character {id: $id}) RETURN c.health", {"id": pid})[0][0]
    loc = _q(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
             {"id": pid})
    check("K3 (the real tick) the wreck ends the voyage on the shore it cast him on; the lord is hurt, alive",
          tick_engine._load_journeys() == [] and loc and loc[0][0] in sl.potential_ports(conn)
          and sl.same_waters(conn, src, loc[0][0])
          and 15 <= health < 100 and any("storm" in e for e in ev),
          f"loc={loc} health={health} ev={ev}")
    check("K3 ...the last trip is a ship's, to the shore", ta._last_trip()["mode"] == "ship"
          and ta._last_trip()["to"] == loc[0][0], str(ta._last_trip()))
    check("F13 ...and says he was WRECKED: cast_ashore rides on last_trip (the row is gone the same tick)",
          ta._last_trip().get("cast_ashore") is True and ta._last_trip().get("wrecked_bound_for") == dst,
          str(ta._last_trip()))
    mems = [r[0] for r in _q(conn, "MATCH (m:MemoryNode) WHERE m.subjective_summary CONTAINS 'Wrecked in a storm' "
                                   "RETURN m.subjective_summary")]
    check("F13 ...the arrival memory says wrecked, and the time ACTUALLY spent at sea (3 days, not the plan)",
          mems and "3.0 days at sea" in mems[-1] and "Came ashore" not in mems[-1], str(mems))

    reset(gold=3000)
    passage.embark(conn, pid, dst)
    j = ta._player_journey()
    j["force_pirates"] = True
    carried = _gold(conn, pid)
    m_before = _gold(conn, master_cid)
    ev = []
    risk = passage.roll_sea_risk(conn, j, day + 1, ev)
    take = carried - _gold(conn, pid)
    check("K4 pirates take a third of the coin carried, to the road's own sink (no soul gains it)",
          risk == "pirated" and take == carried // 3 and _gold(conn, master_cid) == m_before
          and j["pirated_take"] == take and any("Pirates" in e for e in ev), f"{risk} {take} {carried}")
    j2 = ta._player_journey()
    check("K4 ...and no death: the whole party still lives", all(
        _q(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": c})[0][0] is False
        for c in jr.party_cids(j2)))
    cogs._storm_prob, cogs.PIRATE_PROB = (lambda d: 0.0), 0.0
    j["force_pirates"] = False
    check("K5 calm seas and no cove: nothing happens", passage.roll_sea_risk(conn, j, day + 2, []) in (None,))

    # ---- FIX ROUND (towns-m2m6, FIXES_A) --------------------------------------------------------
    cogs._storm_prob, cogs.PIRATE_PROB = (lambda d: 0.0), 0.0
    real_roll, real_share = passage.roll_sea_risk, passage.STORM_ASHORE_SHARE
    rolls = []

    def counting(c_, j_, day_, ev_=None):
        rolls.append(day_)
        return real_roll(c_, j_, day_, ev_)

    passage.roll_sea_risk = counting
    try:
        # F7: no roll tied up at the quay before first sailing (night embark), none while halted.
        reset()
        ph.set_clock(conn, 23 * 60)
        passage.embark(conn, pid, dst, now_min=23 * 60)
        jn = ta._player_journey()
        ev = []
        jr.advance_party(jn, 60, ev, 0, conn=conn)
        jr.advance_party(jn, 359, ev, 359, conn=conn)
        check("F7 a night embark rolls nothing while she lies at the quay (delay pending, minutes_done 0)",
              rolls == [] and jn.get("sea_risk_day") is None and jn["minutes_done"] == 0, f"{rolls} {jn.get('delay_min')}")
        jr.advance_party(jn, 30, ev, 6 * 60 + 30, conn=conn)
        check("F7 ...the first sailing minute rolls once", len(rolls) == 1 and jn["minutes_done"] > 0, str(rolls))
        jr.advance_party(jn, 30, ev, 7 * 60, conn=conn)
        check("F7 ...and only once that calendar day", len(rolls) == 1, str(rolls))
        jn["state"] = "at_stop"
        st = jr.advance_party(jn, 120, ev, 9 * 60, conn=conn)
        _next_day(conn)
        check("F7 ...none while halted for the night", st == "stopped" and len(rolls) == 1, f"{st} {rolls}")

        # F7: the CONTINUE path: its delay (the night to the wake) is eaten first, THEN the new day rolls
        # - a storm's lost day lands after it and is not overwritten.
        passage.STORM_ASHORE_SHARE = 0.0
        jn["state"] = "riding"
        jn["delay_min"] = 540.0                 # what /continue sets: until_wake
        jn["force_storm"] = True
        ev = []
        before = len(rolls)
        jr.advance_party(jn, 600, ev, 6 * 60, conn=conn)
        news = passage.sea_news(ev)
        check("F7 the morning after a halt rolls (continue path); the storm's lost day lands AFTER the "
              "night's delay and is kept", len(rolls) == before + 1 and news and news[0]["kind"] == "storm"
              and 1300 < jn["delay_min"] <= 1440, f"{rolls} {news} {jn['delay_min']}")
        check("F7 ...the sea news carries an explicit kind (a SeaLine is still a plain string)",
              all(isinstance(e, str) for e in ev) and news[0]["text"] in ev, str(news))
        # F7: the talk-on-deck advance is the same advance_party call: a fresh day, a fresh roll.
        jn["delay_min"] = 0
        jn.pop("force_storm", None)
        _next_day(conn)
        before = len(rolls)
        jr.advance_party(jn, ta.RIDE_TALK_MINUTES, [], 10 * 60, conn=conn)
        check("F7 talk on deck advances the ship and rolls the day (every advance path, one door)",
              len(rolls) == before + 1, str(rolls))
        # F7: a forced ashore ends the voyage from inside the advance.
        jn["sea_risk_day"] = None
        jn["force_storm"] = jn["force_ashore"] = True
        st = jr.advance_party(jn, 30, [], 11 * 60, conn=conn)
        check("F7 a wreck from inside the advance is 'arrived' at the shore it cast her on",
              st == "arrived" and jn.get("cast_ashore") and jn.get("wrecked_bound_for") == dst,
              f"{st} {jn.get('to')}")
    finally:
        passage.roll_sea_risk, passage.STORM_ASHORE_SHARE = real_roll, real_share

    # F15: a ship is never halted by a road crossing (and a road party never by a ship).
    from db import noble_travel
    trade_path = [[10.0, 10.0], [20.0, 10.0]]

    def _row(**kw):
        r = {"v": 2, "char_id": pid, "is_player": True, "state": "riding", "path": trade_path,
             "minutes_total": 100, "minutes_done": 50, "trip_id": "tp", "party": {"leader": pid},
             "to": dst, "from": src, "leg_index": 0}
        r.update(kw)
        return r

    visitor = {"v": 2, "char_id": comp, "kind": "npc_visit", "state": "riding", "path": trade_path,
               "minutes_total": 100, "minutes_done": 50, "trip_id": "nv", "party": {"leader": comp},
               "to": src, "from": dst}
    land = _row(by_sea=False, mode="horse")
    noble_travel.check_crossing([land, dict(visitor)], [], conn=conn)
    check("F15 (control) a road party that meets a noble train on the road IS halted",
          land.get("pending_event") and land["pending_event"]["etype"] == "crossing", str(land.get("pending_event")))
    ship = _row(by_sea=True, mode="ship")
    noble_travel.check_crossing([ship, dict(visitor)], [], conn=conn)
    check("F15 a ship on the same coordinates is never halted by 'hooves on the road ahead'",
          not ship.get("pending_event"), str(ship.get("pending_event")))
    land2 = _row(by_sea=False, mode="horse")
    noble_travel.check_crossing([land2, dict(visitor, by_sea=True, mode="ship")], [], conn=conn)
    check("F15 ...nor a road party by a ship", not land2.get("pending_event"))

    # F16: the party that boards = those with him NOW: a companion who walked into the port after him
    # (asked to follow; no last_trip behind her) boards too; one far off or already afloat does not.
    from db import idle_engine, key_deeds
    reset(last_trip=False)
    o = passage.options(conn, pid)
    check("F16 (control) no last trip and nobody following: he sails alone", o["ok"] and o["party"]["size"] == 1,
          str(o["party"]))
    idle_engine._notes[comp] = {"follow": {"is_player": True, "t_cid": pid}}
    try:
        o = passage.options(conn, pid)
        check("F16 a soul following him who stands in the port boards (no last_trip needed)",
              o["party"]["companions"] == [comp] and o["party"]["size"] == 2, str(o["party"]))
        locations[comp] = next(iter(r[0] for r in _q(
            conn, "MATCH (l:LocationNode) WHERE l.type = 'Settlement' AND l.id <> $s RETURN l.id ORDER BY l.id",
            {"s": src})), src)
        o = passage.options(conn, pid)
        check("F16 ...one who follows but stands in another town does not", o["party"]["companions"] == [],
              str(o["party"]))
        _place(conn, locations, comp, docks_room)
        # F17: a company member who stands with him but does not sail hands back any inn key she carries.
        gave = []
        real_rlb = key_deeds.return_left_behind
        key_deeds.return_left_behind = lambda c_, cids, **kw: gave.append(list(cids)) or []
        try:
            res = passage.embark(conn, pid, dst, ride_with=[])
        finally:
            key_deeds.return_left_behind = real_rlb
        check("F17 a soul left on the quay (ride_with) hands her inn keys back, as a land set-out's left-behind do",
              res.get("ok") and [comp] in gave and comp not in ta._player_journey()["party"]["companions"],
              f"{res.get('ok')} {gave}")
    finally:
        idle_engine._notes.pop(comp, None)

    # F11: the guaranteed Docks is appended LAST, so no other building's charter index shifts.
    from db.settlement_charter import SettlementCharter
    import random as _rnd
    moved = []
    docks_last = 0
    for seed in range(60):
        for kind in ("Town", "City"):
            mk = lambda: SettlementCharter(kind, has_river=bool(seed % 2), has_sea=True,
                                           rng=_rnd.Random(seed * 7919 + (kind == "City")))
            base = mk().generate_buildings(guarantee_docks=False)
            full = mk().generate_buildings()
            added = [i for i, b in enumerate(full) if i >= len(base) or b != base[i]]
            if len(full) == len(base):
                continue                                    # the pool drew a Docks: nothing was added
            docks_last += 1
            if added != [len(base)] or full[-1]["subcategory"] != "Docks" or full[:len(base)] != base:
                moved.append((kind, seed, added))
    check("F11 where the guarantee adds a Docks it is the LAST building, after tailor/draper/mercer; every "
          "other building keeps its index", docks_last > 0 and not moved, f"{docks_last} {moved[:3]}")
    syn = SettlementCharter("Town", has_sea=True, rng=_rnd.Random(3)).generate_buildings(guarantee_docks=False)
    syn = [b for b in syn if b["subcategory"] != "Docks"]
    syn.append({"name": "Synagogue", "category": "Function", "subcategory": "Chapel"})
    n_before = len(syn)
    SettlementCharter("Town", has_sea=True).ensure_docks(syn)
    check("F11 ...and after the synagogue the raise adds (generate_on_demand), so its index does not shift",
          len(syn) == n_before + 1 and syn[-1]["subcategory"] == "Docks" and syn[-2]["name"] == "Synagogue")
    check("F11 ...a village or an inland town gets no guaranteed Docks, and a second call adds none",
          SettlementCharter("Village", has_sea=True).ensure_docks([]) == []
          and SettlementCharter("Town", has_sea=False).ensure_docks([]) == []
          and len(SettlementCharter("Town", has_sea=True).ensure_docks(syn)) == len(syn))

    # F11: the Docks LOT. An old cached coastal layout gets a lot named "Docks" (idempotent); a new one
    # is drawn with one (the voronoi ensure).
    import numpy as np
    from db import generate_on_demand as god
    size = 400
    hm = np.full((size, size), 5.0, dtype=np.float32)
    hm[:, :60] = 0.0                                        # the sea along the west edge
    real_dir = god.ASSETS_TIER3_DIR
    tmp_dir = tempfile.mkdtemp(prefix="docks_lot_")
    god.ASSETS_TIER3_DIR = tmp_dir
    try:
        hm.tofile(os.path.join(tmp_dir, "town_x_heightmap.bin"))
        houses = [{"x": 300.0 - 40 * i, "z": 200.0, "name": "Small House", "district": "Residential",
                   "w": 14.0, "l": 24.0, "angle": 0.0, "shape": "rect", "structure_id": ""} for i in range(6)]
        lay = {"name": "Town_x", "size": size, "has_coast": True, "buildings": [dict(h) for h in houses]}
        changed = god.ensure_docks_slot("town_x", lay)
        docks = [i for i, s in enumerate(lay["buildings"]) if s["name"] == "Docks"]
        check("F11 an old coastal layout gets a Docks lot: the free lot NEAREST THE WATER is renamed",
              changed and docks == [5], f"{changed} {docks}")
        check("F11 ...idempotent", god.ensure_docks_slot("town_x", lay) is False
              and sum(1 for s in lay["buildings"] if s["name"] == "Docks") == 1)
        raised = {"name": "Town_x", "size": size, "has_coast": True,
                  "buildings": [dict(h, structure_id=f"loc_{i}") for i, h in enumerate(houses)]}
        changed = god.ensure_docks_slot("town_x", raised)
        n_old = len(houses)
        check("F11 a built port (every lot raised): a NEW lot is appended on the shore, no lot moves or "
              "renames", changed and len(raised["buildings"]) == n_old + 1
              and raised["buildings"][-1]["name"] == "Docks" and not raised["buildings"][-1]["structure_id"]
              and all(raised["buildings"][i]["name"] == "Small House" for i in range(n_old)),
              str(raised["buildings"][-1:]))
        check("F11 ...an inland town, a village and a river-only layout are left alone",
              not god.ensure_docks_slot("town_x", {"name": "Town_x", "size": size, "has_coast": False,
                                                    "buildings": [dict(houses[0])]})
              and not god.ensure_docks_slot("town_x", {"name": "Village_x", "size": size, "has_coast": True,
                                                       "buildings": [dict(houses[0])]}))
    finally:
        god.ASSETS_TIER3_DIR = real_dir
        shutil.rmtree(tmp_dir, ignore_errors=True)

    # F18 / F9 / F10: the deck is treated as the column is.
    import player_api as _pa
    real_get = _pa._get_room
    _pa._get_room = lambda cid: ta.DECK_ROOM_ID if cid == pid else None
    try:
        chain, _ = _pa._player_chain(pid)
        check("F18 the chain filter treats the deck room like the column room (no map node to read)",
              not any(n.get("id") == ta.DECK_ROOM_ID for n in (chain or [])), str([n.get("id") for n in chain or []]))
    finally:
        _pa._get_room = real_get
    from db import heir_travel
    check("F10 the camp, the column and the deck are all non-places for an heir's start node",
          all(heir_travel._non_structure_start_node(conn, x) is None for x in
              (ta.DECK_ROOM_ID, ta.DECK_STRUCT_ID, "loc_travel_column", "loc_travel_camp_room")))
    ship_j = {"from": src, "to": dst, "by_sea": True, "mode": "ship", "itinerary": [], "minutes_done": 10,
              "minutes_total": 100, "stop": None}
    check("F10 a successor aboard is brought ashore at the NEARER port of the voyage",
          heir_travel._journey_place(conn, dict(ship_j)) == src
          and heir_travel._journey_place(conn, dict(ship_j, minutes_done=90)) == dst)

    cogs._storm_prob, cogs.PIRATE_PROB = real_storm, real_pirate


def main():
    work = tempfile.mkdtemp(prefix="passage_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "passage_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
