"""SETTING probe (settlement-setting epic, phase 1, 2026-10-04).

Every Settlement and Village of a NEW world carries `setting` (db/settlement_setting.py):
the coast, the river, the roads and the King's Road, the ground, the woods and
the mountains round it, read off the real geometry -- and the five has_* flags
are derived from it. The castle, the town and the villages are sited on the
terrain (db/place_siting.py). Three tiers:

  A. SYNTHETIC -- the pure helpers on a hand-built heightfield (a sea to the
     west, a lake, a hill, a river, roads, a forest): distances, bearings, the
     lake flag, the coast kind, relief / hilltop / aspect, river crossings and
     flow, the road classes and the King's Road status, the woods by octant,
     the legacy flags, and the castle / town / village siting rules.
  B. END TO END -- small real worlds through MapGenerator, export_terrain_data
     and the real POIGenerator (one active county, so the deferred tier-3
     layouts run): every place has a v2 setting (town-layout B2: + the layout_version 2
     stamp, roads' to_type / is_seat_fort, the river's width_m, bearing and crossing
     order, the plan's county-map miniature), JSON-safe, its has_* flags are
     legacy_flags(setting), has_sea agrees with the heightfield's water, the
     stored King's Road is the real roads' own, and the forge's random streams
     are not hijacked by a tier-3 layout.
  C. READERS -- the on-demand layout passes the stored King's Road and on_hills
     only when a setting exists (an old world's call is unchanged); the county
     member payload carries `setting` only when present; tier 3's
     elevation_type reads on_hills.

Pure python, no kuzu world, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\setting_probe.py
"""
import contextlib
import io
import json
import math
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402

from db import place_siting, siting  # noqa: E402
from db import settlement_setting as ss  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


def near(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol


def ang_near(a, b, tol):
    return a is not None and abs(((a - b + 180.0) % 360.0) - 180.0) <= tol


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="setting_probe_")

# ===========================================================================
# A. SYNTHETIC
# ===========================================================================
print("--- A. synthetic heightfield ---")
check("bearing: north is -y, east is +x, clockwise",
      near(ss.bearing(0, 0, 0, -1), 0.0, 1e-9) and near(ss.bearing(0, 0, 1, 0), 90.0, 1e-9)
      and near(ss.bearing(0, 0, 0, 1), 180.0, 1e-9) and near(ss.bearing(0, 0, -1, 0), 270.0, 1e-9))

R, C = 200, 240
yy, xx = np.mgrid[0:R, 0:C].astype(np.float64)
hf = np.full((R, C), 4.0)
hf[:, :30] = -3.0                                   # the sea, west
lake_c = (190.0, 150.0)
hf[(xx - lake_c[0]) ** 2 + (yy - lake_c[1]) ** 2 <= 12 ** 2] = -2.0   # a lake
hill = (120.0, 60.0)
hf += 12.0 * np.exp(-((xx - hill[0]) ** 2 + (yy - hill[1]) ** 2) / (2 * 7.0 ** 2)) * (hf > 0)
hf[(xx < 45) & (xx >= 30) & (yy < 60)] = 9.0       # a high shore to the north-west (a cliff)
hf[(xx < 60) & (xx >= 30) & (yy >= 80) & (yy < 160)] = 2.0   # a low strand to the west (a beach)
lake_poly = Point(lake_c).buffer(12.0)
T = ss.Terrain(hf, lake_polys=[lake_poly])

d, brg, lake, wpt = T.water_at(40.0, 120.0)
check("coast: distance and bearing to the sea (west)", near(d, 11.0, 1.01) and ang_near(brg, 270.0, 6.0), f"{d} {brg}")
check("coast: the sea is not a lake", lake is False)
d2, brg2, lake2, _w = T.water_at(190.0, 128.0)
check("coast: the lake is a lake, to the south", lake2 is True and near(d2, 10.0, 1.01) and ang_near(brg2, 180.0, 8.0),
      f"{d2} {brg2} {lake2}")
cs_low = ss.coast_setting(T, 33.5, 120.0, T)
cs_high = ss.coast_setting(T, 33.5, 30.0, T)
check("coast kind: a low shore is a beach, a high one a cliff",
      cs_low["kind"] == "beach" and cs_high["kind"] == "cliff", f"{cs_low} {cs_high}")
