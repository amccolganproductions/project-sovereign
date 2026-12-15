"""(PLAN_CT2 X1, the user 11-18: "over a limit would get a ferry"; "Yes build both.") ONE crossing rule: what a
road builds where it meets a river, by the water's width, the road and the place. Every caller asks here: the town
plan (its crossing kind), the toll planner (a bridge toll at a bridge, a ferry fare at a ferry, nothing at a ford),
the forge's Ferry Crossing landmarks (where a local road meets a river too wide to bridge) and the open-country
scenes (what a road crossing a river draws).

  a local road         ford <= FORD_MAX_M, timber bridge <= TIMBER_MAX_M, a ferry beyond;
  a king's road, a county seat town or a city
                       a bridge at any width: stone over STONE_OVER_M, timber below (never a ford);
  a village            a ford <= VILLAGE_FORD_MAX_M, a ferry beyond (as every village always was);
  a town               a bridge <= TOWN_BRIDGE_MAX_M (stone over STONE_OVER_M), a ferry beyond.

Gated on the world's marker (settlement_setting.CROSSING_RULE, stamped at forge into each place's setting as
`crossing_rule`): a world without it keeps what it always built. Pure; no `random` draw anywhere.
"""
import math

FORD_MAX_M = 15.0
TIMBER_MAX_M = 80.0         # (X1 tuning) multi-span timber trestles were common to ~60-100 m: a ferry is the big river's
STONE_OVER_M = 25.0          # the client's B1 line (fromSettlement STONE_OVER) is the same
TOWN_BRIDGE_MAX_M = 80.0
VILLAGE_FORD_MAX_M = 28.0    # town_plan's village line, unchanged
KINDS = ("ford", "timber", "stone", "ferry")


def crossing_kind(width_m, road_class="local", place=None, seat=False):
    """'ford' | 'timber' | 'stone' | 'ferry' for water `width_m` metres wide. road_class: 'kings' or anything
    else (a local road); place: None (open country), 'Village', 'Town' or 'City'; seat: a county seat town."""
    w = float(width_m)
    if place == "Village":
        return "ford" if w <= VILLAGE_FORD_MAX_M else "ferry"
    if road_class == "kings" or seat or place == "City":
        return "stone" if w > STONE_OVER_M else "timber"
    if place == "Town":
        if w > TOWN_BRIDGE_MAX_M:
            return "ferry"
        return "stone" if w > STONE_OVER_M else "timber"
    if w <= FORD_MAX_M:
        return "ford"
    return "timber" if w <= TIMBER_MAX_M else "ferry"


def is_bridge(kind):
    return kind in ("timber", "stone")


def plan_kind(kind):
    """The town plan's and the tolls' word: 'bridge' | 'ford' | 'ferry'."""
    return "bridge" if is_bridge(kind) else kind


def width_at(rivers, x, y, reach=2.0):
    """The river's width in metres (river rule 2's curve) at a point on or by it; None with no river within
    `reach` map units. `rivers` is a settlement_setting.Rivers."""
    from db import settlement_setting as ss
    near = rivers.near(x, y, reach)
    if not near:
        return None
    _d, it = near[0]
    from shapely.geometry import Point
    return ss.river_width_m(ss.atlas_width(it, it["line"].project(Point(x, y))), 2)


def river_bearing_at(rivers, x, y):
    """The river's flow bearing (settlement_setting.bearing: 0 = north, +y) at the point nearest (x, y)."""
    from db import settlement_setting as ss
    from shapely.geometry import Point
    near = rivers.near(x, y, 2.0)
    if not near:
        return None
    ln = near[0][1]["line"]
    s = ln.project(Point(x, y))
    a, b = ln.interpolate(max(0.0, s - 0.5)), ln.interpolate(min(ln.length, s + 0.5))
    return None if (a.x, a.y) == (b.x, b.y) else round(ss.bearing(a.x, a.y, b.x, b.y), 1)


MERGE = 0.5       # map units: two river segments meeting at one point cross once (tolls._CROSSING_MERGE)


def points_of(geom):
    """Every crossing point of a road/river intersection (an overlap counts once, at its middle)."""
    out = []
    if geom is None or geom.is_empty:
        return out
    gt = geom.geom_type
    if gt == "Point":
        out.append((geom.x, geom.y))
    elif gt in ("LineString", "LinearRing"):
        mid = geom.interpolate(0.5, normalized=True)
        out.append((mid.x, mid.y))
    elif hasattr(geom, "geoms"):
        for g in geom.geoms:
            out.extend(points_of(g))
    return out


