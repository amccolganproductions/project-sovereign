"""THE ESTATE (PLAN_ESTATES, E1: its ground and its castle's seat).

A LONE fort forged with `estate_rule` >= 2 (settlement_setting.fort_setting, lone=True; ESTATE_RULE 2 since 11-20, so a
world forged before has none) stands on an ESTATE: a village-sized ground (`estate_m`, 600 m at tiers 1-2, 800 m at 3-5) planned
ONCE as a town_plan `_Plan` of kind Town flagged `estate` (castle_site._plan(estate=True): seeded _crc("townplan",
fort), the terrain stages only, its moated sites and spurs seeded by _castle_water / _castle_feature's estate branches).

Its castle's seat is sought over the WHOLE estate inside an edge margin (`margin_m`) by castle_site._seat: the crowns,
brinks, water sites, flat shelves and the seeded sites, scored with the water term (castle_spot.score `water`, user
11-19: "the castle planner IRL would see the water as a prime place for a castle") and the moat by the OR rule
(castle_spot.measure `estate`: water within 40 m of the ring or flat ground). castle_spot.lone_ground reads the same
plan (one seat per house of the pool); castle_site.build cuts the castle's GROUND PACKET (town_plan.castle_ground's
shape, `estate: True`) round the seat, so the castle is read, solved and scened on the estate's own ground.

Pure (no database). E2 runs the plan on (the castle placed, its ways, the grounds); E5 stores it under the fort's id
(`layout_path` / `heightmap_path`).
"""
import copy
import functools
import json
import math
import os
import sys

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

ESTATE_KIND = "estate"
GATE_TURNS = (0.0, 45.0, -45.0, 90.0, -90.0, 135.0, -135.0, 180.0)   # (plan: a castle turned so its gate faces land)
EDGE_PAD_M = 20.0        # the margin's slack past the castle's widest grounds and its lots' spread


def marked(setting, joint=None):
    """An estate fort: estate_rule >= 2 with its side stamped, crown_rule >= 2 (E1 review: ONE gate - lone_ground reads
    the estate's seats at crown_rule 2, and assemble's crown-off retry builds the castle as a plain lone one), and no
    town joint (a seat castle is its town's)."""
    return (isinstance(setting, dict) and int(setting.get("estate_rule") or 0) >= 2 and bool(setting.get("estate_m"))
            and int(setting.get("crown_rule") or 0) >= 2 and not (isinstance(joint, dict) and joint.get("centre")))


def estate_id(fort_id):
    return f"est_{fort_id}"


def layout_path(fort_id):
    from db import world_paths
    return os.path.join(world_paths.tier3_dir(), f"{estate_id(fort_id)}.json")


def heightmap_path(fort_id):
    from db import world_paths
    return os.path.join(world_paths.tier3_dir(), f"{estate_id(fort_id)}_heightmap.bin")


def ceiling_m(tier):
    """The tier's widest castle grounds (settlement_setting.FORT_GROUNDS_BY_TIER)."""
    from db.settlement_setting import FORT_GROUNDS_BY_TIER
    return float(FORT_GROUNDS_BY_TIER[max(1, min(5, int(tier)))])


def margin_m(tier):
    """The seat keeps this far inside the estate's edge: half the tier's widest grounds + the lots' spread + slack."""
    from db.town_castle import LOT_SPREAD_M
    return ceiling_m(tier) / 2.0 + LOT_SPREAD_M + EDGE_PAD_M


def _key(setting):
    return json.dumps({k: v for k, v in setting.items() if k != "crown_reach"}, sort_keys=True)


@functools.lru_cache(maxsize=8)
def _ground_base(fort_id, st_json):
    from db import castle_site as cs
    from db import town_plan as tp
    st = json.loads(st_json)
    P = cs._plan(fort_id, st, float(st["estate_m"]), estate=True)
    P.hf_m = (P.heightfield() * tp.HEIGHT_SCALE).astype(np.float32)
    return P


@functools.lru_cache(maxsize=8)
def _ground(fort_id, st_json):
    st = json.loads(st_json)
    P = copy.deepcopy(_ground_base(fort_id, json.dumps({k: v for k, v in st.items() if k != "estate_mill"}, sort_keys=True)))
    if "estate_mill" in st: P.st["estate_mill"] = st["estate_mill"]
    return P


def ground(fort_id, setting):
    """The estate's ONE plan (terrain stages; hf_m its heightfield in metres, 1 m): a COPY of the cached plan (E1 review:
    a caller running later stages on it never changes the seat search's). Keyed on the whole setting, its tier too."""
    return copy.deepcopy(_ground(str(fort_id), _key(setting)))


@functools.lru_cache(maxsize=64)
def _seat(fort_id, st_json, foot, tier=None):
    from db import castle_site as cs
    P = _ground(fort_id, st_json)
    st = json.loads(st_json)
    kc, row = cs._seat(P, None, cs.CROWN_REACH, foot, int(tier if tier is not None else (st.get("tier") or 1)), fort_id, shelves=True)
    return (P.C.copy() if kc is None else np.asarray(kc[0], dtype=float)), row


def seat(fort_id, setting, foot=None, tier=None):
    """The castle's seat on the estate for a house `foot` (w, l; None: the tier's smallest) -> (K, row): castle_site.
    _seat's best qualifying place (row['reject'] None), else its fall-back (the centre, with its reject)."""
    K, row = _seat(str(fort_id), _key(setting), None if foot is None else (float(foot[0]), float(foot[1])), None if tier is None else int(tier))
    return K.copy(), copy.deepcopy(row)


def packet(fort_id, setting, foot=None, at=None, tier=None):
    """The castle's GROUND PACKET on the estate (town_plan.castle_ground's shape; castle_site's lone-packet branch reads
    it): the estate's natural ground cut round the seat (`at`: a seat already chosen, its k), the rasters as the seat
    search read them, the water whole, `toward_deg` the seat's approach (toward its road in), `estate` True."""
    from db import town_plan as tp
    from db import castle_spot as sp
    P = _ground(str(fort_id), _key(setting))
    tier = int(tier if tier is not None else (setting.get("tier") or 1))
    if at is not None:
        # (E1 review) a seat already chosen: its row is the house's whose seat it is (the given foot first, then the
        # pool's houses as castle_spot.lone_ground seeks them), else none measured
        K, row = np.asarray(at, dtype=float), {"source": "estate"}
        for f in [foot] + [sp.ARCH_ROOM[a] for a in sorted(sp.pool(tier) + (list(sp.BORROW) if tier == 2 else []))]:
            got = seat(fort_id, setting, f, tier=tier)
            if np.allclose(got[0], K, atol=0.05):
                row = got[1]
                break
    else:
        K, row = seat(fort_id, setting, foot, tier=tier)
    r = 0.75 * ceiling_m(tier) + tp.CASTLE_GROUND_PAD_M
    x0, z0 = (max(0, int(math.floor(K[i] - r))) for i in (0, 1))
    x1, z1 = (min(P.size, int(math.ceil(K[i] + r)) + 1) for i in (0, 1))
    c = P.c
    j0, i0 = max(0, int(math.floor(x0 / c))), max(0, int(math.floor(z0 / c)))
    j1, i1 = min(P.n, int(math.ceil(x1 / c)) + 1), min(P.n, int(math.ceil(z1 / c)) + 1)
    ras = {k: np.ascontiguousarray(getattr(P, k)[i0:i1, j0:j1]) for k in ("h_land", "grade_land", "wet", "stream_cells", "scarp")}
    rv = None
    if P.river:
        rv = {k: v for k, v in P.river.items() if k in ("line", "W", "cum", "levels", "flow", "form", "through")}
        rv["line"] = [[float(q[0]), float(q[1])] for q in P.river["line"]]
    own = [q for q in P.entries if P.river is None or q.get("bank", 0) == P.bank_side(K)] or P.entries
    e = max(own, key=lambda e: (tp.CLASS_RANK.get(e["cls"], 0), -float(e["bearing"])))      # (its own bank's road)
    toward = row.get("approach_deg")
    toward = float(toward) if toward is not None else float(tp._brg(*(P._rim(e["bearing"]) - K)))
    spot = {k: row.get(k) for k in ("k", "source", "kind", "score", "cliff_deg", "water_deg", "approach_deg", "moat",
                                    "reject", "water_m", "feed")}
    return {"v": 1, "estate": True, "town_id": str(fort_id), "k": [float(K[0]), float(K[1])], "c": float(c),
            "origin": [x0, z0], "hf": np.ascontiguousarray(P.hf_m[z0:z1, x0:x1]), "g_origin": [j0 * c, i0 * c],
            "rasters": ras, "water_all": P.water_all, "river_poly": P.river_poly, "sea": P.sea,
            "scarp_poly": getattr(P, "scarp_poly", None), "streams": P.streams, "river": rv,
            "coast_kind": (P.coast or {}).get("kind"), "landform": P.landform, "spot": spot, "toward_deg": toward,
            "estate_m": int(P.size)}


def plan(fort_id, setting, cplan, fit, heightfield=False, places=None, hamlet_keep=None):
    """(PLAN_ESTATES E2) The ESTATE LAYOUT with no town: the estate's one plan (`ground`) run on through the town
    planner's castle pass - the castle placed at its solved seat (cplan's site.ground k: the house solved on this very
    ground) and its house and moat laid (town_castle.lay_castle: wet where the estate's water can feed it), the roads
    in from the rim to its gate (estate_ways), its lots and ways (lay_grounds, as a castle apart), its floor (lay_floor,
    in output). `fit` the house's fit (town_castle.fit_house(..., 2, {"stand": "estate"})). Pure. -> the layout (kind
    `estate`, estate metres; the castle its features[kind=castle], in the town castle feature's shape: castle_fit.
    town_stash reads it), and with heightfield=True (layout, heightfield) - the estate's ground with the castle's floor
    laid in, elsewhere the packet's natural ground exactly. Raises when cplan is no estate castle's or fit has no house."""
    g = ((cplan or {}).get("site") or {}).get("ground") or {}
    if not (g.get("estate") and g.get("k") is not None and isinstance(fit, dict) and fit.get("house")
            and fit.get("reserve") and not fit.get("skipped")):
        raise ValueError("estate.plan: not an estate castle's solved plan with its house")
    P0 = None
    for t in GATE_TURNS:     # (review B5) a gate facing its water is turned, the least turn first, to a dry approach
        P = ground(fort_id, setting)
        P.plots, P.buildings, P.unplaced = [], [], []
        P.place_estate_castle(dict(fit, turn_deg=(float(fit.get("turn_deg") or 0.0) + t) % 360.0) if t else fit, g["k"])
        P0 = P0 or P
        if P._estate_stem() is not None:
            if t:
                P.notes.append("estate: the gate faced its water: the castle turned %+.0f deg to face its road" % t)
            break
    else:
        P = P0
    P.estate_ways()
    P.network(P.lines)
    from db import town_castle
    town_castle._leat_route(P)    # (E2b: its leats along the ground, off the roads now laid, crossing them square)
    try:
        town_castle.lay_grounds(P)
    except Exception as exc:      # (as _plan_pass: the grounds never cost the plan; the feature goes without them)
        P.castle.pop("grounds", None)
        P.notes.append("castle grounds failed: %s: %s" % (type(exc).__name__, exc))
    town_castle._leat_way(P)      # (review B3: the roads and the castle's own tracks, all laid now, over a leat by a culvert)
    lay = P.output()
    lay.update(kind=ESTATE_KIND, name=estate_id(fort_id), fort_id=str(fort_id), estate_m=int(P.size))
    mw = town_castle._mill_works(P)      # (estates-int glue: E7's mill into dress's shared keep-out, and the wheel the
    if mw is not None and mw.geom_type == "Polygon":   # hamlet reads, E8b's lay['mill'] - no field, wood, pond on its races)
        rec = P.st["estate_mill"]
        cx, cz = float(P.C[0]), float(P.C[1])
        lay["mill"] = {"x": round(cx + float(rec["dx_m"]), 2), "z": round(cz + float(rec["dy_m"]), 2)}
        # (estates-scene2) the works the estate scene draws, in estate metres: the head race (bank first, wheel last) at
        # its levels [head, wheel], the tail race [wheel, its return] (`fall` head water to tail water), the water's
        # width and its downstream bearing
        lay["mill"].update(mode=str(rec.get("mode") or "undershot"), w=float(rec.get("river_w_m") or 0.0),
                           fall=float(rec.get("fall_m") or 0.0), flow_deg=float(rec.get("flow_deg") or 0.0), levels=[float(v) for v in rec.get("leat_levels") or []],
                           **{k: rec[k] for k in ("mill_id", "point_id") if rec.get(k)},
                           **{k: [[round(cx + a, 2), round(cz + b, 2)] for a, b in rec.get(k) or []] for k in ("leat", "tail")})
        lay["reserved"] = list(lay.get("reserved") or []) + [
            {"kind": "mill", "poly": [[round(x, 2), round(z, 2)] for x, z in mw.exterior.coords]}]
    hf = P.heightfield()
    dress(lay, setting, hf * tp_height_scale(), house=P.castle.get("house"), places=places, hamlet_keep=hamlet_keep)
    carve(hf, lay, tp_height_scale())       # (E4a: `places` the real quarries for extras; the ponds' bowls dug)
    return (lay, hf) if heightfield else lay


def tp_height_scale():
    from db import town_plan as tp
    return tp.HEIGHT_SCALE


