"""Sea lanes and ports (Commodities Wave 3, Phase A2).

Builds and caches the static maritime graph per Kuzu connection (`_W` pattern
from `merchant_travel.py`) in three queries:
  1. `LocationNode` rows with `type = 'Sea'` (id, x, y, polygon).
  2. `BORDERS` edges among `Sea` nodes and between `Sea` and `County` nodes.
  3. `Settlement` nodes (`type = 'Settlement'`) under `County` nodes via
     `CONTAINS`, with county and settlement blobs.

A POTENTIAL port is a `Settlement` (Town or City by `econ_catalog._settlement_rank`;
`type = 'Village'` is never a port) whose county `BORDERS` at least one true
`Sea` node (`type = 'Sea'`, never `'Lake'`) and whose `(x, y)` lies within
`PORT_REACH = 25` map units of the exterior of one of those `Sea` polygons.
An ACTIVE port (`ports()`, what every cog and lane reads) is a potential port that is a
City or whose county has a built `harbour` (county blob `works.built`) - scarcity v2.4, F08.
`potential_ports()` is every potential port (the harbour work's gate); `invalidate()` drops the
cache when a harbour is finished.
"""
from collections import deque
import heapq
import json
import math

from shapely.geometry import Point, Polygon

from db import econ_catalog as ec
from db import open_country as oc

COG_UNITS_PER_DAY = 220
SAILING_MINUTES_PER_DAY = 480
PORT_REACH = 25.0

_W = {"conn": None, "builds": 0}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _loads(raw):
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _parse_ring(raw_poly):
    if not raw_poly:
        return None
    try:
        rings = json.loads(raw_poly)
    except (TypeError, ValueError):
        return None
    if not isinstance(rings, list) or not rings:
        return None
    ring = rings[0]
    if not isinstance(ring, list) or len(ring) < 3:
        return None
    return ring


def _cum_distances(path_points):
    cum = [0.0]
    for i in range(len(path_points) - 1):
        a, b = path_points[i], path_points[i + 1]
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return cum


def _point_at_fraction(path_points, cum, frac):
    total = cum[-1] or 1.0
    target = max(0.0, min(1.0, frac)) * total
    for i in range(len(cum) - 1):
        if cum[i + 1] >= target:
            seg = (cum[i + 1] - cum[i]) or 1.0
            t = (target - cum[i]) / seg
            a, b = path_points[i], path_points[i + 1]
            return [
                round(a[0] + (b[0] - a[0]) * t, 3),
                round(a[1] + (b[1] - a[1]) * t, 3),
            ]
    return [round(float(path_points[-1][0]), 3), round(float(path_points[-1][1]), 3)]


