"""TOLL HOUSES offline probe (Atlas epic, phase 4, 2026-09-26).

The user: toll houses on some bridges and on parts of the King's Road; you
pay to pass, like the mountain pass gate; the coin goes to the treasury of
the county the house stands in; "spare the purse" routing avoids them;
richer counties raise more of them and charge more. New worlds only — an
old world keeps its pass gates and behaves exactly as before.

Old worlds have no toll houses, so this probe MINTS them into its own world
copy with the very planner the forge uses (tolls.plan_toll_sites), then
checks, through the real engines and endpoints called as functions (no HTTP,
no LLM):

  * the planner: deterministic, draws nothing from `random`/`np.random`,
    County -> Crossing -> Toll House, a keeper that is a Toll Keeper;
  * the payload: /api/world/overworld lists the houses and the pass gates
    (kind 'pass') and marks coastal towns; the county endpoint shows the
    house under its Crossing, as CountyTier renders lone houses;
  * the road: a route that rides a toll edge is marked at the house's
    minute; a parallel road a few units off is not (no proximity snap);
  * the rate: a richer county's house charges more;
  * passage: paying charges the leader and credits the COUNT-tier treasury
    of that county (never a duchy title that shares the capital); the
    narration is the kind's own; a lord's own toll house never halts him;
    an NPC train autopays and credits;
  * "thrifty" (Spare the purse) avoids a toll where a free road exists and
    survives plan -> preview -> start -> reroll through all five
    travel_api preference checks;
  * the legacy pass gate: its itinerary rows (a frozen copy of the old
    proximity rule) and its charge are unchanged.

PHASE 4b (the keeper parley, 2026-09-26): everyone pays — no rank, no
king's exemption — save in his own lands up the liege chain (a duke in his
duchy, a king in his kingdom, pass gates too); the toll flag a keeper parley
leaves (every dice mapping, stickiness, haggling, "paid" by coin handed over
in the talk with the toll passed on to the treasury and the rest a tip); the
post-parley choices and words for every flag; the fight placeholder (double
or six hours, the lord's opinion -10); the column seated at the bar with the
keeper, halted, never advancing; the keeper's entry reason and the halted
scene's lines. The live LLM parley itself cannot be probed — the flag is
driven with the synthetic rolls and coin the chat turn would hand it.

NO_LLM only.
"""
import json
import math
import os
import random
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
    from fastapi import HTTPException
    try:
        return 200, fn(*a, **kw)
    except HTTPException as e:
        return e.status_code, e.detail


# ---------------------------------------------------------------------------
# Minting toll houses into an old world (probe only)
# ---------------------------------------------------------------------------

def _planner_inputs(conn):
    """Everything plan_toll_sites reads, from the world graph."""
    from db import tolls
    roads = [{"from": a, "to": b, "travel_cost": c, "path": p}
             for a, b, c, p in ph.rows(conn,
                 "MATCH (a:LocationNode)-[r:HAS_ROAD]->(b:LocationNode) "
                 "RETURN a.id, b.id, r.travel_cost, r.path ORDER BY a.id, b.id")]
    rivers = [p for (p,) in ph.rows(conn,
                 "MATCH (a:LocationNode)-[r:HAS_RIVER]->(b:LocationNode) "
                 "RETURN r.path ORDER BY a.id, b.id")]
    counties = [{"id": i, "name": n, "wealth": tolls.county_wealth(b), "polygon": pg,
                 "elevation": e}
                for i, n, b, pg, e in ph.rows(conn,
                    "MATCH (c:LocationNode) WHERE c.type = 'County' "
                    "RETURN c.id, c.name, c.blob, c.polygon, c.elevation ORDER BY c.id")]
    node_county = {x: c for c, x in ph.rows(conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(x:LocationNode) WHERE c.type = 'County' "
        "RETURN c.id, x.id ORDER BY c.id, x.id")}
    node_type = {i: t for i, t in ph.rows(conn,
        "MATCH (n:LocationNode) WHERE NOT n.type IN ['Room', 'Window', 'AssetPoint'] "
        "RETURN n.id, n.type")}
    duchy = {c: d for d, c in ph.rows(conn,
        "MATCH (d:LocationNode)-[:CONTAINS]->(c:LocationNode) "
        "WHERE d.type = 'Duchy' AND c.type = 'County' RETURN d.id, c.id ORDER BY d.id, c.id")}
    kingdom = {d: k for k, d in ph.rows(conn,
        "MATCH (k:LocationNode)-[:CONTAINS]->(d:LocationNode) "
        "WHERE k.type = 'Kingdom' AND d.type = 'Duchy' RETURN k.id, d.id ORDER BY k.id, d.id")}
    return roads, rivers, counties, node_county, node_type, duchy, kingdom


def _insert(conn, nodes, edges):
    # A world forged with the planner (poi_generator) already holds these very nodes -
    # the planner is deterministic - so only what is missing is minted (harness: the
    # probe was written when worlds had no toll houses and died on a duplicate key).
    have = {r[0] for r in ph.rows(conn, "MATCH (l:LocationNode) WHERE l.type IN "
                                        "['Crossing', 'Structure'] RETURN l.id")}
    edges = [e for e in edges if e["to"] not in have]
    nodes = [n for n in nodes if n["id"] not in have]
    for n in nodes:
        conn.execute(
            "CREATE (l:LocationNode {id: $id, name: $name, type: $type, x: $x, y: $y, "
            "elevation: $e, local_x: $lx, local_y: $ly, width: $w, height: $h, z_level: $z, "
            "polygon: '', footprint: '', blob: $blob, visual_buildings: '', visual_roads: ''})",
            {"id": n["id"], "name": n["name"], "type": n["type"],
             "x": float(n["x"]), "y": float(n["y"]), "e": float(n.get("elevation", 0.0)),
             "lx": float(n.get("local_x", 50.0)), "ly": float(n.get("local_y", 50.0)),
             "w": float(n.get("width", 10.0)), "h": float(n.get("height", 10.0)),
             "z": int(n.get("z_level", 0)),
             "blob": json.dumps(n["blob"]) if n.get("blob") else ""})
    for e in edges:
        conn.execute(
            "MATCH (a:LocationNode {id: $f}), (b:LocationNode {id: $t}) "
            "CREATE (a)-[:CONTAINS]->(b)", {"f": e["from"], "t": e["to"]})


def _existing_houses(conn):
    """Toll houses already forged into this world (Structure nodes whose
    blob.toll names a road edge and a non-pass kind), March roads first."""
    from db import tolls
    out = []
    for lid, name, x, y, raw in ph.rows(
        conn,
        "MATCH (l:LocationNode) WHERE l.type = 'Structure' "
        "RETURN l.id, l.name, l.x, l.y, l.blob ORDER BY l.id",
    ):
        if not raw:
            continue
        try:
            blob = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(blob, dict):
            continue
        toll = blob.get("toll") if isinstance(blob.get("toll"), dict) else None
        kind = tolls.toll_kind(name, blob)
        if (kind in ("bridge", "road", "ferry") and toll
                and toll.get("kind") == kind
                and len(toll.get("edge") or []) == 2
                and toll.get("county") and toll.get("per_head")):
            out.append({"id": lid, "name": name, "type": "Structure",
                        "x": float(x or 0.0), "y": float(y or 0.0), "blob": blob})
    out.sort(key=lambda h: (0 if h["blob"]["toll"]["kind"] == "road" else 1, h["id"]))
    return out


def mint(conn):
    """Plan with the forge's planner and insert the result. Returns the
    houses (Structure node dicts)."""
    import numpy as np
    from db import tolls
    inputs = _planner_inputs(conn)

    random.seed(1066)
    np.random.seed(1066)
    r_state, n_state = random.getstate(), np.random.get_state()
    nodes, edges = tolls.plan_toll_sites(*inputs)
    check("planner draws nothing from random or np.random",
          random.getstate() == r_state
          and all((a == b).all() if hasattr(a, "all") else a == b
                  for a, b in zip(np.random.get_state(), n_state)))
    again, _ = tolls.plan_toll_sites(*inputs)
    shuffled = list(inputs)
    shuffled[0] = list(reversed(inputs[0]))
    reordered, _ = tolls.plan_toll_sites(*shuffled)
    check("planner is deterministic (same ids and names, whatever the road order)",
          [(n["id"], n["name"]) for n in nodes] == [(n["id"], n["name"]) for n in again]
          == [(n["id"], n["name"]) for n in reordered])

    houses = [n for n in nodes if n["type"] == "Structure"]
    crossings = {n["id"]: n for n in nodes if n["type"] == "Crossing"}
    parent = {e["to"]: e["from"] for e in edges}
    check("every house stands County -> Crossing -> house",
          houses and all(parent.get(h["id"]) in crossings
                         and parent.get(parent[h["id"]]) == h["blob"]["toll"]["county"]
                         for h in houses), str(len(houses)))
    check("every house is named for its kind and knows its road and rate",
          all(tolls.toll_kind(h["name"]) == h["blob"]["toll"]["kind"]
              and len(h["blob"]["toll"]["edge"]) == 2 and h["blob"]["toll"]["per_head"] >= 1
              and h["blob"].get("charter_subcategory") == "Toll House" for h in houses))
    names = [n["name"] for n in nodes]
    check("toll house and crossing names are unique", len(names) == len(set(names)))

    kinds = {}
    for h in houses:
        t = h["blob"]["toll"]
        kinds.setdefault(t["kind"], []).append(t["per_head"])
    print(f"NOTE: planner raised {len(houses)} toll houses on this world: "
          + ", ".join(f"{k} x{len(v)} (rates {sorted(v)})" for k, v in sorted(kinds.items())))
    existing = _existing_houses(conn)
    if existing:
        # Worlds forged with poi_generator already hold their toll houses (keyed
        # by position tokens since d0e75dea and with crossing_rule/river_net
        # since f8fb447c, so plan_toll_sites(*inputs) with UUIDs produces
        # different ids for the same edges). Use the forged houses rather than
        # minting a second house onto an already-tolled edge.
        print(f"NOTE: using {len(existing)} forged toll houses already on this world")
        return existing, {c["id"]: c for c in inputs[2]}
    _insert(conn, nodes, edges)
    return houses, {c["id"]: c for c in inputs[2]}