def dress(lay, setting, hf_m, house=None, places=None, hamlet_keep=None):
    """(PLAN_ESTATES E3) The estate's palisade, fields and woods, written into its layout. The PALISADE where the castle
    has no stone curtain (feature `walled` False): palisade.for_town as an unwalled town castle's (no town wall; the
    keep - `house`, the placed house's massing - inside the ward), the line on the ditch's inner lip, its lots' gardens
    cut to fit -> feature `palisade`, worked out once here and served as it is (world_api._with_palisade).
    The ground's `fields` / `woods` (town_plan.ground_out about the castle) are cut off the moat, the leat, the ways, the
    palisade, the lots and the water; `pasture` and the `orchard` the estate's own (_farm); the woods' edges grown
    (_ragged), never over a field; `stands` and `hedges` (settlement_dress.town_stands, seeded by the fort's id the
    estate is served under) the woods and the fields' trees. A plan with no castle feature gets nothing."""
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import unary_union
    from db import palisade, settlement_dress as sd, town_plan as tp
    cf = next((f for f in lay.get("features") or [] if f.get("kind") == "castle"), None)
    if cf is None:
        return lay
    if cf.get("walled") is False:
        got = {}
        try:
            runs, _ = palisade.for_town({**lay, "features": [{**cf, "keep": _house_keep(house)}]}, got)
        except Exception as exc:      # (the palisade never costs the plan)
            runs = None
            lay["notes"].append("estate palisade failed: %s: %s" % (type(exc).__name__, exc))
        if runs:
            cf["palisade"] = runs
            cf.update(got)
    # the keep-out: what no field or wood stands on (a closed palisade's closing leg too; a dropped garden is none)
    ch = (cf.get("moat") or {}).get("channel_to_river") or {} if isinstance(cf.get("moat"), dict) else {}
    ln = [LineString(c["line"]).buffer(float(c.get("w") or 3.0) / 2.0 + 6.0)
          for c in (ch.get(k) for k in ("feed", "overflow")) if c and len(c.get("line") or ()) > 1]
    ln += [LineString(run_pts(r)).buffer(6.0) for r in cf.get("palisade") or [] if len(r.get("pts") or ()) > 1]
    n_way0 = len(ln)
    ln += [LineString(w["pts"]).buffer(tp.ROAD_HW.get(w.get("kind"), 2.6) + 6.0) for w in cf.get("ways") or []
           if len(w.get("pts") or ()) > 1]
    ln += [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).buffer(float(r.get("width") or 5.4) / 2.0 + 3.0)
           for r in lay.get("roads") or [] if r.get("type") not in ("bridge", "ford", "ferry")]
    n_way1 = len(ln)
    ln += [Polygon(g[0], g[1:]).buffer(6.0) for g in cf.get("moat_band") or []]
    ln += [Polygon(g[0], g[1:]).buffer(2.0) for g in cf.get("ward") or []]
    ln += [Polygon(l["footprint"]).buffer(4.0) for l in cf.get("lots") or []
           if len(l.get("footprint") or ()) >= 3 and not l.get("dropped")]
    wt = lay.get("water") or {}      # (the ragged woods' edges stay off the water too)
    if (wt.get("river") or {}).get("line"):
        ln.append(LineString(wt["river"]["line"]).buffer(float(wt["river"].get("width") or 8) / 2.0 + 3.0))
    ln += [LineString(q["line"]).buffer(float(q.get("width") or 2) / 2.0 + 3.0) for q in wt.get("streams") or []
           if len(q.get("line") or ()) > 1]
    if (wt.get("coast") or {}).get("poly"):
        ln.append(Polygon(wt["coast"]["poly"]).buffer(3.0))
    if hamlet_keep:
        lay["reserved"] = list(lay.get("reserved") or []) + [{"kind": "hamlet_standing", "poly": fp} for fp in hamlet_keep if len(fp) >= 3]
    ln += [Polygon(q["poly"]).buffer(3.0) for q in lay.get("reserved") or [] if len(q.get("poly") or ()) >= 3]   # (E4a's)
    keep = unary_union([g.buffer(0) for g in ln])
    hard = unary_union([g.buffer(0) for g in ln[:n_way0] + ln[n_way1:]])      # (the keep-out without the ways: the lane joins one)
    if _mill_of(lay):      # (E8b review) the mill's own ground kept from the cottages, whether or not E7 reserved it
        hard = hard.union(Point(_mill_of(lay)["x"], _mill_of(lay)["z"]).buffer(12.0))
    ward = unary_union([Polygon(g[0]).buffer(0) for g in cf.get("ward") or []]) if cf.get("ward") else Point(cf["x"], cf["z"])
    S, key = float(lay["size"]), str(lay.get("fort_id") or lay["name"])
    src = (lay.get("ground") or {}).get("patches") or []
    patches = [p for p in src if p["kind"] not in ("fields", "woods")]
    un = lambda k: unary_union([Polygon(p["poly"]).buffer(0) for p in src if p["kind"] == k] + [Polygon()])  # noqa: E731
    strip = next((p["strip_deg"] for p in src if p.get("strip_deg") is not None), 0.0)
    farm = _farm(un("fields").difference(keep), ward, wt, hf_m, setting, key, strip)
    for kind, g in farm:
        for q in tp._no_holes(g):      # (a patch is one plain ring: a hole would be painted over - one left, none)
            if q.area > (600 if kind == "orchard" else 2500) and not q.interiors:
                patches.append({"kind": kind, "poly": _ring(q), **({"strip_deg": strip} if kind == "fields" else {})})
    # (review B4) the woods grown past their wedges' straight edges, THEN cut: off the keep-outs, every field, pasture
    # and orchard, and a cliff they did not already hold; a sliver opened away
    wd0, scarp = un("woods"), un("scarp")
    wd = unary_union([_ragged(g, lay["name"], S) for g in _polys(wd0)] + [Polygon()]).intersection(box(0, 0, S, S))
    wd = wd.difference(unary_union([keep, scarp.difference(wd0)] + [g for _, g in farm]))
    for q in tp._no_holes(wd.buffer(-2.0).buffer(2.0).intersection(wd)):
        if q.area > 900 and not q.interiors:
            patches.append({"kind": "woods", "poly": _ring(q)})
    ham = hamlet(lay, setting, hf_m, hard, cf, patches, ward)      # (E8b) a few cottages by the fields
    seen = lay
    if ham:
        ham["estate_m"] = int(lay["size"])
        lay["hamlet"] = ham
        lay["reserved"] = list(lay.get("reserved") or []) + [{"kind": "hamlet", "poly": ham["reserved"]}]
        cut = Polygon(ham["reserved"]).buffer(0)
        patches = _cut_patches(patches, cut)
        lay["roads"] = list(lay.get("roads") or []) + ham["road_segs"]      # (the lane in the walk graph, a track)
        seen = {**lay, "plots": list(lay.get("plots") or []) + [{"poly": q} for q in ham["plots"]]}
    lay["ground"] = {**(lay.get("ground") or {}), "patches": patches}
    hedges = []
    lay["stands"] = sd.town_stands(key, setting, seen, "Hills" if (setting or {}).get("on_hills") else "Plains",
                                   hf_m, hedges)
    lay["hedges"] = hedges
    extras(lay, setting, hf_m, places)       # (E4a) fishponds, deer park, dovecote, a real quarry: lay['reserved']
    return lay


def run_pts(r):
    """A palisade run's points, a closed ring's first repeated at its end (palisade.line serves a ring open)."""
    p = [tuple(q) for q in r.get("pts") or []]
    return p + p[:1] if r.get("closed") and len(p) > 2 else p


def _ring(g):
    return [[round(x, 2), round(z, 2)] for x, z in g.exterior.coords]


def _house_keep(house):
    """(review B1) The placed house as palisade._keep reads a keep: its massing's least box (estate metres), else {}."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    ms = [Polygon(m["poly"]).buffer(0) for m in (house or {}).get("massing") or [] if len(m.get("poly") or ()) >= 3]
    if not ms:
        return {}
    (ax, az), (bx, bz), (cx, cz) = list(unary_union(ms).minimum_rotated_rectangle.exterior.coords)[:3]
    return {"x": (ax + cx) / 2.0, "z": (az + cz) / 2.0, "w": math.hypot(bx - ax, bz - az),
            "l": math.hypot(cx - bx, cz - bz), "angle": math.degrees(math.atan2(bz - az, bx - ax))}


def _farm(fields, ward, wt, hf_m, setting, key, strip):
    """(PLAN_ESTATES E3; review: ground, not a template) The fields shared out by the estate's own keyed draws: PASTURE
    where its ground is steep, low, by water or far from the house - each estate weighing those its own way and grazing
    its own share of its ground - and an ORCHARD where the estate keeps one (likelier the higher its tier): a close of a
    drawn size and turn on gentle, dry, sunward ground (z runs south), most near the house, some out in the fields.
    -> [(kind, geometry)], fields last."""
    import hashlib
    import shapely
    from shapely.affinity import rotate
    from shapely.geometry import LineString, Polygon, box
    from shapely.ops import unary_union
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(("farm:" + key).encode()).digest()[:8], "little"))
    C = 16.0
    if fields.is_empty:
        return []
    x0, z0, x1, z1 = fields.bounds
    X, Z = np.meshgrid(np.arange(x0 + C / 2, x1, C), np.arange(z0 + C / 2, z1, C))
    inn = shapely.contains_xy(fields, X, Z)
    if inn.sum() < 4:
        return [("fields", fields)]
    hs = np.asarray(hf_m, float)
    gz, gx = np.gradient(hs)
    iz, ix = np.clip(Z[inn].astype(int), 0, hs.shape[0] - 1), np.clip(X[inn].astype(int), 0, hs.shape[1] - 1)
    h, sl, sun = hs[iz, ix], np.hypot(gx, gz)[iz, ix], -gz[iz, ix]
    wl = [LineString(q["line"]) for q in [wt.get("river") or {}] + list(wt.get("streams") or []) if len(q.get("line") or ()) > 1]
    wl += [Polygon(wt["coast"]["poly"]).buffer(0)] if len((wt.get("coast") or {}).get("poly") or ()) >= 3 else []
    pts = shapely.points(X[inn], Z[inn])
    dh = shapely.distance(ward, pts)
    dw = shapely.distance(unary_union(wl), pts) if wl else np.full(len(pts), 1e9)
    n01 = lambda a: (a - a.min()) / (np.ptp(a) or 1.0)       # noqa: E731
    w = rng.uniform(0.2, 1.0, 4)
    sc = w[0] * n01(sl) + w[1] * (1.0 - n01(h)) + w[2] * np.exp(-dw / 80.0) + w[3] * n01(dh) + rng.normal(0, 0.12, len(pts))
    take = sc >= np.quantile(sc, 1.0 - rng.uniform(0.12, 0.45))
    graze = unary_union([box(x - C / 2, z - C / 2, x + C / 2, z + C / 2) for x, z in zip(X[inn][take], Z[inn][take])])
    graze = graze.buffer(7.0, quad_segs=4).buffer(-9.0, quad_segs=4).simplify(2.0).intersection(fields)
    graze = unary_union([q for q in _polys(graze) if q.area > 2500] + [Polygon()])
    out, fields = [("pasture", graze)], fields.difference(graze)
    if rng.random() < 0.3 + 0.2 * int((setting or {}).get("tier") or 2):
        far = rng.uniform(90.0, 320.0) if rng.random() < 0.35 else rng.uniform(35.0, 110.0)
        ok = (dh < far) & (sl < 0.15) & shapely.contains_xy(fields.buffer(-10.0), X[inn], Z[inn])
        if ok.any():
            o = n01(sun) * rng.uniform(0.3, 1.0) + 0.5 * n01(h) - n01(sl) - dh / far + rng.normal(0, 0.3, len(pts))
            k = int(np.argmax(np.where(ok, o, -1e9)))
            x, z, a, b = X[inn][k], Z[inn][k], rng.uniform(26.0, 62.0), rng.uniform(20.0, 46.0)
            g = rotate(box(x - a / 2, z - b / 2, x + a / 2, z + b / 2), strip + rng.choice([0.0, 90.0]) + rng.normal(0, 8))
            g = _polys(g.intersection(fields).buffer(-3.0).buffer(3.0).intersection(fields))
            g = max(g, key=lambda q: q.area) if g else None
            if g is not None and g.area > 600:
                out.append(("orchard", g))
                fields = fields.difference(g.buffer(1.0))
    return out + [("fields", fields)]


POND_HEAD_M = 0.15       # (E4a) a fishpond's water this under its feed's take-off at least (and over its outfall's)
POND_FREEBOARD_M = 0.3   # ... this under the lowest ground round it (it holds: never a puddle on a slope)
POND_BANK_MAX_M = 3.3    # ... that ground nowhere more than this over its water: a pond terraced into a valley side is dug
#                          no deeper than the estate moat may be (user decision 3: 1.3 m + 2 m of dig)
POND_DEPTH_M = 1.2       # ... its body this deep (the bed shelving to it from the shore)
BANK_EASE_M = 8.0        # ... its bank laid back this far out of its shore (carve; scene2 review)
POND_CUT_MAX_M = 2.0     # ... its feed's and outfall's water at most this under the ground along them (an estate leat's
#                          town_castle.ESTATE_LEAT_CUT_M: no cutting through a ridge; the bed 0.5 m under that)
STREAM_WATER_M = 0.3     # a stream's water stands this over its (carved) bed on its centreline: the client's own reading
#                          (fromSettlement.ts townWater: hf.sample + 0.3; the server serves streams no level)
EXTRA_TAG = ("fishponds", "deer_park", "dovecote", "quarry")


def _extra_keep(lay, cf):
    """(E4a) What no extra stands on: `hard` (the ward, the castle, the moat band, the lots, the ways and roads, the
    palisade, and lay['reserved'] - the keep-out list shared with the hamlet, E8b) and `wet` (the river, the streams,
    the sea, the moat's leats), with E3's margins."""
    from db import town_plan as tp
    ch = ((cf.get("moat") or {}).get("channel_to_river") or {}) if isinstance(cf.get("moat"), dict) else {}
    h = [Polygon(g[0], g[1:]).buffer(6.0) for g in cf.get("moat_band") or []] + [Polygon(cf["poly"]).buffer(4.0)]
    h += [Polygon(g[0]).buffer(4.0) for g in cf.get("ward") or []] + [Polygon(r["poly"]).buffer(4.0) for r in   # (never
          lay.get("reserved") or [] if r.get("kind") not in EXTRA_TAG and len(r.get("poly") or ()) >= 3]   # its own: rerun)
    h += [Polygon(l["footprint"]).buffer(5.0) for l in cf.get("lots") or [] if len(l.get("footprint") or ()) >= 3 and not l.get("dropped")]
    h += [LineString(w["pts"]).buffer(tp.ROAD_HW.get(w.get("kind"), float(w.get("width") or 3.0) / 2.0) + 4.0) for w in cf.get("ways") or []
          if len(w.get("pts") or ()) > 1] + [LineString(run_pts(r)).buffer(3.0) for r in cf.get("palisade") or [] if len(r.get("pts") or ()) > 1]
    h += [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).buffer(float(r.get("width") or 5.4) / 2.0 + 4.0)
          for r in lay.get("roads") or []]
    wt = lay.get("water") or {}
    w = [LineString(q).buffer(6.0) for q in [(ch.get(k) or {}).get("line") or [] for k in ("feed", "overflow")] if len(q) > 1]
    w += [LineString(q["line"]).buffer(float(q.get("width") or 2) / 2.0 + 5.0) for q in ([wt["river"]] if (wt.get(
        "river") or {}).get("line") else []) + list(wt.get("streams") or []) if len(q.get("line") or ()) > 1]
    w += [Polygon(wt["coast"]["poly"]).buffer(8.0)] if (wt.get("coast") or {}).get("poly") else []
    return unary_union([g.buffer(0) for g in h]), unary_union([g.buffer(0) for g in w] + [Polygon()])


def _hs(hf_m, pts):
    from scipy import ndimage
    a = np.asarray(pts, dtype=float).reshape(-1, 2)
    return ndimage.map_coordinates(hf_m, [a[:, 1], a[:, 0]], order=1, mode="nearest")


def _brg(dx, dz):
    """town_plan._brg's compass bearing (0 = -z north, 90 = +x east), as the client reads every bearing."""
    return math.degrees(math.atan2(dx, -dz)) % 360.0


def _r2(coords):
    return [[round(float(x), 2), round(float(z), 2)] for x, z in coords]


def _fits(g, pp, keep_share=0.75, orchard=False):
    """A footprint `g` (with its margin) may take a field's corner, never cut a field badly: every field or pasture it
    touches keeps `keep_share` of its area in one piece; a wood it may not enter, nor an orchard unless `orchard` (the
    dovecote: the orchard then keeps 75% and 600 m2 in one piece)."""
    for p in pp:
        if p["kind"] in ("fields", "pasture", "orchard", "woods") and p["_g"].intersects(g):
            rest, o = _polys(p["_g"].difference(g)), p["kind"] == "orchard"
            if p["kind"] == "woods" or (o and not orchard) or not rest or max(r.area for r in rest) < (
                    max(600.0, 0.75 * p["_g"].area) if o else max(2500.0, keep_share * p["_g"].area)):
                return False
    return True


def _sources(lay, cf, hf_m):
    """The waters a fishpond may be fed from, each (kind, LineString run downhill, levels along it, width): the moat's
    OVERFLOW leat (its water below the moat's), the streams (review B2: their water the one the client draws, the drawn
    ground on the centreline + STREAM_WATER_M - never the carved bed) and the river (its served levels); which way is
    downhill read off the whole run (a fit), never its two ends (a stream's end may sit on the map edge's uncarved rim)."""
    from db.town_castle import _stream_levels
    ov = ((((cf.get("moat") or {}).get("channel_to_river") or {}).get("overflow") or {}) if isinstance(cf.get("moat"), dict) else {})
    out, ol = [], np.asarray(ov.get("line") or [], dtype=float)
    if len(ol) > 1 and len(ov.get("levels") or ()) == 2:     # (estates-int3: a routed overflow is E2b-fix's POLYLINE -
        oln = LineString(ol)
        pts = [oln.interpolate(oln.length * i / max(1, int(math.ceil(oln.length)))).coords[0] for i in range(max(1, int(math.ceil(oln.length))) + 1)]
        a, b = (float(v) for v in ov["levels"])
        out.append(("overflow", LineString(pts), list(np.maximum(b, np.minimum(np.linspace(a, b, len(pts)), np.minimum.accumulate(_hs(hf_m, pts) - 0.15)))), float(ov.get("w") or 2.0)))
    wt = lay.get("water") or {}
    for kind, q in [("river", wt["river"])] * bool((wt.get("river") or {}).get("line")) + [("stream", s) for s in wt.get("streams") or []]:
        ln = np.asarray(q["line"], dtype=float)
        if len(ln) > 1:
            cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(ln, axis=0).T))])
            lv = np.asarray(q["levels"], dtype=float) if kind == "river" and len(q.get("levels") or ()) == len(ln) \
                else _stream_levels(hf_m, LineString(ln), float(q.get("width") or 2.0), cum)
            ln, lv = (ln[::-1], lv[::-1]) if len(ln) > 2 and np.polyfit(cum, lv, 1)[0] > 0 or len(ln) == 2 and lv[0] < lv[-1] \
                else (ln, lv)
            out.append((kind, LineString(ln), list(lv), float(q.get("width") or 2.0)))
    return out