def _build_world(conn):
    # Query 1: Sea nodes (id, x, y, polygon)
    seas = {}
    all_xs, all_ys = [], []
    for sid, sx, sy, raw_poly in _rows(
        conn,
        "MATCH (s:LocationNode) WHERE s.type = 'Sea' "
        "RETURN s.id, s.x, s.y, s.polygon ORDER BY s.id",
    ):
        fx = float(sx if sx is not None else 0.0)
        fy = float(sy if sy is not None else 0.0)
        all_xs.append(fx)
        all_ys.append(fy)
        ring = _parse_ring(raw_poly)
        poly = None
        if ring:
            try:
                poly = Polygon(ring)
                bx0, by0, bx1, by1 = poly.bounds
                all_xs.extend((float(bx0), float(bx1)))
                all_ys.extend((float(by0), float(by1)))
            except Exception:
                poly = None
        seas[sid] = {
            "id": sid,
            "x": fx,
            "y": fy,
            "poly": poly,
        }

    # Query 2: BORDERS among Sea nodes and between Sea and County nodes
    sea_adj = {sid: set() for sid in seas}
    sea_counties_set = {sid: set() for sid in seas}
    county_seas_set = {}
    for sid, bid, btype in _rows(
        conn,
        "MATCH (s:LocationNode)-[:BORDERS]-(b:LocationNode) "
        "WHERE s.type = 'Sea' AND b.type IN ['Sea', 'County'] "
        "RETURN s.id, b.id, b.type ORDER BY s.id, b.id",
    ):
        if sid not in seas:
            continue
        if btype == "Sea":
            if bid in seas and bid != sid:
                sea_adj[sid].add(bid)
                sea_adj[bid].add(sid)
        elif btype == "County" and bid:
            sea_counties_set[sid].add(bid)
            county_seas_set.setdefault(bid, set()).add(sid)

    sea_adj_sorted = {sid: sorted(nbrs) for sid, nbrs in sea_adj.items()}
    sea_counties = {sid: sorted(cids) for sid, cids in sea_counties_set.items()}
    county_seas = {cid: sorted(sids) for cid, sids in county_seas_set.items()}

    # Connected components of the Sea-Sea BORDERS graph
    comp_of_sea = {}
    components = {}
    comp_order = []
    visited = set()
    for sid in sorted(seas):
        if sid in visited:
            continue
        comp_members = []
        q = deque([sid])
        visited.add(sid)
        while q:
            cur = q.popleft()
            comp_members.append(cur)
            for nxt in sea_adj_sorted.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        comp_members.sort()
        comp_id = comp_members[0]
        components[comp_id] = comp_members
        comp_order.append(comp_id)
        for m in comp_members:
            comp_of_sea[m] = comp_id

    # Query 3: Town/City settlements (LocationNode type='Settlement') with their county
    ports_map = {}
    potential_map = {}
    port_meta = {}
    settlements = {}
    for cid, cx, cy, c_raw_blob, sid, sname, stype, sx, sy, s_raw_blob in _rows(
        conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE c.type = 'County' AND s.type = 'Settlement' "
        "RETURN c.id, c.x, c.y, c.blob, s.id, s.name, s.type, s.x, s.y, s.blob "
        "ORDER BY c.id, s.id",
    ):
        if cx is not None and cy is not None:
            all_xs.append(float(cx))
            all_ys.append(float(cy))
        fsx = float(sx if sx is not None else 0.0)
        fsy = float(sy if sy is not None else 0.0)
        cblob = _loads(c_raw_blob)
        sblob = _loads(s_raw_blob)
        rank = ec._settlement_rank(
            {"id": sid, "type": stype, "name": sname or "", "blob": sblob},
            cblob,
        )
        settlements[sid] = {
            "id": sid,
            "county": cid,
            "x": fsx,
            "y": fsy,
            "rank": rank,
            "name": sname or sid,
        }
        c_seas = county_seas.get(cid)
        if not c_seas or rank not in ("Town", "City"):
            continue
        pt = Point(fsx, fsy)
        best_dist = float("inf")
        best_sea = None
        near_seas = []
        for sea_id in c_seas:
            snode = seas[sea_id]
            poly = snode["poly"]
            if poly is not None and not poly.is_empty:
                d = float(poly.exterior.distance(pt))
            else:
                d = math.hypot(fsx - snode["x"], fsy - snode["y"])
            if d < best_dist:
                best_dist = d
                best_sea = sea_id
            if d <= PORT_REACH:
                near_seas.append(sea_id)
        if best_dist <= PORT_REACH and best_sea is not None:
            best_comp = comp_of_sea[best_sea]
            comp_near = [s for s in near_seas if comp_of_sea.get(s) == best_comp]
            harbour = harbour_built(cblob)
            potential_map[sid] = {
                "county": cid,
                "seas": list(c_seas),
                "component": best_comp,
                "x": fsx,
                "y": fsy,
                "rank": rank,
                "dist": round(best_dist, 4),
                # the county's wealth (the day-1 harbour seeding picks the richest town) and
                # whether this port is open to ships (scarcity v2.4, F08)
                "wealth": float(cblob.get("wealth_mult") or 1.0),
                "active": bool(rank == "City" or harbour),
            }
            if potential_map[sid]["active"]:
                ports_map[sid] = potential_map[sid]
            port_meta[sid] = {
                "near_seas": comp_near if comp_near else [best_sea],
                "best_sea": best_sea,
                "name": sname or sid,
            }

    if all_xs and all_ys:
        min_x, max_x = min(all_xs), max(all_xs)
        min_y, max_y = min(all_ys), max(all_ys)
    else:
        min_x, min_y, max_x, max_y = 0.0, 0.0, 1000.0, 1000.0

    edge_sea_map = {}
    for comp_id, members in components.items():
        def _edge_key(sea_id):
            sn = seas[sea_id]
            d_cent = min(
                abs(sn["x"] - min_x),
                abs(max_x - sn["x"]),
                abs(sn["y"] - min_y),
                abs(max_y - sn["y"]),
            )
            return (round(d_cent, 4), sea_id)

        edge_sea_map[comp_id] = min(members, key=_edge_key)

    return {
        "seas": seas,
        "sea_adj": sea_adj_sorted,
        "sea_counties": sea_counties,
        "county_seas": county_seas,
        "comp_of_sea": comp_of_sea,
        "components": components,
        "comp_order": comp_order,
        "ports": ports_map,
        "potential": potential_map,
        "port_meta": port_meta,
        "settlements": settlements,
        "edge_sea": edge_sea_map,
        "bounds": (min_x, min_y, max_x, max_y),
        "cove_seas": None,
    }