cs_pt = ss.coast_setting(T, 33.5, 120.0, T, coast_points=[(31.0, 121.0, "Cliffs")])
check("coast kind: a Cliffs wilderness point at the shore wins", cs_pt["kind"] == "cliff", f"{cs_pt}")
check("coast: none beyond COAST_RECORD", ss.coast_setting(T, 140.0, 120.0, T) is None)

rl_top = ss.relief_setting(T, *hill)
rl_flat = ss.relief_setting(T, 200.0, 40.0)
rl_side = ss.relief_setting(T, hill[0] + 9.0, hill[1])
check("relief: the hill's crown is a hilltop with relief, flat ground is not",
      rl_top["hilltop"] and rl_top["relief8"] >= ss.HILLS_REL8 and not rl_flat["hilltop"]
      and rl_flat["relief8"] < 0.5, f"{rl_top} {rl_flat}")
check("relief: the hill's east flank falls to the east (aspect)", ang_near(rl_side["aspect_deg"], 90.0, 10.0),
      f"{rl_side}")
check("relief: flat ground has no aspect", rl_flat["aspect_deg"] is None)

# A river west -> east along y = 100 (source at x = 60), 50 units upstream of it.
river_edges = [{"from": "A", "to": "B", "path": json.dumps([[60, 100], [100, 100], [160, 100]])},
               {"from": "Z", "to": "A", "path": json.dumps([[60, 50], [60, 100]])}]
RV = ss.Rivers(river_edges)
rs = ss.river_setting(RV, 120.0, 103.0, 7.0)
check("river: through the map, crossing it west and east, flowing east",
      rs["through"] and near(rs["dist"], 3.0, 0.01)
      # the rim (radius 7) meets the line 3 north of the place at atan2(sqrt(49 - 9), 3)
      and len(rs["crossings"]) == 2
      and ang_near(rs["crossings"][0]["bearing_deg"], math.degrees(math.atan2(math.sqrt(40.0), 3.0)), 1.0)
      and ang_near(rs["crossings"][1]["bearing_deg"], -math.degrees(math.atan2(math.sqrt(40.0), 3.0)), 1.0)
      and ang_near(rs["flow_bearing_deg"], 90.0, 1.0), f"{rs}")
w_src = ss.river_setting(RV, 62.0, 52.0, 3.0)["width"]
check("river: wider downstream (the length upstream counts)", rs["width"] > w_src >= 2 * ss.RIVER_HW[0] - 1e-9,
      f"{w_src} {rs['width']}")
rs_far = ss.river_setting(RV, 120.0, 115.0, 7.0)
check("river: beside, not through, beyond the map radius", rs_far is not None and not rs_far["through"]
      and rs_far["crossings"] == [], f"{rs_far}")

# Roads. F1/F2 forts of different counties (kings), F1-T local, F2-M pass, V1-V2 border.
types = {"F1": "Fortification", "F2": "Fortification", "F3": "Fortification", "T": "Settlement",
         "M": "Mountain", "V1": "Village", "V2": "Village"}
county = {"F1": "c1", "F2": "c2", "F3": "c1", "T": "c1", "V1": "c1", "V2": "c2"}
road_edges = [
    {"from": "F1", "to": "F2", "travel_cost": 1, "path": json.dumps([[100, 160], [200, 160]])},
    {"from": "F2", "to": "F1", "travel_cost": 1, "path": json.dumps([[200, 160], [100, 160]])},
    {"from": "T", "to": "F1", "travel_cost": 1, "path": json.dumps([[150, 180], [100, 160]])},
    {"from": "F2", "to": "M", "travel_cost": 2, "path": json.dumps([[200, 160], [200, 100]])},
    {"from": "V1", "to": "V2", "travel_cost": 2, "path": json.dumps([[60, 170], [60, 190]])},
    {"from": "F1", "to": "F3", "travel_cost": 1, "path": json.dumps([[100, 160], [100, 120]])},
]
RD = ss.Roads(road_edges, types, county)
cls = {(it["a"], it["b"]): it["cls"] for it in RD.items}
check("roads: classed kings / local / pass / border as the client does (plus border)",
      cls[("F1", "F2")] == "kings" and cls[("F1", "T")] == "local" and cls[("F2", "M")] == "pass"
      and cls[("V1", "V2")] == "border" and cls[("F1", "F3")] == "local", f"{cls}")