def _cut_ok(hf_m, ln, w0, w1, head):
    """A pond's feed or outfall cut, its water falling w0 -> w1 along `ln` (run from its water's bank: `head` 0, its
    start; 1, its end): never carried over the drawn ground (0.2 m) nor more than POND_CUT_MAX_M under it, read every
    metre past its head's first 2 m (review B1: the head in the water's carve, rasterised ~1.2 m past the bank, as
    town_castle._leat_clear reads a leat)."""
    f = np.linspace(0.0, 1.0, max(2, int(ln.length) + 1))
    f = f[(f if head == 0 else 1.0 - f) * ln.length >= 2.0]
    if not len(f):
        return True
    (ax, az), (bx, bz) = ln.coords[0], ln.coords[-1]
    wl = w0 + (w1 - w0) * f
    cx, cz, L = ax + (bx - ax) * f, az + (bz - az) * f, math.hypot(bx - ax, bz - az) or 1.0
    nx, nz = -(bz - az) / L * 2.1, (bx - ax) / L * 2.1
    h0, hb = _hs(hf_m, np.stack([cx, cz], axis=1)), np.minimum(_hs(hf_m, np.stack([cx + nx, cz + nz], axis=1)), _hs(hf_m, np.stack([cx - nx, cz - nz], axis=1)))
    return bool((np.minimum(h0, hb) >= wl - 0.2).all() and (h0 - wl <= POND_CUT_MAX_M).all())


def _fishponds(lay, cf, hf_m, hard, wet, rng, tier, pp):
    """Stew ponds beside a water below the moat: rounded oblongs along it, each FED by a cut from it upstream (within
    160 m: a leat along the valley side; its water POND_HEAD_M + 1/500 under the take-off), drained by another back to it
    downstream (POND_HEAD_M under), level, POND_FREEBOARD_M under the lowest ground round it and that ground at most
    POND_BANK_MAX_M over it; under the moat's water where the moat is wet; off the keep-outs, the cuts off them and off
    every patch and other water (POND_CUT_MAX_M deep at most), taking no field badly. 1-2 ponds (tier 1), 1-3 (tier
    2), 2-4 (3-5): a chain on one water, no pond or cut on another's."""
    mo = cf.get("moat") if isinstance(cf.get("moat"), dict) else {}
    tops = [float(p["level"]) for p in mo.get("pounds") or [] if not p.get("dry")] + (
        [float(mo["grade"])] if mo.get("grade") is not None else [])       # (review: a 0.0 grade is a grade)
    top = min(tops) if mo.get("wet") and tops else None
    ward = _ward_of(cf)
    # (review B4) the cuts: off every keep-out, every field, pasture, orchard and wood (1 m: no crop on a cut)
    hard_c = unary_union([hard] + [p["_g"].buffer(1.0) for p in pp if p["kind"] in ("fields", "pasture", "orchard", "woods")])
    shapely.prepare(hard_c)
    n_want, cands, rim = rng.choice({1: (1, 2), 2: (1, 2, 3)}.get(tier, (2, 3, 4))), [], box(8, 8, lay["size"] - 8, lay["size"] - 8)
    wt, ch = lay.get("water") or {}, (mo.get("channel_to_river") or {})
    raw = unary_union([LineString(q["line"]).buffer(float(q.get("width") or 2) / 2.0) for q in ([wt["river"]] if (wt.get(
        "river") or {}).get("line") else []) + list(wt.get("streams") or []) if len(q.get("line") or ()) > 1] + [LineString(
            q).buffer(1.0) for q in [(ch.get(k) or {}).get("line") or [] for k in ("feed", "overflow")] if len(q) > 1] + (
        [Polygon(wt["coast"]["poly"]).buffer(0)] if (wt.get("coast") or {}).get("poly") else []) + [Polygon()])
    for kind, ln, lv, wd in _sources(lay, cf, hf_m):
        cum = [0.0] + list(np.cumsum([math.dist(a, b) for a, b in zip(ln.coords[:-1], ln.coords[1:])]))
        lvl = lambda t: float(np.interp(t, cum, lv))       # noqa: E731
        src = ln.buffer(wd / 2.0)          # (its channel: a cut runs from its bank, review B1)
        near = src.buffer(5.5)             # (its own wet margin: the cut's to cross; any other water it may not -
        oth = raw.difference(src.buffer(0.01))     # not even within that margin: a stream's mouth on the sea)

        def cut(p_, q_):      # the dry run bank -> pond and the water at its bank (None: it crosses water again)
            d_ = LineString([p_, q_]).difference(src)
            if d_.geom_type != "LineString" or d_.is_empty or d_.length < 1.0:
                return None, None
            hd = min((d_.coords[0], d_.coords[-1]), key=lambda c_: math.dist(c_, p_))
            c_ = LineString([hd, q_])
            if not Point(hd).within(rim) or c_.intersects(hard_c) or c_.difference(near).intersects(wet) \
                    or c_.buffer(0.8).intersects(oth) or c_.buffer(0.8).difference(Point(hd).buffer(6.0)).intersects(src):
                return None, None
            return c_, lvl(ln.project(Point(hd)))     # (the water where it takes off: abreast of its bank)
        for t in np.arange(10.0, ln.length - 10.0, 8.0):
            a, b, q = ln.interpolate(t - 1.0), ln.interpolate(t + 1.0), ln.interpolate(t)
            ux, uz = (b.x - a.x) / 2.0, (b.y - a.y) / 2.0
            for side, off in ((1.0, 5.5), (-1.0, 5.5), (1.0, 12.0), (-1.0, 12.0)):
                w, l = rng.uniform(10.0, 18.0), rng.uniform(18.0, 34.0)
                d = wd / 2.0 + 1.0 + off + w / 2.0
                pond = affinity.rotate(box(-l / 2, -w / 2, l / 2, w / 2).buffer(-4.0).buffer(4.0), math.atan2(uz, ux),
                                       origin=(0, 0), use_radians=True)
                pond = affinity.translate(pond, q.x - uz * d * side, q.y + ux * d * side)
                if not pond.within(rim) or pond.buffer(4.0).intersects(hard) or pond.buffer(1.0).intersects(wet) \
                        or not _fits(pond.buffer(6.0), pp):
                    continue
                g = _hs(hf_m, [rg.interpolate(s).coords[0] for rg in (pond.exterior, pond.buffer(2.0).exterior)
                               for s in np.arange(0.0, rg.length, 1.0)])     # (its shore and 2 m out: a dip spills)
                s0 = math.floor((float(g.min()) - POND_FREEBOARD_M) * 100.0) / 100.0
                s0 = min(s0, top - 0.3) if top is not None else s0          # (below the moat's water)
                if float(g.max()) - s0 > POND_BANK_MAX_M:
                    continue
                feed = out_ = None
                pc = np.asarray(pond.exterior.coords)
                for t_up in np.arange(t - l / 2.0 - 4.0, max(-0.1, t - 160.0), -6.0):     # (the nearest take-off)
                    p_ = ln.interpolate(float(t_up)).coords[0]
                    f_, w_ = cut(p_, tuple(pc[np.argmin(np.hypot(*(pc - p_).T))]))
                    if f_ is None:
                        continue
                    s = min(math.floor((w_ - POND_HEAD_M - 0.005 - f_.length / 500.0) * 100.0) / 100.0, s0)     # (its 2-place rounding)
                    if float(g.max()) - s <= POND_BANK_MAX_M and _cut_ok(hf_m, f_, w_, s, 0):
                        feed = (f_, round(w_, 2))
                        break
                for t_dn in np.arange(t + l / 2.0 + 4.0, min(ln.length + 0.1, t + 100.0), 6.0) if feed else ():
                    p_ = ln.interpolate(float(t_dn)).coords[0]
                    o_, w_ = cut(p_, tuple(pc[np.argmin(np.hypot(*(pc - p_).T))]))
                    o_ = LineString(o_.coords[::-1]) if o_ is not None else None       # (pond -> bank)
                    if o_ is not None and w_ <= s - POND_HEAD_M - 0.005 and _cut_ok(hf_m, o_, s, w_, 1):
                        out_ = (o_, round(w_, 2))
                        break
                if out_ is not None:
                    sc = float(g.max() - g.min()) + 0.004 * abs(ward.distance(pond) - 70.0) + 0.01 * feed[0].length \
                        - (1.0 if kind == "overflow" else 0.0)
                    cands.append((sc, kind, pond, round(s, 2), feed[0], out_[0], (feed[1], out_[1])))
    got = []
    for c in sorted(cands, key=lambda c: c[0]):      # (review B4: a pond off the others' cuts, its cuts off theirs both ways)
        if len(got) < n_want and not (got and (c[1] != got[0][1] or c[2].distance(got[-1][2]) > 30.0 or any(
                c[2].buffer(3.0).intersects(o[2].buffer(3.0)) or any(a.buffer(1.5).intersects(b) for a, b in [
                    (c[4], o[2]), (c[5], o[2]), (o[4], c[2]), (o[5], c[2]), (c[4], o[4]), (c[4], o[5]), (c[5], o[4]),
                    (c[5], o[5])]) for o in got))):
            got.append(c)
    if not got:
        return None
    ct = unary_union([c[2] for c in got]).centroid
    return {"kind": "fishponds", "x": round(ct.x, 2), "z": round(ct.y, 2), "source": got[0][1], "ponds": [
        {"poly": _r2(c[2].exterior.coords), "level": c[3], "floor": round(c[3] - POND_DEPTH_M, 2),
         "feed": {"line": _r2(c[4].coords), "levels": [c[6][0], c[3]], "w": 1.2},
         "outfall": {"line": _r2(c[5].coords), "levels": [c[3], c[6][1]], "w": 1.2}} for c in got]}


def _ward_of(cf):
    return unary_union([Polygon(g[0]).buffer(0) for g in cf.get("ward") or []] or [Polygon(cf["poly"]).buffer(0)])


def _deer_park(lay, cf, hard, wet, taken, rng, tier, pp):
    """A deer park on the estate's FAR side from its castle (away from the map's centre, or from its road in where it
    stands central): the ground there that is no field (6 m off), no keep-out (3 m off) and no other extra, its edge
    grown bendy (the woods' warp) and opened round, enclosed by a PALE (the closed fence line) with stiles where it
    passes nearest the castle and the ways; only where it holds woods or pasture (a third of it at least), 3 ha to 30%
    of the estate. Larger estates: never tier 1, sometimes tier 2, mostly tier 3-5."""
    if rng.random() >= {1: 0.0, 2: 0.4}.get(tier, 0.9):
        return None
    S, K = float(lay["size"]), np.array([cf["x"], cf["z"]], dtype=float)
    v = np.array([S / 2.0, S / 2.0]) - K
    if np.hypot(*v) < 0.1 * S and lay.get("entries"):
        e = min(lay["entries"], key=lambda e: math.hypot(e["x"] - K[0], e["z"] - K[1]))
        v = K - np.array([e["x"], e["z"]], dtype=float)
    v, n = v / (np.hypot(*v) or 1.0), np.array([-v[1], v[0]]) / (np.hypot(*v) or 1.0) * 2 * S
    no = unary_union([hard.buffer(3.0), wet.buffer(3.0), taken.buffer(6.0)]
                     + [p["_g"].buffer(6.0) for p in pp if p["kind"] in ("fields", "orchard")])
    D, g = max(0.25 * S, _ward_of(cf).distance(Point(*K)) + 60.0), None
    while D < 0.9 * S:      # (the far side, its near edge pushed out till it is at most 30% of the estate)
        a, c = K + v * D, K + v * (D + S)
        half = Polygon([tuple(a + n), tuple(a - n), tuple(c - n), tuple(c + n)])
        g = _ragged(half.intersection(box(20, 20, S - 20, S - 20)), lay["name"] + ":park", S)
        g = max([q for q in _polys(g.difference(no).buffer(-18.0).buffer(18.0)) if q.area > 0], key=lambda q: q.area, default=None)
        if g is None or g.area <= 0.3 * S * S:
            break
        D += 25.0
    if g is not None:      # (review: a keep-out ringed by the park is a hole the pale would close over: opened out)
        g = max(_holeless(g), key=lambda q: q.area)
    if g is None or g.interiors or g.area < 30000.0 or sum(p["_g"].intersection(g).area for p in pp
                                                           if p["kind"] in ("woods", "pasture")) < g.area / 3.0:
        return None
    g = g.simplify(0.5)
    ring, stiles = LineString(g.exterior.coords), []
    ways = [LineString(w["pts"]) for w in cf.get("ways") or [] if len(w.get("pts") or ()) > 1]
    ways += [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in lay.get("roads") or []]
    ways = sorted([w for w in ways if w.distance(ring) < 40.0], key=lambda w: w.distance(ring))     # (the nearest first)
    for t_ in [ring.project(Point(*K))] + [ring.project(nearest_points(ring, w)[0]) for w in ways]:
        p, p2 = ring.interpolate(t_), ring.interpolate((t_ + 1.0) % ring.length)
        if all(math.dist((p.x, p.y), (s["x"], s["z"])) > 40.0 for s in stiles):
            stiles.append({"x": round(p.x, 2), "z": round(p.y, 2), "deg": round(_brg(p2.x - p.x, p2.y - p.y), 1)})
    return {"kind": "deer_park", "x": round(g.centroid.x, 2), "z": round(g.centroid.y, 2), "area_m2": round(g.area),
            "pale": _r2(g.exterior.coords), "stiles": stiles}, g


def _dovecote(lay, cf, hf_m, hard, wet, taken, rng, tier, pp):
    """A dovecote (a lord's right) by the castle's lots: a round (or square) tower on level ground 12-40 m off the lots
    and the ward, off every keep-out, in the orchard or open ground first, a field's corner last, never in a wood."""
    if rng.random() >= (0.55 if tier <= 1 else 0.8):
        return None
    base = unary_union([Polygon(l["footprint"]).buffer(0) for l in cf.get("lots") or [] if len(l.get("footprint") or ()) >= 3 and not l.get("dropped")]
                       + [_ward_of(cf)])
    orch = unary_union([p["_g"] for p in pp if p["kind"] == "orchard"] + [Polygon()])
    fld = unary_union([p["_g"] for p in pp if p["kind"] in ("fields", "pasture")] + [Polygon()])
    best, r, rim = None, (3.0 if tier <= 2 else 3.6), box(8, 8, lay["size"] - 8, lay["size"] - 8)
    # (review B3: the lots spread up to LOT_SPREAD_M past the ward, so the offset ring may be several: every one walked)
    # (review: the orchard, nearest the ward but 40-60 m off the lots as E3 lays it, walked too - within 60 m)
    for off, ring in [(off, q.exterior) for off in (12.0, 18.0, 26.0, 34.0, 40.0) for q in _polys(base.buffer(off))] + [
            (min(40.0, q.distance(base)), q.exterior) for q in _polys(orch.buffer(-(r + 3.0))) if q.distance(base) <= 60.0]:
        for s in np.arange(rng.uniform(0, 7), ring.length, 7.0):
            p = ring.interpolate(s)
            d = p.buffer(r + 2.0)
            if not d.within(rim) or d.intersects(hard) or d.intersects(wet) or d.intersects(taken) \
                    or not _fits(p.buffer(r + 3.0), pp, 0.9, orchard=True):
                continue
            h = _hs(hf_m, list(d.exterior.coords))
            sc = off / 40.0 + float(h.max() - h.min()) - (1.5 if orch.contains(p) else 0.0) + (1.0 if fld.contains(p) else 0.0)
            if float(h.max() - h.min()) <= 0.9 and (best is None or sc < best[0]):
                best = (sc, p, float(np.median(h)))
    if best is None:
        return None
    return {"kind": "dovecote", "x": round(best[1].x, 2), "z": round(best[1].y, 2), "r": r, "y": round(best[2], 2),
            "shape": "round" if (tier >= 3 or rng.random() < 0.6) else "square"}, best[1].buffer(r + 1.0)