def _world(conn):
    if _W["conn"] is not conn:
        _W.update(_build_world(conn))
        _W["builds"] += 1
        _W["conn"] = conn
    return _W


def harbour_built(county_blob) -> bool:
    """True when the county blob records a built harbour (`works.built["harbour"]`)."""
    works = county_blob.get("works") if isinstance(county_blob, dict) else None
    built = works.get("built") if isinstance(works, dict) else None
    return isinstance(built, dict) and "harbour" in built


def ports(conn) -> dict:
    """Return `{sid: {"county", "seas", "component", "x", "y", "rank", "dist", "wealth",
    "active"}}` for every ACTIVE port Settlement: a coastal Town/City within PORT_REACH that is a
    City or whose county has a built harbour (scarcity v2.4, F08). Ships call only here."""
    w = _world(conn)
    return {sid: dict(info, seas=list(info["seas"])) for sid, info in w["ports"].items()}


def potential_ports(conn) -> dict:
    """Every coastal Town/City within PORT_REACH, active or not (same shape as `ports`, with
    `active` telling which): the harbour work's gate and what a coastal town could become."""
    w = _world(conn)
    return {sid: dict(info, seas=list(info["seas"])) for sid, info in w["potential"].items()}


def invalidate(conn=None) -> None:
    """Drop the cached sea graph (and its ports) so the next read rebuilds it from the county
    blobs: called when a harbour is finished or seeded, since the cache never expires by itself
    (scarcity v2.4, F08). Safe to call with any connection."""
    _W["conn"] = None


def water_bearing(conn, sid):
    """Unit (dx, dy) from the coastal Settlement `sid` toward its nearest water (the exterior of
    its nearest bordering Sea polygon, else that sea's centroid), in map units, or None when `sid`
    is no coastal Town/City. A ship brings a passenger in from this side (town_arrival's by-sea
    approach: the road mouth nearest the water when the town has no Docks slot)."""
    w = _world(conn)
    info = w["potential"].get(sid)
    meta = w["port_meta"].get(sid)
    if not info or not meta:
        return None
    sea = w["seas"].get(meta.get("best_sea"))
    if not sea:
        return None
    x, y = float(info["x"]), float(info["y"])
    tx, ty = float(sea["x"]), float(sea["y"])
    poly = sea.get("poly")
    if poly is not None and not poly.is_empty:
        try:
            ext = poly.exterior
            near = ext.interpolate(ext.project(Point(x, y)))
            tx, ty = float(near.x), float(near.y)
        except Exception:
            pass
    dx, dy = tx - x, ty - y
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 1e-9 else None