def road_hits(road, river_lines):
    """[(s along the road, x, y)] where the road LineString crosses any of river_lines [(line, bounds)], merged."""
    from shapely.geometry import Point
    rb = road.bounds
    hits = []
    for line, lb in river_lines:
        if lb[0] > rb[2] or lb[2] < rb[0] or lb[1] > rb[3] or lb[3] < rb[1]:
            continue
        try:
            inter = road.intersection(line)
        except Exception:
            continue
        for (x, y) in points_of(inter):
            hits.append((road.project(Point(x, y)), x, y))
    hits.sort()
    out = []
    for h in hits:
        if out and h[0] - out[-1][0] < MERGE:
            continue
        out.append(h)
    return out


def world_crossings(roads, rivers):
    """Every road x river crossing of a world under the rule: [{edge: (a, b), x, y, width_m, road_class, kind}] in
    road order. `roads` a settlement_setting.Roads (its items, one per unordered pair, classed), `rivers` a
    settlement_setting.Rivers. A crossing with no river width (a line the index cannot place) is left out."""
    river_lines = [(it["line"], it["line"].bounds) for it in rivers.items]
    out = []
    for it in roads.items:
        if it["cls"] == "pass":
            continue
        for _s, x, y in road_hits(it["line"], river_lines):
            w = width_at(rivers, x, y)
            if w is None:
                continue
            cls = "kings" if it["cls"] == "kings" else "local"
            out.append({"edge": (it["a"], it["b"]), "x": x, "y": y, "width_m": round(w, 1), "road_class": cls,
                        "kind": crossing_kind(w, cls)})
    return out


def world_rule(conn):
    """The world's crossing rule: 2 when its places were forged with the marker, else 1."""
    r = conn.execute("MATCH (s:LocationNode) WHERE s.type = 'Settlement' AND s.blob CONTAINS '\"crossing_rule\"' "
                     "RETURN count(s)")
    return 2 if r.has_next() and int(r.get_next()[0] or 0) > 0 else 1


def county_crossings(conn, county_id):
    """Every crossing of a county's roads (a road with an end in the county) with what stands there, for the
    works and the toll-house builders: [{edge: [a, b], x, y, width_m, road_class, kind, toll}] where kind is
    'ford' | 'timber' | 'stone' | 'ferry' (an old world's, forged before the rule: 'bridge', as its tolls assumed)
    and toll is None or {id, name, kind} of the toll house barring that road at that crossing."""
    import json
    from db import settlement_setting as ss
    from db import tolls

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    ntype, ncounty = {}, {}
    for i, t in rows("MATCH (n:LocationNode) RETURN n.id, n.type"):
        ntype[i] = t
    for c, i in rows("MATCH (c:LocationNode)-[:CONTAINS]->(n:LocationNode) WHERE c.type = 'County' RETURN c.id, n.id"):
        ncounty.setdefault(i, c)
    road_edges = [{"from": a, "to": b, "travel_cost": c, "path": p} for a, b, c, p in rows(
        "MATCH (a:LocationNode)-[r:HAS_ROAD]->(b:LocationNode) RETURN a.id, b.id, r.travel_cost, r.path")]
    river_edges = [{"from": a, "to": b, "path": p} for a, b, p in rows(
        "MATCH (a:LocationNode)-[e:HAS_RIVER]->(b:LocationNode) RETURN a.id, b.id, e.path")]
    roads = ss.Roads(road_edges, ntype, ncounty)
    roads.items = [it for it in roads.items if county_id in (ncounty.get(it["a"]), ncounty.get(it["b"]))]
    rule = world_rule(conn)
    found = world_crossings(roads, ss.Rivers(river_edges))
    houses = []
    for sid, name, blob, hx, hy in rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(x:LocationNode)-[:CONTAINS]->"
                                        "(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob, s.x, s.y",
                                        {"c": county_id}):
        try:
            b = json.loads(blob) if blob else {}
        except ValueError:
            b = {}
        toll = b.get("toll") if isinstance(b, dict) else None
        k = tolls.toll_kind(name, b)
        if k in ("bridge", "ferry") and isinstance(toll, dict) and len(toll.get("edge") or []) == 2:
            houses.append((sid, name, k, tuple(sorted(toll["edge"])), float(hx or 0.0), float(hy or 0.0)))
    # a road bars one crossing at most (tolls.plan_toll_sites): the house's is the crossing of its road nearest it
    at = {}
    for h in houses:
        cand = [i for i, c in enumerate(found) if tuple(sorted(c["edge"])) == h[3]]
        if cand:
            at[min(cand, key=lambda i: math.hypot(found[i]["x"] - h[4], found[i]["y"] - h[5]))] = h
    out = []
    for i, c in enumerate(found):
        hit = at.get(i)
        out.append({"edge": list(c["edge"]), "x": round(c["x"], 3), "y": round(c["y"], 3), "width_m": c["width_m"],
                    "road_class": c["road_class"], "kind": c["kind"] if rule >= 2 else "bridge",
                    "toll": {"id": hit[0], "name": hit[1], "kind": hit[2]} if hit else None})
    return out


