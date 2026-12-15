"""EDIT ROUTE offline probe (playtest 2026-09-23): a detour decided at a
night's halt, without a second muster.

The user: "It would also be nice to be able to add a detour halfway through,
maybe an edit route button which takes you to the plan route screen again,
just without the need to muster afterwards."

Covered, on a pristine world copy, through the real endpoints called as
functions (no HTTP, no LLM):

  * a real plan is confirmed (/api/travel/plan/confirm) and ridden out the
    way set-out registers it, then HALTED at its first night — once at a
    CAMP (not a road-graph node: the new road starts at the node nearest the
    camp) and once at an inn or settlement when the first night offers one;
  * the amend refuses a party still riding (409) and a destination that IS
    tonight's halt (422);
  * the amend preview (/api/travel/plan/amend/preview) builds the road from
    tonight's halt, and the amend (/api/travel/plan/amend) splices it in:
    the destination and the legs ahead change; party, guards, provisions,
    trip_id, mode, leg_index, tonight's leg and the evening's seating stay;
    no pending trip is resurrected; the road's fractions stay continuous and
    the halt does not move on the map;
  * the world map's feed (/api/travel/live_route) carries the new road, and a
    caller holding its rev gets only the moving parts;
  * /api/travel/continue then rides the NEW first leg.

NO_LLM only.
"""
import math
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" — {detail}" if detail else ""))


def _status_of(fn, *a, **kw):
    """(status_code, detail) of an HTTPException, or (200, result)."""
    from fastapi import HTTPException
    try:
        return 200, fn(*a, **kw)
    except HTTPException as e:
        return e.status_code, e.detail


def _near(a, b, tol=0.05):
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _plan_for(ta, target_id, stops=None, guards=0):
    """_build_plan for a horse ride out of the seat, or None when refused."""
    code, plan = _status_of(ta._build_plan, ta.PlanBody(
        target_id=target_id, mode="horse", guards=guards,
        provision_days=3, stops=stops))
    if code != 200 or plan.get("trivial") or plan.get("errors"):
        return None
    return plan


def _find_long_target(ta, candidates, min_legs=3):
    """The first candidate (id order) whose road from the seat runs at least
    `min_legs` days — night 1 must leave road still to change."""
    for cid in candidates:
        plan = _plan_for(ta, cid)
        if plan and len(plan["legs"]) >= min_legs:
            return cid, plan
    return None, None


def _reset(ta, tick_engine):
    tick_engine._save_journeys([])
    ta._save_pending(None)


def _ride_out(conn, ta, tick_engine, pid, target_id, stops, guards, companion):
    """Confirm a plan and register it the way set-out does. Returns the live row."""
    ph.set_clock(conn, 480)
    code, res = _status_of(ta.plan_confirm, ta.PlanBody(
        target_id=target_id, mode="horse", guards=guards, provision_days=3,
        stops=stops, depart="asap"))
    if code != 200:
        check(f"confirm {target_id}", False, f"{code} {res}")
        return None
    p = ta._load_pending()
    row = p["row"]
    if companion:
        # A companion who answered yes (set-out's answer pass is not the
        # subject here): he must still ride after the road is changed.
        row["party"]["companions"] = [companion]
    tick_engine.register_journey(row)
    ta._save_pending(None)   # what travel_set_out does after registering
    return ta._player_journey()


def _halt_at_night_one(tick_engine, ta, j):
    """Hold the party at its first night exactly as advance_party leaves it:
    riding minutes at the leg's end, state at_stop, leg_index on the leg."""
    j["minutes_done"] = j["itinerary"][0]["m1"]
    j["leg_index"] = 0
    j["state"] = "at_stop"
    j["delay_min"] = 0
    tick_engine.register_journey(j)
    return ta._player_journey()


