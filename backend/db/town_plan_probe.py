"""
Town layout v2 probe (town-layout epic, phase B1): the invariants of db/town_plan.py over a fixed
set of synthetic settings and, when the real settings dump is present, a sample of real places.

Needs NO world database (pure geometry); runs directly or through the runner:
    backend/.venv/Scripts/python.exe backend/db/town_plan_probe.py
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_plan_probe

Checked for every layout (town_plan.validate_layout): every building inside the map and out of the
water; no two buildings overlapping (rows touch, never overlap); every door within reach of a road;
the road graph one piece from every entry (crossings included); no road ending nowhere (a dead end
is at a door, an entry at the rim, or a named feature); every roster item placed; every crossing
touching both banks; the king's road continuous when it runs through; a road to bearing b entering
at the rim point (sin b, -cos b); a village with a green; a city walled, with a gate on every road
through its wall. Plus here: determinism (the same inputs give the identical layout), the compass
end to end (a road to the east enters at +x, to the south at +z), the heightfield's shape and its
water lying below its banks, and the kinds differing (a village has no market, a city a cathedral).

ROUND C (logs/townlay/PLAN_C.md): a steep hillside town, a crag town with its cliff, a hill city
walled along its crest, an incised and a flat loop city (neck wall, bridges with a level), a walled
planted grid (a rectangular wall) and a walled bridge town and port (curtains end ON the bank in end
towers, none in the water): no footprint over the slope limit or on a scarp (validate_layout, from
each slot's max_grade / h_span and the scarp patches), every roster structure placed, deterministic;
and negatives showing the slope invariant catches a steep footprint and one on a scarp.

The real sample reads logs/townlay/settings_greyrockgard.json from this checkout or the main one
(or $SOVEREIGN_TOWNPLAN_SETTINGS); without it only the synthetic set runs.
"""
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db import town_plan as tp  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (("  -- " + detail) if (detail and not cond) else ""))


def built_walls(lay):
    """The walls a place STANDS behind (P4b): an unwalled town's dormant line (built False) is no
    wall to these checks (its own are in town_walls_dormant_probe); an old layout's carry no `built`."""
    w = lay.get("walls")
    return w if (w and w.get("built", True) is not False) else None


def setting(**kw):
    st = {"v": 1, "map_radius": 5.0, "coast": None, "river": None,
          "relief": {"elevation": 5.0, "relief8": 0.4, "slope": 0.02, "aspect_deg": None, "hilltop": False},
          "on_hills": False, "woods": {"density": 0.0, "by_octant": [0.0] * 8}, "open": True,
          "mountains": None, "roads": [], "kings_road": None, "site": "open"}
    st.update(kw)
    return st


def road(b, cls="local", to="loc_x"):
    return {"bearing_deg": float(b), "class": cls, "to_id": "%s_%d" % (to, int(b))}


SYN = [
    ("street village, two opposite roads", "Village",
     setting(map_radius=4.6, roads=[road(10), road(190)])),
    ("green village, four roads", "Village",
     setting(map_radius=4.8, roads=[road(0), road(90), road(180), road(270)])),
    ("ford village on a river", "Village",
     setting(map_radius=4.8, roads=[road(0), road(180)],
             river={"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 45.0}, {"bearing_deg": 225.0}],
                    "flow_bearing_deg": 225.0, "width": 1.6}, site="river")),
    ("harbour village", "Village",
     setting(map_radius=4.6, roads=[road(0)],
             coast={"dist": 2.0, "bearing_deg": 180.0, "kind": "beach", "lake": False}, site="harbour")),
    ("no-road hamlet", "Village", setting(map_radius=4.2, roads=[])),
    ("bridge town, seat, king's road through", "Town",
     setting(map_radius=6.0, roads=[road(0, "kings"), road(180, "kings"), road(75)], kings_road="through",
             river={"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 90.0}, {"bearing_deg": 270.0}],
                    "flow_bearing_deg": 90.0, "width": 2.2}, site="bridge", seat=True)),
    ("hill town", "Town",
     setting(map_radius=6.2, roads=[road(45), road(225), road(315, "border")], on_hills=True,
             relief={"elevation": 9.0, "relief8": 3.6, "slope": 0.22, "aspect_deg": 135.0, "hilltop": False},
             mountains={"dist": 14.0, "bearing_deg": 300.0}, open=False)),
    ("crossroads town, four roads, king's road", "Town",
     setting(map_radius=6.5, roads=[road(30, "kings"), road(100), road(200, "kings"), road(290)],
             kings_road="through", woods={"density": 0.4, "by_octant": [0.0, 0.6, 0.8, 0.2, 0, 0, 0, 0]})),
    ("one-road town", "Town", setting(map_radius=5.6, roads=[road(250)])),
    ("river city, four crossings", "City",
     setting(map_radius=10.0, roads=[road(0, "kings"), road(170, "kings"), road(80), road(260), road(320)],
             kings_road="through",
             river={"dist": 0.4, "through": True,
                    "crossings": [{"bearing_deg": 20.0}, {"bearing_deg": 110.0}, {"bearing_deg": 200.0},
                                  {"bearing_deg": 300.0}],
                    "flow_bearing_deg": 200.0, "width": 2.0}, site="bridge")),
    ("port city", "City",
     setting(map_radius=10.5, roads=[road(200), road(260, "border"), road(130)],
             coast={"dist": 2.4, "bearing_deg": 30.0, "kind": "shore", "lake": False}, site="harbour")),
    # the rare sites, forced (the real world above has no low-relief river town to deal them)
    ("river-loop town (forced)", "Town",
     setting(map_radius=6.2, roads=[road(10), road(200, "kings"), road(120, "kings")], kings_road="through",
             river={"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 60.0}, {"bearing_deg": 250.0}],
                    "flow_bearing_deg": 250.0, "width": 2.0}, site="river"), "river_loop"),
    ("planted grid town (forced)", "Town",
     setting(map_radius=6.0, roads=[road(0, "kings"), road(180, "kings"), road(95)], kings_road="through"),
     "planted_grid"),
]

# ---- ROUND C (logs/townlay/PLAN_C.md): the land decides ---------------------------------------
STEEP_RELIEF = {"elevation": 10.0, "relief8": 3.8, "slope": 0.45, "aspect_deg": 200.0, "hilltop": False}
LOOP_RIVER = {"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 70.0}, {"bearing_deg": 250.0}],
              "flow_bearing_deg": 250.0, "width": 2.2}
SYN_C = [
    # (label, kind, setting, forced archetype, sid)
    ("C steep hillside town", "Town",
     setting(map_radius=6.0, roads=[road(60), road(240), road(150)], on_hills=True, relief=STEEP_RELIEF,
             open=False), "hillside_town", "loc_probe_c_hill"),
    ("C crag town with a cliff", "Town",
     setting(map_radius=6.2, roads=[road(20, "kings"), road(200, "kings"), road(110)], kings_road="through",
             on_hills=True, relief={"elevation": 12.0, "relief8": 4.5, "slope": 0.3, "aspect_deg": 90.0,
                                    "hilltop": True},
             mountains={"dist": 12.0, "bearing_deg": 300.0}, open=False), "crag_town", "loc_probe_c_crag"),
    ("C hill city on a crest", "City",
     setting(map_radius=10.0, roads=[road(30, "kings"), road(210, "kings"), road(120), road(300)],
             kings_road="through", on_hills=True,
             relief={"elevation": 12.0, "relief8": 3.2, "slope": 0.25, "aspect_deg": 140.0, "hilltop": True},
             open=False), "hill_city", "loc_probe_c_hillcity"),
    ("C incised loop city", "City",
     setting(map_radius=10.5, roads=[road(15, "kings"), road(200, "kings"), road(110), road(290)],
             kings_road="through", on_hills=True,
             relief={"elevation": 9.0, "relief8": 3.4, "slope": 0.2, "aspect_deg": 30.0, "hilltop": False},
             river=LOOP_RIVER, site="river", open=False), "loop_city", "loc_probe_c_loopcity"),
    ("C flat loop city", "City",
     setting(map_radius=10.5, roads=[road(15, "kings"), road(200, "kings"), road(110), road(290)],
             kings_road="through", river=LOOP_RIVER, site="river"), "loop_city", "loc_probe_c_flatloop"),
]
# walled towns: the wall is a seeded minority, so the first id (in a fixed list) that the site walls
SYN_C_WALLED = [
    ("C walled planted grid", "Town",
     setting(map_radius=6.0, roads=[road(0, "kings"), road(180, "kings"), road(95, "border")],
             kings_road="through"), "planted_grid", "loc_probe_c_grid"),
    ("C walled bridge town", "Town",
     setting(map_radius=6.0, roads=[road(0, "kings"), road(180, "kings"), road(75, "border")],
             kings_road="through",
             river={"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 90.0}, {"bearing_deg": 270.0}],
                    "flow_bearing_deg": 90.0, "width": 2.2}, site="bridge"), "bridge_town", "loc_probe_c_bridge"),
]


def walled_sid(prefix, kind, st, arch, tries=40):
    for k in range(tries):
        sid = "%s_%02d" % (prefix, k)
        lay = tp.generate_town_layout(sid, kind, st, tp.charter_roster(sid, kind, st), archetype=arch)
        if built_walls(lay) and lay["archetype"] == arch:
            return sid
    return None


def wall_water_faults(lay):
    """No curtain point in the water; each open curtain that stops at the water ends ON the bank
    (within 4 m of it, never 9 m short) in an end tower."""
    from shapely.geometry import LineString, Point
    out = []
    w = built_walls(lay)
    water = tp.layout_water(lay)
    if not w or water is None:
        return out
    ends = [(t["x"], t["z"]) for t in w.get("towers") or [] if t.get("kind") == "end"]
    for line in w["line"]:
        ln = LineString(line)
        for s in range(0, int(ln.length) + 1, 2):
            p = ln.interpolate(float(s))
            if water.distance(p) < 1.0:
                out.append("a curtain point stands in the water at (%.0f, %.0f)" % (p.x, p.y))
                break
        if ln.is_ring:
            continue
        for e in (line[0], line[-1]):
            d = water.distance(Point(e))
            if d < 12.0:
                if d > 4.0:
                    out.append("a curtain stops %.1f m short of the water" % d)
                if not any(math.hypot(e[0] - x, e[1] - z) < 3.0 for x, z in ends):
                    out.append("a curtain ends at the water with no end tower at (%.0f, %.0f)" % (e[0], e[1]))
    return out


def slope_faults(lay):
    out = []
    for i, b in enumerate(lay["buildings"]):
        if b.get("max_grade") is None or b.get("h_span") is None:
            out.append("%d %s: no max_grade / h_span on the slot" % (i, b["name"]))
            continue
        if b["max_grade"] > tp.HOUSE_MAX_GRADE + 5e-4:
            out.append("%d %s: grade %.3f" % (i, b["name"], b["max_grade"]))
        if b["h_span"] > tp.span_limit(b) + 5e-3:
            out.append("%d %s: span %.2f" % (i, b["name"], b["h_span"]))
    return out


def _routed_seg_ids(lay):
    """Segment indices in lay['roads'] that belong to routed entry / castle-gate roads or water
    crossings (the only lines allowed to climb a scarp when an entry leaves no other way)."""
    import heapq
    segs = lay["roads"]
    routed = set()
    key = lambda x, z: (round(float(x), 2), round(float(z), 2))  # noqa: E731
    adj = {}
    nodes = set()
    for idx, s in enumerate(segs):
        u, v = key(s["x1"], s["z1"]), key(s["x2"], s["z2"])
        nodes.add(u)
        nodes.add(v)
        d = math.hypot(s["x2"] - s["x1"], s["z2"] - s["z1"])
        adj.setdefault(u, []).append((v, d, idx, s["type"]))
        adj.setdefault(v, []).append((u, d, idx, s["type"]))
        if s["type"] in tp.CROSSING_TYPES:
            routed.add(idx)

    def _near_node(px, pz, max_d=None, allowed_types=None):
        cand = nodes
        if allowed_types is not None:
            cand = {u for s in segs if s["type"] in allowed_types
                    for u in (key(s["x1"], s["z1"]), key(s["x2"], s["z2"]))}
        best = None
        for k in cand:
            dd = math.hypot(k[0] - px, k[1] - pz)
            if (max_d is None or dd <= max_d) and (best is None or dd < best[0]):
                best = (dd, k)
        return best[1] if best is not None else None

    def _shortest_edges(src, goals, allowed_types):
        if src is None or not goals or src in goals:
            return set()
        dist = {src: 0.0}
        prev = {}
        pq = [(0.0, src)]
        hit = None
        while pq:
            cd, u = heapq.heappop(pq)
            if cd > dist.get(u, 1e30) + 1e-9:
                continue
            if u in goals:
                hit = u
                break
            for v, w, idx, typ in adj.get(u, ()):
                if typ not in allowed_types:
                    continue
                nd = cd + w
                if nd + 1e-9 < dist.get(v, 1e30):
                    dist[v] = nd
                    prev[v] = (u, idx)
                    heapq.heappush(pq, (nd, v))
        if hit is None:
            return set()
        out = set()
        cur = hit
        while cur in prev:
            pu, idx = prev[cur]
            out.add(idx)
            cur = pu
        return out

    kind = lay.get("kind")
    nx, nz = lay.get("nucleus") or [lay["size"] / 2.0, lay["size"] / 2.0]
    if kind in ("Town", "City"):
        for idx, s in enumerate(segs):
            if s["type"] in ("kings_road", "arterial"):
                routed.add(idx)
        main_nodes = {u for idx in routed if segs[idx]["type"] in ("kings_road", "arterial")
                      for u in (key(segs[idx]["x1"], segs[idx]["z1"]),
                                key(segs[idx]["x2"], segs[idx]["z2"]))}
        if not main_nodes:
            nn = _near_node(nx, nz)
            if nn is not None:
                main_nodes = {nn}
        for f in lay.get("features") or []:
            if f.get("kind") == "castle" and f.get("gate"):
                gn = _near_node(f["gate"][0], f["gate"][1], max_d=3.0)
                routed |= _shortest_edges(gn, main_nodes,
                                          ("street", "kings_road", "arterial") + tp.CROSSING_TYPES)
    else:
        for idx, s in enumerate(segs):
            if s["type"] == "kings_road":
                routed.add(idx)
        prim_types = ("street", "kings_road") + tp.CROSSING_TYPES
        n_node = _near_node(nx, nz, allowed_types=prim_types) or _near_node(nx, nz)
        goals_prim = {n_node} if n_node is not None else set()
        for e in lay.get("entries") or []:
            if e.get("joined") and e.get("primary") and e.get("road_type") == "street":
                en = _near_node(e["x"], e["z"], max_d=3.0)
                routed |= _shortest_edges(en, goals_prim, prim_types)
        core_nodes = {u for idx, s in enumerate(segs)
                      if idx in routed or s["type"] in ("kings_road", "street", "lane") + tp.CROSSING_TYPES
                      for u in (key(s["x1"], s["z1"]), key(s["x2"], s["z2"]))}
        if not core_nodes and n_node is not None:
            core_nodes = {n_node}
        for e in lay.get("entries") or []:
            if e.get("joined") and e.get("road_type") == "track":
                en = _near_node(e["x"], e["z"], max_d=3.0)
                routed |= _shortest_edges(en, core_nodes, ("track",) + tp.CROSSING_TYPES)
    return routed