def _quarry(lay, hf_m, hard, wet, taken, places):
    """A quarry face only at a REAL quarry (`places`: the county's wild Quarry landmarks inside the estate, estate metres
    {"id", "kind", "x", "z"}; the caller with the world finds them, user rule: never invent a site): an oblong pit cut
    into the slope's uphill side, moved up to 30 m off the keep-outs; else none."""
    S = float(lay["size"])
    for pl in [p for p in places or [] if str(p.get("kind") or "").lower() == "quarry"]:
        for dx, dz in [(0, 0)] + [(d * math.cos(a), d * math.sin(a)) for d in (15, 30) for a in np.arange(0, 6.28, 0.785)]:
            x, z = float(pl["x"]) + dx, float(pl["z"]) + dz
            hx, hz = _hs(hf_m, [(x + 3, z), (x - 3, z), (x, z + 3), (x, z - 3)]).reshape(2, 2)
            gx, gz = hx[0] - hx[1], hz[0] - hz[1]
            pit = affinity.translate(affinity.rotate(box(-16, -11, 16, 11).buffer(-5).buffer(5), math.atan2(gz, gx) + 1.5708,
                                                     origin=(0, 0), use_radians=True), x, z)
            if pit.within(box(10, 10, S - 10, S - 10)) and not (pit.buffer(4).intersects(hard) or pit.intersects(wet)
                                                                  or pit.buffer(3).intersects(taken)):
                return {"kind": "quarry", "x": round(x, 2), "z": round(z, 2), "place_id": pl.get("id"), "poly": _r2(
                    pit.exterior.coords), "face_deg": round(_brg(gx, gz), 1)}, pit
    return None


def extras(lay, setting, hf_m, places=None):
    """(PLAN_ESTATES E4a) The estate's EXTRAS, where its ground, its water and its wealth hold them (never every one):
    FISHPONDS fed off the water below the moat, a DOVECOTE by the lots, a DEER PARK on the far side (its pale), a QUARRY
    face only at a real quarry. Each is a layout feature (kind fishponds / deer_park / dovecote / quarry) and its ground
    goes into lay['reserved'] ({"kind", "poly"}: the shared keep-out, read here first, so the hamlet and these never take
    the same ground); the fields, pasture, orchard or wood a pond, the dovecote or the pit takes a corner of are cut 6 m
    off it and the stands and hedge bushes on it dropped. Seeded as P._r("estate extras"). Pure."""
    import random
    from db import town_plan as tp
    cf = next((f for f in lay.get("features") or [] if f.get("kind") == "castle"), None)
    if cf is None or lay.get("kind") != ESTATE_KIND:
        return lay
    rng, tier = random.Random(tp._crc(lay.get("seed"), "estate extras")), int((setting or {}).get("tier") or 1)
    hard, wet = _extra_keep(lay, cf)
    patches = list(lay["ground"]["patches"])
    for i, n, p in reversed(lay["ground"].pop("extras_undo", None) or []):   # (a rerun: the patches as they were before)
        patches[i:i + n] = [p]
    lay["ground"]["patches"] = patches
    pp = [dict(p, _g=Polygon(p["poly"]).buffer(0)) for p in patches]      # (their shapes once, prepared: the search's)
    shapely.prepare([hard, wet] + [p["_g"] for p in pp])
    fp = _fishponds(lay, cf, hf_m, hard, wet, rng, tier, pp)
    got, cut = ([fp], [Polygon(p["poly"]) for p in fp["ponds"]]) if fp else ([], [])
    chan = [LineString(p[k]["line"]).buffer(1.5) for p in fp["ponds"] for k in ("feed", "outfall")] if fp else []
    taken = unary_union(cut + chan + [Polygon()])      # (review B4: the cuts are taken ground too)
    for fn in (lambda: _dovecote(lay, cf, hf_m, hard, wet, taken, rng, tier, pp),
               lambda: _deer_park(lay, cf, hard, wet, taken, rng, tier, pp),
               lambda: _quarry(lay, hf_m, hard, wet, taken, places)):
        r = fn()
        if r:
            got.append(r[0])
            cut += [r[1]] if r[0]["kind"] != "deer_park" else []
            taken = unary_union([taken, r[1]])
    if cut:      # (the cuts keep 1 m off every patch already: only their stands and bushes go)
        gone, tight, out, undo = unary_union([g.buffer(6.0) for g in cut]), unary_union([g.buffer(1.0) for g in cut] + chan), [], []
        for p in pp:
            p = {k: v for k, v in p.items() if k != "_g"}
            if p["kind"] in ("fields", "pasture", "orchard", "woods") and Polygon(p["poly"]).buffer(0).intersects(gone):
                q = [{**p, "poly": _r2(r.exterior.coords)} for r in _holeless(Polygon(p["poly"]).buffer(0).difference(gone))
                     if r.area > (600 if p["kind"] == "orchard" else 2500)]
                undo.append([len(out), len(q), p])     # (review: what a rerun restores first - extras idempotent)
                out += q
            else:
                out.append(p)
        lay["ground"]["patches"] = out
        if undo:
            lay["ground"]["extras_undo"] = undo
        # (review: a stand's trees reach 1.25 r - stands.ts outR - and a bush clump its w)
        lay["stands"] = [s for s in lay.get("stands") or [] if not Point(s["x"], s["z"]).buffer(float(s["r"]) * 1.25).intersects(tight)]
        lay["hedges"] = [h for h in lay.get("hedges") or [] if not any(Point(*q).buffer(float(w)).intersects(tight) for q, w in zip(
            h["pts"], h.get("w") or [0.5] * len(h["pts"])))]
    lay["features"] = [f for f in lay["features"] if f.get("kind") not in EXTRA_TAG] + got
    lay["reserved"] = [r for r in lay.get("reserved") or [] if r.get("kind") not in EXTRA_TAG] + [
        {"kind": f["kind"], "poly": poly} for f in got for poly in (
            [p["poly"] for p in f["ponds"]] + [_r2(c.exterior.coords) for c in chan] if f["kind"] == "fishponds" else
            [f["pale"]] if f["kind"] == "deer_park" else
            [f["poly"]] if f["kind"] == "quarry" else [_r2(Point(f["x"], f["z"]).buffer(f["r"] + 1.0, 4).exterior.coords)])]
    lay["notes"] = [n for n in lay.get("notes") or [] if not str(n).startswith("estate extras: ")] + [
        "estate extras: %s%s" % (", ".join(f["kind"] for f in got) or "none", "" if any(
            f["kind"] == "quarry" for f in got) else "; no real quarry on the estate: none laid")]
    return lay


def _holeless(g):
    """A patch's pieces with no holes (a patch is its outline only): one wholly round an extra is opened by a 2 m track
    from the hole to its edge."""
    out, todo = [], _polys(g)
    while todo:
        q = todo.pop()
        c = Polygon(q.interiors[0]).representative_point() if q.interiors else None    # (inside the hole, any shape)
        nq = _polys(q.difference(box(c.x, c.y - 1.0, q.bounds[2] + 1.0, c.y + 1.0))) if c else []
        if c is None or sum(len(p.interiors) for p in nq) >= len(q.interiors):     # (never loops: an odd hole kept)
            out.append(q)
        else:
            todo += nq
    return out


def carve(hf, lay, scale):
    """(E4a) The fishponds' bowls into the estate's heightfield `hf` (heightfield units; metres / `scale`): the bed
    shelving from 0.3 m under the water at the shore to POND_DEPTH_M, the feed and outfall cuts 0.5 m under their water
    (0.8 m each side); only ever lowered, nowhere else touched - and never a stream's own channel (its centreline's
    ground, 1.5 m or its half width round, is the client's reading of its water: STREAM_WATER_M)."""
    st = [LineString(q["line"]).buffer(max(1.5, float(q.get("width") or 2) / 2.0)) for q in
          (lay.get("water") or {}).get("streams") or [] if len(q.get("line") or ()) > 1]
    st = unary_union(st) if st else None
    for p in [p for f in lay.get("features") or [] if f.get("kind") == "fishponds" for p in f["ponds"]]:
        for g, bed in [(Polygon(p["poly"]), None)] + [(LineString(p[k]["line"]), p[k]["levels"]) for k in ("feed", "outfall")]:
            x0, z0, x1, z1 = (int(v) for v in g.buffer(2.0).bounds)
            x0, z0, x1, z1 = max(0, x0), max(0, z0), min(hf.shape[1] - 1, x1 + 1), min(hf.shape[0] - 1, z1 + 1)
            X, Z = np.meshgrid(np.arange(x0, x1 + 1, dtype=float), np.arange(z0, z1 + 1, dtype=float))
            pts = shapely.points(X.ravel(), Z.ravel())
            if bed is None:
                m, b = shapely.contains(g, pts), p["level"] - np.minimum(POND_DEPTH_M, 0.3 + 0.6 * shapely.distance(g.exterior, pts))
            else:
                m = shapely.distance(g, pts) <= 0.8
                b = np.interp(shapely.line_locate_point(g, pts, normalized=True), [0.0, 1.0], bed) - 0.5
                m &= ~shapely.contains(st, pts) if st is not None else True
            cur = hf[z0:z1 + 1, x0:x1 + 1].ravel().copy()
            cur[m] = np.minimum(cur[m], b[m] / scale)
            hf[z0:z1 + 1, x0:x1 + 1] = cur.reshape(Z.shape)
    # (estates-scene2 review) each pond's bank laid back HERE (the client draws this ground): within BANK_EASE_M of the
    # shore no higher than the water + 0.3 + 0.4 a metre out - only lowered, never a stream's banks, another pond's
    # shore, a cut, the dovecote's, the mill's or a cottage's ground
    ponds = [p for f in lay.get("features") or [] if f.get("kind") == "fishponds" for p in f["ponds"]]
    keep = [Polygon(q["poly"]).buffer(2.0) for q in ponds] + [LineString(q[k]["line"]).buffer(2.5) for q in ponds
                                                              for k in ("feed", "outfall") if q.get(k)]
    keep += [Point(d["x"], d["z"]).buffer(float(d["r"]) + 3.0) for d in lay.get("features") or [] if d.get("kind") == "dovecote"]
    keep += [Polygon(q["footprint"]).buffer(2.0) for q in (lay.get("hamlet") or {}).get("lots") or [] if len(q.get("footprint") or ()) >= 3]
    keep += [Polygon(r["poly"]).buffer(1.0) for r in lay.get("reserved") or [] if r.get("kind") in ("mill", "hamlet_standing")]
    keep += [st.buffer(4.0)] if st is not None else []
    rv_ = (lay.get("water") or {}).get("river") or {}
    keep += [LineString(rv_["line"]).buffer(float(rv_.get("width") or 4) / 2.0 + 4.0)] if len(rv_.get("line") or ()) > 1 else []
    cf_ = next((f for f in lay.get("features") or [] if f.get("kind") == "castle"), None) or {}
    ch_ = ((cf_.get("moat") or {}).get("channel_to_river") or {}) if isinstance(cf_.get("moat"), dict) else {}
    keep += [LineString(c["line"]).buffer(float(c.get("w") or 3.0) / 2.0 + 3.0) for c in (ch_.get(k) for k in ("feed", "overflow"))
             if c and len(c.get("line") or ()) > 1]       # (estates-int4: the moat's routed leats and flowing cuts, and the mill's races)
    keep += [LineString(q).buffer(4.0) for q in ((lay.get("mill") or {}).get(k) or [] for k in ("leat", "tail")) if len(q) > 1]
    for i, p in enumerate(ponds):
        g = Polygon(p["poly"])
        ko = unary_union([k for j, k in enumerate(keep) if j != i])
        x0, z0, x1, z1 = (int(v) for v in g.buffer(BANK_EASE_M).bounds)
        x0, z0, x1, z1 = max(0, x0), max(0, z0), min(hf.shape[1] - 1, x1 + 1), min(hf.shape[0] - 1, z1 + 1)
        X, Z = np.meshgrid(np.arange(x0, x1 + 1, dtype=float), np.arange(z0, z1 + 1, dtype=float))
        pts = shapely.points(X.ravel(), Z.ravel())
        d = shapely.distance(g, pts)
        m = (d > 0) & (d < BANK_EASE_M) & ~shapely.contains(ko, pts)
        cur = hf[z0:z1 + 1, x0:x1 + 1].ravel().copy()
        cur[m] = np.minimum(cur[m], (p["level"] + 0.3 + 0.4 * d[m]) / scale)
        hf[z0:z1 + 1, x0:x1 + 1] = cur.reshape(Z.shape)
    return hf

HAMLET_CHANCE = {1: 0.8, 2: 0.88, 3: 0.92, 4: 0.95, 5: 0.95}    # (by the estate's tier; scaled down by its field ground)
LANE_W = 3.2


def _cut_patches(patches, cut, kinds=("fields", "pasture", "orchard", "woods")):
    """The ground patches with `cut` (a shapely geometry) taken out of those of `kinds`; a piece under 900 m2 goes."""
    from shapely.geometry import Polygon
    out = []
    for p in patches:
        if p["kind"] not in kinds:
            out.append(p)
            continue
        for g in _holeless(Polygon(p["poly"]).buffer(0).difference(cut)):
            if g.area > 900 and not g.interiors:
                out.append({**p, "poly": [[round(x, 2), round(z, 2)] for x, z in g.exterior.coords]})
    return out