def _resolve_sea_id(w, sea_or_ref):
    if isinstance(sea_or_ref, str):
        if sea_or_ref in w["seas"]:
            return sea_or_ref
        if sea_or_ref in w["port_meta"]:
            return w["port_meta"][sea_or_ref]["best_sea"]
        if sea_or_ref in w["potential"]:
            seas_list = w["potential"][sea_or_ref].get("seas") or []
            return seas_list[0] if seas_list else None
    elif isinstance(sea_or_ref, (list, tuple)) and len(sea_or_ref) == 2:
        try:
            px, py = float(sea_or_ref[0]), float(sea_or_ref[1])
        except (TypeError, ValueError):
            return None
        if not w["seas"]:
            return None
        return min(
            sorted(w["seas"]),
            key=lambda sid: math.hypot(w["seas"][sid]["x"] - px, w["seas"][sid]["y"] - py),
        )
    return None


def component_of(conn, sea_id):
    """Return the component identifier of `sea_id` (or None if not a Sea)."""
    w = _world(conn)
    if isinstance(sea_id, str) and sea_id in w["comp_of_sea"]:
        return w["comp_of_sea"][sea_id]
    resolved = _resolve_sea_id(w, sea_id)
    if resolved is not None:
        return w["comp_of_sea"].get(resolved)
    return None


def _components_for_node(w, node_id):
    if not isinstance(node_id, str):
        return set()
    if node_id in w["potential"]:
        comp = w["potential"][node_id].get("component")
        return {comp} if comp is not None else set()
    if node_id in w["comp_of_sea"]:
        return {w["comp_of_sea"][node_id]}
    if node_id in w["county_seas"]:
        return {w["comp_of_sea"][s] for s in w["county_seas"][node_id] if s in w["comp_of_sea"]}
    return set()


def same_waters(conn, sid_a, sid_b) -> bool:
    """True when `sid_a` and `sid_b` lie on the same connected Sea component."""
    if not sid_a or not sid_b:
        return False
    w = _world(conn)
    comps_a = _components_for_node(w, sid_a)
    comps_b = _components_for_node(w, sid_b)
    return bool(comps_a and comps_b and (comps_a & comps_b))


def edge_sea(conn, component):
    """Return the `sea_id` in `component` nearest the map's bounding edge."""
    w = _world(conn)
    if isinstance(component, str):
        if component in w["edge_sea"]:
            return w["edge_sea"][component]
        if component in w["comp_of_sea"]:
            return w["edge_sea"].get(w["comp_of_sea"][component])
        if component in w["potential"]:
            return w["edge_sea"].get(w["potential"][component]["component"])
    elif isinstance(component, int) and not isinstance(component, bool):
        if 0 <= component < len(w["comp_order"]):
            return w["edge_sea"].get(w["comp_order"][component])
    return None


def coast_counties(conn, sea_id) -> list:
    """Return the sorted list of County IDs bordering `sea_id`."""
    w = _world(conn)
    sid = sea_id if (isinstance(sea_id, str) and sea_id in w["sea_counties"]) else _resolve_sea_id(w, sea_id)
    if sid is None:
        return []
    return list(w["sea_counties"].get(sid, ()))


def cove_seas(conn) -> set:
    """Return the set of `sea_id`s bordering any County that holds a
    "Smuggler's Cove" landmark node."""
    w = _world(conn)
    if w["cove_seas"] is not None:
        return set(w["cove_seas"])

    cove_counties = set()
    try:
        from db import outlaw_sites as _os
        _cove_active = _os.is_cove_active
    except Exception:
        _cove_active = None

    def _active(sid_val):
        if _cove_active is None:
            return True
        try:
            return bool(_cove_active(conn, sid_val))
        except Exception:
            return True

    # 2-hop wilderness landmarks: (County)-[:CONTAINS]->(WildernessPoint)-[:CONTAINS]->(Structure)
    for cid, sid, sname, raw_blob in _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(p:LocationNode)"
        "-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
        "RETURN c.id, s.id, s.name, s.blob ORDER BY c.id, s.id",
    ):
        if str(sid or "").endswith("_scene"):
            continue
        blob = _loads(raw_blob)
        if oc.kind_of(blob, sname) == "Smuggler's Cove" and _active(sid):
            cove_counties.add(cid)

    # 1-hop direct landmarks under County (fallback for synthetic/old-world layouts)
    for cid, nid, ntype, nname, raw_blob in _rows(
        conn,
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(n:LocationNode) "
        "WHERE n.type IN ['Structure', \"Smuggler's Cove\"] "
        "RETURN c.id, n.id, n.type, n.name, n.blob ORDER BY c.id, n.id",
    ):
        if str(nid or "").endswith("_scene"):
            continue
        blob = _loads(raw_blob)
        if (ntype == "Smuggler's Cove" or oc.kind_of(blob, nname) == "Smuggler's Cove") and _active(nid):
            cove_counties.add(cid)

    out = set()
    for cid in sorted(cove_counties):
        for sea_id in w["county_seas"].get(cid, ()):
            out.add(sea_id)
    w["cove_seas"] = frozenset(out)
    return set(out)