def mint_on_edge(conn, a, b, county, county_name, per_head, x, y, tag):
    """A hand-placed bridge toll house on one chosen road edge (the thrifty
    check needs a toll with a free road around it)."""
    xid, sid = f"loc_probe_xing_{tag}", f"loc_probe_toll_{tag}"
    name = f"{county_name} Probe{tag} Bridge"
    _insert(conn, [
        {"id": xid, "name": name, "type": "Crossing", "x": x, "y": y},
        {"id": sid, "name": f"{name} Toll House", "type": "Structure", "x": x, "y": y,
         "blob": {"charter_subcategory": "Toll House",
                  "toll": {"kind": "bridge", "per_head": per_head, "edge": [a, b],
                           "county": county}}},
    ], [{"from": county, "to": xid}, {"from": xid, "to": sid}])
    return sid


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _count_title(conn, county):
    rows = ph.rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) "
                         "WHERE t.tier = 'Count' RETURN DISTINCT t.id, t.gold ORDER BY t.id",
                   {"c": county})
    return rows[0] if rows else (None, None)


def _title_gold(conn, tid):
    rows = ph.rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": tid})
    return (rows[0][0] or 0) if rows else None


def _tolled(conn, tid, amount):
    """What of a toll reaches the Count: the roads take their share first
    (finances II, D4 — tolls.credit_treasury x finance_roads.toll_mult x graft.graft_mult)."""
    import json as _json
    from db import finance_roads as _fr, graft as _gr
    rows = ph.rows(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                         "(c:LocationNode) RETURN c.blob", {"t": tid})
    try:
        blob = _json.loads(rows[0][0] or "{}") if rows else {}
    except Exception:
        blob = {}
    return int(round(amount * _fr.toll_mult(_fr.banditry_of(blob)) * _gr.graft_mult(blob)))


def _char_gold(conn, cid):
    rows = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gold", {"c": cid})
    return (rows[0][0] or 0) if rows else None


def _set_gold(conn, cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})


def _frozen_pass_marks(route, gates, snap=15.0):
    """The pass gates' itinerary rows by the rule as it stood before toll
    houses (travel_model.build_itinerary, a5f0e40) — frozen here so the new
    code is measured against it, not against itself."""
    ow = next(s for s in route["segments"] if str(s.get("type", "")).startswith("overworld"))
    path, spans = ow["path_points"], ow["edge_spans"]
    cum = [0.0]
    for i in range(len(path) - 1):
        cum.append(cum[-1] + math.hypot(path[i + 1][0] - path[i][0], path[i + 1][1] - path[i][1]))
    starts, acc = [], 0.0
    for sp in spans:
        starts.append(acc)
        acc += sp["minutes"]
    out = []
    for tg in gates:
        best_d, best_i = float("inf"), 0
        for i, pt in enumerate(path):
            d = math.hypot(pt[0] - (tg["x"] or 0), pt[1] - (tg["y"] or 0))
            if d < best_d:
                best_d, best_i = d, i
        if best_d > snap:
            continue
        minute = None
        for sp, start in zip(spans, starts):
            d0, d1 = cum[sp["start_idx"]], cum[sp["end_idx"]]
            if d1 >= cum[best_i] or sp is spans[-1]:
                local = 0.0 if d1 == d0 else (cum[best_i] - d0) / (d1 - d0)
                minute = start + max(0.0, min(1.0, local)) * sp["minutes"]
                break
        out.append({"minute": round(minute, 1), "name": tg["name"], "x": tg["x"], "y": tg["y"]})
    out.sort(key=lambda t: t["minute"])
    return out


def _synthetic_route(path, frm, to, minutes=300.0):
    return {"success": True, "target": {"name": "Probe's end"},
            "segments": [{"type": "overworld_road", "path_points": [list(p) for p in path],
                          "edge_spans": [{"from": frm, "to": to, "road": "kings",
                                          "distance": 1.0, "minutes": minutes,
                                          "start_idx": 0, "end_idx": len(path) - 1}]}]}