def hamlet(lay, setting, hf_m, hard, cf, patches, ward):
    """(PLAN_ESTATES E8b) The estate's HAMLET: a handful (4-8) of cottages by its fields (or its mill, `lay['mill']` {x, z}
    when E7a places one), off every keep-out (`hard`: moat, leat, palisade, lots, ward, water, E4a's `lay['reserved']`),
    laid along a short lane that leaves one of the estate's ways, irregular (each cottage turned a little off the lane,
    sides and gaps varied, the lane bent) - never a grid. Not every estate: a chance by tier, less on little field ground.
    Seeded by the estate's name only. -> None, or {lots, lane, plots, reserved, road_segs, near, ...}; the lots
    {id, kind 'cottage', archetype 'Cottage', x, z, y, w, l, angle (deg: the interior's street door, local (0, -l/2),
    faces the lane), footprint (4 pts), door [x, z] (lane side), garden (poly behind, clipped off every keep-out, the
    lane, the ways, the other cottages and gardens), structure_id None} are what `hamlet_people` raises."""
    import zlib
    import random
    from shapely.geometry import LineString, Point, Polygon, box
    from shapely.ops import nearest_points, unary_union
    S = float(lay["size"])
    rng = random.Random(zlib.crc32(("hamlet:" + str(lay["name"])).encode()))
    fields = [q for p in patches if p["kind"] == "fields" for q in _polys(Polygon(p["poly"]).buffer(0))]
    area = sum(g.area for g in fields)
    tier = int((setting or {}).get("tier") or 1)
    roll = rng.random()
    if not fields or roll > HAMLET_CHANCE.get(tier, 0.6) * min(1.0, area / 20000.0):
        return None
    want = max(4, min(8, int(round(4 + area / 40000.0 + rng.uniform(-1.2, 1.8)))))
    wl = [LineString(w["pts"]) for w in cf.get("ways") or [] if len(w.get("pts") or ()) > 1]
    wl += [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in lay.get("roads") or []
           if r.get("type") not in ("bridge", "ford", "ferry")]
    if not wl:
        return None
    ways = unary_union(wl)
    mill = _mill_of(lay)
    bounds, hard05, ways3 = box(2.0, 2.0, S - 2.0, S - 2.0), hard.buffer(0.5), ways.buffer(3.0)

    def flat(x, z):
        xi, zi = int(x), int(z)
        if not (6 <= xi < hf_m.shape[1] - 6 and 6 <= zi < hf_m.shape[0] - 6):
            return False
        return max(abs(float(hf_m[zi, xi + 5]) - float(hf_m[zi, xi - 5])),
                   abs(float(hf_m[zi + 5, xi]) - float(hf_m[zi - 5, xi]))) <= 2.2
    cand = []
    for g in fields:
        for x, z in list(g.exterior.segmentize(14.0).coords)[:-1]:
            P = Point(x, z)
            dw, dk, dwd = ways.distance(P), 1e9 if hard.is_empty else hard.distance(P), ward.distance(P)
            if not (14 <= dw <= 220 and dk >= 12 and 70 <= dwd <= 330 and 30 <= min(x, z, S - x, S - z) and flat(x, z)):
                continue
            near = 0.0 if mill is None else -max(0.0, 90.0 - math.hypot(x - mill["x"], z - mill["z"])) * 0.8
            cand.append((dw * 0.6 + near + rng.random() * 40.0, x, z))
    cand.sort()
    for _, ax, az in cand[:24]:
        J = nearest_points(ways, Point(ax, az))[0]
        jx, jz = J.x, J.y
        d = math.hypot(ax - jx, az - jz)
        ux, uz = (ax - jx) / d, (az - jz) / d
        w = rng.uniform(-1, 1) * min(10.0, d * 0.15)
        M = ((jx + ax) / 2 - uz * w, (jz + az) / 2 + ux * w)
        a = math.radians(rng.uniform(-40, 40))
        ex, ez = ux * math.cos(a) - uz * math.sin(a), ux * math.sin(a) + uz * math.cos(a)
        ln_ = rng.uniform(46, 78)
        lane = LineString([(jx, jz), M, (ax, az), (ax + ex * ln_, az + ez * ln_)])
        if (lane.length < 50 or not hard.disjoint(lane.buffer(2.0))
                or min(lane.bounds[:2]) < 12 or max(lane.bounds[2:]) > S - 12
                or lane.difference(Point(jx, jz).buffer(10.0)).distance(ways) < 4.0):   # (never back over a way)
            continue
        lane = LineString([(round(x, 2), round(z, 2)) for x, z in lane.coords])     # (the served points: welds clean)
        lots, polys, gards, side, s = [], [], [], rng.choice((-1, 1)), 16.0
        while s < lane.length - 4.0 and len(lots) < want:
            P0, P1, P2 = lane.interpolate(s), lane.interpolate(max(0.0, s - 1.5)), lane.interpolate(min(lane.length, s + 1.5))
            tx, tz = P2.x - P1.x, P2.y - P1.y
            n_ = math.hypot(tx, tz) or 1.0
            tx, tz = tx / n_, tz / n_
            along, depth = rng.uniform(7.0, 10.0), rng.uniform(6.6, 8.0)     # (>= town_house_plan.MIN_LOT: a planned cot)
            for sg in ((side, -side) if rng.random() < 0.8 else (-side, side)):
                th = math.radians(rng.uniform(-14, 14))
                t2 = (tx * math.cos(th) - tz * math.sin(th), tx * math.sin(th) + tz * math.cos(th))
                nx, nz = -t2[1] * sg, t2[0] * sg
                off = LANE_W / 2.0 + rng.uniform(2.5, 6.0) + depth / 2.0
                cx, cz = P0.x + nx * off, P0.y + nz * off

                def corner(u, v):
                    return (cx + t2[0] * u + nx * v, cz + t2[1] * u + nz * v)
                fp = [corner(u, v) for u, v in ((-along / 2, -depth / 2), (along / 2, -depth / 2),
                                                (along / 2, depth / 2), (-along / 2, depth / 2))]
                poly = Polygon(fp)
                gd = Polygon([corner(u, v) for u, v in ((-along / 2 - 1.5, depth / 2), (along / 2 + 1.5, depth / 2),
                                                        (along / 2 + 1.5, depth / 2 + 13.0), (-along / 2 - 1.5, depth / 2 + 13.0))])
                if (not hard.disjoint(poly.buffer(3.0)) or not poly.disjoint(lane.buffer(LANE_W / 2.0 + 1.5))
                        or poly.distance(ways) < 7.0 or min(poly.bounds[:2]) < 12 or max(poly.bounds[2:]) > S - 12
                        or any(not poly.buffer(1.5).disjoint(o) for o in polys) or not flat(cx, cz)
                        or any(not poly.disjoint(o) for o in gards)):
                    continue
                blk = unary_union([hard05, lane.buffer(LANE_W / 2.0 + 1.0), ways3]
                                  + [o.buffer(0.5) for o in polys + gards])       # (the garden behind, clipped, never wrapped)
                gd = [q for q in _polys(gd.difference(blk).intersection(bounds)) if q.distance(poly) < 0.3]
                gd = max(gd, key=lambda q: q.area) if gd else None
                if gd is None or gd.area < 30.0:
                    continue
                lots.append({"id": "%s:h%d" % (lay["name"], len(lots)), "kind": "cottage", "archetype": "Cottage",
                             "x": round(cx, 2), "z": round(cz, 2), "y": round(float(hf_m[int(cz), int(cx)]), 2),
                             "w": round(along, 1), "l": round(depth, 1),
                             # (the interior's street door is local (0, -l/2) turned by angle: on the lane's side
                             # when the local x runs along t2 for sg +1, against it for sg -1 - review B4)
                             "angle": round((math.degrees(math.atan2(t2[1], t2[0])) + (180.0 if sg < 0 else 0.0)) % 360.0, 1),
                             "footprint": [[round(x, 2), round(z, 2)] for x, z in fp],
                             "door": [round(cx - nx * depth / 2.0, 2), round(cz - nz * depth / 2.0, 2)],
                             "garden": [[round(x, 2), round(z, 2)] for x, z in gd.exterior.coords][:-1],
                             "structure_id": None})
                polys.append(poly)
                gards.append(gd)
                side = -sg if rng.random() < 0.75 else sg
                break
            s += rng.uniform(11.0, 19.0)
        if len(lots) < 4:
            continue
        res = unary_union([Polygon(q["garden"]).union(Polygon(q["footprint"])).buffer(0.1) for q in lots]
                          + [lane.buffer(LANE_W / 2.0 + 1.5)]).buffer(3.0)
        res = max(_polys(res), key=lambda q: q.area)
        pts = list(lane.coords)
        return {"lots": lots, "n": len(lots),
                "near": "mill" if mill and math.hypot(ax - mill["x"], az - mill["z"]) < 90 else "fields",
                "lane": {"pts": [[round(x, 2), round(z, 2)] for x, z in pts], "width": LANE_W, "kind": "lane",
                         "joins": [round(jx, 2), round(jz, 2)]},
                "plots": [q["garden"] for q in lots],
                "reserved": [[round(x, 2), round(z, 2)] for x, z in res.exterior.coords],
                "road_segs": [{"type": "track", "kind": "lane", "x1": p[0], "z1": p[1], "x2": q[0], "z2": q[1],
                               "width": LANE_W} for p, q in zip(pts[:-1], pts[1:])]}
    return None


def _mill_of(lay):
    """The estate's mill {x, z} (E7, `lay['mill']`) when it names a real spot, else None."""
    m = lay.get("mill")
    ok = isinstance(m, dict) and all(isinstance(m.get(k), (int, float)) and math.isfinite(m[k]) for k in ("x", "z"))
    return m if ok else None


def mill_door(lay, rec):
    """(estates-int5) The estate mill's door in the estate's metres, as its scene draws the house (game/src/world/wild/
    estateWorks.estateLandmark: the wheel at the race's foot, or in the stream by the bank; the 6.6 m house beside it on
    the side away from the water, its door on the far face): {sill, stand (a step out)}, else None. `rec` the fort's
    setting['estate_mill'] (its wheel and the water beside it, world units: atlas +x, +y are the plan's x, z)."""
    m = _mill_of(lay or {})
    try:
        (rx, ry), qx, qy = rec["river_xy"], float(rec["x"]), float(rec["y"])
    except (TypeError, KeyError, ValueError):
        return None
    if m is None:
        return None
    from db.estate_mill import M
    wx, wz = float(m["x"]), float(m["z"])
    px, pz = wx + (float(rx) - qx) / M, wz + (float(ry) - qy) / M     # the water's centre beside the wheel
    leat = m.get("leat") or []
    if m.get("mode") == "leat" and len(leat) >= 2:
        (ax, az), (bx, bz) = leat[-2], leat[-1]
        ll = math.hypot(bx - ax, bz - az) or 1.0
        n = (-(bz - az) / ll, (bx - ax) / ll)
        if (px - wx) * n[0] + (pz - wz) * n[1] > 0:
            n = (-n[0], -n[1])
    else:
        d = max(0.01, math.hypot(wx - px, wz - pz))
        n = ((wx - px) / d, (wz - pz) / d)
        off = max(0.4, float(m.get("w") or 0.0) / 2 - 0.6 - 0.35)
        wx, wz = px + n[0] * off, pz + n[1] * off
    k = 0.6 + 0.3 + 6.6         # the wheel's half width, the gap, the house's depth: the door's face
    return {"sill": [round(wx + n[0] * k, 2), round(wz + n[1] * k, 2)],
            "stand": [round(wx + n[0] * (k + 1.5), 2), round(wz + n[1] * (k + 1.5), 2)]}


HAMLET_TYPE = "Hamlet"    # the hamlet's own light place, under the COUNTY (never the fort: review B1-B3)


def hamlet_place_id(fort_id):
    import uuid
    return "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, "sovereign:hamlet:%s" % fort_id))


def hamlet_of_fort(conn, fort_id):
    """Return the raised Hamlet LocationNode id belonging to `fort_id`, or None."""
    if not fort_id or conn is None:
        return None
    hid = hamlet_place_id(fort_id)
    r = conn.execute("MATCH (h:LocationNode {id: $id}) WHERE h.type = $t RETURN h.id", {"id": hid, "t": HAMLET_TYPE})
    if r.has_next():
        return r.get_next()[0]
    r = conn.execute(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(:LocationNode {id: $f}) "
        "MATCH (c)-[:CONTAINS]->(h:LocationNode) WHERE h.type = $t AND h.blob CONTAINS $f "
        "RETURN h.id, h.blob ORDER BY h.id", {"f": str(fort_id), "t": HAMLET_TYPE})
    return next((rid for rid, raw in (r.get_next() for _ in iter(r.has_next, False))
                 if str(_blob({"blob": raw}).get("fort_id") or "") == str(fort_id)), None)


def _house_lot(lot, x, z, w, l, ang, y):
    """`lot` snapped onto a raised house (local x, z, w, l, angle, ground y): the house is the truth."""
    a = math.radians(ang)
    c, s = math.cos(a), math.sin(a)
    fp = [[round(x + c * u - s * v, 2), round(z + s * u + c * v, 2)] for u, v in
          ((-w / 2, -l / 2), (w / 2, -l / 2), (w / 2, l / 2), (-w / 2, l / 2))]
    moved = math.hypot(x - float(lot.get("x", x)), z - float(lot.get("z", z))) > 0.5
    return {**lot, "x": x, "z": z, "w": w, "l": l, "angle": ang, "y": y, "footprint": fp,
            "door": [round(x + s * l / 2, 2), round(z - c * l / 2, 2)], "garden": [] if moved else lot.get("garden", [])}


def field_spot(lay, key):
    """Where a hamlet soul 'In the fields' (schedule_model: the node is the hamlet place) stands in the estate: a point
    inside the estate's fields (else pasture) patch nearest the hamlet, keyed on `key` (soul and day). Pure. -> [x, z]
    or None (no hamlet or no field)."""
    import zlib
    from shapely.geometry import Point, Polygon
    ham = lay.get("hamlet") or {}
    pats = [p for p in (lay.get("ground") or {}).get("patches") or [] if p["kind"] in ("fields", "pasture")]
    if not ham.get("lots") or not pats:
        return None
    hx = sum(q["x"] for q in ham["lots"]) / len(ham["lots"])
    hz = sum(q["z"] for q in ham["lots"]) / len(ham["lots"])
    g = min((Polygon(p["poly"]).buffer(0) for p in pats), key=lambda q: (q.distance(Point(hx, hz)), q.area))
    near = g.intersection(Point(hx, hz).buffer(g.distance(Point(hx, hz)) + 120.0))     # (the near end of it: a walk)
    g = max(_polys(near), key=lambda q: q.area) if _polys(near) else g
    x0, z0, x1, z1 = g.bounds
    gi = g.buffer(-2.0)
    for k in range(16):
        h = zlib.crc32(("%s|field|%d" % (key, k)).encode())
        P = Point(x0 + (h % 1000) / 1000.0 * (x1 - x0), z0 + ((h >> 10) % 1000) / 1000.0 * (z1 - z0))
        if gi.contains(P):
            return [round(P.x, 2), round(P.y, 2)]
    P = g.representative_point()
    return [round(P.x, 2), round(P.y, 2)]


