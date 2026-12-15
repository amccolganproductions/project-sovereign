"""THE CASTLE IN THE TOWN PLAN probe (town-layout epic, package P4a, 2026-11-15, and its fix round;
logs/townlay/PLAN_E.md R10, R11, D16, D17; logs/townlay/p45/P4A_FIX_brief.md).

A seat town whose castle is `joined` or `citadel` (place_siting) carries setting['castle'] (the true
bearing and distance from the fort node, the grounds reservation: settlement_setting.castle_setting),
and db/town_plan stands the REAL castle in its plan in every Town and City archetype. Over many seeds
and every archetype, for both forms:

  K  the castle feature is the real one (form, fort, grounds, facing, terrace level), its grounds
     inside the map, clear of the water, at the setting's bearing (turned at most 90 degrees; the
     nearest-clear-ground fallback at most town_plan.CASTLE_TURN_CAP)
  O  no building and no road inside the castle grounds; for a JOINED castle none behind it either
     (its country side, `country`, open to the map's edge: D16) and no entry road there
  T  the ground (PLAN_T T1, user 11-16: no terrace): inside the grounds the town's ground IS the
     natural ground, in the plan and in the served heightfield; no scarp (rock) stands at the gate
     (fix F2); only the gate mouth is smoothed where nature is steeper than cart grade (a chord at
     cart grade or its own, never steeper than nature), within CASTLE_RAMP_MAX and half the way to
     the nucleus, the ground natural (within 0.01 m) everywhere else outside the grounds;
     the gate street climbs (switching back) - no stretch over the cart's grade longer than
     ROAD_STEEP_RUN_MAX, nothing over SCARP_GRADE (fix round 2, G1); the castle takes the high ground
     - the natural ground on its gate's way and at the town's heart never more than
     CASTLE_HIGH_RISE above its terrace, save a counted NOTE where no spot had it (fix round 3)
  G  (fix round 2) the nucleus clear of the castle's keep-out; a citadel on the town's bank and its
     enclosure holding the town's heart; a planted town that really lays its grid reaches the gate
  G  the gate faces the town (it lies on the grounds' town side) and a street reaches it
  W  walls (R10, D17): a WALLED town with a JOINED castle always has the arc round the castle's
     country side; every arc end lies within 1 m of a non-arc curtain point (a junction) or on a
     bank; a junction tower stands at each junction and walls.junctions / the feature's junctions
     name them; no open curtain end (end tower) stands by the castle except on a bank (no scarp
     pardon); a CITADEL is wrapped: the castle lies inside the enclosure and no curtain end stands
     by it
  V  NO lived-in (roster) building is ever dropped: any `unplaced:` fails (fix F1); otherwise
     town_plan.validate_layout raises nothing new for a castle town that the same town without its
     castle does not; a shortage of SPARE plots alone is counted in a NOTE
  F  forge == lazy: town_layout.plan_v2 on the forge's in-memory blob and on the blob read back
     from JSON (what the lazy path reads from the database) are identical and deterministic, and so
     is the castle's joint record (town_plan.town_joint, stored on the fort at forge: fix F6)
  A  arrival (fix F5): a party from the fort comes in at the castle gate, on the street, facing
     the town's heart; from elsewhere by its own road
  L  the fallback: the same setting with no `castle` (an old world, a separate castle) draws no
     real castle; settlement_setting.castle_setting gives the true compass bearing, the reserve by
     tier (70-160 m), nothing for a separate castle
  R  ONE TIER (fix F3): on the testbed world's forts, castle_setting's tier (forge facts) equals
     castle_tier.castle_tier (the world) - only when run through the runner (SOVEREIGN_WORLD_DIR)

Geometry needs no world database; through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe town_castle_joint_probe
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from db import settlement_setting as ss  # noqa: E402
from db import town_arrival as ta  # noqa: E402
from db import town_layout as tl  # noqa: E402
from db import town_plan as tp  # noqa: E402

PASSED, FAILED = [], []
SHORT = []
ACROSS = []
GSTEEP = []
PAST = []
LOW = []
NAT_IN = []     # (T1) the served ground inside the grounds against the natural: (max off, natural fall, tag)
MOUTH = []      # (T1) the gate mouth: (its grade, the natural grade, the smoothed run, tag)
ROADS_OUT = []
FORT = "loc_probe_fort"
SEEDS = int(os.environ.get("SOVEREIGN_CASTLE_PROBE_SEEDS", "3"))
TIERS = (4, 3, 2)          # the seeds take a royal castle (160 m), a duke's (130) and a count's keep (100):
                           # a seat castle is never tier 1 (fix round 2, G8)


def terrain_pass(sid, kind, st, roster, arch):
    """The plan as far as its terrain (the castle placed, the ground built): the NATURAL ground
    under the castle's made ground is P.castle['h_nat'] (fix round 2, G1)."""
    P = tp._Plan(sid, kind, st, roster, None)
    P._seat_flag, P.force_arch, P.extra_lanes = True, arch, 0
    for step in ("site", "coast_facts", "river_facts", "choose_archetype", "build_water", "entry_points",
                 "choose_nucleus", "build_terrain"):
        getattr(P, step)()
    return P