def lane_scarp_faults(lay):
    """Fix round C (item B) + F3-A: in every settlement kind (Village, Town, City), no unrouted
    skeleton road (back lanes, rings, market/green/end loops, loop spines, quay streets, water
    lanes/tracks, door spurs) crosses a cliff; only routed entry / castle-gate roads and bridges
    may cross one."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union
    sc = [Polygon(p["poly"]) for p in lay["ground"]["patches"] if p["kind"] == "scarp" and len(p["poly"]) >= 3]
    if not sc:
        return []
    scarp = unary_union([g if g.is_valid else g.buffer(0) for g in sc])
    routed = _routed_seg_ids(lay)
    out = []
    for idx, s in enumerate(lay["roads"]):
        if idx in routed:
            continue
        ln = LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])])
        if ln.intersection(scarp).length > 1.0:
            out.append("a %s crosses the scarp at (%.0f, %.0f)" % (s["type"], s["x1"], s["z1"]))
    return out


CLIFF_PROBE_WIN = 10.0     # m: (F3-D) a road's grade on a scarp is measured over this ...
CLIFF_PROBE_SLACK = 0.02   # ... and may exceed tp.ROAD_CART_GRADE by this much ...
CLIFF_EDGE_TOL = 3.0       # ... m: inside the scarp patch drawn less this (its outline is the land's
                           # cell grid: a road at the cliff's foot is not on it)
CLIFF_CROSSING_CLEAR = 8.0 # m: round a bridge, ford or ferry its landing on a gorge's rim is the crossing's


def road_cliff_faults(lay, hf):
    """F3-D (the user on Marshton City, 11-15: "is the road off a cliff-face?"): on EVERY road -
    routed entry and castle-gate roads too - a stretch inside a scarp patch climbs no steeper than
    a cart's grade (+ CLIFF_PROBE_SLACK) over CLIFF_PROBE_WIN (heights from the heightfield): a road
    crosses a cliff only as a ramp along it, or not at all. Bridges, fords and ferries span (and
    land on the rim within CLIFF_CROSSING_CLEAR); the
    entry ramps at the map's rim (within tp.ENTRY_STEEP_TRACK_LEN of the edge) are the setting's."""
    import numpy as np
    import shapely
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union
    sc = [Polygon(p["poly"]) for p in lay["ground"]["patches"] if p["kind"] == "scarp" and len(p["poly"]) >= 3]
    if not sc:
        return []
    scarp = unary_union([g if g.is_valid else g.buffer(0) for g in sc]).buffer(-CLIFF_EDGE_TOL)
    spans = [LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]) for s in lay["roads"]
             if s["type"] in tp.CROSSING_TYPES]
    if spans:
        scarp = scarp.difference(unary_union(spans).buffer(CLIFF_CROSSING_CLEAR))
    if scarp.is_empty:
        return []
    S = lay["size"]
    H = np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE
    types = tuple(sorted({s["type"] for s in lay["roads"]} - set(tp.CROSSING_TYPES)))
    out = []
    for typ, p in _road_chains(lay, types):
        p = np.array(p, dtype=float)
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
        if cum[-1] < 2.0:
            continue
        sv = np.linspace(0.0, cum[-1], max(2, int(cum[-1])) + 1)
        q = np.column_stack([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])])
        ins = shapely.contains_xy(scarp, q[:, 0], q[:, 1])
        ins &= np.minimum(np.minimum(q[:, 0], S - q[:, 0]), np.minimum(q[:, 1], S - q[:, 1])) > tp.ENTRY_STEEP_TRACK_LEN
        if not ins.any():
            continue
        hq = tp.ndimage.map_coordinates(H, [q[:, 1], q[:, 0]], order=1, mode="nearest")
        k = int(np.searchsorted(sv, 0.5 * CLIFF_PROBE_WIN))
        lo = np.clip(np.arange(len(q)) - k, 0, len(q) - 1)
        hi = np.clip(np.arange(len(q)) + k, 0, len(q) - 1)
        g = np.abs(hq[hi] - hq[lo]) / np.maximum(sv[hi] - sv[lo], 1e-6)
        bad = ins & (g > tp.ROAD_CART_GRADE + CLIFF_PROBE_SLACK)
        if bad.any():
            i = int(np.argmax(np.where(bad, g, 0.0)))
            out.append("a %s runs down the cliff face: %.0f m on the scarp over %.0f%%, %.0f%% at (%.0f, %.0f)"
                       % (typ, float(bad.sum() * (sv[1] - sv[0])), 100 * (tp.ROAD_CART_GRADE + CLIFF_PROBE_SLACK),
                          100 * g[i], q[i, 0], q[i, 1]))
    return out


def road_water_faults(lay):
    """Fix round C (N9): a road crosses water only on a bridge, ford or ferry."""
    from shapely.geometry import LineString
    water = tp.layout_water(lay)
    if water is None:
        return []
    inner = water.buffer(-1.0)
    out = []
    for s in lay["roads"]:
        if s["type"] in tp.CROSSING_TYPES:
            continue
        ln = LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])])
        if ln.intersection(inner).length > 1.0:
            out.append("a %s runs in the water at (%.0f, %.0f)" % (s["type"], s["x1"], s["z1"]))
    return out


def round_c_fixes():
    """Fix round C: the invariants added to validate_layout, each shown failing on a doctored
    layout (negatives), plus the consumer fix in street_crowd."""
    import copy
    from shapely.geometry import Polygon
    lab, kind, st, arch, sid = SYN_C[0]                  # the steep hillside town
    roster = tp.charter_roster(sid, kind, st)
    lay = tp.generate_town_layout(sid, kind, st, roster, archetype=arch)
    check("FIX C: the hillside town carries its growth's spare plots (validate clean)",
          not tp.validate_layout(lay, st, roster), "; ".join(tp.validate_layout(lay, st, roster)[:3]))
    bad = copy.deepcopy(lay)
    bad["buildings"] = [b for b in bad["buildings"] if b["plot_state"] != "spare"]
    check("NEGATIVE FIX C: a layout stripped of its spare plots fails (growth needs them)",
          any("spare plots" in e for e in tp.validate_layout(bad, st, roster)))
    bad = copy.deepcopy(lay)
    sp = [b for b in bad["buildings"] if b["plot_state"] == "spare"]
    bu = [b for b in bad["buildings"] if b["plot_state"] == "built"]
    if sp and bu:
        sp[0]["founded"], bu[-1]["founded"] = -1, 10 ** 6
        check("NEGATIVE FIX C: a spare plot founded before a built one fails",
              any("founded" in e for e in tp.validate_layout(bad)))
    bad = copy.deepcopy(lay)
    bad["buildings"][0].pop("max_grade", None)
    check("NEGATIVE FIX C: a slot with no max_grade fails (no longer a silent pass)",
          any("max_grade" in e for e in tp.validate_layout(bad)))
    bad = copy.deepcopy(lay)
    lm = [b for b in bad["buildings"] if b["role"] not in ("row", "market")]
    if lm:
        lm[0]["h_span"] = tp.span_limit(lm[0]) + 1.0
        check("NEGATIVE FIX C: a landmark spanning more height than its limit fails",
              any("spans" in e for e in tp.validate_layout(bad)))
    bad = copy.deepcopy(lay)
    bad["greens"] = [g for g in bad["greens"] if g["kind"] != "market"]
    check("NEGATIVE FIX C (N8): a town with no market place fails",
          any("market place" in e for e in tp.validate_layout(bad)))
    # walls: lines alongside line; the market inside the enclosure; the stores inside (N12)
    for label, kind2, st2, arch2, prefix in SYN_C_WALLED:
        sid2 = walled_sid(prefix, kind2, st2, arch2)
        if not sid2:
            continue
        r2 = tp.charter_roster(sid2, kind2, st2)
        lw = tp.generate_town_layout(sid2, kind2, st2, r2, archetype=arch2)
        w = lw["walls"]
        check("FIX C %s: walls.lines emitted alongside walls.line" % label, w.get("lines") == w.get("line"))
        enc = Polygon(w["poly"])
        mk = [g for g in lw["greens"] if g["kind"] == "market"]
        check("FIX C %s: the enclosure holds the market place" % label,
              bool(mk) and enc.buffer(2.0).contains(Polygon(mk[0]["poly"])))
        stores = [b for b in lw["buildings"] if b["name"] in tp.SIEGE_STORES and b["plot_state"] == "built"]
        check("FIX C (N12) %s: the stores, granary, armoury and bank stand inside the walls (%d)" % (label, len(stores)),
              all(enc.buffer(2.0).contains(tp.footprint(b)) for b in stores))
        if stores:
            bad = copy.deepcopy(lw)
            s0 = [b for b in bad["buildings"] if b["name"] in tp.SIEGE_STORES][0]
            far = enc.centroid
            s0["x"], s0["z"] = far.x + 2.0 * (enc.bounds[2] - enc.bounds[0]), far.y
            check("NEGATIVE FIX C (N12) %s: a store moved outside the walls fails" % label,
                  any("outside the walls" in e for e in tp.validate_layout(bad)))
        if label.startswith("C walled planted grid"):
            built = [b for b in lw["buildings"] if b["role"] == "row" and b["plot_state"] == "built"]
            ins = sum(1 for b in built if enc.contains(tp.footprint(b).centroid))
            check("FIX C (item I) %s: the grid is sized to its houses - most of them inside (%d of %d)"
                  % (label, ins, len(built)), ins >= 0.8 * len(built))
        cr = lw["crossings"]
        check("FIX C %s: every crossing carries its per-end levels" % label,
              all(len(c.get("levels") or []) == 2 for c in cr))
    # the gorge-bridge allowance is a gorge's only: a flat site's bridge with an end 30 m off the
    # bank fails however high its level says it is
    lab3, kind3, st3 = SYN[5][:3]
    lb = tp.generate_town_layout("loc_probe_05", kind3, st3, None)
    br = [c for c in lb["crossings"] if c["kind"] == "bridge"]
    if br:
        bad = copy.deepcopy(lb)
        c0 = [c for c in bad["crossings"] if c["kind"] == "bridge"][0]
        dx, dz = c0["b"][0] - c0["a"][0], c0["b"][1] - c0["a"][1]
        L = max(1e-6, (dx * dx + dz * dz) ** 0.5)
        c0["b"] = [c0["b"][0] + dx / L * 30.0, c0["b"][1] + dz / L * 30.0]
        c0["level"] = 99.0
        check("NEGATIVE FIX C (item F): off a gorge, a 'high' bridge 30 m short of the bank fails",
              any("reach the bank" in e for e in tp.validate_layout(bad)))
    # street_crowd (item H): a scarp is no standing ground; a layout without one is unchanged
    from db.street_crowd import StreetPlan
    lab4, kind4, st4, arch4, sid4 = SYN_C[1]             # the crag town with its cliff
    lc = tp.generate_town_layout(sid4, kind4, st4, tp.charter_roster(sid4, kind4, st4), archetype=arch4)
    sc = [p for p in lc["ground"]["patches"] if p["kind"] == "scarp"]
    if sc:
        pt = Polygon(sc[0]["poly"]).representative_point()
        sp_ = StreetPlan(lc)
        check("FIX C (item H): StreetPlan stands nobody on a scarp", sp_.in_footprint(pt.x, pt.y, 0.0)
              and sp_._clearance(pt.x, pt.y) == 0.0)
        flat = copy.deepcopy(lc)
        flat["ground"]["patches"] = [p for p in flat["ground"]["patches"] if p["kind"] != "scarp"]
        sf = StreetPlan(flat)
        check("FIX C (item H): without scarp patches StreetPlan has no cliff and the point stands again",
              sf._scarp is None and not sf._on_scarp(pt.x, pt.y))


def round_f3a_fixes():
    """Fix round F3-A: positive and negative checks for items 1-5."""
    import copy
    from shapely.geometry import Point, Polygon

    # 1. A house placed twice: place_rows clears unplaced queues/pending and top_up_spares adds
    #    ONLY residential spare plots (never roster items or shops).
    st_crowd = setting(map_radius=2.5, roads=[road(0)])
    r_crowd = ["Bakery"] * 25 + ["Small House"] * 180
    P1 = tp._Plan("loc_probe_f3a_crowd", "Village", st_crowd, r_crowd, None)
    P1.site()
    P1.coast_facts()
    P1.river_facts()
    P1.choose_archetype()
    P1.build_water()
    P1.entry_points()
    P1.choose_nucleus()
    P1.build_terrain()
    P1.settle_nucleus()
    P1.skeleton()
    P1.network(P1.lines)
    P1.net_dist()
    P1.obstacles()
    P1.frontage()
    P1.place_specials("core")
    P1.place_rows()
    check("F3-A (1): overcrowded place_rows records unplaced items and clears pending",
          bool(P1.unplaced) and P1._rows_state[0]["pending"] is None)
    before_n = len(P1.buildings)
    row_ways = [p.get("way") for p in P1.plots if p.get("kind") == "row" and p.get("building") is not None]
    free_way = row_ways[0] if row_ways else None
    for p in P1.plots:
        if p.get("kind") == "row" and p.get("building") is not None and p.get("way") == free_way:
            p["dead"] = True
            P1.buildings[p["building"]]["dead"] = True
    for cu in P1._rows_state[1]:
        cu["s"] = 6.0
        cu["fails"] = 0
        cu["prev"] = None
    P1.top_up_spares()
    added = [b for b in P1.buildings[before_n:] if not b.get("dead")]
    live_ris = [b["roster_index"] for b in P1.buildings if not b.get("dead") and b.get("roster_index") is not None]
    check("F3-A (1): top_up_spares adds only residential spares with roster_index=None and no duplicate roster_index",
          len(added) >= 1
          and all(b["plot_state"] == "spare" and b["roster_index"] is None and b["name"] in tp.ROW_HOUSES
                  for b in added)
          and len(live_ris) == len(set(live_ris)),
          str([(b["name"], b["plot_state"], b["roster_index"]) for b in added[:3]]))

    lab0, kind0, st0, arch0, sid0 = SYN_C[0]
    r0 = tp.charter_roster(sid0, kind0, st0)
    lay0 = tp.generate_town_layout(sid0, kind0, st0, r0, archetype=arch0)
    bad = copy.deepcopy(lay0)
    built_ri = [b for b in bad["buildings"] if b.get("roster_index") is not None]
    if len(built_ri) >= 2:
        built_ri[1]["roster_index"] = built_ri[0]["roster_index"]
        check("NEGATIVE F3-A (1): duplicate roster_index fails validate_layout",
              any("placed twice" in e for e in tp.validate_layout(bad, st0, r0)))
    bad = copy.deepcopy(lay0)
    sp0 = [b for b in bad["buildings"] if b["plot_state"] == "spare"]
    if sp0:
        sp0[0]["roster_index"] = 9999
        check("NEGATIVE F3-A (1): spare plot carrying a roster_index fails validate_layout",
              any("carries roster_index" in e for e in tp.validate_layout(bad)))
    bad = copy.deepcopy(lay0)
    sp0 = [b for b in bad["buildings"] if b["plot_state"] == "spare" and not b.get("work_key")]   # (P4b: a work slot is named for its work)
    if sp0:
        sp0[0]["name"] = "Bakery"
        check("NEGATIVE F3-A (1): non-residential spare plot fails validate_layout",
              any("not a residential house" in e for e in tp.validate_layout(bad)))

    # 2. Founded order in space on walled settlements: intramural plots precede extramural plots.
    walled_checked = False
    for label, kind2, st2, arch2, sid2 in (SYN_C[2], SYN_C[3], SYN_C[4]):
        r2 = tp.charter_roster(sid2, kind2, st2)
        lw = tp.generate_town_layout(sid2, kind2, st2, r2, archetype=arch2)
        enc = Polygon(lw["walls"]["poly"])
        if not enc.is_valid:
            enc = enc.buffer(0)
        in_row = [b["founded"] for b in lw["buildings"]
                  if b["role"] == "row" and enc.contains(Point(b["x"], b["z"]))]
        out_row = [b["founded"] for b in lw["buildings"]
                   if b["role"] == "row" and not enc.contains(Point(b["x"], b["z"]))]
        check("F3-A (2) %s: intramural row plots founded before extramural row plots" % label,
              not (in_row and out_row and max(in_row) > min(out_row)))
        if not walled_checked:
            in_b = [b for b in lw["buildings"]
                    if b["plot_state"] == "built" and b["role"] == "row" and enc.contains(Point(b["x"], b["z"]))]
            out_b = [b for b in lw["buildings"]
                     if b["plot_state"] == "built" and b["role"] == "row" and not enc.contains(Point(b["x"], b["z"]))]
            if in_b and out_b:
                bad = copy.deepcopy(lw)
                bi_in = next(b for b in bad["buildings"]
                             if b["plot_state"] == "built" and b["role"] == "row" and enc.contains(Point(b["x"], b["z"])))
                bi_out = next(b for b in bad["buildings"]
                              if b["plot_state"] == "built" and b["role"] == "row" and not enc.contains(Point(b["x"], b["z"])))
                bi_in["founded"], bi_out["founded"] = 50000, -1
                check("NEGATIVE F3-A (2): intramural built plot founded after extramural built plot fails validate_layout",
                      any("intramural" in e and "founded" in e for e in tp.validate_layout(bad)))
                walled_checked = True

    # 3. Spare and built row plots off unbuildable ground (_hits_unbuild).
    P3 = tp._plan_pass(sid0, kind0, st0, r0, None, False, arch0, 0)
    live_rows = [b for b in P3.buildings if not b.get("dead") and b.get("role") == "row"]
    check("F3-A (3): steep hillside has unbuildable ground and zero built/spare row footprints touch it",
          bool(P3.unbuild.any()) and not any(P3._hits_unbuild(tp.footprint(b)) for b in live_rows))
    if live_rows:
        b_test = live_rows[0]
        fp_test = tp.footprint(b_test)
        i_t = min(max(int(b_test["z"] / P3.c + 0.5), 0), P3.n - 1)
        j_t = min(max(int(b_test["x"] / P3.c + 0.5), 0), P3.n - 1)
        P3.unbuild[i_t, j_t] = True
        check("NEGATIVE F3-A (3): marking a cell under a row footprint unbuildable trips _hits_unbuild",
              P3._hits_unbuild(fp_test))

    # 4. Landmarks never on a cliff and never below their catalog minimum (Market 30x30, Cathedral 35x65).
    lab1, kind1, st1, arch1, sid1 = SYN_C[1]
    lc = tp.generate_town_layout(sid1, kind1, st1, tp.charter_roster(sid1, kind1, st1), archetype=arch1)
    lab2, kind2, st2, arch2, sid2 = SYN_C[2]
    lcity = tp.generate_town_layout(sid2, kind2, st2, tp.charter_roster(sid2, kind2, st2), archetype=arch2)
    mks = [b for b in lc["buildings"] + lcity["buildings"] if b["name"] == "Market"]
    caths = [b for b in lcity["buildings"] if b["name"] == "Cathedral"]
    check("F3-A (4): Market (>= 30x30) and Cathedral (>= 35x65) meet catalog minimums",
          bool(mks) and bool(caths)
          and all(sorted((b["w"], b["l"])) >= sorted(tp.LANDMARK_MIN_DIMS["Market"]) for b in mks)
          and all(sorted((b["w"], b["l"])) >= sorted(tp.LANDMARK_MIN_DIMS["Cathedral"]) for b in caths))
    bad = copy.deepcopy(lc)
    mk_b = next(b for b in bad["buildings"] if b["name"] == "Market")
    mk_b["w"], mk_b["l"] = 24.0, 24.0
    check("NEGATIVE F3-A (4): a Market shrunk below 30x30 fails validate_layout",
          any("catalog minimum" in e for e in tp.validate_layout(bad)))
    bad = copy.deepcopy(lcity)
    ca_b = next(b for b in bad["buildings"] if b["name"] == "Cathedral")
    ca_b["w"], ca_b["l"] = 30.0, 50.0
    check("NEGATIVE F3-A (4): a Cathedral shrunk below 35x65 fails validate_layout",
          any("catalog minimum" in e for e in tp.validate_layout(bad)))

    P4 = None
    for _lb4, kd4, st4_, ar4, sd4 in (SYN_C[4], SYN_C[2]):
        cand_p = tp._Plan(sd4, kd4, st4_, tp.charter_roster(sd4, kd4, st4_), None)
        cand_p.force_arch = ar4
        cand_p.site()
        cand_p.coast_facts()
        cand_p.river_facts()
        cand_p.choose_archetype()
        cand_p.build_water()
        cand_p.entry_points()
        cand_p.choose_nucleus()
        cand_p.build_terrain()
        cand_p.settle_nucleus()
        cand_p.skeleton()
        cand_p.network(cand_p.lines)
        cand_p.net_dist()
        cand_p.obstacles()
        cand_p.frontage()
        if getattr(cand_p, "precinct", None) is not None:
            P4 = cand_p
            break
    check("F3-A (4): found a city fixture with a cathedral close for scarp-fallback check", P4 is not None)
    if P4 is not None:
        P4.scarp[:, :] = True
        P4.scarp_poly = P4.mapbox
        placed_scarp = P4._place_in_precinct(
            {"i": 0, "name": "Cathedral", "sub": "Cathedral", "cat": "Faith"}, P4._r("specials")
        )
        check("NEGATIVE F3-A (4): _place_in_precinct refuses to place Cathedral on a scarp and reports unplaced",
              (not placed_scarp) and not P4.buildings
              and any(u.get("subcategory") == "Cathedral" for u in P4.unplaced))

    # 5. Probe blind spots: steep Village checked, and unrouted 'street' / Village 'track' across scarp caught.
    st_v = setting(map_radius=4.8, roads=[road(20), road(200), road(110)], on_hills=True,
                   relief={"elevation": 12.0, "relief8": 4.5, "slope": 0.35, "aspect_deg": 90.0, "hilltop": True},
                   open=False)
    lv = tp.generate_town_layout("loc_probe_f3a_vill", "Village", st_v, None)
    check("F3-A (5): steep hilltop village passes validate_layout and widened lane_scarp_faults",
          not tp.validate_layout(lv, st_v) and not lane_scarp_faults(lv),
          "; ".join((tp.validate_layout(lv, st_v) + lane_scarp_faults(lv))[:3]))
    sc_patches = [p for p in lc["ground"]["patches"] if p["kind"] == "scarp"]
    if sc_patches:
        c_pt = Polygon(sc_patches[0]["poly"]).representative_point()
        chords = [
            {"x1": round(c_pt.x - 60.0, 2), "z1": round(c_pt.y, 2),
             "x2": round(c_pt.x + 60.0, 2), "z2": round(c_pt.y, 2), "type": "street", "width": 7.2},
            {"x1": round(c_pt.x, 2), "z1": round(c_pt.y - 60.0, 2),
             "x2": round(c_pt.x, 2), "z2": round(c_pt.y + 60.0, 2), "type": "street", "width": 7.2},
        ]
        bad_st = copy.deepcopy(lc)
        bad_st["roads"] = list(bad_st["roads"]) + chords
        check("NEGATIVE F3-A (5): an unrouted skeleton 'street' across a scarp fails lane_scarp_faults",
              any("street crosses the scarp" in e for e in lane_scarp_faults(bad_st)))
        bad_v = copy.deepcopy(lv)
        bad_v["ground"] = copy.deepcopy(lc["ground"])
        bad_v["roads"] = list(bad_v["roads"]) + [dict(ch, type="track", width=4.0) for ch in chords]
        check("NEGATIVE F3-A (5): a Village unrouted 'track' across a scarp fails lane_scarp_faults",
              any("track crosses the scarp" in e for e in lane_scarp_faults(bad_v)))


def hall_market_faults(lay):
    """F3-B2: in every walled Town or City, the built hall (Town Hall / City Hall) stands inside
    walls.poly and within tp.HALL_MARKET_MAX_DIST (120 m) of the market place."""
    if lay.get("kind") not in ("Town", "City") or not built_walls(lay):
        return []
    from shapely.geometry import Point, Polygon
    from shapely.ops import unary_union
    wpoly = built_walls(lay).get("poly") or []
    if len(wpoly) < 3:
        return ["walls carry no enclosure polygon"]
    enc = Polygon(wpoly)
    if not enc.is_valid:
        enc = enc.buffer(0)
    enc_buf = enc.buffer(2.0)
    mks = [Polygon(g["poly"]) for g in (lay.get("greens") or [])
           if g.get("kind") == "market" and len(g.get("poly") or []) >= 3]
    mk = unary_union([m if m.is_valid else m.buffer(0) for m in mks]) if mks else None
    halls = [(i, b) for i, b in enumerate(lay.get("buildings") or [])
             if b.get("plot_state") == "built" and b.get("name") in tp.HALL_SUBS]
    if not halls:
        # a charter may hold no Town/City Hall at all (3 of 10 bench cities have only a
        # Guildhall): that is the charter, not the layout; nothing to place, nothing to check
        return []
    faults = []
    for i, b in halls:
        fp = tp.footprint(b)
        if not (enc.contains(Point(b["x"], b["z"])) and enc_buf.contains(fp)):
            faults.append("building %d (%s) stands outside walls.poly at (%.1f, %.1f)"
                          % (i, b["name"], b["x"], b["z"]))
        if mk is None:
            faults.append("building %d (%s) has no market place" % (i, b["name"]))
        else:
            d_mk = fp.distance(mk)
            if d_mk > tp.HALL_MARKET_MAX_DIST:
                faults.append("building %d (%s) stands %.1f m from market (limit %.1f m)"
                              % (i, b["name"], d_mk, tp.HALL_MARKET_MAX_DIST))
    return faults


def gorge_quay_faults(lay, hf):
    """F3-B2: on a gorge loop fixture, every built quay-role building (excluding Lighthouse /
    Salt Pan) has bank height <= tp.QUAY_MAX_BANK_H above the local river level, or the layout
    carries feature {'kind': 'quay_stair'} with quay buildings seated at the foot landing."""
    import numpy as np
    from shapely.geometry import LineString, Point
    rv = (lay.get("water") or {}).get("river")
    if not rv or not rv.get("line") or not rv.get("levels"):
        return ["gorge fixture lacks river levels"]
    pts = np.asarray(rv["line"], dtype=float)
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
    levs = np.asarray(rv["levels"], dtype=float)
    rl = LineString(pts)
    has_stair = any(f.get("kind") == "quay_stair" for f in (lay.get("features") or []))
    quays = [(i, b) for i, b in enumerate(lay.get("buildings") or [])
             if b.get("plot_state") == "built" and b.get("role") == "quay"
             and b.get("name") not in ("Lighthouse", "Salt Pan")]
    if not quays:
        return ["no built quay-role buildings on gorge fixture"]
    faults = []
    for i, b in quays:
        lv = float(np.interp(rl.project(Point(b["x"], b["z"])), cum, levs))
        iz = min(max(int(round(b["z"])), 0), hf.shape[0] - 1)
        ix = min(max(int(round(b["x"])), 0), hf.shape[1] - 1)
        bh = float(hf[iz, ix]) * tp.HEIGHT_SCALE - lv
        lim = tp.QUAY_MAX_BANK_H + (0.5 if has_stair else 0.0)
        if bh > lim:
            faults.append("building %d (%s) bank height %.2f m > %.1f m (quay_stair=%s)"
                          % (i, b["name"], bh, tp.QUAY_MAX_BANK_H, has_stair))
    return faults


def approach_straight_faults(lay, max_len=220.0, min_dev=1.0):
    """F3-B3: outside the walled enclosure, no approach road ('kings_road' / 'arterial') has a
    straight stretch longer than max_len (220 m) whose polyline deviates from its chord by less
    than min_dev (1.0 m), except in a planted_grid layout or on a hemmed causeway corridor
    (tp.is_hemmed_causeway) between obstacles on both sides."""
    if lay.get("archetype") == "planted_grid" or not built_walls(lay):
        return []
    import numpy as np
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import nearest_points, polygonize, substring, unary_union
    S = float(lay.get("size") or 0.0)
    walls_rec = built_walls(lay) or {}
    wpoly = walls_rec.get("poly") or []
    if len(wpoly) < 3:
        return []
    enc_core = Polygon(wpoly)
    if not enc_core.is_valid:
        enc_core = enc_core.buffer(0)
    water = tp.layout_water(lay)
    scs = []
    for p in (lay.get("ground") or {}).get("patches") or []:
        if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3:
            gp = Polygon(p["poly"])
            scs.append(gp if gp.is_valid else gp.buffer(0))
    scarp = unary_union(scs) if scs else None
    curtain_raw = walls_rec.get("line") or walls_rec.get("lines") or []
    curtains = []
    for cl in curtain_raw:
        if len(cl or []) >= 2:
            ln_c = LineString(cl)
            if ln_c.length > 1e-3:
                curtains.append(ln_c)

    # Reconstruct the full walled enclosure when a river city walls both banks: walls.poly exports
    # the single core ring (_wall_core), while walls.line holds the trans-pontine stone curtains.
    enc = enc_core
    if water is not None and curtains and S > 20.0:
        curtain_u = unary_union(curtains)
        water_bnd = tp._lines_of(water.boundary.intersection(box(0.0, 0.0, S, S)))
        connectors = []
        for cl in curtains:
            if cl.is_ring:
                continue
            for ep in (cl.coords[0], cl.coords[-1]):
                pe = Point(float(ep[0]), float(ep[1]))
                dw = water.distance(pe)
                if 0.0 < dw <= 6.0:
                    qw = nearest_points(pe, water.boundary)[1]
                    dx_c, dz_c = qw.x - pe.x, qw.y - pe.y
                    lc = math.hypot(dx_c, dz_c)
                    if lc > 1e-6:
                        connectors.append(
                            LineString([(pe.x, pe.y), (qw.x + 0.05 * dx_c / lc, qw.y + 0.05 * dz_c / lc)])
                        )
        defended_open = (water.buffer(4.0) if scarp is None
                         else unary_union([water.buffer(4.0), scarp.buffer(tp.CREST_OPEN_BAND + 4.0)]))
        core_ctr = enc_core.centroid
        extra_quarters = []
        for p in polygonize(unary_union(curtains + water_bnd + connectors)):
            minx, minz, maxx, maxz = p.bounds
            if minx <= 5.0 or minz <= 5.0 or maxx >= S - 5.0 or maxz >= S - 5.0:
                continue
            if p.intersection(enc_core).area > 0.5 * p.area:
                continue
            if p.difference(water).area <= 0.6 * p.area:
                continue
            if not (0.08 * enc_core.area <= p.area <= 1.6 * enc_core.area) or enc_core.distance(p) > 100.0:
                continue
            c_on_p = p.exterior.intersection(curtain_u.buffer(1.5))
            walled_len = float(c_on_p.length)
            land_perim = float(p.exterior.difference(defended_open).length)
            if walled_len < 35.0 or (land_perim > 1e-6 and walled_len < 0.75 * land_perim):
                continue
            if p.representative_point().distance(core_ctr) >= c_on_p.centroid.distance(core_ctr):
                continue
            extra_quarters.append(p)
        if extra_quarters:
            enc = unary_union([enc_core] + extra_quarters)

    enc_clip = enc.buffer(0.5)
    keepout_parts = [enc.buffer(2.0)] + [cl.buffer(4.5) for cl in curtains]
    wall_keepout = unary_union(keepout_parts) if keepout_parts else None

    seg_pts = []
    non_primary_lines = []
    adj = {}
    for s in (lay.get("roads") or []):
        styp = s.get("type")
        if styp == "ferry":
            continue
        p0 = (float(s["x1"]), float(s["z1"]))
        p1 = (float(s["x2"]), float(s["z2"]))
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) <= 1e-6:
            continue
        if styp not in ("kings_road", "arterial"):
            non_primary_lines.append(LineString([p0, p1]))
            continue
        idx = len(seg_pts)
        seg_pts.append((p0, p1))
        k0 = (round(p0[0], 2), round(p0[1], 2))
        k1 = (round(p1[0], 2), round(p1[1], 2))
        adj.setdefault(k0, []).append((idx, 0))
        adj.setdefault(k1, []).append((idx, 1))
    if not seg_pts:
        return []

    def _dir_vec(seg_i, end_e, arriving):
        a, b = seg_pts[seg_i]
        # end_e == 0: vertex is `a`, other end is `b`; end_e == 1: vertex is `b`, other end is `a`
        v_near, v_far = (a, b) if end_e == 0 else (b, a)
        dx, dz = (v_near[0] - v_far[0], v_near[1] - v_far[1]) if arriving else (v_far[0] - v_near[0], v_far[1] - v_near[1])
        d = max(1e-9, math.hypot(dx, dz))
        return dx / d, dz / d

    partner = {}
    for vk in sorted(adj.keys()):
        inc = adj[vk]
        if len(inc) == 2 and inc[0][0] != inc[1][0]:
            partner[inc[0]] = inc[1]
            partner[inc[1]] = inc[0]
        elif len(inc) >= 3:
            cands = []
            for ia in range(len(inc)):
                i1, e1 = inc[ia]
                vin = _dir_vec(i1, e1, True)
                for ib in range(ia + 1, len(inc)):
                    i2, e2 = inc[ib]
                    if i1 == i2:
                        continue
                    vout = _dir_vec(i2, e2, False)
                    dot = max(-1.0, min(1.0, vin[0] * vout[0] + vin[1] * vout[1]))
                    turn = math.degrees(math.acos(dot))
                    if turn <= 15.0:
                        cands.append((turn, (i1, e1), (i2, e2)))
            cands.sort()
            used_ends = set()
            for _t, end_a, end_b in cands:
                if end_a in used_ends or end_b in used_ends:
                    continue
                used_ends.add(end_a)
                used_ends.add(end_b)
                partner[end_a] = end_b
                partner[end_b] = end_a

    visited = [False] * len(seg_pts)
    chains = []

    def _walk_chain(start_i, start_e):
        pts = []
        cur_i, in_e = start_i, start_e
        while not visited[cur_i]:
            visited[cur_i] = True
            a, b = seg_pts[cur_i]
            p_in, p_out = (a, b) if in_e == 0 else (b, a)
            if not pts:
                pts.append(p_in)
            pts.append(p_out)
            nxt = partner.get((cur_i, 1 - in_e))
            if nxt is None:
                break
            if visited[nxt[0]]:
                if nxt == (start_i, start_e) and pts[-1] != pts[0]:
                    pts.append(pts[0])
                break
            cur_i, in_e = nxt
        if len(pts) >= 2:
            chains.append(LineString(pts))

    for i in range(len(seg_pts)):
        if visited[i]:
            continue
        if (i, 0) not in partner:
            _walk_chain(i, 0)
        elif (i, 1) not in partner:
            _walk_chain(i, 1)
    for i in range(len(seg_pts)):
        if not visited[i]:
            _walk_chain(i, 0)

    def _chord_dev(sub_ln):
        sc = np.asarray(sub_ln.coords, dtype=float)
        if len(sc) < 2:
            return 0.0
        u = sc[-1] - sc[0]
        cl = float(math.hypot(u[0], u[1]))
        if cl < 1e-6:
            return float(np.max(np.hypot(*(sc - sc[0]).T)))
        rel = sc - sc[0]
        proj = np.clip((rel @ u) / cl, 0.0, cl)
        closest = (u / cl)[None, :] * proj[:, None]
        return float(np.max(np.hypot(*(rel - closest).T)))

    faults = []
    for ch_idx, ch_ln in enumerate(chains):
        other_lines = [chains[j] for j in range(len(chains)) if j != ch_idx] + non_primary_lines
        other_roads = unary_union(other_lines) if other_lines else None
        for part in tp._lines_of(ch_ln.difference(enc_clip)):
            L = float(part.length)
            if L <= max_len:
                continue
            win = min(L, max_len + 0.5)
            s_end = max(0.0, L - win)
            spans = [(0.0, L)] + [(float(s0), float(s0 + win)) for s0 in np.arange(0.0, s_end, 5.0)]
            spans.append((s_end, s_end + win))
            for a_s, b_s in spans:
                if b_s - a_s <= max_len:
                    continue
                sub = substring(part, a_s, b_s)
                dev = _chord_dev(sub)
                if dev < min_dev:
                    if tp.is_hemmed_causeway(sub, S, water=water, wall_keepout=wall_keepout,
                                             other_roads=other_roads, scarp=scarp):
                        continue
                    mid = sub.interpolate(0.5, normalized=True)
                    faults.append(
                        "approach stretch of %.1f m at (%.0f, %.0f) has max chord deviation %.2f m < %.1f m"
                        % (b_s - a_s, mid.x, mid.y, dev, min_dev)
                    )
                    break
    return faults


def road_loop_faults(lay, min_len=tp.ROAD_LOOP_MIN_LEN):
    """F3-B3: no road polyline or segment cycle contains a closed loop shorter than min_len (25 m)."""
    import heapq
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union
    walk_segs = [s for s in (lay.get("roads") or []) if s.get("type") != "ferry"]
    if not walk_segs:
        return []
    faults = []
    key = lambda x, z: (round(float(x), 2), round(float(z), 2))  # noqa: E731
    edges = []
    adj = {}
    walk_lines = []
    for s in walk_segs:
        x1, z1, x2, z2 = float(s["x1"]), float(s["z1"]), float(s["x2"]), float(s["z2"])
        seg_l = math.hypot(x2 - x1, z2 - z1)
        if seg_l <= 1e-4:
            continue
        walk_lines.append(LineString([(x1, z1), (x2, z2)]))
        u, v = key(x1, z1), key(x2, z2)
        if u == v and seg_l < min_len:
            faults.append("closed road self-loop of %.1f m (< %.0f m) at (%.1f, %.1f)" % (seg_l, min_len, x1, z1))
            continue
        if seg_l < min_len:
            ei = len(edges)
            edges.append((u, v, seg_l, x1, z1))
            adj.setdefault(u, []).append((v, seg_l, ei))
            adj.setdefault(v, []).append((u, seg_l, ei))

    for ei, (u0, v0, elen, x1, z1) in enumerate(edges):
        budget = min_len - elen
        if budget <= 1e-6:
            continue
        dist = {u0: 0.0}
        pq = [(0.0, u0)]
        while pq:
            cd, u = heapq.heappop(pq)
            if cd > dist.get(u, 1e30) + 1e-9:
                continue
            if u == v0:
                faults.append("closed road loop of %.1f m (< %.0f m) at (%.1f, %.1f)"
                              % (elen + cd, min_len, x1, z1))
                break
            for v, wlen, ek in adj.get(u, ()):
                if ek == ei:
                    continue
                nd = cd + wlen
                if nd < budget - 1e-6 and nd + 1e-9 < dist.get(v, 1e30):
                    dist[v] = nd
                    heapq.heappush(pq, (nd, v))

    if not faults and walk_lines:
        for poly in polygonize(unary_union(walk_lines)):
            perim = float(poly.exterior.length)
            if perim < min_len - 1e-6:
                rp = poly.representative_point()
                faults.append("closed road polygon loop of %.1f m (< %.0f m) at (%.1f, %.1f)"
                              % (perim, min_len, rp.x, rp.y))
    return faults


def round_f3b3_fixes():
    """F3-B3: approach wander on flat walled-city / cathedral-city fixtures (planted_grid exempted),
    no closed road loops shorter than 25 m (including steep rim risers), determinism, and negatives."""
    import copy
    times = []
    # 1. Flat cathedral-city fixtures (including two close north approaches + 5-road open city)
    st_cath = setting(
        map_radius=10.0,
        roads=[road(352, "kings"), road(10), road(175, "kings"), road(265)],
        kings_road="through",
    )
    lay_cath, _hf_c, ms_c = run_one(
        "F3-B3 flat cathedral city", "City", st_cath, "loc_probe_f3b3_cath", arch="cathedral_city"
    )
    times.append(("City", ms_c))
    check("F3-B3 flat cathedral city: landform is flat and archetype is cathedral_city",
          lay_cath.get("landform") == "flat" and lay_cath.get("archetype") == "cathedral_city",
          "%s %s" % (lay_cath.get("landform"), lay_cath.get("archetype")))

    st_cath2 = setting(
        map_radius=10.2,
        roads=[road(0, "kings"), road(180, "kings"), road(90), road(270), road(315)],
        kings_road="through",
    )
    lay_cath2, _hf_c2, ms_c2 = run_one(
        "F3-B3 flat walled cathedral city (5 roads)", "City", st_cath2, "loc_probe_f3b3_cath2"
    )
    times.append(("City", ms_c2))
    check("F3-B3 flat walled cathedral city (5 roads): natural archetype is cathedral_city",
          lay_cath2.get("archetype") == "cathedral_city", str(lay_cath2.get("archetype")))

    # 2. Steep rim-riser hill town (entries on steep slope right at the map edge: no edge knot)
    st_riser = setting(
        map_radius=6.2,
        roads=[road(40, "kings"), road(220, "kings"), road(315)],
        kings_road="through",
        on_hills=True,
        relief={"elevation": 11.0, "relief8": 4.2, "slope": 0.42, "aspect_deg": 220.0, "hilltop": False},
        open=False,
    )
    lay_riser, _hf_r, ms_r = run_one("F3-B3 steep riser hill town", "Town", st_riser, "loc_probe_f3b3_riser")
    times.append(("Town", ms_r))

    # 3. NEGATIVE & EXEMPTION: a 260 m ruler-straight extramural kings_road fails cathedral_city
    #    (even with water on ONE side only), and passes only when archetype is planted_grid or
    #    the stretch is a genuine hemmed causeway between waters on BOTH sides.
    straight_seg = {"x1": 40.0, "z1": 20.0, "x2": 300.0, "z2": 20.0, "type": "kings_road", "width": 8.8}
    bad_straight = copy.deepcopy(lay_cath)
    bad_straight["roads"] = list(bad_straight["roads"]) + [straight_seg]
    check("NEGATIVE F3-B3: a 260 m straight approach road outside walls fails approach_straight_faults",
          bool(approach_straight_faults(bad_straight)))
    one_side_water = copy.deepcopy(bad_straight)
    one_side_water["water"] = dict(one_side_water["water"], streams=list(one_side_water["water"].get("streams") or []) + [
        {"line": [[30.0, 11.5], [310.0, 11.5]], "width": 6.0},
    ])
    check("NEGATIVE F3-B3: water on ONE side only still fails a straight approach (must bend to clear side)",
          bool(approach_straight_faults(one_side_water)))
    both_sides_causeway = copy.deepcopy(bad_straight)
    both_sides_causeway["water"] = dict(both_sides_causeway["water"], streams=list(both_sides_causeway["water"].get("streams") or []) + [
        {"line": [[30.0, 11.5], [310.0, 11.5]], "width": 6.0},
        {"line": [[30.0, 28.5], [310.0, 28.5]], "width": 6.0},
    ])
    check("F3-B3 causeway exemption: straight causeway hemmed between waters on both sides is exempted",
          not approach_straight_faults(both_sides_causeway))
    exempt_grid = dict(bad_straight, archetype="planted_grid")
    check("F3-B3 planted_grid exemption: planted_grid allows straight extramural approaches",
          not approach_straight_faults(exempt_grid))

    # 4. NEGATIVE: a 16 m closed loop knot near the map edge fails road_loop_faults.
    bad_knot = copy.deepcopy(lay_riser)
    bad_knot["roads"] = list(bad_knot["roads"]) + [
        {"x1": 4.0, "z1": 4.0, "x2": 8.0, "z2": 4.0, "type": "kings_road", "width": 8.8},
        {"x1": 8.0, "z1": 4.0, "x2": 8.0, "z2": 8.0, "type": "kings_road", "width": 8.8},
        {"x1": 8.0, "z1": 8.0, "x2": 4.0, "z2": 8.0, "type": "kings_road", "width": 8.8},
        {"x1": 4.0, "z1": 8.0, "x2": 4.0, "z2": 4.0, "type": "kings_road", "width": 8.8},
    ]
    check("NEGATIVE F3-B3: a 16 m closed road loop near the map edge fails road_loop_faults",
          bool(road_loop_faults(bad_knot)))
    return times


# ---- F3-C: hill roads switch back (the user, 11-14/11-15 and his photo: long legs across the
# slope joined by tight hairpins, never straight down the fall line, never a sawtooth) -------------
HAIRPIN_PROBE_R = 5.0     # m: a hairpin (a turn of HAIRPIN_PROBE_DEG or more) tighter than this is a kink
HAIRPIN_PROBE_DEG = 150.0
SAWTOOTH_GAP = 30.0       # m: three alternating corners each within this of the next are a sawtooth
CORNER_DEG = 40.0         # deg: a corner is a same-signed turn of at least this


def _road_chains(lay, types):
    """The roads of `types` as polylines, joined through vertices shared by exactly two pieces of
    the same type (the layout writes them split at shared vertices)."""
    key = lambda x, z: (round(x, 2), round(z, 2))  # noqa: E731
    segs = [s for s in lay["roads"] if s["type"] in types]
    adj = {}
    for k, s in enumerate(segs):
        a, b = key(s["x1"], s["z1"]), key(s["x2"], s["z2"])
        if a != b:
            adj.setdefault(a, []).append((b, k))
            adj.setdefault(b, []).append((a, k))
    deg = {v: len(nb) for v, nb in adj.items()}
    used, chains = set(), []
    for v0 in sorted(adj, key=lambda v: (deg[v] == 2, v)):
        for v1, k in adj[v0]:
            if k in used:
                continue
            used.add(k)
            pts, typ, cur = [v0, v1], segs[k]["type"], v1
            while deg.get(cur) == 2:
                nxt = [(w, kk) for w, kk in adj[cur] if kk not in used]
                if not nxt or segs[nxt[0][1]]["type"] != typ:
                    break
                used.add(nxt[0][1])
                cur = nxt[0][0]
                pts.append(cur)
            chains.append((typ, pts))
    return chains


def hill_road_faults(lay, hf, run_max=None):
    """F3-C: on the routed roads (every road type in a village; the king's road and the arterials
    in a town or city - their inner streets are laid by other passes), a stretch climbing steeper
    than ROAD_CART_GRADE + 0.02 for longer than ROAD_STEEP_RUN_MAX (heights from the heightfield
    smoothed 3 m; away from the water's cut banks and the entry ramps at the rim), a hairpin tighter
    than HAIRPIN_PROBE_R, and a sawtooth (three alternating corners each within SAWTOOTH_GAP)."""
    import numpy as np
    import shapely
    from scipy import ndimage
    run_max = tp.ROAD_STEEP_RUN_MAX if run_max is None else run_max
    types = (("kings_road", "arterial", "street", "track") if lay["kind"] == "Village"
             else ("kings_road", "arterial"))
    S = lay["size"]
    H = ndimage.gaussian_filter(np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE, 3.0)
    water = tp.layout_water(lay)
    near_w = water.buffer(20.0) if water is not None else None
    out = []
    for typ, p in _road_chains(lay, types):
        p = np.array(p, dtype=float)
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
        L = float(cum[-1])
        if L < 8.0:
            continue
        m = max(2, int(L / 2.0))
        sv = np.linspace(0.0, L, m + 1)
        q = np.column_stack([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])])
        ds = L / m
        hq = ndimage.map_coordinates(H, [q[:, 1], q[:, 0]], order=1, mode="nearest")
        g = np.abs(np.diff(hq)) / ds
        mid = 0.5 * (q[:-1] + q[1:])
        edge_d = np.minimum(np.minimum(mid[:, 0], S - mid[:, 0]), np.minimum(mid[:, 1], S - mid[:, 1]))
        ok = edge_d > tp.ENTRY_STEEP_TRACK_LEN
        if near_w is not None:
            ok &= ~shapely.contains_xy(near_w, mid[:, 0], mid[:, 1])
        steep = (g > tp.ROAD_CART_GRADE + 0.02) & ok
        run = tp._longest_run(steep) * ds
        if run > run_max:
            k = int(np.argmax(steep))
            out.append("%s climbs over %.0f%% for %.0f m near (%.0f, %.0f)"
                       % (typ, 100 * (tp.ROAD_CART_GRADE + 0.02), run, q[k, 0], q[k, 1]))
        d = np.diff(q, axis=0)
        hd = np.degrees(np.arctan2(d[:, 1], d[:, 0]))
        tr = (np.diff(hd) + 180.0) % 360.0 - 180.0
        corners = []
        k, n = 0, len(tr)
        while k < n:
            if abs(tr[k]) < 2.0:
                k += 1
                continue
            sg, k0, tot = np.sign(tr[k]), k, 0.0
            while k < n and np.sign(tr[k]) == sg and abs(tr[k]) >= 0.5:
                tot += tr[k]
                k += 1
            if abs(tot) >= CORNER_DEG:
                corners.append((k0 * ds, k * ds, tot, q[k0]))
        for a0, a1, tot, at in corners:
            if abs(tot) >= HAIRPIN_PROBE_DEG:
                rad = max(a1 - a0, ds) / math.radians(abs(tot))
                if rad < HAIRPIN_PROBE_R:
                    out.append("%s hairpin of %.0f deg, radius %.1f m, at (%.0f, %.0f)"
                               % (typ, tot, rad, at[0], at[1]))
        for i in range(len(corners) - 2):
            c1, c2, c3 = corners[i:i + 3]
            if (np.sign(c1[2]) != np.sign(c2[2]) and np.sign(c2[2]) != np.sign(c3[2])
                    and c2[0] - c1[1] < SAWTOOTH_GAP and c3[0] - c2[1] < SAWTOOTH_GAP):
                out.append("%s sawtooth: corners %.0f/%.0f/%.0f deg within %.0f m at (%.0f, %.0f)"
                           % (typ, c1[2], c2[2], c3[2], c3[1] - c1[0], c1[3][0], c1[3][1]))
                break
    return out


HAIRPIN_ROUND_R = 7.5      # m: (F3-C2) a hairpin's centre line turns on at least this radius
CORNER_WIN = 5.0           # m: (F3-C2) no stretch of a hill road this long ...
CORNER_ROUND_R = 6.0       # ... turns faster than an arc of this radius (a corner, not a bend) ...
SERP_ZONE_PAD = 40.0       # ... m: from this far before a climb's first hairpin to this far after its last
LEG_FAN_MAX_DEG = 50.0     # deg: (F3-C2) two successive legs of a stack lie within this of parallel ...
LEG_FAN_SPAN = 50.0        # ... m: measured over this much of each leg either side of their hairpin
CLIMB_GIVEBACK_MAX = 1.5   # m: (F3-C2) a climb never gives back more height than this between hairpins
CONTOUR_LEAN_DEG = 60.0    # deg: (F3-C2) a road on hill ground crosses the contour at no more than this ...
CONTOUR_LEAN_RUN = 250.0   # ... m: over a stretch longer than this (where the land falls over CONTOUR_LEAN_G)
CONTOUR_LEAN_G = 0.05
CONTOUR_LEAN_CLIMB = 0.03  # (where the road itself climbs at least this over 40 m)
GENTLE_BOW_MIN = 8.0       # m: (F3-C2) Great Ludbourne's NE king's road bends at least this off a straight line
HILL_STEADY_MAX = 1.35     # (F3-C2) a road on hill ground (120 m+ outside the core) follows the land: its
                           # steepest 40 m is at most this times its mean grade (a ruler line over a
                           # steep band is not; Great Ludbourne's NE king's road was 1.5)


def hill_road_shape(lay, hf):
    """F3-C2: the routed hill roads (as hill_road_faults picks them) cut into hairpins (a same-signed
    turn of 150+ deg within 70 m) and the legs between: [{typ, hairpins: [(s0, s1, deg, radius,
    mean_grade, at)], legs: [(s0, s1, axis_deg)], fans: [deg], giveback_m, corners: [(deg, radius,
    at)], lean: (longest_m, at)}]. Heights from the heightfield smoothed 3 m."""
    import numpy as np
    from scipy import ndimage
    types = (("kings_road", "arterial", "street", "track") if lay["kind"] == "Village"
             else ("kings_road", "arterial"))
    S = lay["size"]
    Hs = ndimage.gaussian_filter(np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE, 3.0)
    Hm = ndimage.gaussian_filter(np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE, 12.0)
    gzm, gxm = np.gradient(Hm)
    water = tp.layout_water(lay)
    near_w = water.buffer(20.0) if water is not None else None
    import shapely
    from shapely.geometry import Polygon as _Poly
    core_poly = None
    wl = built_walls(lay) or {}
    if wl.get("poly") and len(wl["poly"]) >= 3:
        core_poly = _Poly(wl["poly"]).buffer(30.0)
    # (the ring street round a green or a market turns as it must: not a hill road's hairpin)
    rings = [_Poly(g["poly"]).buffer(15.0) for g in (lay.get("greens") or []) if len(g.get("poly") or []) >= 3]
    from shapely.ops import unary_union as _uu
    ring_zone = _uu(rings) if rings else None
    # (the built-up streets, lined with plots, are the town's own: the lean is judged on open road)
    pl = [_Poly(p_["poly"]) for p_ in (lay.get("plots") or []) if len(p_.get("poly") or []) >= 3]
    built = _uu([g.buffer(15.0) for g in pl if g.is_valid]) if pl else None
    out = []
    for typ, p in _road_chains(lay, types):
        p = np.array(p, dtype=float)
        cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
        L = float(cum[-1])
        if L < 20.0:
            continue
        ds = 1.0
        m = max(2, int(L / ds))
        ds = L / m
        sv = np.linspace(0.0, L, m + 1)
        q = np.column_stack([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])])
        hq = ndimage.map_coordinates(Hs, [q[:, 1], q[:, 0]], order=1, mode="nearest")
        d = np.diff(q, axis=0)
        hd = np.degrees(np.arctan2(d[:, 1], d[:, 0]))
        tr = (np.diff(hd) + 180.0) % 360.0 - 180.0
        # hairpins: a same-signed turn of 150 deg or more within 70 m
        hps = []
        k = 0
        while k < len(tr):
            if abs(tr[k]) < 0.3:
                k += 1
                continue
            sg = np.sign(tr[k])
            tot, k1, best = 0.0, k, None
            while k1 < len(tr) and (k1 - k) * ds <= 70.0:
                if np.sign(tr[k1]) == sg or abs(tr[k1]) < 0.3:
                    tot += tr[k1] if np.sign(tr[k1]) == sg else 0.0
                else:
                    if abs(tr[k1]) > 3.0:
                        break
                if abs(tot) >= 150.0 and best is None:
                    best = k1
                k1 += 1
                if best is not None and (abs(tr[k1 - 1]) < 0.3 or np.sign(tr[k1 - 1]) != sg):
                    break
            if best is not None and ring_zone is not None and shapely.contains_xy(
                    ring_zone, float(q[(k + k1) // 2, 0]), float(q[(k + k1) // 2, 1])):
                k = k1
                continue
            if best is not None:
                a0, a1 = k, k1
                arc = max((a1 - a0) * ds, ds)
                rad = arc / math.radians(abs(tot))
                gm = abs(float(hq[min(a1 + 1, m)] - hq[a0])) / arc
                hps.append((a0 * ds, a1 * ds, float(tot), rad, gm, tuple(q[a0])))
                k = a1
            else:
                k += 1
        legs = []
        bounds = [0.0] + [x for h_ in hps for x in (h_[0], h_[1])] + [L]
        for i in range(0, len(bounds), 2):
            s0, s1 = bounds[i], bounds[i + 1]
            if s1 - s0 < 10.0:
                legs.append((s0, s1, None))
                continue
            a = q[int(s0 / ds)]
            b = q[min(m, int(s1 / ds))]
            legs.append((s0, s1, math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))))
        # the fan at each hairpin: the road's way over LEG_FAN_SPAN before it against the way over
        # LEG_FAN_SPAN after it (within the legs either side), how far from anti-parallel
        fans = []
        for i, h_ in enumerate(hps):
            lo_s = max(legs[i][0], h_[0] - LEG_FAN_SPAN)
            hi_s = min(legs[i + 1][1], h_[1] + LEG_FAN_SPAN)
            if h_[0] - lo_s < 15.0 or hi_s - h_[1] < 15.0:
                continue
            a = q[int(lo_s / ds)] - q[int(h_[0] / ds)]
            b = q[min(m, int(hi_s / ds))] - q[min(m, int(h_[1] / ds))]
            ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(a, b)) / max(
                1e-9, float(np.hypot(*a) * np.hypot(*b)))))))
            fans.append(ang)
        giveback = 0.0
        if hps:
            i0 = int(hps[0][0] / ds)
            i1 = int(hps[-1][1] / ds)
            seg = hq[max(0, i0 - 1):min(m, i1 + 1) + 1]
            sgn = 1.0 if seg[-1] >= seg[0] else -1.0
            run = np.maximum.accumulate(seg * sgn)
            giveback = float(np.max(run - seg * sgn))
        # corners: any CORNER_WIN of road turning faster than a CORNER_ROUND_R arc would
        corners = []
        wn_c = max(1, int(round(CORNER_WIN / ds)))
        if len(tr) >= wn_c:
            tw = np.convolve(tr, np.ones(wn_c), mode="valid")
            lim = math.degrees(wn_c * ds / CORNER_ROUND_R)
            k = 0
            # (on a climb's switchbacks and where it meets the road either side: a town's core streets
            # are laid by other passes, and their corners are another matter)
            z0 = (hps[0][0] - SERP_ZONE_PAD) / ds if hps else len(tw)
            z1 = (hps[-1][1] + SERP_ZONE_PAD) / ds if hps else -1
            while k < len(tw):
                if z0 <= k <= z1 and abs(tw[k]) > lim:
                    k2 = k + int(np.argmax(np.abs(tw[k:k + wn_c])))
                    corners.append((float(tw[k2]), wn_c * ds / math.radians(abs(float(tw[k2]))), tuple(q[k2])))
                    k = k2 + wn_c
                else:
                    k += 1
        # contour lean: the angle between the road and the land's contour, where the land falls
        mid = 0.5 * (q[:-1] + q[1:])
        gx_ = ndimage.map_coordinates(gxm, [mid[:, 1], mid[:, 0]], order=1, mode="nearest")
        gz_ = ndimage.map_coordinates(gzm, [mid[:, 1], mid[:, 0]], order=1, mode="nearest")
        G = np.hypot(gx_, gz_)
        dn = d / np.maximum(np.hypot(*d.T)[:, None], 1e-9)
        sin_cross = np.abs(dn[:, 0] * gx_ + dn[:, 1] * gz_) / np.maximum(G, 1e-9)
        edge_d = np.minimum(np.minimum(mid[:, 0], S - mid[:, 0]), np.minimum(mid[:, 1], S - mid[:, 1]))
        okm = (G > CONTOUR_LEAN_G) & (edge_d > tp.ENTRY_STEEP_TRACK_LEN)
        # (outside the core: its streets are laid by the nucleus, the market and the wall)
        Nc = lay.get("nucleus") or [S / 2.0, S / 2.0]
        okm &= np.hypot(mid[:, 0] - Nc[0], mid[:, 1] - Nc[1]) > tp.LEAN_CORE_R.get(lay["kind"], 110.0)
        if core_poly is not None:
            okm &= ~shapely.contains_xy(core_poly, mid[:, 0], mid[:, 1])
        if built is not None:
            okm &= ~shapely.contains_xy(built, mid[:, 0], mid[:, 1])
        if near_w is not None:
            okm &= ~shapely.contains_xy(near_w, mid[:, 0], mid[:, 1])
        # (a stretch counts as crossing the contours when its 40 m window does)
        wn = max(1, min(len(sin_cross), int(40.0 / ds)))
        cs = np.convolve(sin_cross, np.ones(wn) / wn, mode="same")
        # (and only where it climbs: a road along a crest or a valley floor crosses the smoothed
        # contours without climbing them)
        hmr = ndimage.map_coordinates(Hm, [mid[:, 1], mid[:, 0]], order=1, mode="nearest")
        w20 = max(1, min(len(hmr) - 1, int(round(20.0 / ds))))
        gcl = np.zeros(len(hmr))
        if len(hmr) > 2 * w20:
            gcl[w20:-w20] = np.abs(hmr[2 * w20:] - hmr[:-2 * w20]) / (2 * w20 * ds)
        bad = okm & (cs > math.sin(math.radians(CONTOUR_LEAN_DEG))) & (gcl >= CONTOUR_LEAN_CLIMB)
        lean = tp._longest_run(bad) * ds
        at = tuple(mid[int(np.argmax(bad))]) if bad.any() else None
        # (the hill stretch as a whole: how long, and its mean angle across the contours)
        hill_len = float(np.sum(okm)) * ds
        mean_deg = (math.degrees(math.asin(min(1.0, float(np.mean(sin_cross[okm])))))
                    if okm.any() else 0.0)
        # (a road that follows the land holds its grade: its steepest 40 m against its mean grade
        # over the hill stretch outside the core)
        steady = None
        if hill_len >= 120.0:
            hm_ = ndimage.map_coordinates(Hm, [q[:, 1], q[:, 0]], order=1, mode="nearest")
            w40 = max(1, int(round(40.0 / ds)))
            g40 = np.abs(hm_[w40:] - hm_[:-w40]) / (w40 * ds)
            okw = okm[:len(g40)] & okm[w40 - 1:w40 - 1 + len(g40)] if len(g40) else okm[:0]
            gm = np.abs(np.diff(hm_)) / ds
            if okw.any() and float(np.mean(gm[okm])) > 1e-3:
                steady = round(float(np.max(g40[okw])) / float(np.mean(gm[okm])), 2)
        out.append({"typ": typ, "L": L, "hairpins": hps, "legs": legs, "fans": fans, "giveback": giveback,
                    "corners": corners, "lean": (lean, at), "lean_stats": (round(hill_len), round(mean_deg, 1), steady)})
    return out


JUNCTION_V_MIN_DEG = 30.0  # deg: (F3-C2) where a climb's switchbacks end at a junction, no other road
JUNCTION_V_SPAN = 25.0     # ... leaves it within this of the climb's own way (measured over this many m)


def _dir_from(pts, at_start, span):
    import numpy as np
    p = np.asarray(pts, dtype=float)
    if not at_start:
        p = p[::-1]
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    s = min(span, float(cum[-1]))
    q = np.array([np.interp(s, cum, p[:, 0]), np.interp(s, cum, p[:, 1])])
    v = q - p[0]
    return v / max(1e-9, float(np.hypot(*v)))


def junction_v_faults(lay, hf, verbose=False):
    """F3-C2: a climb laid in switchbacks (a hill road chain with a hairpin) that ends at a junction
    meets the other roads there at JUNCTION_V_MIN_DEG or more - never a sharp V of two roads leaving
    the junction side by side."""
    import numpy as np
    allt = tuple(sorted({s["type"] for s in lay["roads"]}))
    allc = _road_chains(lay, allt)
    key = lambda p: (round(float(p[0]), 2), round(float(p[1]), 2))  # noqa: E731
    at = {}
    for ci, (_t, pts) in enumerate(allc):
        at.setdefault(key(pts[0]), []).append((ci, True))
        at.setdefault(key(pts[-1]), []).append((ci, False))
    out = []
    shapes = hill_road_shape(lay, hf)
    types = (("kings_road", "arterial", "street", "track") if lay["kind"] == "Village"
             else ("kings_road", "arterial"))
    hill = _road_chains(lay, types)
    hill = [h for h in hill if float(np.sum(np.hypot(*np.diff(np.array(h[1], dtype=float), axis=0).T))) >= 20.0]
    for r, (typ, pts) in zip(shapes, hill):
        if not r["hairpins"]:
            continue
        for st in (True, False):
            v = key(pts[0] if st else pts[-1])
            inc = at.get(v, [])
            if len(inc) < 3:
                continue
            own = _dir_from(pts, st, JUNCTION_V_SPAN)
            for ci, cst in inc:
                d = _dir_from(allc[ci][1], cst, JUNCTION_V_SPAN)
                if float(np.dot(d, own)) > 0.999:
                    continue                 # (the climb itself)
                ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(d, own))))))
                if verbose:
                    out.append("  junction (%.0f, %.0f): %s at %.0f deg" % (v[0], v[1], allc[ci][0], ang))
                if ang < JUNCTION_V_MIN_DEG:
                    out.append("%s climb meets a %s at a %.0f-degree V at (%.0f, %.0f)"
                               % (typ, allc[ci][0], ang, v[0], v[1]))
    return out


def hill_road_shape_faults(lay, hf, verbose=False):
    """F3-C2 faults from hill_road_shape: a hairpin under HAIRPIN_ROUND_R, a corner of
    CORNER_ROUND_DEG+ under CORNER_ROUND_R, successive legs fanning more than LEG_FAN_MAX_DEG, a climb
    giving back more than CLIMB_GIVEBACK_MAX, a road crossing hill ground's contours steeper than
    CONTOUR_LEAN_DEG for longer than CONTOUR_LEAN_RUN."""
    out = []
    for r in hill_road_shape(lay, hf):
        if verbose:
            out.append("%s L=%.0f hairpins=%s fans=%s giveback=%.1f corners=%s lean=%.0f@%s" % (
                r["typ"], r["L"], ["r%.1f g%.2f @%.0f,%.0f" % (h[3], h[4], h[5][0], h[5][1]) for h in r["hairpins"]],
                ["%.0f" % f for f in r["fans"]], r["giveback"],
                ["%.0f/r%.1f@%.0f,%.0f" % (c_[0], c_[1], c_[2][0], c_[2][1]) for c_ in r["corners"]],
                r["lean"][0], ("%.0f,%.0f" % r["lean"][1]) if r["lean"][1] else "-"))
        for h in r["hairpins"]:
            if h[3] < HAIRPIN_ROUND_R:
                out.append("%s hairpin radius %.1f m at (%.0f, %.0f)" % (r["typ"], h[3], h[5][0], h[5][1]))
        for c_ in r["corners"]:
            if c_[1] < CORNER_ROUND_R:
                out.append("%s corner of %.0f deg on radius %.1f m at (%.0f, %.0f)"
                           % (r["typ"], c_[0], c_[1], c_[2][0], c_[2][1]))
        for f in r["fans"]:
            if f > LEG_FAN_MAX_DEG:
                out.append("%s legs fan %.0f deg" % (r["typ"], f))
        if r["giveback"] > CLIMB_GIVEBACK_MAX:
            out.append("%s climb gives back %.1f m" % (r["typ"], r["giveback"]))
        if r["lean"][0] > CONTOUR_LEAN_RUN:
            out.append("%s crosses the contours for %.0f m near (%.0f, %.0f)"
                       % (r["typ"], r["lean"][0], r["lean"][1][0], r["lean"][1][1]))
    return out


def _real_places():
    path = os.environ.get("SOVEREIGN_TOWNPLAN_SETTINGS")
    if not path:
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(os.path.dirname(here))
        cands = [os.path.join(root, "logs", "townlay", "settings_greyrockgard.json")]
        norm = root.replace("\\", "/")
        if "/.claude/worktrees/" in norm:
            main_root = norm.split("/.claude/worktrees/")[0]
            cands.append(os.path.join(main_root, "logs", "townlay", "settings_greyrockgard.json"))
        path = next((p for p in cands if os.path.exists(p)), None)
    if path and os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    return None


def round_f3c_fixes():
    """F3-C: on steep ground a road climbs as a serpentine - no road stretch over a cart's grade for
    longer than ROAD_STEEP_RUN_MAX, no hairpin tighter than HAIRPIN_PROBE_R, no sawtooth - on the
    synthetic steep fixtures (a steep hillside town, a steep riser town, a hill village and a valley
    village) and, when the settings dump is present, on the places the user named (East Foxholm,
    Great Ludbourne) and the steep towns and city he looked at; plus negatives."""
    import copy
    import numpy as np
    from shapely.geometry import Polygon
    times = []
    fixtures = [
        ("F3-C steep hillside town", "Town",
         setting(map_radius=6.0, roads=[road(60), road(240), road(150)], on_hills=True, relief=STEEP_RELIEF,
                 open=False), "loc_probe_c_hill", "hillside_town"),
        ("F3-C steep riser town", "Town",
         setting(map_radius=6.2, roads=[road(40, "kings"), road(220, "kings"), road(315)], kings_road="through",
                 on_hills=True, relief={"elevation": 11.0, "relief8": 4.2, "slope": 0.42, "aspect_deg": 220.0,
                                        "hilltop": False}, open=False), "loc_probe_f3b3_riser", None),
        ("F3-C hill village", "Village",
         setting(map_radius=4.6, roads=[road(30), road(200), road(120, "border")], on_hills=True,
                 relief={"elevation": 9.0, "relief8": 4.0, "slope": 0.38, "aspect_deg": 70.0, "hilltop": False},
                 open=False), "loc_probe_f3c_hillvil", None),
        ("F3-C valley village with a ferry", "Village",
         setting(map_radius=4.4, roads=[road(60), road(260, "border"), road(300, "border")], on_hills=True,
                 relief={"elevation": 2.3, "relief8": 2.8, "slope": 0.09, "aspect_deg": 18.0, "hilltop": False},
                 river={"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 175.0}, {"bearing_deg": 346.0}],
                        "flow_bearing_deg": 355.0, "width": 2.6}, site="river", open=False),
         "loc_probe_f3c_valvil", None),
    ]
    lays = []
    for label, kind, st, sid, arch in fixtures:
        lay, hf, ms = run_one(label, kind, st, sid, arch=arch)
        times.append((kind, ms))
        hrf = hill_road_faults(lay, hf)
        check("%s: hill roads switch back - no climb over %.0f%% longer than %.0f m, no hairpin under "
              "%.0f m radius, no sawtooth (F3-C)" % (label, 100 * (tp.ROAD_CART_GRADE + 0.02),
                                                    tp.ROAD_STEEP_RUN_MAX, HAIRPIN_PROBE_R),
              not hrf, "; ".join(hrf[:3]))
        shp = hill_road_shape_faults(lay, hf) + junction_v_faults(lay, hf)
        check("%s: F3-C2 switchbacks - hairpins round (radius %.1f m+), no %.0f m turning faster than a %.0f m "
              "arc, legs within %.0f deg of parallel, no climb giving back %.1f m, no %.0f-degree V where it "
              "meets a road, no %.0f m across the contours at %.0f deg+"
              % (label, HAIRPIN_ROUND_R, CORNER_WIN, CORNER_ROUND_R, LEG_FAN_MAX_DEG, CLIMB_GIVEBACK_MAX,
                 JUNCTION_V_MIN_DEG, CONTOUR_LEAN_RUN, CONTOUR_LEAN_DEG), not shp, "; ".join(shp[:3]))
        lays.append((label, lay, hf))
    places = _real_places()
    if places:
        want = ("East Foxholm", "Great Ludbourne", "High Morborough", "Clayburn", "North New Hill Town",
                "Stanholm Town", "Mid Field Town", "Marshton City", "Cranemere", "Firmarsh", "Hornlow",
                "High Burg Town", "Over Wick Town")     # (F3-D: a crag town; a gorge loop whose road was smoothed down its cliff)
        for p in sorted([p for p in places if p["name"] in want], key=lambda p: p["id"]):
            st = dict(p["setting"])
            st["seat"] = p.get("seat")
            label = "F3-C %s (%s)" % (p["name"], p["kind"])
            lay, hf, ms = run_one(label, p["kind"], st, p["id"], real=True)
            times.append((p["kind"], ms))
            hrf = hill_road_faults(lay, hf)
            check("%s: hill roads switch back, no long fall-line climb, no tight hairpin, no sawtooth (F3-C)"
                  % label, not hrf, "; ".join(hrf[:3]))
            shp = hill_road_shape_faults(lay, hf) + junction_v_faults(lay, hf)
            check("%s: F3-C2 switchbacks - hairpins round (radius %.1f m+), no %.0f m turning faster than a %.0f m "
                  "arc, legs within %.0f deg of parallel, no climb giving back %.1f m, no %.0f-degree V where it "
                  "meets a road, no %.0f m across the contours at %.0f deg+"
                  % (label, HAIRPIN_ROUND_R, CORNER_WIN, CORNER_ROUND_R, LEG_FAN_MAX_DEG, CLIMB_GIVEBACK_MAX,
                     JUNCTION_V_MIN_DEG, CONTOUR_LEAN_RUN, CONTOUR_LEAN_DEG), not shp, "; ".join(shp[:3]))
            if p["name"] == "Marshton City":
                # F3-D (the user, 11-15: "is the road off a cliff-face?"): the king's road from the
                # north reaches the gate round the scarp's end (or along it at a cart's grade) ...
                kr = [s for s in lay["roads"] if s["type"] == "kings_road"]
                check("F3-D Marshton City: the king's road comes to the gate without going down the cliff face",
                      bool(kr) and not [f for f in road_cliff_faults(lay, hf) if "kings road" in f or "kings_road" in f],
                      "; ".join(road_cliff_faults(lay, hf)[:2]))
                # ... and the check sees a road laid straight down that cliff (NEGATIVE)
                scp = [Polygon(q_["poly"]) for q_ in lay["ground"]["patches"] if q_["kind"] == "scarp"]
                big = max((g_.buffer(0) for g_ in scp), key=lambda g_: g_.area)
                H_ = np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE
                gz_, gx_ = np.gradient(H_)
                m_ = big.buffer(-6.0).representative_point()
                v_ = np.array([gx_[int(m_.y), int(m_.x)], gz_[int(m_.y), int(m_.x)]])
                v_ = v_ / max(1e-9, float(np.hypot(*v_))) * 25.0
                down = copy.deepcopy(lay)
                down["roads"].append({"x1": m_.x - v_[0], "z1": m_.y - v_[1], "x2": m_.x + v_[0], "z2": m_.y + v_[1],
                                      "type": "kings_road", "width": 8.0})
                check("NEGATIVE F3-D: a king's road laid straight down Marshton's cliff fails road_cliff_faults",
                      bool(road_cliff_faults(down, hf)))
            if p["name"] == "Great Ludbourne":
                # the user: "I don't see how these roads care for the topography at all". The NE king's
                # road (066) was a ruler line down the valley side: now it follows the land - it holds
                # its grade (its steepest 40 m at most HILL_STEADY_MAX x its mean) and bends with the hill
                ne = None
                for r_, (t_, pts_) in zip(hill_road_shape(lay, hf), [h_ for h_ in _road_chains(
                        lay, ("kings_road", "arterial", "street", "track"))
                        if float(np.sum(np.hypot(*np.diff(np.array(h_[1], dtype=float), axis=0).T))) >= 20.0]):
                    pa = np.array(pts_, dtype=float)
                    if t_ == "kings_road" and max(pa[0, 0], pa[-1, 0]) > 0.95 * lay["size"] and not r_["hairpins"]:
                        ne = (r_, pa)
                st_ = ne[0]["lean_stats"][2] if ne else None
                ch_ = ne[1][-1] - ne[1][0] if ne else None
                bow = (float(np.max(np.abs((ne[1] - ne[1][0]) @ (np.array([-ch_[1], ch_[0]]) / np.hypot(*ch_)))))
                       if ne else 0.0)
                check("F3-C2 Great Ludbourne: the NE king's road follows the land - holds its grade (steepest "
                      "40 m <= %.2fx its mean) and bends with the hill (%.0f m+ off a straight line)"
                      % (HILL_STEADY_MAX, GENTLE_BOW_MIN),
                      ne is not None and st_ is not None and st_ <= HILL_STEADY_MAX and bow >= GENTLE_BOW_MIN,
                      "steadiness %s, bow %.1f m" % (st_, bow))
            if p["name"] == "East Foxholm":
                # the user's road: the 061 road climbs east out of the valley - it must now turn
                # back on itself at least once (a hairpin), where it ran straight up before
                lays.append((label, lay, hf))
                chains = _road_chains(lay, ("street", "track"))
                turns = 0
                for _typ, pts in chains:
                    pts = np.array(pts)
                    if pts[:, 0].max() < 0.75 * lay["size"]:
                        continue
                    d = np.diff(pts, axis=0)
                    hd = np.degrees(np.arctan2(d[:, 1], d[:, 0]))
                    tr = (np.diff(hd) + 180.0) % 360.0 - 180.0
                    tot = 0.0
                    for t_ in tr:
                        tot = tot + t_ if (tot == 0.0 or np.sign(t_) == np.sign(tot)) else t_
                        if abs(tot) >= 150.0:
                            turns += 1
                            tot = 0.0
                check("F3-C East Foxholm: the east road climbs by hairpins, not straight up the fall line",
                      turns >= 1, "%d hairpins" % turns)
    else:
        print("SKIP F3-C real places: no settings dump found")
    # NEGATIVES: a ruler-straight road down the fall line, and a sawtooth, must be seen
    label, lay, hf = lays[0]
    S = lay["size"]
    H = np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE
    gy, gx = np.gradient(H)
    mid = (S // 2, S // 2)
    gv = np.array([gx[mid], gy[mid]])
    gv = gv / max(1e-9, float(np.hypot(*gv)))
    a = np.array([S / 2.0, S / 2.0]) - gv * 0.3 * S
    b = np.array([S / 2.0, S / 2.0]) + gv * 0.3 * S
    bad = copy.deepcopy(lay)
    bad["roads"] = [s for s in bad["roads"] if s["type"] not in ("kings_road", "arterial")] + [
        {"x1": float(a[0]), "z1": float(a[1]), "x2": float(b[0]), "z2": float(b[1]),
         "type": "arterial", "width": 7.0}]
    check("NEGATIVE F3-C: a straight arterial down the fall line of the steep hillside fails hill_road_faults",
          any("climbs" in f for f in hill_road_faults(bad, hf)))
    saw = copy.deepcopy(lay)
    zz = [(100.0 + 12.0 * k, 100.0 + (8.0 if k % 2 else 0.0)) for k in range(8)]
    saw["roads"] = [s for s in saw["roads"] if s["type"] not in ("kings_road", "arterial")] + [
        {"x1": zz[k][0], "z1": zz[k][1], "x2": zz[k + 1][0], "z2": zz[k + 1][1], "type": "arterial", "width": 7.0}
        for k in range(len(zz) - 1)]
    check("NEGATIVE F3-C: a sawtooth of short alternating legs fails hill_road_faults",
          any("sawtooth" in f for f in hill_road_faults(saw, hf)))
    kink = copy.deepcopy(lay)
    kk = [(200.0, 200.0), (260.0, 200.0), (261.0, 201.0), (200.0, 202.0)]
    kink["roads"] = [s for s in kink["roads"] if s["type"] not in ("kings_road", "arterial")] + [
        {"x1": kk[k][0], "z1": kk[k][1], "x2": kk[k + 1][0], "z2": kk[k + 1][1], "type": "arterial", "width": 7.0}
        for k in range(len(kk) - 1)]
    check("NEGATIVE F3-C: a road doubling back on itself in a 1 m turn fails hill_road_faults",
          any("hairpin" in f for f in hill_road_faults(kink, hf)))
    # NEGATIVES (F3-C2), on a plain synthetic slope (the land rising 0.3 to the south): each fault
    # the shape checks name must be seen
    Sn = 600
    zz_, xx_ = np.mgrid[0:Sn, 0:Sn].astype(float)
    hf_n = (0.3 * zz_) / tp.HEIGHT_SCALE
    base = {"kind": "Town", "size": Sn, "nucleus": [-1000.0, -1000.0], "water": {}, "walls": {},
            "greens": [], "plots": [], "roads": []}

    def mk(pts, typ="arterial"):
        lay_ = copy.deepcopy(base)
        lay_["roads"] = [{"x1": float(pts[k][0]), "z1": float(pts[k][1]), "x2": float(pts[k + 1][0]),
                          "z2": float(pts[k + 1][1]), "type": typ, "width": 10.0} for k in range(len(pts) - 1)]
        return lay_

    def hairpin(x0, z0, r, a0, a1, up=True, n=24):
        # a half circle from heading -x at (x0, z0) round to heading +x, r across the slope
        return [(x0 - r * math.sin(math.pi * k / n), z0 + (r if up else -r) * (1 - math.cos(math.pi * k / n)))
                for k in range(1, n)]

    # a round serpentine (two legs along the contour, a 12 m half-circle) must pass ...
    good = [(400.0, 200.0), (200.0, 200.0)] + hairpin(200.0, 200.0, 12.0, 0, 0) + [(200.0, 224.0), (400.0, 224.0)]
    gf_ = hill_road_shape_faults(mk(good), hf_n)
    check("F3-C2 positive: a round hairpin joining two parallel legs along the contour passes the shape checks",
          not gf_, "; ".join(gf_[:3]))
    # ... a hairpin cut into two chords fails (a corner, not a turn)
    corner = [(400.0, 200.0), (200.0, 200.0), (192.0, 212.0), (200.0, 224.0), (400.0, 224.0)]
    check("NEGATIVE F3-C2: a hairpin made of two chords fails (radius / corner)",
          any(("radius" in f) or ("corner" in f) for f in hill_road_shape_faults(mk(corner), hf_n)))
    # ... legs fanning in a V fail
    fan = [(400.0, 200.0), (200.0, 200.0)] + hairpin(200.0, 200.0, 12.0, 0, 0) + [(200.0, 224.0), (260.0, 330.0)]
    check("NEGATIVE F3-C2: two legs fanning from a hairpin in a V fail the parallel check",
          any("fan" in f for f in hill_road_shape_faults(mk(fan), hf_n)))
    # ... a climb that runs down to a hairpin and climbs again fails
    down = ([(420.0, 200.0), (200.0, 200.0)] + hairpin(200.0, 200.0, 12.0, 0, 0) + [(200.0, 224.0), (400.0, 224.0)]
            + [(400.0 + 12.0 * math.sin(math.pi * k / 24), 224.0 - 12.0 * (1 - math.cos(math.pi * k / 24)))
               for k in range(1, 24)] + [(400.0, 200.0 - 6.0), (200.0, 194.0)])
    down = [(x_, z_) for x_, z_ in down]
    check("NEGATIVE F3-C2: a climb giving back its height to a lower hairpin fails",
          any("gives back" in f for f in hill_road_shape_faults(mk(down), hf_n)))
    # ... a ruler road straight up a long stretch of hill ground fails the contour check
    ruler = [(300.0, 60.0), (300.0, 540.0)]
    check("NEGATIVE F3-C2: a ruler road straight across the contours for %.0f m fails" % CONTOUR_LEAN_RUN,
          any("contours" in f for f in hill_road_shape_faults(mk(ruler), hf_n)))
    # ... and a road leaving a climb's switchbacks at their foot in a sharp V fails
    vj = mk(good)
    vj["roads"] += [{"x1": 400.0, "z1": 224.0, "x2": 560.0, "z2": 260.0, "type": "kings_road", "width": 12.0},
                    {"x1": 400.0, "z1": 224.0, "x2": 300.0, "z2": 236.0, "type": "street", "width": 7.0}]
    check("NEGATIVE F3-C2: a road meeting a climb's switchbacks in a sharp V fails junction_v_faults",
          any("V" in f for f in junction_v_faults(vj, hf_n)))
    return times


def round_c():
    """The round C fixtures: a steep slope, a crag with its cliff, a crest-walled hill city, an
    incised and a flat loop city, a walled planted grid, a walled bridge town; and negatives."""
    from shapely.geometry import Polygon
    times = []
    items = list(SYN_C)
    for label, kind, st, arch, prefix in SYN_C_WALLED:
        sid = walled_sid(prefix, kind, st, arch)
        check("%s: some id in the fixed list walls it" % label, sid is not None)
        if sid:
            items.append((label, kind, st, arch, sid))
    for label, kind, st, arch, sid in items:
        lay, hf, ms = run_one(label, kind, st, sid, arch=arch)
        times.append((kind, ms))
        sf = slope_faults(lay)
        check("%s: no footprint over the slope limit (%d slots carry max_grade/h_span)"
              % (label, len(lay["buildings"])), not sf, "; ".join(sf[:4]))
        check("%s: every roster structure placed (unplaced empty)" % label, not lay["unplaced"],
              str(lay["unplaced"][:3]))
        scarps = [p for p in lay["ground"]["patches"] if p["kind"] == "scarp"]
        lf = lay.get("landform")
        w = built_walls(lay) or {}
        if label.startswith("C steep hillside"):
            check("%s: a hillside landform" % label, lf == "slope", lf)
            check("%s: some plots stand on benches of a steep site" % label,
                  sum(1 for b in lay["buildings"] if b["role"] == "row") >= 40)
        if label.startswith("C crag"):
            check("%s: a spur landform with a scarp drawn" % label, lf == "spur" and len(scarps) >= 1,
                  "%s %d" % (lf, len(scarps)))
        if label.startswith("C hill city"):
            # (fix round C: a hill city is dealt by seed the crest with its cliff or round B's lumpy
            # hill; the crest wall belongs to the first)
            check("%s: a spur's wall follows the crest (form crest); a lumpy hill's is organic" % label,
                  (lf == "spur" and str(w.get("form", "")).startswith("crest"))
                  or (lf == "hill" and not str(w.get("form", "")).startswith("crest")),
                  "%s %s" % (lf, w.get("form")))
        if label.startswith("C incised loop"):
            rl = lay["water"]["river"]["level"]
            br = [c for c in lay["crossings"] if c["kind"] == "bridge"]
            check("%s: an incised loop (plateau, gorge, scarp)" % label,
                  lf == "incised_loop" and len(scarps) >= 1, "%s %d" % (lf, len(scarps)))
            check("%s: a neck wall" % label, w.get("form") == "neck", str(w.get("form")))
            check("%s: 1-2 bridges, each with a level, high over the gorge" % label,
                  1 <= len(br) <= 2 and all(c.get("level") is not None and c["level"] > rl + 4.0 for c in br),
                  str([(c["kind"], c.get("level")) for c in lay["crossings"]]) + " river %.1f" % rl)
            gqf = gorge_quay_faults(lay, hf)
            check("%s: quay-role buildings within %.1f m bank height or quay_stair at foot landing (F3-B2)"
                  % (label, tp.QUAY_MAX_BANK_H), not gqf, "; ".join(gqf[:3]))
            # NEGATIVE F3-B2: a quay building perched high above the gorge fails gorge_quay_faults
            qb0 = next((b for b in lay["buildings"] if b.get("plot_state") == "built" and b.get("role") == "quay"
                        and b.get("name") not in ("Lighthouse", "Salt Pan")), None)
            if qb0 is not None:
                bad_hf = hf.copy()
                bad_hf[min(max(int(round(qb0["z"])), 0), hf.shape[0] - 1),
                       min(max(int(round(qb0["x"])), 0), hf.shape[1] - 1)] += 12.0 / tp.HEIGHT_SCALE
                bad_lay = dict(lay, features=[f for f in lay["features"] if f.get("kind") != "quay_stair"])
                check("NEGATIVE F3-B2: a quay building perched 12 m higher on the gorge rim fails gorge_quay_faults",
                      bool(gorge_quay_faults(bad_lay, bad_hf)))
        if label.startswith("C flat loop"):
            check("%s: a flat loop with a neck wall" % label,
                  lf == "flat" and w.get("form") == "neck" and any(f["kind"] == "river_loop" for f in lay["features"]),
                  "%s %s" % (lf, w.get("form")))
            check("%s: every crossing has a level" % label,
                  all(c.get("level") is not None for c in lay["crossings"]) and lay["crossings"])
        if label.startswith("C walled planted grid"):
            pg = Polygon(w["poly"]).simplify(0.5)
            cs = list(pg.exterior.coords)
            check("%s: a rectangular wall (form grid, 4 corners)" % label,
                  str(w.get("form", "")).startswith("grid") and len(cs) == 5, "%s %d" % (w.get("form"), len(cs)))
            check("%s: corner towers" % label, sum(1 for t in w["towers"] if t["kind"] == "corner") >= 3)
        if label.startswith("C walled bridge"):
            check("%s: the wall stops at the water (form water)" % label, "water" in str(w.get("form")),
                  str(w.get("form")))
            wf = wall_water_faults(lay)
            check("%s: curtains end ON the bank in end towers, none in the water" % label, not wf, "; ".join(wf[:3]))
            check("%s: a gate at the bridgehead" % label, any(g.get("bridgehead") for g in w["gates"]))
    # the existing port city is walled: its curtains meet the shore the same way
    sid = "loc_probe_%02d" % 10
    lab, kind, st = SYN[10][:3]
    lay = tp.generate_town_layout(sid, kind, st, tp.charter_roster(sid, kind, st))
    wf = wall_water_faults(lay)
    check("C walled port: the wall stops at the shore (form water), curtains end on the bank in end towers",
          "water" in str((built_walls(lay) or {}).get("form")) and not wf,
          "%s %s" % ((built_walls(lay) or {}).get("form"), "; ".join(wf[:3])))
    hmf_port = hall_market_faults(lay)
    check("C walled port: hall inside walls.poly and within %.0f m of market (F3-B2)" % tp.HALL_MARKET_MAX_DIST,
          not hmf_port, "; ".join(hmf_port[:3]))
    hb0 = next((b for b in lay["buildings"] if b.get("plot_state") == "built" and b.get("name") in tp.HALL_SUBS), None)
    if hb0 is not None:
        bad_hall = dict(lay, buildings=[dict(hb0, x=8.0, z=8.0) if b is hb0 else b for b in lay["buildings"]])
        check("NEGATIVE F3-B2: a hall placed in the far suburb outside walls.poly fails hall_market_faults",
              bool(hall_market_faults(bad_hall)))
    # NEGATIVE: the slope invariant sees a steep footprint and a footprint on a scarp
    lab, kind, st, arch, sid = SYN_C[1]
    lay = tp.generate_town_layout(sid, kind, st, tp.charter_roster(sid, kind, st), archetype=arch)
    b0 = dict(lay["buildings"][0])
    bad = dict(lay, buildings=[dict(b0, max_grade=0.31)] + lay["buildings"][1:])
    check("NEGATIVE C: a footprint at 0.31 grade fails validate_layout",
          any("grade" in e for e in tp.validate_layout(bad)), "")
    sc = [p for p in lay["ground"]["patches"] if p["kind"] == "scarp"]
    if sc:
        c = Polygon(sc[0]["poly"]).representative_point()
        moved = dict(b0, x=c.x, z=c.y, w=3.0, l=3.0)
        bad = dict(lay, buildings=[moved] + lay["buildings"][1:])
        check("NEGATIVE C: a footprint on the scarp fails validate_layout",
              any("scarp" in e for e in tp.validate_layout(bad)), "")
    return times


# ---- THE LOT FRAME AND THE DOOR (fix round L2, 2026-11-13) ----------------------------------
# The frame below is written out HERE, from the interior generator's own calls
# (poi_generator.generate_house_interior: box(-w/2, -l/2, w/2, l/2) rotated by +angle about the
# origin with shapely, then carried to (x, z); its street door is local (0, -l/2)), never read
# back from town_plan, so a plan laid in another frame fails it.
def interior_rect(b):
    from shapely import affinity
    from shapely.geometry import box
    r = affinity.rotate(box(-b["w"] / 2.0, -b["l"] / 2.0, b["w"] / 2.0, b["l"] / 2.0), b["angle"],
                        origin=(0, 0), use_radians=False)
    return affinity.translate(r, xoff=b["x"], yoff=b["z"])


def interior_door(b):
    from shapely import affinity
    from shapely.geometry import Point
    p = affinity.rotate(Point(0.0, -b["l"] / 2.0), b["angle"], origin=(0, 0), use_radians=False)
    return p.x + b["x"], p.y + b["z"]


def frame_faults(lay):
    """Every breach of THE ONE FRAME on a layout, as strings: the interior's rectangle is the plan's
    footprint and lies in its own plot; the interior's front door (local (0, -l/2)) is the slot's
    door_x/door_z; the door is on the footprint's edge, on the face that looks at a road, with the
    way from the door to that road clear of the house itself; row neighbours touch, never overlap."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import nearest_points, unary_union
    out = []
    blds = lay["buildings"]
    walk = [LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]) for s in lay["roads"] if s["type"] != "ferry"]
    ru = unary_union(walk) if walk else None
    plots = lay.get("plots") or []
    rects = [interior_rect(b) for b in blds]
    for i, (b, r) in enumerate(zip(blds, rects)):
        tag = "%d %s" % (i, b["name"])
        fp = tp.footprint(b)
        if r.symmetric_difference(fp).area > 0.05:
            out.append("%s: the interior's rectangle is not the plan's footprint" % tag)
        pi = b.get("plot")
        if pi is not None and 0 <= pi < len(plots):
            pp = Polygon(plots[pi]["poly"])
            if not pp.is_valid:
                pp = pp.buffer(0)
            if r.difference(pp.buffer(0.3)).area > 0.5:
                out.append("%s: the interior's rectangle leaves its plot by %.1f m2" % (tag, r.difference(pp).area))
        dx, dz = interior_door(b)
        if math.hypot(dx - b["door_x"], dz - b["door_z"]) > 0.25:
            out.append("%s: interior door (%.1f, %.1f) != slot door (%.1f, %.1f)" % (tag, dx, dz, b["door_x"], b["door_z"]))
        if b["name"] == "Market":
            continue          # the market place is open ground: no face, no door to walk through
        dp = Point(b["door_x"], b["door_z"])
        if r.exterior.distance(dp) > 0.05:
            out.append("%s: the door is not on the footprint's edge" % tag)
        if ru is None:
            continue
        # a road IN FRONT of the door (within the plan's door reach, its nearest point within
        # 60 degrees of the door face's outward normal), reached without walking through the
        # house: a corner house may have a side lane nearer, so the nearest road is not the test
        a = math.radians(b["angle"])
        face = (math.sin(a), -math.cos(a))           # the -l/2 face's outward normal
        fronting, through = False, False
        for ln in walk:
            if ln.distance(dp) > tp.DOOR_REACH:
                continue
            q = nearest_points(dp, ln)[1]
            v = (q.x - dp.x, q.y - dp.y)
            dist = math.hypot(*v)
            if dist <= 0.3:
                fronting = True
                break
            if (v[0] * face[0] + v[1] * face[1]) / dist >= 0.5:
                if LineString([dp, q]).intersection(r.buffer(-0.05)).length > 0.05:
                    through = True
                    continue
                fronting = True
                break
        if not fronting:
            out.append("%s: no road in front of its door%s" % (tag, " (one beyond the house itself)" if through else ""))
    for i, b in enumerate(blds):
        rt = b.get("row_touch") or {}
        if not (rt.get("left") or rt.get("right")):
            continue
        near = [j for j in range(len(blds)) if j != i and rects[j].distance(rects[i]) < 0.05]
        if not near:
            out.append("%d %s: row_touch but no neighbour touches it" % (i, b["name"]))
        for j in near:
            if j > i and rects[i].intersection(rects[j]).area > 0.1:
                out.append("%d and %d: row neighbours overlap by %.2f m2" % (i, j, rects[i].intersection(rects[j]).area))
    return out