def hamlet_spots(lay, people, day, hour, minute, holds=None):
    """(estates-scene2) Where the estate's scene draws the hamlet's souls out of doors (world_api's life: their live place
    the Hamlet): 'In the fields' at field_spot(lay, soul|day); anyone else on the hamlet's lane, at a point keyed on
    (soul, hour) drifting with the minute, a pace to one side of its middle. Each person's x, z set in place, estate
    metres. Pure."""
    import zlib
    lane = ((lay.get("hamlet") or {}).get("lane") or {}).get("pts") or []
    doors = [q["door"] for q in (lay.get("hamlet") or {}).get("lots") or [] if q.get("door")]
    for p in people:
        sp = field_spot(lay, "%s|%s" % (p["id"], day)) if p.get("activity") == "In the fields" else None
        since = (holds or {}).get(p["id"]) if p.get("posture") else None
        hu, mu = ((int(since) % 1440) // 60, int(since) % 60) if since is not None else (hour, 0 if p.get("posture") else minute)
        h = zlib.crc32(("%s|%d|lane" % (p["id"], hu)).encode())
        if sp is None and len(lane) > 1:
            (ax, az), (bx, bz) = lane[h % (len(lane) - 1)], lane[h % (len(lane) - 1) + 1]
            # (review nit: there and back along the segment, never piled on its end; one sat on the ground stays put)
            u = (((h >> 8) % 100) / 100.0 + mu / 200.0) % 2.0
            t, d = (u if u <= 1.0 else 2.0 - u), (1.0 if (h >> 16) & 1 else -1.0)
            n = math.hypot(bx - ax, bz - az) or 1.0
            sp = [ax + (bx - ax) * t - (bz - az) / n * d, az + (bz - az) * t + (bx - ax) / n * d]
        if sp is None and doors:        # (review B3: no field, no lane - by a cottage's door, never the grounds' frame)
            sp = doors[h % len(doors)]
        if sp is not None:
            p["x"], p["z"] = round(float(sp[0]), 2), round(float(sp[1]), 2)


def hamlet_people(conn, fort_id, ham, today=None):
    """(PLAN_ESTATES E8b) The hamlet's REAL households, at world gen. The hamlet is its own light place: ONE
    LocationNode of type HAMLET_TYPE under the fort's COUNTY (never under the fort: the fort's roster, household
    manifest, grounds budget and lot sanitiser read the fort's CONTAINS - review B1-B3), id keyed on the fort
    (`hamlet_place_id`), at the hamlet's middle in the estate. Each cottage lot is raised under it as a Cottage
    Structure (generate_on_demand's own lot builder) and peopled by the placeholder generator (seeded by the house's
    id); in the SAME txn its adults take their work: the eldest a Farmer (one house in five a Shepherd), the rest
    Farmhands (schedule_model.FIELD_ROLES: 'In the fields' at the hamlet place by day - estate.field_spot - and abed
    in the cottage by night). Houses are keyed on (fort, lot index) and are the truth on a re-derived estate: a lot
    whose house stands is snapped onto it, a house past the new lot count is listed back as a lot (never orphaned).
    `ham` is updated in place (lots, n, plots, place_id): the caller re-writes the layout. Never inside a txn.
    -> {houses, people, place_id}."""
    import datetime
    import uuid
    import zlib
    from db import generate_on_demand as god
    f_name, _t, fx, fy, f_elev, _b = god._fetch_settlement(conn, fort_id, types=("Fortification",))
    today = today or god._current_game_date(conn)

    def day(v):
        if isinstance(v, str) and v:
            try: return datetime.date.fromisoformat(v[:10])
            except ValueError: return None
        return v.date() if isinstance(v, datetime.datetime) else (v if isinstance(v, datetime.date) else None)
    size = float(ham.get("estate_m") or 600)
    hid, lots = hamlet_place_id(fort_id), list(ham.get("lots") or [])
    if not conn.execute("MATCH (h:LocationNode {id: $id}) RETURN h.id", {"id": hid}).has_next():
        co = conn.execute("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(:LocationNode {id: $f}) "
                          "RETURN c.id ORDER BY c.id", {"f": fort_id})
        if not lots or not co.has_next():
            return {"houses": 0, "people": 0, "place_id": None}
        county = co.get_next()[0]
        hx, hz = sum(q["x"] for q in lots) / len(lots), sum(q["z"] for q in lots) / len(lots)
        node = {"id": hid, "name": "The hamlet of %s" % f_name, "type": HAMLET_TYPE, "elevation": f_elev,
                "x": fx + (hx - size / 2.0) * 0.015, "y": fy + (hz - size / 2.0) * 0.015, "local_x": hx, "local_y": hz,
                "width": 0.0, "height": 0.0, "z_level": 0,
                "blob": {"kind": "hamlet", "fort_id": str(fort_id), "estate_m": int(size)}}
        _txn(conn, lambda: god._insert_nodes_edges(conn, [node], [{"type": "CONTAINS", "from": county, "to": hid}]))
    have = {}
    res = conn.execute("MATCH (:LocationNode {id: $h})-[:CONTAINS]->(b:LocationNode {type: 'Structure'}) "
                       "RETURN b.id, b.local_x, b.local_y, b.width, b.height, b.blob", {"h": hid})
    while res.has_next():
        r = res.get_next()
        b = json.loads(r[5] or "{}")
        if "hamlet_lot" in b:
            have[int(b["hamlet_lot"])] = (r[0], float(b.get("local_x", r[1])), float(b.get("local_y", r[2])),
                                          round(float(r[3]), 2), round(float(r[4]), 2),     # (the columns are float32)
                                          float(b.get("angle") or 0.0), b.get("ground_y"))
    out, houses, people = [], 0, [0]
    for i in sorted(set(range(len(lots))) | set(have)):
        if i in have:
            sid, x, z, w, l, ang, y = have[i]
            base = lots[i] if i < len(lots) else {"id": "%s:h%d" % (estate_id(fort_id), i), "kind": "cottage",
                                                  "archetype": "Cottage"}
            out.append(dict(_house_lot(base, x, z, w, l, ang, y), structure_id=sid))
            continue
        lot = lots[i]
        sid = "loc_" + str(uuid.uuid5(uuid.NAMESPACE_URL, "sovereign:hamlet:%s:%d" % (fort_id, i)))
        slot = {"name": lot["archetype"], "x": lot["x"], "z": lot["z"], "w": lot["w"], "l": lot["l"], "angle": lot["angle"]}
        nodes, edges = [], []
        god._build_slot_nodes(nodes, edges, hid, slot, sid, i + 1, fx, fy, f_elev, size)
        nodes[0]["blob"].update(hamlet_lot=i, ground_y=lot.get("y"), fort_id=str(fort_id))

        def raise_house():
            god._insert_nodes_edges(conn, nodes, edges)
            god._populate_structure(conn, sid, "Residential", lot["archetype"], today, seed_key="%s|people" % sid)
            q = conn.execute("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $id}) WHERE coalesce(c.is_dead, "
                             "false) = false RETURN c.id, c.dob, c.roles ORDER BY c.id", {"id": sid})
            crew = []
            while q.has_next():
                crew.append(q.get_next())
            people[0] += len(crew)
            for r in crew:
                conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $sid", {"id": r[0], "sid": str(sid)})
            shepherd = zlib.crc32(("%s|shepherd" % sid).encode()) % 5 == 0
            adults = sorted((r for r in crew if day(r[1]) and day(today) and (day(today) - day(r[1])).days >= 15 * 365),
                            key=lambda r: day(r[1]))
            for k, r in enumerate(adults):          # (the eldest first: the head; in the house's own txn)
                role = ("Shepherd" if shepherd else "Farmer") if k == 0 else "Farmhand"
                conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $roles",
                             {"id": r[0], "roles": list(r[2] or ["Resident"]) + [role]})
        _txn(conn, raise_house)
        houses += 1
        out.append(dict(lot, structure_id=sid))
    _wire_hamlet_roles(conn, fort_id, hid, [q["structure_id"] for q in out if q.get("structure_id")], today, day)
    if houses:
        god._forget_holy(hid)
        from db import travel_routing; travel_routing.roads_changed()
        try:
            from db import kin_web
            kin_web.weave_settlement(conn, hid, current_date=today)
        except Exception as exc:
            print(f"[kin_web] hamlet weave skipped for {hid}: {exc}")
    ham.update(lots=out, n=len(out), plots=[q["garden"] for q in out if q.get("garden")], place_id=hid)
    return {"houses": houses, "people": people[0], "place_id": hid}


def _wire_hamlet_roles(conn, fort_id, hid, cottages, today, day_fn):
    """Designate one eldest cottage holder as 'Hamlet Elder' and seat estate Watermill / Quarry
    commuters in hamlet cottages via WORKS_AT (idempotent, outside any txn)."""
    if not cottages:
        return
    td = day_fn(today)
    res = conn.execute(
        "MATCH (:LocationNode {id: $h})-[:CONTAINS]->(b:LocationNode {type: 'Structure'})"
        "<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.dob, c.roles, b.id ORDER BY c.id", {"h": hid})
    folk = [res.get_next() for _ in iter(res.has_next, False)]
    if not folk:
        return
    adults = [r for r in folk if day_fn(r[1]) and td and (td - day_fn(r[1])).days >= 15 * 365]
    elder = next((r[0] for r in folk if {"Hamlet Elder", "Bailiff"} & set(r[2] or ())), None)
    if elder is None and adults:
        pick = min(adults, key=lambda r: (0 if {"Farmer", "Shepherd"} & set(r[2] or ()) else 1, day_fn(r[1]), r[0]))
        elder = pick[0]
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                     {"id": elder, "r": list(dict.fromkeys(list(pick[2] or ["Resident"]) + ["Hamlet Elder"]))})
    try:
        from db import workplace as _wp
    except ImportError:
        _wp = None
    if _wp is None or not _wp.ensure_schema(conn):
        return
    _fn, st, _jt = _fort(conn, fort_id)
    sites = []
    em = (st or {}).get("estate_mill")
    mid = em.get("mill_id") if isinstance(em, dict) else None
    if mid and conn.execute("MATCH (s:LocationNode {id: $id}) RETURN s.id", {"id": mid}).has_next():
        sites.append((mid, "Miller", 1))
    sites.extend((q["id"], "Quarryman", 2) for q in _quarries(conn, fort_id, st))
    if not sites:
        return
    wp_map = _wp.bulk_workplaces(conn, [r[0] for r in adults])
    busy = ({elder} if elder else set()) | {
        r[0] for r in adults
        if ({"Miller", "Quarryman", "Hamlet Elder", "Bailiff"} & set(r[2] or ())) or wp_map.get(r[0])}
    free = sorted((r for r in adults if r[0] not in busy),
                  key=lambda r: (0 if {"Farmer", "Shepherd"} & set(r[2] or ()) else 1, r[3], r[0]))
    keep_free = 1 if len(adults) >= 3 else 0
    for wsid, wrole, want_n in sites:
        w_at = _wp.workers_at(conn, wsid)
        existing, existing_set = [], set()
        for pat in ("(c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $sid})",
                    "(s:LocationNode {id: $sid})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(c:Character)"):
            q = conn.execute(
                f"MATCH {pat} WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id", {"sid": wsid})
            for r in iter(lambda: q.get_next() if q.has_next() else None, None):
                if r[0] not in existing_set:
                    existing_set.add(r[0]); existing.append(r[0])
        if any(w["id"] not in existing_set for w in w_at):
            continue
        if existing:
            for idx, cid in enumerate(existing):
                _wp.set_workplace(conn, cid, wsid, role=wrole)
                if _wp.workplace_of(conn, cid) != wsid:
                    continue
                cot = cottages[idx % len(cottages)]
                _wp.anchor_home(conn, cid, cot, assign_bed=True)
            continue
        for _ in range(want_n):
            if len(free) <= keep_free:
                break
            cid, _dob, roles, _cot = free.pop(0)
            _wp.set_workplace(conn, cid, wsid, role=wrole)
            if _wp.workplace_of(conn, cid) != wsid:
                break
            cleaned = [x for x in (roles or ["Resident"]) if x not in ("Farmer", "Shepherd", "Farmhand")]
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r",
                         {"id": cid, "r": list(dict.fromkeys(cleaned + [wrole]))})


def _txn(conn, fn):
    """fn() in one txn (materialize_single_lot's shape: the rollback outside the body, then re-raised)."""
    conn.execute("BEGIN TRANSACTION")
    try:
        fn()
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise


def _ragged(g, seed, size):
    """A wood's outline grown, not cut: the straight wedge edges densified and each vertex pushed along its normal by
    three sines of the estate's own phases (about 70, 31 and 13 m long, up to 9.5 m), easing to nothing over the map's
    outer 20 m. The caller cuts the keep-outs and the farm after this, so nothing the warp moves reaches them."""
    import hashlib
    from shapely.geometry import Polygon
    h = hashlib.sha256(("wood:" + str(seed)).encode()).digest()
    ph = [h[i] / 255.0 * 6.2832 for i in range(3)]
    pts = [(x, z) for x, z in g.segmentize(5.0).exterior.coords][:-1]
    out = []
    for i, (x, z) in enumerate(pts):
        ax, az = pts[i - 1]
        bx, bz = pts[(i + 1) % len(pts)]
        tx, tz = bx - ax, bz - az
        n = math.hypot(tx, tz) or 1.0
        d = (5.0 * math.sin((x * 0.7 + z * 0.4) / 70.0 * 6.2832 + ph[0])
             + 3.0 * math.sin((x * 0.3 - z * 0.9) / 31.0 * 6.2832 + ph[1])
             + 1.5 * math.sin((x * 0.95 + z * 0.3) / 13.0 * 6.2832 + ph[2]))
        t = min(1.0, max(0.0, min(x, z, size - x, size - z) / 20.0))
        d *= t * t * (3.0 - 2.0 * t)
        out.append((x + tz / n * d, z - tx / n * d))
    w = Polygon(out).buffer(0)
    return w if not w.is_empty else g


def _polys(g):
    return [g] if g.geom_type == "Polygon" else [p for p in getattr(g, "geoms", ()) if p.geom_type == "Polygon"]


# ---- E8: the manor's village link --------------------------------------------------------------------------------------------
M_PER_UNIT = 1.0 / 0.015       # a node-map unit in metres (settlement_setting.map_radius: size * 0.015 / 2)
VILLAGE_DISK_M = 2.2 * M_PER_UNIT   # the village's own disk (place_siting.VILLAGE_FORT_CLEAR's 2.2): its edge is this in
MANOR_VILLAGE_REACH_M = 300.0  # a village whose edge lies within this of the estate's rim is the manor's village (user 11-19)


def manor_village_link(fort, setting, villages, road_pairs=(), blocked=None):
    """(PLAN_ESTATES E8, renamed 11-19: a HAMLET is now a few cottages inside the estate, E8b; this is THE MANOR'S VILLAGE,
    a full village near the estate the castle is lord of.) The REAL village nearest an estate fort whose edge lies within
    MANOR_VILLAGE_REACH_M of the estate's rim, or None: never invented. `villages` = the candidates the caller already
    filtered (the fort's own county, not yet claimed by another fort); `road_pairs` = (a, b) HAS_ROAD id pairs;
    `blocked(fx, fy, vx, vy, road)` = True when water (sea, lake, an unbridged river) lies between. The estate is a SQUARE
    (half-side estate_m / 2, town_plan._rim), so the rim is measured along the bearing: rim * d / max(|dx|, |dy|). Pure, no
    rng; ties break on (gap, x, y, name, id). -> {village_id, rim_gap_m, centre_m, bearing_deg (compass, 0 = north = -y:
    settlement_setting.bearing), road, way_m}; road True when a HAS_ROAD pair, or either side's arriving-road record, joins
    village and fort, else a spur of way_m is E5a/E6's to draw."""
    if not isinstance(setting, dict) or int(setting.get("estate_rule") or 0) < 2 or not isinstance(fort, dict):
        return None
    fid = fort.get("id")
    half = float(setting.get("estate_m") or 0) / 2.0
    if fid is None or half <= 0.0:
        return None
    try:
        fx, fy = float(fort["x"]), float(fort["y"])
    except (KeyError, TypeError, ValueError):
        return None
    from db import settlement_setting
    pairs = {frozenset(p) for p in road_pairs}
    best = None
    for v in villages:
        try:
            vx, vy = float(v["x"]), float(v["y"])
        except (KeyError, TypeError, ValueError):
            continue
        dx, dy = (vx - fx) * M_PER_UNIT, (vy - fy) * M_PER_UNIT
        d = math.hypot(dx, dy)
        if d <= 0.0:
            continue
        gap = d - VILLAGE_DISK_M - half * d / max(abs(dx), abs(dy))
        if gap > MANOR_VILLAGE_REACH_M:
            continue
        vroads = (((v.get("blob") or {}).get("setting") or {}).get("roads")) or []   # the village's own arriving roads
        road = (frozenset((v["id"], fid)) in pairs or any(r.get("to_id") == fid for r in vroads)
                or any(r.get("to_id") == v["id"] for r in (setting.get("roads") or [])))
        if blocked is not None and blocked(fx, fy, vx, vy, road):
            continue
        key = (gap, round(vx, 4), round(vy, 4), str(v.get("name") or ""), str(v["id"]))
        if best is None or key < best[0]:
            best = (key, v, d, settlement_setting.bearing(fx, fy, vx, vy), road, gap)
    if best is None:
        return None
    _, v, d, brg, road, gap = best
    return {"village_id": v["id"], "rim_gap_m": round(max(gap, 0.0), 1), "centre_m": round(d, 1),
            "bearing_deg": round(brg, 1), "road": road, "way_m": round(max(gap, 0.0), 1)}


def _blob(node):
    b = (node or {}).get("blob")
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError:
            b = None
    return b if isinstance(b, dict) else {}


def manor_village(fort, fort_id=None):
    """The reader (E5a/E6/E8b/tenancy): a fort's manor-village link {village_id, ...} or None.
    Accepts either a fort node dict `(fort,)` or `(conn, fort_id)`."""
    if fort_id is not None:
        r = fort.execute("MATCH (f:LocationNode {id: $id}) RETURN f.blob", {"id": str(fort_id)})
        fort = {"blob": r.get_next()[0]} if r.has_next() else None
    return ((_blob(fort).get("setting") or {}).get("manor_village")) or None


def manor_of(village, village_id=None):
    """The reader's other end: a village's {fort_id, rim_gap_m} manor lord, or None (blob.manor_of: the bare
    `manor` key is petitions' boolean on bought manors). Accepts either `(village,)` or `(conn, village_id)`."""
    if village_id is not None:
        r = village.execute("MATCH (v:LocationNode {id: $id}) RETURN v.blob", {"id": str(village_id)})
        village = {"blob": r.get_next()[0]} if r.has_next() else None
    return _blob(village).get("manor_of") or None