def gate_street(lay, g, hf):
    """The street at the castle gate, from the gate 90 m out: its longest stretch over the cart's
    grade + 0.02 (m) and its steepest 2 m (heights from the heightfield smoothed 3 m)."""
    from scipy import ndimage
    from shapely.ops import linemerge
    H = ndimage.gaussian_filter(np.asarray(hf, dtype=float) * tp.HEIGHT_SCALE, 3.0)
    ml = linemerge(road_lines(lay))
    best = None
    for l in getattr(ml, "geoms", [ml]):
        cs = list(l.coords)
        for c_ in (cs, cs[::-1]):
            dd = float(np.hypot(c_[0][0] - g[0], c_[0][1] - g[1]))
            if best is None or dd < best[0]:
                best = (dd, c_)
    if best is None or best[0] > 12.0:
        return None
    p = np.array(best[1])
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    sv = np.arange(0.0, min(float(cum[-1]), 90.0), 2.0)
    if len(sv) < 3:
        return 0.0, 0.0
    q = np.column_stack([np.interp(sv, cum, p[:, 0]), np.interp(sv, cum, p[:, 1])])
    gg = np.abs(np.diff(ndimage.map_coordinates(H, [q[:, 1], q[:, 0]], order=1, mode="nearest"))) / 2.0
    return tp._longest_run(gg > tp.ROAD_CART_GRADE + 0.02) * 2.0, float(gg.max())


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    if not cond:
        print("FAIL " + name + (("  -- " + detail) if detail else ""))
    return bool(cond)


def road(b, cls="local", to=None):
    return {"bearing_deg": float(b) % 360.0, "class": cls, "to_id": to or "loc_x_%d" % int(b),
            "to_type": "Settlement", "is_seat_fort": False}


def base_setting(arch, mr):
    st = {"v": 2, "map_radius": mr, "coast": None, "river": None,
          "relief": {"elevation": 5.0, "relief8": 0.4, "slope": 0.02, "aspect_deg": None, "hilltop": False},
          "on_hills": False, "woods": {"density": 0.0, "by_octant": [0.0] * 8}, "open": True,
          "mountains": None, "roads": [road(20, "kings"), road(200, "kings"), road(110)],
          "kings_road": "through", "site": "open", "seat": True}
    river = {"dist": 0.0, "through": True, "crossings": [{"bearing_deg": 70.0}, {"bearing_deg": 250.0}],
             "flow_bearing_deg": 250.0, "width": 2.2, "width_m": 18.0}
    if arch in ("bridge_town", "river_city", "river_loop", "loop_city", "valley_string"):
        st["river"] = river
        st["site"] = "river"
    if arch in ("port_town", "port_city"):
        st["coast"] = {"dist": 2.4, "bearing_deg": 160.0, "kind": "shore", "lake": False}
        st["site"] = "harbour"
        # (P4a fix) a port's roads come from the land, as network_setting gives them (the first
        # cut ran two of three into the sea, where even the town with no castle ran short)
        st["roads"] = [road(70, "kings"), road(250, "kings"), road(340)]
    if arch in ("hillside_town", "crag_town", "hill_city", "valley_string"):
        st["on_hills"] = True
        st["open"] = False
        st["relief"] = {"elevation": 11.0, "relief8": 3.6, "slope": 0.22, "aspect_deg": 135.0,
                        "hilltop": arch != "hillside_town"}
        st["mountains"] = {"dist": 14.0, "bearing_deg": 300.0}
    if arch == "planted_grid":
        st["roads"] = [road(0, "kings"), road(180, "kings"), road(95)]
    return st


def castle_rec(form, brg, mr, tier=4):
    f = 1.0 if form == "joined" else 0.45
    return {"form": form, "fort_id": FORT, "bearing_deg": float(brg), "dist": round(mr * f, 2),
            "grounds_m": ss.castle_reserve_m(tier), "tier": tier}


def _shape(err):
    """An error's kind, its numbers and names dropped (the castle moves which house is short)."""
    return re.sub(r"[0-9.]+|\([^)]*\)", "#", err.split(":")[0])


def feat(lay):
    return next((f for f in lay.get("features") or [] if f.get("kind") == "castle"), None)


def road_lines(lay):
    return [LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]) for s in lay["roads"]
            if s["type"] != "ferry"]


def case_setting(kind, arch, form, k):
    mr = (10.0 + 0.4 * k) if kind == "City" else (5.6 + 0.5 * k)
    brg = (37.0 + 97.0 * k + (0 if form == "joined" else 51.0)) % 360.0
    st = base_setting(arch, mr)
    st["castle"] = castle_rec(form, brg, mr, TIERS[k % len(TIERS)])
    # the castle's own road: dropped (it ends at the castle's gate)
    st["roads"] = st["roads"] + [dict(road(brg, "local", FORT), to_type="Fortification", is_seat_fort=True)]
    return st, brg