DECKS_SEEN = {"jetty": 0, "slip": 0}


def deck_faults(lay):
    """Morhall (user 11-15): a pier's jetty and a boathouse's slip run from the building out over the water: each
    deck touches a building of its kind and lies mostly over water."""
    from shapely.geometry import Point, Polygon
    out = []
    water = tp.layout_water(lay)
    for f in lay.get("features") or []:
        if f.get("kind") not in ("jetty", "slip"):
            continue
        DECKS_SEEN[f["kind"]] += 1
        poly = Polygon(f["poly"])
        # it REACHES the water (it may cross a beach first): a fair share over water and its far end in it
        far_in = water is not None and any(water.contains(Point(x, z)) for x, z in f["poly"])
        if water is None or poly.intersection(water).area < 0.2 * poly.area or not far_in:
            out.append("%s for %s does not reach out over the water" % (f["kind"], f.get("for")))
        owners = [b for b in lay["buildings"] if b["name"] == f.get("for")]
        if not any(tp.footprint(b).distance(poly) < 1.5 for b in owners):
            out.append("%s for %s touches no %s" % (f["kind"], f.get("for"), f.get("for")))
    return out


BOATS_SEEN = [0]
SALT_SEEN = [0]
# Morhall-like strand villages (the user, 11-15: "How is the pier also not going into the water?? Boathouse also needs
# water access."): the one street runs well inland of a beach; Morhall itself and Kesset, from the real world
STRAND = [
    ("strand village Morhall", "loc_4b842c3e-8c39-409d-8e2c-433eabe6cce2",
     setting(map_radius=5.59, roads=[road(299.3)], site="harbour",
             coast={"dist": 2.24, "bearing_deg": 206.6, "kind": "beach", "lake": False},
             relief={"elevation": 1.74, "relief8": 2.45, "slope": 0.501, "aspect_deg": 203.2, "hilltop": False})),
    ("strand village Kesset", "loc_c33b7587-929c-4c24-8e3b-7d24b9fe77af",
     setting(map_radius=5.59, roads=[road(312.7)], site="harbour",
             coast={"dist": 2.24, "bearing_deg": 116.6, "kind": "beach", "lake": False},
             relief={"elevation": 1.63, "relief8": 2.33, "slope": 0.394, "aspect_deg": 124.6, "hilltop": False})),
]