def _quiet_trip_id(j, legs, base):
    """A trip id whose crc dice roll no chance event on any leg — so a road
    run meets the toll and nothing else."""
    from db import travel_events as te
    for k in range(500):
        tid = f"{base}_{k}"
        j["trip_id"] = tid
        if all(te.rolled_event(j, leg) is None for leg in legs):
            return tid
    return j["trip_id"]


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def run(conn, work):
    from db import tolls, travel_events as te, journey_runtime as jr
    from db.travel_model import build_itinerary, TOLL_SNAP_DIST
    from db.travel_routing import RouteEngine

    houses, counties = mint(conn)
    if not houses:
        check("the planner raised at least one toll house on this world", False)
        return

    import player_api
    import tick_engine
    import travel_api as ta
    import world_api
    locations = ph.wire(conn)
    engine = RouteEngine(conn)
    player_api.configure(conn, engine, get_room=locations.get, set_room=locations.__setitem__)
    ta.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    world_api.configure(conn)
    journal = []
    player_api._write_player_memory = (
        lambda pid, summary, loc_id=None, about_id=None, dedup_key=None: journal.append(summary))
    pid = ph.world_ids(conn)[0]
    tick_engine._save_journeys([])
    ta._save_pending(None)

    # -- the route engine -----------------------------------------------------
    by_id = {h["id"]: h for h in houses}
    bound = {h["id"] for lst in engine.toll_edges.values() for h in lst}
    check("the route engine binds every toll house to its road edge, both ways",
          set(by_id) <= bound and all(
              engine.G.has_edge(*h["blob"]["toll"]["edge"])
              and engine.G.has_edge(*reversed(h["blob"]["toll"]["edge"]))
              and engine.G[h["blob"]["toll"]["edge"][0]][h["blob"]["toll"]["edge"][1]]
                  .get("toll_per_head", 0) >= h["blob"]["toll"]["per_head"]
              for h in houses), f"{len(bound)} bound of {len(by_id)}")
    parent = engine.get_parent_settlement(houses[0]["id"]) or {}
    check("a toll house's parent is its Crossing", parent.get("type") == "Crossing", str(parent))
    r = engine.get_route_between(houses[0]["blob"]["toll"]["edge"][0], houses[0]["id"])
    check("a toll house can be travelled to", bool(r.get("success")), str(r.get("error")))

    # -- the payload ------------------------------------------------------------
    ow = world_api.world_overworld()
    ow_tolls = {t["id"]: t for t in ow.get("tolls") or []}
    gates = list(engine.tollgates)
    check("the overworld payload lists every toll house with its kind, rate and county",
          all(h["id"] in ow_tolls and ow_tolls[h["id"]]["kind"] == h["blob"]["toll"]["kind"]
              and ow_tolls[h["id"]]["per_head"] == h["blob"]["toll"]["per_head"]
              and ow_tolls[h["id"]]["county"] == h["blob"]["toll"]["county"]
              and abs(ow_tolls[h["id"]]["x"] - h["x"]) < 1e-3 for h in houses))
    check("the overworld payload lists the pass gates as kind 'pass' at 2d",
          all(g["id"] in ow_tolls and ow_tolls[g["id"]]["kind"] == "pass"
              and ow_tolls[g["id"]]["per_head"] == 2 and ow_tolls[g["id"]]["county"]
              for g in gates), f"{len(gates)} gates")
    locs = ow["locations"]
    setts = [l for l in locs if l["type"] in ("Settlement", "Village")]
    check("every settlement and village carries a coastal flag, and some are coastal",
          setts and all(isinstance(l.get("coastal"), bool) for l in setts)
          and any(l["coastal"] for l in setts)
          and not any("coastal" in l for l in locs if l["type"] not in ("Settlement", "Village")))
    check("the main locations scan still skips Structures",
          not any(l["type"] == "Structure" for l in locs))
    h0 = houses[0]
    cty = world_api.world_county(h0["blob"]["toll"]["county"])
    member = next((m for m in cty["members"]
                   if any(s["id"] == h0["id"] for s in m.get("structures") or [])), None)
    check("the county view shows the toll house under its Crossing (CountyTier's lone house)",
          member is not None and member["type"] == "Crossing", str(member and member["type"]))

    # -- the keeper -------------------------------------------------------------
    from db.generate_on_demand import backfill_structure_occupants
    from db.household_generator import _fort_around
    backfill_structure_occupants(conn, h0["id"])
    keepers = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                            "RETURN c.id, c.roles ORDER BY c.id", {"s": h0["id"]})
    check("a toll house's keeper is a Toll Keeper",
          keepers and any("Toll Keeper" in (r[1] or []) for r in keepers), str(keepers))
    fort = _fort_around(conn, keepers[0][0]) if keepers else None
    fort_county = ph.rows(conn, "MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
                                "WHERE c.type = 'County' RETURN c.id", {"f": fort}) if fort else []
    check("the keeper's fort is his county's (the Crossing parent keeps _fort_around whole)",
          fort_county and fort_county[0][0] == h0["blob"]["toll"]["county"], str(fort))
    if gates:
        backfill_structure_occupants(conn, gates[0]["id"])
        gk = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                           "RETURN c.roles", {"s": gates[0]["id"]})
        check("the pass gate's keeper is still a Toll Keeper",
              any("Toll Keeper" in (r[0] or []) for r in gk), str(gk))

    # -- the rate ---------------------------------------------------------------
    check("each house charges its kind's rate for its county's wealth",
          all(h["blob"]["toll"]["per_head"] == tolls.toll_rate(
                  h["blob"]["toll"]["kind"], counties[h["blob"]["toll"]["county"]]["wealth"])
              for h in houses))
    pairs = [(a, b) for a in houses for b in houses
             if a["blob"]["toll"]["kind"] == b["blob"]["toll"]["kind"]
             and counties[a["blob"]["toll"]["county"]]["wealth"]
             > counties[b["blob"]["toll"]["county"]]["wealth"]]
    richer_ok = (all(a["blob"]["toll"]["per_head"] >= b["blob"]["toll"]["per_head"] for a, b in pairs)
                 and (any(a["blob"]["toll"]["per_head"] > b["blob"]["toll"]["per_head"]
                          for a, b in pairs) or not pairs))
    check("a richer county's house charges more (and never less)",
          richer_ok and tolls.toll_rate("bridge", 1.0) < tolls.toll_rate("bridge", 2.0)
          < tolls.toll_rate("bridge", 6.0) == 3
          and tolls.toll_rate("road", 1.0) < tolls.toll_rate("road", 2.0)
          < tolls.toll_rate("road", 6.0) == 4 and tolls.toll_rate("pass", 6.0) == 2,
          f"{len(pairs)} same-kind pairs on this world")
    check("the keeper's words for the rate",
          [tolls.rate_words(n) for n in (1, 2, 3, 4, 7)]
          == ["a penny", "two pennies", "three pennies", "four pennies", "7d"])

    # -- marked on the road: the edge, not proximity ---------------------------
    a, b = h0["blob"]["toll"]["edge"]
    route = engine.get_route_between(a, b, mode="mounted")
    itin = build_itinerary(engine, route, "horse", 480) if route.get("success") else None
    row = next((t for t in (itin or {}).get("tolls", []) if t.get("id") == h0["id"]), None)
    edge_path = engine.G[a][b]["path"]
    exp = None
    if row:
        ow_seg = next(s for s in route["segments"] if s["type"].startswith("overworld"))
        sp = next(s for s in ow_seg["edge_spans"] if (s["from"], s["to"]) == (a, b))
        start = sum(s["minutes"] for s in ow_seg["edge_spans"][:ow_seg["edge_spans"].index(sp)])
        # the house's nearest point on the edge, by brute force
        best = min(((math.hypot(h0["x"] - (p[0] + (q[0] - p[0]) * t / 50.0),
                                h0["y"] - (p[1] + (q[1] - p[1]) * t / 50.0)), i, t)
                    for i, (p, q) in enumerate(zip(edge_path, edge_path[1:]))
                    for t in range(51)))
        cum = [0.0]
        for p, q in zip(edge_path, edge_path[1:]):
            cum.append(cum[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
        s_at = cum[best[1]] + (cum[best[1] + 1] - cum[best[1]]) * best[2] / 50.0
        exp = max(0.5, start + s_at / cum[-1] * sp["minutes"])
    check("a route that rides the toll edge meets the house where it stands on it",
          row is not None and abs(row["minute"] - exp) <= 1.0
          and row["kind"] == h0["blob"]["toll"]["kind"]
          and row["per_head"] == h0["blob"]["toll"]["per_head"]
          and row["county"] == h0["blob"]["toll"]["county"] and row["own"] is False
          and row["name"] == h0["name"] and abs(row["x"] - h0["x"]) < 1e-3,
          f"row={row} expected minute {exp}")
    # The same road shifted five units aside: a parallel road, not the edge.
    L = math.hypot(edge_path[-1][0] - edge_path[0][0], edge_path[-1][1] - edge_path[0][1]) or 1.0
    nx_, ny_ = -(edge_path[-1][1] - edge_path[0][1]) / L, (edge_path[-1][0] - edge_path[0][0]) / L
    shifted = [[p[0] + nx_ * 5.0, p[1] + ny_ * 5.0] for p in edge_path]
    near = min(math.hypot(p[0] - h0["x"], p[1] - h0["y"]) for p in shifted)
    par = build_itinerary(engine, _synthetic_route(shifted, "probe_road_a", "probe_road_b"),
                          "horse", 480)
    check("a parallel road a few units off passes the house by (no proximity snap)",
          near < TOLL_SNAP_DIST
          and not any(t.get("id") == h0["id"] for t in (par or {}).get("tolls", [])),
          f"nearest approach {near:.1f}")
    bound_run = build_itinerary(engine, _synthetic_route(shifted, a, b), "horse", 480)
    check("...while the same stretch ridden AS that edge is tolled",
          any(t.get("id") == h0["id"] for t in (bound_run or {}).get("tolls", [])))

    # -- the legacy pass gate ---------------------------------------------------
    if gates:
        g = gates[0]
        gpath = [[g["x"] - 60 + i * 2.0, g["y"] + 9.0] for i in range(61)]
        groute = _synthetic_route(gpath, "probe_pass_a", "probe_pass_b")
        gi = build_itinerary(engine, groute, "horse", 480)
        new_rows = [t for t in gi["tolls"] if t.get("kind") == "pass"]
        old_rows = _frozen_pass_marks(groute, gates)
        check("a pass gate's itinerary row is the old proximity rule's, unchanged",
              old_rows and [{k: t[k] for k in ("minute", "name", "x", "y")} for t in new_rows]
              == old_rows, f"{new_rows} vs {old_rows}")
        real = []
        for gg in gates:
            gc = engine.get_parent_settlement(gg["id"])
            for u, v, d in engine.G.edges(data=True):
                if d.get("mountain") and any(
                        math.hypot(p[0] - gg["x"], p[1] - gg["y"]) <= TOLL_SNAP_DIST
                        for p in d.get("path") or []):
                    real.append((u, v))
        for u, v in sorted(set(real))[:4]:
            rr = engine.get_route_between(u, v, mode="mounted")
            if not rr.get("success"):
                continue
            ri = build_itinerary(engine, rr, "horse", 480)
            if ri is None:
                continue
            got = [{k: t[k] for k in ("minute", "name", "x", "y")}
                   for t in ri["tolls"] if t.get("kind") == "pass"]
            check(f"a real pass road's gate rows are the old rule's ({u[:12]}->{v[:12]})",
                  got == _frozen_pass_marks(rr, gates), f"{got}")
            break
        gcounty = new_rows[0]["county"] if new_rows else None
        check("a pass gate's row knows its county (the treasury it pays into)",
              gcounty and ph.rows(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.type",
                                  {"c": gcounty})[0][0] == "County")
        # Its keeper's words and price, as they always were.
        leader = pid
        jj = {"char_id": leader, "party": {"leader": leader, "companions": [],
                                           "guards": ["probe_g1", "probe_g2"]},
              "kind": "party", "tier": 2, "trip_id": "probe_pass", "resolved": [],
              "is_player": True, "mode": "horse"}
        ev = {"etype": "tollgate", "minute": 10.0, "key": "probe_pass_toll_0", "leg": 1,
              "data": new_rows[0]}
        desc = te.describe(conn, jj, ev)
        check("the pass gate's words are unchanged",
              desc["title"] == new_rows[0]["name"]
              and tolls.toll_kind(desc["title"]) == "pass"
              and desc["narration"] == ("A bar of iron-bound oak drops across the pass road. "
                                        "The keeper leans out: two pennies a head, 3 heads.")
              and desc["choices"][0]["label"] == "Pay the toll (2d × 3 = 6d)", str(desc))
        ct, cg = _count_title(conn, gcounty)
        _set_gold(conn, leader, 5000)
        journal.clear()
        out = te.resolve(conn, jj, ev, "pay")
        check("a pass gate charges 2d a head, as before, into its county's treasury",
              _char_gold(conn, leader) == 5000 - 6
              and out["narration"] == "Coins count into the keeper's box; the bar swings up."
              and journal == ["Paid 6d at the pass tollgate."]
              and (ct is None or _title_gold(conn, ct) == (cg or 0) + _tolled(conn, ct, 6)),
              f"{_char_gold(conn, leader)} {out} {journal} {ct}")
        # A row from a journey planned before toll houses: no county, no rate.
        legacy = {"minute": 10.0, "name": "Mountain Pass Tollgate", "x": g["x"], "y": g["y"]}
        jj2 = dict(jj, resolved=[], trip_id="probe_pass_old")
        ev2 = dict(ev, key="probe_pass_old_toll_0", data=legacy)
        _set_gold(conn, leader, 5000)
        g_before = _title_gold(conn, ct) if ct else None
        out2 = te.resolve(conn, jj2, ev2, "pay")
        # (coin-conservation, 10-25: the skimmed toll goes to the county's folk, and a row with no
        # county has none - so no coin moves; it no longer vanishes. The gate still opens.)
        check("an old journey's pass row (no county) opens the gate and moves no coin",
              _char_gold(conn, leader) == 5000 and out2.get("resolved")
              and (ct is None or _title_gold(conn, ct) == g_before))
        jj3 = dict(jj, resolved=[], trip_id="probe_pass_wait")
        out3 = te.resolve(conn, jj3, dict(ev, key="probe_pass_wait_toll_0"), "wait")
        check("waiting out the pass gate reads as it always did",
              out3["narration"] == ("You wait the watch out. The new keeper is younger, "
                                    "and less interested.") and jj3.get("delay_min") == 240)
    else:
        print("NOTE: this world has no pass gate; the legacy checks did not run")

    # -- paying a toll house: leader pays, the COUNT treasury is credited -------
    hp = next((h for h in houses if h["blob"]["toll"]["kind"] == "road"), houses[0])
    county = hp["blob"]["toll"]["county"]
    ct, cg = _count_title(conn, county)
    duke = ph.rows(conn, "MATCH (t:TitleNode) WHERE t.tier = 'Duke' RETURN t.id, t.gold "
                         "ORDER BY t.id LIMIT 1")
    if duke:
        # A duchy title sharing this county as its capital (population_engine
        # can seat one there): its treasury must NOT take the county's tolls.
        conn.execute("MATCH (t:TitleNode {id: $t}), (c:LocationNode {id: $c}) "
                     "CREATE (t)-[:CAPITAL_LOCATION]->(c)", {"t": duke[0][0], "c": county})
    trow = {"id": hp["id"], "name": hp["name"], "kind": hp["blob"]["toll"]["kind"],
            "per_head": hp["blob"]["toll"]["per_head"], "county": county, "own": False,
            "minute": 30.0, "x": hp["x"], "y": hp["y"]}
    rate = trow["per_head"]
    jp = {"char_id": pid, "party": {"leader": pid, "companions": [],
                                    "guards": ["probe_g1", "probe_g2", "probe_g3"]},
          "kind": "party", "tier": 2, "trip_id": "probe_pay", "resolved": [],
          "is_player": True, "mode": "horse"}
    evp = {"etype": "tollgate", "minute": 30.0, "key": "probe_pay_toll_0", "leg": 1, "data": trow}
    from db import finance_model
    _set_gold(conn, pid, 5000)
    d_before = _title_gold(conn, duke[0][0]) if duke else None
    outp = te.resolve(conn, jp, evp, "pay")
    cost = rate * 4
    check("paying charges the leader rate x heads",
          _char_gold(conn, pid) == 5000 - cost, f"{_char_gold(conn, pid)} vs {5000 - cost}")
    check("...and credits the COUNT-tier treasury of the house's county",
          ct is not None and _title_gold(conn, ct) == (cg or 0) + _tolled(conn, ct, cost),
          f"{ct} {cg} -> {_title_gold(conn, ct) if ct else None}")
    check("...never a duchy title that shares the county as its capital",
          not duke or _title_gold(conn, duke[0][0]) == d_before)

    # The words, kind by kind (a house of each kind when the world has one).
    want_desc = {
        "bridge": ("A chain hangs across the bridge-end from the toll house door. The keeper "
                   "does not trouble to stand: {w} a head, 4 heads."),
        "road": ("Where the King's Road crosses the march, a toll house keeps a barrier "
                 "across the way. A clerk with a tally stick counts heads: {w} a head, 4 heads."),
    }
    want_paid = {"bridge": "Coins drop into the keeper's box; the chain comes down and hooves ring on the bridge.",
                 "road": "The clerk notches the tally and counts the coin twice; the barrier lifts."}
    want_wait = {"bridge": "No coin, no crossing. You wait out the keeper's watch; the next keeper is less particular.",
                 "road": "You wait the watch out by the barrier. The next clerk cannot find the tally, and waves you on."}
    for kind in ("bridge", "road"):
        hk = next((h for h in houses if h["blob"]["toll"]["kind"] == kind), None)
        if hk is None:
            print(f"NOTE: no {kind} toll house on this world; its words are checked on a stand-in row")
        krow = ({"id": hk["id"], "name": hk["name"], "kind": kind,
                 "per_head": hk["blob"]["toll"]["per_head"],
                 "county": hk["blob"]["toll"]["county"], "own": False, "minute": 30.0}
                if hk else {"id": None, "name": f"Probe {kind.title()} Toll House", "kind": kind,
                            "per_head": 3, "county": county, "own": False, "minute": 30.0})
        kr = krow["per_head"]
        kname = krow["name"]
        kev = {"etype": "tollgate", "minute": 30.0, "key": f"probe_{kind}_pay_toll_0", "leg": 1,
               "data": krow}
        desc = te.describe(conn, dict(jp, resolved=[]), kev)
        check(f"{kind}: the keeper's words at the house's own rate",
              desc["title"] == kname
              and desc["narration"] == want_desc[kind].format(w=tolls.rate_words(kr))
              and desc["choices"][0]["label"]
              == f"Pay the toll ({finance_model.fmt_lsd(kr)} × 4 = {finance_model.fmt_lsd(kr * 4)})",
              str(desc))
        _set_gold(conn, pid, 5000)
        journal.clear()
        jk = dict(jp, resolved=[], trip_id=f"probe_{kind}_pay")
        outp = te.resolve(conn, jk, kev, "pay")
        check(f"{kind}: paid, in its own words and journal line",
              outp["narration"] == want_paid[kind] and _char_gold(conn, pid) == 5000 - kr * 4
              and journal == [f"Paid {finance_model.fmt_lsd(kr * 4)} at {kname}."],
              f"{outp} {journal}")
        # Rank is gone (phase 4b): a duke at the bar is offered no such thing.
        d3 = te.describe(conn, dict(jp, tier=3, resolved=[]), kev)
        check(f"{kind}: a duke is offered no rank to assert",
              "rank" not in [c["id"] for c in d3["choices"]], str(d3["choices"]))
        jw = dict(jp, resolved=[])
        journal.clear()
        outw = te.resolve(conn, jw, dict(kev, key=f"probe_{kind}_wait_toll_0"), "wait")
        check(f"{kind}: waiting out the watch, in its own words",
              outw["narration"] == want_wait[kind] and jw.get("delay_min") == 240
              and journal == [f"Waited out the watch at {kname}."], f"{outw} {journal}")

    # -- an NPC train autopays, and the county is paid -------------------------
    a2, b2 = hp["blob"]["toll"]["edge"]
    nroute = engine.get_route_between(a2, b2, mode="mounted")
    nit = build_itinerary(engine, nroute, "horse", 480) if nroute.get("success") else None
    npc_rows = ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                             "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 30")
    leader = next((r[0] for r in npc_rows if not tolls.in_own_lands(conn, r[0], county)), None)
    if nit and leader:
        tolls.mark_own(conn, nit["tolls"], leader)
        jn = {"char_id": leader, "char_name": "Probe Lord", "from": a2, "to": b2,
              "path": nit["path"], "minutes_total": nit["riding_minutes"], "minutes_done": 0,
              "is_player": False, "v": 2, "kind": "npc_visit", "trip_id": "probe_npc",
              "mode": "horse", "tier": 2,
              "party": {"leader": leader, "companions": [], "guards": ["probe_n1", "probe_n2"],
                        "wounded": [], "carriage": False},
              "provisions": 30, "provision_cap": 30, "itinerary": nit["legs"], "borders": [],
              "tolls": nit["tolls"], "leg_index": 0, "state": "riding", "auto": True,
              "pending_event": None, "delay_min": 0, "resolved": []}
        _quiet_trip_id(jn, nit["legs"], "probe_npc")
        mine = [t for t in nit["tolls"] if t.get("id") == hp["id"]]
        _set_gold(conn, leader, 5000)
        g0 = _title_gold(conn, ct)
        events = []
        for _ in range(12):
            if jr.advance_party(jn, 600, events, 600, conn) == "arrived":
                break
        want = sum(t["per_head"] for t in nit["tolls"] if not t.get("own")) * 3
        credited = sum(t["per_head"] for t in nit["tolls"]
                       if not t.get("own") and t.get("county") == county) * 3
        check("an NPC train pays the toll on its own",
              bool(mine) and not mine[0]["own"] and _char_gold(conn, leader) == 5000 - want
              and any(e.startswith("Toll paid:") for e in events),
              f"gold {_char_gold(conn, leader)} want {5000 - want} events {events[-4:]}")
        check("...and the county's treasury takes it",
              _title_gold(conn, ct) == (g0 or 0) + _tolled(conn, ct, credited),
              f"{g0} -> {_title_gold(conn, ct)}")
    else:
        check("an NPC route over the toll edge exists", False)

    # -- "Spare the purse" -------------------------------------------------------
    ph.set_clock(conn, 480)
    seen_prefs = []
    real_route = engine.get_route_between

    def spy(src, tgt, mode="foot", prefer="fastest"):
        seen_prefs.append(prefer)
        return real_route(src, tgt, mode=mode, prefer=prefer)
    engine.get_route_between = spy

    def _plan(target, pref):
        code, plan = _status_of(ta._build_plan, ta.PlanBody(
            target_id=target, mode="horse", provision_days=3, route_pref=pref))
        return plan if code == 200 and not plan.get("trivial") else None

    def _toll_ids(plan):
        return {t.get("id") for t in (plan or {}).get("itinerary", {}).get("tolls", [])}

    found = None
    for h in houses:
        for tgt in h["blob"]["toll"]["edge"]:
            fast = _plan(tgt, "fastest")
            if not fast or h["id"] not in _toll_ids(fast):
                continue
            thrift = _plan(tgt, "thrifty")
            if thrift and h["id"] not in _toll_ids(thrift):
                found = (h["id"], tgt, fast, thrift)
                break
        if found:
            break
    if not found:
        # No natural toll house has a free road around it from the seat:
        # stand a probe toll on a road of the fastest way somewhere, and look
        # for one with a detour inside the thrifty weight.
        cands = sorted(nid for nid, loc in engine.locations.items()
                       if loc.get("type") in ("Settlement", "Village", "Fortification")
                       and nid in engine.G)
        k = 0
        for tgt in cands[:60]:
            fast = _plan(tgt, "fastest")
            if not fast:
                continue
            spans = [e for leg in fast["legs"] for e in leg["edges"]]
            for u, v in spans[:6]:
                if not engine.G.has_edge(u, v):
                    continue
                cty_u = _county_of(engine, u)
                # Not in his own county: his own toll house is free to him.
                if not cty_u or tolls.in_own_lands(conn, pid, cty_u):
                    continue
                pth = engine.G[u][v]["path"]
                mid = pth[len(pth) // 2]
                k += 1
                sid = mint_on_edge(conn, u, v, cty_u, engine.locations[cty_u]["name"], 2,
                                   mid[0] + 1.0, mid[1] + 1.0, str(k))
                engine.reload()
                fast2 = _plan(tgt, "fastest")
                thrift2 = _plan(tgt, "thrifty")
                if (fast2 and sid in _toll_ids(fast2) and thrift2
                        and sid not in _toll_ids(thrift2)):
                    found = (sid, tgt, fast2, thrift2)
                    print(f"NOTE: thrifty check uses a probe-placed 2d toll ({k} tried)")
                    break
                # Not this one: take it down again so no stray toll lingers.
                conn.execute("MATCH (n:LocationNode) WHERE n.id IN $ids DETACH DELETE n",
                             {"ids": [sid, f"loc_probe_xing_{k}"]})
                engine.reload()
                if k >= 20:
                    break
            if found or k >= 20:
                break
        if not found:
            # Still none (a forged world's roads can be tree-like round the seat): the probe
            # BUILDS the situation in its own world copy. From the seat S: a short toll road
            # S-T, and a free bypass S-M-T a little longer (inside the thrifty weight, which
            # prices a 2d toll at 4 riding hours). Nothing in travel_routing is changed.
            # The planner starts from the overworld place his room stands in (the keep).
            seat = ph.rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode), "
                                 "(f:LocationNode)-[:CONTAINS*1..6]->(r) "
                                 "WHERE f.type IN ['Fortification', 'Settlement', 'Village'] "
                                 "RETURN f.id, f.x, f.y LIMIT 1", {"c": pid})
            counties_free = sorted(nid for nid, loc in engine.locations.items()
                                   if loc.get("type") == "County"
                                   and not tolls.in_own_lands(conn, pid, nid))
            if seat and counties_free:
                s_id, sx, sy = seat[0][0], float(seat[0][1]), float(seat[0][2])
                cty = counties_free[0]
                tid, mid_id = "loc_probe_free_t", "loc_probe_free_m"
                _insert(conn, [
                    {"id": tid, "name": "Probe Tollward", "type": "Village", "x": sx + 100.0, "y": sy},
                    {"id": mid_id, "name": "Probe Bypass Hamlet", "type": "Village",
                     "x": sx + 50.0, "y": sy + 28.0}],
                    [{"from": cty, "to": tid}, {"from": cty, "to": mid_id}])
                for a_, b_ in ((s_id, tid), (tid, s_id), (s_id, mid_id), (mid_id, s_id),
                               (mid_id, tid), (tid, mid_id)):
                    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                                 "CREATE (a)-[:HAS_ROAD {travel_cost: 2, path: '[]'}]->(b)",
                                 {"a": a_, "b": b_})
                sid = mint_on_edge(conn, s_id, tid, cty, engine.locations[cty]["name"], 2,
                                   sx + 50.0, sy + 1.0, "built")
                engine.reload()
                fast2 = _plan(tid, "fastest")
                thrift2 = _plan(tid, "thrifty")
                if (fast2 and sid in _toll_ids(fast2) and thrift2
                        and sid not in _toll_ids(thrift2)):
                    found = (sid, tid, fast2, thrift2)
                    print("NOTE: thrifty check uses a toll and free bypass the probe built")
    elif found:
        print("NOTE: thrifty check uses a toll house the planner raised")
    check("a toll with a free road around it exists for the thrifty check", found is not None)
    if found:
        hid, tgt, fast, thrift = found
        check("fastest rides through the toll; 'Spare the purse' rides around it",
              hid in _toll_ids(fast) and hid not in _toll_ids(thrift)
              and thrift["itinerary"]["riding_minutes"] >= fast["itinerary"]["riding_minutes"])
        extra_h = (thrift["itinerary"]["riding_minutes"] - fast["itinerary"]["riding_minutes"]) / 60.0
        print(f"NOTE: thrifty detour costs {extra_h:.1f} riding hours to spare the toll")
        seen_prefs.clear()
        code, prev = _status_of(ta.plan_preview, ta.PlanBody(
            target_id=tgt, mode="horse", provision_days=3, route_pref="thrifty"))
        check("check 1+2: the preview routes and answers as 'thrifty'",
              code == 200 and prev.get("route_pref") == "thrifty" and "thrifty" in seen_prefs
              and "fastest" not in seen_prefs
              and hid not in {t["id"] for t in prev.get("tolls") or []}, f"{code} {seen_prefs}")
        code, prevf = _status_of(ta.plan_preview, ta.PlanBody(
            target_id=tgt, mode="horse", provision_days=3, route_pref="fastest"))
        trow_f = next((t for t in (prevf.get("tolls") or []) if t["id"] == hid), None) \
            if code == 200 else None
        check("the fastest preview carries the toll for the dock (kind, rate, own)",
              trow_f is not None and trow_f["own"] is False and trow_f["per_head"] >= 1
              and trow_f["kind"] in ("bridge", "road", "ferry") and "toll_exempt" not in prevf,
              str(trow_f))

    # The reroll: a journey of several days, planned thrifty.
    tick_engine._save_journeys([])
    ta._save_pending(None)
    long_t = None
    cands = sorted(nid for nid, loc in engine.locations.items()
                   if loc.get("type") in ("Settlement", "Village") and nid in engine.G)
    for cid in cands:
        p = _plan(cid, "thrifty")
        if p and not p["errors"] and len(p["legs"]) >= 3:
            long_t = cid
            break
    check("a thrifty road of three days or more exists", long_t is not None)
    if long_t:
        code, res = _status_of(ta.plan_confirm, ta.PlanBody(
            target_id=long_t, mode="horse", provision_days=4, route_pref="thrifty",
            stops=["camp"], depart="asap"))
        pend = ta._load_pending() if code == 200 else None
        check("check 3: the confirmed row keeps 'thrifty'",
              pend and pend["row"].get("route_pref") == "thrifty", f"{code} {res}")
        if pend:
            tick_engine.register_journey(pend["row"])
            ta._save_pending(None)
            j = ta._player_journey()
            check("start: the journey rides as 'thrifty'", j and j.get("route_pref") == "thrifty")
            j["minutes_done"] = j["itinerary"][0]["m1"]
            j["leg_index"] = 0
            j["state"] = "at_stop"
            j["delay_min"] = 0
            tick_engine.register_journey(j)
            ph.set_clock(conn, 19 * 60)
            code, cur = _status_of(ta.plan_amend_current)
            check("check 5: Edit route opens on the thrifty road",
                  code == 200 and cur.get("route_pref") == "thrifty", f"{code} {cur}")
            other = next((c for c in cands if c not in (long_t,)
                          and _status_of(ta.plan_amend_preview,
                                         ta.AmendBody(target_id=c, route_pref="thrifty"))[0] == 200),
                         None)
            if other:
                seen_prefs.clear()
                code, ap = _status_of(ta.plan_amend_preview,
                                      ta.AmendBody(target_id=other, route_pref="thrifty"))
                check("check 4: the reroll routes and answers as 'thrifty'",
                      code == 200 and ap.get("route_pref") == "thrifty"
                      and seen_prefs and set(seen_prefs) == {"thrifty"}
                      and isinstance(ap.get("tolls"), list), f"{code} {seen_prefs}")
                code, am = _status_of(ta.plan_amend, ta.AmendBody(
                    target_id=other, route_pref="thrifty", plan_token=ap.get("plan_token")))
                j2 = ta._player_journey()
                check("reroll: the amended journey keeps 'thrifty'",
                      code == 200 and j2 and j2.get("route_pref") == "thrifty", f"{code} {am}")
            else:
                check("an amend target exists for the reroll", False)
    engine.get_route_between = real_route
    tick_engine._save_journeys([])
    ta._save_pending(None)

    # =====================================================================
    # PHASE 4b: everyone pays save in his own lands; the keeper parley.
    # A live LLM parley cannot be probed here: the flag is driven with
    # synthetic rolls and a synthetic coin, exactly as the chat turn hands
    # them to travel_api.note_toll_turn.
    # =====================================================================
    run_phase_4b(conn, ta, tick_engine, houses, gates, pid, journal, locations)
    run_phase_4c(conn, ta, tick_engine, houses, pid, journal, locations)

    # -- the lord's own toll house ------------------------------------------------
    ho = hp
    ocounty = ho["blob"]["toll"]["county"]
    oct_, _g = _count_title(conn, ocounty)
    if oct_:
        conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) "
                     "CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": oct_})
    ao, bo = ho["blob"]["toll"]["edge"]
    oroute = engine.get_route_between(ao, bo, mode="mounted")
    oit = build_itinerary(engine, oroute, "horse", 480) if oroute.get("success") else None
    if oit:
        tolls.mark_own(conn, oit["tolls"], pid)
        orow = next((t for t in oit["tolls"] if t.get("id") == ho["id"]), None)
        check("the leader's own toll house is marked his", orow is not None and orow["own"] is True,
              str(orow))
        jo = {"char_id": pid, "char_name": "Probe", "from": ao, "to": bo, "path": oit["path"],
              "minutes_total": oit["riding_minutes"], "minutes_done": 0, "is_player": True,
              "v": 2, "kind": "party", "trip_id": "probe_own", "mode": "horse", "tier": 2,
              "party": {"leader": pid, "companions": [], "guards": [], "wounded": [],
                        "carriage": False},
              "provisions": 30, "provision_cap": 30, "itinerary": oit["legs"], "borders": [],
              "tolls": oit["tolls"], "leg_index": 0, "state": "riding", "auto": False,
              "pending_event": None, "delay_min": 0, "resolved": []}
        _quiet_trip_id(jo, oit["legs"], "probe_own")
        leg = next(l for l in oit["legs"] if l["m0"] < orow["minute"] <= l["m1"])
        ints = te.leg_interruptions(jo, leg)
        idx = oit["tolls"].index(orow)
        check("his own toll house never halts him",
              not any(e["key"] == f"{jo['trip_id']}_toll_{idx}" for e in ints), str(ints))
        _set_gold(conn, pid, 5000)
        events = []
        jr.advance_party(jo, orow["minute"] + 5, events, 600, conn)
        pend = jo.get("pending_event") or {}
        check("...he rides past it, told so in passing, and pays nothing",
              pend.get("key") != f"{jo['trip_id']}_toll_{idx}"
              and f"Passed my own toll house at {ho['name']}." in events
              and _char_gold(conn, pid) == 5000, f"{pend} {events}")
        # A pass gate follows the same rule (phase 4b): his own county's gate
        # is his own.
        if gates:
            gct = _county_of(engine, gates[0]["id"])
            gt, _ = _count_title(conn, gct) if gct else (None, None)
            if gt:
                conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) "
                             "CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": gt})
            rows_ = [{"minute": 5.0, "name": "Mountain Pass Tollgate", "kind": "pass",
                      "county": gct}]
            tolls.mark_own(conn, rows_, pid)
            check("a pass gate in his own county is his own (phase 4b)",
                  gt is None or rows_[0]["own"] is True)
    else:
        check("a route over the lord's own toll edge exists", False)


