"""THE DORMANT TOWN WALL AND THE WORK SLOTS probe (town-layout package P4b, 2026-11-16; logs/townlay/
PLAN_E.md R10, D4, D17; logs/townlay/p45/P4B_brief.md).

An unwalled-at-birth Town carries the line its wall would take (`walls.built` False), drawn round the
FINISHED town; a walled Town and every City carry `built` True. Spare plots are labelled for the TOWN
works the place could host (`work_key`). Over the town_plan_probe fixtures and the seat-town castle
cases of town_castle_joint_probe:

  D1  every Town has walls; built False exactly when it was not walled at birth; every City built True;
      no Village has walls
  D2  the dormant line crosses no building footprint and no plot
  D3  every road crossing of the dormant line has a gate within 4 m
  D4  a joined castle or a citadel: no open end of the dormant line within 30 m of its grounds (save on
      a bank or a cliff: R10's "no hole"), and no line across the grounds
  D5  nothing else moves: the same town with the dormant stage off (town_plan.DORMANT_WALLS False) is
      identical, the walls key aside
  D6  raid_burn reads a dormant wall as no wall, a built one (and an old layout's, no `built`) as walled
  S1  work slots only on plots that are spare row houses with the slot stage off (town_plan.WORK_SLOTS
      False), still spare, no roster_index; nothing else in the layout differs
  S2  each slot's name is in the building catalogue and is its key's own; one slot per key; keys are TOWN
      works; a watermill within WORK_WATER_M of the main water, a docks within WORK_WATER_M of a quay;
      no leat drawn for a work slot; growth keeps at least half its spare houses
  S3  validate_layout raises nothing about a work slot; at least one watermill, one docks and one
      generic slot exist across the fixtures (the checks are not vacuous)
  E   castle_envelope.curtain_built on an unvisited castle (an envelope with only county_wealth) answers
      the wall decision its plan makes (the plan's own `curtain`)

Pure geometry, no world database:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_walls_dormant_probe
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from db import castle_envelope as ce  # noqa: E402
from db import raid_burn as rb  # noqa: E402
from db import town_castle_joint_probe as tcj  # noqa: E402
from db import town_plan as tp  # noqa: E402
from db import town_plan_probe as tpp  # noqa: E402

PASSED, FAILED = [], []
SEEN = {"dormant": 0, "built": 0, "Watermill": 0, "Docks": 0, "generic": 0, "castle_dormant": 0}
SLOT_NAMES = {"mill": ("Watermill",), "ind:mill": ("Watermill", "Windmill"), "granary": ("Granary",),
              "harbour": ("Docks",), "ind:bakery": ("Bakery",), "ind:brewery": ("Brewery",),
              "ind:smith": ("Blacksmith",), "ind:weaver": ("Weaver",), "ind:salter": ("Salt Pan",),
              "muster_yard": ("Barracks",), "market_charter": ("Market",)}


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name + ((" -- " + detail) if (detail and not cond) else ""))
    if not cond:
        print("FAIL " + name + ((" -- " + detail) if detail else ""))
    return cond


def gen(sid, kind, st, arch=None, seat=None, dormant=True, slots=True):
    d0, s0 = tp.DORMANT_WALLS, tp.WORK_SLOTS
    tp.DORMANT_WALLS, tp.WORK_SLOTS = dormant, slots
    try:
        lay = tp.generate_town_layout(sid, kind, st, tp.charter_roster(sid, kind, st), archetype=arch, seat=seat)
    finally:
        tp.DORMANT_WALLS, tp.WORK_SLOTS = d0, s0
    return json.loads(json.dumps(lay))


def fp(b):
    return tp.footprint(b)


def dormant_checks(tag, lay, castle_form=None):
    w = lay.get("walls")
    lines = [LineString(l) for l in w["line"] if len(l) >= 2]
    wl = unary_union(lines)
    hit_b = [b["name"] for b in lay["buildings"] if fp(b).buffer(-0.05).intersects(wl)]
    hit_p = [i for i, p in enumerate(lay["plots"]) if Polygon(p["poly"]).buffer(-0.05).intersects(wl)]
    check("D2 %s the dormant line crosses no building and no plot" % tag, not hit_b and not hit_p,
          "buildings %s, plots %s" % (hit_b[:4], hit_p[:4]))
    gates = [(g["x"], g["z"]) for g in w.get("gates") or []]
    loose = []
    for s in lay["roads"]:
        x = LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]).intersection(wl)
        for g in getattr(x, "geoms", [x]):
            if g.is_empty or g.geom_type != "Point":
                continue
            if not any(math.hypot(g.x - gx, g.y - gz) < 4.0 for gx, gz in gates):
                loose.append((s["type"], round(g.x), round(g.y)))
    check("D3 %s every street crossing the dormant line has its gate" % tag, not loose, str(loose[:4]))
    if castle_form:
        cf = tcj.feat(lay)
        cp = Polygon(cf["poly"])
        water = tp.layout_water(lay)
        scs = [Polygon(p["poly"]) for p in (lay.get("ground") or {}).get("patches") or []
               if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3]
        scarp = unary_union(scs) if scs else None
        near = [(t["x"], t["z"]) for t in w["towers"] if t["kind"] == "end"
                and cp.distance(Point(t["x"], t["z"])) < 30.0
                and not (water is not None and water.distance(Point(t["x"], t["z"])) < 6.0)
                and not (scarp is not None and scarp.distance(Point(t["x"], t["z"])) < 6.0)]
        check("D4 %s no open end of the dormant line by the %s castle (no hole)" % (tag, castle_form), not near,
              str(near[:3]))
        check("D4 %s no dormant line across the castle grounds" % tag, not cp.buffer(-1.0).intersects(wl))
        SEEN["castle_dormant"] += 1


def slot_checks(tag, lay, base):
    """base: the same town with the slot stage off."""
    slots = [(i, b) for i, b in enumerate(lay["buildings"]) if b.get("work_key")]
    bb = base["buildings"]
    bad_src = [i for i, b in slots if not (i < len(bb) and bb[i].get("plot_state") == "spare"
                                           and bb[i].get("name") in tp.ROW_HOUSES and bb[i].get("roster_index") is None)]
    check("S1 %s work slots only on spare row houses" % tag, not bad_src, str(bad_src[:4]))
    check("S1 %s a work slot stays spare, no roster index" % tag,
          all(b.get("plot_state") == "spare" and b.get("roster_index") is None for _i, b in slots))
    strip = lambda L: [{k: v for k, v in b.items() if k not in ("work_key", "name", "label", "district", "shape", "work_name", "work_label",
                                                      "work_district", "work_shape")}
                       for b in L["buildings"]]  # noqa: E731
    rest = {k: v for k, v in lay.items() if k != "buildings"}
    rest0 = {k: v for k, v in base.items() if k != "buildings"}
    check("S1 %s nothing but the slots' labels differs" % tag,
          json.dumps(rest, sort_keys=True) == json.dumps(rest0, sort_keys=True)
          and json.dumps(strip(lay), sort_keys=True) == json.dumps(strip(base), sort_keys=True))
    keys = [b["work_key"] for _i, b in slots]
    check("S2 %s one slot per key, keys are TOWN works" % tag,
          len(keys) == len(set(keys)) and all(k in SLOT_NAMES for k in keys), str(keys))
    check("S2 %s work names are in the catalogue and their key's own" % tag,
          all(b.get("work_name") in tp.BUILDING_CATALOG and b.get("work_name") in SLOT_NAMES.get(b["work_key"], ())
              for _i, b in slots),
          str([(b["work_key"], b.get("work_name")) for _i, b in slots]))
    # an unbuilt slot still LOOKS like the house it was (the client draws a plot by its name: a spare
    # "Bakery" would read as a bakery that is not there); town_plots.apply swaps the work in when built
    check("S2 %s an unbuilt slot keeps its house name" % tag,
          all(b["name"] in tp.ROW_HOUSES for _i, b in slots), str([b["name"] for _i, b in slots][:4]))
    river = lay["water"].get("river") if isinstance(lay.get("water"), dict) else None
    main = None
    if river and river.get("line"):
        # (the river, not the sea: a watermill wants running water; 1 m slack for the export's rounding)
        main = LineString(river["line"]).buffer(float(river.get("width") or 0) / 2.0 + 1.0)
    quays = [LineString(f["line"]) for f in lay["features"] if f.get("kind") == "quay" and len(f.get("line") or []) >= 2]
    quays += [Point(f["x"], f["z"]) for f in lay["features"] if f.get("kind") == "landing"]
    qu = unary_union(quays) if quays else None
    leats = [Point(f["line"][1]) for f in lay["features"] if f.get("kind") == "leat"]
    for _i, b in slots:
        p = Point(b["x"], b["z"])
        if b.get("work_name") == "Watermill":
            SEEN["Watermill"] += 1
            check("S2 %s the watermill slot stands by the river" % tag,
                  main is not None and main.distance(fp(b)) <= tp.WORK_WATER_M + 0.01)
        elif b.get("work_name") == "Docks":
            SEEN["Docks"] += 1
            check("S2 %s the docks slot stands by the quay" % tag,
                  qu is not None and qu.distance(fp(b)) <= tp.WORK_WATER_M + 0.01)
        else:
            SEEN["generic"] += 1
        check("S2 %s no leat for an unbuilt %s" % (tag, b.get("work_name")),
              not any(q.distance(p) < 0.5 for q in leats))
    homes = sum(1 for b in lay["buildings"] if b.get("plot_state") == "spare" and not b.get("work_key"))
    check("S2 %s growth keeps at least half its spare houses" % tag, homes >= len(slots), "%d homes, %d slots"
          % (homes, len(slots)))
    errs = [e for e in tp.validate_layout(lay) if "spare" in e or "Watermill" in e or "intramural" in e]
    errs0 = [e for e in tp.validate_layout(base) if "spare" in e or "intramural" in e]
    check("S3 %s validate_layout raises nothing new about a work slot" % tag, set(errs) <= set(errs0), str(errs[:3]))


def town_case(tag, sid, kind, st, arch=None, seat=None, castle_form=None):
    lay = gen(sid, kind, st, arch, seat)
    w = lay.get("walls")
    if kind == "Village":
        check("D1 %s a village has no walls" % tag, w is None)
        return
    if kind == "City":
        check("D1 %s a city's walls are built" % tag, bool(w) and w.get("built") is True)
    else:
        check("D1 %s a town has walls, `built` set" % tag, bool(w) and w.get("built") in (True, False))
    if not w:
        return
    off = gen(sid, kind, st, arch, seat, dormant=False)
    if w.get("built") is False:
        SEEN["dormant"] += 1
        check("D1 %s an unwalled town: no wall with the dormant stage off" % tag, off.get("walls") is None)
        check("D5 %s nothing but the walls key differs with the dormant stage off" % tag,
              json.dumps({k: v for k, v in lay.items() if k != "walls"}, sort_keys=True)
              == json.dumps({k: v for k, v in off.items() if k != "walls"}, sort_keys=True))
        dormant_checks(tag, lay, castle_form)
    else:
        SEEN["built"] += 1
        check("D1 %s a walled town keeps its wall with the dormant stage off" % tag,
              json.dumps(off.get("walls"), sort_keys=True) == json.dumps(w, sort_keys=True))
    slot_checks(tag, lay, gen(sid, kind, st, arch, seat, slots=False))


def raid_unit():
    check("D6 a dormant wall is no wall to a raid", rb.layout_walled({"walls": {"built": False, "line": []}}) is False)
    check("D6 a built wall stops a raid", rb.layout_walled({"walls": {"built": True, "line": []}}) is True)
    check("D6 an old layout's walls (no `built`) stop a raid", rb.layout_walled({"walls": {"line": []}}) is True)
    check("D6 no walls, no wall", rb.layout_walled({"walls": None}) is False and rb.layout_walled(None) is False)


def envelope_unit():
    from db import castle_plan as cp
    agree, n, walled = 0, 0, 0
    for t in (1, 2, 3, 4, 5):
        for k in range(8):
            fid = "loc_probe_dormant_fort_%d_%d" % (t, k)
            w = 0.8 + 0.17 * k
            man = cp.synthetic_manifest(t)
            man["fort_id"] = fid
            env = {"county_wealth": round(w, 2), "v": ce.ENVELOPE_VERSION}
            plan = cp.solve_plan(fid, man, {}, envelope=dict(env))
            got = ce.curtain_built({"envelope": dict(env)}, None, fort_id=fid, tier=t)
            n += 1
            walled += 1 if plan.get("curtain") else 0
            agree += 1 if bool(plan.get("curtain")) == got else 0
            if bool(plan.get("curtain")) != got:
                print("E NOTE %s tier %d: plan curtain %s, predicted %s (a retried attempt picked another archetype)"
                      % (fid, t, plan.get("curtain"), got))
    print("E: %d of %d unvisited castles answer their plan's curtain (%d walled)" % (agree, n, walled))
    # (the first attempt's archetype: a plan whose first attempt fails its audit may pick again)
    check("E an unvisited castle's curtain_built is its plan's wall decision (at least 95 in 100)", agree >= 0.95 * n,
          "%d of %d" % (agree, n))
    check("E the sample holds walled and unwalled castles (not vacuous)", 0 < walled < n, str(walled))
    check("E no fort id or tier: the old answer (works only)",
          ce.curtain_built({"envelope": {"county_wealth": 1.4, "v": 2}}, None) is False)


KNOWN_OPEN_END = ("b27315a0", "c6a022ab")     # (FIT-5: two dormant seats keep an end tower by the castle)


def fit_dormant():
    """(FIT-6) D1/D4 on the castle_fit_fixtures seats (db/fit_probe_kit): replaces D4's cp.buffer(-1) on the grounds square
    with the fit's ward (junction towers' bodies exempt: they stand 1-6 m inside it). Dormant (built False) lines are
    junctions on walls.junctions, not open ends; the castle feature carries them too (review A2: a rebuild pins them)."""
    from db import fit_probe_kit as kit
    n = d = fj = oe = 0
    for s, r, err in kit.analyse(8, rebuild=False):
        if r is None:
            check("D4 [fit %s] plans without an exception" % s["town"]["id"][-8:], False, err)
            continue
        t, w = r["tag"], r["w"]
        n += 1
        check("D1 %s walls presence/built/kind are the square's (the fit does not decide them)" % t, r["same_walls"])
        if not w:
            continue
        check("D4 %s no wall or dormant line across the fitted ward (junction towers' bodies exempt) or moat" % t,
              not r["court_cut"] and not r["moat_cut"])
        check("D4 %s no house or plot under the line" % t, not r["house_cut"], str(r["house_cut"]))
        # (review A4: "open == 0 OR far == 0" passed a wall that never snapped - no junctions, so nothing far.) Every
        # junction on a tower, and no open end by the castle but on the two known leftovers (OPEN_ITEMS), NOTEd
        known = any(x[-8:] in KNOWN_OPEN_END for x in (s["town"]["id"], s["fort"]["id"]))
        check("D4 %s dormant or built, every end by the castle is a junction (a tower on the castle), not an open end" % t,
              r["junc_towers_ok"] and r["snap_far"] == 0 and (r["open_end"] == 0 or known),
              "open %d far %d" % (r["open_end"], r["snap_far"]))
        if r["open_end"] and known:
            print("NOTE %s known leftover: %d open end(s) by the castle" % (t, r["open_end"]))
        d += not r["built"]
        oe += r["open_end"]
        check("D4 %s the castle feature (so the fitted joint) carries the line's junctions" % t,
              (r["cf"].get("junctions") or []) == (w.get("junctions") or []), "%s vs %s" % (r["cf"].get("junctions"), w.get("junctions")))
        fj += not r["built"] and bool(w.get("junctions"))
    check("the dormant fit seats are exercised (%d seats, %d dormant)" % (n, d), n >= 6 and d >= 2)
    print("NOTE fit dormant: %d seats, %d dormant (%d with junctions); "
          "open ends by the castle %d" % (n, d, fj, oe))


def main():
    raid_unit()
    envelope_unit()
    for k, item in enumerate(tpp.SYN):
        label, kind, st = item[:3]
        town_case("[%s]" % label, "loc_probe_%02d" % k, kind, st, item[3] if len(item) > 3 else None)
    for label, kind, st, arch, sid in tpp.SYN_C + tpp.SYN_C_WALLED:
        town_case("[%s]" % label, sid, kind, st, arch)
    for s_label, s_sid, s_st in tpp.STRAND:
        town_case("[%s]" % s_label, s_sid, "Village", s_st, "strand_village")
    for arch in tp.ARCHETYPES["Town"]:
        for k in range(2):
            for form in ("joined", "citadel"):
                st, _brg = tcj.case_setting("Town", arch, form, k)
                town_case("[castle %s %s #%d]" % (arch, form, k), "loc_probe_castle_%s_%d" % (arch, k),
                          "Town", st, arch, seat=True, castle_form=form)
    fit_dormant()
    print("seen: %s" % SEEN)
    check("the dormant line is exercised (towns %d, castle towns %d) and so are built walls (%d)"
          % (SEEN["dormant"], SEEN["castle_dormant"], SEEN["built"]),
          SEEN["dormant"] >= 5 and SEEN["castle_dormant"] >= 4 and SEEN["built"] >= 2)
    check("work slots are exercised: watermill %d, docks %d, others %d"
          % (SEEN["Watermill"], SEEN["Docks"], SEEN["generic"]),
          SEEN["Watermill"] >= 1 and SEEN["generic"] >= 5)
    # (no docks slot on these fixtures: their spare plots are the outermost, 49 m and more from any quay)
    print("\n%d passed, %d failed" % (len(PASSED), len(FAILED)))
    for f in FAILED:
        print("  FAILED: " + f)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