def boat_shore_faults(lay):
    """Every Fishing Pier and Boathouse touches the waterline (<= 3 m) or has its deck reaching the water from
    <= 8 m of it (the user, 11-15, Morhall)."""
    from shapely.geometry import Polygon
    water = tp.layout_water(lay)
    out = []
    decks = [Polygon(f["poly"]) for f in lay.get("features") or [] if f.get("kind") in ("jetty", "slip")]
    for b in lay["buildings"]:
        if b["name"] == "Salt Pan" and b.get("plot_state") == "built" and water is not None:
            SALT_SEEN[0] += 1                    # (seawater led into a shallow pan: on the shore, coordinator 11-15)
            if tp.footprint(b).distance(water) > 5.0:
                out.append("Salt Pan stands %.1f m from the water" % tp.footprint(b).distance(water))
        if b["name"] not in ("Fishing Pier", "Boathouse") or b.get("plot_state") != "built":
            continue
        BOATS_SEEN[0] += 1
        fp = tp.footprint(b)
        gap = fp.distance(water) if water is not None else 1e9
        if gap <= 3.0:
            continue
        if not (gap <= 8.0 and any(d.distance(fp) < 1.5 and d.intersects(water) for d in decks)):
            out.append("%s stands %.1f m from the water" % (b["name"], gap))
    return out


