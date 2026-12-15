"""Lodging probe (Living Inn epic, phase G): rooms booked from the trip planner,
the ledger, the door law and the bed refusal.

db/lodging.py (the ledger, the prices, the stays), the planner's lodging token
(travel_model.parse_stop_choice), the planner payload (travel_api: per-night
lodging views, the trip cost), booking on ARRIVAL (journey_runtime.advance_party),
the separately priced supper (travel_api.travel_continue), the change-of-lodging
refund rule, POST /api/venue/room, the door law (door_locks) and the bed refusal
(lodging.sleep_refusal, wired into main.post_end_scene).

L1  pure: stop tokens parse and echo; split() degrades best -> lord_private ->
    loft; lease_end runs to the next noon at least three hours away
L2  prices: a lodging's price by grade (alehouse vs coaching inn), by county; a
    party's quote per option; a settlement halt with no inn built is QUOTED from
    metadata
L3  the ledger: book, overlap refused, the renter's own re-book idempotent, the
    loft a commons, leases lapse, release_expired, held_rooms / renter_of,
    keyed by room NAME (survives an interior reset)
L4  the planner: PlanBody.stops carries "inn:<id>#<lodging>"; the lodging lands
    on the stop, rides the plan token, echoes in the preview, survives
    plan_amend_current; a journey with NO inn halts is as it was
L5  a preview NEVER materialises; confirm DOES, under the generation lock
L6  booking on arrival (advance_party): idempotent per night, pays the till,
    falls back loft -> taproom floor on a short purse
L7  supper is a separate priced meal paid to the till; beds are not charged twice;
    the lord sleeps in a bed
L8  changing the lodging: dearer pays the difference, cheaper is refunded it,
    a purse that cannot meet it leaves the night as it was
L9  POST /api/venue/room: inside only, held refused, purse short refused, books
L10 the door law: renter inside -> barred to others at night; renter out ->
    not barred; renter himself passes; an unrented chamber and every other
    owner's chamber read exactly as before
L11 the bed refusal and the /api/room payload flags: an unrented guest chamber
    or loft refuses (and the server wires it before the try), rented allows,
    castle / camp / keeper's chamber untouched

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lodging_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def status_of(fn, *a, **kw):
    from fastapi import HTTPException
    try:
        return 200, fn(*a, **kw)
    except HTTPException as e:
        return e.status_code, e.detail


# ---------------------------------------------------------------------------
# L1 — pure
# ---------------------------------------------------------------------------

def run_pure():
    from db import lodging as L
    from db import travel_model as tm

    check("L1 a plain halt id parses to itself and no lodging",
          tm.parse_stop_choice("inn:abc") == ("inn:abc", None)
          and tm.parse_stop_choice("camp") == ("camp", None)
          and tm.parse_stop_choice(None) == (None, None) and tm.parse_stop_choice("") == (None, None))
    check("L1 a composite token carries the lodging; an unknown lodging is dropped",
          tm.parse_stop_choice("inn:abc#all_private") == ("inn:abc", "all_private")
          and tm.parse_stop_choice("node:x#best") == ("node:x", "best")
          and tm.parse_stop_choice("inn:abc#palace") == ("inn:abc", None))
    check("L1 '#lodging' alone keeps the auto halt and sets only the lodging",
          tm.parse_stop_choice("#loft") == (None, "loft"))
    check("L1 stop_token echoes an inn or settlement night's lodging and nothing else",
          tm.stop_token("inn:a", {"type": "inn", "lodging": "best"}) == "inn:a#best"
          and tm.stop_token("node:s", {"type": "settlement", "lodging": "loft"}) == "node:s#loft"
          and tm.stop_token("camp", {"type": "camp"}) == "camp"
          and tm.stop_token("inn:a", {"type": "inn"}) == "inn:a"
          and tm.stop_token(None, {"type": "inn", "lodging": "loft"}) is None)
    check("L1 the planner's lodging keys are the ledger's",
          tuple(tm.LODGING_KEYS) == tuple(L.LODGINGS) and tm.DEFAULT_LODGING == L.DEFAULT_LODGING
          == "lord_private")

    sp = L.split("best", 6, 3, True)
    check("L1 best: the lord in the best chamber, five in the loft",
          (sp["applied"], sp["best"], sp["rooms"], sp["loft"]) == ("best", 1, 0, 5), str(sp))
    sp = L.split("best", 6, 3, False)
    check("L1 no best room: best degrades to a chamber for the lord",
          (sp["applied"], sp["rooms"], sp["loft"]) == ("lord_private", 1, 5), str(sp))
    sp = L.split("lord_private", 4, 0, False)
    check("L1 no free chamber: lord_private degrades to the loft", sp["applied"] == "loft" and sp["loft"] == 4)
    sp = L.split("all_private", 5, 2, False)
    check("L1 all_private: a chamber per two heads, as many as are free, the rest in the loft",
          (sp["applied"], sp["rooms"], sp["loft"]) == ("all_private", 2, 1), str(sp))
    sp = L.split("all_private", 5, 9, False)
    check("L1 all_private with room to spare takes ceil(n/2) chambers and no loft",
          (sp["rooms"], sp["loft"]) == (3, 0), str(sp))
    sp = L.split("all_private", 1, 3, False)
    check("L1 a party of one in all_private is one chamber", (sp["rooms"], sp["loft"]) == (1, 0), str(sp))
    check("L1 an unknown lodging reads as the default",
          L.split("palace", 3, 2, True)["applied"] == "lord_private")

    d = datetime.date(1066, 3, 10).toordinal() * 1440
    check("L1 a lease taken at dusk runs to noon tomorrow",
          L.lease_end(d + 17 * 60) == d + 1440 + 12 * 60)
    check("L1 a lease taken in the small hours runs to noon today",
          L.lease_end(d + 2 * 60) == d + 12 * 60)
    check("L1 a lease taken at half past nine would be under three hours: it runs to noon tomorrow",
          L.lease_end(d + 9 * 60 + 30) == d + 1440 + 12 * 60)
    check("L1 a lease taken at exactly three hours before noon runs to noon today",
          L.lease_end(d + 9 * 60) == d + 12 * 60)
    check("L1 a lease taken at noon runs to the next noon", L.lease_end(d + 12 * 60) == d + 1440 + 12 * 60)


# ---------------------------------------------------------------------------
# the fixture: real inns on the world copy
# ---------------------------------------------------------------------------

class Fx:
    pass


def build_fixture(conn):
    from db import generate_on_demand as gd
    from db import poi_generator as pg
    from db import venues

    fx = Fx()
    fx.counties = [r[0] for r in ph.rows(
        conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id")]
    fx.county = fx.counties[0]
    fx.pid = ph.world_ids(conn)[0]

    def plant_poi_inn(tag, kind, w, l):
        poi_id, sid = f"probe_lodge_poi_{tag}", f"probe_lodge_inn_{tag}"
        gd._insert_nodes_edges(conn, [{
            "id": poi_id, "name": f"Probe {tag} Inn", "type": "Traveler's Inn", "x": 5.0, "y": 5.0,
            "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0,
            "z_level": 0}], [{"type": "CONTAINS", "from": fx.county, "to": poi_id}])
        blob = {"charter_category": "Function", "charter_subcategory": "Inn",
                "parent_settlement_id": poi_id, "local_x": 50.0, "local_y": 50.0, "angle": 0.0,
                "venue_kind": kind, "venue_grade": kind, "sign_name": venues.sign_name(sid)}
        nodes = [{"id": sid, "name": f"Probe {tag} Inn — Inn", "type": "Structure", "x": 5.0, "y": 5.0,
                  "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": float(w),
                  "height": float(l), "z_level": 0, "blob": blob}]
        edges = [{"type": "CONTAINS", "from": poi_id, "to": sid}]
        pg.generate_house_interior(nodes, edges, sid, "Inn", 50.0, 50.0, w, l, 0.0, 0.0, poi_id,
                                   venue_kind=kind)
        gd._insert_nodes_edges(conn, nodes, edges)
        return poi_id, sid

    fx.poi_a, fx.inn_a = plant_poi_inn("coach", "coaching_inn", 15.0, 20.0)   # best room, 4-5 chambers
    fx.poi_b, fx.inn_b = plant_poi_inn("ale", "alehouse", 11.0, 15.0)
    return fx


def room_ids(conn, sid):
    return {r[1]: r[0] for r in ph.rows(
        conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"s": sid})}


def set_gold(conn, cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})


def gold_of(conn, cid):
    return int(ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])


def commoner_souls(conn, pid, n):
    """The first `n` living non-player souls (by id) that lodging.member_kinds ranks a
    SERVANT or GUARD for `pid`: the loft-bound company these checks expect. A world
    whose first souls by id are kin, nobles or knights would rightly put them in a
    chamber (default_placement), so the fixture chooses its company, never assumes it."""
    from db import lodging as L
    cands = [r[0] for r in ph.rows(
        conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
              "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 400")]
    kinds = L.member_kinds(conn, pid, cands)
    return [c for c in cands if kinds.get(c) in ("servant", "guard")][:n]


# ---------------------------------------------------------------------------
# L2 / L3 — prices and the ledger
# ---------------------------------------------------------------------------

def run_prices_and_ledger(conn, fx):
    from db import lodging as L
    from db import purse
    from db import venues

    pid, sid = fx.pid, fx.inn_a
    f = L.inn_facts(conn, sid, 0)
    check("L2 the planted coaching inn is a venue with a best chamber, chambers and a loft",
          f is not None and f["kind"] == "coaching_inn" and f["best_room"] and f["private_total"] >= 2
          and f["rooms"]["loft"] == L.LOFT_NAME, str(f and (f["kind"], f["private_total"], f["rooms"])))
    fa = L.inn_facts(conn, fx.inn_b, 0)
    check("L2 a non-venue structure has no facts", L.inn_facts(conn, fx.county, 0) is None)

    qa = L.price_quote(conn, sid, "best", 1, at_min=0)
    qb = L.price_quote(conn, fx.inn_b, "best", 1, at_min=0)
    check("L2 an alehouse has no best chamber: the quote degrades; the coaching inn's does not",
          qa["lodging"] == "best" and qb["lodging"] != "best" and qb["available"] is False, f"{qa} {qb}")
    ua = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])
    ub = L.unit_prices(conn, fx.inn_b, venues.PROFILES["alehouse"]["grade_mult"])
    check("L2 grade moves the price: the coaching inn asks more for every service than the alehouse",
          all(ua[k] >= ub[k] for k in ua) and sum(ua.values()) > sum(ub.values()), f"{ua} {ub}")
    check("L2 prices are whole pence, never under 1d", all(isinstance(v, int) and v >= 1 for v in ua.values()))

    q = {k: L.price_quote(conn, sid, k, 6, at_min=0) for k in L.LODGINGS}
    check("L2 six heads: loft = 6 beds; lord_private = a chamber + 5 beds; best = the best + 5 beds",
          q["loft"]["total"] == 6 * ua["bed_loft"]
          and q["lord_private"]["total"] == ua["room_private"] + 5 * ua["bed_loft"]
          and q["best"]["total"] == ua["room_best"] + 5 * ua["bed_loft"], str(q))
    free = len(f["private_free"])
    k_rooms = min(3, free)
    check("L2 all_private: a chamber per two heads (as many as are free), the rest in the loft",
          q["all_private"]["rooms"] == k_rooms
          and q["all_private"]["total"] == k_rooms * ua["room_private"]
          + max(0, 6 - 2 * k_rooms) * ua["bed_loft"], str(q["all_private"]))
    check("L2 the dearer the lodging the more it costs the party (loft < chamber < best)",
          q["loft"]["total"] <= q["lord_private"]["total"] <= q["best"]["total"], str(
              {k: v["total"] for k, v in q.items()}))

    # county moves the price (local factor)
    seen = set()
    for c in fx.counties[:40]:
        u = L.unit_prices(conn, c, 1.25)
        seen.add((u["room_private"], u["room_best"], u["bed_loft"], u["supper"]))
    check("L2 the county moves the price: counties do not all ask the same",
          len(fx.counties) < 2 or len(seen) >= 2, f"{len(fx.counties)} counties, {len(seen)} price sets")

    # the planner's view of a built halt
    view = L.stop_view(conn, {"type": "inn", "poi_id": fx.poi_a, "lodging": "all_private"}, 5)
    check("L2 a built halt's view: sign, grade, each lodging's price, rooms free, supper, total",
          view and view["built"] is True and view["sign_name"] == venues.sign_name(sid)
          and view["kind"] == "coaching_inn" and view["grade_label"] == "Coaching inn"
          and [o["key"] for o in view["options"]] == list(L.LODGINGS)
          and view["choice"] == "all_private" and view["rooms_free"] == free
          and view["supper"] == view["supper_each"] * 5
          and view["total"] == view["beds"] + view["supper"], str(view))
    check("L2 a camp has no lodging view", L.stop_view(conn, {"type": "camp"}, 5) is None)

    # ---- L3 the ledger ---------------------------------------------------
    D = datetime.date(1066, 3, 10).toordinal() * 1440
    t0, t1 = D + 17 * 60, L.lease_end(D + 17 * 60)
    rooms = f["private_free"]
    A, B = rooms[0], rooms[1]
    p1, p2 = "probe_guest_1", "probe_guest_2"
    L.configure(conn)
    r1 = L.book(sid, A, p1, [p1, "probe_page"], t0, t1, 3, lodging="lord_private")
    check("L3 a booking is written: renter, party, the lease to noon, the price",
          r1 and r1["renter_cid"] == p1 and r1["party"] == [p1, "probe_page"] and r1["until_min"] == t1
          and r1["structure_id"] == sid and r1["room_name"] == A and r1["price"] == 3, str(r1))
    check("L3 the same room, overlapping, another renter: refused",
          L.book(sid, A, p2, [p2], t0 + 60, t1, 3) is None)
    again = L.book(sid, A, p1, [p1], t0 + 30, t1, 3)
    check("L3 the renter's own re-book is idempotent (the same booking, no second row)",
          again and again["id"] == r1["id"] and len(L.bookings_for(sid, t0 + 31)) == 1)
    check("L3 a different room is free to another renter",
          L.book(sid, B, p2, [p2], t0, t1, 3) is not None)
    l1 = L.book(sid, L.LOFT_NAME, p1, [p1], t0, t1, 1)
    l2 = L.book(sid, L.LOFT_NAME, p2, [p2], t0, t1, 1)
    check("L3 the Common Loft is a commons: two parties hold it at once", l1 and l2 and l1["id"] != l2["id"])
    check("L3 held_rooms names the held rooms (the loft too); renter_of names the payer; occupants the party",
          set(L.held_rooms(sid, t0 + 5)) == {A, B, L.LOFT_NAME} and L.renter_of(sid, A, t0 + 5) == p1
          and L.occupants_of(sid, A, t0 + 5) == [p1, "probe_page"] and L.renter_of(sid, "Nowhere", t0) is None)
    check("L3 held_rooms with no night means NOW (the clock the world copy stands at)",
          isinstance(L.held_rooms(sid, None), list))
    check("L3 before the lease and at its end the room is not held",
          A not in L.held_rooms(sid, t0 - 1) and A not in L.held_rooms(sid, t1))
    check("L3 stays_of finds the lodgings of a head",
          {b["room_name"] for b in L.stays_of(sid, "probe_page", t0 + 5)} == {A})
    check("L3 a held chamber is no longer free", A not in L.inn_facts(conn, sid, t0 + 5)["private_free"])
    n_gone = L.release_expired(t1 + 1)
    check("L3 release_expired drops every lapsed lease and only those",
          n_gone == 4 and L.bookings_for(sid, t0 + 5) == [], f"{n_gone}")

    # keyed by room NAME: an interior reset re-mints every room id
    from db import generate_on_demand as gd
    L.book(sid, A, p1, [p1], t0, t1, 3)
    ids_before = room_ids(conn, sid)
    conn.execute("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                 "DETACH DELETE r", {"s": sid})
    check("L3 the reset really took the rooms", room_ids(conn, sid) == {})
    gd.ensure_structure_interior(conn, sid)
    ids_after = room_ids(conn, sid)
    check("L3 the interior was rebuilt with NEW room ids (the very reason the ledger keys on names)",
          ids_after and set(ids_after) == set(ids_before) and all(ids_after[n] != ids_before[n] for n in ids_after),
          f"{sorted(ids_before)} vs {sorted(ids_after)}")
    check("L3 the booking SURVIVES the reset: still held, same renter, keyed by room name",
          L.renter_of(sid, A, t0 + 5) == p1 and A in L.held_rooms(sid, t0 + 5))
    ctx = L.room_context(conn, p1, ids_after[A], t0 + 5)
    check("L3 ...and the NEW room is the one marked rented for its renter",
          ctx["venue"] and ctx["venue"]["rooms"][ids_after[A]]["rented_by_player"] is True
          and ctx["here"]["rented_by_player"] and ctx["here"]["is_inn_bed_room"], str(ctx["here"]))
    L.release_expired(t1 + 1)
    check("L3 the ledger rides in GameState.lodging, not on the structure's blob",
          "bookings" not in (json.loads(ph.rows(conn, "MATCH (n:LocationNode {id: $s}) RETURN n.blob",
                                                {"s": sid})[0][0]) or {}))


# ---------------------------------------------------------------------------
# L4 / L5 — the planner, the preview, the confirm
# ---------------------------------------------------------------------------

def _plan(ta, target_id, stops=None, guards=0, gold=None):
    code, plan = status_of(ta._build_plan, ta.PlanBody(
        target_id=target_id, mode="horse", guards=guards, provision_days=3, stops=stops))
    if code != 200 or plan.get("trivial") or plan.get("errors"):
        return None
    return plan


def _find_inn_road(conn, ta, candidates):
    """(target id, plan, night index, alternative) of a road whose first nights
    offer a settlement halt — one whose inn is NOT built yet when the world copy
    has such a halt (the metadata quote and the confirm-time raising are what
    the probe wants to see), else any."""
    from db import lodging as L
    first = None
    for cid in candidates:
        plan = _plan(ta, cid)
        if not plan or len(plan["legs"]) < 3:
            continue
        # night 1 and 2 (index >= 1): the journey can be halted at night 0 with
        # the lodged night still AHEAD of it, for plan_amend_current
        for i, leg in enumerate(plan["legs"][:3]):
            if i < 1:
                continue
            for a in leg.get("alternatives") or []:
                if a["type"] == "settlement" and not a.get("hard"):
                    pick = (cid, plan, i, a)
                    if L.halt_structure(conn, {"type": "settlement", "poi_id": a["id"].split(":", 1)[1]}) is None:
                        return pick
                    first = first or pick
    return first or (None, None, None, None)


def _put_player_at(conn, pid, node_id):
    """Move the player's LOCATED_IN edge (a world copy only) to `node_id`; returns the node it left."""
    left = ph.rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": pid, "l": node_id})
    return left[0][0] if left else None


