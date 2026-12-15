"""RIVERS I probe (PLAN_RIVERS_I, phase I-c, weekly tier).

Guards the Rivers I invariants (no trench, never uphill, winding courses,
rule plumbing and GameState persistence):

  1. RULE-1 IDENTITY VS GOLDEN (rivers_probe_golden.json):
     Runs `rivers_golden.digest(...)` across all `rivers_golden.CASES` with
     explicit `river_course_rule=1` (plus default when `RIVER_COURSE_RULE == 1`)
     and asserts 100% SHA-1 match on graph, heightfield, exported files, and
     both Python/NumPy RNG states after generate and export.

  2. RULE-2 EXPLICIT (`river_course_rule=2`) ACROSS REPRESENTATIVE SEEDS:
     (1066/40, 4242/100, 77017/100 at 1600x900; 5150/40 at 1000x1000):
     - Determinism: repeated rule-2 forge on the same seed yields byte-identical
       ordinal-remapped graph and heightfield.
     - 0 uphill on every river bed: dense (<= 0.5 map units) bilinear heightfield
       sampling along every drawn stroke AND across every confluence transition
       (tributary end height >= parent bed height at confluence within epsilon).
     - Every river reaches the sea: acyclic stem DAG + acyclic HAS_RIVER graph,
       main stems terminate at True Sea cells, tributaries join interior land
       cells of parent stems whose root reaches a True Sea, zero Lake outflows.
     - 0 X-crossings: all non-adjacent segment pairs within each stroke and
       across distinct strokes checked for improper intersections (excluding
       exact confluence vertices).
     - Containment & tri-junction leaks: reconstructed cell polygons from
       `nodes` cover every river stroke/segment within float tolerance, and zero
       strokes penetrate into non-route cells.
     - Width-scaled clearance: non-adjacent limbs (beyond the local turning
       window and outside actual confluences) maintain width-scaled clearance.
     - Upland lake sites: schema, deduplication, elevation invariants, JSON
       round-trip, and at least one genuine basin recorded across the seed set.
     - Terrain un-trenched: `relief8 < 1.0` on flat lowland river banks under
       rule 2, and clearly un-trenched compared to rule 1 on the same seed.
     - `place_siting.river_features`: rule 2 uses arc length (resampling-stable,
       T-junction aware) while rule 1 preserves legacy vertex-stride behavior.

  3. GAMESTATE RULE READ (1 / 2 / UNMIGRATED) ON SCRATCH KUZU DBs:
     - Legacy GameState table without `river_course_rule` / `upland_lake_sites`
       reads `world_river_course_rule(conn) == 1`; applying the Rivers I
       POST_BIRTH_MIGRATIONS migrates it cleanly to rule 1 / `""`.
     - Fresh rule-1 GameState row reads `world_river_course_rule(conn) == 1`
       and non-NULL `""` `upland_lake_sites`.
     - Fresh rule-2 GameState row with serialized real `upland_lake_sites` JSON
       (and empty `"[]"`) reads `world_river_course_rule(conn) == 2` and valid
       non-NULL JSON round-tripping verbatim across close/reopen.

Pure offline probe, no live world, no LLM. All scratch files and scratch Kuzu
DBs live strictly under `SOVEREIGN_PROBE_WORK_DIR` (or a temp dir when run
standalone) and are deleted in `finally`. Prints `N passed, M failed`.
"""
import contextlib
import datetime
import hashlib
import io
import json
import math
import os
import shutil
import sys
import tempfile
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import numpy as np  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402
from shapely.validation import make_valid  # noqa: E402

from db import place_siting, rivers_golden, schema  # noqa: E402
from db import settlement_setting as ss  # noqa: E402
from db.export_terrain import export_terrain_data  # noqa: E402
from db.map_generator import MapGenerator  # noqa: E402
from db.river_geometry_v2 import CLEARANCE_MIN, CLEARANCE_WIDTH_MULT  # noqa: E402

PASSED = []
FAILED = []

# Representative seeds/sizes for rule-2 verification: covers 1600x900 (40 and
# 100 counties) and 1000x1000 (40 counties). 28/40 holds a genuine upland-lake
# basin (77017/100 stopped holding one with fix A's two-pass basin flood; the
# 11-20 104-map sweep found 0 sites on the other four).
RULE2_CASES = [
    (1066, 1600, 900, 40),
    (4242, 1600, 900, 100),
    (77017, 1600, 900, 100),
    (5150, 1000, 1000, 40),
    (28, 1600, 900, 40),
]
UNTRENCH_COMPARE_CASE = (4242, 1600, 900, 100)
DETERMINISM_CASE = (1066, 1600, 900, 40)

UPHILL_EPS = 1e-5
BED_SAMPLE_STEP = 0.5
CONTAINMENT_TOL = 1e-3
TRI_LEAK_ERODE = 0.05
CLEARANCE_PROBE_MIN = 3.5
CLEARANCE_PROBE_MULT = 1.5
LAND_TYPES = ("County", "Mountain")


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" -- {detail}" if detail else ""))


# ---------------------------------------------------------------------------
# Exact 2D segment & polyline geometry helpers
# ---------------------------------------------------------------------------

def _orient2d(ax, ay, bx, by, cx, cy):
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(ax, ay, bx, by, px, py, eps=1e-9):
    return (
        min(ax, bx) - eps <= px <= max(ax, bx) + eps
        and min(ay, by) - eps <= py <= max(ay, by) + eps
    )


def _segments_intersect_inclusive(ax, ay, bx, by, cx, cy, dx, dy):
    if max(ax, bx) < min(cx, dx) - 1e-9 or max(cx, dx) < min(ax, bx) - 1e-9:
        return False
    if max(ay, by) < min(cy, dy) - 1e-9 or max(cy, dy) < min(ay, by) - 1e-9:
        return False
    o1 = _orient2d(ax, ay, bx, by, cx, cy)
    o2 = _orient2d(ax, ay, bx, by, dx, dy)
    o3 = _orient2d(cx, cy, dx, dy, ax, ay)
    o4 = _orient2d(cx, cy, dx, dy, bx, by)
    eps = 1e-10
    if (o1 > eps and o2 < -eps or o1 < -eps and o2 > eps) and (
        o3 > eps and o4 < -eps or o3 < -eps and o4 > eps
    ):
        return True
    if abs(o1) <= eps and _on_segment(ax, ay, bx, by, cx, cy):
        return True
    if abs(o2) <= eps and _on_segment(ax, ay, bx, by, dx, dy):
        return True
    if abs(o3) <= eps and _on_segment(cx, cy, dx, dy, ax, ay):
        return True
    if abs(o4) <= eps and _on_segment(cx, cy, dx, dy, bx, by):
        return True
    return False