def run_case(conn, engine, ta, tick_engine, pid, label, target_a, stops,
             candidates, guards, companion):
    from position_model import road_point_at
    from db import journey_runtime as jr

    _reset(ta, tick_engine)
    j = _ride_out(conn, ta, tick_engine, pid, target_a, stops, guards, companion)
    if not j:
        return
    check(f"{label}: the ride-out is a live v2 journey with no pending trip",
          j.get("v") == 2 and ta._load_pending() is None)

    # Mid-ride, the road cannot be changed.
    code, detail = _status_of(ta.plan_amend_preview, ta.AmendBody(target_id=target_a))
    check(f"{label}: amend while riding is refused (409)", code == 409,
          f"{code} {detail}")

    j = _halt_at_night_one(tick_engine, ta, j)
    halt = j["itinerary"][0]["stop"]
    check(f"{label}: night one is a {halt.get('type')}",
          halt.get("type") in ("camp", "inn", "settlement"), str(halt))
    ph.set_clock(conn, 19 * 60)
    stop_info = ta.travel_stop()     # the evening is seated (stash + rooms)
    j = ta._player_journey()
    before = {k: j.get(k) for k in ("trip_id", "mode", "from", "provisions",
                                    "provision_cap", "tier", "leg_index")}
    before_party = {k: list((j.get("party") or {}).get(k) or [])
                    for k in ("companions", "guards")}
    before_leader = (j.get("party") or {}).get("leader")
    stash_before = dict(j.get("stash_rooms") or {})
    old_path = [list(p) for p in j["path"]]
    old_leg0 = dict(j["itinerary"][0])
    old_halt_pt = road_point_at(old_path, old_leg0["f1"])
    check(f"{label}: the evening seated the party (stash recorded)",
          bool(stash_before) and bool(stop_info.get("present")))

    origin = ta._amend_origin(j, halt)
    check(f"{label}: tonight's halt resolves to a routable origin",
          origin is not None and origin in engine.locations, str(origin))
    if halt.get("type") == "camp":
        check(f"{label}: a camp routes from a ROAD-GRAPH node", origin in engine.G)
    else:
        check(f"{label}: an inn/settlement routes from its own poi",
              origin == halt.get("poi_id"), f"{origin} vs {halt.get('poi_id')}")

    code, detail = _status_of(ta.plan_amend_preview, ta.AmendBody(target_id=origin))
    check(f"{label}: amend to tonight's own halt is refused (422)", code == 422,
          f"{code} {detail}")

    # Edit route OPENS on the road the party is already on (look bench,
    # 2026-09-23: re-routing the same destination from a camp's nearest node
    # was a different road, and "Take this road" with nothing changed took it).
    code, cur = _status_of(ta.plan_amend_current)
    check(f"{label}: the current road answers", code == 200, f"{code} {cur}")
    if code != 200:
        return
    j_now = ta._player_journey()
    ahead_now = j_now["itinerary"][1:]
    check(f"{label}: the current road is the journey's own days after tonight's",
          cur["amend"]["current"] is True and cur["plan_token"] is None and cur["ok"]
          and len(cur["legs"]) == len(ahead_now)
          and all(c["stop"] == a["stop"] and c["choice"] == a.get("choice")
                  for c, a in zip(cur["legs"], ahead_now))
          and [c["leg"] for c in cur["legs"]] == list(range(1, len(ahead_now) + 1))
          and cur["target"]["id"] == target_a and cur["eta"]["days"] == len(cur["legs"]),
          f"{[c['stop'].get('type') for c in cur['legs']]} vs "
          f"{[a['stop'].get('type') for a in ahead_now]}")
    check(f"{label}: tonight is day 1 of the journey; the road starts at the halt",
          cur["amend"]["day"] == 1 and abs(cur["legs"][0]["f0"]) < 1e-6
          and abs(cur["legs"][-1]["f1"] - 1.0) < 1e-6
          and _near(cur["path"][0], old_halt_pt, 0.05)
          and _near(cur["path"][-1], road_point_at(old_path, 1.0), 0.05),
          f"day={cur['amend']['day']} f0={cur['legs'][0]['f0']} "
          f"{cur['path'][0]} vs {old_halt_pt}")
    check(f"{label}: the current road's minutes run from tonight's end",
          abs(cur["legs"][0]["minutes"] - round(ahead_now[0]["m1"] - ahead_now[0]["m0"])) <= 1
          and all(a.get("minute", 0) >= -0.05 for l in cur["legs"] for a in l["alternatives"]))
    check(f"{label}: reading the current road changes nothing",
          ta._player_journey() == j_now)
    check(f"{label}: the journey keeps the road preference it was planned with",
          j_now.get("route_pref") == "fastest" and cur["route_pref"] == "fastest"
          and cur["via"] is None, f"{j_now.get('route_pref')} {cur['route_pref']}")

    # A new destination: the first candidate that is not the old one, not
    # tonight's halt, and has a real road from here.
    target_b, prev = None, None
    for cid in candidates:
        if cid in (target_a, origin, halt.get("poi_id")):
            continue
        code, pv = _status_of(ta.plan_amend_preview, ta.AmendBody(target_id=cid))
        if code == 200 and pv.get("ok") and len(pv.get("legs") or []) >= 1:
            target_b, prev = cid, pv
            break
    check(f"{label}: an amend preview finds a new road", target_b is not None)
    if not target_b:
        return
    check(f"{label}: the preview is the planner's shape (path, legs, eta, token)",
          len(prev["path"]) >= 2 and prev["eta"]["days"] == len(prev["legs"])
          and prev["plan_token"] and prev["amend"]["origin"]["id"] == origin)
    check(f"{label}: the preview charges nothing and packs nothing new",
          prev["provisions"]["cost_gold"] == 0
          and prev["provisions"]["packed"] == before["provisions"])
    check(f"{label}: the preview's first day starts at tonight's halt",
          abs(prev["legs"][0]["f0"] or 0.0) < 1e-9)

    gold_before = ta._pa()._player()[2] or 0
    code, res = _status_of(ta.plan_amend, ta.AmendBody(
        target_id=target_b, plan_token=prev["plan_token"]))
    check(f"{label}: the amend lands", code == 200 and res.get("ok"), f"{code} {res}")
    if code != 200:
        return
    j2 = ta._player_journey()
    legs = j2["itinerary"]
    new = legs[1:]

    # -- the road changed ---------------------------------------------------
    check(f"{label}: the destination changed", j2["to"] == target_b != target_a)
    check(f"{label}: the days ahead are the preview's days",
          len(new) == len(prev["legs"])
          and all(n["stop"].get("type") == p["stop"].get("type")
                  and n["stop"].get("name") == p["stop"].get("name")
                  for n, p in zip(new, prev["legs"])),
          f"{[l['stop'].get('type') for l in new]} vs "
          f"{[l['stop'].get('type') for l in prev['legs']]}")
    check(f"{label}: the new days are numbered on from tonight's",
          [l["leg"] for l in legs] == list(range(1, len(legs) + 1)))
    check(f"{label}: riding minutes continue without a jump",
          abs(new[0]["m0"] - old_leg0["m1"]) < 0.05
          and all(abs(a["m1"] - b["m0"]) < 0.05 for a, b in zip(legs, legs[1:]))
          and j2["minutes_total"] == int(round(legs[-1]["m1"])))
    fr = [(l["f0"], l["f1"]) for l in legs]
    check(f"{label}: fractions are continuous and end at 1",
          all(a[1] <= b[0] + 1e-5 and a[0] <= a[1] + 1e-5 for a, b in zip(fr, fr[1:]))
          and abs(fr[1][0] - fr[0][1]) < 1e-5 and legs[-1]["f1"] == 1.0, str(fr))
    check(f"{label}: tonight's halt did not move on the map",
          _near(road_point_at(j2["path"], legs[0]["f1"]), old_halt_pt, 0.05),
          f"{road_point_at(j2['path'], legs[0]['f1'])} vs {old_halt_pt}")
    check(f"{label}: the road ridden is kept as the path's start",
          _near(j2["path"][0], old_path[0], 1e-6))
    check(f"{label}: the path ends where the new road ends",
          _near(road_point_at(j2["path"], 1.0), prev["path"][-1], 0.05))

    # -- what must not change -----------------------------------------------
    after = {k: j2.get(k) for k in before}
    check(f"{label}: trip_id, mode, origin, provisions, tier, leg_index kept",
          after == before, f"{before} -> {after}")
    check(f"{label}: the party (leader, companions, guards) is kept",
          (j2.get("party") or {}).get("leader") == before_leader
          and {k: list((j2.get("party") or {}).get(k) or []) for k in before_party}
          == before_party
          and (not guards or len(before_party["guards"]) == guards))
    check(f"{label}: tonight's leg is untouched (stop, minutes, hard)",
          legs[0]["stop"] == old_leg0["stop"] and legs[0]["m1"] == old_leg0["m1"]
          and legs[0].get("hard") == old_leg0.get("hard"))
    check(f"{label}: still halted, riding minutes at tonight's end",
          j2["state"] == "at_stop" and abs(j2["minutes_done"] - old_leg0["m1"]) < 0.05
          and jr.current_stop(j2) == old_leg0["stop"])
    check(f"{label}: the evening's seating is untouched",
          dict(j2.get("stash_rooms") or {}) == stash_before)
    check(f"{label}: no pending trip was resurrected", ta._load_pending() is None)
    check(f"{label}: nothing was charged",
          (ta._pa()._player()[2] or 0) == gold_before)

    # -- the world map's feed -------------------------------------------------
    st = ta.travel_status()["journey"]
    check(f"{label}: travel status names the new destination",
          st["to"] == target_b and abs(st["frac"] - legs[0]["f1"]) < 1e-6)
    r = ta.travel_route()["route"]
    check(f"{label}: the map's route carries the road, days and the party",
          r and len(r["path"]) >= 2 and len(r["legs"]) == len(legs)
          and abs(r["frac"] - legs[0]["f1"]) < 1e-6 and r["to"]["id"] == target_b
          and len(r["path"]) <= 400)
    r2 = ta.travel_route(since=r["rev"])["route"]
    check(f"{label}: an unchanged road is not re-sent",
          r2["rev"] == r["rev"] and "path" not in r2 and "legs" not in r2
          and abs(r2["frac"] - r["frac"]) < 1e-9)

    # -- dawn: the NEW first leg is ridden -----------------------------------
    code, cont = _status_of(ta.travel_continue, ta.ContinueBody())
    check(f"{label}: /continue at dawn works", code == 200, f"{code} {cont}")
    if code != 200:
        return
    j3 = ta._player_journey()
    check(f"{label}: continue steps onto the new first leg",
          j3["leg_index"] == 1 and j3["state"] == "riding"
          and j3["itinerary"][1]["stop"] == new[0]["stop"]
          and not j3.get("stash_rooms"))
    events = []
    clock = 19 * 60
    stride = float(j3.get("delay_min") or 0) + 150
    jr.advance_party(j3, stride, events, int(clock + stride) % 1440)
    leg1 = j3["itinerary"][1]
    f = jr.party_frac(j3)
    check(f"{label}: the party rides the new road (minutes and fraction in leg 2)",
          leg1["m0"] < j3["minutes_done"] <= leg1["m1"]
          and leg1["f0"] < f <= leg1["f1"] + 1e-6,
          f"md={j3['minutes_done']} m=({leg1['m0']},{leg1['m1']}) "
          f"f={f} f=({leg1['f0']},{leg1['f1']}) state={j3.get('state')}")
    if j3.get("pending_event"):
        check(f"{label}: a road event on the new day is keyed to its new number",
              j3["pending_event"].get("leg") == leg1["leg"])