def _ride_from_the_road_network(conn, engine, pid):
    """A road that passes a settlement MID-ROUTE needs a start on the connected road network. The road graph is
    not one piece in every world (northwatchmoor's has 13 pieces; the player's seat is an island of ten places,
    so every ride from it is a single off-road crossing with no village to halt at). Stand the player in the
    largest piece, at the end of its longest road (a double sweep), and return the node it left."""
    import networkx as nx
    ug = engine.G.to_undirected()
    big = max(nx.connected_components(ug), key=len)
    sub = ug.subgraph(big)
    seed = sorted(n for n in big if engine.locations.get(n, {}).get("type") in ("Settlement", "Village"))[0]
    far = max(nx.single_source_shortest_path_length(sub, seed).items(), key=lambda kv: (kv[1], kv[0]))[0]
    far2 = max(nx.single_source_shortest_path_length(sub, far).items(), key=lambda kv: (kv[1], kv[0]))[0]
    home = far2 if engine.locations[far2].get("type") in ("Settlement", "Village", "Fortification") else far
    return _put_player_at(conn, pid, home)


def run_planner(conn, fx, ta, tick_engine, engine, candidates):
    from db import lodging as L
    from db import journey_runtime as jr
    from db import venues

    pid = fx.pid
    set_gold(conn, pid, 100000)
    ph.set_clock(conn, 480)
    ta._save_pending(None)
    tick_engine._save_journeys([])

    target, plan0, night, alt = _find_inn_road(conn, ta, candidates)
    check("L4 a road whose night offers a settlement halt exists", target is not None)
    if not target:
        return
    nights = len(plan0["legs"])

    # a journey with NO inn halts is as it was
    camps = ["camp"] * nights
    plan_camp = _plan(ta, target, camps)
    check("L4 a journey of camps plans with no lodging views and no inn cost",
          plan_camp and plan_camp["lodging"] == {}
          and plan_camp["trip_cost"]["beds"] == 0 and plan_camp["trip_cost"]["suppers"] == 0
          and all(l["stop"]["type"] in ("camp", "arrive") for l in plan_camp["legs"]), str(
              plan_camp and plan_camp["trip_cost"]))
    code_c, prev_c = status_of(ta.plan_preview, ta.PlanBody(
        target_id=target, mode="horse", guards=0, provision_days=3, stops=camps))
    check("L4 ...and its preview's legs carry no lodging and no short-by warning",
          code_c == 200 and all(l.get("lodging") is None for l in prev_c["legs"])
          and not any("short by" in w for w in prev_c.get("warnings", []))
          and prev_c["trip_cost"]["total"] == prev_c["trip_cost"]["tolls"], str(prev_c.get("trip_cost")))
    check("L4 ...and no stop carries a lodging key (a camp has none)",
          plan_camp and all("lodging" not in l["stop"] for l in plan_camp["legs"]))
    camp_tok = [l.get("choice") for l in plan_camp["legs"]]
    check("L4 ...its stop tokens are the plain ids, exactly as before",
          all(t in ("camp", None) for t in camp_tok), str(camp_tok))

    # the settlement halt, default lodging
    stops = [None] * nights
    stops[night] = alt["id"]
    plan_def = _plan(ta, target, stops)
    leg_def = plan_def["legs"][night]
    check("L4 a settlement halt takes the default lodging (lord_private)",
          leg_def["stop"]["type"] == "settlement" and leg_def["stop"].get("lodging") == "lord_private"
          and leg_def.get("choice") == alt["id"], str(leg_def["stop"]))
    # the planner's token: <halt id>#<lodging>
    stops_l = list(stops)
    stops_l[night] = alt["id"] + "#all_private"
    plan_l = _plan(ta, target, stops_l)
    leg_l = plan_l["legs"][night]
    check("L4 'node:<id>#all_private' lands on the stop; the halt id stays plain in `choice`",
          leg_l["stop"].get("lodging") == "all_private" and leg_l.get("choice") == alt["id"]
          and leg_l["stop"].get("poi_id") == leg_def["stop"].get("poi_id"), str(leg_l["stop"]))
    check("L4 the lodging rides the plan token: a different lodging is a different plan",
          plan_l["plan_token"] != plan_def["plan_token"])
    plan_l2 = _plan(ta, target, stops_l)
    check("L4 the same body gives the same token (preview and confirm agree)",
          plan_l2["plan_token"] == plan_l["plan_token"])
    stops_e = [None] * nights
    stops_e[night] = "#best"
    plan_e = _plan(ta, target, stops_e)
    auto_stop = plan_e["legs"][night]["stop"] if plan_e else {}
    plan_auto = _plan(ta, target, [None] * nights)
    auto_plain = plan_auto["legs"][night]["stop"] if plan_auto else {}
    check("L4 '#best' alone keeps the auto rule's halt (the same place) and sets the lodging on it when it is a roof",
          plan_e and auto_stop.get("type") == auto_plain.get("type")
          and auto_stop.get("poi_id") == auto_plain.get("poi_id")
          and (auto_stop.get("lodging") == "best" if auto_stop.get("type") in ("inn", "settlement")
               else "lodging" not in auto_stop), f"{auto_stop} vs {auto_plain}")
    # a junk lodging degrades to the default, never an error
    stops_j = list(stops)
    stops_j[night] = alt["id"] + "#palace"
    plan_j = _plan(ta, target, stops_j)
    check("L4 an unknown lodging in a token degrades to the default",
          plan_j and plan_j["legs"][night]["stop"].get("lodging") == "lord_private")

    # the preview payload
    code, prev = status_of(ta.plan_preview, ta.PlanBody(
        target_id=target, mode="horse", guards=0, provision_days=3, stops=stops_l))
    pl = prev["legs"][night].get("lodging") if code == 200 else None
    check("L4 the preview carries the night's lodging: options with the party's price, rooms free, "
          "grade, the supper, the total",
          code == 200 and pl and [o["key"] for o in pl["options"]] == list(L.LODGINGS)
          and pl["choice"] == "all_private" and pl["rooms_free"] is not None
          and pl["kind"] in venues.KINDS and pl["supper"] == pl["supper_each"] * prev["party_size"]
          and all(isinstance(o["price"], int) for o in pl["options"]), str(pl))
    tc = prev.get("trip_cost") or {}
    roofs = [l["lodging"] for l in prev["legs"] if l.get("lodging")]
    check("L4 the preview carries the trip cost: every roofed night's beds and supper, plus tolls, "
          "against the purse",
          tc.get("beds") == sum(r["beds"] for r in roofs) and tc.get("suppers") == sum(r["supper"] for r in roofs)
          and tc.get("total") == tc["beds"] + tc["suppers"] + tc["tolls"] and tc.get("short_by") == 0
          and tc.get("purse", 0) > 0 and len(roofs) >= 1, str(tc))
    set_gold(conn, pid, 1)
    code, prev_short = status_of(ta.plan_preview, ta.PlanBody(
        target_id=target, mode="horse", guards=0, provision_days=3, stops=stops_l))
    tcs = (prev_short.get("trip_cost") or {}) if code == 200 else {}
    check("L4 a purse that cannot cover it says SHORT BY, and warns (it does not refuse the plan)",
          code == 200 and tcs.get("short_by", 0) > 0 and tcs["short_by"] == tcs["total"] - tcs["purse"]
          and any("short by" in w for w in prev_short.get("warnings", [])),
          f"{code} {tcs} {prev_short.get('warnings') if code == 200 else prev_short}")
    set_gold(conn, pid, 100000)

    # L5: a preview never materialises; a confirm does
    settle_id = leg_l["stop"]["poi_id"]

    def n_structs():
        return ph.rows(conn, "MATCH (s:LocationNode {id: $i})-[:CONTAINS]->(b:LocationNode) "
                             "WHERE b.type = 'Structure' RETURN count(b)", {"i": settle_id})[0][0]

    before = n_structs()
    built_before = L.halt_structure(conn, leg_l["stop"]) is not None
    for _ in range(3):
        status_of(ta.plan_preview, ta.PlanBody(
            target_id=target, mode="horse", guards=0, provision_days=3, stops=stops_l))
    check("L5 three previews materialise NOTHING (no structure was raised in the settlement)",
          n_structs() == before)
    if not built_before:
        v = L.stop_view(conn, leg_l["stop"], 4)
        check("L5 an unbuilt settlement halt is quoted from metadata (built False, no sign yet, a kind, a price)",
              v and v["built"] is False and v["sign_name"] is None and v["kind"] in venues.KINDS
              and v["structure_id"] is None and v["beds"] > 0, str(v))
    else:
        print("NOTE: the settlement's inn was already built in this world copy; the metadata quote is "
              "covered by the unbuilt halts of the other cases")

    # the confirm raises the inn
    ph.set_clock(conn, 480)
    code, res = status_of(ta.plan_confirm, ta.PlanBody(
        target_id=target, mode="horse", guards=0, provision_days=3, stops=stops_l, depart="asap",
        plan_token=plan_l["plan_token"]))
    check("L5 the confirm lands", code == 200 and res.get("ok"), f"{code} {res}")
    if code != 200:
        return
    row = ta._load_pending()["row"]
    inn_sid = L.halt_structure(conn, row["itinerary"][night]["stop"])
    no_inn_note = any("keeps no inn" in n for n in res.get("halt_notes", []))
    check("L5 the confirm raised the settlement's inn (or the town keeps none and the note says camp)",
          inn_sid is not None or no_inn_note, f"{res.get('halt_notes')}")
    if inn_sid:
        check("L5 ...a real inn: venue-graded, with a taproom (a pre-epic building keeps its old rooms)",
              venues.venue_of(conn, inn_sid) is not None and "Taproom" in set(room_ids(conn, inn_sid)),
              f"{venues.venue_of(conn, inn_sid)} {sorted(room_ids(conn, inn_sid))}")
        check("L5 ...and the seat uses the very structure the ledger books",
              L.halt_structure(conn, row["itinerary"][night]["stop"]) == inn_sid)
    check("L5 the journey row's stop carries the lodging as planned",
          row["itinerary"][night]["stop"].get("lodging") == "all_private")
    tick_engine.register_journey(row)
    ta._save_pending(None)
    j = ta._player_journey()

    # SURVIVAL THROUGH EDIT ROUTE: halted at night one, the road ahead keeps the
    # lodging it was planned with, in the stop and in the preview's night view
    j["minutes_done"] = j["itinerary"][0]["m1"]
    j["leg_index"] = 0
    j["state"] = "at_stop"
    j["delay_min"] = 0
    tick_engine.register_journey(j)
    ph.set_clock(conn, 19 * 60)
    ta.travel_stop()
    code, cur = status_of(ta.plan_amend_current)
    ahead = ta._player_journey()["itinerary"][1:]
    k = night - 1       # the planned night's index among the legs ahead
    cl = cur["legs"][k] if code == 200 and len(cur["legs"]) > k else {}
    check("L4 plan_amend_current keeps the lodging on the nights ahead (stop and night view), token-free",
          code == 200 and cl.get("stop", {}).get("lodging") == "all_private"
          and (cl.get("lodging") or {}).get("choice") == "all_private"
          and cur["plan_token"] is None and cur.get("trip_cost") is not None
          and cl["stop"] == ahead[k]["stop"], f"{code} {cl}")
    code, apv = status_of(ta.plan_amend_preview, ta.AmendBody(target_id=target, stops=["#best"]))
    check("L4 an amend preview carries the nights' lodging and the trip cost, and '#best' reaches the new road",
          code == 200 and apv.get("trip_cost") is not None and "lodging" in apv["legs"][0]
          and (apv["legs"][0]["stop"].get("lodging") == "best"
               if apv["legs"][0]["stop"]["type"] in ("inn", "settlement") else True), f"{code} {apv}")
    # put the evening back where it was: the next cases plan from the seat
    ta._unstash_party(ta._player_journey())
    tick_engine._save_journeys([])
    ta._save_pending(None)
    return j, night, inn_sid