def run_case(kind, arch, form, k, base, brg_tier=None):
    """`base` = (layout, setting, errors) of the same town (same id) with no castle and no fort road.
    brg_tier: (bearing, tier) for the castle instead of the seed's (the planted grid's own case)."""
    sid = "loc_probe_castle_%s_%d" % (arch, k)
    st, brg = case_setting(kind, arch, form, k)
    if brg_tier is not None:
        brg = brg_tier[0]
        st["castle"] = castle_rec(form, brg, st["map_radius"], brg_tier[1])
        st["roads"] = [r for r in st["roads"] if r.get("to_id") != FORT] + [
            dict(road(brg, "local", FORT), to_type="Fortification", is_seat_fort=True)]
    roster = tp.charter_roster(sid, kind, st)
    lay, hf = tp.generate_town_layout(sid, kind, st, roster, heightfield=True, seat=True, archetype=arch)
    tag = "[%s %s %s #%d -> %s]" % (kind, arch, form, k, lay.get("archetype"))
    cf = feat(lay)
    if not check("K %s the real castle feature" % tag, cf is not None and cf.get("form") == form
                 and cf.get("fort_id") == FORT and abs(cf.get("grounds_m", 0) - st["castle"]["grounds_m"]) < 0.01):
        return lay, None
    S = lay["size"]
    cp = Polygon(cf["poly"])
    check("K %s grounds inside the map" % tag, Polygon([(0, 0), (S, 0), (S, S), (0, S)]).contains(cp))
    water = tp.layout_water(lay)
    check("K %s grounds clear of the water" % tag, water is None or cp.intersection(water).area < 1.0)
    C = np.array([S / 2.0, S / 2.0])
    b_plan = tp._brg(cf["x"] - C[0], cf["z"] - C[1])
    nearest = any("found no clear ground" in n for n in lay.get("notes") or [])
    past = any("dry ground only past the turn cap" in n for n in lay.get("notes") or [])
    cap = (180.0 if past else tp.CASTLE_TURN_CAP if nearest else 90.0) + 5.0
    if past:
        PAST.append(tag)
    check("K %s at its bearing (turned at most %.0f deg, seen from the map's centre)" % (tag, cap - 5.0),
          tp._adiff(b_plan, brg) <= cap, "plan %.0f vs %.0f" % (b_plan, brg))
    keep = cp
    if form == "joined":
        check("K %s a joined castle keeps its country side" % tag, len(cf.get("country") or []) >= 4)
        if cf.get("country"):
            keep = unary_union([cp, Polygon(cf["country"])])
    else:
        check("K %s a citadel has no country side" % tag, not cf.get("country"))
    # O: nothing stands or runs in the grounds, nor behind a joined castle
    inner = keep.buffer(-1.0)
    bad_b = [b["name"] for b in lay["buildings"] if tp.footprint(b).intersection(inner).area > 0.5]
    check("O %s no building in the grounds or behind" % tag, not bad_b, str(bad_b[:4]))
    bad_r = [l for l in road_lines(lay) if l.intersection(inner).length > 1.0]
    check("O %s no road in the grounds or behind" % tag, not bad_r,
          "%d segments, e.g. %s" % (len(bad_r), list(bad_r[0].coords) if bad_r else ""))
    bad_e = [e["bearing_deg"] for e in lay.get("entries") or [] if keep.buffer(6.0).contains(Point(e["x"], e["z"]))]
    check("O %s no entry road behind the castle" % tag, not bad_e, str(bad_e))
    # T: (PLAN_T T1, user 11-16) the castle on its REAL ground - no terrace; only the gate mouth
    # smoothed where nature is steeper than cart grade; no rock at the gate
    g = np.array(cf["gate"])
    K = np.array([cf["x"], cf["z"]])
    d = (g - K) / max(1e-6, float(np.hypot(*(g - K))))
    TP = terrain_pass("loc_probe_castle_%s_%d" % (arch, k), kind, st, roster, arch)
    tc = TP.castle
    half = tc["grounds_m"] / 2.0
    face = tc["centre"] + tc["toward"] * half
    lim = max(tp.CASTLE_TERRACE_APRON, min(tp.CASTLE_RAMP_MAX, 0.5 * float(np.hypot(*(TP.N - face)))))
    import shapely
    from scipy import ndimage
    gx = np.arange(TP.n) * TP.c
    GX, GZ = np.meshgrid(gx, gx)
    s_ = (GX - tc["centre"][0]) * tc["toward"][0] + (GZ - tc["centre"][1]) * tc["toward"][1] - half
    t_ = np.abs((GX - tc["centre"][0]) * tc["toward"][1] - (GZ - tc["centre"][1]) * tc["toward"][0])
    # (replaces "the terrace is level inside (< 0.05 m)", which asserted the P4a flat terrace)
    # inside the grounds the ground IS the natural ground: catches any levelling coming back
    inn = shapely.contains_xy(tc["poly"], GX.ravel(), GZ.ravel()).reshape(GX.shape)
    din = float(np.abs(TP.h - tc["h_nat"])[inn].max()) if inn.any() else 99.0
    check("T %s the ground inside the grounds is the natural ground, no terrace (%.3f m off)" % (tag, din),
          din <= 1e-6)
    # ... and the served heightfield keeps it (the layout's hf, not only the plan's grid)
    xs = np.arange(int(cp.bounds[0]), int(cp.bounds[2]) + 1, 3)
    zs = np.arange(int(cp.bounds[1]), int(cp.bounds[3]) + 1, 3)
    pts = np.array([(x, z) for x in xs for z in zs if cp.buffer(-6.0).contains(Point(x, z))], dtype=float)
    if len(pts):
        hv = np.asarray(hf, dtype=float)[np.clip(pts[:, 1].astype(int), 0, S - 1),
                                         np.clip(pts[:, 0].astype(int), 0, S - 1)] * tp.HEIGHT_SCALE
        nv = ndimage.map_coordinates(tc["h_nat"], [pts[:, 1] / TP.c, pts[:, 0] / TP.c], order=1, mode="nearest")
        dh = float(np.abs(hv - nv).max())
        NAT_IN.append((dh, float(nv.max() - nv.min()), tag))
        check("T %s the served ground inside the grounds follows the natural ground (%.2f m off; the "
              "natural fall there %.1f m)" % (tag, dh, float(nv.max() - nv.min())), dh <= 0.25)
    # the gate mouth: where it was smoothed (ramp_m), the way from the face is a straight chord at
    # cart grade (or the gentlest the run allows) and never steeper than the natural mouth; no step
    sv = np.arange(0.0, tp.CASTLE_TERRACE_APRON + 0.1, 2.0)
    wpt = face + np.outer(sv, tc["toward"])
    hw_ = ndimage.map_coordinates(TP.h, [wpt[:, 1] / TP.c, wpt[:, 0] / TP.c], order=1, mode="nearest")
    hn_ = ndimage.map_coordinates(tc["h_nat"], [wpt[:, 1] / TP.c, wpt[:, 0] / TP.c], order=1, mode="nearest")
    gm, gn = float(np.abs(np.diff(hw_)).max()) / 2.0, float(np.abs(np.diff(hn_)).max()) / 2.0
    chord = 0.0
    if tc["ramp_m"] > 0.0:
        # (G1, 28aa572a) the ramp starts AT the gate's level (gate_z, shared with the castle's gatehouse bench)
        # and ends on the natural street: its chord runs from that level, not from the natural face. Was:
        # chord from natural face to natural end and "never steeper than nature" - which a ramp that must
        # climb from the street to the gate can break while still at cart grade. Still caught: a mouth steeper
        # than both nature and its own chord, and any smoothed mouth steeper than cart grade (or its chord).
        end = face + tc["toward"] * tc["ramp_m"]
        he = float(ndimage.map_coordinates(tc["h_nat"], [[end[1] / TP.c], [end[0] / TP.c]], order=1,
                                           mode="nearest")[0])
        chord = abs(he - float(tc.get("gate_z", tc["z"]))) / tc["ramp_m"]
    # (fix round S6) and the chord itself is held: at cart grade wherever a run the mouth allows (4 m steps out to
    # `lim`, short of water) reaches the street at it, else no steeper than the gentlest such run - the check
    # above compared the mouth with its OWN chord, which a ramp up a cliff passed (Carbon); never past SCARP_GRADE
    cbest = 0.0
    if tc["ramp_m"] > 0.0:
        sv_ = np.arange(0.0, lim + 0.1, 4.0)
        wa_ = TP.water_all.buffer(12.0) if TP.water_all is not None else None
        wet_ = [k_ for k_, s0 in enumerate(sv_) if wa_ is not None and wa_.contains(Point(*(face + tc["toward"] * s0)))]
        sv_ = sv_[:max(1, wet_[0])] if wet_ else sv_
        cand = [s0 for s0 in sv_[1:] if s0 >= tp.CASTLE_TERRACE_APRON - 0.1]
        hz_ = ndimage.map_coordinates(tc["h_nat"], [[(face[1] + tc["toward"][1] * s0) / TP.c for s0 in cand],
                                                    [(face[0] + tc["toward"][0] * s0) / TP.c for s0 in cand]], order=1, mode="nearest")
        cbest = min([abs(float(z_) - float(tc.get("gate_z", tc["z"]))) / s0 for z_, s0 in zip(hz_, cand)] or [chord])
    MOUTH.append((gm, gn, tc["ramp_m"], tag))
    check("T %s the gate mouth is no steeper than nature or its ramp's chord from the gate level, and where "
          "smoothed at cart grade or its chord's, the chord at cart grade or the gentlest run's, never a scarp "
          "(%.3f; natural %.3f; smoothed over %.0f m at %.3f, gentlest %.3f)"
          % (tag, gm, gn, tc["ramp_m"], chord, cbest),
          gm <= max(gn, chord) + 0.01 and gm <= tp.SCARP_GRADE
          and (tc["ramp_m"] == 0.0 or (gm <= max(tp.CASTLE_RAMP_GRADE, chord) + 0.03
                                       and chord <= max(tp.CASTLE_RAMP_GRADE, cbest) + 0.01)))
    # (replaces "natural within 1 m outside the terrace, its apron and the eased way": no apron now)
    # outside the grounds the ground is natural everywhere but the smoothed gate mouth
    far = shapely.distance(tc["poly"], shapely.points(GX.ravel(), GZ.ravel())).reshape(GX.shape) > TP.c
    strip = (s_ >= 0.0) & (s_ <= lim + TP.c) & (t_ <= tp.CASTLE_RAMP_HW + tp.CASTLE_RAMP_FEATHER + TP.c)
    off = np.abs(TP.h - tc["h_nat"])[far & ~strip]
    check("T %s the ground is natural (within 0.01 m) outside the grounds and the smoothed gate mouth "
          "(%.3f m; the mouth %.0f m, at most %.0f)" % (tag, float(off.max()) if off.size else 0.0, tc["ramp_m"], lim),
          (not off.size or float(off.max()) <= 0.01) and tc["ramp_m"] <= lim + 0.01)
    # (fix round 3) the castle takes the high ground: the natural ground on its gate's way toward
    # the town (CASTLE_HIGH_WAY) and at the town's heart no more than CASTLE_HIGH_RISE above its
    # terrace - unless no spot by its bearing had it (a NOTE; the gate street must still climb)
    wy = face + np.outer(np.arange(0.0, tp.CASTLE_HIGH_WAY + 0.1, 4.0), tc["toward"])
    wy = np.vstack([wy, np.asarray(TP.N, dtype=float)[None, :]])
    rise = float(ndimage.map_coordinates(tc["h_nat"], [wy[:, 1] / TP.c, wy[:, 0] / TP.c], order=1,
                                         mode="nearest").max()) - tc["z"]
    if any("found no high ground" in n for n in lay.get("notes") or []):
        LOW.append("%s (%.1f m)" % (tag, rise))
    else:
        check("T %s the castle takes the high ground: its gate's way and the town's heart at most %.0f m above "
              "its terrace (%.1f m)" % (tag, tp.CASTLE_HIGH_RISE, rise), rise <= tp.CASTLE_HIGH_RISE + 0.5)
    gs = gate_street(lay, g, hf)
    if gs is not None:
        GSTEEP.append((gs[0], gs[1], tag))
        check("T %s the gate street climbs, never a cliff: no stretch over the cart's grade longer than "
              "a hairpin's (%.0f m), nothing over the scarp grade (%.2f)" % (tag, gs[0], gs[1]),
              gs[0] <= tp.ROAD_STEEP_RUN_MAX and gs[1] <= tp.SCARP_GRADE)
    scs = [Polygon(p["poly"]).buffer(0) for p in (lay.get("ground") or {}).get("patches") or []
           if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3]
    scarp = unary_union(scs) if scs else None
    check("T %s no rock (scarp) at the gate or on the terrace" % tag,
          scarp is None or (scarp.distance(Point(g)) > 6.0 and scarp.intersection(cp).area < 1.0))
    # G: the gate faces the town and a street reaches it
    town = np.array(lay["nucleus"], dtype=float)
    check("G %s the gate faces the town" % tag, float(np.dot(g - K, town - K)) > 0.0)
    ru = unary_union(road_lines(lay))
    check("G %s a street reaches the gate" % tag, ru.distance(Point(g)) < 12.0, "%.1f m" % ru.distance(Point(g)))
    # W: walls
    w = lay.get("walls")
    walls = None
    if w and w.get("built", True) is False:
        # (P4b) an unwalled town's DORMANT line: no wall yet, but no hole by the castle either (R10)
        dl = unary_union([LineString(l) for l in w["line"] if len(l) >= 2])
        dnear = [(t["x"], t["z"]) for t in w["towers"] if t["kind"] == "end"
                 and cp.distance(Point(t["x"], t["z"])) < 30.0
                 and not (water is not None and water.distance(Point(t["x"], t["z"])) < 6.0)
                 and not (scarp is not None and scarp.distance(Point(t["x"], t["z"])) < 6.0)]
        check("W %s the dormant line has no open end by the castle (no hole)" % tag, not dnear, str(dnear[:3]))
        check("W %s the dormant line does not cross the castle grounds" % tag, not dl.intersects(cp.buffer(-1.0)))
        w = None
    if w:
        walls = "wrapped"
        ends = [np.array([t["x"], t["z"]]) for t in w["towers"] if t["kind"] == "end"]
        # (an end ON the bank or ON a natural cliff's edge - within 6 m, as town_plan._run_on
        # leaves it - is the defence taking over; the castle's own terrace is never a cliff now)
        near = [e for e in ends if cp.distance(Point(e)) < 30.0
                and not (water is not None and water.distance(Point(e)) < 6.0)
                and not (scarp is not None and scarp.distance(Point(e)) < 6.0)]
        if form == "citadel":
            check("W %s a citadel lies inside the enclosure" % tag, Polygon(w["poly"]).buffer(1.0).contains(cp))
            check("W %s no curtain end by a citadel" % tag, not near, str(near[:2]))
        else:
            arcs = [LineString(a) for a in w.get("castle_arc") or []]
            walls = "joined"
            across = water is not None and LineString([town, K]).intersects(water)
            if across:
                ACROSS.append(tag)      # the river runs between town and castle: no wall can join
            check("W %s a walled town meets its joined castle with an arc" % tag, bool(arcs) or across)
            wl = [LineString(l) for l in w["lines"]]
            curt = [l for l in wl if not any(l.equals_exact(a, 0.05) for a in arcs)]
            check("W %s the arc is town wall (in lines)" % tag,
                  all(any(a.equals_exact(l, 0.05) for l in wl) for a in arcs))
            cu = unary_union(curt) if curt else None
            loose, joints = [], 0
            for a in arcs:
                for p in (a.coords[0], a.coords[-1]):
                    on_bank = ((water is not None and water.distance(Point(p)) < 6.0)
                               or (scarp is not None and scarp.distance(Point(p)) < 6.0))
                    if not on_bank and (cu is None or cu.distance(Point(p)) > 1.0):
                        loose.append(p)
                    joints += 0 if on_bank else 1
            check("W %s every arc end meets a curtain (within 1 m), a bank or a cliff" % tag, not loose,
                  str([list(np.round(x, 1)) for x in loose[:3]]))
            jt = [(t["x"], t["z"]) for t in w["towers"] if t["kind"] == "junction"]
            js = w.get("junctions") or []
            check("W %s a junction tower at each junction, named on walls and the feature" % tag,
                  len(jt) == len(js) and len(js) >= min(1, joints)
                  and [list(map(float, j)) for j in js] == [list(map(float, j)) for j in cf.get("junctions") or []],
                  "towers %d, junctions %d, feature %d" % (len(jt), len(js), len(cf.get("junctions") or [])))
            check("W %s the junctions stand apart (> 20 m)" % tag,
                  all(np.hypot(a_[0] - b_[0], a_[1] - b_[1]) > 20.0 for i_, a_ in enumerate(js) for b_ in js[i_ + 1:]),
                  str(js))
            check("W %s no open curtain end by the castle (no hole)" % tag, not near,
                  str([list(np.round(x, 1)) for x in near[:3]]))
    if w:
        # (fix round 2, G8) no wall line crosses the castle's grounds
        cut = [list(l)[:2] for l in w["lines"] if LineString(l).intersects(cp.buffer(-1.0))]
        check("W %s no wall line crosses the castle grounds" % tag, not cut, str(cut[:2]))
    # G3/G4: the nucleus off the castle; a citadel on the town's bank, inside its wall
    nk = Point(town).distance(keep)
    check("G %s the nucleus stands clear of the castle's keep-out (%.0f m)" % (tag, nk), nk >= 19.0)
    if form == "citadel":
        check("G %s a citadel stands on the town's bank (no water between)" % tag,
              water is None or not LineString([town, K]).intersects(water))
        if w:
            check("G %s a walled citadel's enclosure holds the town's heart too" % tag,
                  Polygon(w["poly"]).buffer(1.0).contains(Point(town)))
    # V: no lived-in building dropped; nothing new from validate_layout
    errs = set(tp.validate_layout(lay, st, roster))
    check("V %s every roster building placed (no unplaced)" % tag, not lay.get("unplaced"),
          "%d unplaced, e.g. %s" % (len(lay.get("unplaced") or []), (lay.get("unplaced") or [{}])[0]))
    lay0, errs0 = base
    kinds0 = {_shape(e) for e in errs0}
    new = [e for e in errs if _shape(e) not in kinds0 and not e.startswith("unplaced:")]
    short = [e for e in new if e.startswith("only ")]
    if short:
        SHORT.append(tag)
    new = [e for e in new if e not in short]
    check("V %s validate_layout: nothing new" % tag, not new, str(new[:3]))
    # A: arrival from the fort, at the castle gate
    sp = ta.arrival_point(lay, None, from_id=FORT)
    ok = sp is not None and sp.get("at") == "castle_gate" and np.hypot(sp["x"] - g[0], sp["z"] - g[1]) < 22.0
    to_n = town - np.array([sp["x"], sp["z"]]) if ok else None
    fdot = float(np.dot(sp["facing"], to_n / max(1e-6, float(np.hypot(*to_n))))) if ok else -1.0
    check("A %s from the fort: in at the castle gate, facing the town" % tag, ok and fdot > 0.9, str(sp))
    # (fix round 2, G6) with no rim entry left a castle town still takes its party in at the gate,
    # and a road that ends at the castle (roads_out_ids) brings its party in there too
    s0 = ta.arrival_point(dict(lay, entries=[]), None, from_id=FORT)
    check("A %s no rim entry left: from the fort still in at the castle gate" % tag,
          s0 is not None and s0.get("at") == "castle_gate", str(s0))
    rid = (cf.get("roads_out_ids") or ["loc_probe_behind"])[0]
    s1 = ta.arrival_point(dict(lay, features=[dict(f, roads_out_ids=[rid]) if f is cf else f
                                              for f in lay["features"]]), None, from_id=rid)
    check("A %s from a road that ends at the castle (by where it comes from): in at the castle gate" % tag,
          s1 is not None and s1.get("at") == "castle_gate", str(s1))
    if cf.get("roads_out_ids"):
        ROADS_OUT.append(tag)
    other = next((e for e in lay.get("entries") or [] if e.get("to_ids") and FORT not in e["to_ids"]), None)
    if other is not None:
        so = ta.arrival_point(lay, None, from_id=other["to_ids"][0])
        check("A %s from elsewhere: in by its own road, not the castle gate" % tag,
              so is not None and so.get("at") != "castle_gate", str(so))
    return lay, (form, walls, lay.get("archetype"))