def _segments_bad_crossing(ax, ay, bx, by, cx, cy, dx, dy, allow_shared_endpoint=None):
    """True if AB and CD cross or overlap improperly (excluding one exact confluence vertex)."""
    if not _segments_intersect_inclusive(ax, ay, bx, by, cx, cy, dx, dy):
        return False
    if allow_shared_endpoint is None:
        return True
    ex, ey = allow_shared_endpoint
    tol = 1e-4
    a_at = math.hypot(ax - ex, ay - ey) <= tol
    b_at = math.hypot(bx - ex, by - ey) <= tol
    c_at = math.hypot(cx - ex, cy - ey) <= tol
    d_at = math.hypot(dx - ex, dy - ey) <= tol
    if (a_at or b_at) and (c_at or d_at):
        o1 = _orient2d(ax, ay, bx, by, cx, cy)
        o2 = _orient2d(ax, ay, bx, by, dx, dy)
        if abs(o1) <= 1e-8 and abs(o2) <= 1e-8:
            u_other = (bx - ex, by - ey) if a_at else (ax - ex, ay - ey)
            v_other = (dx - ex, dy - ey) if c_at else (cx - ex, cy - ey)
            if u_other[0] * v_other[0] + u_other[1] * v_other[1] > 1e-10:
                return True
        return False
    return True


def _pt_seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 1e-18:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / l2
    t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _seg_seg_dist(ax, ay, bx, by, cx, cy, dx, dy):
    if _segments_intersect_inclusive(ax, ay, bx, by, cx, cy, dx, dy):
        return 0.0
    return min(
        _pt_seg_dist(ax, ay, cx, cy, dx, dy),
        _pt_seg_dist(bx, by, cx, cy, dx, dy),
        _pt_seg_dist(cx, cy, ax, ay, bx, by),
        _pt_seg_dist(dx, dy, ax, ay, bx, by),
    )


def _polyline_arc(pts):
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    return cum


def _densify_points(points, max_step=BED_SAMPLE_STEP):
    """Sample `points` densely (<= `max_step` spacing), preserving every vertex."""
    xs = [float(points[0][0])]
    ys = [float(points[0][1])]
    for i in range(len(points) - 1):
        ax, ay = float(points[i][0]), float(points[i][1])
        bx, by = float(points[i + 1][0]), float(points[i + 1][1])
        seg_len = math.hypot(bx - ax, by - ay)
        if seg_len <= 1e-12:
            continue
        n_sub = max(1, int(math.ceil(seg_len / max_step)))
        for k in range(1, n_sub + 1):
            t = k / float(n_sub)
            xs.append(ax + (bx - ax) * t)
            ys.append(ay + (by - ay) * t)
    return np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64)


def _reconstruct_node_polys(nodes):
    """Reconstruct valid Shapely polygons from exported node dicts."""
    polys = {}
    for n in nodes:
        if n.get("type") not in ("County", "Mountain", "Sea", "Lake"):
            continue
        raw = n.get("polygon")
        if not raw:
            continue
        rings = json.loads(raw)
        parts = [Polygon(r) for r in rings if len(r) >= 3]
        if not parts:
            continue
        g = parts[0] if len(parts) == 1 else unary_union(parts)
        if not g.is_valid:
            g = make_valid(g)
        if not g.is_empty:
            polys[n["id"]] = g
    return polys