# ---------------------------------------------------------------------------
# L6 / L7 / L8 — arrival, supper, change
# ---------------------------------------------------------------------------

def _inn_journey(conn, fx, ta, tick_engine, engine, candidates, stop_lodging="lord_private",
                 companions=1, guards=0):
    """A real plan, ridden out and registered; night one's stop is then POINTED
    AT the planted coaching inn (the site only reads the stop dict), so the
    house is known and controlled."""
    tick_engine._save_journeys([])
    ta._save_pending(None)
    ph.set_clock(conn, 480)
    set_gold(conn, fx.pid, 100000)
    for cid in candidates:
        plan = _plan(ta, cid, ["camp"], guards)
        if not plan or len(plan["legs"]) < 2:
            continue
        comp = commoner_souls(conn, fx.pid, companions) if companions else []
        code, res = status_of(ta.plan_confirm, ta.PlanBody(
            target_id=cid, mode="horse", guards=0, provision_days=3, stops=["camp"], depart="asap"))
        if code != 200:
            print(f"NOTE: confirm for {cid} refused: {code} {res}")
            continue
        row = ta._load_pending()["row"]
        row["party"]["companions"] = comp
        stop = {"type": "inn", "poi_id": fx.poi_a, "name": "Probe coach Inn", "x": 5.0, "y": 5.0,
                "detour_min": 0, "lodging": stop_lodging}
        row["itinerary"][0]["stop"] = stop
        tick_engine.register_journey(row)
        ta._save_pending(None)
        return ta._player_journey()
    return None


