"""Rule-2 river routing (PLAN_RIVERS_I I-b & I-c).

Pure, deterministic coarse river network routing over the Voronoi region graph:
  1. River-routable adjacency across true shared polygon boundaries >= 4.0 map units
     (exact boundary intersection with a 1e-6 precision-sliver fallback that never
     bridges corner-touching cells). Built strictly in all_locations order.
  2. Two-pass Priority-Flood. Pass 1 floods from every water cell (Sea and Lake) over
     every border to find each closed depression and its exact spill height; one deeper
     than `pit_tol` is one `upland_lake_sites` entry. Pass 2 routes from every True Sea
     mouth over land cells (Counties + Mountains; no lake outflows under rule 2), keyed
     by (filled_height, hop_distance, node_ordinal), never entering a deep basin.
  3. Deterministic inland spring selection with farthest-point spacing, guaranteed
     reachable to a True Sea (0 stranded springs) and forming an antichain in the
     drainage forest so every stem has >= 1 hop and joins its parent at a strictly
     interior land cell.
  4. Confluence DAG built via heavy-path decomposition (Strahler order, upstream
     catchment size, hop length, physical length, node_ordinal tie-break), ordered
     topologically: all main stems first, then parent stems strictly before child
     tributaries.

Determinism law: NEVER touches global `random` / `np.random`, NEVER calls `hash()`,
NEVER iterates unordered sets (all loops follow `all_locations` / `node_ordinals`),
all heaps tie-break on `node_ordinal`.
"""

import heapq
import math
from collections import deque

from shapely.geometry import LineString
from shapely.ops import linemerge


MIN_SHARED_BORDER_LEN = 4.0
BORDER_SNAP_TOL = 1e-6
# Calibrated across 20/40/100/300-county maps at 1600x900 and 1000x1000
# (seeds 1066, 4242, 77017, 5150 plus 6 additional 100-county seeds):
# 0.10 in MapNode elevation (~1.2 height_data units on counties) fills >99.6% of
# land and clears single-cell Voronoi sampling ripples (<=0.09) while preserving
# genuine deeper multi-cell inland basins (depth 0.14-0.46) as upland-lake sites.
DEFAULT_PIT_TOL = 0.10

_LAND_TYPES = ("County", "Mountain")
_WATER_TYPES = ("Sea", "Lake")


def _collect_lines(geom):
    """Recursively collect non-empty LineString components from a Shapely geometry."""
    if geom is None or geom.is_empty:
        return []
    gt = geom.geom_type
    if gt == "LineString":
        return [geom] if geom.length > 0.0 else []
    if gt in ("MultiLineString", "GeometryCollection"):
        out = []
        for g in geom.geoms:
            out.extend(_collect_lines(g))
        return out
    return []


def _canonicalize_linestring(line):
    """Clean consecutive duplicate vertices and orient deterministically by endpoints."""
    raw = list(line.coords)
    cleaned = []
    for pt in raw:
        x, y = float(pt[0]), float(pt[1])
        if not cleaned or math.hypot(x - cleaned[-1][0], y - cleaned[-1][1]) >= 1e-9:
            cleaned.append((x, y))
    if len(cleaned) < 2:
        return None
    p0 = (round(cleaned[0][0], 6), round(cleaned[0][1], 6))
    p1 = (round(cleaned[-1][0], 6), round(cleaned[-1][1], 6))
    if p0 > p1:
        cleaned.reverse()
    return LineString(cleaned)


def _longest_merged_line(lines):
    """Merge contiguous segments and pick the longest contiguous LineString deterministically."""
    if not lines:
        return None
    if len(lines) == 1:
        parts = [lines[0]]
    else:
        merged = linemerge(lines)
        parts = _collect_lines(merged)
    if not parts:
        return None

    best = None
    best_key = None
    for part in parts:
        canon = _canonicalize_linestring(part)
        if canon is None:
            continue
        c0 = canon.coords[0]
        c1 = canon.coords[-1]
        key = (
            round(float(canon.length), 9),
            round(float(c0[0]), 6),
            round(float(c0[1]), 6),
            round(float(c1[0]), 6),
            round(float(c1[1]), 6),
        )
        if best_key is None or key > best_key:
            best_key = key
            best = canon
    return best