def baseline(kind, arch, k):
    sid = "loc_probe_castle_%s_%d" % (arch, k)
    mr = (10.0 + 0.4 * k) if kind == "City" else (5.6 + 0.5 * k)
    st0 = base_setting(arch, mr)
    roster = tp.charter_roster(sid, kind, st0)
    lay0 = tp.generate_town_layout(sid, kind, st0, roster, seat=True, archetype=arch)
    check("L [%s %s #%d] the same town with no castle record draws no real castle" % (kind, arch, k),
          not (feat(lay0) or {}).get("form"))
    return lay0, set(tp.validate_layout(lay0, st0, roster))


def forge_lazy():
    blob = {"seat": True, "seat_form": "joined", "kind": "Town", "layout_version": 2,
            "setting": dict(base_setting("market_street", 6.1), castle=castle_rec("joined", 133.0, 6.1))}
    blob.update(ss.legacy_flags(blob["setting"]))
    sid = "loc_probe_castle_forge"
    a = tl.plan_v2(sid, "Town", blob)
    b = tl.plan_v2(sid, "Town", json.loads(json.dumps(blob)))
    c = tl.plan_v2(sid, "Town", json.loads(json.dumps(blob)))
    da, db_ = json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True)
    check("F forge == lazy (the blob read back from JSON draws the same town)", da == db_)
    check("F deterministic", db_ == json.dumps(c, sort_keys=True))
    check("F the forged town holds its real castle", (feat(a) or {}).get("form") == "joined")
    ja, jb = tp.town_joint(a), tp.town_joint(b)
    check("F the castle's joint record: the same at forge and lazily",
          ja is not None and json.dumps(ja, sort_keys=True) == json.dumps(jb, sort_keys=True))
    check("F the joint record carries what the castle plan reads",
          ja is not None and all(ja.get(k) is not None for k in
                                 ("facing_deg", "bearing_deg", "plan_dist_m", "true_dist_m", "z_m",
                                  "grounds_m", "gate", "junctions", "reserved")))
    check("F no joint for a town with no castle", tp.town_joint(tl.plan_v2(
        sid, "Town", dict(blob, setting=base_setting("market_street", 6.1)))) is None)