def _run_forge(seed, width, height, n_counties, rule, out_dir):
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(
            width=width,
            height=height,
            num_counties=n_counties,
            num_duchies=max(2, n_counties // 10),
            num_kingdoms=2,
            seed=seed,
            river_course_rule=rule,
        )
        nodes, edges = mg.generate()
        hf = export_terrain_data(mg, nodes, out_dir=out_dir, river_course_rule=rule)
    return mg, nodes, edges, hf


# ---------------------------------------------------------------------------
# 1. Rule-1 Identity vs Golden
# ---------------------------------------------------------------------------

def run_golden_checks():
    print("--- 1. rule-1 identity vs golden ---")
    check("golden: rivers_probe_golden.json exists", os.path.exists(rivers_golden.GOLDEN_PATH),
          rivers_golden.GOLDEN_PATH)
    with open(rivers_golden.GOLDEN_PATH, "r", encoding="utf-8") as fh:
        gold = json.load(fh)

    expected_keys = ("graph", "heightfield", "files", "rng_after_generate", "rng_after_export")
    missing_cases = [rivers_golden._key(c) for c in rivers_golden.CASES if rivers_golden._key(c) not in gold]
    check("golden: contains all CASES entries", not missing_cases, f"missing={missing_cases}")

    for c in rivers_golden.CASES:
        key = rivers_golden._key(c)
        got = rivers_golden.digest(*c, river_course_rule=1)
        want = gold[key]
        diffs = [k for k in expected_keys if got.get(k) != want.get(k)]
        check(f"golden rule=1 {key}: 100% identical", not diffs,
              f"differs on {diffs}" if diffs else "")

    if int(ss.RIVER_COURSE_RULE) == 1:
        c0 = rivers_golden.CASES[0]
        key0 = rivers_golden._key(c0)
        got_def = rivers_golden.digest(*c0)
        want0 = gold[key0]
        diffs0 = [k for k in expected_keys if got_def.get(k) != want0.get(k)]
        check(f"golden default (RIVER_COURSE_RULE==1) {key0}: 100% identical", not diffs0,
              f"differs on {diffs0}" if diffs0 else "")


# ---------------------------------------------------------------------------
# 2. Rule-2 Invariants (Hydrology, Geometry, Containment, Clearance, Terrain)
# ---------------------------------------------------------------------------

def _check_sea_reach_and_dag(tag, nodes, edges, strokes):
    node_by_id = {n["id"]: n for n in nodes}
    stroke_by_id = {}
    dup_ids = []
    for st in strokes:
        sid = st.get("stem_id")
        if sid is None or sid in stroke_by_id:
            dup_ids.append(sid)
        else:
            stroke_by_id[sid] = st

    # Main stems first, topological order (parents before children).
    seen_ids = set()
    seen_trib = False
    topo_bad = []
    for st in strokes:
        sid = st.get("stem_id")
        is_main = bool(st.get("is_main_stem", False))
        pid = st.get("parent_stem_id")
        if is_main and seen_trib:
            topo_bad.append(f"main stem {sid} after tributary")
        if not is_main:
            seen_trib = True
            if pid is None or pid not in seen_ids:
                topo_bad.append(f"trib {sid} parent {pid} not before child")
        seen_ids.add(sid)

    lake_hops = []
    sea_bad = []
    cycle_bad = []
    for st in strokes:
        sid = st["stem_id"]
        cids = st.get("cell_ids") or []
        if len(cids) < 2:
            sea_bad.append(f"stem {sid} len(cell_ids)={len(cids)}")
            continue
        for cid in cids:
            nd = node_by_id.get(cid)
            if nd is None:
                sea_bad.append(f"stem {sid} unknown cell {cid}")
            elif nd.get("type") == "Lake":
                lake_hops.append((sid, cid))
        for cid in cids[:-1]:
            nd = node_by_id.get(cid)
            if nd is not None and nd.get("type") not in LAND_TYPES:
                sea_bad.append(f"stem {sid} non-land interior cell type={nd.get('type')}")

        if st.get("is_main_stem"):
            if st.get("parent_stem_id") is not None:
                sea_bad.append(f"main stem {sid} has parent_stem_id={st.get('parent_stem_id')}")
            end_nd = node_by_id.get(cids[-1])
            if end_nd is None or end_nd.get("type") != "Sea":
                sea_bad.append(f"main stem {sid} ends at {end_nd.get('type') if end_nd else None}")
        else:
            pid = st.get("parent_stem_id")
            if pid is None or pid not in stroke_by_id:
                sea_bad.append(f"trib {sid} missing parent {pid}")
            else:
                p_cids = stroke_by_id[pid].get("cell_ids") or []
                end_nd = node_by_id.get(cids[-1])
                if end_nd is None or end_nd.get("type") not in LAND_TYPES:
                    sea_bad.append(f"trib {sid} confluence cell not land")
                if cids[-1] not in p_cids[:-1]:
                    sea_bad.append(f"trib {sid} end {cids[-1]} not in parent {pid} land cells")

        # Walk parent chain to True Sea root, checking acyclicity.
        cur = st
        visited = {cur["stem_id"]}
        while cur.get("parent_stem_id") is not None:
            pid = cur["parent_stem_id"]
            if pid in visited:
                cycle_bad.append(f"stem cycle at {sid}->{pid}")
                break
            visited.add(pid)
            nxt = stroke_by_id.get(pid)
            if nxt is None:
                sea_bad.append(f"broken ancestor chain from {sid} at {pid}")
                break
            cur = nxt
        else:
            end_nd = node_by_id.get((cur.get("cell_ids") or [None])[-1])
            if not cur.get("is_main_stem") or end_nd is None or end_nd.get("type") != "Sea":
                sea_bad.append(f"stem {sid} ancestor {cur['stem_id']} does not reach Sea")

    # Also verify HAS_RIVER edges directly: no Lake endpoints, acyclic, every source reaches Sea.
    river_edges = [e for e in edges if e.get("type") == "HAS_RIVER"]
    adj = {}
    edge_lake = 0
    for e in river_edges:
        u, v = e.get("from"), e.get("to")
        ut = (node_by_id.get(u) or {}).get("type")
        vt = (node_by_id.get(v) or {}).get("type")
        if ut == "Lake" or vt == "Lake":
            edge_lake += 1
        adj.setdefault(u, []).append(v)

    color = {}  # 0=unvisited, 1=visiting, 2=done
    reaches_sea = {}

    def _dfs(u):
        st_c = color.get(u, 0)
        if st_c == 1:
            cycle_bad.append(f"HAS_RIVER cycle at {u}")
            return False
        if st_c == 2:
            return reaches_sea[u]
        color[u] = 1
        if (node_by_id.get(u) or {}).get("type") == "Sea":
            ok = True
        else:
            nxts = adj.get(u) or []
            ok = bool(nxts) and all(_dfs(v) for v in nxts)
        color[u] = 2
        reaches_sea[u] = ok
        return ok

    stranded_nodes = [u for u in adj if not _dfs(u)]

    check(f"rule2 {tag}: every river reaches True Sea, 0 Lake outflows, acyclic DAG",
          len(strokes) >= 2 and len(river_edges) > 0 and not dup_ids and not topo_bad
          and not lake_hops and edge_lake == 0 and not sea_bad and not cycle_bad and not stranded_nodes,
          f"strokes={len(strokes)} edges={len(river_edges)} dup={dup_ids} topo={topo_bad[:2]} "
          f"lakes={len(lake_hops)}/{edge_lake} sea={sea_bad[:2]} cyc={cycle_bad[:2]} stranded={len(stranded_nodes)}")


def _check_zero_uphill(tag, terrain, strokes, mg):
    stroke_by_id = {st["stem_id"]: st for st in strokes}
    max_uphill = 0.0
    worst_stem = None
    conf_bad = []
    width_bad = []

    for st in strokes:
        sid = st["stem_id"]
        pts = st.get("points") or []
        wids = st.get("widths") or []
        if len(pts) < 2 or len(wids) != len(pts):
            width_bad.append(f"stem {sid} pts={len(pts)} widths={len(wids)}")
            continue
        for i in range(1, len(wids)):
            if float(wids[i]) < float(wids[i - 1]) - 1e-9:
                width_bad.append(f"stem {sid} width drop at {i}: {wids[i - 1]}->{wids[i]}")
                break

        xs, ys = _densify_points(pts, max_step=BED_SAMPLE_STEP)
        vals = terrain.heights(xs, ys)
        if len(vals) >= 2:
            up = float(np.max(vals[1:] - vals[:-1]))
            if up > max_uphill:
                max_uphill = up
                worst_stem = sid

        pid = st.get("parent_stem_id")
        if pid is not None:
            cxy = st.get("confluence_xy")
            parent = stroke_by_id.get(pid)
            if cxy is None or len(cxy) != 2 or parent is None:
                conf_bad.append(f"trib {sid} missing confluence_xy or parent {pid}")
                continue
            end_gap = math.hypot(pts[-1][0] - cxy[0], pts[-1][1] - cxy[1])
            p_pts = parent["points"]
            k_best = min(range(len(p_pts)), key=lambda k: math.hypot(p_pts[k][0] - cxy[0], p_pts[k][1] - cxy[1]))
            p_gap = math.hypot(p_pts[k_best][0] - cxy[0], p_pts[k_best][1] - cxy[1])
            if end_gap > 1e-4 or p_gap > 1e-4:
                conf_bad.append(f"trib {sid} confluence snap gap end={end_gap:.5f} parent={p_gap:.5f}")
            h_end = float(vals[-1])
            h_conf = float(terrain.height(cxy[0], cxy[1]))
            h_pconf = float(terrain.height(p_pts[k_best][0], p_pts[k_best][1]))
            if h_conf - h_end > UPHILL_EPS:
                conf_bad.append(f"trib {sid} climb at confluence_xy: {h_end:.6f}->{h_conf:.6f}")
            if h_pconf - h_end > UPHILL_EPS:
                conf_bad.append(f"trib {sid} climb onto parent vertex: {h_end:.6f}->{h_pconf:.6f}")
            if k_best + 1 < len(p_pts):
                h_pnext = float(terrain.height(p_pts[k_best + 1][0], p_pts[k_best + 1][1]))
                if h_pnext - h_end > UPHILL_EPS:
                    conf_bad.append(f"trib {sid} climb onto next parent vertex: {h_end:.6f}->{h_pnext:.6f}")

    check(f"rule2 {tag}: 0 uphill along every river bed and confluence (0.5u sampling)",
          max_uphill <= UPHILL_EPS and not conf_bad and not width_bad,
          f"max_uphill={max_uphill:.6g} (stem={worst_stem}) conf_bad={conf_bad[:2]} "
          f"width_bad={width_bad[:2]}")


def _check_crossings_and_clearance(tag, strokes):
    # Precompute per-stroke arrays, arc lengths, and bboxes for fast exact checks.
    pre = []
    for st in strokes:
        pts = [(float(p[0]), float(p[1])) for p in st["points"]]
        wids = [float(w) for w in st["widths"]]
        arc = _polyline_arc(pts)
        n_seg = len(pts) - 1
        s_bb = [
            (
                min(pts[i][0], pts[i + 1][0]),
                min(pts[i][1], pts[i + 1][1]),
                max(pts[i][0], pts[i + 1][0]),
                max(pts[i][1], pts[i + 1][1]),
                0.5 * (wids[i] + wids[i + 1]),
            )
            for i in range(n_seg)
        ]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        pre.append({
            "st": st,
            "sid": st["stem_id"],
            "pid": st.get("parent_stem_id"),
            "cxy": tuple(float(v) for v in st["confluence_xy"]) if st.get("confluence_xy") is not None else None,
            "pts": pts,
            "arc": arc,
            "total_arc": arc[-1],
            "n_seg": n_seg,
            "s_bb": s_bb,
            "bbox": (min(xs), min(ys), max(xs), max(ys)),
            "max_w": max(wids) if wids else 1.5,
        })

    x_crossings = []
    clr_violations = []

    # 1. Within-stroke self X-crossings & self-clearance.
    for rec in pre:
        pts = rec["pts"]
        arc = rec["arc"]
        s_bb = rec["s_bb"]
        n_seg = rec["n_seg"]
        sid = rec["sid"]
        for i in range(n_seg):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            minxi, minyi, maxxi, maxyi, wi = s_bb[i]
            for j in range(i + 2, n_seg):
                minxj, minyj, maxxj, maxyj, wj = s_bb[j]
                w_avg = 0.5 * (wi + wj)
                req_probe = max(CLEARANCE_PROBE_MIN, CLEARANCE_PROBE_MULT * w_avg)
                if (
                    maxxi + req_probe < minxj
                    or maxxj + req_probe < minxi
                    or maxyi + req_probe < minyj
                    or maxyj + req_probe < minyi
                ):
                    continue
                cx, cy = pts[j]
                dx, dy = pts[j + 1]
                if _segments_intersect_inclusive(ax, ay, bx, by, cx, cy, dx, dy):
                    x_crossings.append(f"self stem {sid} segs {i},{j}")
                    continue
                geom_req = max(CLEARANCE_MIN, CLEARANCE_WIDTH_MULT * w_avg)
                arc_window = max(14.0, 2.5 * geom_req)
                if arc[j] - arc[i + 1] < arc_window:
                    continue
                d = _seg_seg_dist(ax, ay, bx, by, cx, cy, dx, dy)
                if d < req_probe:
                    clr_violations.append(f"self stem {sid} segs {i},{j} d={d:.2f}<{req_probe:.2f}")

    # 2. Cross-stroke X-crossings & inter-river clearance.
    for a in range(len(pre)):
        ra = pre[a]
        ba = ra["bbox"]
        for b in range(a + 1, len(pre)):
            rb = pre[b]
            bb = rb["bbox"]
            max_req = max(CLEARANCE_PROBE_MIN, CLEARANCE_PROBE_MULT * 0.5 * (ra["max_w"] + rb["max_w"])) + 1.0
            if (
                ba[2] + max_req < bb[0]
                or bb[2] + max_req < ba[0]
                or ba[3] + max_req < bb[1]
                or bb[3] + max_req < ba[1]
            ):
                continue

            # Determine direct parent-child or sibling-confluence relation (falsy-zero safe).
            child_side = None
            conf_xy = None
            if rb["pid"] is not None and rb["pid"] == ra["sid"]:
                child_side = "b"
                conf_xy = rb["cxy"]
            elif ra["pid"] is not None and ra["pid"] == rb["sid"]:
                child_side = "a"
                conf_xy = ra["cxy"]
            same_parent_sibs = (
                ra["pid"] is not None
                and rb["pid"] is not None
                and ra["pid"] == rb["pid"]
                and ra["cxy"] is not None
                and rb["cxy"] is not None
            )
            sib_conf_dist = (
                math.hypot(ra["cxy"][0] - rb["cxy"][0], ra["cxy"][1] - rb["cxy"][1])
                if same_parent_sibs
                else float("inf")
            )

            pts_a, s_bb_a, arc_a = ra["pts"], ra["s_bb"], ra["arc"]
            pts_b, s_bb_b, arc_b = rb["pts"], rb["s_bb"], rb["arc"]
            na, nb = ra["n_seg"], rb["n_seg"]

            for i in range(na):
                ax, ay = pts_a[i]
                bx, by = pts_a[i + 1]
                minxi, minyi, maxxi, maxyi, wi = s_bb_a[i]
                dist_a_end = ra["total_arc"] - 0.5 * (arc_a[i] + arc_a[i + 1])
                for j in range(nb):
                    minxj, minyj, maxxj, maxyj, wj = s_bb_b[j]
                    w_avg = 0.5 * (wi + wj)
                    req_probe = max(CLEARANCE_PROBE_MIN, CLEARANCE_PROBE_MULT * w_avg)
                    if (
                        maxxi + req_probe < minxj
                        or maxxj + req_probe < minxi
                        or maxyi + req_probe < minyj
                        or maxyj + req_probe < minyi
                    ):
                        continue
                    cx, cy = pts_b[j]
                    dx, dy = pts_b[j + 1]

                    allow_ep = None
                    if child_side == "b" and j == nb - 1 and conf_xy is not None:
                        allow_ep = conf_xy
                    elif child_side == "a" and i == na - 1 and conf_xy is not None:
                        allow_ep = conf_xy
                    elif same_parent_sibs and sib_conf_dist <= 1e-4 and i == na - 1 and j == nb - 1:
                        allow_ep = ra["cxy"]

                    if _segments_bad_crossing(ax, ay, bx, by, cx, cy, dx, dy, allow_shared_endpoint=allow_ep):
                        x_crossings.append(f"stems {ra['sid']},{rb['sid']} segs {i},{j}")
                        continue

                    geom_req = max(CLEARANCE_MIN, CLEARANCE_WIDTH_MULT * w_avg)
                    conf_excl = max(12.0, 3.0 * geom_req)
                    in_conf_zone = False
                    if child_side == "b" and conf_xy is not None:
                        dist_b_end = rb["total_arc"] - 0.5 * (arc_b[j] + arc_b[j + 1])
                        if dist_b_end <= conf_excl:
                            if math.hypot(0.5 * (ax + bx) - conf_xy[0], 0.5 * (ay + by) - conf_xy[1]) <= conf_excl:
                                in_conf_zone = True
                    elif child_side == "a" and conf_xy is not None:
                        if dist_a_end <= conf_excl:
                            if math.hypot(0.5 * (cx + dx) - conf_xy[0], 0.5 * (cy + dy) - conf_xy[1]) <= conf_excl:
                                in_conf_zone = True
                    elif same_parent_sibs and sib_conf_dist <= conf_excl:
                        dist_b_end = rb["total_arc"] - 0.5 * (arc_b[j] + arc_b[j + 1])
                        if dist_a_end <= conf_excl and dist_b_end <= conf_excl:
                            in_conf_zone = True

                    if in_conf_zone:
                        continue
                    d = _seg_seg_dist(ax, ay, bx, by, cx, cy, dx, dy)
                    if d < req_probe:
                        clr_violations.append(
                            f"stems {ra['sid']},{rb['sid']} segs {i},{j} d={d:.2f}<{req_probe:.2f}"
                        )

    check(f"rule2 {tag}: 0 X-crossings across river network",
          len(x_crossings) == 0, f"{len(x_crossings)} crossings: {x_crossings[:3]}")
    check(f"rule2 {tag}: width-scaled clearance between non-adjacent limbs",
          len(clr_violations) == 0, f"{len(clr_violations)} violations: {clr_violations[:3]}")


def _check_containment(tag, nodes, strokes, width, height):
    node_by_id = {n["id"]: n for n in nodes}
    polys = _reconstruct_node_polys(nodes)

    # Eroded polygons for explicit non-route tri-junction leak detection.
    eroded_cids = []
    eroded_geoms = []
    for cid, poly in polys.items():
        er = poly.buffer(-TRI_LEAK_ERODE)
        if not er.is_empty:
            eroded_cids.append(cid)
            eroded_geoms.append(er)
    eroded_tree = STRtree(eroded_geoms) if eroded_geoms else None

    outside_errs = []
    leak_errs = []
    bounds_errs = []

    for st in strokes:
        sid = st["stem_id"]
        pts = st["points"]
        for k, p in enumerate(pts):
            if not (1.0 <= p[0] <= width - 2.0 and 1.0 <= p[1] <= height - 2.0):
                bounds_errs.append(f"stem {sid} pt {k} out of map bounds: {p}")
                break

        cids = st["cell_ids"]
        route_set = set(cids)
        land_polys = [
            polys[cid].buffer(CONTAINMENT_TOL)
            for cid in cids
            if cid in polys and (node_by_id.get(cid) or {}).get("type") in LAND_TYPES
        ]
        if not land_polys:
            outside_errs.append(f"stem {sid} has no reconstructed land polygons")
            continue
        route_union = unary_union(land_polys)
        stroke_line = LineString([(float(p[0]), float(p[1])) for p in pts])
        if not route_union.covers(stroke_line):
            diff = stroke_line.difference(route_union)
            if diff.length > CONTAINMENT_TOL:
                outside_errs.append(f"stem {sid} outside route union by len={diff.length:.4f}")

        if eroded_tree is not None:
            for idx in eroded_tree.query(stroke_line):
                i = int(idx)
                other_cid = eroded_cids[i]
                if other_cid in route_set:
                    continue
                inter = stroke_line.intersection(eroded_geoms[i])
                if not inter.is_empty and inter.length > 1e-6:
                    leak_errs.append(
                        f"stem {sid} tri-junction leak into non-route {other_cid} len={inter.length:.3f}"
                    )
                    break

    check(f"rule2 {tag}: strict route-cell containment and 0 tri-junction leaks",
          not outside_errs and not leak_errs and not bounds_errs,
          f"outside={outside_errs[:2]} leaks={leak_errs[:2]} bounds={bounds_errs[:2]}")


def _check_upland_lake_sites(tag, mg, nodes):
    node_by_id = {n["id"]: n for n in nodes}
    sites = getattr(mg, "upland_lake_sites", None)
    errs = []
    if not isinstance(sites, list):
        errs.append(f"not a list: {type(sites).__name__}")
    else:
        seen_cells = set()
        for expected_idx, site in enumerate(sites):
            if not isinstance(site, dict):
                errs.append(f"site[{expected_idx}] not dict")
                continue
            bid = site.get("basin_id")
            if not isinstance(bid, int) or isinstance(bid, bool) or bid != expected_idx:
                errs.append(f"site[{expected_idx}] bad basin_id={bid!r}")
            cells = site.get("cells")
            if not isinstance(cells, list) or len(cells) < 1:
                errs.append(f"basin {bid} empty/invalid cells")
                continue
            elevs = []
            basin_cids = set()
            for c in cells:
                if not isinstance(c, dict):
                    errs.append(f"basin {bid} cell not dict")
                    continue
                cid = c.get("id")
                if not isinstance(cid, str) or cid not in node_by_id:
                    errs.append(f"basin {bid} unknown cell id={cid!r}")
                    continue
                if node_by_id[cid].get("type") not in LAND_TYPES:
                    errs.append(f"basin {bid} cell {cid} not land")
                if cid in seen_cells:
                    errs.append(f"basin {bid} duplicate cell {cid}")
                seen_cells.add(cid)
                basin_cids.add(cid)
                for fk in ("x", "y", "elevation"):
                    fv = c.get(fk)
                    if not isinstance(fv, (int, float)) or isinstance(fv, bool) or not math.isfinite(fv):
                        errs.append(f"basin {bid} cell {cid} bad {fk}={fv!r}")
                if isinstance(c.get("elevation"), (int, float)):
                    elevs.append(float(c["elevation"]))
            min_e = site.get("min_elevation")
            spill_l = site.get("spill_level")
            spill_c = site.get("spill_cell")
            if not isinstance(min_e, (int, float)) or not math.isfinite(min_e):
                errs.append(f"basin {bid} bad min_elevation={min_e!r}")
            elif elevs and abs(float(min_e) - min(elevs)) > 1e-6:
                errs.append(f"basin {bid} min_elevation {min_e} != min(cells) {min(elevs)}")
            if not isinstance(spill_l, (int, float)) or not math.isfinite(spill_l):
                errs.append(f"basin {bid} bad spill_level={spill_l!r}")
            elif isinstance(min_e, (int, float)) and float(spill_l) <= float(min_e):
                errs.append(f"basin {bid} spill_level {spill_l} <= min_elevation {min_e}")
            if not isinstance(spill_c, dict) or spill_c.get("id") not in node_by_id:
                errs.append(f"basin {bid} invalid spill_cell={spill_c!r}")
            else:
                if spill_c["id"] in basin_cids:
                    errs.append(f"basin {bid} spill_cell inside own basin")
                for fk in ("x", "y", "elevation"):
                    fv = spill_c.get(fk)
                    if not isinstance(fv, (int, float)) or isinstance(fv, bool) or not math.isfinite(fv):
                        errs.append(f"basin {bid} spill_cell bad {fk}={fv!r}")
        try:
            rt = json.loads(json.dumps(sites))
            if rt != sites:
                errs.append("JSON round-trip mismatch")
        except Exception as exc:
            errs.append(f"not JSON-serializable: {exc}")

    check(f"rule2 {tag}: upland_lake_sites valid schema & deduplicated (n={len(sites) if isinstance(sites, list) else -1})",
          not errs, "; ".join(errs[:3]))
    return list(sites) if isinstance(sites, list) else []


def _measure_flat_bank_relief8(terrain, polylines, h_min=2.0, h_max=7.5):
    """Sample `Terrain.relief(bx, by, 8.0)` on flat lowland river banks.

    Places each bank point 4.0 map units perpendicular to a river centerline (so
    the 8.0-unit relief disc spans the river bed itself) and requires flat
    lowland background ground 14.0 units away on the same side (`h_min <= h <= h_max`,
    inland `wdist >= 12.0`, far from any other river) so relief reflects channel
    carving rather than mountain flanks or coastal cliffs.
    """
    lines = [LineString([(float(p[0]), float(p[1])) for p in pts]) for pts in polylines if len(pts) >= 2]
    lines = [ln for ln in lines if ln.length >= 10.0]
    if not lines:
        return []
    tree = STRtree(lines)
    rows, cols = terrain.rows, terrain.cols

    def _collect(bg_rel_cap, lo_h):
        out = []
        for ln in lines:
            L = ln.length
            s = 4.0
            while s <= L - 4.0:
                p_prev = ln.interpolate(max(0.0, s - 1.5))
                p_curr = ln.interpolate(s)
                p_next = ln.interpolate(min(L, s + 1.5))
                tx = p_next.x - p_prev.x
                ty = p_next.y - p_prev.y
                tlen = math.hypot(tx, ty)
                if tlen > 1e-6:
                    nx, ny = -ty / tlen, tx / tlen
                    for sign in (1.0, -1.0):
                        bx = p_curr.x + sign * 4.0 * nx
                        by = p_curr.y + sign * 4.0 * ny
                        fx = p_curr.x + sign * 14.0 * nx
                        fy = p_curr.y + sign * 14.0 * ny
                        if not (20.0 <= bx <= cols - 20.0 and 20.0 <= by <= rows - 20.0):
                            continue
                        if not (20.0 <= fx <= cols - 20.0 and 20.0 <= fy <= rows - 20.0):
                            continue
                        wds = terrain.wdists([bx, fx], [by, fy])
                        if float(wds[0]) < 12.0 or float(wds[1]) < 12.0:
                            continue
                        h_bg = terrain.height(fx, fy)
                        if not (lo_h <= h_bg <= h_max):
                            continue
                        if terrain.relief(fx, fy, 6.0) >= bg_rel_cap:
                            continue
                        fpt = Point(fx, fy)
                        near_idxs = tree.query(fpt.buffer(8.0))
                        if any(lines[int(idx)].distance(fpt) < 8.0 for idx in near_idxs):
                            continue
                        out.append(terrain.relief(bx, by, 8.0))
                s += 5.0
        return out

    vals = _collect(0.55, h_min)
    if len(vals) < 5:
        vals = _collect(0.75, h_min)
    if len(vals) < 5 and h_min > 2.0:
        vals = _collect(0.75, 2.0)
    return vals


def run_rule2_checks(work):
    print("--- 2. rule-2 explicit invariants ---")
    all_upland_sites = []
    r2_compare_rel8 = None

    for seed, width, height, n_counties in RULE2_CASES:
        tag = f"{seed}_{width}x{height}_{n_counties}"
        out_dir = os.path.join(work, f"r2_{tag}")
        mg, nodes, edges, hf = _run_forge(seed, width, height, n_counties, rule=2, out_dir=out_dir)

        # Verify heightmap.bin on disk matches returned heightfield array exactly.
        bin_path = os.path.join(out_dir, "heightmap.bin")
        disk_hf = np.fromfile(bin_path, dtype=np.float32).reshape(hf.shape)
        check(f"rule2 {tag}: heightmap.bin matches returned heightfield",
              np.array_equal(disk_hf, hf))

        strokes = getattr(mg, "river_strokes_v2", None) or []
        terrain = ss.Terrain(hf)

        _check_sea_reach_and_dag(tag, nodes, edges, strokes)
        _check_zero_uphill(tag, terrain, strokes, mg)
        _check_crossings_and_clearance(tag, strokes)
        _check_containment(tag, nodes, strokes, width, height)
        sites = _check_upland_lake_sites(tag, mg, nodes)
        all_upland_sites.extend(sites)

        r2_rel8 = _measure_flat_bank_relief8(terrain, [st["points"] for st in strokes], h_min=2.0)
        r2_med = float(np.median(r2_rel8)) if r2_rel8 else float("inf")
        check(f"rule2 {tag}: flat river bank un-trenched (median relief8 < 1.0)",
              len(r2_rel8) >= 3 and r2_med < 1.0,
              f"n={len(r2_rel8)} median={r2_med:.3f}" if r2_rel8 else "no flat bank samples found")
        if (seed, width, height, n_counties) == UNTRENCH_COMPARE_CASE:
            r2_compare_rel8 = _measure_flat_bank_relief8(terrain, [st["points"] for st in strokes], h_min=3.5)

    check("rule2 aggregate: genuine upland-lake basins recorded across seeds",
          len(all_upland_sites) >= 1, f"total_basins={len(all_upland_sites)}")

    # Compare rule 1 vs rule 2 flat-bank relief8 on the same seed (and confirm rule-1 attributes).
    c_seed, c_w, c_h, c_n = UNTRENCH_COMPARE_CASE
    c_tag = f"{c_seed}_{c_w}x{c_h}_{c_n}"
    out_r1 = os.path.join(work, f"r1_cmp_{c_tag}")
    mg_r1, _nodes_r1, edges_r1, hf_r1 = _run_forge(c_seed, c_w, c_h, c_n, rule=1, out_dir=out_r1)
    check(f"rule1 {c_tag}: upland_lake_sites is [] and river_strokes_v2 is None",
          getattr(mg_r1, "upland_lake_sites", None) == [] and getattr(mg_r1, "river_strokes_v2", "x") is None,
          f"uls={getattr(mg_r1, 'upland_lake_sites', None)!r} strokes={getattr(mg_r1, 'river_strokes_v2', None)!r}")

    r1_paths = []
    for e in edges_r1:
        if e.get("type") == "HAS_RIVER" and e.get("path"):
            pts = json.loads(e["path"])
            if len(pts) >= 2:
                r1_paths.append(pts)
    r1_rel8 = _measure_flat_bank_relief8(ss.Terrain(hf_r1), r1_paths, h_min=3.5)
    r1_med = float(np.median(r1_rel8)) if r1_rel8 else 0.0
    r2_med = float(np.median(r2_compare_rel8)) if r2_compare_rel8 else float("inf")
    check(f"terrain un-trenched vs rule 1 on {c_tag} (r2 med < 1.0, r1 med > 1.0, r2 < 0.5*r1)",
          bool(r1_rel8) and bool(r2_compare_rel8) and r2_med < 1.0 and r1_med > 1.0 and r2_med < 0.5 * r1_med,
          f"r2_med={r2_med:.3f} (n={len(r2_compare_rel8 or ())}) vs r1_med={r1_med:.3f} (n={len(r1_rel8)})")

    # Rule-2 determinism: repeat forge on DETERMINISM_CASE -> byte-identical graph + heightfield.
    d_seed, d_w, d_h, d_n = DETERMINISM_CASE
    d_tag = f"{d_seed}_{d_w}x{d_h}_{d_n}"
    _mg_a, nodes_a, edges_a, hf_a = _run_forge(
        d_seed, d_w, d_h, d_n, rule=2, out_dir=os.path.join(work, f"r2_det_a_{d_tag}")
    )
    _mg_b, nodes_b, edges_b, hf_b = _run_forge(
        d_seed, d_w, d_h, d_n, rule=2, out_dir=os.path.join(work, f"r2_det_b_{d_tag}")
    )
    sha_g_a = rivers_golden._graph_sha(nodes_a, edges_a)
    sha_g_b = rivers_golden._graph_sha(nodes_b, edges_b)
    sha_h_a = hashlib.sha1(np.ascontiguousarray(hf_a, dtype=np.float32).tobytes()).hexdigest()
    sha_h_b = hashlib.sha1(np.ascontiguousarray(hf_b, dtype=np.float32).tobytes()).hexdigest()
    check(f"rule2 determinism {d_tag}: repeated forge yields identical graph and heightfield",
          sha_g_a == sha_g_b and sha_h_a == sha_h_b,
          f"graph {sha_g_a[:10]} vs {sha_g_b[:10]}; hf {sha_h_a[:10]} vs {sha_h_b[:10]}")

    return all_upland_sites


# ---------------------------------------------------------------------------
# 2b. place_siting.river_features arc-length (rule 2) vs vertex-stride (rule 1)
# ---------------------------------------------------------------------------

def run_river_features_checks():
    print("--- 2b. place_siting.river_features ---")
    # 1. Sparse 3-point 90-deg bend: rule 1 (2 vertices each side) misses it; rule 2 finds it.
    sparse_l = [[(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]]
    f_r1_sparse = place_siting.river_features(sparse_l, river_course_rule=1)
    f_r1_def = place_siting.river_features(sparse_l)
    f_r2_sparse = place_siting.river_features(sparse_l, river_course_rule=2)
    check("river_features: sparse 3-pt L-bend -> 0 under rule 1 (and default), >=1 near corner under rule 2",
          f_r1_sparse == [] and f_r1_def == [] and len(f_r2_sparse) >= 1
          and any(math.hypot(x - 10.0, y - 0.0) <= 2.0 for x, y in f_r2_sparse),
          f"r1={f_r1_sparse} r2={f_r2_sparse}")

    # 2. Short 5-point 90-deg bend (total arc 2.0 < 2 * FORT_BEND_ARC):
    #    rule 1 vertex-stride finds exact middle vertex; rule 2 arc-length skips it.
    tiny_5 = [[(0.0, 0.0), (0.5, 0.0), (1.0, 0.0), (1.0, 0.5), (1.0, 1.0)]]
    f_r1_tiny = place_siting.river_features(tiny_5, river_course_rule=1)
    f_r2_tiny = place_siting.river_features(tiny_5, river_course_rule=2)
    check("river_features: rule 1 keeps vertex stride on short 5-pt corner, rule 2 requires +/- arc window",
          len(f_r1_tiny) == 1 and math.hypot(f_r1_tiny[0][0] - 1.0, f_r1_tiny[0][1] - 0.0) < 1e-9
          and f_r2_tiny == [],
          f"r1={f_r1_tiny} r2={f_r2_tiny}")

    # 3. Densely sampled smooth 90-deg arc (radius 4.5, step ~0.5):
    #    over +/- 2 vertices (~1.0u) turn is 1.0/4.5 rad = 12.7 deg < 40 deg (rule 1 misses);
    #    over +/- FORT_BEND_ARC (4.0u) at arc midpoint turn is ~50.3 deg >= 40 deg (rule 2 detects).
    def _smooth_arc(step):
        r = 4.5
        pts = []
        # 6-unit straight lead-in along y=0 from x=-6 to x=0
        n_lead = max(1, int(round(6.0 / step)))
        for k in range(n_lead):
            pts.append((-6.0 + 6.0 * (k / float(n_lead)), 0.0))
        # Quarter circle centered at (0, r), radius r, angle -pi/2 -> 0
        arc_len = 0.5 * math.pi * r
        n_arc = max(2, int(round(arc_len / step)))
        for k in range(n_arc + 1):
            ang = -0.5 * math.pi + 0.5 * math.pi * (k / float(n_arc))
            pts.append((r * math.cos(ang), r + r * math.sin(ang)))
        # 6-unit straight lead-out along x=r from y=r to y=r+6
        for k in range(1, n_lead + 1):
            pts.append((r, r + 6.0 * (k / float(n_lead))))
        return [pts]

    dense_arc = _smooth_arc(0.5)
    coarse_arc = _smooth_arc(1.5)
    f_r1_dense = place_siting.river_features(dense_arc, river_course_rule=1)
    f_r2_dense = place_siting.river_features(dense_arc, river_course_rule=2)
    f_r2_coarse = place_siting.river_features(coarse_arc, river_course_rule=2)
    check("river_features: dense smooth bend missed by rule 1 vertex stride, detected consistently by rule 2 arc-length",
          f_r1_dense == [] and len(f_r2_dense) >= 1 and len(f_r2_coarse) >= 1
          and abs(len(f_r2_dense) - len(f_r2_coarse)) <= 2,
          f"r1_dense={len(f_r1_dense)} r2_dense={len(f_r2_dense)} r2_coarse={len(f_r2_coarse)}")

    # 4. Straight dense line -> 0 features under both rules.
    straight = [[(float(k), 0.0) for k in range(30)]]
    check("river_features: straight line yields 0 bends under both rules",
          place_siting.river_features(straight, river_course_rule=1) == []
          and place_siting.river_features(straight, river_course_rule=2) == [])

    # 5. Confluences: shared endpoint detected under both rules; T-junction detected under rule 2 only.
    shared_ep = [[(0.0, 0.0), (12.0, 0.0)], [(12.0, -12.0), (12.0, 0.0)]]
    t_junc = [[(0.0, 0.0), (24.0, 0.0)], [(12.0, -12.0), (12.0, 0.0)]]
    f_r1_ep = place_siting.river_features(shared_ep, river_course_rule=1)
    f_r2_ep = place_siting.river_features(shared_ep, river_course_rule=2)
    f_r1_tj = place_siting.river_features(t_junc, river_course_rule=1)
    f_r2_tj = place_siting.river_features(t_junc, river_course_rule=2)
    check("river_features: shared-endpoint confluence (rule 1 & 2) and T-junction confluence (rule 2)",
          any(math.hypot(x - 12.0, y) < 0.5 for x, y in f_r1_ep)
          and any(math.hypot(x - 12.0, y) < 0.5 for x, y in f_r2_ep)
          and f_r1_tj == []
          and any(math.hypot(x - 12.0, y) < 0.5 for x, y in f_r2_tj),
          f"r1_ep={f_r1_ep} r2_ep={f_r2_ep} r1_tj={f_r1_tj} r2_tj={f_r2_tj}")


# ---------------------------------------------------------------------------
# 3. GameState Rule Read (1 / 2 / Unmigrated) on Scratch Kuzu DBs
# ---------------------------------------------------------------------------

def _open_kuzu(path):
    db = kuzu.Database(path)
    return db, kuzu.Connection(db)


def _close_kuzu(db, conn):
    for obj in (conn, db):
        if obj is not None:
            try:
                obj.close()
            except Exception:
                pass


def _kuzu_rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _insert_gamestate_all_strings(conn, *, river_course_rule=None, upland_lake_sites=None):
    """Insert a GameState row writing EVERY STRING column explicitly (Kuzu law 10)."""
    info = _kuzu_rows(conn, "CALL table_info('GameState') RETURN *")
    col_types = {r[1]: str(r[2]).upper() for r in info}
    values = {
        "id": "global_state",
        "current_date": datetime.date(1066, 1, 1),
        "current_time": 840,
        "current_mode": "solo",
        "world_name": "RiversProbeRealm",
        "country_style": "England",
    }
    if "river_course_rule" in col_types and river_course_rule is not None:
        values["river_course_rule"] = int(river_course_rule)
    if "upland_lake_sites" in col_types:
        values["upland_lake_sites"] = "" if upland_lake_sites is None else str(upland_lake_sites)

    props = []
    params = {}
    for col, ctype in col_types.items():
        if col in values:
            val = values[col]
        elif ctype == "STRING":
            val = ""
        elif ctype == "STRING[]":
            val = []
        else:
            continue
        pname = f"p_{col}"
        props.append(f"{col}: ${pname}")
        params[pname] = val

    conn.execute("CREATE (g:GameState {%s})" % ", ".join(props), params)


def run_gamestate_kuzu_checks(work, sample_upland_sites):
    print("--- 3. GameState rule read (1 / 2 / unmigrated) ---")
    check("world_river_course_rule: None-safe returns 1",
          ss.world_river_course_rule(None) == 1)

    # 3a. Unmigrated legacy DB (NO river_course_rule / upland_lake_sites columns).
    legacy_path = os.path.join(work, "gs_unmigrated.kuzu")
    db, conn = _open_kuzu(legacy_path)
    try:
        conn.execute(
            "CREATE NODE TABLE GameState ("
            "id STRING, current_date DATE, current_time INT64, "
            "current_mode STRING, world_name STRING, country_style STRING, "
            "PRIMARY KEY (id))"
        )
        _insert_gamestate_all_strings(conn)
        r_unmig = ss.world_river_course_rule(conn)
        check("GameState unmigrated DB (missing columns): world_river_course_rule == 1",
              r_unmig == 1, f"got {r_unmig!r}")

        # Apply the Rivers I GameState migrations from POST_BIRTH_MIGRATIONS (outside any txn).
        riv_alters = [
            stmt for stmt in schema.POST_BIRTH_MIGRATIONS
            if "GameState" in stmt and ("river_course_rule" in stmt or "upland_lake_sites" in stmt)
        ]
        check("schema.POST_BIRTH_MIGRATIONS declares both Rivers I GameState columns",
              len(riv_alters) == 2, f"found {riv_alters!r}")
        for stmt in riv_alters:
            conn.execute(stmt)
    finally:
        _close_kuzu(db, conn)

    # Reopen migrated legacy DB and verify rule=1 and non-NULL ''.
    db, conn = _open_kuzu(legacy_path)
    try:
        r_post_mig = ss.world_river_course_rule(conn)
        rows = _kuzu_rows(
            conn,
            "MATCH (g:GameState) RETURN g.river_course_rule, g.upland_lake_sites ORDER BY g.id LIMIT 1",
        )
        check("GameState legacy DB after POST_BIRTH_MIGRATIONS: rule == 1, upland_lake_sites == ''",
              r_post_mig == 1 and len(rows) == 1 and rows[0][0] == 1 and rows[0][1] == "",
              f"rule={r_post_mig!r} rows={rows!r}")
    finally:
        _close_kuzu(db, conn)

    # 3b. Fresh schema DB with Rule-1 GameState row.
    r1_path = os.path.join(work, "gs_rule1.kuzu")
    db, conn = _open_kuzu(r1_path)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            schema.apply_schema(conn)
        _insert_gamestate_all_strings(conn, river_course_rule=1, upland_lake_sites="")
        r1_imm = ss.world_river_course_rule(conn)
    finally:
        _close_kuzu(db, conn)

    db, conn = _open_kuzu(r1_path)
    try:
        r1_reopen = ss.world_river_course_rule(conn)
        rows = _kuzu_rows(
            conn,
            "MATCH (g:GameState) RETURN g.river_course_rule, g.upland_lake_sites ORDER BY g.id LIMIT 1",
        )
        check("GameState rule-1 DB: world_river_course_rule == 1 and upland_lake_sites == '' across reopen",
              r1_imm == 1 and r1_reopen == 1 and len(rows) == 1
              and rows[0][0] == 1 and rows[0][1] == "" and rows[0][1] is not None,
              f"imm={r1_imm!r} reopen={r1_reopen!r} rows={rows!r}")
    finally:
        _close_kuzu(db, conn)

    # 3c. Fresh schema DB with Rule-2 GameState row + real upland_lake_sites JSON.
    r2_path = os.path.join(work, "gs_rule2.kuzu")
    uls_payload = json.dumps(sample_upland_sites)
    db, conn = _open_kuzu(r2_path)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            schema.apply_schema(conn)
        _insert_gamestate_all_strings(conn, river_course_rule=2, upland_lake_sites=uls_payload)
        r2_imm = ss.world_river_course_rule(conn)
    finally:
        _close_kuzu(db, conn)

    db, conn = _open_kuzu(r2_path)
    try:
        r2_reopen = ss.world_river_course_rule(conn)
        rows = _kuzu_rows(
            conn,
            "MATCH (g:GameState) RETURN g.river_course_rule, g.upland_lake_sites ORDER BY g.id LIMIT 1",
        )
        raw_uls = rows[0][1] if rows else None
        parsed_uls = json.loads(raw_uls) if isinstance(raw_uls, str) and raw_uls else None
        check("GameState rule-2 DB: world_river_course_rule == 2 and upland_lake_sites JSON round-trips non-NULL",
              r2_imm == 2 and r2_reopen == 2 and len(rows) == 1 and rows[0][0] == 2
              and isinstance(raw_uls, str) and parsed_uls == sample_upland_sites,
              f"imm={r2_imm!r} reopen={r2_reopen!r} raw_type={type(raw_uls).__name__} match={parsed_uls == sample_upland_sites}")
    finally:
        _close_kuzu(db, conn)

    # 3d. Rule-2 GameState row with 0 basins ("[]" JSON array string per population_engine convention).
    r2_empty_path = os.path.join(work, "gs_rule2_empty.kuzu")
    db, conn = _open_kuzu(r2_empty_path)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            schema.apply_schema(conn)
        _insert_gamestate_all_strings(conn, river_course_rule=2, upland_lake_sites="[]")
    finally:
        _close_kuzu(db, conn)

    db, conn = _open_kuzu(r2_empty_path)
    try:
        r2_empty_rule = ss.world_river_course_rule(conn)
        rows = _kuzu_rows(
            conn,
            "MATCH (g:GameState) RETURN g.river_course_rule, g.upland_lake_sites ORDER BY g.id LIMIT 1",
        )
        raw_empty = rows[0][1] if rows else None
        check("GameState rule-2 empty-basins DB: rule == 2 and upland_lake_sites == '[]' parses to []",
              r2_empty_rule == 2 and len(rows) == 1 and rows[0][0] == 2
              and raw_empty == "[]" and json.loads(raw_empty) == [],
              f"rule={r2_empty_rule!r} raw={raw_empty!r}")
    finally:
        _close_kuzu(db, conn)


def main():
    work_parent = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None
    work = tempfile.mkdtemp(prefix="rivers_probe_", dir=work_parent)
    old_tempdir = tempfile.tempdir
    tempfile.tempdir = work
    try:
        run_golden_checks()
        sample_upland_sites = run_rule2_checks(work)
        run_river_features_checks()
        run_gamestate_kuzu_checks(work, sample_upland_sites)
    except Exception as exc:
        traceback.print_exc()
        check("rivers_probe ran without crashing", False, f"{type(exc).__name__}: {exc}")
    finally:
        tempfile.tempdir = old_tempdir
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print("  " + f)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