def _arrive(conn, ta, tick_engine, j, clock=17 * 60):
    """Ride the party's last five minutes into night one through the REAL
    advance_party (conn handed over, as the tick does)."""
    from db import journey_runtime as jr
    leg = j["itinerary"][0]
    j["minutes_done"] = leg["m1"] - 5
    j["leg_index"] = 0
    j["state"] = "riding"
    j["delay_min"] = 0
    j["noon_rest_leg"] = 0          # the noon rest is not the subject
    ph.set_clock(conn, clock)
    events = []
    status = jr.advance_party(j, 10, events, clock, conn=conn)
    tick_engine.register_journey(j)
    return status, events


def run_arrival(conn, fx, ta, tick_engine, engine, candidates):
    from db import lodging as L
    from db import purse
    from db import venues
    from db.journey_runtime import party_cids

    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    j = _inn_journey(conn, fx, ta, tick_engine, engine, candidates)
    check("L6 a halted inn journey exists", bool(j))
    if not j:
        return
    size = len(party_cids(j))
    set_gold(conn, pid, 5000)
    from db import trade_engine as te
    te.shop_of(conn, sid)           # the counter opened (the till seeded) before the arrival
    till0 = purse.balance(conn, ("till", sid))
    status, events = _arrive(conn, ta, tick_engine, j)
    j = ta._player_journey()
    stop = j["itinerary"][0]["stop"]
    lodged = stop.get("lodged")
    check("L6 the column reined in: at_stop, and the ARRIVAL booked the beds (stop['lodged'])",
          status == "stopped" and j["state"] == "at_stop" and lodged and lodged["slept"] == "beds"
          and lodged["structure_id"] == sid, f"{status} {lodged}")
    now = L.now_abs(conn)
    live = L.bookings_for(sid, now)
    names = {b["room_name"] for b in live}
    check("L6 lord_private: one chamber, and the loft for the rest of the party",
          lodged["applied"] == "lord_private" and len(names - {L.LOFT_NAME}) == 1
          and ((L.LOFT_NAME in names) == (size > 1)), f"{lodged['applied']} {names} size={size}")
    chamber = next(iter(n for n in names if n != L.LOFT_NAME), None)
    check("L6 ...he alone holds the chamber; the loft holds the others",
          chamber and L.occupants_of(sid, chamber, now) == [pid]
          and (size == 1 or set(L.occupants_of(sid, L.LOFT_NAME, now)) == set(party_cids(j)) - {pid}))
    unit = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])
    want = unit["room_private"] + (size - 1) * unit["bed_loft"]
    check("L6 what was paid is the house's price for those beds (place and quality), nothing else",
          lodged["paid"] == want and gold_of(conn, pid) == 5000 - want, f"{lodged['paid']} vs {want}")
    check("L6 the coin went to the innkeeper's TILL",
          purse.balance(conn, ("till", sid)) - till0 == want,
          f"{purse.balance(conn, ('till', sid))} - {till0}")
    check("L6 the arrival says so in the road's events (the dusk line, then the booking line)",
          L.halt_line(lodged) in events and any(e.startswith("Dusk.") for e in events)
          and events.index(L.halt_line(lodged)) > 0, str(events))
    check("L6 the lease runs to noon tomorrow",
          lodged["until_min"] == L.lease_end(lodged["from_min"]) and lodged["until_min"] > now)

    # idempotent: polls re-entering book and charge nothing more
    ledger_n = len(L._load(conn)["bookings"])
    gold_n = gold_of(conn, pid)
    till_n = purse.balance(conn, ("till", sid))
    for _ in range(3):
        ta.travel_status()
        ta.travel_stop()
    j = ta._player_journey()
    L.lodge_party_at_halt(conn, j, j["itinerary"][0]["stop"], now)
    check("L6 IDEMPOTENT: polling the halt (status, stop, the hook again) books and charges nothing twice",
          len(L._load(conn)["bookings"]) == ledger_n and gold_of(conn, pid) == gold_n
          and purse.balance(conn, ("till", sid)) == till_n)
    # ...even with the marker lost, the ledger itself refuses a double booking
    stop2 = dict(j["itinerary"][0]["stop"])
    stop2.pop("lodged", None)
    rec2 = L.lodge_party_at_halt(conn, j, stop2, now)
    check("L6 ...and with the marker LOST the ledger finds the party's own live booking: no second charge",
          rec2 and rec2["slept"] == "beds" and gold_of(conn, pid) == gold_n
          and len(L._load(conn)["bookings"]) == ledger_n)

    # the dusk vignette's card
    info = ta.travel_stop()
    card = info.get("lodging")
    check("L6 the vignette carries the booking and each lodging as a CHANGE (difference vs paid), plus supper",
          card and card["applied"] == "lord_private" and card["paid"] == lodged["paid"]
          and [o["key"] for o in card["options"]] == list(L.LODGINGS)
          and next(o for o in card["options"] if o["key"] == "lord_private")["current"] is True
          and next(o for o in card["options"] if o["key"] == "loft")["diff"]
          == next(o for o in card["options"] if o["key"] == "loft")["price"] - lodged["paid"]
          and card["supper"] == card["supper_each"] * size, str(card))

    # ---- L7 supper ------------------------------------------------------
    gold_a = gold_of(conn, pid)
    till_a = purse.balance(conn, ("till", sid))
    code, cont = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=True))
    notes = " ".join((cont or {}).get("notes") or []) if code == 200 else str(cont)
    sup_total, sup_each = L.supper_cost(conn, sid, size)
    check("L7 supper is its OWN priced meal: price_of('supper') a head, paid to the till — and ONLY that "
          "(the beds are not charged a second time)",
          code == 200 and gold_a - gold_of(conn, pid) == sup_total
          and purse.balance(conn, ("till", sid)) - till_a == sup_total and sup_total == sup_each * size
          and f"Supper for {size}" in notes and "Supper and beds" not in notes, f"{code} {notes}")
    j = ta._player_journey()
    check("L7 the lord slept in a booked bed (the needs engine is told bed=True)",
          (j.get("road_sleep") or {}).get("bed") is True, str(j.get("road_sleep")))
    check("L7 the retire notes say where the party lay",
          "Lodged at" in notes and "paid on arrival" in notes, notes)

    # no supper bought: beds still booked, the stores are eaten
    j = _inn_journey(conn, fx, ta, tick_engine, engine, candidates)
    set_gold(conn, pid, 5000)
    L.release_expired(10 ** 9)
    _arrive(conn, ta, tick_engine, j)
    gold_b = gold_of(conn, pid)
    prov_b = ta._player_journey()["provisions"]
    code, cont = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=False))
    j = ta._player_journey()
    check("L7 retiring WITHOUT the inn's supper costs nothing more, eats the sacks and still sleeps in the beds",
          code == 200 and gold_of(conn, pid) == gold_b and j["provisions"] < prov_b
          and (j.get("road_sleep") or {}).get("bed") is True, f"{code} {j.get('road_sleep')}")

    # ---- L6 fallbacks on a short purse -------------------------------------
    L.release_expired(10 ** 9)
    j = _inn_journey(conn, fx, ta, tick_engine, engine, candidates, stop_lodging="best")
    size = len(party_cids(j))
    u = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])
    loft_only = size * u["bed_loft"]
    set_gold(conn, pid, loft_only + max(0, u["room_private"] - u["bed_loft"] - 1))
    _arrive(conn, ta, tick_engine, j)
    j = ta._player_journey()
    lodged = j["itinerary"][0]["stop"]["lodged"]
    check("L6 a purse too light for the best chamber falls back down the ladder (best -> chamber -> loft)",
          lodged["slept"] == "beds" and lodged["applied"] in ("loft", "lord_private")
          and lodged["requested"] == "best" and gold_of(conn, pid) >= 0 and lodged["paid"] <= loft_only + 2,
          f"{lodged}")
    L.release_expired(10 ** 9)
    j = _inn_journey(conn, fx, ta, tick_engine, engine, candidates, stop_lodging="lord_private")
    set_gold(conn, pid, 0)
    till_b = purse.balance(conn, ("till", sid))
    status, events = _arrive(conn, ta, tick_engine, j)
    j = ta._player_journey()
    lodged = j["itinerary"][0]["stop"]["lodged"]
    check("L6 an empty purse: nothing is booked or charged, the party beds down on the taproom floor, and the "
          "line says so",
          lodged["slept"] == "taproom" and lodged["paid"] == 0 and gold_of(conn, pid) == 0
          and L.bookings_for(sid, L.now_abs(conn)) == [] and purse.balance(conn, ("till", sid)) == till_b
          and any("taproom floor" in e for e in events), f"{lodged} {events}")
    code, cont = status_of(ta.travel_continue, ta.ContinueBody(inn_supper=True))
    j = ta._player_journey()
    check("L7 ...and with no bed paid for the lord sleeps rough (bed False), supper unaffordable",
          code == 200 and (j.get("road_sleep") or {}).get("bed") is False
          and any("too light" in n for n in cont.get("notes", [])), f"{code} {cont}")