def setting_unit():
    town = {"seat": True, "seat_form": "joined", "seat_fort_id": FORT}
    fort = {"id": FORT, "name": "Probe Castle", "x": 110.0, "y": 50.0, "blob": {"kind": "Castle"}}
    cs = ss.castle_setting(town, 100.0, 50.0, fort, {"is_duchy_capital": True})
    check("L castle_setting: a fort due east is at bearing 90", cs is not None and abs(cs["bearing_deg"] - 90.0) < 0.01)
    check("L castle_setting: its true distance in map units", cs is not None and abs(cs["dist"] - 10.0) < 0.01)
    check("L castle_setting: a duke's Castle is tier 4, the reserve 160 m",
          cs is not None and cs["tier"] == 4 and cs["grounds_m"] == 160.0)
    cs_p = ss.castle_setting(town, 100.0, 50.0, fort, {"is_duchy_capital": True}, player_seat=True)
    check("L castle_setting: the player's own duchy seat is read through his count title (tier 3, 130 m)",
          cs_p is not None and cs_p["tier"] == 3 and cs_p["grounds_m"] == 130.0)
    keep = dict(fort, name="Probe Keep", blob={"kind": "Keep"})
    check("L castle_setting: a count's Keep is tier 2, 100 m",
          (ss.castle_setting(town, 100.0, 50.0, keep, {}) or {}).get("tier") == 2
          and (ss.castle_setting(town, 100.0, 50.0, keep, {}) or {}).get("grounds_m") == 100.0)
    check("L the reserve by tier is one table, the top tiers the castle grammar's widest plan + margin",
          [ss.castle_reserve_m(t) for t in range(1, 6)] == [70.0, 100.0, 130.0, 160.0, 160.0])
    fort_n = dict(fort, x=100.0, y=40.0)
    cs_n = ss.castle_setting(dict(town, seat_form="citadel"), 100.0, 50.0, fort_n, None)
    check("L castle_setting: a fort to the north (-y) is at bearing 0", cs_n is not None and cs_n["bearing_deg"] in (0.0, 360.0))
    check("L castle_setting: none for a separate castle",
          ss.castle_setting(dict(town, seat_form="separate"), 100.0, 50.0, fort, None) is None)
    check("L castle_setting: none without the fort", ss.castle_setting(town, 100.0, 50.0, None, None) is None)