def _shortest_sea_chain(w, start_seas, end_seas, start_xy=None, end_xy=None):
    seas = w["seas"]
    adj = w["sea_adj"]
    starts = [s for s in start_seas if s in seas]
    ends = {s for s in end_seas if s in seas}
    if not starts or not ends:
        return None
    end_comps = {w["comp_of_sea"].get(s) for s in ends}
    starts = [s for s in starts if w["comp_of_sea"].get(s) in end_comps]
    if not starts:
        return None

    # Multi-source Dijkstra over the Sea-Sea BORDERS graph (centroid distance).
    # Ties in sea-to-sea centroid distance are broken by endpoint proximity and node IDs.
    pq = []
    best = {}
    for s in sorted(starts):
        tie = 0.0
        if start_xy is not None:
            tie += math.hypot(seas[s]["x"] - start_xy[0], seas[s]["y"] - start_xy[1])
        state = (0.0, round(tie, 4), (s,))
        best[s] = state[:2]
        heapq.heappush(pq, state)

    best_goal = None
    while pq:
        sea_dist, tie_dist, chain = heapq.heappop(pq)
        cur = chain[-1]
        if (sea_dist, tie_dist) > best.get(cur, (float("inf"), float("inf"))):
            continue
        if cur in ends:
            goal_tie = tie_dist
            if end_xy is not None:
                goal_tie = round(
                    goal_tie + math.hypot(seas[cur]["x"] - end_xy[0], seas[cur]["y"] - end_xy[1]),
                    4,
                )
            cand = (round(sea_dist, 6), goal_tie, chain)
            if best_goal is None or cand < best_goal:
                best_goal = cand
            continue
        cx, cy = seas[cur]["x"], seas[cur]["y"]
        for nbr in adj.get(cur, ()):
            step = math.hypot(seas[nbr]["x"] - cx, seas[nbr]["y"] - cy)
            nd = round(sea_dist + step, 6)
            nt = (nd, tie_dist)
            if nt < best.get(nbr, (float("inf"), float("inf"))):
                best[nbr] = nt
                heapq.heappush(pq, (nd, tie_dist, chain + (nbr,)))

    return list(best_goal[2]) if best_goal is not None else None