net = ss.network_setting(RD, 150.0, 161.0, 6.0)
kings = [r for r in net["roads"] if r["class"] == "kings"]
check("roads: a King's Road passing 1 unit off goes THROUGH, its two ends named",
      net["kings_road"] == "through" and len(kings) == 2
      and all(ang_near(r["bearing_deg"], (90.0 if r["to_id"] == "F2" else -90.0)
                       * 1.0 - (1 if r["to_id"] == "F2" else -1) * math.degrees(math.atan2(1.0, math.sqrt(35.0))), 1.0)
              for r in kings) and {r["to_id"] for r in kings} == {"F1", "F2"},
      f"{net}")
net_end = ss.network_setting(RD, 104.0, 160.0, 6.0)
check("roads: a map holding the King's Road's castle end has it 'ends'",
      net_end["kings_road"] == "ends", f"{net_end}")
check("roads: no King's Road within the map -> None", ss.network_setting(RD, 60.0, 180.0, 5.0)["kings_road"] is None)

# Woods: a Forest point at (60, 60), a Wetlands point far away.
WD = ss.Woods([(60.0, 60.0, "Forest"), (200.0, 20.0, "Wetlands"), (0, 0, "Plains")])
w_in = WD.setting(60.0, 60.0, 6.0, T)
w_edge = WD.setting(60.0 + 22.0, 60.0, 6.0, T)
w_none = WD.setting(200.0, 190.0, 6.0, T)
check("woods: dense at a forest's heart, none far from every wood",
      w_in["density"] > 0.8 and w_none["density"] == 0.0, f"{w_in} {w_none}")
check("woods: by octant, the wood lies to the WEST of a place on its eastern edge",
      max(range(8), key=lambda k: w_edge["by_octant"][k]) == 6 and w_edge["by_octant"][2] < w_edge["by_octant"][6],
      f"{w_edge}")
check("woods: none on the hill's steep flank is more than on flat ground at the same distance",
      WD.at([60.0], [60.0], T)[0] >= WD.at([60.0], [60.0], None)[0] * 0.9)

st = ss.topographic_setting(150.0, 161.0, 6.0, T, T, RV, WD, None, [], ())
st.update(net)
flags = ss.legacy_flags(st)
check("setting: v1 with every key, JSON-safe",
      st["v"] == 1 and set(st) >= {"map_radius", "coast", "river", "relief", "on_hills", "woods", "open",
                                    "mountains", "roads", "kings_road"}
      and json.loads(json.dumps(st)) == st)
check("legacy flags: derived by the thresholds",
      ss.legacy_flags({"coast": {"dist": 5.9}, "river": {"dist": 6.0, "through": True},
                       "mountains": {"dist": 25.0}, "woods": {"density": 0.3}, "open": True})
      == {"has_sea": True, "has_river": True, "has_mountain": True, "has_forest": True, "has_plains": True}
      and ss.legacy_flags({"coast": {"dist": 6.1}, "river": {"dist": 5.1, "through": False},
                           "mountains": {"dist": 25.1}, "woods": {"density": 0.29}, "open": False})
      == {"has_sea": False, "has_river": False, "has_mountain": False, "has_forest": False, "has_plains": False})
check("tier 3: elevation_type reads on_hills when a setting exists, has_mountain when not",
      ss.elevation_type({"has_mountain": True, "setting": {"on_hills": False}}) == "plains"
      and ss.elevation_type({"has_mountain": False, "setting": {"on_hills": True}}) == "hills"
      and ss.elevation_type({"has_mountain": True}) == "hills" and ss.elevation_type(None) == "plains")

# ---- place siting on the synthetic ground ------------------------------
# A county 40..200 x 20..190 with the hill inside it; the sea is far off (x < 30).
cpoly = box(40, 20, 200, 190)
geo = siting.CountyGeo(cpoly, land_polys=[box(0, 0, 240, 200).difference(cpoly)],
                       river_paths=[[[60, 100], [100, 100], [160, 100]]])