def world_tiers():
    """R: castle_setting's tier (forge facts recovered from the world: a county's wealth_mult is
    1 / 2 (duchy capital) / 6 (kingdom capital) as the forge stored it; the player's seat is the
    county whose count title the player holds) == castle_tier.castle_tier, on every fort."""
    wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    if not wd or not os.path.exists(os.path.join(wd, "world.kuzu")):
        print("R skipped: no world (run through run_probes.py)")
        return
    import kuzu
    from db import castle_tier as ct
    conn = kuzu.Connection(kuzu.Database(os.path.join(wd, "world.kuzu")))

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out
    player_counties = {r[0] for r in rows(
        "MATCH (p:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode) "
        "WHERE 'Player' IN p.roles AND t.tier = 'Count' RETURN c.id")}
    forts = rows("MATCH (c:LocationNode)-[:CONTAINS]->(f:LocationNode) WHERE c.type = 'County' "
                 "AND f.type = 'Fortification' RETURN c.id, c.blob, f.id, f.name, f.blob, f.x, f.y")
    bad = []
    for cid, cb, fid, fname, fb, fx, fy in forts:
        wm = float((json.loads(cb) if cb else {}).get("wealth_mult", 1.0) or 1.0)
        county = {"is_duchy_capital": wm >= 1.99, "is_kingdom_capital": wm >= 5.99}
        fort = {"id": fid, "name": fname, "x": fx, "y": fy, "blob": json.loads(fb) if fb else {}}
        cs = ss.castle_setting({"seat_form": "joined"}, fx, fy + 1.0, fort, county,
                               player_seat=cid in player_counties)
        real = ct.castle_tier(conn, fid)
        if cs is None or cs["tier"] != real:
            bad.append((fname, cs and cs["tier"], real))
    check("R castle_setting's tier == castle_tier on all %d forts of the testbed world" % len(forts),
          forts and not bad, str(bad[:5]))