def run_change(conn, fx, ta, tick_engine, engine, candidates):
    from db import lodging as L
    from db import purse
    from db import venues
    from db.journey_runtime import party_cids

    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    j = _inn_journey(conn, fx, ta, tick_engine, engine, candidates, stop_lodging="lord_private")
    size = len(party_cids(j))
    set_gold(conn, pid, 5000)
    _arrive(conn, ta, tick_engine, j)
    j = ta._player_journey()
    lodged = j["itinerary"][0]["stop"]["lodged"]
    paid0 = lodged["paid"]
    u = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])
    ledger0 = json_ledger(conn)
    # dearer: the best chamber, paying the DIFFERENCE only
    gold0, till0 = gold_of(conn, pid), purse.balance(conn, ("till", sid))
    code, res = status_of(ta.travel_lodging, ta.LodgingBody(lodging="best"))
    new_total = u["room_best"] + (size - 1) * u["bed_loft"]
    check("L8 a DEARER lodging costs the difference only, paid to the till",
          code == 200 and res["diff"] == new_total - paid0 and gold0 - gold_of(conn, pid) == new_total - paid0
          and purse.balance(conn, ("till", sid)) - till0 == new_total - paid0, f"{code} {res}")
    j = ta._player_journey()
    lodged = j["itinerary"][0]["stop"]["lodged"]
    now = L.now_abs(conn)
    check("L8 the ledger now holds the BEST chamber for the lord and no longer the old chamber",
          lodged["applied"] == "best" and lodged["paid"] == new_total
          and L.renter_of(sid, L.BEST_NAME, now) == pid and len(L.bookings_for(sid, now))
          == (1 if size == 1 else 2), f"{lodged} {L.held_rooms(sid, now)}")
    # cheaper: the loft, refunded the difference
    gold1, till1 = gold_of(conn, pid), purse.balance(conn, ("till", sid))
    code, res = status_of(ta.travel_lodging, ta.LodgingBody(lodging="loft"))
    loft_total = size * u["bed_loft"]
    refund = new_total - loft_total
    check("L8 a CHEAPER lodging is refunded the difference, out of the till",
          code == 200 and res["diff"] == -refund and gold_of(conn, pid) - gold1 == refund
          and till1 - purse.balance(conn, ("till", sid)) == refund, f"{code} {res}")
    j = ta._player_journey()
    lodged = j["itinerary"][0]["stop"]["lodged"]
    check("L8 ...and the party holds only the loft now", lodged["applied"] == "loft"
          and lodged["paid"] == loft_total and set(L.held_rooms(sid, L.now_abs(conn))) == {L.LOFT_NAME})
    # a purse that cannot meet the difference leaves the night as it was
    set_gold(conn, pid, 0)
    snap = json_ledger(conn)
    code, res = status_of(ta.travel_lodging, ta.LodgingBody(lodging="best"))
    check("L8 a purse that cannot meet the difference is refused (409) and the ledger is untouched",
          code == 409 and json_ledger(conn) == snap and gold_of(conn, pid) == 0, f"{code} {res}")
    j = ta._player_journey()
    check("L8 ...and the stop's record is untouched",
          j["itinerary"][0]["stop"]["lodged"]["applied"] == "loft")
    code, res = status_of(ta.travel_lodging, ta.LodgingBody(lodging="palace"))
    check("L8 an unknown lodging is refused (409)", code == 409, f"{code} {res}")
    # the same two endpoints over HTTP (the router, the body, the card)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(ta.router)
    client = TestClient(app)
    set_gold(conn, pid, 5000)
    r = client.post("/api/travel/lodging", json={"lodging": "best"})
    check("L8 http: POST /api/travel/lodging parses its body and answers with the new card",
          r.status_code == 200 and r.json()["lodging"]["applied"] == "best" and r.json()["diff"] > 0
          and "more" in r.json()["message"], f"{r.status_code} {r.text[:200]}")
    r = client.get("/api/travel/stop")
    check("L8 http: GET /api/travel/stop carries the lodging card",
          r.status_code == 200 and (r.json().get("lodging") or {}).get("applied") == "best",
          f"{r.status_code} {r.text[:200]}")
    r = client.post("/api/travel/lodging", json={})
    check("L8 http: a body with no lodging is a 422", r.status_code == 422)
    # not at an inn: a camp has nothing to change
    ta._unstash_party(ta._player_journey())     # the evening's seating undone
    tick_engine._save_journeys([])
    ta._save_pending(None)
    code, res = status_of(ta.travel_lodging, ta.LodgingBody(lodging="loft"))
    check("L8 no journey: 404", code == 404)


def json_ledger(conn):
    from db import lodging as L
    return json.dumps(L._load(conn), sort_keys=True)


# ---------------------------------------------------------------------------
# L6b — which house a settlement halt sleeps at, and a party in several chambers
# ---------------------------------------------------------------------------

def run_halts(conn, fx):
    from db import generate_on_demand as gd
    from db import lodging as L
    from db import poi_generator as pg
    from db import purse
    from db import venues

    pid = fx.pid
    L.release_expired(10 ** 9)
    # a settlement with no structure yet (a set difference in Python — Kuzu's
    # correlated EXISTS is unreliable)
    settlements = [r[0] for r in ph.rows(
        conn, "MATCH (v:LocationNode) WHERE v.type IN ['Village', 'Settlement'] RETURN v.id ORDER BY v.id")]
    built = {r[0] for r in ph.rows(
        conn, "MATCH (v:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
              "RETURN DISTINCT v.id")}
    bare = [s for s in settlements if s not in built]
    if not bare:
        print("NOTE: no settlement without structures in this world copy; the halt-order case is skipped")
        return
    vid = bare[0]

    def plant(sid, name, sub, w, l, kind):
        blob = {"charter_category": "Function", "charter_subcategory": sub,
                "parent_settlement_id": vid, "local_x": 50.0, "local_y": 50.0, "angle": 0.0}
        if kind:
            blob.update({"venue_kind": kind, "venue_grade": kind, "sign_name": venues.sign_name(sid)})
        nodes = [{"id": sid, "name": name, "type": "Structure", "x": 1.0, "y": 1.0, "elevation": 0.0,
                  "local_x": 50.0, "local_y": 50.0, "width": float(w), "height": float(l),
                  "z_level": 0, "blob": blob}]
        edges = [{"type": "CONTAINS", "from": vid, "to": sid}]
        pg.generate_house_interior(nodes, edges, sid, sub, 50.0, 50.0, w, l, 0.0, 0.0, vid,
                                   venue_kind=kind)
        gd._insert_nodes_edges(conn, nodes, edges)

    plant("probe_halt_skinner", "Skinner [1]", "Skinner", 9.0, 11.0, None)
    plant("probe_halt_ale", "Village Tavern", "Tavern", 11.0, 15.0, "alehouse")
    plant("probe_halt_coach", "Merchant's Inn", "Inn", 15.0, 20.0, "coaching_inn")
    order = [s for s, _n in L.venue_structures(conn, vid)]
    check("L6b a settlement's venues are ordered best grade first, one fixed order; a Skinner's is no inn",
          order == ["probe_halt_coach", "probe_halt_ale"], str(order))
    stop = {"type": "settlement", "poi_id": vid, "name": "Probe Village", "lodging": "all_private"}
    check("L6b the halt sleeps at the best house; the seat and the ledger agree",
          L.halt_structure(conn, stop) == "probe_halt_coach")

    comps = [r[0] for r in ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles RETURN c.id "
                                         "ORDER BY c.id LIMIT 2")]
    j = {"char_id": pid, "party": {"leader": pid, "companions": comps, "guards": []}}
    set_gold(conn, pid, 3000)
    now = L.now_abs(conn)
    f = L.inn_facts(conn, "probe_halt_coach", now)
    u = L.unit_prices(conn, "probe_halt_coach", venues.PROFILES["coaching_inn"]["grade_mult"])
    rec = L.lodge_party_at_halt(conn, j, stop, now)
    live = L.bookings_for("probe_halt_coach", now)
    chambers = [b for b in live if b["room_name"] != L.LOFT_NAME]
    check("L6b all_private for three: a chamber per two heads — two chambers, nobody in the loft",
          rec["slept"] == "beds" and rec["applied"] == "all_private" and len(chambers) == 2
          and not [b for b in live if b["room_name"] == L.LOFT_NAME]
          and sorted(len(b["party"]) for b in chambers) == [1, 2]
          and rec["paid"] == 2 * u["room_private"] and gold_of(conn, pid) == 3000 - rec["paid"],
          f"{rec} {[(b['room_name'], b['party']) for b in live]}")
    # (review 2026-11-12) ALL_PRIVATE never fills the lord's own bed with a companion or
    # servant ahead of a free chamber: his room takes only a spouse / lover; the two
    # companions share the next chamber (two to a chamber, in rank order)
    _kinds = L.member_kinds(conn, pid, comps)
    _lord_ch = [b for b in chambers if pid in b["party"]][0]["party"]
    if any(k in ("spouse", "lover") for k in _kinds.values()):
        check("L6b the lord's chamber holds only a spouse or lover he rides with",
              all(c == pid or _kinds.get(c) in ("spouse", "lover") for c in _lord_ch), str(_lord_ch))
    else:
        check("L6b the lord sleeps in his chamber alone; the two companions share the next",
              _lord_ch == [pid]
              and sorted([b for b in chambers if comps[0] in b["party"]][0]["party"]) == sorted(comps),
              f"{_lord_ch} {[(b['room_name'], b['party']) for b in chambers]}")
    check("L6b the stop's record names the rooms and the bookings (so a change can strike them)",
          len(rec["rooms"]) == 2 and len(rec["booking_ids"]) == 2 and rec["structure_id"] == "probe_halt_coach")
    # one lodging per night at a time: a re-entered hook changes nothing
    g = gold_of(conn, pid)
    L.lodge_party_at_halt(conn, j, stop, now)
    check("L6b a re-entered hook neither re-books nor re-charges", gold_of(conn, pid) == g
          and len(L.bookings_for("probe_halt_coach", now)) == 2)
    # a second party wanting the same house tonight gets what is left, not the held chambers
    L.release_expired(10 ** 9)
    L.book("probe_halt_coach", f["private_free"][0], "probe_stranger", ["probe_stranger"], now, L.lease_end(now), 3)
    q = L.price_quote(conn, "probe_halt_coach", "all_private", 6, at_min=now)
    check("L6b a chamber another guest holds is not offered: a quote counts only the free ones",
          q["rooms"] == min(3, len(f["private_free"]) - 1), str(q))
    L.release_expired(10 ** 9)


# ---------------------------------------------------------------------------
# L9 — on foot, at the counter
# ---------------------------------------------------------------------------