fx, fy = place_siting.site_fortification(geo, T, (110.0, 70.0), "Synth|1", features=[])
check("castle: within 15 of the centroid, on the hill (higher than the ring's median)",
      math.hypot(fx - 110, fy - 70) <= 15.0 + 1e-6 and T.height(fx, fy) > 9.0, f"({fx:.1f},{fy:.1f}) h={T.height(fx, fy):.1f}")
fx2, fy2 = place_siting.site_fortification(siting.CountyGeo(box(100, 100, 108, 108)), T, (104.0, 104.0), "Tiny|1")
check("castle: the centroid when nothing qualifies (a county too small for the insets)",
      (fx2, fy2) == (104.0, 104.0))
roads_p = [[[fx, fy], [fx, 150.0]]]
rivers_p = [[[40.0, fy + 18.0], [200.0, fy + 18.0]]]   # 18 south of the castle: inside its 9.5-25 ring
(tx, ty), tk = place_siting.site_town(geo, T, (fx, fy), "Synth|1", roads_p, rivers_p, [(fx, fy)],
                                      [(fx, fy)], False)
check("town: the bridge where the castle's road crosses the river, 9.5-25 from the castle",
      tk == "bridge" and near(tx, fx, 0.6) and near(ty, fy + 18.0, 0.6)
      and 9.5 - 1e-6 <= math.hypot(tx - fx, ty - fy) <= 25 + 1e-6, f"{tk} ({tx:.1f},{ty:.1f})")
vs = place_siting.site_villages(geo, T, (tx, ty), [(fx, fy)], "Synth|1", 3, roads_p, rivers_p,
                                [(fx, fy), (tx, ty)], forest_pts=[(60.0, 60.0)])
ok_v = len(vs) == 3 and all(10 - 1e-6 <= math.hypot(x - tx, y - ty) <= place_siting.VILLAGE_RING[1] * place_siting.spatial_scale(geo) + 1e-6
                            and math.hypot(x - fx, y - fy) >= 9 - 1e-6
                            and math.hypot(x - 60, y - 60) >= 7 - 1e-6 for (x, y), _k in vs)
sp = [math.hypot(a[0][0] - b[0][0], a[0][1] - b[0][1]) for i, a in enumerate(vs) for b in vs[i + 1:]]
check("villages: three, 10-30*spatial_scale from the town, >= 12 apart, off the castle and the forest's heart",
      ok_v and min(sp) >= 12 - 1e-6, f"{vs}")
small = siting.CountyGeo(box(100, 120, 135, 150))
vs2 = place_siting.site_villages(small, T, (110.0, 125.0), [(102.0, 160.0)], "Small|1", 3, [], [],
                                 [(110.0, 125.0)])
sp2 = [math.hypot(a[0][0] - b[0][0], a[0][1] - b[0][1]) for i, a in enumerate(vs2) for b in vs2[i + 1:]]
check("villages: a small county drops down the spacing ladder (never < 6) or takes fewer",
      len(vs2) >= 1 and (not sp2 or min(sp2) >= 6 - 1e-6), f"{vs2}")
check("siting is keyed: the same inputs give the same places",
      place_siting.site_fortification(geo, T, (110.0, 70.0), "Synth|1") == (fx, fy))
# (user 11-17) a crown_rule 2 forge sites the fort where its castle has ground it can level (fort_level_room)
lx, ly = place_siting.site_fortification(geo, T, (110.0, 70.0), "Synth|1", features=[], level=True)
any_room = any(place_siting.fort_level_room(T, a, b) for a, b in zip(*place_siting.fort_candidates(geo, T, (110.0, 70.0))))
check("castle (crown_rule 2 siting): on a candidate with level room when one exists, else today's spot; keyed",
      (place_siting.fort_level_room(T, lx, ly) if any_room else (lx, ly) == (fx, fy))
      and place_siting.site_fortification(geo, T, (110.0, 70.0), "Synth|1", features=[], level=True) == (lx, ly),
      f"({lx:.1f},{ly:.1f}) any_room={any_room} today ({fx:.1f},{fy:.1f})")

# ===========================================================================
# B. END TO END
# ===========================================================================
print("--- B. end to end: MapGenerator + export_terrain_data + the real POIGenerator ---")
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db.map_generator import MapGenerator  # noqa: E402
from db.export_terrain import export_terrain_data  # noqa: E402
from db.poi_generator import POIGenerator, generate_tier3_layout  # noqa: E402
from scipy import ndimage as ndi  # noqa: E402