def fit_section():
    """(FIT-6) K/O/G/W/F on the castle_fit_fixtures seats, where the town is drawn round the castle's real enclosure
    (db/fit_probe_kit: castle plan -> castle_fit -> plan_v2 with setting.castle.fit). The square cases above are unchanged
    and keep their old expectations; here the ground is the NATURAL ground (nothing asserts a terrace)."""
    from db import fit_probe_kit as kit
    notes = {"lots": 0, "gate": 0, "snap_far": 0, "open_end": 0, "n": 0, "reserve_over": 0, "dormant_no_j": 0}
    for s, r, err in kit.analyse():
        if r is None:
            check("X [fit %s] plans without an exception" % s["town"]["id"][-8:], False, err)
            continue
        t, fit, w = r["tag"], r["fit"], r["w"]
        notes["n"] += 1
        # K: castle stone (ward incl. keep/range, towers, moat) inside the reserve - replaces the square's "grounds" polygon
        check("K %s castle stone inside the reserve (0 m2 out)" % t, r["stone_out"] < 0.5, "%.1f m2" % r["stone_out"])
        check("K %s the feature carries the fit's facing and a fitted joint record (fit, bound, gate, facing)" % t, r["joint_ok"])
        check("K %s walls presence/built/kind do not depend on the fit (F0-3)" % t, r["same_walls"])
        check("F %s the fitted town drawn twice, and read back from JSON, is identical" % t, r["deterministic"])
        # O: replaces "no road in the grounds" on the square keep-out: keep = the reserve, the forecourt excluded
        check("O %s no plot within 4 m of the reserve, none in the forecourt" % t, not r["plots_near"] and not r["plots_fc"],
              "near %d, forecourt %d" % (r["plots_near"], r["plots_fc"]))
        check("O %s no building and no road inside the reserve (the forecourt aside)" % t,
              not r["bldg_in_reserve"] and not r["road_in_reserve"], "%d bldgs, %d roads" % (r["bldg_in_reserve"], r["road_in_reserve"]))
        # G: replaces the square's 12 m "street reaches the gate": the gate street ends at the fit's `approach`
        check("G %s the gate street ends within 3 m of `approach`" % t, r["gate_d"] <= 3.0, "%.1f m" % r["gate_d"])
        check("G %s ward + margin inside the ceiling square (the fit never outgrows what the town reserved)" % t,
              r["ward_margin_area"] <= r["ceiling_area"] + r["moat_area"], "%.0f vs %.0f" % (r["ward_margin_area"], r["ceiling_area"]))
        notes["reserve_over"] += r["reserve_area"] > r["ceiling_area"] + r["moat_area"]
        notes["gate"] += r["rebuild_gate_d"] > 3.0
        notes["lots"] += not r["lots_eq"]
        check("F %s a rebuild on the fitted joint keeps facing_deg equal" % t, r["rebuild_facing_eq"])
        if not w:
            continue
        # W: replaces "arc ends meet a curtain" and "no wall line crosses the grounds" (cp.buffer(-1)) on the square cases
        check("W %s no wall line crosses the ward (junction towers' bodies exempt) nor the moat" % t,
              not r["court_cut"] and not r["moat_cut"])
        check("W %s no house or plot under the wall" % t, not r["house_cut"], "%d" % r["house_cut"])
        check("W %s a junction tower at each junction (a walled castle's are its own towers)" % t, r["junc_towers_ok"])
        # (review A4) PLAN_FIT: each snapped end within 0.5 m of a perimeter tower; an open end by the castle only on
        # the two known leftovers (FIT-5, OPEN_ITEMS) - a wall that never snapped fails here
        known = any(x[-8:] in ("b27315a0", "c6a022ab") for x in (s["town"]["id"], s["fort"]["id"]))
        check("W %s every junction within 0.5 m of a perimeter tower, no open end by the castle" % t,
              r["snap_far"] == 0 and (r["open_end"] == 0 or known), "far %d open %d" % (r["snap_far"], r["open_end"]))
        notes["snap_far"] += r["snap_far"]
        notes["open_end"] += r["open_end"]
        if r["form"] == "citadel":
            check("W %s citadel: the enclosure holds the reserve + 10 m" % t, r.get("encl_holds") is True)
        elif fit["walled"]:
            check("W %s walled joined: no castle_arc (the castle's own curtain closes the country side)" % t, not r["arcs"])
        else:
            check("W %s unwalled joined: arc on the reserved line (0.5 m), away from the gate, castle_arc_on_line" % t,
                  r["arcs"] >= 1 and r["arc_on_line"] and r.get("arc_dev", 9.0) <= 0.5 and r.get("arc_gate_d", 0.0) >= 8.0,
                  "arcs %d dev %s gate_d %s" % (r["arcs"], r.get("arc_dev"), r.get("arc_gate_d")))
    check("the fit section is not vacuous (%d seats)" % notes["n"], notes["n"] >= 8)
    print("NOTE fit seats: %d; reserve over the ceiling square %d; wall ends not on a tower %d; open ends by the castle %d "
          "(known: b27315a0, c6a022ab, one doubled tower 55a23274)" % (notes["n"], notes["reserve_over"], notes["snap_far"], notes["open_end"]))
    print("NOTE fit rebuild: %d of %d seats' rebuilt gate moves more than 3 m from the first fit (facing always equal); "
          "%d of %d seats' served grounds lots differ from the fit's (the fit lays them on the pre-joint's own ground)"
          % (notes["gate"], notes["n"], notes["lots"], notes["n"]))