# --- (PLAN_ESTATES E5a/E5c) the STORE and its first-need build ---------------------------------------------------------
# The estate layout (est_<fort>.json + est_<fort>_heightmap.bin) IS the fort's scene store: planned once, never re-planned.
# The fort's own grounds layout (<fort>.json) is a DERIVED VIEW of its castle feature (castle_fit.town_stash -> the plan's
# site.town_castle -> castle_grounds' reader), stamped `derived_from: {estate: feature_hash}`; walls raised later are the
# county's works (raise_built_walls lays them again on a re-derived view). Keyed (tier3 dir, fort id): never another world's.
#
# THE BUILD IN THREE HALVES (E5c, review B1/B2):
#   1. GATHER (step, on the calling thread, under the caller's world_api._generation_lock): the household topped up and
#      every fact the plan reads (castle_plan.plan_inputs) - a snapshot, a few Kuzu reads and the household's writes.
#   2. PLAN (E5d, review B1/B2: the ONE planner WORKER PROCESS, db/estate_worker, started on first need): PURE - the
#      castle's solve (castle_plan.solve_inputs) and the estate laid round it, from the pickled snapshot alone, in a
#      process sharing no memory with the server (its stdout redirects, caches, numpy state are its own). One job at a
#      time, fed by ONE dispatcher thread ("estate-dispatch") from a QUEUE: deduped by key, a waited job (arrival,
#      settlement, a raise) ahead of a map look, at most QUEUE_MAX queued (past it the oldest LOOK is dropped, never a
#      waited one). A dead worker is started again on the next job; the job it died on counts one failed try.
#   3. COMMIT (step again, on the NEXT calling request thread, under _generation_lock): the facts re-checked (the
#      envelope, the plan on disk: changed -> gathered and planned again, never written stale), then the plan, its
#      footprint and blob stamp, heightmap -> stash -> estate file.
# A JOB'S STATES (all under _CV): queued (_QUEUE) -> running (_RUN) -> done (_READY, awaiting its commit; popped by the
# step that commits it) | cancelled (cancel_all: a save, a quit / restart / switch / load - the generation bumped, every
# job dropped and its waiters WOKEN at once; a running one's worker killed, its answer discarded).
# LOCK ORDER, one everywhere: [tick_engine.kuzu_guard ->] world_api._generation_lock -> _CV (a leaf). Nothing waits
# for the worker holding a lock: wait() is called with none, and step never waits.
import threading as _th

_CV = _th.Condition()
_QUEUE, _RUN, _READY = [], [None], {}    # queued jobs (waited first) | the job on the worker | key -> a done job
QUEUE_MAX = 8
_WORKER = [None, None]   # (the worker Popen, the tier3 dir it was started for) - read and written under _CV only
# (review S1) a job on the worker past this is HUNG: the worker killed, the job one failed try. The slowest planning
# measured is 42.7 s (a tier-3 800 m estate on a fresh worker: E5d meas K.retry); x4 margin.
JOB_TIMEOUT_S = 180.0
WORKER_IDLE_S = 300.0    # stop an idle worker after 5 min with empty _QUEUE (frees numpy/shapely/LRU RSS)
MAX_REPLANS = 3   # (review S3) consecutive "facts moved" re-plannings of one fort before it counts one failed try
_REPLANS = {}     # key -> consecutive re-plannings (under the caller's _generation_lock)
_GEN = [0]       # bumped by cancel_all: a job planned under an older generation is never committed
_DONE = set()    # keys this process has seen built (the file is still stat'ed)
_SKIP = set()    # keys whose plan stands on other ground (not tried again this process)
_LAST_FAIL = {}  # key -> monotonic time of this process's last FAILED try (never a transient: a save, a cancel)
_HASH = {}       # estate file path -> ((mtime_ns, size), hash)
MAX_TRIES, RETRY_S = 3, 300.0     # tries per planner revision before est_<fort>.failed holds; not sooner again in a process
# The planner's revision, bumped ON PURPOSE when a fix to the estate's planning lands (estate, castle_site, castle_spot,
# castle_plan, castle_fit, town_castle, assemble...): a .failed of another revision is cleared and its fort tried again.
# (A hash of the sources cleared every tombstone at every unrelated edit of town_plan / castle_grounds: review S4.)
ESTATE_PLANNER_REV = 1
BACKGROUND = False   # world_api sets it: a request path is answered Busy (step), never made to wait; else ensure waits


class Busy(Exception):
    """A marked fort's estate is being planned in the background: ask again (the request holds no lock while it waits)."""


class _Job:
    __slots__ = ("key", "gen", "name", "st", "inp", "look", "state", "ev", "out", "late")

    def __init__(self, key, name, st, inp, look):
        self.key, self.gen, self.name, self.st, self.inp, self.look = key, None, name, st, inp, look
        self.state, self.ev, self.out, self.late = "new", _th.Event(), None, False