def run_phase_4b(conn, ta, tick_engine, houses, gates, pid, journal, locations):
    """Phase 4b: the rules (everyone pays, own lands free up the liege
    chain), the toll flag after a keeper parley, the post-parley choices,
    the in-parley payment, the fight placeholder, and the halted column."""
    import dialogue_actions as dax
    import scene_context
    from db import finance_model, tolls, travel_events as te
    from db import journey_runtime as jr
    fmt = finance_model.fmt_lsd
    orig_loc = locations.get(pid)

    # -- own lands, up the liege chain ------------------------------------
    def _chain_of(county):
        return tolls.title_chain(conn, county)

    counties = [r[0] for r in ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' "
                                            "RETURN c.id ORDER BY c.id")]
    chains = {c: _chain_of(c) for c in counties}
    full = [c for c in counties if len(chains[c]) >= 3]
    npcs = [r[0] for r in ph.rows(conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                                        "AND coalesce(c.is_dead, false) = false "
                                        "RETURN c.id ORDER BY c.id LIMIT 3")]
    if full and len(npcs) >= 3:
        home = full[0]
        duke_t, king_t = chains[home][1], chains[home][2]
        other_duchy = next((c for c in full if chains[c][1] != duke_t), None)
        abroad = next((c for c in full if chains[c][2] != king_t), None)
        duke, king, stranger = npcs
        for cid, t in ((duke, duke_t), (king, king_t)):
            conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) "
                         "CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": cid, "t": t})

        def own(cid, county):
            rows = [{"kind": "road", "county": county}]
            tolls.mark_own(conn, rows, cid)
            return rows[0]["own"]
        check("4b: a duke rides free through his own duchy",
              own(duke, home) is True, str(chains[home]))
        check("4b: ...and pays in another duchy",
              other_duchy is not None and own(duke, other_duchy) is False)
        check("4b: a king rides free through his own kingdom",
              own(king, home) is True and (other_duchy is None
                                           or chains[other_duchy][2] != king_t
                                           or own(king, other_duchy) is True))
        check("4b: ...and pays in a neighbouring kingdom",
              abroad is not None and own(king, abroad) is False,
              "no second kingdom on this world" if abroad is None else "")
        check("4b: a stranger pays everywhere", own(stranger, home) is False)
        # No king's exemption: a king's train is halted by a toll abroad.
        row = {"minute": 30.0, "name": "Probe March Toll House", "kind": "road",
               "per_head": 2, "county": abroad or home, "own": False}
        jk = {"char_id": king, "trip_id": "probe_king", "tier": 4, "resolved": [],
              "tolls": [row], "borders": [], "party": {"leader": king}}
        ints = te.leg_interruptions(jk, {"leg": 1, "m0": 0.0, "m1": 480.0})
        check("4b: a king's train is halted by a toll that is not in his lands",
              any(e["etype"] == "tollgate" for e in ints), str(ints))
        tolls.mark_own(conn, jk["tolls"], king)
        jk["tolls"][0]["county"] = home
        tolls.mark_own(conn, jk["tolls"], king)
        ints = te.leg_interruptions(jk, {"leg": 1, "m0": 0.0, "m1": 480.0})
        check("4b: ...and never by one in his own kingdom",
              jk["tolls"][0]["own"] is True and not any(e["etype"] == "tollgate" for e in ints))
        if gates:
            from db.travel_model import county_of
            gcounty = county_of(ta._engine, gates[0]["id"])
            gchain = _chain_of(gcounty) if gcounty else []
            if len(gchain) >= 2:
                conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) "
                             "CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": stranger, "t": gchain[1]})
                grow = [{"kind": "pass", "name": "Mountain Pass Tollgate", "county": gcounty}]
                tolls.mark_own(conn, grow, stranger)
                check("4b: a pass gate follows the rule (its duke rides free)",
                      grow[0]["own"] is True)
    else:
        check("4b: the world has a full county->duchy->kingdom chain to test", False)

    # -- the flag, from the dice (pure) ------------------------------------
    base = tolls.fresh_outcome(2)
    R = lambda c, b: {"ctype": c, "band": b}  # noqa: E731
    cases = [
        ("persuasion success -> free", base, R("persuasion", "success"), False, "free"),
        ("deception partial -> free", base, R("deception", "partial_success"), False, "free"),
        ("seduction success -> free", base, R("seduction", "success"), False, "free"),
        ("intimidation partial -> free", base, R("intimidation", "partial_success"), False, "free"),
        ("persuasion partial_failure -> refused", base, R("persuasion", "partial_failure"), False, "refused"),
        ("intimidation partial_failure -> refused", base, R("intimidation", "partial_failure"), False, "refused"),
        ("intimidation full_failure -> fight", base, R("intimidation", "full_failure"), False, "fight"),
        ("violence (any band) -> fight", base, R("violence", "full_failure"), False, "fight"),
        ("a settled blow -> fight", base, None, True, "fight"),
        ("bribery partial -> bribed", base, R("bribery", "partial_success"), False, "bribed"),
        ("bribery full_failure -> refused", base, R("bribery", "full_failure"), False, "refused"),
        ("haggle full_failure -> refused", base, R("haggle", "full_failure"), False, "refused"),
        ("no roll -> refused", base, None, False, "refused"),
        ("extraction success -> refused", base, R("extraction", "success"), False, "refused"),
    ]
    got_all = []
    for label, st, roll, vio, want in cases:
        got = tolls.next_outcome(st, roll, vio)["outcome"]
        got_all.append(got == want)
        if got != want:
            print(f"   flag case {label}: got {got}")
    check("4b: the flag mapping, case by case (14 synthetic rolls)", all(got_all))
    h = tolls.next_outcome(base, R("haggle", "success"))
    hp_ = tolls.next_outcome(base, R("haggle", "partial_success"))
    h2 = tolls.next_outcome(h, R("haggle", "partial_success"))
    check("4b: haggle success is half the rate, partial three quarters, and only improves",
          h["outcome"] == "haggled" and h["per_head"] == 1.0
          and hp_["per_head"] == 1.5 and h2["per_head"] == 1.0
          and tolls.owed(hp_, 3) == 5 and tolls.owed(h, 3) == 3)
    sticky = [
        tolls.next_outcome(tolls.next_outcome(base, R("persuasion", "success")), R("violence", "success")),
        tolls.next_outcome(tolls.next_outcome(base, R("intimidation", "full_failure")), R("persuasion", "success")),
        tolls.next_outcome(tolls.next_outcome(base, R("bribery", "success")), R("violence", "success")),
    ]
    check("4b: a decisive flag sticks (free, fight, bribed)",
          [s["outcome"] for s in sticky] == ["free", "fight", "bribed"])
    check("4b: haggled then talked round -> free; haggled then a full-failed threat -> fight",
          tolls.next_outcome(h, R("persuasion", "success"))["outcome"] == "free"
          and tolls.next_outcome(h, R("intimidation", "full_failure"))["outcome"] == "fight")
    # Paying inside the talk (pure).
    st, credit = tolls.settle_payment(base, 5, 4)
    st2, credit2 = tolls.settle_payment(st, 5, 4)
    check("4b: coin handed over counts toward the toll; reaching it is 'paid'",
          st["outcome"] == "refused" and credit == 0 and st["paid_in"] == 5
          and st2["outcome"] == "paid" and credit2 == 8 and st2["cost"] == 8)
    sth, credh = tolls.settle_payment(h, 4, 4)
    check("4b: 'paid' beats haggled, at the haggled price",
          sth["outcome"] == "paid" and credh == 4)
    for oc in ("free", "bribed", "fight"):
        s0 = dict(base, outcome=oc)
        s1, c1 = tolls.settle_payment(s0, 50, 4)
        if not (s1["outcome"] == oc and c1 == 0):
            check(f"4b: coin after '{oc}' is a gift", False, str(s1))
            break
    else:
        check("4b: coin after free, bribed or a fight is a gift (no toll credited)", True)

    # -- a live toll halt: the column, the keeper, the flag, the choices ---
    tick_engine._save_journeys([])
    ta._save_pending(None)
    house = next((x for x in houses
                  if not tolls.in_own_lands(conn, pid, x["blob"]["toll"]["county"])), None)
    if house is None:
        check("4b: a toll house outside the player's lands exists", False)
        return
    t = house["blob"]["toll"]
    trow = {"id": house["id"], "name": house["name"], "kind": t["kind"], "per_head": t["per_head"],
            "county": t["county"], "own": False, "minute": 30.0, "x": house["x"], "y": house["y"]}
    frm = next(iter(sorted(ta._engine.G.nodes)))
    j = {"char_id": pid, "char_name": "Probe", "from": frm, "to": frm, "path": [[0, 0], [10, 0]],
         "minutes_total": 480, "minutes_done": 30.0, "is_player": True, "v": 2, "kind": "party",
         "trip_id": "probe_4b", "mode": "horse", "tier": 4,
         "party": {"leader": pid, "companions": [], "guards": ["probe_g1", "probe_g2", "probe_g3"],
                   "wounded": [], "carriage": False},
         "provisions": 20, "provision_cap": 20,
         "itinerary": [{"leg": 1, "m0": 0.0, "m1": 480.0, "f0": 0.0, "f1": 1.0, "road": "kings",
                        "edges": [], "stop": {"type": "arrive"}, "alternatives": []}],
         "borders": [], "tolls": [trow], "leg_index": 0, "state": "riding", "auto": False,
         "pending_event": None, "delay_min": 0, "resolved": []}
    ints = te.leg_interruptions(j, j["itinerary"][0])
    check("4b: the toll halts a king's player journey too (no exemption)",
          any(e["etype"] == "tollgate" for e in ints))
    ev = next(e for e in ints if e["etype"] == "tollgate")
    j["pending_event"] = {k: ev[k] for k in ("etype", "minute", "key", "leg", "data")}
    j["state"] = "event"
    tick_engine.register_journey(j)
    heads = 4
    rate = t["per_head"]
    desc = te.describe(conn, ta._player_journey(), ta._player_journey()["pending_event"])
    ids = [c["id"] for c in desc["choices"]]
    check("4b: before a parley the bar offers Pay, Speak with the keeper, Wait (no rank)",
          ids == ["pay", "speak", "wait"]
          and desc["choices"][0]["label"] == f"Pay the toll ({fmt(rate)} × {heads} = {fmt(rate * heads)})"
          and desc["choices"][1]["label"] == "Speak with the keeper", str(desc["choices"]))
    # The column does not advance while halted, whoever sits in it.
    locations[pid] = ta.COLUMN_ROOM_ID
    jb = ta._player_journey()
    md0 = jb["minutes_done"]
    check("4b: the halted column is not riding-and-talking; a talk turn does not move it",
          ta.is_riding_and_talking() is False and ta.ride_talk_advance(10) is None
          and ta._player_journey()["minutes_done"] == md0)
    ev_list = []
    check("4b: the road itself holds the party at the bar",
          jr.advance_party(jb, 120, ev_list, 600, conn) == "stopped" and jb["minutes_done"] == md0)
    # Speak: the column is seated at the bar and the keeper brought to it.
    code, col = _status_of(ta.travel_column, ta.ColumnBody(on=True))
    jk2 = ta._player_journey()
    pe = jk2["pending_event"]
    keeper = (col or {}).get("keeper") if code == 200 else None
    kid = (keeper or {}).get("id")
    check("4b: at a toll bar the column seats even though halted, with the keeper at the bar",
          code == 200 and kid and locations.get(kid) == ta.COLUMN_ROOM_ID
          and locations.get(pid) == ta.COLUMN_ROOM_ID
          and pe.get("keeper", {}).get("id") == kid
          and (pe.get("toll_outcome") or {}).get("outcome") == "refused", f"{code} {col}")
    if not kid:
        return
    roles = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": kid})
    check("4b: the keeper at the bar is a Toll Keeper",
          roles and any("Toll Keeper" in str(r) for r in (roles[0][0] or [])), str(roles))
    lord_id, lord_name = tolls.county_lord(conn, t["county"])
    want_why = (f"a travelling lord's party of {heads} has halted at your toll bar. The toll "
                f"is {tolls.rate_words(rate)} a head, owed to "
                f"{lord_name or 'the lord of this county'}, and you answer for every penny "
                "you let through.")
    check("4b: the keeper's entry reason names the party, the rate and the lord",
          ta.toll_keeper_reason(kid) == want_why and ta.toll_keeper_reason(pid) is None,
          str(ta.toll_keeper_reason(kid)))
    halt = ta.toll_halt(jk2)
    check("4b: the scene knows the halt (kind, name, key, keeper)",
          halt == {"kind": t["kind"], "name": house["name"], "key": pe["key"], "keeper": kid},
          str(halt))
    # The scene lines, kind by kind, exactly as placed.
    try:
        player = {"id": pid, "name": "Probe Lord", "roles": ["Player"]}
        dest = "the road's end"
        rn = ph.rows(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": frm})
        dest = (rn[0][0] if rn and rn[0][0] else dest)
        want_loc = {
            "bridge": (f"- Location: outdoors, halted at {{n}}, where the road to {dest} crosses "
                       "a river: a chain hangs across the bridge-end from the toll house door. "
                       "Open country on either hand; the toll house is the only building."),
            "road": (f"- Location: outdoors, halted at {{n}} on the King's Road to {dest}: a "
                     "barrier lies across the way beside the toll house. Open country on "
                     "either hand; the toll house is the only building."),
            "pass": (f"- Location: outdoors, halted at {{n}} on the pass road to {dest}: a bar "
                     "of iron-bound oak lies across the road. Bare hillside on either hand; "
                     "the gatehouse is the only building."),
        }
        around = ("- Around you: the column of riders reined in, the horses under you, the "
                  "keeper's bar across the road. Name no furnishing; there is none.")
        ok_lines = True
        for kind, nm in (("bridge", "Probe Bridge Toll House"), ("road", "Probe March Toll House"),
                         ("pass", "Mountain Pass Tollgate")):
            jj = ta._player_journey()
            jj["pending_event"]["data"] = dict(jj["pending_event"]["data"], kind=kind, name=nm)
            tick_engine.register_journey(jj)
            sc = scene_context.build_scene_context(conn, player, locations)
            block = scene_context.scene_prompt_block(sc, player)
            if want_loc[kind].format(n=nm) not in block or around not in block:
                ok_lines = False
                print(f"   scene block for {kind}:\n{block}")
        jj = ta._player_journey()
        jj["pending_event"]["data"] = dict(trow)
        tick_engine.register_journey(jj)
        check("4b: the halted scene's Location and Around-you lines, bridge/road/pass", ok_lines)
    except Exception as e:
        check("4b: the halted scene's Location and Around-you lines, bridge/road/pass", False, str(e))

    # After a parley that settled nothing: Pay and Wait only (one parley per toll).
    desc = te.describe(conn, ta._player_journey(), ta._player_journey()["pending_event"])
    check("4b: after a parley that moved nothing: Pay and Wait only",
          [c["id"] for c in desc["choices"]] == ["pay", "wait"])
    # A haggle, then the toll paid in coin inside the talk.
    st = ta.note_toll_turn(kid, {"ctype": "haggle", "band": "success"}, None)
    agreed = tolls.owed(st or {}, heads)
    desc = te.describe(conn, ta._player_journey(), ta._player_journey()["pending_event"])
    check("4b: a won haggle: Pay the agreed toll and Wait",
          st and st["outcome"] == "haggled"
          and [c["id"] for c in desc["choices"]] == ["pay", "wait"]
          and desc["choices"][0]["label"] == f"Pay the agreed toll ({fmt(agreed)})",
          f"{st} {desc['choices']}")
    ct, cg = _count_title(conn, t["county"])
    _set_gold(conn, pid, 5000)
    k_before = _char_gold(conn, kid)
    tip = 3
    dax.GOLD_MOVES.clear()
    moved = dax._give_gold(conn, pid, kid, agreed + tip)
    st = ta.note_toll_turn("someone_else", None, None)
    check("4b: coin handed over in the talk sets 'paid'",
          moved == agreed + tip and st and st["outcome"] == "paid" and st["cost"] == agreed, str(st))
    check("4b: ...the treasury is credited the toll, the keeper keeps only the excess",
          ct is not None and _title_gold(conn, ct) == (cg or 0) + _tolled(conn, ct, agreed)
          and _char_gold(conn, kid) == (k_before or 0) + tip,
          f"treasury {cg}->{_title_gold(conn, ct)} keeper {k_before}->{_char_gold(conn, kid)}")
    desc = te.describe(conn, ta._player_journey(), ta._player_journey()["pending_event"])
    check("4b: after paying in the talk: Ride through, only",
          [c["label"] for c in desc["choices"]] == ["Ride through"])
    journal.clear()
    jz = ta._player_journey()
    out = te.resolve(conn, jz, jz["pending_event"], "ride_through")
    check("4b: riding through a toll paid in the talk: no second charge, its own words",
          _char_gold(conn, pid) == 5000 - agreed - tip
          and out["narration"] == "The keeper counts the coin into the box and lifts the bar."
          and journal == [f"Paid {fmt(agreed)} at {house['name']}."], f"{out} {journal}")
    # The column dismounts; the keeper goes home.
    tick_engine.register_journey(dict(jz, resolved=[], pending_event=pe, state="event"))
    code, _off = _status_of(ta.travel_column, ta.ColumnBody(on=False, toll=True))
    check("4b: dismounting sends the keeper home and the party off the column",
          code == 200 and locations.get(kid) == pe["keeper"]["home"]
          and locations.get(pid) != ta.COLUMN_ROOM_ID)

    # -- the choices and words for every flag ------------------------------
    def _flagged(outcome, extra=None):
        jf = ta._player_journey()
        pf = dict(pe, toll_outcome=dict(tolls.fresh_outcome(rate), outcome=outcome, **(extra or {})))
        jf.update(pending_event=pf, state="event", resolved=[], delay_min=0,
                  trip_id=f"probe_4b_{outcome}")
        pf["key"] = f"probe_4b_{outcome}_toll_0"
        tick_engine.register_journey(jf)
        return jf, pf
    want_choices = {"free": ["ride_through"], "bribed": ["ride_through"], "paid": ["ride_through"],
                    "haggled": ["pay", "wait"], "refused": ["pay", "wait"],
                    "fight": ["pay_double", "turn_back"]}
    ok = True
    for oc, want in want_choices.items():
        jf, pf = _flagged(oc, {"per_head": rate / 2} if oc == "haggled" else None)
        d = te.describe(conn, jf, pf)
        if [c["id"] for c in d["choices"]] != want:
            ok = False
            print(f"   choices for {oc}: {[c['id'] for c in d['choices']]}")
    check("4b: the post-parley choices for every flag", ok)
    jf, pf = _flagged("fight")
    d = te.describe(conn, jf, pf)
    check("4b: the fight placeholder's words and prices",
          d["narration"] == ("The keeper bawls for the guard. Staves come down across the road "
                             "and a horn sounds from the toll house. There is no passing now "
                             "without coin, and more of it.")
          and d["choices"][0]["label"] == f"Pay double ({fmt(2 * rate * heads)})"
          and d["choices"][1]["label"] == "Turn back (six hours lost)", str(d))
    for oc, want_n, want_j in (
            ("free", "The keeper lifts the bar, and the column rides through.",
             f"Passed {house['name']} without paying, on the keeper's say."),
            ("bribed", "The keeper pockets what was offered and waves the column on.",
             f"Bribed the keeper at {house['name']}.")):
        jf, pf = _flagged(oc)
        _set_gold(conn, pid, 5000)
        g0 = _title_gold(conn, ct)
        journal.clear()
        o = te.resolve(conn, jf, pf, "ride_through")
        check(f"4b: {oc}: rides through free, in its own words",
              o["narration"] == want_n and journal == [want_j]
              and _char_gold(conn, pid) == 5000 and _title_gold(conn, ct) == g0,
              f"{o} {journal}")
    jf, pf = _flagged("haggled", {"per_head": rate / 2})
    _set_gold(conn, pid, 5000)
    journal.clear()
    o = te.resolve(conn, jf, pf, "pay")
    hcost = tolls.owed(pf["toll_outcome"], heads)
    check("4b: haggled: pays the agreed price, in its own words",
          o["narration"] == "Coin is counted out at the agreed price; the bar swings up."
          and journal == [f"Paid {fmt(hcost)} at {house['name']}, after haggling."]
          and _char_gold(conn, pid) == 5000 - hcost, f"{o} {journal}")
    # The fight placeholder: double the toll, or six hours, and the lord hears of it.
    def _opinion():
        if not lord_id:
            return None
        r = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) "
                          "RETURN r.score", {"a": lord_id, "b": pid})
        return (r[0][0] or 0) if r else 0
    jf, pf = _flagged("fight")
    _set_gold(conn, pid, 5000)
    g0, op0 = _title_gold(conn, ct), _opinion()
    journal.clear()
    o = te.resolve(conn, jf, pf, "pay_double")
    check("4b: fight -> pay double: twice the toll, into the treasury, the lord's opinion -10",
          o["narration"] == ("You pay double under the guards' eyes. Word of this will reach "
                             "the lord of the county.")
          and journal == [f"Paid double at {house['name']} after a quarrel with the keeper."]
          and _char_gold(conn, pid) == 5000 - 2 * rate * heads
          and _title_gold(conn, ct) == g0 + _tolled(conn, ct, 2 * rate * heads)
          and lord_id is not None and _opinion() == op0 - 10, f"{o} {journal} op {op0}->{_opinion()}")
    jf, pf = _flagged("fight")
    jf["trip_id"] = "probe_4b_fight2"
    pf["key"] = "probe_4b_fight2_toll_0"
    _set_gold(conn, pid, 5000)
    op0 = _opinion()
    journal.clear()
    o = te.resolve(conn, jf, pf, "turn_back")
    check("4b: fight -> turn back: six hours lost, nothing paid, the lord's opinion -10",
          o["narration"] == "You turn the column about and look for another road. Six hours lost."
          and journal == [f"Turned back from {house['name']} after a quarrel with the keeper."]
          and jf.get("delay_min") == 360 and _char_gold(conn, pid) == 5000
          and lord_id is not None and _opinion() == op0 - 10, f"{o} {journal}")
    # "rank" from an older client is simply a payment now.
    jf, pf = _flagged("refused")
    pf.pop("toll_outcome")
    _set_gold(conn, pid, 5000)
    te.resolve(conn, dict(jf, tier=3), pf, "rank")
    check("4b: rank is gone: an old 'rank' choice pays like anyone",
          _char_gold(conn, pid) == 5000 - rate * heads)
    # A 'speak' posted to resolve never settles the toll.
    jf, pf = _flagged("refused")
    pf.pop("toll_outcome")
    o = te.resolve(conn, jf, pf, "speak")
    check("4b: 'speak' never resolves the event server-side",
          o.get("resolved") is False and pf["key"] not in (jf.get("resolved") or []))
    tick_engine._save_journeys([])
    ta._save_pending(None)
    if orig_loc is None:
        locations.pop(pid, None)
    else:
        locations[pid] = orig_loc