_BUSY = {"City": 3, "Settlement": 2, "Fortification": 2, "Village": 1}


def site_token(c):
    """The toll-house work's site for crossing `c` (county_crossings' row): its road and its point."""
    return f"xing:{c['edge'][0]}|{c['edge'][1]}|{float(c['x']):.3f}|{float(c['y']):.3f}"


def toll_sites(conn, county_id):
    """(PLAN_CT2 X2, the user 11-18: "add toll as a buildable POI at a bridge/ferry without a toll") Where this
    county may raise a toll house: a bridge (an old world's every crossing is one) or a ferry of its own roads
    (county_crossings) that the county HOLDS - the forge's rule (tolls.plan_toll_sites): the nearer of the road's
    two counties - on a road no toll house of any kind bars yet (one a road, as the forge raises them), and not
    within tolls.SITE_DEDUP of a standing house (one bridge, one house). Never a ford. Best first: the King's
    Road, then the busiest road (its two ends: a city 3, a town or a castle 2, a village 1), then by place.
    Returns (sites, had_any): each site the crossing row with `token` (site_token), `toll_kind` ('bridge' |
    'ferry') and `ends` (the road's two end names); had_any = the county holds a bridge or ferry at all (so an
    empty list means every one is tolled already, not that there is none)."""
    import json
    from db import tolls
    found = [c for c in county_crossings(conn, county_id) if c["kind"] != "ford"]
    if not found:
        return [], False

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    ends = sorted({e for c in found for e in c["edge"]})
    info = {i: (n, t) for i, n, t in rows("MATCH (n:LocationNode) WHERE n.id IN $ids RETURN n.id, n.name, n.type",
                                          {"ids": ends})}
    owner = {}
    for c, i in rows("MATCH (c:LocationNode)-[:CONTAINS]->(n:LocationNode) WHERE c.type = 'County' AND n.id IN $ids "
                     "RETURN c.id, n.id ORDER BY c.id", {"ids": ends}):
        owner.setdefault(i, c)
    cids = sorted({county_id} | set(owner.values()))
    polys = {i: tolls._as_poly(pg) for i, pg in rows(
        "MATCH (c:LocationNode) WHERE c.id IN $ids RETURN c.id, c.polygon", {"ids": cids}) if pg}
    barred, houses = set(), []
    for blob, hx, hy in rows("MATCH (s:LocationNode) WHERE s.type = 'Structure' AND s.blob CONTAINS '\"toll\"' "
                             "RETURN s.blob, s.x, s.y"):
        try:
            t = (json.loads(blob) or {}).get("toll")
        except (TypeError, ValueError, AttributeError):
            t = None
        if isinstance(t, dict) and len(t.get("edge") or []) == 2:
            barred.add(tuple(sorted(t["edge"])))
            houses.append((float(hx or 0.0), float(hy or 0.0)))

    def dist(cid, x, y):
        from shapely.geometry import Point
        pg = polys.get(cid)
        if pg is None:
            return float("inf")
        return 0.0 if pg.contains(Point(x, y)) else pg.distance(Point(x, y))

    held = []
    for c in found:
        a, b = c["edge"]
        other = next((owner.get(e) for e in (a, b) if owner.get(e) and owner.get(e) != county_id), None)
        if other and dist(county_id, c["x"], c["y"]) > dist(other, c["x"], c["y"]):
            continue                    # the neighbour's side of the water: his to toll
        held.append(c)
    out = []
    for c in held:
        if c["toll"] or tuple(sorted(c["edge"])) in barred:
            continue
        if any(math.hypot(c["x"] - hx, c["y"] - hy) < tolls.SITE_DEDUP for hx, hy in houses):
            continue
        out.append(dict(c, token=site_token(c), toll_kind="ferry" if c["kind"] == "ferry" else "bridge",
                        ends=[(info.get(e) or (e,))[0] or e for e in c["edge"]]))
    out.sort(key=lambda c: (c["road_class"] != "kings",
                            -sum(_BUSY.get((info.get(e) or ("", ""))[1], 0) for e in c["edge"]), c["token"]))
    return out, bool(held)