def run_one(label, kind, st, sid, real=False, arch=None):
    roster = tp.charter_roster(sid, kind, st)
    t0 = time.process_time()
    lay, hf = tp.generate_town_layout(sid, kind, st, roster, heightfield=True, archetype=arch)
    ms = (time.process_time() - t0) * 1000
    errs = tp.validate_layout(lay, st, roster)
    check("%s: invariants (%s, %d buildings)" % (label, lay["archetype"], len(lay["buildings"])),
          not errs, "; ".join(errs[:4]))
    ff = frame_faults(lay)
    check("%s: THE ONE FRAME - interior rect = footprint in its plot, interior door = street door, "
          "facing its road, rows touch" % label, not ff, "%d: %s" % (len(ff), "; ".join(ff[:4])))
    if arch:
        check("%s: the site took the forced archetype" % label, lay["archetype"] == arch, lay["notes"])
    lsf, rwf = lane_scarp_faults(lay), road_water_faults(lay)
    check("%s: no lane over a cliff, no road in the water off a crossing (fix round C)" % label,
          not lsf and not rwf, "; ".join((lsf + rwf)[:3]))
    rcf = road_cliff_faults(lay, hf)
    check("%s: no road down a cliff face - on a scarp every road (routed ones too) climbs at most %.0f%% "
          "over %.0f m (F3-D)" % (label, 100 * (tp.ROAD_CART_GRADE + CLIFF_PROBE_SLACK), CLIFF_PROBE_WIN),
          not rcf, "; ".join(rcf[:3]))
    if kind in ("Town", "City") and built_walls(lay):
        hmf = hall_market_faults(lay)
        check("%s: hall inside walls.poly and within %.0f m of market (F3-B2)"
              % (label, tp.HALL_MARKET_MAX_DIST), not hmf, "; ".join(hmf[:3]))
    dkf = deck_faults(lay)
    check("%s: every jetty/slip touches its pier/boathouse and reaches out over the water (Morhall, user 11-15)" % label,
          not dkf, "; ".join(dkf[:3]))
    if lay["archetype"] == "strand_village":
        bsf = boat_shore_faults(lay)
        check("%s: every Fishing Pier and Boathouse touches the waterline or its deck reaches it from <= 8 m, a Salt Pan lies within 5 m of it "
              "(Morhall, user 11-15)" % label, not bsf, "; ".join(bsf[:3]))
    rlf = road_loop_faults(lay)
    check("%s: no road polyline contains a closed loop shorter than %.0f m (F3-B3)"
          % (label, tp.ROAD_LOOP_MIN_LEN), not rlf, "; ".join(rlf[:3]))
    if built_walls(lay) and lay.get("landform") == "flat":
        asf = approach_straight_faults(lay)
        check("%s: no approach road outside enclosure has a straight stretch > 220 m (F3-B3)" % label,
              not asf, "; ".join(asf[:3]))
    if lay["archetype"] in ("bridge_town", "ford_village", "ferry_village", "river_city"):
        check("%s: a crossing archetype has its crossing (N7)" % label, bool(lay["crossings"]))
    lay2 = tp.generate_town_layout(sid, kind, st, roster, archetype=arch)
    check("%s: deterministic" % label, json.dumps(lay, sort_keys=True) == json.dumps(lay2, sort_keys=True))
    check("%s: the heightfield is [size, size] float32" % label,
          hf.shape == (lay["size"], lay["size"]) and str(hf.dtype) == "float32")
    if not real:
        subs = [b["name"] for b in lay["buildings"] if b["plot_state"] == "built"]
        if kind == "Village":
            check("%s: a village keeps no market place" % label, "Market" not in subs)
        if kind == "Town":
            check("%s: a town has its market place" % label, "Market" in subs)
        if kind == "City":
            check("%s: a city has its cathedral" % label, "Cathedral" in subs)
    return lay, hf, ms