def run_phase_4c(conn, ta, tick_engine, houses, pid, journal, locations):
    """Phase 4c: the player pays inside the keeper parley ("Hand over the
    toll" — one charge, one credit, one beat, refused twice or when light),
    the column the toll talk owns (a stray "off" is ignored), and the Toll
    wedge's armed intents (the attempt TYPE follows the token, the flag the
    roll). A live parley cannot be probed: the parley's own state is a stub
    main (the mainref convention); the intent is an attempt chip (deed channel A3)."""
    import types
    import parley_turn
    from db import finance_model, tolls, travel_events as te
    from db import drama_engine as de
    from db.when import Transcript
    fmt = finance_model.fmt_lsd
    orig_loc = locations.get(pid)
    tick_engine._save_journeys([])
    ta._save_pending(None)
    house = next((x for x in houses
                  if not tolls.in_own_lands(conn, pid, x["blob"]["toll"]["county"])), None)
    if house is None:
        check("4c: a toll house outside the player's lands exists", False)
        return
    t = house["blob"]["toll"]
    trow = {"id": house["id"], "name": house["name"], "kind": t["kind"], "per_head": t["per_head"],
            "county": t["county"], "own": False, "minute": 30.0, "x": house["x"], "y": house["y"]}
    frm = next(iter(sorted(ta._engine.G.nodes)))
    heads = 4
    rate = t["per_head"]

    def _halt(trip):
        j = {"char_id": pid, "char_name": "Probe", "from": frm, "to": frm,
             "path": [[0, 0], [10, 0]], "minutes_total": 480, "minutes_done": 30.0,
             "is_player": True, "v": 2, "kind": "party", "trip_id": trip, "mode": "horse",
             "tier": 2,
             "party": {"leader": pid, "companions": [],
                       "guards": ["probe_g1", "probe_g2", "probe_g3"],
                       "wounded": [], "carriage": False},
             "provisions": 20, "provision_cap": 20,
             "itinerary": [{"leg": 1, "m0": 0.0, "m1": 480.0, "f0": 0.0, "f1": 1.0,
                            "road": "kings", "edges": [], "stop": {"type": "arrive"},
                            "alternatives": []}],
             "borders": [], "tolls": [dict(trow)], "leg_index": 0, "state": "event",
             "auto": False, "delay_min": 0, "resolved": [],
             "pending_event": {"etype": "tollgate", "minute": 30.0,
                               "key": f"{trip}_toll_0", "leg": 1, "data": dict(trow)}}
        tick_engine._save_journeys([])
        tick_engine.register_journey(j)
        locations[pid] = frm
        code, col = _status_of(ta.travel_column, ta.ColumnBody(on=True))
        return code, col

    code, col = _halt("probe_4c")
    kid = ((col or {}).get("keeper") or {}).get("id") if code == 200 else None
    check("4c: the column seats at the bar and answers with the toll's state",
          code == 200 and kid and (col.get("toll") or {}).get("outcome") == "refused"
          and col["toll"]["owed"] == rate * heads and col["toll"]["decisive"] is False,
          f"{code} {col}")
    if not kid:
        return

    # -- the dismount race: a stray "off" never takes the column -----------
    code, off = _status_of(ta.travel_column, ta.ColumnBody(on=False))
    check("4c: a stray 'off' while the keeper stands at the bar is ignored",
          code == 200 and off.get("held") is True
          and locations.get(kid) == ta.COLUMN_ROOM_ID
          and locations.get(pid) == ta.COLUMN_ROOM_ID, f"{code} {off}")
    code, on2 = _status_of(ta.travel_column, ta.ColumnBody(on=True))
    check("4c: a second 'on' keeps the same keeper at the bar and the flag as it was",
          code == 200 and (on2.get("keeper") or {}).get("id") == kid
          and (on2.get("toll") or {}).get("outcome") == "refused"
          and locations.get(kid) == ta.COLUMN_ROOM_ID)

    # -- the parley's own state: a stub main (mainref's convention) --------
    stub = types.ModuleType("main")
    stub.SOVEREIGN_MAIN_STUB = True
    stub.active_parley_members = {pid}
    stub.session_history = Transcript()
    had_main = sys.modules.get("main")
    sys.modules["main"] = stub
    try:
        _set_gold(conn, pid, 5000)
        r0 = ta.toll_hand_over()
        check("4c: no hand-over while the keeper is not in the talk",
              r0.get("ok") is False and _char_gold(conn, pid) == 5000, str(r0))
        stub.active_parley_members = {pid, kid}
        # A light purse: refused with the reason, and nothing charged.
        owed = rate * heads
        _set_gold(conn, pid, owed - 1)
        ct, cg = _count_title(conn, t["county"])
        r1 = ta.toll_hand_over()
        check("4c: a light purse is refused with its reason, nothing charged",
              r1.get("ok") is False and r1.get("reason") == "The purse cannot meet the toll."
              and _char_gold(conn, pid) == owed - 1 and _title_gold(conn, ct) == cg
              and ta._player_journey()["pending_event"]["toll_outcome"]["outcome"] == "refused"
              and len(stub.session_history) == 0, str(r1))
        # A haggle lands first: the hand-over pays the agreed price.
        ta.note_toll_turn(kid, {"ctype": "haggle", "band": "success"}, None)
        agreed = tolls.owed(ta._player_journey()["pending_event"]["toll_outcome"], heads)
        _set_gold(conn, pid, 5000)
        cg = _title_gold(conn, ct)
        r2 = ta.toll_hand_over()
        beat = f"*The toll is counted into the keeper's box: {fmt(agreed)}.*"
        st = ta._player_journey()["pending_event"]["toll_outcome"]
        check("4c: the hand-over pays the (haggled) toll once and says so in the transcript",
              r2.get("ok") is True and r2.get("cost") == agreed and r2.get("beat") == beat
              and _char_gold(conn, pid) == 5000 - agreed
              and _title_gold(conn, ct) == cg + _tolled(conn, ct, agreed)
              and st["outcome"] == "paid" and st["cost"] == agreed
              and (r2.get("toll") or {}).get("decisive") is True
              and len(stub.session_history) == 1
              and tuple(stub.session_history[-1]) == ("Narrator", beat),
              f"{r2} {st} {list(stub.session_history)}")
        r3 = ta.toll_hand_over()
        check("4c: a second hand-over is refused: one charge, one credit, one beat",
              r3.get("ok") is False and r3.get("reason") == "The toll is already settled."
              and _char_gold(conn, pid) == 5000 - agreed
              and _title_gold(conn, ct) == cg + _tolled(conn, ct, agreed) and len(stub.session_history) == 1,
              str(r3))
        desc = te.describe(conn, ta._player_journey(), ta._player_journey()["pending_event"])
        journal.clear()
        jz = ta._player_journey()
        out = te.resolve(conn, jz, jz["pending_event"], "ride_through")
        check("4c: the paid flag rides through with no second charge",
              [c["id"] for c in desc["choices"]] == ["ride_through"]
              and out["narration"] == "The keeper counts the coin into the box and lifts the bar."
              and journal == [f"Paid {fmt(agreed)} at {house['name']}."]
              and _char_gold(conn, pid) == 5000 - agreed
              and _title_gold(conn, ct) == cg + _tolled(conn, ct, agreed), f"{out} {journal}")
        tick_engine.register_journey(jz)
    finally:
        if had_main is None:
            sys.modules.pop("main", None)
        else:
            sys.modules["main"] = had_main

    # -- the Toll wedge's armed intents ------------------------------------
    code, col = _halt("probe_4c_intent")
    kid = ((col or {}).get("keeper") or {}).get("id") if code == 200 else None
    if not kid:
        check("4c: a second toll halt for the intents", False, f"{code} {col}")
        return
    check("4c: an armed toll intent is read off the keeper's tokens",
          ta.toll_intent([{"verb": "bribe", "target_cid": kid}]) == ("bribery", kid)
          and ta.toll_intent([{"verb": "haggle", "target_cid": kid}]) == ("haggle", kid)
          and ta.toll_intent([{"verb": "intimidate", "target_cid": kid}]) == ("intimidation", kid)
          and ta.toll_intent([{"verb": "bribe", "target_cid": pid}]) is None
          and ta.toll_intent([{"verb": "hug", "target_cid": kid}]) is None)

    class _Referee:
        """The stand-in main for the roll. There is no referee any more (deed
        channel A3 retired the per-turn classifier): the wedge's intent is an
        attempt chip at the stake main gives it ("favour" -> average), and
        the bribe's coin is the TOKEN's amount, never the words."""
        character_moods = {}
        character_locations = locations

        def _mood_now(self, c):
            return de.now_abs(c)

    kname = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": kid})[0][0]
    keeper = {"id": kid, "name": kname, "visible_traits": [], "is_noble": False, "age": 40}
    lines = {"bribery": "Here are twelve pence, 12 pence, for your trouble; lift the bar.",
             "haggle": "Two pennies a head is robbery; take half and be glad of it.",
             "intimidation": "Lift that bar or my guards will lift it, and you with it."}
    ok_all, notes = True, []
    for ctype, line in lines.items():
        jz = ta._player_journey()
        jz["pending_event"]["toll_outcome"] = tolls.fresh_outcome(rate)
        jz["pending_event"]["key"] = f"probe_4c_{ctype}_toll_0"
        tick_engine.register_journey(jz)
        _set_gold(conn, pid, 5000)
        me = {"id": pid, "name": "Probe Lord", "gold": 5000}
        import dialogue_actions as dax
        dax.GOLD_MOVES.clear()
        _d, roll = parley_turn._run_challenge(
            _Referee(), conn, None, me, keeper, line, trade_side_effects=True,
            tag="probe", player=me,
            attempt={"ctype": ctype, "stake": "favour", "target_cid": kid,
                     "amount": 12 if ctype == "bribery" else 0})
        before = dict(ta._player_journey()["pending_event"]["toll_outcome"])
        st = ta.note_toll_turn(kid, roll, None)
        want = tolls.next_outcome(before, roll)["outcome"]
        good = (roll is not None and roll["ctype"] == ctype and roll["tier"] == "average"
                and st and st["outcome"] == want)
        notes.append(f"{ctype}:{(roll or {}).get('band')}->{(st or {}).get('outcome')}")
        ok_all = ok_all and good
    check("4c: the armed type rolls (bribe, haggle, lean on) at the wedge's stake, "
          "average, and the flag follows the roll", ok_all, "; ".join(notes))
    print(f"NOTE: armed intents rolled {'; '.join(notes)}")
    # The referee that judged a difficulty for the wedge to keep is retired
    # (deed channel A3); the stake picks the tier now, and a harder stake is a
    # harder roll for the same armed type.
    from db import challenge as _chal_4c
    check("4c: the stake, not a referee, names the armed type's difficulty",
          (_chal_4c.attempt_verdict("haggle", "against") or {}).get("tier") == "hard"
          and (_chal_4c.attempt_verdict("haggle", "favour") or {}).get("tier") == "average")
    code, _off = _status_of(ta.travel_column, ta.ColumnBody(on=False, toll=True))
    check("4c: the toll talk's own dismount does take the column down",
          code == 200 and locations.get(kid) != ta.COLUMN_ROOM_ID)
    tick_engine._save_journeys([])
    ta._save_pending(None)
    if orig_loc is None:
        locations.pop(pid, None)
    else:
        locations[pid] = orig_loc


def _county_of(engine, nid):
    from db.travel_model import county_of
    return county_of(engine, nid)


def main():
    work = tempfile.mkdtemp(prefix="toll_house_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "toll_house_probe"))
            ph.assert_single_identity()
            run(conn, work)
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