def main():
    setting_unit()
    forge_lazy()
    world_tiers()
    tally = {}
    for kind in ("Town", "City"):
        for arch in tp.ARCHETYPES[kind]:
            for k in range(SEEDS):
                try:
                    base = baseline(kind, arch, k)
                except Exception as exc:  # a crash is a failure, named
                    import traceback
                    traceback.print_exc()
                    check("X [%s %s #%d] the castle-less town plans" % (kind, arch, k), False, repr(exc))
                    continue
                for form in ("joined", "citadel"):
                    try:
                        _lay, res = run_case(kind, arch, form, k, base)
                    except Exception as exc:  # a crash is a failure, named
                        import traceback
                        traceback.print_exc()
                        check("X [%s %s %s #%d] plans without an exception" % (kind, arch, form, k), False, repr(exc))
                        continue
                    if res:
                        tally[(res[0], res[1])] = tally.get((res[0], res[1]), 0) + 1
    # (fix round 2, G5) a planted town that really lays its grid, its castle gate reached by a street
    for brg_tier in ((270.0, 2), (90.0, 2)):
        lay_g, res = run_case("Town", "planted_grid", "joined", 3, baseline("Town", "planted_grid", 3), brg_tier)
        check("G [planted grid, castle at %.0f] the grid is laid (not a crossroads town instead)" % brg_tier[0],
              lay_g.get("archetype") == "planted_grid", str(lay_g.get("archetype")))
    fit_section()
    print("castle towns exercised: " + ", ".join("%s/%s %d" % (f, w or "unwalled", n)
                                                 for (f, w), n in sorted(tally.items(), key=str)))
    print("NOTE %d castle towns ran short of SPARE plots only (every roster building placed): %s"
          % (len(SHORT), ", ".join(SHORT)))
    print("NOTE %d walled joined towns have the river between town and castle (no arc can join): %s"
          % (len(ACROSS), ", ".join(ACROSS)))
    print("NOTE %d castles found dry ground only past the turn cap: %s" % (len(PAST), ", ".join(PAST)))
    print("NOTE %d castles found no high ground by their bearing (the best-ranked spot; the gate street "
          "still checked): %s" % (len(LOW), ", ".join(LOW)))
    print("NOTE %d castle towns have a road that ends at the castle (roads_out_ids): %s"
          % (len(ROADS_OUT), ", ".join(ROADS_OUT)))
    if GSTEEP:
        print("NOTE gate streets: the longest stretch over the cart's grade %.0f m (%s), the steepest 2 m %.2f"
              % (max(GSTEEP)[0], max(GSTEEP)[2], max(x[1] for x in GSTEEP)))
    if NAT_IN:
        print("NOTE castles on their real ground: the natural fall inside the grounds up to %.1f m (median %.1f); "
              "the served ground off the natural at most %.2f m" % (max(x[1] for x in NAT_IN),
                                                                  float(np.median([x[1] for x in NAT_IN])),
                                                                  max(x[0] for x in NAT_IN)))
    if MOUTH:
        sm = [x for x in MOUTH if x[2] > 0.0]
        print("NOTE gate mouths: %d of %d smoothed (natural over cart grade); the steepest mouth %.3f (natural %.3f, %s)"
              % (len(sm), len(MOUTH), max(MOUTH)[0], max(MOUTH)[1], max(MOUTH)[3]))
    print("%d passed, %d failed" % (len(PASSED), len(FAILED)))
    print("RESULT: %s" % ("PASS" if not FAILED else "FAIL"))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