def _build_sea_itinerary(w, src_id, src_xy, dst_id, dst_xy, sea_nodes, dest_county="", outland=False):
    if not sea_nodes:
        return None
    seas = w["seas"]
    node_path = [src_id] + list(sea_nodes) + [dst_id]

    # Build coordinate waypoints and edge spans.
    # When an outland endpoint is itself the first/last sea node, avoid a 0-length
    # duplicate coordinate vertex while keeping node_path = [src_id, *sea_nodes, dst_id].
    waypoints = []
    for nid in node_path:
        if nid == src_id:
            pt = [float(src_xy[0]), float(src_xy[1])]
        elif nid == dst_id:
            pt = [float(dst_xy[0]), float(dst_xy[1])]
        else:
            pt = [float(seas[nid]["x"]), float(seas[nid]["y"])]
        if waypoints and waypoints[-1][0] == nid:
            continue
        waypoints.append((nid, pt))

    if len(waypoints) < 2:
        waypoints = [
            (src_id, [float(src_xy[0]), float(src_xy[1])]),
            (dst_id, [float(dst_xy[0]), float(dst_xy[1])]),
        ]

    path_pts = [pt for _nid, pt in waypoints]
    spans = []
    total_dist = 0.0
    mins_per_unit = float(SAILING_MINUTES_PER_DAY) / float(COG_UNITS_PER_DAY)
    for i in range(len(waypoints) - 1):
        u_id, a = waypoints[i]
        v_id, b = waypoints[i + 1]
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        total_dist += d
        mins = max(0.5, d * mins_per_unit)
        sea_here = (
            u_id if u_id in seas else
            v_id if v_id in seas else
            sea_nodes[0]
        )
        spans.append({
            "from": u_id,
            "to": v_id,
            "start_idx": i,
            "end_idx": i + 1,
            "distance": d,
            "minutes": mins,
            "road": "sea",
            "sea_node": sea_here,
        })

    cum = _cum_distances(path_pts)
    poly_dist = cum[-1] or 1.0
    riding_total = max(1.0, sum(sp["minutes"] for sp in spans))

    span_starts = []
    acc = 0.0
    for sp in spans:
        span_starts.append(acc)
        acc += sp["minutes"]

    def frac_at_minute(m):
        m = max(0.0, min(riding_total, m))
        for sp, start in zip(spans, span_starts):
            if m <= start + sp["minutes"] or sp is spans[-1]:
                local = (m - start) / (sp["minutes"] or 1.0)
                local = max(0.0, min(1.0, local))
                d0, d1 = cum[sp["start_idx"]], cum[sp["end_idx"]]
                return (d0 + (d1 - d0) * local) / poly_dist
        return 1.0

    def spans_between(m0, m1):
        out = []
        for sp, start in zip(spans, span_starts):
            if start + sp["minutes"] > m0 and start < m1:
                out.append(sp)
        return out or [spans[-1]]

    legs = []
    leg_counties = []
    m0 = 0.0
    leg_no = 1
    day_limit = float(SAILING_MINUTES_PER_DAY)
    while m0 < riding_total - 0.5:
        m1 = min(m0 + day_limit, riding_total)
        if m1 >= riding_total - 0.5:
            m1 = riding_total
            stop = {"type": "arrive"}
            choice_id = "arrive"
        else:
            pt = _point_at_fraction(path_pts, cum, frac_at_minute(m1))
            stop = {
                "type": "camp",
                "name": "At sea",
                "sea": True,        # the client reads this flag, not the name (travelFormat.isSeaStop)
                "x": pt[0],
                "y": pt[1],
                "detour_min": 0,
            }
            choice_id = "camp"
        leg_spans = spans_between(m0, m1)
        leg_seas = []
        for sp in leg_spans:
            for nid in (sp["from"], sp["to"], sp.get("sea_node")):
                if nid in seas and nid not in leg_seas:
                    leg_seas.append(nid)
        if not leg_seas:
            leg_seas = [sea_nodes[min(len(sea_nodes) - 1, leg_no - 1)]]
        c_seen = []
        for s_id in leg_seas:
            for cid in w["sea_counties"].get(s_id, ()):
                if cid not in c_seen:
                    c_seen.append(cid)
        leg_counties.append(c_seen or ([dest_county] if dest_county else []))
        legs.append({
            "leg": leg_no,
            "m0": round(m0, 1),
            "m1": round(m1, 1),
            "f0": round(frac_at_minute(m0), 5),
            "f1": round(frac_at_minute(m1), 5),
            "edges": [[sp["from"], sp["to"]] for sp in leg_spans],
            "road": "sea",
            "banditry": 0,
            "stop": stop,
            "alternatives": [],
            "choice": choice_id,
            "hard": False,
            "hard_min": 0,
            "sea_node": leg_seas[-1],
            "sea_nodes": leg_seas,
        })
        m0 = m1
        leg_no += 1

    riding_minutes = max(1, int(round(riding_total)))
    res = {
        "from": src_id,
        "to": dst_id,
        "legs": legs,
        "borders": [],
        "tolls": [],
        "riding_minutes": riding_minutes,
        "minutes": riding_minutes,
        "minutes_total": riding_minutes,
        "distance": round(total_dist, 2),
        "path": path_pts,
        "node_path": node_path,
        "nodes": node_path,
        "sea_nodes": list(sea_nodes),
        "leg_counties": leg_counties,
        "by_sea": True,
    }
    if outland:
        res["outland"] = True
    return res