def run_counter(conn, fx, locations):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    import trade_api
    from db import lodging as L
    from db import purse

    trade_api.configure(conn)
    app = FastAPI()
    app.include_router(trade_api.router)
    client = TestClient(app)
    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    ids = room_ids(conn, sid)
    f = L.inn_facts(conn, sid)
    A = f["private_free"][0]
    set_gold(conn, pid, 4000)
    locations.pop(pid, None)

    r = client.post("/api/venue/room", json={"structure_id": sid, "lodging": "lord_private"})
    check("L9 not inside the venue: refused (403)", r.status_code == 403, f"{r.status_code} {r.text[:200]}")
    locations[pid] = ids["Taproom"]
    r = client.post("/api/venue/room", json={"structure_id": "no_such_inn", "lodging": "loft"})
    check("L9 no such inn: 404", r.status_code == 404, f"{r.status_code}")
    r = client.post("/api/venue/room", json={"structure_id": sid, "room_name": "The Nonesuch Chamber"})
    check("L9 a room the house does not keep: 422", r.status_code == 422, f"{r.status_code}")
    till0 = purse.balance(conn, ("till", sid))
    u = L.unit_prices(conn, sid, 1.25)
    r = client.post("/api/venue/room", json={"structure_id": sid, "room_name": A})
    body = r.json() if r.status_code == 200 else {}
    now = L.now_abs(conn)
    check("L9 inside, a named chamber: booked from now to noon, the room named, the till paid",
          r.status_code == 200 and body["booking"]["room_name"] == A and body["booking"]["renter_cid"] == pid
          and body["booking"]["until_min"] == L.lease_end(now) and body["room"]["id"] == ids[A]
          and body["paid"] == u["room_private"] and gold_of(conn, pid) == 4000 - body["paid"]
          and purse.balance(conn, ("till", sid)) - till0 == body["paid"], f"{r.status_code} {r.text[:300]}")
    r2 = client.post("/api/venue/room", json={"structure_id": sid, "room_name": A})
    check("L9 asking again for the room he holds is idempotent (no second charge)",
          r2.status_code == 200 and r2.json().get("already") is True and gold_of(conn, pid) == 4000 - body["paid"])
    L.book(sid, f["private_free"][1], "probe_stranger", ["probe_stranger"], now, L.lease_end(now), 3)
    r = client.post("/api/venue/room", json={"structure_id": sid, "room_name": f["private_free"][1]})
    check("L9 a room another guest holds: refused (409)", r.status_code == 409, f"{r.status_code} {r.text[:200]}")
    set_gold(conn, pid, 0)
    r = client.post("/api/venue/room", json={"structure_id": sid, "room_name": L.BEST_NAME})
    check("L9 a purse that cannot meet the price: refused (402), nothing booked",
          r.status_code == 402 and L.renter_of(sid, L.BEST_NAME, now) is None, f"{r.status_code}")
    set_gold(conn, pid, 4000)
    L.release_expired(10 ** 9)
    r = client.post("/api/venue/room", json={"structure_id": sid, "lodging": "best"})
    check("L9 a lodging choice books the best chamber for the player",
          r.status_code == 200 and r.json()["room"]["name"] == L.BEST_NAME
          and L.renter_of(sid, L.BEST_NAME, L.now_abs(conn)) == pid, f"{r.status_code} {r.text[:200]}")
    L.release_expired(10 ** 9)
    r = client.post("/api/venue/room", json={"structure_id": sid, "lodging": "loft"})
    check("L9 the loft is a commons: a bed in it books even while others hold beds there",
          r.status_code == 200 and r.json()["room"]["name"] == L.LOFT_NAME, f"{r.status_code} {r.text[:200]}")
    L.release_expired(10 ** 9)
    locations.pop(pid, None)


# ---------------------------------------------------------------------------
# L10 — the door law
# ---------------------------------------------------------------------------

def run_doors(conn, fx):
    from db import door_locks as dl
    from db import lodging as L

    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    ids = room_ids(conn, sid)
    f = L.inn_facts(conn, sid)
    A = f["private_free"][0]
    room_a = ids[A]
    day = datetime.date(1066, 3, 10).toordinal() * 1440
    night, noon = day + 23 * 60, day + 12 * 60
    t0, t1 = day + 20 * 60, day + 1440 + 12 * 60
    # somebody with no bond to the renter
    other = None
    for (cid,) in ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                                "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 40"):
        bonded = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:IS_LOVER|CONCUBINE_OF|MARRIED_TO]-"
                               "(b:Character {id: $b}) RETURN count(r)", {"a": cid, "b": pid})
        if not bonded or not bonded[0][0]:
            other = cid
            break
    check("L10 a stranger to the renter exists", other is not None)
    hall = ids["Taproom"]

    def verdict(who, at, locs):
        return dl.door_verdict(conn, {"id": who}, room_a, at, locations=locs, from_room=hall)

    # THE LAW SINCE inn-arrival W2a (keys are items, db/keys.py): a guest
    # chamber's door carries an iron lock (poi_generator; the boot migration on
    # an older world), turned only while a lease covers the room; the renter is
    # handed its key; the lock — not the night-bar — governs it.
    from db import keys as K
    for (kid_,) in ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                                 "WHERE i.bonus = 'key' RETURN i.id", {"c": pid}):
        K.take(conn, kid_)                 # a clean hand: keys an earlier block was handed
    door_a = K.chamber_door(conn, sid, A)
    landing = door_a[1] if door_a else None
    check("L10 the chamber's door carries an iron lock (locked=true, lock_dc 12)",
          bool(landing) and dl.has_lock(conn, room_a, landing) and int(ph.rows(
              conn, "MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]-(b:LocationNode {id: $b}) "
                    "WHERE e.locked = true RETURN max(e.lock_dc)", {"a": room_a, "b": landing})[0][0] or 0) == 12,
          str(door_a))
    base_night = verdict(other, night, {pid: room_a})
    check("L10 an UNRENTED guest chamber is open to anyone, night or day (the lock is not turned)",
          base_night[0] is True and verdict(other, noon, {pid: room_a})[0] is True, str(base_night))
    rec = L.book(sid, A, pid, [pid], t0, t1, 3, lodging="lord_private")
    morn = day + 1440 + 10 * 60            # the next morning, inside the lease
    inside = {pid: room_a}
    out = {pid: hall}
    v = verdict(other, night, inside)
    check("L10 a RENTED chamber is LOCKED to a stranger, the renter asleep inside (lock, not night_bar)",
          v[0] is False and v[3] == dl.LOCK, str(v))
    check("L10 ...and the knock is allowed (can_knock)", v[2] is True)
    check("L10 ...LOCKED to him with the renter OUT too, night or day",
          verdict(other, night, out)[3] == dl.LOCK and verdict(other, morn, out)[3] == dl.LOCK
          and verdict(other, morn, inside)[3] == dl.LOCK)
    check("L10 before any key is cut the house lets its booked guest in (no booking path locks him out)",
          verdict(pid, night, out)[0] is True)
    issued = K.issue_for_bookings(conn, sid, [rec], t0)
    check("L10 the renter is handed the chamber's key (one, to him, named for the room)",
          len(issued) == 1 and issued[0]["cid"] == pid and issued[0]["minted"]
          and A in issued[0]["label"], str(issued))
    check("L10 the renter's minted key opens it, in or out, night or day",
          verdict(pid, night, out)[0] is True and verdict(pid, morn, out)[0] is True
          and verdict(pid, night, inside)[0] is True)
    check("L10 ...and the stranger is still refused",
          verdict(other, night, inside)[0] is False)
    again = K.issue_for_bookings(conn, sid, [L.book(sid, A, pid, [pid], t0, t1, 3)], t0)   # idempotent
    check("L10 a second issue for the same booking mints no second key",
          len(again) == 1 and not again[0]["minted"] and len(K.keys_of(conn, pid)) == 1, str(again))
    # the party shares the room on ONE key
    mate = "probe_bedfellow"
    L.cancel([b["id"] for b in L.bookings_for(sid, night)])
    L.book(sid, A, pid, [pid, mate], t0, t1, 3)
    check("L10 a bedfellow with no key of her own is refused ALONE (the holder lets her in); "
          "the key-holder passes",
          verdict(mate, night, out)[3] == dl.LOCK and verdict(pid, night, {mate: room_a})[0] is True)
    check("L10 ...and nobody is shut INSIDE a guest chamber: the keyless bedfellow may always leave",
          dl.shut_in(conn, mate, room_a, night, {mate: room_a}) is False
          and dl.door_verdict(conn, {"id": mate}, landing, night, locations={mate: room_a},
                              from_room=room_a)[0] is True)
    # perceptual state follows the lock
    st_in = dl.door_status(conn, landing, room_a, night, locations=inside)
    st_out = dl.door_status(conn, landing, room_a, morn, locations=out)
    check("L10 the door reads LOCKED while rented, the renter in or out (never 'barred')",
          st_in == "locked" and st_out == "locked", f"{st_in} {st_out}")
    # after the lease: open again
    check("L10 once the lease runs out the room is nobody's again (the lock stands open)",
          verdict(other, t1 + 5, {pid: room_a})[0] is True
          and dl.door_status(conn, landing, room_a, t1 + 5, locations=out) != "locked")
    K.return_keys(conn, sid)
    # an owner's ordinary chamber is unaffected by a live ledger
    owned = ph.rows(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.blob CONTAINS 'owner_cids' "
                          "RETURN r.id, r.blob ORDER BY r.id LIMIT 200")
    owned_room = None
    for rid, raw in owned:
        b = json.loads(raw) if raw else {}
        if b.get("room_role") in dl.BARRED_KINDS and [c for c in (b.get("owner_cids") or []) if c]:
            owned_room = (rid, b)
            break
    if owned_room:
        rid, b = owned_room
        owner = [c for c in b["owner_cids"] if c][0]
        stranger = other if other != owner else pid
        L.release_expired(10 ** 9)
        v_clear = dl.door_verdict(conn, {"id": stranger}, rid, night, locations={owner: rid})
        L.book(sid, A, pid, [pid], t0, t1, 3)
        v_live = dl.door_verdict(conn, {"id": stranger}, rid, night, locations={owner: rid})
        check("L10 an owner's own chamber reads EXACTLY as before while a lease is live elsewhere",
              v_clear == v_live, f"{v_clear} vs {v_live}")
        check("L10 ...and an owner-less ledger entry never makes a non-guest room anybody's",
              dl._with_renters(conn, rid, "x", b.get("room_role"), [owner], night)
              == ([owner] if b.get("room_role") != "guest_chamber" else dl._with_renters(
                  conn, rid, "x", "guest_chamber", [owner], night)))
    else:
        print("NOTE: no owned chamber in this world copy; the owner regression is covered by L10's "
              "unrented-room case")
    L.release_expired(10 ** 9)