TOT = {"places": 0, "sea_tp": 0, "sea_fp": 0, "sea_fn": 0, "kings": 0, "kings_bad": 0, "detailed": 0,
       "detailed_kings": 0}
BAD = {"schema": [], "flags": [], "kings": [], "to_id": [], "json": []}
for seed, n_counties, with_active in ((5, 40, True), (31, 70, False)):
    tag = f"seed{seed}/c{n_counties}"
    with contextlib.redirect_stdout(io.StringIO()):
        mg = MapGenerator(width=1600, height=900, num_counties=n_counties,
                          num_duchies=max(2, n_counties // 10), num_kingdoms=2, seed=seed)
        nodes, edges = mg.generate()
        hf_w = export_terrain_data(mg, nodes, out_dir=os.path.join(WORK, f"setting_terrain_{seed}"))
        _node = {n["id"]: n for n in nodes}
        _seen = set()
        for e in edges:
            if e["type"] == "CONTAINS" and _node[e["from"]]["type"] == "Duchy" \
                    and _node[e["to"]]["type"] == "County" and e["from"] not in _seen:
                _seen.add(e["from"])
                _node[e["to"]]["is_kingdom_capital" if len(_seen) <= 2 else "is_duchy_capital"] = True
        counties = [n for n in nodes if n["type"] == "County"]
        active = {counties[1]["id"]} if with_active else set()
        random.seed(seed)
        # P4c C1: the fort pass must draw no random number: both streams are compared around every call
        _real_fs, _fs_calls = ss.fort_setting, []

        def _watched_fort_setting(*a, **k):
            before = (random.getstate(), np.random.get_state()[1].tobytes(), np.random.get_state()[2:])
            out = _real_fs(*a, **k)
            after = (random.getstate(), np.random.get_state()[1].tobytes(), np.random.get_state()[2:])
            _fs_calls.append(before == after)
            return out
        ss.fort_setting = _watched_fort_setting
        try:
            poi_nodes, poi_edges = POIGenerator(nodes, edges, active_counties=active, heightfield=hf_w).generate()
        finally:
            ss.fort_setting = _real_fs
        TOT["fort_calls"] = TOT.get("fort_calls", 0) + len(_fs_calls)
        TOT["fort_rng_moved"] = TOT.get("fort_rng_moved", 0) + _fs_calls.count(False)
    hfa = np.asarray(hf_w, dtype=np.float64)
    d_w = ndi.distance_transform_edt(hfa > 0)
    by = {n["id"]: n for n in nodes}
    by.update({n["id"]: n for n in poi_nodes})
    cty = {e["to"]: e["from"] for e in poi_edges if e["type"] == "CONTAINS" and by.get(e["from"], {}).get("type") == "County"}
    kings_lines = []
    seen_pair = set()
    for e in poi_edges:
        if e["type"] != "HAS_ROAD" or e.get("travel_cost") != 1:
            continue
        a, b = e["from"], e["to"]
        if by.get(a, {}).get("type") == "Fortification" and by.get(b, {}).get("type") == "Fortification" \
                and cty.get(a) and cty.get(b) and cty[a] != cty[b] and (min(a, b), max(a, b)) not in seen_pair:
            seen_pair.add((min(a, b), max(a, b)))
            kings_lines.append(LineString(json.loads(e["path"])))
    for n in poi_nodes:
        if n["type"] not in ("Settlement", "Village"):
            continue
        TOT["places"] += 1
        b = n.get("blob") or {}
        st = b.get("setting")
        # a new world's record is v 2 (town-layout B2): every v 1 key, plus the plan's inputs
        if not isinstance(st, dict) or st.get("v") != 2 or not {"coast", "river", "roads", "kings_road", "relief",
                                                                  "on_hills", "woods", "open", "mountains",
                                                                  "map_radius", "site", "seat"} <= set(st):
            BAD["schema"].append(f"{tag} {n['name']}")
            continue
        _v2bad = []
        if b.get("layout_version") != 2:
            _v2bad.append("no layout_version 2 stamp")
        for r in st["roads"]:
            if "to_type" not in r or "is_seat_fort" not in r:
                _v2bad.append(f"road {r} lacks to_type/is_seat_fort")
            elif r["is_seat_fort"] and not (b.get("seat") and r["to_type"] == "Fortification"):
                _v2bad.append(f"is_seat_fort on {r} of a {'seat' if b.get('seat') else 'non-seat'}")
            if r.get("inside") and not (0 < float(r.get("dist") or 0) < st["map_radius"]):
                _v2bad.append(f"inside road {r} not inside the disc")
        rv = st.get("river")
        if rv:
            # 362cf168 (PLAN_CT2 R8, 11-18): a rule-2 river (marker "rule": 2) is 10..120 m on RIVER_W2's curve
            # over its atlas `width`; an older record (no marker) keeps the 6..60 m RIVER_W_M line. Either way
            # the stored metres must equal the curve for the stored width (not merely sit in the range).
            _rr = int(rv.get("rule") or 0)
            _lo, _hi = (10.0, 120.0) if _rr >= 2 else (6.0, 60.0)
            if ("width_m" not in rv or not (_lo <= float(rv["width_m"]) <= _hi)
                    # `width` is stored rounded to 0.01 (and width_m to 0.1): the curve is monotonic, so the
                    # stored metres must lie on it between width -/+ 0.005 (0.05 for the metres' own rounding)
                    or not (ss.river_width_m(float(rv["width"]) - 0.005, _rr) - 0.06
                            <= float(rv["width_m"]) <= ss.river_width_m(float(rv["width"]) + 0.005, _rr) + 0.06)):
                _v2bad.append(f"river width_m {rv.get('width_m')} (rule {_rr}, width {rv.get('width')})")
            if (rv.get("bearing_deg") is None) != bool(rv["through"]):
                _v2bad.append(f"river bearing {rv.get('bearing_deg')} through={rv['through']}")
            _al = [c["along"] for c in rv["crossings"] if c.get("main")]
            if any("main" not in c for c in rv["crossings"]) or _al != sorted(_al):
                _v2bad.append(f"crossings not upstream->downstream {rv['crossings']}")
        if _v2bad:
            BAD.setdefault("v2", []).append(f"{tag} {n['name']}: {_v2bad[0]}")
        TOT["seat_forts"] = TOT.get("seat_forts", 0) + sum(1 for r in st["roads"] if r.get("is_seat_fort"))
        TOT["inside_roads"] = TOT.get("inside_roads", 0) + sum(1 for r in st["roads"] if r.get("inside"))
        _vb = n.get("visual_buildings")
        if not _vb or math.hypot(_vb[0][0] - n["x"], _vb[0][1] - n["y"]) > 30:
            BAD.setdefault("v2", []).append(f"{tag} {n['name']}: no plan miniature near the place")
        try:
            json.dumps(b)
        except TypeError as exc:
            BAD["json"].append(f"{tag} {n['name']}: {exc}")
        if {k: b.get(k) for k in ("has_sea", "has_river", "has_mountain", "has_forest", "has_plains")} != ss.legacy_flags(st):
            BAD["flags"].append(f"{tag} {n['name']}")
        dw = float(d_w[min(899, max(0, int(round(n["y"])))), min(1599, max(0, int(round(n["x"]))))])
        truth = dw <= 3.0
        TOT["sea_tp"] += b["has_sea"] and truth
        TOT["sea_fp"] += b["has_sea"] and not truth
        TOT["sea_fn"] += (not b["has_sea"]) and truth
        # the King's Road status, recounted from the real roads
        P = Point(n["x"], n["y"])
        rim = P.buffer(st["map_radius"], 64).exterior
        cnt = 0
        for g in kings_lines:
            if g.distance(P) >= st["map_radius"]:
                continue
            inter = g.intersection(rim)
            pts = [inter] if inter.geom_type == "Point" else [q for q in getattr(inter, "geoms", []) if q.geom_type == "Point"]
            uniq = []
            for q in pts:
                if all(q.distance(u) > 0.3 for u in uniq):
                    uniq.append(q)
            cnt += len(uniq)
        want = "through" if cnt >= 2 else ("ends" if cnt == 1 else None)
        TOT["kings"] += want is not None
        if st["kings_road"] != want:
            TOT["kings_bad"] += 1
            BAD["kings"].append(f"{tag} {n['name']} stored={st['kings_road']} real={want}")
        for r in st["roads"]:
            if r["to_id"] not in by:
                BAD["to_id"].append(f"{tag} {n['name']} -> {r['to_id']}")
        if with_active and cty.get(n["id"]) in active:
            TOT["detailed"] += 1
            lay = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "assets", "tier3", f"{n['id']}_layout.json")
            if os.path.exists(lay):
                L = json.load(open(lay, encoding="utf-8"))
                TOT["detailed_v2"] = TOT.get("detailed_v2", 0) + (L.get("version") == 2)
                TOT["detailed_kings"] += any(r.get("type") == "kings_road" for r in L["roads"]) == (st["kings_road"] is not None)
                TOT["detailed_layout_hills"] = TOT.get("detailed_layout_hills", 0) + (
                    L["elevation_type"] == ("hills" if st["on_hills"] else "plains"))
    # P4c C1: every fort carries a v2 setting over its tier's radius
    for n in poi_nodes:
        if n["type"] != "Fortification":
            continue
        fst = (n.get("blob") or {}).get("setting")
        TOT["forts"] = TOT.get("forts", 0) + 1
        if not isinstance(fst, dict) or fst.get("v") != 2 or not {"coast", "river", "relief", "mountains",
                                                                  "roads", "kings_road", "map_radius"} <= set(fst):
            BAD.setdefault("fort", []).append(f"{tag} {n['name']} no v2 setting")
        elif abs(fst["map_radius"] - (round(ss.estate_m(fst["tier"]) * 0.015 / 2.0, 2)
                                      if int(fst.get("estate_rule") or 0) >= 2
                                      else round(ss.fort_map_radius(fst["tier"]), 2))) > 0.011:
            BAD.setdefault("fort", []).append(f"{tag} {n['name']} radius {fst['map_radius']} tier {fst['tier']}")
        else:
            TOT["forts_river"] = TOT.get("forts_river", 0) + bool(fst["river"])
            TOT["forts_coast"] = TOT.get("forts_coast", 0) + bool(fst["coast"])
            for _k in ("river", "coast", "relief"):
                if fst[_k] and not TOT.get("sample_" + _k):
                    TOT["sample_" + _k] = 1
                    print(f"  sample fort {n['name']} tier {fst['tier']} {_k}: {json.dumps(fst[_k])[:230]}")
    print(f"  {tag}: places so far {TOT['places']}")

print(f"  totals: {TOT}")
check("e2e: every town and village has a v2 setting with every key", TOT["places"] > 100 and not BAD["schema"],
      "; ".join(BAD["schema"][:4]))
check("e2e (v2): the layout_version 2 stamp, to_type / is_seat_fort on every road, the river's width in "
      "metres, its bearing when not through, crossings upstream -> downstream, the plan's county-map miniature",
      not BAD.get("v2"), "; ".join(BAD.get("v2", [])[:4]))
check("e2e (v2): some seat's castle road is flagged, and some road ends inside a map",
      TOT.get("seat_forts", 0) > 0 and TOT.get("inside_roads", 0) > 0, f"{TOT}")
check("e2e (v2): the forge's detailed layouts are layout v2",
      TOT["detailed"] >= 2 and TOT.get("detailed_v2", 0) == TOT["detailed"], f"{TOT}")
check("e2e (P4c C1): every fort of a fresh forge has a v2 setting, its radius matches its tier, and the "
      "river / coast facts are read", TOT.get("forts", 0) > 20 and not BAD.get("fort")
      and TOT.get("forts_river", 0) + TOT.get("forts_coast", 0) > 0, f"{TOT} {BAD.get('fort', [])[:3]}")
check("e2e (P4c C1): no rng drift -- the fort pass moved neither random nor np.random on any call, one call "
      "per fort, so the towns' draws are the same with and without it",
      TOT.get("fort_calls", 0) == TOT.get("forts", -1) and TOT.get("fort_rng_moved", 1) == 0, f"{TOT}")
check("e2e: every blob is JSON-serialisable (no numpy scalars)", not BAD["json"], "; ".join(BAD["json"][:3]))
check("e2e: the has_* flags are legacy_flags(setting)", not BAD["flags"], "; ".join(BAD["flags"][:4]))
prec = TOT["sea_tp"] / max(1, TOT["sea_tp"] + TOT["sea_fp"])
rec = TOT["sea_tp"] / max(1, TOT["sea_tp"] + TOT["sea_fn"])
check("e2e: has_sea against the heightfield's water within 3 (lakes too): recall >= 95%, precision >= 90%",
      TOT["sea_tp"] > 3 and rec >= 0.95 and prec >= 0.90, f"P={prec:.2f} R={rec:.2f} {TOT}")
check("e2e: the stored King's Road is the real roads' own, every place",
      TOT["kings"] > 5 and TOT["kings_bad"] == 0, "; ".join(BAD["kings"][:4]))
check("e2e: every road's to_id is a real node", not BAD["to_id"], "; ".join(BAD["to_id"][:3]))
check("e2e: the deferred tier-3 layouts drew the real King's Road and the place's own ground",
      TOT["detailed"] >= 2 and TOT["detailed_kings"] == TOT["detailed"]
      and TOT.get("detailed_layout_hills", 0) == TOT["detailed"], f"{TOT}")

# The forge's streams: a tier-3 layout no longer hijacks them.
random.seed(4321)
np.random.seed(4321)
want_py, want_np = random.random(), float(np.random.random())
random.seed(4321)
np.random.seed(4321)
with contextlib.redirect_stdout(io.StringIO()):
    lay1 = generate_tier3_layout(812.3, 401.7, "Village", 1.0, False, True, "probe_village", "through", on_hills=True)
got_py, got_np = random.random(), float(np.random.random())
check("rng: a tier-3 layout leaves the caller's random and np.random streams where they were",
      got_py == want_py and got_np == want_np, f"{got_py} vs {want_py}")
with contextlib.redirect_stdout(io.StringIO()):
    lay2 = generate_tier3_layout(812.3, 401.7, "Village", 1.0, False, True, "probe_village", "through", on_hills=True)
check("rng: the same place's layout is drawn the same twice",
      json.dumps(lay1, sort_keys=True) == json.dumps(lay2, sort_keys=True))
check("tier 3: a layout drawn with on_hills is 'hills' and has its King's Road",
      lay1["elevation_type"] == "hills" and any(r["type"] == "kings_road" for r in lay1["roads"]))

# ===========================================================================
# C. READERS
# ===========================================================================
print("--- C. readers ---")
from db import generate_on_demand as god  # noqa: E402


class _Res:
    def __init__(self, row):
        self.row = row
        self.done = False

    def has_next(self):
        return not self.done

    def get_next(self):
        self.done = True
        return self.row


class _Conn:
    def __init__(self, blob):
        self.blob = blob

    def execute(self, q, p=None):
        return _Res(["Dorhaven Town", "Settlement", 500.0, 300.0, 0.4, json.dumps(self.blob)])


calls = []


def _fake_gbb(*a, **k):
    calls.append((a, k))
    return [], [], [], {"buildings": [], "roads": []}


_real = god.generate_blob_and_buildings
god.generate_blob_and_buildings = _fake_gbb
try:
    god._generate_layout_geometry(_Conn({"has_mountain": True, "has_sea": True}), "s_old")
    god._generate_layout_geometry(_Conn({"has_mountain": True, "has_sea": False,
                                         "setting": {"kings_road": "ends", "on_hills": False}}), "s_new")
finally:
    god.generate_blob_and_buildings = _real
old_a, old_k = calls[0]
new_a, new_k = calls[1]
check("on demand: an OLD world's place is laid out exactly as before (no King's Road, on_hills None)",
      old_a[12] is None and old_k.get("on_hills") is None and old_a[7] is True and old_a[8] is True, f"{calls[0]}")
check("on demand: a place with a setting passes its stored King's Road and on_hills",
      new_a[12] == "ends" and new_k.get("on_hills") is False, f"{calls[1]}")

from world_api import _town_blob_fields  # noqa: E402
old_f = _town_blob_fields("Village", json.dumps({"boundary_rings": [], "has_sea": True}))
new_f = _town_blob_fields("Village", json.dumps({"boundary_rings": [], "has_sea": True, "setting": {"v": 1}}))
check("county payload: a member carries `setting` only when it has one (old worlds: no key)",
      "setting" not in old_f and new_f.get("setting") == {"v": 1} and old_f["coastal"] is True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print("  " + f)
    sys.exit(1)