def _worker(t3):
    """The planner process for this world (started, or started again: dead, or another world's). The dispatcher's only,
    under no lock: it publishes a new one in _WORKER (under _CV) only if its job still stands (review B1)."""
    import subprocess
    import sys
    from db import world_paths
    with _CV:
        w = _WORKER[0]
        if w is not None and w.poll() is None and _WORKER[1] == t3:
            return w
        _WORKER[0] = None
    _kill(w)
    # (a venv's python.exe on Windows is a LAUNCHER whose child is the real interpreter: killing the launcher orphans
    # it - the base interpreter is run with the venv named, as multiprocessing's spawn does, so the pid is the worker's)
    exe = (getattr(sys, "_base_executable", None) if os.name == "nt" else None) or sys.executable
    env = dict(os.environ, __PYVENV_LAUNCHER__=sys.executable) if exe != sys.executable else dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    if t3 != os.path.join(world_paths.STATIC_ASSETS_DIR, "tier3"):
        env["SOVEREIGN_WORLD_DIR"] = os.path.dirname(os.path.dirname(t3))
    else:
        env.pop("SOVEREIGN_WORLD_DIR", None)
    try:
        err = sys.stdout.fileno()          # (its prints into the server's own log: never a pipe nobody drains)
    except Exception:
        err = None
    w = subprocess.Popen([exe, os.path.join(os.path.dirname(os.path.abspath(__file__)), "estate_worker.py")],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, env=env, cwd=world_paths.BACKEND_DIR,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    print(f"[estate] planner worker started (pid {w.pid})")
    return w


def _kill(w):
    """Kill THIS worker (never 'whichever is current'). Never raises."""
    try:
        if w is not None and w.poll() is None:
            w.kill()
            w.wait(5)
            print(f"[estate] planner worker stopped (pid {w.pid})")
    except Exception:
        pass
    for p in (w.stdin, w.stdout) if w is not None else ():
        try: p and p.close()
        except Exception: pass


def _stop_worker():
    with _CV:
        w, _WORKER[0] = _WORKER[0], None
    _kill(w)


def _timeout(w, job):
    """(review S1) The job's watchdog: past JOB_TIMEOUT_S its worker is killed - the job one failed try."""
    with _CV:
        if _RUN[0] is not job:
            return
        job.late = True
    print(f"[estate] {job.key[1]}: estate: the planner worker hung past {JOB_TIMEOUT_S:.0f} s: killed")
    _kill(w)


def _dispatch():
    """The dispatcher thread: one queued job at a time to the worker, its answer kept for the commit. It survives any
    error (review S1): the job it was on ends, its waiters woken, and the next is taken."""
    import pickle
    while True:
        job = out = None
        try:
            with _CV:
                while not _QUEUE:
                    if _WORKER[0] is None: _CV.wait()
                    elif not _CV.wait(WORKER_IDLE_S) and not _QUEUE:
                        w_, _WORKER[0] = _WORKER[0], None
                        _CV.release()
                        try: _kill(w_)
                        finally: _CV.acquire()
                job = _QUEUE.pop(0)
                job.state, _RUN[0] = "running", job
            w = None
            try:
                w = _worker(job.key[0])
                with _CV:       # (review B1: cancelled while it started - the kill it asked for honoured here)
                    live = job.state == "running" and job.gen == _GEN[0]
                    if live:
                        _WORKER[0], _WORKER[1] = w, job.key[0]
                if not live:
                    _kill(w)
                    continue
                timer = _th.Timer(JOB_TIMEOUT_S, _timeout, (w, job))
                timer.daemon = True
                timer.start()
                try:
                    pickle.dump((job.key[1], job.name, job.st, job.inp), w.stdin, protocol=pickle.HIGHEST_PROTOCOL)
                    w.stdin.flush()
                    _ok, out = pickle.load(w.stdout)      # ("ok", result) | ("err", the exception: the try's failure)
                finally:
                    timer.cancel()
            except BaseException as exc:      # (the worker died, hung or was killed: one failed try, unless cancelled)
                with _CV:
                    if _WORKER[0] is w:
                        _WORKER[0] = None
                _kill(w)
                out = RuntimeError(f"the planner worker hung past {JOB_TIMEOUT_S:.0f} s" if job.late else
                                   f"the planner worker died mid-job ({type(exc).__name__})")
        except BaseException as exc:
            out = RuntimeError(f"the estate dispatcher failed ({type(exc).__name__}: {exc})")
            print(f"[estate] {out}")
        finally:
            if job is not None:
                with _CV:
                    if _RUN[0] is job:
                        _RUN[0] = None
                    if job.state == "running" and job.gen == _GEN[0] and out is not None:
                        job.state, job.out = "done", out
                        _READY[job.key] = job
                        while len(_READY) > QUEUE_MAX:     # (results nobody came back for: the oldest dropped unwritten)
                            _READY.pop(next(iter(_READY))).state = "cancelled"
                    elif job.state == "running":
                        job.state = "cancelled"
                    job.ev.set()


def _wkey(fort_id):
    from db import world_paths
    return (world_paths.tier3_dir(), str(fort_id))


def failed_path(fort_id):
    return layout_path(fort_id)[:-len(".json")] + ".failed"


def code_rev():
    return ESTATE_PLANNER_REV


def _tries(fort_id):
    """This planner revision's failed tries (est_<fort>.failed {code, tries, reason}; another revision's is removed)."""
    try:
        with open(failed_path(fort_id), "r", encoding="utf-8") as fh:
            rec = json.load(fh)
    except OSError:
        return 0
    except ValueError:
        rec = None
    if isinstance(rec, dict) and rec.get("code") == code_rev():
        return int(rec.get("tries") or 0)
    _rm(failed_path(fort_id))
    return 0


def _rm(path):
    try:
        os.remove(path)
    except OSError:
        pass


def castle_feature(lay):
    return next((f for f in (lay or {}).get("features") or [] if f.get("kind") == "castle"), None)


def load_layout(fort_id):
    """The stored estate layout, or None. Read-only."""
    try:
        with open(layout_path(fort_id), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def feature_hash(fort_id):
    """The stamp a derived grounds layout carries (`derived_from.estate`): a hash of the stored castle feature, re-read
    when the file changes. None without a stored estate."""
    import hashlib
    p = layout_path(fort_id)
    try:
        st = os.stat(p)
    except OSError:
        return None
    key = (st.st_mtime_ns, st.st_size)
    hit = _HASH.get(p)
    if hit is not None and hit[0] == key:
        return hit[1]
    cf = castle_feature(load_layout(fort_id))
    h = None if cf is None else hashlib.sha1(json.dumps(cf, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
    _HASH[p] = (key, h)
    return h


def is_stale(fort_id, layout):
    """A stamped derived grounds view whose estate has moved on, or a FALLBACK view (`derived_from.fallback`: the grounds a
    marked fort was served while its estate failed) once the estate stands. Unstamped: not stale - kept, never re-derived."""
    d = (layout or {}).get("derived_from")
    if isinstance(d, dict) and d.get("fallback"):
        return feature_hash(fort_id) is not None
    return isinstance(d, dict) and d.get("estate") is not None and d.get("estate") != feature_hash(fort_id)


def restash(fort_id, cplan):
    """(review B1) Before a derived view is laid: the plan's castle stash re-read from the STORE, or dropped when it names
    an estate never committed (a crash between the writes). Every other fort's plan comes back untouched."""
    from db import castle_fit, castle_plan
    site = cplan.get("site") if isinstance(cplan, dict) else None
    if not isinstance(site, dict):
        return cplan
    tc, lay = site.get("town_castle"), load_layout(fort_id)
    ts = castle_fit.town_stash(lay, fort_id, hf_id=estate_id(fort_id)) if lay else None
    if ts == tc or (ts is None and (tc or {}).get("hf_id") != estate_id(fort_id)):
        return cplan
    if ts is None:
        site.pop("town_castle", None)
    else:
        site["town_castle"] = ts
    castle_plan._resave_plan(fort_id, cplan, "estate castle (re-read)")      # (unsaved: this derive reads it all the same)
    return cplan


def _fort(conn, fort_id):
    res = conn.execute("MATCH (f:LocationNode {id: $f}) WHERE f.type = 'Fortification' RETURN f.name, f.blob", {"f": str(fort_id)})
    if not res.has_next():
        return None, None, None
    name, raw = res.get_next()
    try:
        blob = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
    except ValueError:
        blob = {}
    blob = blob if isinstance(blob, dict) else {}
    st = blob.get("setting") if isinstance(blob.get("setting"), dict) else None
    return name, st, blob.get("town_joint") or blob.get("town_fit_pre")


def _write_atomic(path, data):
    """Temp file + os.replace (no reader sees half a file; a reader holding it open on Windows is waited out, as
    world_manager.write_json_atomic does); the temp removed on any failure, never masking the failure."""
    import time
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{_th.get_ident()}.tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
        for i in range(6):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if i == 5:
                    raise
                time.sleep(0.1 * (i + 1))
    except BaseException:
        _rm(tmp)
        raise


def _due(conn, fort_id):
    """(name, setting) of a marked fort whose estate is still to build, else the answer: None (unmarked), "cached"
    (built), "held" (marked, not to be tried now: given up, too soon after a failure, or drawn on other ground)."""
    import time
    name, st, jt = _fort(conn, fort_id)
    if not marked(st, jt):
        return None
    if os.path.exists(layout_path(fort_id)) and os.path.exists(heightmap_path(fort_id)):
        _DONE.add(_wkey(fort_id))
        return "cached"
    if (_wkey(fort_id) in _SKIP or _tries(fort_id) >= MAX_TRIES
            or time.monotonic() - _LAST_FAIL.get(_wkey(fort_id), -1e9) < RETRY_S):
        return "held"
    from db import generate_on_demand as god
    old = god.load_cached_layout(fort_id)
    if old is not None and not isinstance(old.get("derived_from"), dict):
        print(f"[estate] {fort_id}: estate: skipped cached (a grounds layout is already drawn)")
        _SKIP.add(_wkey(fort_id))
        return "held"
    return name, st


def _hamlet_keep(conn, fort_id):
    try:
        r = conn.execute("MATCH (:LocationNode {id: $h})-[:CONTAINS]->(b:LocationNode {type: 'Structure'}) "
                         "RETURN b.local_x, b.local_y, b.width, b.height, b.blob", {"h": hamlet_place_id(fort_id)})
        return [_house_lot({}, float(b.get("local_x", lx)), float(b.get("local_y", ly)), float(w), float(l), float(b.get("angle") or 0.0), b.get("ground_y"))["footprint"]
                for lx, ly, w, l, raw in (r.get_next() for _ in iter(r.has_next, False)) for b in (_blob({"blob": raw}),) if "hamlet_lot" in b]
    except Exception: return []


def _gather(conn, fort_id, due, look=False):
    """Half 1, the calling thread's: the household topped up and the plan's facts read -> a _Job, or "held"."""
    from db import castle_plan
    from db.household_generator import ensure_castle_household
    ensure_castle_household(conn, fort_id)
    inp = castle_plan.plan_inputs(conn, fort_id)
    if inp.get("plan") is not None and not _on_estate(inp["plan"]):
        print(f"[estate] {fort_id}: estate: skipped cached (the plan is solved on other ground)")
        _SKIP.add(_wkey(fort_id))
        return "held"
    inp["places"] = _quarries(conn, fort_id, due[1])     # (estates-int2: E4a's real quarries, for extras)
    inp["hamlet_keep"] = _hamlet_keep(conn, fort_id)
    return _Job(_wkey(fort_id), due[0], due[1], inp, look)


def _quarries(conn, fort_id, st):
    """The county's wild Quarry landmarks (poi_generator: a Structure under a wild place, blob kind "Quarry") standing
    on the estate, in estate metres ({id, kind, x, z}): the estate's square is centred on the fort's node (hamlet_people's
    frame). [] on any failure - extras then lays no quarry, as before."""
    try:
        size = float((st or {}).get("estate_m") or 0)
        r = conn.execute("MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y", {"f": fort_id})
        if not size or not r.has_next():
            return []
        fx, fy = (float(v) for v in r.get_next())
        r = conn.execute("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(:LocationNode {id: $f}) "
                         "MATCH (c)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) "
                         "WHERE s.blob CONTAINS '\"Quarry\"' RETURN s.id, s.x, s.y, s.blob ORDER BY s.id", {"f": fort_id})
        out = []
        while r.has_next():
            sid, sx, sy, b = r.get_next()
            x, z = (float(sx) - fx) * M_PER_UNIT + size / 2.0, (float(sy) - fy) * M_PER_UNIT + size / 2.0
            if str(_blob({"blob": b}).get("kind") or "") == "Quarry" and 0.0 <= x <= size and 0.0 <= z <= size:
                out.append({"id": sid, "kind": "Quarry", "x": round(x, 2), "z": round(z, 2)})
        return out
    except Exception as exc:
        print(f"[estate] {fort_id}: quarries unread ({type(exc).__name__}: {exc})")
        return []


def _on_estate(cplan):
    return bool((((cplan or {}).get("site") or {}).get("ground") or {}).get("estate"))


def _solve(fort_id, name, st, inp):
    """Half 2, PURE (the worker process's; no conn, nothing written): -> (plan, (layout, heightfield, stash) | the
    exception the estate's planning raised | None when the plan stands on other ground)."""
    from db import castle_fit, castle_grounds as cg, castle_plan, castle_site as cs, town_castle as tc
    cplan = inp.get("plan") or castle_plan.solve_inputs(fort_id, inp)
    if not _on_estate(cplan):
        return cplan, None
    try:
        S = int(round(float(cplan["grounds_size"])))
        nat = cs.natural_ground(fort_id, st, cplan, S)
        lay0 = cg.build_castle_grounds_layout(fort_id, name or fort_id, 0.0, 0.0, plan=cplan,
                                              ground=nat[0] if nat else None, town=False)
        keep = next(b for b in lay0["buildings"] if b["name"] == "Keep")
        fit = tc.fit_house(cplan, lay0, cs.served_massing(cplan, keep), 2, {"stand": ESTATE_KIND})
        lay, hf = plan(fort_id, st, cplan, fit, heightfield=True, places=inp.get("places"), hamlet_keep=inp.get("hamlet_keep"))
        ts = castle_fit.town_stash(lay, fort_id, hf_id=estate_id(fort_id))
        if not ts:
            raise ValueError("the estate laid no castle feature")
        return cplan, (lay, hf, ts)
    except Exception as exc:
        return cplan, exc


def _commit(conn, fort_id, job, hamlet=True):
    """Half 3, on the calling request thread under its _generation_lock (review B3): the plan's writes, then heightmap
    -> stash -> estate file, each atomic, the estate file last (it is what `done` means); a failure takes back what it
    wrote. A job of another world or generation is dropped unwritten (no try counted); one whose facts moved since its
    gather (review S: the envelope, or the plan on disk) -> "replan": gathered and planned again, never written stale."""
    from db import castle_envelope, castle_plan
    from db.town_plan import HEIGHT_SCALE
    if _wkey(fort_id) != job.key or job.gen != _GEN[0]:
        print(f"[estate] {fort_id}: estate: planning discarded (the world was saved, closed or changed under it)")
        return "replan"
    try:
        if isinstance(job.out, BaseException):
            raise job.out
        cplan, got = job.out
        env, disk = castle_envelope.read(conn, fort_id), castle_plan.load_cached_plan(fort_id)
        same = (lambda a, b: _bare(a) == _bare(b))
        if env != job.inp.get("env") or (job.inp.get("plan") is not None and (disk is None or not same(disk, job.inp["plan"])))\
                or (job.inp.get("plan") is None and disk is not None and disk.get("envelope") == env and not same(disk, cplan)):
            print(f"[estate] {fort_id}: estate: its facts moved while it was planned (envelope or plan): planned again")
            return "replan"
        if job.inp.get("plan") is None and (disk is None or not same(disk, cplan)):
            castle_plan.commit_plan(conn, fort_id, cplan, env)   # (the solve kept even if the estate fails; a stale disk
                                                                 # plan, another envelope's, replaced)
        if got is None:
            print(f"[estate] {fort_id}: estate: skipped cached (the plan is solved on other ground)")
            _SKIP.add(job.key)
            return "held"
        if isinstance(got, BaseException):
            raise got
        lay, hf, ts = got
        if os.path.exists(layout_path(fort_id)) and os.path.exists(heightmap_path(fort_id)):
            return "cached"
        cur = castle_plan.load_cached_plan(fort_id) or cplan     # (re-read: another writer may have stamped it since)
        prev = (cur.get("site") or {}).get("town_castle")
        _write_atomic(heightmap_path(fort_id), (np.asarray(hf, dtype=np.float32) * HEIGHT_SCALE).astype(np.float32).tobytes())
        try:
            cur.setdefault("site", {})["town_castle"] = ts
            if not castle_plan._resave_plan(fort_id, cur, "estate castle"):
                raise OSError("the estate castle's stash was not saved")
            _write_atomic(layout_path(fort_id), json.dumps(lay))
        except BaseException:
            cur["site"]["town_castle"] = prev
            if prev is None:
                cur["site"].pop("town_castle")
            castle_plan._resave_plan(fort_id, cur, "estate castle (taken back)")
            _rm(heightmap_path(fort_id))
            raise
    except Exception as exc:
        _fail(fort_id, exc)
        return "held"
    _DONE.add(job.key)
    _rm(failed_path(fort_id))      # (a try that failed before: recovered)
    print(f"[estate] {fort_id}: estate: done ({int(lay['estate_m'])} m, {len(castle_feature(lay).get('lots') or [])} lots;"
          f" committed on thread {_th.current_thread().name})")
    if hamlet: hamlet_hook(conn, fort_id, lay)
    return "built"


def _bare(cplan):
    """A plan without its castle stash (the one thing a commit stamps on it) - for 'the same plan' checks."""
    p = dict(cplan or {})
    p["site"] = {k: v for k, v in (p.get("site") or {}).items() if k != "town_castle"}
    return json.dumps(p, sort_keys=True, default=str)


def hamlet_hook(conn, fort_id, lay=None):
    """(E8b) The hamlet's people reconciled - when the layout rolls a hamlet OR a hamlet place already stands (a
    re-derive that rolls none still reconciles it: its standing houses listed back) - and the layout saved through the
    one writer. (estates-int2: named apart from the planner's `hamlet`, which dress calls.) Never raises."""
    lay = lay or load_layout(fort_id)
    if not lay:
        return None
    try:
        if not (lay.get("hamlet") or conn.execute(
                "MATCH (l:LocationNode {id: $i}) RETURN l.id", {"i": hamlet_place_id(fort_id)}).has_next()):
            return None
        before = json.dumps(lay, sort_keys=True, default=str)
        ham = lay.get("hamlet") or {"estate_m": int(lay.get("estate_m") or lay.get("size") or 600)}
        got = hamlet_people(conn, fort_id, ham)      # ({houses, people, place_id}; the hamlet dict updated in place)
        if ham.get("lots") and not lay.get("hamlet"):
            lay["hamlet"] = ham
        if json.dumps(lay, sort_keys=True, default=str) != before:     # (review nit: saved only when it changed)
            save_layout(fort_id, lay)
        return got
    except Exception as exc:
        print(f"[estate] {fort_id}: hamlet people failed ({type(exc).__name__}: {exc})")
        return None


def heal_hamlet(conn, fort_id):
    """(estates-scene2 review B1) A built estate whose hamlet cottages are not all raised (hamlet_hook failed after the
    commit, which it never undoes): the hook again, on each serve until every cottage stands. Under the caller's
    _generation_lock; never raises (hamlet_hook's own catch)."""
    lay = load_layout(fort_id) if os.path.exists(layout_path(fort_id)) else None
    if any(not q.get("structure_id") for q in ((lay or {}).get("hamlet") or {}).get("lots") or []):
        print(f"[estate] {fort_id}: the hamlet's cottages not all raised: the hook again")
        hamlet_hook(conn, fort_id, lay)


def save_layout(fort_id, lay):
    """The one writer of a BUILT estate's file after its commit (E8b: the hamlet cottages' structure ids): the castle
    feature must be the stored one - an estate is never re-planned, so every derived view stays valid."""
    if castle_feature(lay) != castle_feature(load_layout(fort_id)):
        raise ValueError("estate.save_layout: the castle feature differs from the stored estate's")
    _write_atomic(layout_path(fort_id), json.dumps(lay))


def _fail(fort_id, exc):
    import time
    _LAST_FAIL[_wkey(fort_id)] = time.monotonic()
    n = _tries(fort_id) + 1
    print(f"[estate] {fort_id}: estate: failed, try {n}/{MAX_TRIES} ({type(exc).__name__}: {exc}); the fort keeps today's grounds")
    try:
        _write_atomic(failed_path(fort_id), json.dumps({"code": code_rev(), "tries": n, "reason": f"{type(exc).__name__}: {exc}"}))
    except OSError:
        pass


def built(fort_id):
    return _wkey(fort_id) in _DONE and os.path.exists(layout_path(fort_id)) and os.path.exists(heightmap_path(fort_id))


def busy():
    with _CV: return bool(_QUEUE or _RUN[0] or any(not j.look for j in _READY.values()))


def _find(key):
    """(under _CV) The fort's queued or running job, else None."""
    r = _RUN[0]       # (review B1: a cancelled job still on the worker is no one's: never answered "building" for)
    return r if r is not None and r.key == key and r.state != "cancelled" else next((j for j in _QUEUE if j.key == key), None)


def running(fort_id, waited=False):
    """The fort's estate is queued or on the worker now (no database read); `waited`: someone waits on it now (a
    queued look jumps ahead)."""
    with _CV:
        q = _find(_wkey(fort_id))
        if waited and q is not None and q.look and q.state == "queued":
            _QUEUE.remove(q)
            q.look = False
            _enqueue(q)
        return q is not None


def _enqueue(job):
    """(under _CV) A waited job goes ahead of every look; past QUEUE_MAX the oldest LOOK is dropped (its waiters
    woken), never a waited one. The dispatcher started on the first job."""
    _QUEUE.insert(len(_QUEUE) if job.look else next((i for i, j in enumerate(_QUEUE) if j.look), len(_QUEUE)), job)
    while len(_QUEUE) > QUEUE_MAX:
        old = next((j for j in _QUEUE if j.look), None)
        if old is None:
            break
        _QUEUE.remove(old)
        old.state = "cancelled"
        old.ev.set()
        print(f"[estate] {old.key[1]}: estate: a map look's planning dropped (the queue is full)")
    if job.state == "new":
        job.state = "queued"
    if not any(t.name == "estate-dispatch" for t in _th.enumerate()):
        _th.Thread(target=_dispatch, name="estate-dispatch", daemon=True).start()
    _CV.notify_all()


def step(conn, fort_id, look=False, hamlet=True):
    """One step of a MARKED lone fort's first-need build, never waiting: a finished planning committed here, else the
    planning queued for the worker (its facts gathered here; `look` a map look's, behind every waited one) ->
    "built" | "cached" | "building" (queued or planned: ask again) | "held" (marked, not to be built now: the fort
    keeps today's grounds) | None (unmarked: nothing changes). The caller holds world_api._generation_lock (or is the
    forge's only thread); never in a transaction."""
    wm = sys.modules.get("world_manager")
    if wm is not None and wm.is_closing(): return "building"
    fort_id, key = str(fort_id), _wkey(fort_id)
    if built(fort_id):
        return "cached"
    no_gate = BACKGROUND and wm is not None and not getattr(wm._bg_tls, "writing", 0)
    with _CV:
        job = _READY.get(key) if no_gate else _READY.pop(key, None)
        gen = _GEN[0]
        if job is None and running(fort_id, waited=not look):      # (_CV is re-entrant; a look now waited on jumps ahead)
            return "building"
    if job is not None:
        if no_gate: return "building"
        got = _commit(conn, fort_id, job, hamlet=hamlet)
        if got != "replan":
            _REPLANS.pop(key, None)
            return got
        n = _REPLANS[key] = _REPLANS.get(key, 0) + 1
        if n >= MAX_REPLANS:        # (review S3: its facts keep moving - one failed try, never an endless re-planning)
            _REPLANS.pop(key, None)
            _fail(fort_id, RuntimeError(f"its facts moved while it was planned, {n} times in a row"))
            return "held"
    due = _due(conn, fort_id)
    if not isinstance(due, tuple):
        return due
    if no_gate: return "building"
    job = _gather(conn, fort_id, due, look)
    if not isinstance(job, _Job):
        return job
    with _CV:
        if gen != _GEN[0]:          # (cancelled while it gathered: nothing queued; the next visit plans again)
            return "building"
        job.gen = gen
        _enqueue(job)
        n = len(_QUEUE)
        if job.state != "queued":       # (a look dropped at once: the queue full of waited ones)
            return "building"
    print(f"[estate] {fort_id}: estate: queued for the planner worker ({'a look' if look else 'waited'}, {n} queued;"
          f" gathered on {_th.current_thread().name})")
    return "building"


def ensure(conn, fort_id):
    """The estate built NOW for a caller that may wait (the forge's _birth_estates, a script): step, the planning waited
    for holding no lock, step again (the commit on this thread). Idempotent; never raises. -> as step, never "building"."""
    st = step(conn, fort_id)
    for _ in range(4 * MAX_REPLANS):      # (review S3: bounded - a planning cancelled again and again gives up)
        if st != "building":
            return st
        wait(fort_id, None)
        st = step(conn, fort_id)
    return "held" if st == "building" else st


def need(conn, fort_id, hamlet=True):
    """For a caller holding the request locks (ensure_poi_grounds_layout, ensure_poi_structures): in the server
    (BACKGROUND) never waits - raises Busy while the estate is planned; elsewhere ensure."""
    st = step(conn, fort_id, hamlet=hamlet) if BACKGROUND else ensure(conn, fort_id)
    if st == "building":
        raise Busy(str(fort_id))
    return st


def cancel_all(label=""):
    """(world_manager: a save, a quit, a restart) Every job dropped - queued, on the worker, or done and not committed:
    its waiters WOKEN at once (wait answers "cancelled"), its result never committed. A running job's worker is killed
    (a quit kills it always): the next visit plans again on a fresh one."""
    with _CV:
        _GEN[0] += 1
        dead = _QUEUE + [j for j in (_RUN[0],) if j is not None] + list(_READY.values())
        busy = _RUN[0] is not None
        _QUEUE.clear()
        _READY.clear()
        for j in dead:
            j.state = "cancelled"
            j.ev.set()
        w = None        # (review B1: THIS worker, taken under _CV - never one started after; one still starting is
        if busy or label != "save":     # killed by the dispatcher, which finds its job cancelled)
            w, _WORKER[0] = _WORKER[0], None
    _kill(w)
    if dead:
        print(f"[estate] {label}: {len(dead)} estate planning(s) cancelled")


def wait(fort_id, timeout):
    """Wait - holding NO lock - for the fort's job to end -> "none" (no job) | "done" | "cancelled" | "timeout"."""
    with _CV:
        key = _wkey(fort_id)
        job = _find(key) or _READY.get(key)
    if job is None:
        return "none"
    if not job.ev.wait(timeout):
        return "timeout"
    return "cancelled" if job.state == "cancelled" else "done"


import atexit as _atexit
_atexit.register(_stop_worker)      # (no orphan worker when the server ends)
try: import world_manager as _wm_exit; _wm_exit.register_pre_exit(_stop_worker)
except Exception: pass