def itinerary(conn, src_sid, dst_sid):
    """Shortest sea itinerary from port `src_sid` to port `dst_sid`, or None when
    either is not a port, `src_sid == dst_sid`, or they do not share a Sea component."""
    if not src_sid or not dst_sid or src_sid == dst_sid:
        return None
    w = _world(conn)
    p_src = w["ports"].get(src_sid)
    p_dst = w["ports"].get(dst_sid)
    if p_src is None or p_dst is None:
        return None
    m_src = w["port_meta"].get(src_sid) or {}
    m_dst = w["port_meta"].get(dst_sid) or {}
    start_seas = m_src.get("near_seas") or p_src["seas"]
    end_seas = m_dst.get("near_seas") or p_dst["seas"]
    sea_nodes = _shortest_sea_chain(
        w,
        start_seas,
        end_seas,
        start_xy=(p_src["x"], p_src["y"]),
        end_xy=(p_dst["x"], p_dst["y"]),
    )
    if not sea_nodes:
        return None
    return _build_sea_itinerary(
        w,
        src_sid,
        (p_src["x"], p_src["y"]),
        dst_sid,
        (p_dst["x"], p_dst["y"]),
        sea_nodes,
        dest_county=p_dst["county"],
        outland=False,
    )


def outland_itinerary(conn, dst_sid):
    """Sea itinerary from `dst_sid`'s component `edge_sea` to port `dst_sid`."""
    if not dst_sid:
        return None
    w = _world(conn)
    p_dst = w["ports"].get(dst_sid)
    if p_dst is None:
        return None
    e_sea = edge_sea(conn, p_dst["component"])
    if not e_sea or e_sea not in w["seas"]:
        return None
    m_dst = w["port_meta"].get(dst_sid) or {}
    end_seas = m_dst.get("near_seas") or p_dst["seas"]
    sea_nodes = _shortest_sea_chain(
        w,
        [e_sea],
        end_seas,
        start_xy=(w["seas"][e_sea]["x"], w["seas"][e_sea]["y"]),
        end_xy=(p_dst["x"], p_dst["y"]),
    )
    if not sea_nodes:
        return None
    sn = w["seas"][e_sea]
    return _build_sea_itinerary(
        w,
        e_sea,
        (sn["x"], sn["y"]),
        dst_sid,
        (p_dst["x"], p_dst["y"]),
        sea_nodes,
        dest_county=p_dst["county"],
        outland=True,
    )


def outland_return(conn, src_sid):
    """Sea itinerary from port `src_sid` back to its component's `edge_sea`."""
    if not src_sid:
        return None
    w = _world(conn)
    p_src = w["ports"].get(src_sid)
    if p_src is None:
        return None
    e_sea = edge_sea(conn, p_src["component"])
    if not e_sea or e_sea not in w["seas"]:
        return None
    m_src = w["port_meta"].get(src_sid) or {}
    start_seas = m_src.get("near_seas") or p_src["seas"]
    sea_nodes = _shortest_sea_chain(
        w,
        start_seas,
        [e_sea],
        start_xy=(p_src["x"], p_src["y"]),
        end_xy=(w["seas"][e_sea]["x"], w["seas"][e_sea]["y"]),
    )
    if not sea_nodes:
        return None
    sn = w["seas"][e_sea]
    e_counties = w["sea_counties"].get(e_sea) or []
    return _build_sea_itinerary(
        w,
        src_sid,
        (p_src["x"], p_src["y"]),
        e_sea,
        (sn["x"], sn["y"]),
        sea_nodes,
        dest_county=e_counties[0] if e_counties else p_src["county"],
        outland=True,
    )