FERRY_KIND = "Ferry Crossing"
FERRY_BACK = (0.25, 0.5, 0.75, 1.0)   # map units farther back along the road a landing may stand to clear the water's margin
FERRY_DEDUP = 4.0         # map units: one ferry is one landing, however many roads share it (tolls.SITE_DEDUP)
M_PER_UNIT = 500.0         # wild_map.M_PER_UNIT


def swap_drawn(choices, key):
    """A wild point's landmark pool drew a Ferry Crossing: under the rule a ferry stands only at a ferry site
    (ferry_sites), so the draw is kept and its result swapped, crc-keyed, to another of the pool's kinds by
    their weights - no `random` draw added, removed or moved."""
    import zlib
    others = [(k, float(w)) for k, w in choices if k != FERRY_KIND and w > 0]
    if not others:
        return FERRY_KIND
    t = (zlib.crc32(f"{key}|ferry-swap".encode("utf-8")) % 10000) / 10000.0 * sum(w for _k, w in others)
    for k, w in others:
        if t < w:
            return k
        t -= w
    return others[-1][0]


def ferry_sites(found, roads, rivers, tokens=None, avoid=None, dry=None):
    """The Ferry Crossing landmarks a world raises: one at each crossing of kind 'ferry' (world_crossings), off any
    town's or castle's footprint (`avoid`, a shapely geometry: a town draws its own), one per FERRY_DEDUP. Each
    {edge, x, y (the landing on the bank, back along the road from the water), angle (the bearing from it to the
    water), flow (the river's), width_m, key}; in token order (`tokens`: node id -> a stable string).
    `dry` (x, y) -> bool: a landing stands clear of the drowned margin of a sea, lake or gap edge (siting.WATER_INSET,
    as every wilderness point does): the other bank, then farther back along the road (FERRY_BACK), are tried; a
    crossing with no dry landing there raises no ferry (a landing in the margin is one the player arrives in water at)."""
    from shapely.geometry import Point
    from db import settlement_setting as ss
    tokens = tokens or {}
    line_of = {(it["a"], it["b"]): it["line"] for it in roads.items}
    cand = sorted((c for c in found if c["kind"] == "ferry"),
                  key=lambda c: (tokens.get(c["edge"][0], c["edge"][0]), tokens.get(c["edge"][1], c["edge"][1]),
                                 round(c["x"], 3), round(c["y"], 3)))
    out = []
    for c in cand:
        x, y = c["x"], c["y"]
        if avoid is not None and avoid.contains(Point(x, y)):
            continue
        if any(math.hypot(x - o["cx"], y - o["cy"]) < FERRY_DEDUP for o in out):
            continue
        ln = line_of[c["edge"]]
        s = ln.project(Point(x, y))
        a, b = ln.interpolate(max(0.0, s - 0.3)), ln.interpolate(min(ln.length, s + 0.3))
        dx, dy = b.x - a.x, b.y - a.y
        dl = math.hypot(dx, dy) or 1.0
        key = (f"ferry|{tokens.get(c['edge'][0], c['edge'][0])}|{tokens.get(c['edge'][1], c['edge'][1])}"
               f"|{round(x, 2)},{round(y, 2)}")
        import zlib
        sgn = 1.0 if zlib.crc32(key.encode("utf-8")) % 2 == 0 else -1.0     # which bank: the near or the far
        k0 = (0.5 * float(c["width_m"]) + 6.0) / M_PER_UNIT
        for kk in (sgn * k0, -sgn * k0) + tuple(s_ * (k0 + e) for e in FERRY_BACK for s_ in (sgn, -sgn)):
            bx, by = x - dx / dl * kk, y - dy / dl * kk
            if dry is None or dry(bx, by):
                break
        else:
            continue
        out.append({"edge": list(c["edge"]), "cx": x, "cy": y, "x": bx, "y": by,
                    "angle": round(ss.bearing(bx, by, x, y), 1), "flow": river_bearing_at(rivers, x, y),
                    "width_m": c["width_m"], "key": key})
    return out