def extract_shared_border(poly1, poly2, min_len=MIN_SHARED_BORDER_LEN, snap_tol=BORDER_SNAP_TOL,
                          bnd1=None, bnd2=None):
    """Extract the longest contiguous true shared boundary segment >= `min_len`.

    Uses exact boundary intersection first. Only when exact intersection fails and
    `poly1.distance(poly2) <= snap_tol` (1e-6 map units — catching float64 ULP cracks
    from perturbed Voronoi edges without ever bridging corner-touching cells), falls
    back to a symmetric `snap_tol` boundary-buffer check. `bnd1` / `bnd2` are optional
    cached `(boundary, lazy buffered boundary)` holders (build_river_adjacency).
    """
    b1 = bnd1 if bnd1 is not None else _Boundary(poly1, snap_tol)
    b2 = bnd2 if bnd2 is not None else _Boundary(poly2, snap_tol)
    best = _longest_merged_line(_collect_lines(b1.line.intersection(b2.line)))
    if best is not None and best.length >= min_len:
        return best

    if snap_tol > 0.0 and poly1.distance(poly2) <= snap_tol:
        l1 = _longest_merged_line(_collect_lines(b1.line.intersection(b2.buffered())))
        if l1 is not None and l1.length >= min_len:
            l2 = _longest_merged_line(_collect_lines(b2.line.intersection(b1.buffered())))
            if l2 is not None and l2.length >= min_len:
                return l1
    return None


class _Boundary:
    """A cell's boundary, and its snap_tol buffer built once on first need (#32)."""

    def __init__(self, poly, snap_tol):
        self.line = poly.boundary
        self._tol = snap_tol
        self._buf = None

    def buffered(self):
        if self._buf is None:
            self._buf = self.line.buffer(self._tol)
        return self._buf


def build_river_adjacency(
    all_locations,
    true_seas,
    border_set,
    min_border_len=MIN_SHARED_BORDER_LEN,
    snap_tol=BORDER_SNAP_TOL,
):
    """Build deterministic river-routable adjacency in `all_locations` order.

    Only pairs where at least one side is land (County/Mountain) and the other is
    land or a True Sea (never Lake, never Sea-Sea) and sharing a contiguous true
    boundary >= `min_border_len` are river-routable.

    Also builds `water_border_adj` (every `border_set` pair) for the water-hop counts
    and the basin flood. Pairs are visited in (ordinal i, ordinal j > i) order — the
    order of the old all-pairs loop — but only the bordering ones (#31).
    """
    node_ordinals = {n.id: idx for idx, n in enumerate(all_locations)}
    nodes_by_id = {n.id: n for n in all_locations}
    river_adj = {n.id: [] for n in all_locations}
    water_border_adj = {n.id: [] for n in all_locations}
    shared_borders = {}

    is_land = [n.node_type in _LAND_TYPES for n in all_locations]
    is_true_sea = [n.id in true_seas for n in all_locations]
    polys = [getattr(n, "shapely_poly", None) for n in all_locations]
    bnds = [_Boundary(p, snap_tol) if p is not None else None for p in polys]

    pairs = sorted({
        (min(node_ordinals[a], node_ordinals[b]), max(node_ordinals[a], node_ordinals[b]))
        for a, b in border_set
        if a in node_ordinals and b in node_ordinals and a != b
    })
    for i, j in pairs:
        u_id = all_locations[i].id
        v_id = all_locations[j].id
        water_border_adj[u_id].append(v_id)
        water_border_adj[v_id].append(u_id)
        if polys[i] is None or polys[j] is None:
            continue
        # Routable pairs: (land, land) or (land, True Sea). Never Lake or Sea-Sea.
        if not ((is_land[i] and (is_land[j] or is_true_sea[j])) or (is_true_sea[i] and is_land[j])):
            continue
        line = extract_shared_border(polys[i], polys[j], min_len=min_border_len, snap_tol=snap_tol,
                                     bnd1=bnds[i], bnd2=bnds[j])
        if line is not None:
            river_adj[u_id].append(v_id)
            river_adj[v_id].append(u_id)
            shared_borders[(u_id, v_id)] = line
            shared_borders[(v_id, u_id)] = line

    return river_adj, shared_borders, water_border_adj, node_ordinals, nodes_by_id