def main():
    times = []
    for s_label, s_sid, s_st in STRAND:
        times.append(("Village", run_one(s_label, "Village", s_st, s_sid, arch="strand_village")[2]))
    check("Fishing Piers and Boathouses exist on the strand fixtures (the shore check is not vacuous): %d"
          % BOATS_SEEN[0], BOATS_SEEN[0] >= 2 and SALT_SEEN[0] >= 1, "salt pans %d" % SALT_SEEN[0])
    for k, item in enumerate(SYN):
        label, kind, st = item[:3]
        arch = item[3] if len(item) > 3 else None
        lay, hf, ms = run_one(label, kind, st, "loc_probe_%02d" % k, arch=arch)
        times.append((kind, ms))
        if label.startswith("ford village"):
            r = lay["water"]["river"]
            check("ford village: one crossing, a ford or a ferry",
                  len(lay["crossings"]) >= 1 and lay["crossings"][0]["kind"] in ("ford", "ferry"),
                  str(lay["crossings"]))
            # the water lies below its banks in the heightfield
            x, z = r["line"][len(r["line"]) // 2]
            bank = [x + 0.0, z]
            hw = r["width"] / 2 + 14
            mid = hf[int(round(z)), int(round(x))] * 30.0
            near = [hf[int(round(z + dz)), int(round(x + dx))] * 30.0
                    for dx, dz in ((hw, 0), (-hw, 0), (0, hw), (0, -hw))
                    if 0 <= z + dz < lay["size"] and 0 <= x + dx < lay["size"]]
            check("ford village: the river bed lies below its banks", mid < max(near) - 0.5,
                  "bed %.1f banks %s" % (mid, [round(v, 1) for v in near]))
        if label.startswith("bridge town"):
            check("bridge town: the king's road crosses by a bridge carrying it",
                  any(c["kind"] == "bridge" and c["carries"] == "kings_road" for c in lay["crossings"]),
                  str(lay["crossings"]))
        if label.startswith("harbour village"):
            check("harbour village: the sea lies to the south (+z), as the setting says",
                  lay["water"]["coast"] is not None and
                  sum(p[1] for p in lay["water"]["coast"]["poly"]) / len(lay["water"]["coast"]["poly"]) > lay["size"] / 2)
        if label.startswith("green village"):
            check("green village: a green", any(g["kind"] == "green" for g in lay["greens"]))
        if label.startswith("river city"):
            w = lay["walls"]
            check("river city: walls with at least two gates", bool(w) and len(w["gates"]) >= 2)
    # ROUND C: the land decides
    times.extend(round_c())
    round_c_fixes()
    round_f3a_fixes()
    times.extend(round_f3b3_fixes())
    times.extend(round_f3c_fixes())
    # NEGATIVE (L2): put B1's frame back - the mirror rectangle (w along (cos a, -sin a)) at the
    # mirror angle - and the frame check must see it; then B1's door rule alone (every door on the
    # lot frame's -l/2 face of the street-tangent angle, so half the street's houses open onto
    # their back yards); restore and see it pass.
    neg_label, neg_kind, neg_st = SYN[7][:3]           # the crossroads town: oblique streets
    _rect0, _angle0, _frame0 = tp._rect, tp._angle_for, tp._door_frame

    def _b1_rect(cx, cz, w, l, ang_deg):
        a = math.radians(ang_deg)
        import numpy as np
        from shapely.geometry import Polygon
        ex = np.array([math.cos(a), -math.sin(a)]) * (w / 2.0)
        ez = np.array([math.sin(a), math.cos(a)]) * (l / 2.0)
        c = np.array([cx, cz])
        return Polygon([c - ex - ez, c + ex - ez, c + ex + ez, c - ex + ez])

    try:
        tp._rect = _b1_rect
        tp._angle_for = lambda t: math.degrees(math.atan2(-t[1], t[0]))
        tp._door_frame = lambda w, l, a, out: (a % 360.0, w, l)
        bad1 = frame_faults(tp.generate_town_layout("loc_probe_07", neg_kind, neg_st, None))
        tp._rect, tp._angle_for = _rect0, _angle0
        bad2 = frame_faults(tp.generate_town_layout("loc_probe_07", neg_kind, neg_st, None))
    finally:
        tp._rect, tp._angle_for, tp._door_frame = _rect0, _angle0, _frame0
    check("NEGATIVE: B1's mirror frame put back, the frame check fails it", len(bad1) > 10, str(len(bad1)))
    check("NEGATIVE: B1's door rule alone put back (no quarter turn to the street face), the check fails it",
          sum("no road in front" in s for s in bad2) > 5, "%d: %s" % (len(bad2), bad2[:3]))
    ok_again = frame_faults(tp.generate_town_layout("loc_probe_07", neg_kind, neg_st, None))
    check("NEGATIVE restored: the frame check passes again", not ok_again, "; ".join(ok_again[:3]))
    # the compass end to end: a road to the east enters at +x, one to the south at +z
    st = setting(map_radius=5.0, roads=[road(90), road(180)])
    lay = tp.generate_town_layout("loc_probe_compass", "Town", st, None)
    S = lay["size"]
    e = {round(x["bearing_deg"]): x for x in lay["entries"]}
    check("compass: bearing 90 enters on the east rim (+x)",
          abs(e[90]["x"] - (S - 1)) < 1.5 and abs(e[90]["z"] - S / 2) < 1.5, str(e[90]))
    check("compass: bearing 180 enters on the south rim (+z = world +y)",
          abs(e[180]["z"] - (S - 1)) < 1.5 and abs(e[180]["x"] - S / 2) < 1.5, str(e[180]))
    check("size is round(2 * map_radius / 0.015) and the name keeps kind_id",
          S == round(2 * 5.0 / 0.015) and lay["name"] == "Town_loc_probe_compass")
    # a real sample
    path = os.environ.get("SOVEREIGN_TOWNPLAN_SETTINGS")
    if not path:
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(os.path.dirname(here))
        cands = [os.path.join(root, "logs", "townlay", "settings_greyrockgard.json")]
        norm = root.replace("\\", "/")
        if "/.claude/worktrees/" in norm:
            main_root = norm.split("/.claude/worktrees/")[0]
            cands.append(os.path.join(main_root, "logs", "townlay", "settings_greyrockgard.json"))
        path = next((p for p in cands if os.path.exists(p)), None)
    if path and os.path.exists(path):
        places = json.load(open(path, encoding="utf-8"))
        sample = [p for i, p in enumerate(sorted(places, key=lambda p: p["id"])) if i % 19 == 0]
        sample += [p for p in places if p["kind"] == "City" and p not in sample][:4]
        print("real sample: %d places from %s" % (len(sample), path))
        for p in sample:
            st = dict(p["setting"])
            st["seat"] = p.get("seat")
            lay, hf, ms = run_one("%s (%s)" % (p["name"], p["kind"]), p["kind"], st, p["id"], real=True)
            times.append((p["kind"], ms))
    else:
        print("SKIP real sample: no settings dump found (synthetic set only)")
    worst = {}
    for kind, ms in times:
        worst[kind] = max(worst.get(kind, 0), ms)
    print("slowest with heightfield (ms): %s" % ", ".join("%s %.0f" % kv for kv in sorted(worst.items())))
    check("a city (with its heightfield) is laid out in under 2 s", worst.get("City", 0) < 2000)
    check("jetties and slips exist at all on the fixtures (the deck checks are not vacuous): %s" % DECKS_SEEN,
          DECKS_SEEN["jetty"] > 0 and DECKS_SEEN["slip"] > 0, str(DECKS_SEEN))
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    for f in FAILED:
        print("  FAILED: " + f)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