# ---------------------------------------------------------------------------
# L11 — the bed refusal and the /api/room flags
# ---------------------------------------------------------------------------

def run_bed(conn, fx):
    import travel_api as ta
    from db import lodging as L

    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    ids = room_ids(conn, sid)
    f = L.inn_facts(conn, sid)
    A = f["private_free"][0]
    now = L.now_abs(conn)
    t1 = L.lease_end(now)
    check("L11 an unrented guest chamber refuses the bed: 'Take a room first'",
          "Take a room first" in (L.sleep_refusal(conn, pid, ids[A]) or ""))
    check("L11 the unrented loft refuses it too",
          "Take a room first" in (L.sleep_refusal(conn, pid, ids[L.LOFT_NAME]) or ""))
    check("L11 the keeper's chamber, the taproom and the stairs are not rooms for rent: no refusal",
          all(L.sleep_refusal(conn, pid, ids[n]) is None for n in ("Keeper's Chamber", "Taproom")
              if n in ids))
    L.book(sid, A, pid, [pid], now - 10, t1, 3)
    check("L11 the chamber, once rented, allows it", L.sleep_refusal(conn, pid, ids[A]) is None)
    check("L11 ...but another unrented room of the same house still refuses",
          L.sleep_refusal(conn, pid, ids[L.LOFT_NAME]) is not None)
    # bug inbox 11-12: he lay down in the WRONG chamber and was told to take a
    # room he had already paid for. The refusal names the one he holds.
    wrong = L.sleep_refusal(conn, pid, ids[L.LOFT_NAME]) or ""
    check("L11b the wrong room's refusal names the room he holds (not 'Take a room first')",
          "not your room" in wrong and A in wrong and "Take a room first" not in wrong, wrong)
    rc = L.room_context(conn, pid, ids[L.LOFT_NAME])
    check("L11b /api/room's flags carry the room he holds",
          (rc.get("here") or {}).get("yours") == [A]
          and [y["name"] for y in (rc.get("venue") or {}).get("yours") or []] == [A], str(rc.get("here")))
    other_room = next((n for n in f["private_free"] if n != A), None)
    if other_room:
        check("L11 a chamber rented by SOMEONE ELSE refuses the lord",
              (L.book(sid, other_room, "probe_stranger", ["probe_stranger"], now - 10, t1, 3) is not None)
              and L.sleep_refusal(conn, pid, ids[other_room]) is not None)
    L.book(sid, L.LOFT_NAME, pid, [pid], now - 10, t1, 1)
    check("L11 a bed in the loft, once rented, allows it", L.sleep_refusal(conn, pid, ids[L.LOFT_NAME]) is None)
    check("L11 after the lease the refusal comes back",
          L.sleep_refusal(conn, pid, ids[A], at_min=t1 + 5) is not None)

    ctx = L.room_context(conn, pid, ids[A], now)
    check("L11 the /api/room payload: venue {structure_id, kind, sign_name} and per-room flags",
          ctx["venue"]["structure_id"] == sid and ctx["venue"]["kind"] == "coaching_inn"
          and ctx["venue"]["sign_name"] and ctx["venue"]["rooms"][ids[A]]["rented_by_player"] is True
          and ctx["venue"]["rooms"][ids[A]]["is_inn_bed_room"] is True
          and ctx["venue"]["rooms"][ids[L.LOFT_NAME]]["is_inn_bed_room"] is True
          and "Taproom" not in {r["name"] for r in ctx["venue"]["rooms"].values()}
          and {k: ctx["here"].get(k) for k in ("is_inn_bed_room", "rented_by_player")}
          == {"is_inn_bed_room": True, "rented_by_player": True}, str(ctx["here"]))
    ctx_t = L.room_context(conn, pid, ids["Taproom"], now)
    check("L11 the taproom: a venue, but not a bed room", ctx_t["venue"] is not None
          and {k: ctx_t["here"].get(k) for k in ("is_inn_bed_room", "rented_by_player")}
          == {"is_inn_bed_room": False, "rented_by_player": False})

    # castle, camp, the lord's own house: never touched
    fort = ph.world_ids(conn)[1]
    keep_room = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(r:LocationNode) "
                              "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort})
    check("L11 the castle: no venue, no flags, no refusal",
          keep_room and L.room_context(conn, pid, keep_room[0][0], now) == {"venue": None, "here": None}
          and L.sleep_refusal(conn, pid, keep_room[0][0]) is None)
    guest_castle = ph.rows(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.blob CONTAINS 'guest_chamber' "
                                 "RETURN r.id, r.name ORDER BY r.id LIMIT 60")
    from db import venues
    castle_guests = [rid for rid, _nm in guest_castle
                     if venues.venue_of(conn, L.structure_of_room(conn, rid)) is None]
    refused = [rid for rid in castle_guests if L.sleep_refusal(conn, pid, rid, now) is not None]
    check("L11 a CASTLE guest chamber (the same role, no inn) is never refused",
          len(castle_guests) >= 1 and not refused, f"{len(castle_guests)} candidates, refused {refused[:3]}")
    inn_guests = [rid for rid, _nm in guest_castle
                  if venues.venue_of(conn, L.structure_of_room(conn, rid)) is not None]
    check("L11 ...while every guest chamber of an INN in this world is refused until rented",
          len(inn_guests) >= 1 and all(L.sleep_refusal(conn, pid, rid, now) for rid in inn_guests
                                       if L.structure_of_room(conn, rid) != sid),
          f"{len(inn_guests)} inn chambers")
    ta.ensure_camp(conn)
    check("L11 the roadside camp: never refused",
          L.sleep_refusal(conn, pid, ta.CAMP_ROOM_ID) is None
          and L.room_context(conn, pid, ta.CAMP_ROOM_ID, now) == {"venue": None, "here": None})
    check("L11 outdoors / no room / a missing room: nothing", L.sleep_refusal(conn, pid, None) is None
          and L.sleep_refusal(conn, pid, "no_such_room") is None
          and L.sleep_refusal(conn, pid, fx.county) is None)

    # the server wires it, BEFORE the try whose except would re-brand it a 500
    src = open(os.path.join(_BACKEND, "main.py"), encoding="utf-8").read()
    i = src.index("def post_end_scene(")
    j = src.index("try:", i)
    k = src.index("_inn_sleep_refusal()", i)
    check("L11 /api/end-scene calls the refusal before its try, as a 409 'take_a_room'",
          k < j and '"take_a_room"' in src[i:j] and "status_code=409" in src[i:j]
          and "not (req and req.forced)" in src[i:j])
    check("L11 a forced rest (a collapse) is exempt: EndSceneRequest.forced exists",
          "forced: bool = False" in src[src.index("class EndSceneRequest"):i])
    L.release_expired(10 ** 9)


# ---------------------------------------------------------------------------
# L12 — company at the counter (company_here, rent_at_counter, booked_room_of)
# ---------------------------------------------------------------------------

