"""Shared measures for the FIT probes (PLAN_FIT FIT-6): over a SAMPLE of db/fixtures/castle_fit_fixtures.json seats,
the fit (castle plan -> grounds -> castle_envelope.castle_fit, as castle_fixtures forges it) and the town planned
with it, measured once. town_castle_joint_probe, town_walls_dormant_probe and castle_terrain_probe each read their
own slice of analyse(). Not a probe itself. The ground is the natural ground (PLAN_T T1): nothing here assumes a terrace."""
import contextlib
import io
import json
import os
import tempfile

from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

SAMPLE = int(os.environ.get("SOVEREIGN_FIT_PROBE_SEATS", "16"))


def polys(rec, K=(0.0, 0.0)):
    """[[ring, holes...], ...] (relative to K) -> one shapely geometry in the town frame."""
    g = unary_union([Polygon(p[0], p[1:]).buffer(0) for p in rec]) if rec else None
    return affinity.translate(g, K[0], K[1]) if g is not None else None


def sample(seats, n=None):
    """Every citadel seat (up to 4) and the joined seats spread evenly: SAMPLE in all."""
    cit = [s for s in seats if s["form"] == "citadel"][:4]
    jn = [s for s in seats if s["form"] != "citadel"]
    k = max(1, (n or SAMPLE) - len(cit))
    return cit + [jn[int(i * len(jn) / k)] for i in range(min(k, len(jn)))]


def seat_fit(s, joint=None):
    """(plan, fit) of one seat: the castle planned on its own pre-joint site, then castle_fit of its served grounds."""
    from db import castle_envelope as ce
    from db import castle_plan as cp
    from db import castle_site as cs
    from db.castle_grounds import build_castle_grounds_layout
    f = s["fort"]
    st, pre, env = f["setting"], f["town_fit_pre"], dict(f.get("envelope") or {})
    with contextlib.redirect_stdout(io.StringIO()):
        p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=env, site_src={"setting": st, "joint": joint or pre})
        nat = cs.natural_ground(f["id"], st, p, int(round(float(p["grounds_size"]))), joint or pre, None) if p.get("site") else None
        lay = build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=env, ground=nat[0] if nat else None)
        keep = next((b for b in lay.get("buildings") or [] if b.get("name") == "Keep"), None)
        return p, ce.castle_fit(p, lay, cs.served_massing(p, keep)), lay


def town(s, fit):
    from db import town_layout
    blob = json.loads(json.dumps(s["town"]["blob"]))
    blob["setting"]["castle"].pop("fit", None)
    if fit is not None:
        blob["setting"]["castle"]["fit"] = fit
    blob = json.loads(json.dumps(blob))          # what the lazy path reads back
    with contextlib.redirect_stdout(io.StringIO()):
        return town_layout.plan_v2(s["town"]["id"], town_layout.kind_for(s["town"]["type"], blob, s["town"].get("name", "")), blob)


def _wsig(lay):
    w = lay.get("walls")
    return None if not w else (w.get("built", True), w.get("kind"))