def _component(start_id, allowed, adj, seen):
    """BFS component of `start_id` within `allowed` (a set), in adjacency order."""
    comp = [start_id]
    seen.add(start_id)
    q = deque([start_id])
    while q:
        for nb in adj[q.popleft()]:
            if nb in allowed and nb not in seen:
                seen.add(nb)
                comp.append(nb)
                q.append(nb)
    return comp


def _basin_flood(all_locations, nodes_by_id, node_ordinals, water_border_adj):
    """Pass 1: unrestricted Priority-Flood from EVERY water cell (Sea and sea-level Lake, at
    0.0) over every border (#4, #5). Returns each land cell's water level `full[v]`: its own
    height, or — for a cell in a closed depression — the depression's spill height, which is
    the same for every cell of a connected depression (two touching drowned cells share one
    surface). A lakeshore or cove cell drains straight to its water, so it is never a basin."""
    full = {}
    pq = []
    for n in all_locations:
        if n.node_type in _WATER_TYPES:
            full[n.id] = 0.0
            heapq.heappush(pq, (0.0, node_ordinals[n.id], n.id))
    while pq:
        h_u, _o, u_id = heapq.heappop(pq)
        for v_id in water_border_adj[u_id]:
            if v_id in full:
                continue
            v_node = nodes_by_id[v_id]
            if v_node.node_type not in _LAND_TYPES:
                continue
            f_v = max(float(v_node.elevation), h_u)
            full[v_id] = f_v
            heapq.heappush(pq, (f_v, node_ordinals[v_id], v_id))
    return full


def _cell_json(node):
    return {"id": str(node.id), "x": float(node.x), "y": float(node.y), "elevation": float(node.elevation)}


def priority_flood_drainage(
    all_locations,
    nodes_by_id,
    node_ordinals,
    river_adj,
    true_seas,
    water_border_adj,
    pit_tol=DEFAULT_PIT_TOL,
):
    """Two-pass Priority-Flood.

    Pass 1 (`_basin_flood`) finds every closed depression with its exact spill height. A
    depression deeper than `pit_tol` (spill - floor) is an UPLAND-LAKE SITE: all of its
    drowned cells (shore shelves included), its floor, its spill cell (the lowest land cell
    on its rim, whose height IS the spill level) - one entry per depression, never split.

    Pass 2 routes the rivers: from every True Sea over the river-routable graph, keyed by
    `(filled_height, hop_distance, node_ordinal)`. Deep-basin cells are never entered; a cell
    more than `pit_tol` below the level it is reached from is not entered either (no river
    climbs out of a pocket). Every `parent` chain strictly descends `(filled, hop)`.
    """
    full = _basin_flood(all_locations, nodes_by_id, node_ordinals, water_border_adj)
    drowned = {
        n.id for n in all_locations
        if n.node_type in _LAND_TYPES and n.id in full and float(n.elevation) < full[n.id]
    }
    raw_sites = []
    seen = set()
    blocked = set()
    for n in all_locations:
        if n.id not in drowned or n.id in seen:
            continue
        comp = sorted(_component(n.id, drowned, water_border_adj, seen), key=lambda c: node_ordinals[c])
        level = full[comp[0]]
        min_elev = min(float(nodes_by_id[c].elevation) for c in comp)
        if level - min_elev <= pit_tol:
            continue   # a shallow pit: filled, rivers run through it
        blocked.update(comp)
        comp_set = set(comp)
        rim = [nb for c in comp for nb in water_border_adj[c]
               if nb not in comp_set and nodes_by_id[nb].node_type in _LAND_TYPES]
        if not rim:
            continue
        spill_id = min(rim, key=lambda c: (float(nodes_by_id[c].elevation), node_ordinals[c]))
        raw_sites.append(((round(min_elev, 6), node_ordinals[comp[0]]), {
            "cells": [_cell_json(nodes_by_id[c]) for c in comp],
            "min_elevation": float(min_elev),
            "spill_cell": _cell_json(nodes_by_id[spill_id]),
            "spill_level": float(level),
        }))
    raw_sites.sort(key=lambda item: item[0])
    upland_lake_sites = [dict(basin_id=int(b), **body) for b, (_k, body) in enumerate(raw_sites)]

    pq = []
    filled = {}
    hop = {}
    parent = {}
    for n in all_locations:
        if n.id in true_seas:
            filled[n.id] = 0.0
            hop[n.id] = 0
            parent[n.id] = None
            heapq.heappush(pq, (0.0, 0, node_ordinals[n.id], n.id))
    while pq:
        h_u, d_u, _ord_u, u_id = heapq.heappop(pq)
        for v_id in river_adj[u_id]:
            if v_id in filled or v_id in blocked:
                continue
            v_node = nodes_by_id[v_id]
            if v_node.node_type not in _LAND_TYPES:
                continue
            raw_v = float(v_node.elevation)
            if raw_v < h_u - pit_tol:
                continue
            f_v = raw_v if raw_v >= h_u else h_u
            filled[v_id] = f_v
            hop[v_id] = d_u + 1
            parent[v_id] = u_id
            heapq.heappush(pq, (f_v, d_u + 1, node_ordinals[v_id], v_id))

    return filled, hop, parent, upland_lake_sites