def run_company_counter(conn, fx, locations):
    from db import lodging as L
    from db import purse
    from db import venues

    pid, sid = fx.pid, fx.inn_a
    L.release_expired(10 ** 9)
    ids = room_ids(conn, sid)
    f = L.inn_facts(conn, sid)
    u = L.unit_prices(conn, sid, venues.PROFILES["coaching_inn"]["grade_mult"])

    souls = commoner_souls(conn, pid, 3)
    check("L12 household souls exist for the company fixture", len(souls) >= 3)
    if len(souls) < 3:
        return
    c1, c2, c3 = souls[0], souls[1], souls[2]   # sorted: c1 < c2 < c3
    left_locs = {c: _put_player_at(conn, c, sid) for c in (c1, c2, c3)}
    try:
        # No standalone writer helper exists for GameState.last_trip (tick_engine._player_arrival
        # writes it directly with SET g.last_trip = $t); write it the same way on the copy.
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
            "trip_id": "probe_trip_order", "from": fx.county, "to": sid, "mode": "horse",
            "companions": [c3, c1], "knights": [c2], "guards": [],
        })})
        check("L1 company_here orders companions first, then knights, then guards (each group sorted by id)",
              L.company_here(conn, pid, sid) == [c1, c3, c2], str(L.company_here(conn, pid, sid)))

        # Anchor two household souls (c2 as companion, c1 as guard; c1 < c2 so group order is [c2, c1]).
        _put_player_at(conn, c3, left_locs[c3] or fx.county)
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
            "trip_id": "probe_trip_inn", "from": fx.county, "to": sid, "mode": "horse",
            "companions": [c2], "knights": [], "guards": [c1],
        })})
        check("L1 company_here lists the two anchored souls in stated order, and is empty for an inn in another place",
              L.company_here(conn, pid, sid) == [c2, c1]
              and L.company_here(conn, pid, fx.inn_b) == [],
              f"here={L.company_here(conn, pid, sid)} other={L.company_here(conn, pid, fx.inn_b)}")

        # Also verify settlement containment when a settlement inn was planted in run_halts
        halt_parent = ph.rows(
            conn, "MATCH (v:LocationNode)-[:CONTAINS]->(s:LocationNode {id: 'probe_halt_coach'}) "
                  "RETURN v.id ORDER BY v.id LIMIT 1")
        if halt_parent:
            vid = halt_parent[0][0]
            _put_player_at(conn, c1, vid)
            _put_player_at(conn, c2, vid)
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
                "trip_id": "probe_trip_town", "from": fx.county, "to": vid, "mode": "horse",
                "companions": [c2], "knights": [], "guards": [c1],
            })})
            check("L1 company_here walks CONTAINS upward to the Settlement / Village and is empty elsewhere",
                  L.company_here(conn, pid, "probe_halt_coach") == [c2, c1]
                  and L.company_here(conn, pid, sid) == [])
            _put_player_at(conn, c1, sid)
            _put_player_at(conn, c2, sid)
            conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
                "trip_id": "probe_trip_inn", "from": fx.county, "to": sid, "mode": "horse",
                "companions": [c2], "knights": [], "guards": [c1],
            })})

        # L2 & L3: renting "lord_private" books the lord's chamber AND a loft bed for each of the company;
        # purse and till conserve coin for all heads.
        locations[pid] = ids["Taproom"]
        L._open_shop(conn, sid)
        set_gold(conn, pid, 4000)
        lord_before = purse.balance(conn, (purse.CHAR, pid))
        till_before = purse.balance(conn, (purse.TILL, sid))
        res = L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations)
        now = L.now_abs(conn)
        live = L.bookings_for(sid, now)
        housed_all = [c for b in live for c in (b.get("party") or [])]
        chamber = res.get("room", {}).get("name")
        check("L2 renting 'lord_private' books the lord's chamber and a loft bed for each of the company",
              res.get("ok") is True and res.get("party") == [pid, c2, c1] and res.get("heads") == 3
              and chamber in f["private_free"] and set(housed_all) == {pid, c2, c1}
              and L.occupants_of(sid, chamber, now) == [pid]
              and L.occupants_of(sid, L.LOFT_NAME, now) == [c2, c1],
              f"res={res} live={live}")
        check("L2 booked_room_of finds the lord's chamber and each company member's loft bed",
              L.booked_room_of(conn, pid, now) == (sid, chamber)
              and L.booked_room_of(conn, c2, now) == (sid, L.LOFT_NAME)
              and L.booked_room_of(conn, c1, now) == (sid, L.LOFT_NAME)
              and L.booked_room_of(conn, "no_such_soul", now) is None)

        want_all = u["room_private"] + 2 * u["bed_loft"]
        lord_after = purse.balance(conn, (purse.CHAR, pid))
        till_after = purse.balance(conn, (purse.TILL, sid))
        check("L3 the lord's purse fell by the price for all heads and the till rose by the same (coin conserved)",
              res.get("paid") == want_all
              and lord_before - lord_after == want_all
              and till_after - till_before == want_all
              and lord_before + till_before == lord_after + till_after,
              f"paid={res.get('paid')} want={want_all} lord={lord_before}->{lord_after} till={till_before}->{till_after}")

        # L4: short purse follows the halt's rule (degrades to loft when loft is affordable; refuses when even loft is not)
        L.release_expired(10 ** 9)
        loft_all = 3 * u["bed_loft"]
        set_gold(conn, pid, loft_all)
        res_deg = L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations)
        now = L.now_abs(conn)
        check("L4 a purse short of chamber+loft but able to pay the loft for all degrades to 'loft'",
              res_deg.get("ok") is True and res_deg.get("applied") == "loft"
              and res_deg.get("paid") == loft_all and gold_of(conn, pid) == 0
              and all(L.booked_room_of(conn, c, now) == (sid, L.LOFT_NAME) for c in (pid, c2, c1)),
              f"{res_deg}")

        L.release_expired(10 ** 9)
        short_gold = 2 * u["bed_loft"]      # enough for two loft beds, not three
        set_gold(conn, pid, short_gold)
        till_short0 = purse.balance(conn, (purse.TILL, sid))
        res_ref = L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations)
        now = L.now_abs(conn)
        check("L4 a purse too small for everyone is refused (402) and no cid is in an unpaid booking",
              res_ref.get("ok") is False and res_ref.get("code") == 402
              and L.bookings_for(sid, now) == []
              and all(L.booked_room_of(conn, c, now) is None for c in (pid, c2, c1))
              and gold_of(conn, pid) == short_gold
              and purse.balance(conn, (purse.TILL, sid)) == till_short0,
              f"{res_ref} bookings={L.bookings_for(sid, now)}")

        # L5: no company behaves as before (one head, the old price)
        L.release_expired(10 ** 9)
        conn.execute("MATCH (g:GameState) SET g.last_trip = ''")
        set_gold(conn, pid, 4000)
        till_solo0 = purse.balance(conn, (purse.TILL, sid))
        res_solo = L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations)
        now = L.now_abs(conn)
        check("L5 renting with no company books one head at the old single-head price",
              L.company_here(conn, pid, sid) == []
              and res_solo.get("ok") is True and res_solo.get("party") == [pid] and res_solo.get("heads") == 1
              and res_solo.get("paid") == u["room_private"]
              and gold_of(conn, pid) == 4000 - u["room_private"]
              and purse.balance(conn, (purse.TILL, sid)) - till_solo0 == u["room_private"]
              and L.booked_room_of(conn, pid, now) == (sid, res_solo["room"]["name"])
              and L.booked_room_of(conn, c1, now) is None
              and L.booked_room_of(conn, c2, now) is None,
              f"{res_solo}")

        # ---- RV — review 2026-11-10 (second room_name rental, booked_room_of, company_at_liberty) ----
        L.release_expired(10 ** 9)
        conn.execute("MATCH (g:GameState) SET g.last_trip = $t", {"t": json.dumps({
            "trip_id": "probe_trip_inn", "from": fx.county, "to": sid, "mode": "horse",
            "companions": [c2], "knights": [], "guards": [c1],
        })})
        set_gold(conn, pid, 4000)
        f_rv = L.inn_facts(conn, sid)
        rv_chamber = f_rv["private_free"][0] if f_rv["private_free"] else L.BEST_NAME
        rv_want = u["room_private"] if rv_chamber != L.BEST_NAME else u["room_best"]
        res_rv_loft = L.rent_at_counter(conn, pid, sid, room_name=L.LOFT_NAME, locations=locations)
        purse_mid = purse.balance(conn, (purse.CHAR, pid))
        gold_mid = gold_of(conn, pid)
        res_rv_ch = L.rent_at_counter(conn, pid, sid, room_name=rv_chamber, locations=locations)
        purse_after = purse.balance(conn, (purse.CHAR, pid))
        gold_after = gold_of(conn, pid)
        # (inn-arrival W1) he MOVES up: the loft bed he leaves is credited against the chamber
        rv_delta = max(0, rv_want - u["bed_loft"])
        check("RV1 renting a chamber by room_name after renting the loft charges the chamber less the loft bed he left",
              res_rv_loft.get("ok") is True and res_rv_ch.get("ok") is True
              and res_rv_ch.get("paid") == rv_delta
              and purse_mid - purse_after == rv_delta
              and gold_mid - gold_after == rv_delta,
              f"loft={res_rv_loft} ch={res_rv_ch} want={rv_delta} purse={purse_mid}->{purse_after}")

        now = L.now_abs(conn)
        live_rv = L.bookings_for(sid, now)
        comp_counts = {c: sum(1 for b in live_rv if c in (b.get("party") or [])) for c in (c2, c1)}
        check("RV2 each company member is in the party of one live booking; returned party holds lord and company",
              comp_counts == {c2: 1, c1: 1}
              and res_rv_ch.get("party") == [pid, c2, c1]
              and res_rv_ch.get("heads") == len(res_rv_ch.get("party") or []) == 3,
              f"counts={comp_counts} party={res_rv_ch.get('party')} heads={res_rv_ch.get('heads')} live={live_rv}")

        check("RV3 booked_room_of returns the chamber (latest) for the lord and the loft for each company member",
              L.booked_room_of(conn, pid) == (sid, rv_chamber)
              and L.booked_room_of(conn, c2) == (sid, L.LOFT_NAME)
              and L.booked_room_of(conn, c1) == (sid, L.LOFT_NAME),
              f"lord={L.booked_room_of(conn, pid)} c2={L.booked_room_of(conn, c2)} c1={L.booked_room_of(conn, c1)}")

        L.release_expired(10 ** 9)
        set_gold(conn, pid, 4000)
        res_rv_fresh = L.rent_at_counter(conn, pid, sid, room_name=rv_chamber, locations=locations)
        now = L.now_abs(conn)
        loft_bks = [b for b in L.bookings_for(sid, now) if b.get("room_name") == L.LOFT_NAME]
        check("RV4 a fresh evening's first chamber rental by room_name charges and books loft beds for unhoused company",
              res_rv_fresh.get("ok") is True
              and res_rv_fresh.get("paid") == rv_want + 2 * u["bed_loft"]
              and len(loft_bks) == 1
              and c2 in (loft_bks[0].get("party") or []) and c1 in (loft_bks[0].get("party") or []),
              f"res={res_rv_fresh} loft_bks={loft_bks}")

        from db import justice_engine as je
        je.ensure_schema(conn)
        try:
            conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 10", {"c": c2})
            gaoled_out = L.company_here(conn, pid, sid)
            conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": c2})
            gaoled_back = L.company_here(conn, pid, sid)
            now = L.now_abs(conn)
            conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = $m", {"c": c2, "m": now + 600})
            stocks_out = L.company_here(conn, pid, sid)
            conn.execute("MATCH (c:Character {id: $c}) SET c.stocks_until_min = 0", {"c": c2})
            stocks_back = L.company_here(conn, pid, sid)
        finally:
            conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0, c.stocks_until_min = 0", {"c": c2})
        check("RV5 company_here leaves out a gaoled or stocked company member and restores her when cleared",
              gaoled_out == [c1] and gaoled_back == [c2, c1]
              and stocks_out == [c1] and stocks_back == [c2, c1],
              f"gaoled={gaoled_out}->{gaoled_back} stocks={stocks_out}->{stocks_back}")
    finally:
        L.release_expired(10 ** 9)
        conn.execute("MATCH (g:GameState) SET g.last_trip = ''")
        locations.pop(pid, None)
        for c, prev in left_locs.items():
            if prev:
                _put_player_at(conn, c, prev)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def main():
    work = tempfile.mkdtemp(prefix="lodging_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        run_pure()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "lodging_probe"))
            ph.assert_single_identity()
            locations = ph.wire(conn)
            import player_api
            import tick_engine
            import travel_api as ta
            from db.travel_routing import RouteEngine
            engine = RouteEngine(conn)
            player_api.configure(conn, engine, get_room=locations.get,
                                 set_room=locations.__setitem__)
            ta.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
            fx = build_fixture(conn)
            candidates = sorted(nid for nid, loc in engine.locations.items()
                                if loc.get("type") in ("Settlement", "Village") and nid in engine.G)
            run_prices_and_ledger(conn, fx)
            home_before = _ride_from_the_road_network(conn, engine, fx.pid)
            try:
                run_planner(conn, fx, ta, tick_engine, engine, candidates)
            finally:
                _put_player_at(conn, fx.pid, home_before)
            run_arrival(conn, fx, ta, tick_engine, engine, candidates)
            run_change(conn, fx, ta, tick_engine, engine, candidates)
            run_halts(conn, fx)
            run_counter(conn, fx, locations)
            run_doors(conn, fx)
            run_bed(conn, fx)
            run_company_counter(conn, fx, locations)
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