def measure(s, rebuild=True):
    from db import castle_envelope as ce
    from db import town_plan as tp
    plan, fit, glay = seat_fit(s)
    lay, lay2, sq = town(s, fit), town(s, fit), town(s, None)
    cf = next(f for f in lay["features"] if f.get("kind") == "castle")
    K = (float(cf["x"]), float(cf["z"]))
    r = {"tag": "[fit %s %s %s]" % (s["form"], "walled" if fit["walled"] else "unwalled", s["town"]["id"][-8:]),
         "form": s["form"], "walled": bool(fit["walled"]), "fit": fit, "plan": plan, "lay": lay, "cf": cf, "K": K,
         "same_walls": _wsig(lay) == _wsig(sq),               # F0-3: presence / built / kind do not depend on the fit
         "deterministic": json.dumps(lay, sort_keys=True) == json.dumps(lay2, sort_keys=True)}
    ward, moat, reserve = polys(fit["ward"], K), polys(fit["moat"], K), polys(fit["reserve"], K)
    fc = polys(fit["forecourt"], K)
    tw = unary_union([Point(K[0] + x, K[1] + z).buffer(d / 2.0) for x, z, d in fit["towers"]]) if fit["towers"] else None
    stone = unary_union([g for g in (ward, moat, tw) if g is not None])
    ko = polys(cf["reserve"]) if cf.get("reserve") else Polygon(cf["poly"]).buffer(0)
    if cf.get("country"):
        ko = ko.union(Polygon(cf["country"]).buffer(0))
    ko = ko.union(polys(cf["forecourt"])) if cf.get("forecourt") else ko
    r["stone_out"] = stone.difference(ko.buffer(0.05)).area
    r["plots_near"] = sum(1 for p in lay["plots"] if Polygon(p["poly"]).distance(reserve) < 4.0 - 0.05)
    r["plots_fc"] = sum(1 for p in lay["plots"] if Polygon(p["poly"]).intersection(fc).area > 0.5)
    r["bldg_in_reserve"] = sum(1 for b in lay["buildings"] if "w" in b and tp.footprint(b).intersection(reserve).area > 0.5)
    r["road_in_reserve"] = sum(1 for rd in lay["roads"] if LineString([(rd["x1"], rd["z1"]), (rd["x2"], rd["z2"])]).intersection(reserve).length > 1.0)
    ap = Point(K[0] + fit["approach"][0], K[1] + fit["approach"][1])
    r["gate_d"] = min(Point(x, z).distance(ap) for rd in lay["roads"] for x, z in ((rd["x1"], rd["z1"]), (rd["x2"], rd["z2"])))
    tj = tp.town_joint(lay)
    r["joint_ok"] = bool(tj and tj.get("fit") is True and tj.get("size") == lay["size"] and tj.get("gate") is not None
                         and abs(tj["facing_deg"] - fit["facing_deg"]) < 0.01 and cf.get("facing_deg") == fit["facing_deg"])
    # a rebuild on the fitted joint keeps the gate and facing; the grounds' lots as the town now serves them vs the fit's
    if rebuild:
        # the joint as play hands it to a rebuild: castle_fit.ensure stores it through first_build (the first
        # build's grounds size, crown and site square), not town_plan's export alone
        from db import castle_fit as _cfit
        plan2, fit2, glay2 = seat_fit(s, _cfit.first_build(plan, tj))
        r["rebuild_gate_d"] = ((fit2["gate"][0] - fit["gate"][0]) ** 2 + (fit2["gate"][1] - fit["gate"][1]) ** 2) ** 0.5
        r["rebuild_facing_eq"] = abs(fit2["facing_deg"] - fit["facing_deg"]) < 0.01
        lots = lambda L: sorted((round(b["x"]), round(b["z"])) for b in L.get("buildings") or [] if "w" in b)  # noqa: E731
        r["lots_eq"] = lots(glay) == lots(glay2)
    r["reserve_area"], r["moat_area"] = reserve.area, (moat.area if moat is not None else 0.0)
    r["ward_margin_area"] = ward.buffer(ce.CASTLE_FIT_MARGIN_M).area
    r["ceiling_area"] = float(s["fort"]["setting"].get("castle", {}).get("grounds_m") or s["town"]["blob"]["setting"]["castle"]["grounds_m"]) ** 2
    r["first_build_junctions"] = ((plan.get("site") or {}).get("joint") or {}).get("junctions")
    w = lay.get("walls")
    r["w"] = w
    if not w:
        return r
    r["built"] = w.get("built", True)
    wl = unary_union([LineString(l) for l in (w.get("lines") or w.get("line") or []) if len(l) >= 2])
    js = [tuple(map(float, j)) for j in w.get("junctions") or []]
    gt = {tuple(t) for t in fit["gate_towers"]}
    T = [(K[0] + x, K[1] + z, d) for x, z, d in fit["towers"] if (x, z, d) not in gt]
    r["junctions"] = js
    r["snap_far"] = sum(1 for j in js if min((((j[0] - x) ** 2 + (j[1] - z) ** 2) ** 0.5 for x, z, _d in T), default=1e9) > 0.5)
    arcs = [LineString(a) for a in w.get("castle_arc") or []]
    r["arcs"] = len(arcs)
    r["arc_on_line"] = bool(w.get("castle_arc_on_line"))
    # the junction towers' bodies stand 1-6 m inside the ward outline: exempt them from "the wall crosses the court"
    jd = unary_union([Point(j).buffer(d / 2.0 + 0.5) for j in js for x, z, d in T if ((j[0] - x) ** 2 + (j[1] - z) ** 2) ** 0.5 < 0.6]) if js else None
    wl_ = wl.difference(jd) if jd is not None and not jd.is_empty else wl
    r["court_cut"] = wl_.intersects(ward.buffer(-1.0))
    r["moat_cut"] = moat is not None and wl_.intersection(moat).length > 0.5
    r["n_junc"] = len(js)
    jt = [t for t in w.get("towers") or [] if t["kind"] == "junction"]
    r["junc_towers_ok"] = len(jt) == len(js) and all(t.get("castle_tower") for t in jt) if fit["walled"] else len(jt) == len(js)
    # an open end by the castle (not on a bank or a cliff): a raider's gap
    water = tp.layout_water(lay)
    scs = [Polygon(p["poly"]).buffer(0) for p in (lay.get("ground") or {}).get("patches") or []
           if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3]
    scarp = unary_union(scs) if scs else None
    r["open_end"] = sum(1 for t in w.get("towers") or [] if t["kind"] == "end" and reserve.distance(Point(t["x"], t["z"])) < 30.0
                        and not (water is not None and water.distance(Point(t["x"], t["z"])) < 6.0)
                        and not (scarp is not None and scarp.distance(Point(t["x"], t["z"])) < 6.0))
    # a house under the wall, a wall through the grounds' lots outside the ward
    things = [Polygon(p["poly"]) for p in lay["plots"]] + [tp.footprint(b) for b in lay["buildings"] if "w" in b]
    r["house_cut"] = sum(1 for g in things if g.buffer(-0.05).intersects(wl))
    if w.get("poly") and s["form"] == "citadel":
        r["encl_holds"] = Polygon(w["poly"]).buffer(0.5).contains(reserve.buffer(10.0))
    if not fit["walled"] and arcs:
        ext = unary_union([g.exterior for g in getattr(ward, "geoms", [ward])])
        discs = unary_union([Point(x, z).buffer(d / 2.0 + 0.5) for x, z, d in T]) if T else None
        rest = [g for a in arcs for g in tp._lines_of(a.difference(discs) if discs is not None else a)]
        r["arc_dev"] = max([0.0] + [max(Point(g.interpolate(i / 20.0, normalized=True)).distance(ext) for i in range(21)) for g in rest])
        r["arc_gate_d"] = min(a.distance(Point(K[0] + fit["gate"][0], K[1] + fit["gate"][1])) for a in arcs)
    return r


_CACHE = {}


def analyse(n=None, rebuild=True):
    """measure() over the sample, once per process: [(seat, record | None, error)]."""
    if not _CACHE:
        from db import castle_fixtures as cfx
        os.environ.setdefault("SOVEREIGN_WORLD_DIR", tempfile.mkdtemp(prefix="fit_probe_kit_"))
        for s in sample(cfx.load_fit()["seats"], n):
            try:
                _CACHE[s["town"]["id"]] = (s, measure(s, rebuild), None)
            except Exception as e:  # noqa: BLE001
                _CACHE[s["town"]["id"]] = (s, None, repr(e))
    return list(_CACHE.values())


def seats(rule=2):
    """(PLAN_CT CT-1p) The 64 fit seats lifted to castle fit_rule `rule` in memory (until CT-4 forges rule-2 seats):
    each a deep copy whose town blob carries setting.castle fit_rule = rule and no fit or stamped spot."""
    from db import castle_fixtures as cfx
    out = []
    for s in cfx.load_fit()["seats"]:
        s = json.loads(json.dumps(s))
        cs = s["town"]["blob"]["setting"]["castle"]
        cs.pop("fit", None), cs.pop("spot", None)
        cs["fit_rule"] = rule
        out.append(s)
    return out