def _compute_water_hops(all_locations, water_border_adj):
    """Multi-source BFS hop distance from ANY Sea or Lake cell."""
    water_hops = {}
    q = deque()
    for n in all_locations:
        if n.node_type in _WATER_TYPES:
            water_hops[n.id] = 0
            q.append(n.id)
    while q:
        uid = q.popleft()
        du = water_hops[uid]
        for vid in water_border_adj[uid]:
            if vid not in water_hops:
                water_hops[vid] = du + 1
                q.append(vid)
    return water_hops


def _trace_land_path(start_id, parent, true_seas):
    """Trace land cells from `start_id` down to (and excluding) the terminal True Sea."""
    path = []
    curr = start_id
    while curr is not None and curr not in true_seas:
        path.append(curr)
        curr = parent.get(curr)
    return path


def select_springs(
    all_locations,
    nodes_by_id,
    node_ordinals,
    filled,
    parent,
    true_seas,
    water_border_adj,
    width,
    height,
):
    """Select deterministic inland springs spread by farthest-point spacing.

    Count = min(18, max(2, round(sqrt(n_counties)))), restricted strictly to
    reachable land cells (valid strictly-descending path to True Sea).
    Prefers inland cells (>= 2 hops from any Sea/Lake, relaxed to >= 1 hop when
    inland candidates run out), using mountains / high inland cells as primary
    candidates topped up from highest reachable cells when mountains are few.
    Maintains an antichain in the drainage forest so no spring lies directly on
    another spring's downstream path.
    """
    n_counties = sum(1 for n in all_locations if n.node_type == "County")
    target_count = min(18, max(2, round(math.sqrt(max(1, n_counties)))))

    reachable_land = [
        n.id for n in all_locations
        if n.node_type in _LAND_TYPES and n.id in filled
    ]
    if not reachable_land:
        return []
    target_count = min(target_count, len(reachable_land))

    water_hops = _compute_water_hops(all_locations, water_border_adj)

    # Precompute each reachable cell's drainage land path set for antichain checks.
    trace_sets = {
        cid: set(_trace_land_path(cid, parent, true_seas))
        for cid in reachable_land
    }

    inland = [cid for cid in reachable_land if water_hops.get(cid, 999) >= 2]
    coastal = [cid for cid in reachable_land if water_hops.get(cid, 999) < 2]

    inland_mtns = [cid for cid in inland if nodes_by_id[cid].node_type == "Mountain"]
    inland_counties_sorted = sorted(
        [cid for cid in inland if nodes_by_id[cid].node_type == "County"],
        key=lambda cid: (-round(float(nodes_by_id[cid].elevation), 6), node_ordinals[cid]),
    )

    # Primary inland pool: all inland mountains, topped up with highest inland counties
    # when mountains are few so farthest-point spacing spans the landmass.
    inland_primary = list(inland_mtns)
    primary_set = set(inland_primary)
    min_primary_size = min(len(inland), max(target_count * 2, round(len(inland) * 0.35)))
    if len(inland_primary) < min_primary_size:
        for cid in inland_counties_sorted:
            if cid not in primary_set:
                inland_primary.append(cid)
                primary_set.add(cid)
                if len(inland_primary) >= min_primary_size:
                    break
    inland_rest = [cid for cid in inland_counties_sorted if cid not in primary_set]

    # High inland counties (top half of inland counties) available if mountains are
    # tightly clustered in one corner while distant highlands remain empty.
    high_inland_counties = inland_counties_sorted[: max(target_count, len(inland_counties_sorted) // 2)]

    coastal_mtns = [cid for cid in coastal if nodes_by_id[cid].node_type == "Mountain"]
    coastal_counties = sorted(
        [cid for cid in coastal if nodes_by_id[cid].node_type == "County"],
        key=lambda cid: (-round(float(nodes_by_id[cid].elevation), 6), node_ordinals[cid]),
    )

    # Soft spacing floor before widening a clustered mountain pool to distant high inland counties.
    soft_min_sep = 0.22 * math.sqrt((float(width) * float(height)) / float(max(1, target_count)))

    selected = []
    selected_set = set()
    selected_path_union = set()

    def _is_valid(cid):
        if cid in selected_set or cid in selected_path_union:
            return False
        tset = trace_sets[cid]
        for sid in selected:
            if sid in tset:
                return False
        return True

    def _min_dist(cid):
        cn = nodes_by_id[cid]
        cx, cy = float(cn.x), float(cn.y)
        best_d = float("inf")
        for sid in selected:
            sn = nodes_by_id[sid]
            d = math.hypot(cx - float(sn.x), cy - float(sn.y))
            if d < best_d:
                best_d = d
        return best_d

    def _pick_first(pool):
        valid = [cid for cid in pool if _is_valid(cid)]
        if not valid:
            return None
        return max(
            valid,
            key=lambda cid: (round(float(nodes_by_id[cid].elevation), 6), -node_ordinals[cid]),
        )

    def _pick_farthest(pool):
        valid = [cid for cid in pool if _is_valid(cid)]
        if not valid:
            return None
        return max(
            valid,
            key=lambda cid: (
                round(_min_dist(cid), 6),
                round(float(nodes_by_id[cid].elevation), 6),
                -node_ordinals[cid],
            ),
        )

    tiers = (inland_primary, inland_rest, coastal_mtns, coastal_counties)

    # Pick first spring: highest-elevation cell in the highest-priority non-empty tier.
    first = None
    for tier in tiers:
        first = _pick_first(tier)
        if first is not None:
            break
    if first is None:
        return []
    selected.append(first)
    selected_set.add(first)
    selected_path_union.update(trace_sets[first])

    # Subsequent springs: farthest-point spacing across priority tiers.
    while len(selected) < target_count:
        chosen = None
        cand_primary = _pick_farthest(inland_primary)
        if cand_primary is not None:
            d_primary = _min_dist(cand_primary)
            if d_primary < soft_min_sep:
                cand_hi = _pick_farthest(high_inland_counties)
                if cand_hi is not None and _min_dist(cand_hi) >= 1.5 * d_primary:
                    chosen = cand_hi
            if chosen is None:
                chosen = cand_primary
        else:
            for tier in (inland_rest, coastal_mtns, coastal_counties):
                chosen = _pick_farthest(tier)
                if chosen is not None:
                    break
        if chosen is None:
            break
        selected.append(chosen)
        selected_set.add(chosen)
        selected_path_union.update(trace_sets[chosen])

    return selected


def build_confluence_dag(
    spring_ids,
    nodes_by_id,
    node_ordinals,
    filled,
    hop,
    parent,
    true_seas,
):
    """Trace every spring to a True Sea and decompose into a topological confluence DAG.

    Returns `{"stems": [...], "sea_ids": set(true_seas)}` where:
      - All main stems appear first, followed by tributaries in strict topological
        order (parent stem strictly before every child tributary).
      - Every step along every stem strictly descends `(filled_height, hop_distance)`.
      - Every main stem ends at a True Sea (`cell_ids[-1] in sea_ids`).
      - Every tributary ends at `confluence_cell_id` (an interior land cell of its
        parent stem), with `flow_by_cell[confluence_cell_id]` carrying the
        tributary's own arriving upstream flow.
    """
    active_land_set = set()
    active_land = []

    for s_id in spring_ids:
        curr = s_id
        seen_in_trace = set()
        while curr is not None and curr not in true_seas:
            if curr in seen_in_trace:
                raise RuntimeError(f"Cycle detected while tracing rule-2 river from {s_id}")
            seen_in_trace.add(curr)
            nxt = parent.get(curr)
            if nxt is None:
                raise RuntimeError(f"Stranded rule-2 river cell {curr} (spring {s_id})")
            # Verify strict Priority-Flood descent invariant at every routing hop.
            if (filled[nxt], hop[nxt]) >= (filled[curr], hop[curr]):
                raise RuntimeError(
                    f"Non-descending step {curr}->{nxt}: "
                    f"({filled[curr]}, {hop[curr]}) -> ({filled[nxt]}, {hop[nxt]})"
                )
            if curr not in active_land_set:
                active_land_set.add(curr)
                active_land.append(curr)
            curr = nxt
        if curr is None or curr not in true_seas:
            raise RuntimeError(f"Rule-2 river from {s_id} did not reach a True Sea")

    if not active_land:
        return {"stems": [], "sea_ids": set(true_seas)}

    # Sort active land in deterministic topological order (upstream -> downstream):
    # strictly decreasing (filled, hop), tie-break by node_ordinal.
    active_land.sort(key=lambda cid: (-filled[cid], -hop[cid], node_ordinals[cid]))

    upstream = {cid: [] for cid in active_land}
    mouth_cells = []
    for cid in active_land:
        nxt = parent[cid]
        if nxt in true_seas:
            mouth_cells.append(cid)
        else:
            upstream[nxt].append(cid)

    for cid in active_land:
        upstream[cid].sort(key=lambda w: node_ordinals[w])

    # Bottom-up metrics (upstream -> downstream) for heavy-path main-stem choice.
    subtree_cells = {}
    max_up_hops = {}
    max_up_dist = {}
    strahler = {}
    heavy_child = {}

    for cid in active_land:
        ups = upstream[cid]
        if not ups:
            subtree_cells[cid] = 1
            max_up_hops[cid] = 0
            max_up_dist[cid] = 0.0
            strahler[cid] = 1
            heavy_child[cid] = None
        else:
            cn = nodes_by_id[cid]
            cx, cy = float(cn.x), float(cn.y)
            subtree_cells[cid] = 1 + sum(subtree_cells[w] for w in ups)
            max_up_hops[cid] = 1 + max(max_up_hops[w] for w in ups)
            max_up_dist[cid] = max(
                max_up_dist[w] + math.hypot(cx - float(nodes_by_id[w].x), cy - float(nodes_by_id[w].y))
                for w in ups
            )
            orders = [strahler[w] for w in ups]
            mx_ord = max(orders)
            strahler[cid] = mx_ord + 1 if orders.count(mx_ord) >= 2 else mx_ord
            # The physical-length key includes the hop (w -> cid) itself, so two one-cell
            # headwaters are told apart by length, not by ordinal (#49).
            heavy_child[cid] = max(
                ups,
                key=lambda w: (
                    strahler[w],
                    subtree_cells[w],
                    max_up_hops[w],
                    round(max_up_dist[w] + math.hypot(cx - float(nodes_by_id[w].x), cy - float(nodes_by_id[w].y)), 4),
                    -node_ordinals[w],
                ),
            )

    def _trace_heavy_upward(bottom_land_id):
        chain = []
        cur = bottom_land_id
        while cur is not None:
            chain.append(cur)
            cur = heavy_child[cur]
        chain.reverse()
        return chain

    # Sort river mouths deterministically (largest rivers first so major main stems claim space first).
    mouth_cells.sort(
        key=lambda cid: (
            -subtree_cells[cid],
            -max_up_hops[cid],
            -round(max_up_dist[cid], 4),
            node_ordinals[cid],
        )
    )

    stems = []
    trib_queue = deque()

    def _enqueue_side_branches(land_chain, stem_id):
        # Tributaries joining this stem (upstream -> downstream, largest branch first).
        for u_id in land_chain:
            side = [w for w in upstream[u_id] if w != heavy_child[u_id]]
            side.sort(key=lambda w: (-strahler[w], -subtree_cells[w], -max_up_hops[w], node_ordinals[w]))
            for w in side:
                trib_queue.append((w, u_id, stem_id))

    # Pass 1: emit ALL main stems first.
    for mouth_id in mouth_cells:
        stem_id = len(stems)
        land_chain = _trace_heavy_upward(mouth_id)
        sea_id = parent[mouth_id]
        cell_ids = land_chain + [sea_id]
        flow_by_cell = {cid: int(subtree_cells[cid]) for cid in land_chain}
        flow_by_cell[sea_id] = int(subtree_cells[mouth_id])

        stems.append({
            "stem_id": int(stem_id),
            "is_main_stem": True,
            "parent_stem_id": None,
            "confluence_cell_id": None,
            "cell_ids": cell_ids,
            "flow_by_cell": flow_by_cell,
        })

        _enqueue_side_branches(land_chain, stem_id)

    # Pass 2: emit tributaries in strict topological BFS order (parents strictly before children).
    while trib_queue:
        entry_id, conf_id, parent_stem_id = trib_queue.popleft()
        stem_id = len(stems)
        land_chain = _trace_heavy_upward(entry_id)
        cell_ids = land_chain + [conf_id]
        flow_by_cell = {cid: int(subtree_cells[cid]) for cid in land_chain}
        # At the confluence cell, record the tributary's own arriving flow (not the combined main-stem flow).
        flow_by_cell[conf_id] = int(subtree_cells[entry_id])

        stems.append({
            "stem_id": int(stem_id),
            "is_main_stem": False,
            "parent_stem_id": int(parent_stem_id),
            "confluence_cell_id": str(conf_id),
            "cell_ids": cell_ids,
            "flow_by_cell": flow_by_cell,
        })

        _enqueue_side_branches(land_chain, stem_id)

    return {"stems": stems, "sea_ids": set(true_seas)}


def route_river_network(
    all_locations,
    true_seas,
    width,
    height,
    border_set,
    pit_tol=DEFAULT_PIT_TOL,
    min_border_len=MIN_SHARED_BORDER_LEN,
):
    """End-to-end rule-2 routing entry point called from MapGenerator._assemble_realms.

    Returns a dict:
      - `dag`: `{"stems": [...], "sea_ids": set(true_seas)}`
      - `shared_borders`: `dict[(u_id, v_id), LineString]`
      - `node_ordinals`: `dict[id, int]`
      - `upland_lake_sites`: list of plain JSON-serializable basin dicts
    """
    river_adj, shared_borders, water_border_adj, node_ordinals, nodes_by_id = build_river_adjacency(
        all_locations=all_locations,
        true_seas=true_seas,
        border_set=border_set,
        min_border_len=min_border_len,
    )
    filled, hop, parent, upland_lake_sites = priority_flood_drainage(
        all_locations=all_locations,
        nodes_by_id=nodes_by_id,
        node_ordinals=node_ordinals,
        river_adj=river_adj,
        true_seas=true_seas,
        water_border_adj=water_border_adj,
        pit_tol=pit_tol,
    )
    springs = select_springs(
        all_locations=all_locations,
        nodes_by_id=nodes_by_id,
        node_ordinals=node_ordinals,
        filled=filled,
        parent=parent,
        true_seas=true_seas,
        water_border_adj=water_border_adj,
        width=width,
        height=height,
    )
    dag = build_confluence_dag(
        spring_ids=springs,
        nodes_by_id=nodes_by_id,
        node_ordinals=node_ordinals,
        filled=filled,
        hop=hop,
        parent=parent,
        true_seas=true_seas,
    )
    return {
        "dag": dag,
        "shared_borders": shared_borders,
        "node_ordinals": node_ordinals,
        "upland_lake_sites": upland_lake_sites,
    }