def run_http_wiring(conn, ta, tick_engine, pid, target_a, candidates):
    """The same three endpoints over HTTP (FastAPI's TestClient on the
    travel router): the routes are registered, the bodies and the `since`
    query parse, and the refusals keep their status codes."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(ta.router)
    client = TestClient(app)

    _reset(ta, tick_engine)
    j = _ride_out(conn, ta, tick_engine, pid, target_a, ["camp"], 0, None)
    if not j:
        return
    r = client.post("/api/travel/plan/amend/preview", json={"target_id": target_a})
    check("http: amend preview while riding answers 409", r.status_code == 409,
          f"{r.status_code} {r.text[:200]}")
    _halt_at_night_one(tick_engine, ta, j)
    ph.set_clock(conn, 19 * 60)

    full = client.get("/api/travel/live_route")
    body = full.json().get("route") if full.status_code == 200 else None
    check("http: GET live_route carries the whole road",
          body is not None and len(body.get("path") or []) >= 2 and body.get("legs"),
          f"{full.status_code} {full.text[:200]}")
    if not body:
        return
    part = client.get("/api/travel/live_route", params={"since": body["rev"]})
    pb = part.json().get("route") or {}
    check("http: GET live_route?since=<rev> sends only the moving parts",
          part.status_code == 200 and "path" not in pb and pb.get("rev") == body["rev"])
    cur = client.get("/api/travel/plan/amend/current")
    cb = cur.json() if cur.status_code == 200 else {}
    check("http: GET amend/current is the road already ridden, with no token",
          cur.status_code == 200 and (cb.get("amend") or {}).get("current") is True
          and cb.get("plan_token") is None and len(cb.get("legs") or []) >= 1,
          f"{cur.status_code} {cur.text[:200]}")

    target_b, prev = None, None
    for cid in candidates:
        if cid == target_a:
            continue
        rp = client.post("/api/travel/plan/amend/preview",
                         json={"target_id": cid, "route_pref": "fastest", "stops": [None],
                               "via": None, "mode": "foot", "companions": ["x"]})
        if rp.status_code == 200 and rp.json().get("ok"):
            target_b, prev = cid, rp.json()
            break
    check("http: an amend preview parses its body (extra planner fields ignored)",
          target_b is not None)
    if not target_b:
        return
    bad = client.post("/api/travel/plan/amend",
                      json={"target_id": target_b, "plan_token": "pt_00000000"})
    check("http: a stale plan token is refused (409)", bad.status_code == 409,
          f"{bad.status_code} {bad.text[:200]}")
    ok = client.post("/api/travel/plan/amend",
                     json={"target_id": target_b, "plan_token": prev["plan_token"]})
    check("http: the amend lands over HTTP",
          ok.status_code == 200 and ok.json().get("journey", {}).get("to") == target_b,
          f"{ok.status_code} {ok.text[:200]}")
    after = client.get("/api/travel/live_route", params={"since": body["rev"]})
    ab = after.json().get("route") or {}
    check("http: a changed road is re-sent to a caller holding the old rev",
          ab.get("rev") != body["rev"] and len(ab.get("path") or []) >= 2
          and (ab.get("to") or {}).get("id") == target_b)


def main():
    work = tempfile.mkdtemp(prefix="journey_amend_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "journey_amend_probe"))
            ph.assert_single_identity()
            locations = ph.wire(conn)
            import player_api
            import tick_engine
            import travel_api as ta
            from db.travel_routing import RouteEngine
            engine = RouteEngine(conn)
            player_api.configure(conn, engine, get_room=locations.get,
                                 set_room=locations.__setitem__)
            ta.configure(conn, engine, set_room=locations.__setitem__,
                         enrich=lambda cid: None)
            pid = ph.world_ids(conn)[0]
            _reset(ta, tick_engine)

            ph.set_clock(conn, 480)   # the hour _ride_out confirms at
            candidates = sorted(nid for nid, loc in engine.locations.items()
                                if loc.get("type") in ("Settlement", "Village")
                                and nid in engine.G)
            target_a, plan_a = _find_long_target(ta, candidates)
            check("a destination three days out exists", target_a is not None)
            if target_a:
                guards = min(2, plan_a["guards_cap"])
                companion = next(
                    (r[0] for r in ph.rows(conn,
                        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                        "AND coalesce(c.is_dead, false) = false "
                        "RETURN c.id ORDER BY c.id LIMIT 1")), None)
                # A CAMP night one: no road-graph node under it.
                run_case(conn, engine, ta, tick_engine, pid, "camp", target_a,
                         ["camp"], candidates, guards, companion)
                # An inn or settlement night one, when the first day offers one.
                alts = [a for a in (plan_a["legs"][0].get("alternatives") or [])
                        if a.get("type") in ("inn", "settlement") and not a.get("hard")]
                if alts:
                    run_case(conn, engine, ta, tick_engine, pid, alts[0]["type"],
                             target_a, [alts[0]["id"]], candidates, guards, companion)
                else:
                    print("NOTE: night one offers no inn or settlement on this world; "
                          "only the camp case ran")
                run_http_wiring(conn, ta, tick_engine, pid, target_a, candidates)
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
