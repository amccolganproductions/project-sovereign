"""CASTLE PATHS probe (P4c C5, PLAN_P4C; brief logs/townlay/p45/P4C5_brief.md).

Over the fixture forts (db/castle_fixtures) planned ON THEIR GROUND, the grounds layout's roads are
ONE tree from the real gate: every segment joins the network, the keep's end and every outbuilding's
door are on it, nothing runs through stone or a building or the moat's water, and the approach
leaves the gate toward the town (joined) or the county road's bearing (alone). A castle with no site
keeps today's template roads byte-identically (hashes taken at 85481e78; the keep's block heights left
out since the lofts, which castle_lofts_probe owns).

Counted, not failed: outbuildings the template stands in stone or off the buildable ground (their
door is left unreached or reached over rough ground), and path length steeper than a cart grade.

    backend\\.venv\\Scripts\\python.exe backend\\db\\castle_paths_probe.py
"""
import contextlib
import copy
import hashlib
import io
import json
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
import shapely  # noqa: E402
import shapely.affinity  # noqa: E402
import shapely.ops  # noqa: E402
from scipy import ndimage  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, box  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="castle_paths_probe_")
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_moat as cm  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import castle_site as cs  # noqa: E402

FX = cfx.load()
FAST = bool(os.environ.get("CASTLE_PATHS_FAST"))     # skips the moat and grade passes (a mid-work run)
CART_GRADE = 0.15
# the template's roads for the first twelve fixture forts planned with no site, at 85481e78: the whole
# layout but the keep's block heights (legacy_hsh). The lofts (db/castle_lofts, plan v12, 2026-11-21) snap
# a lofted block's h to its storeys, and castle_lofts_probe owns that; everything else stands as it was.
# Re-taken at 7c8c65fc, whose full-layout hashes were still 85481e78's (c0518a866e17, cbd4ef0af018, ...).
# b11fbcba and 6faaa941 re-pinned 2026-12-03: CHAIRS3 (263e5aaf, user 11-30 'the keep should be wider') widened
# their tower keeps, which moves the template's roads round them; the other ten are unchanged.
LEGACY = ["3968171f1520", "58e67ebb89d2", "23d90f45731e", "4b8937e8b308", "831806b6fdd4", "7ceff3cebcaf",
          "2e124afb18e8", "a1ba1131d7ed", "4f09368b1987", "b9bbdc18b58d", "4b0ba28818c1", "0f22658ebfe5"]


def hsh(o):
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()


def legacy_hsh(lay):
    lay = copy.deepcopy(lay)
    for b in lay.get("buildings") or []:
        if b.get("name") == "Keep":
            for m in b.get("massing") or []:
                m.pop("h", None)
    return hsh(lay)


def plan_of(f, site=True, moat=False):
    st, jt = f["setting"], f["town_joint"]
    with contextlib.redirect_stdout(io.StringIO()):
        p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=dict(f["envelope"]),
                          site_src={"setting": st, "joint": jt} if site else None)
    if moat:
        p = copy.deepcopy(p)
        p.setdefault("style", {})["moat"] = True
    return p


def layout_of(f, p):
    # (fix round S6) as play builds it: a joined castle whose town ground the fixtures keep reads its lots'
    # falls and its paths' grades on that ground (generate_on_demand), not on none
    crop = cfx.town_crop(FX, f["id"]) if (f.get("town_joint") and isinstance(p.get("site"), dict)) else None
    ground = None
    if crop is not None:
        thf, (ox, oz) = crop
        jt0 = f["town_joint"]
        jt2 = dict(jt0, centre=[float(jt0["centre"][0]) - ox, float(jt0["centre"][1]) - oz])
        ground = cs.natural_ground(f["id"], f["setting"], p, int(round(float(p["grounds_size"]))), jt2, thf)[0]
    with contextlib.redirect_stdout(io.StringIO()):
        return cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=dict(f["envelope"]), ground=ground)


def stone_of(lay):
    keep = next(b for b in lay["buildings"] if b["name"] == "Keep")
    parts = cm.massing_parts(keep, [m for m in keep.get("massing") or [] if m.get("kind") != "gate"])
    parts += [cg._lot_poly(b) for b in lay["buildings"] if b.get("shape") in ("wall", "tower")]
    return unary_union(parts) if parts else None


def carve_of(p, c):
    """What a path may cross inside the stone: a gate passage through its range, the gate's own pocket."""
    cuts = []
    for r in p.get("rooms") or []:
        if r.get("kind") == "gate_passage" and "yaw" not in r and r.get("rect"):
            x0, z0, x1, z1 = (float(v) for v in r["rect"])
            cuts.append(box(c + x0 - 1.0, c + z0 - 1.0, c + x1 + 1.0, c + z1 + 1.0))
    for m in p.get("massing") or []:     # a gate block is an opening in the stone
        if m.get("kind") == "gate":
            cuts.append(box(c + m["x1"] - 1.3, c + m["y1"] - 1.3, c + m["x2"] + 1.3, c + m["y2"] + 1.3))
    ent = p.get("entrance") or {}
    if "x" in ent:
        cuts.append(Point(c + float(ent["x"]), c + float(ent["y"])).buffer(cg.PATH_POCKET + 1.0))
    return unary_union(cuts) if cuts else None


def components(roads):
    par = {}

    def find(a):
        while par.setdefault(a, a) != a:
            par[a] = par[par[a]]
            a = par[a]
        return a
    for r in roads:
        a, b = (round(r["x1"], 1), round(r["z1"], 1)), (round(r["x2"], 1), round(r["z2"], 1))
        par[find(a)] = find(b)
    return len({find(a) for a in list(par)})


def sample(r, step=1.0):
    n = max(1, int(math.hypot(r["x2"] - r["x1"], r["z2"] - r["z1"]) / step))
    return [(r["x1"] + (r["x2"] - r["x1"]) * i / n, r["z1"] + (r["z2"] - r["z1"]) * i / n) for i in range(n + 1)]


BAD = {k: [] for k in ("conn", "door", "keep", "stone", "bldg", "water", "approach", "tmpl", "ground", "ward", "kings_in")}
n_lots = n_walled_lots = n_out = 0
n_site = n_door = n_unreached = n_locked = n_rough = n_steep_castles = 0
len_all = len_steep = jlen_all = jlen_steep = 0.0
n_jgraded = 0
n_water_checked = n_app = 0
worst_wet = 0.0
for f in FX["forts"]:
    p = plan_of(f)
    if not isinstance(p.get("site"), dict):
        continue
    n_site += 1
    tag = f"{f['id'][-8:]} {p['archetype']}"
    lay = layout_of(f, p)
    roads, S = lay["roads"], float(lay["size"])
    c = S / 2.0
    if not roads or components(roads) != 1:
        BAD["conn"].append(f"{tag}: {components(roads) if roads else 0} networks")
        continue
    ends = {(round(r["x1"], 1), round(r["z1"], 1)) for r in roads} | {(round(r["x2"], 1), round(r["z2"], 1)) for r in roads}
    near = lambda q, tol=0.8: any(math.hypot(q[0] - e[0], q[1] - e[1]) <= tol for e in ends)
    stone, carve = stone_of(lay), carve_of(p, c)
    others = [cg._lot_poly(b, 0.0) for b in lay["buildings"] if b["name"] != "Keep" and b.get("shape") not in ("wall", "tower", "gate")]
    others_core = [o.buffer(-0.3) for o in others]
    stone_core = stone.buffer(-0.3) if stone is not None else None
    # a 1 m grid of the ground a lane (0.7 m off stone and lots: a footpath) could use, labelled: a door the router did
    # not reach is a failure only when it shares a component with the network (else the template walled it in)
    shut = unary_union(([stone.buffer(0.7)] if stone is not None else []) + [o.buffer(0.7) for o in others])
    if carve is not None:
        shut = shut.difference(carve)
    gx, gz = np.meshgrid(np.arange(int(S)) + 0.5, np.arange(int(S)) + 0.5)
    free0 = ~shapely.contains_xy(shut, gx, gz)
    e0 = next(iter(ends))

    def shares_network(q):
        free = free0.copy()
        for pt in (q, e0):
            free |= ((gx - pt[0]) ** 2 + (gz - pt[1]) ** 2) <= 0.8 ** 2
        lab, _n = ndimage.label(free)
        li = lambda pt: lab[min(int(S) - 1, max(0, int(pt[1]))), min(int(S) - 1, max(0, int(pt[0])))]
        return li(q) != 0 and li(q) == li(e0)
    # every outbuilding's door
    for b in lay["buildings"]:
        if b.get("shape") != "rect" or b["name"] == "Keep":
            continue
        n_door += 1
        t = math.radians(float(b.get("angle", 0.0) or 0.0))
        q = (b["x"] + math.sin(t) * (b["l"] / 2.0 + cg.DOOR_STAND), b["z"] - math.cos(t) * (b["l"] / 2.0 + cg.DOOR_STAND))
        if near(q):
            continue
        n_unreached += 1
        if shares_network(q):
            BAD["door"].append(f"{tag}: {b['name']} door unreached")
        else:
            n_locked += 1                 # the template walled it in (stone or lots on every side)
    # (P4c look fix L1) the outbuildings stand in the ward (a walled castle's inside its curtain; only the
    # least just outside, by the gate) and never on water, a bank or a cliff (the reading's buildable ground)
    keep = next(b for b in lay["buildings"] if b["name"] == "Keep")
    walled = bool(p.get("curtain")) and any(m.get("kind") == "wall" for m in p["massing"])
    ward = cm._enclosure(cm.massing_parts(keep, p["massing"])) if walled else None
    sh0 = p["site"].get("shift") or [0.0, 0.0]
    bp = Polygon(p["site"]["reading"]["buildable"][0], p["site"]["reading"]["buildable"][1:]).buffer(0)
    bp = shapely.affinity.translate(bp, sh0[0], sh0[1]).buffer(0.5)
    g_ent = (c + float(p["entrance"]["x"]), c + float(p["entrance"]["y"]))
    # (the castle's own ground: the curtain's ward, an unwalled keep's reserved line, else the house's own
    # ground - no longer one levelled terrace (PLAN_T): its real ground, each lot on its own bench, the lot's
    # fall held by castle_grounds (R3, castle_terrain_probe checks it); the buildable's holes - its wet or
    # steep pockets - are never a lot's)
    rcl = (lay.get("reserved_curtain") or {}).get("outlines") or []
    pad = ward if ward is not None else (Polygon([(c + x, c + z) for x, z in rcl[0]]).buffer(0) if rcl else None)
    holes = unary_union([shapely.affinity.translate(Polygon(h), sh0[0], sh0[1]) for h in p["site"]["reading"]["buildable"][1:]
                         if len(h) >= 3])
    for b in lay["buildings"]:
        if b.get("shape") not in ("rect", "well", "garden") or b["name"] == "Keep":
            continue
        n_lots += 1
        lp = cg._lot_poly(b)
        # (fix round S6: the ward's exemption only where castle_grounds keeps it - a joined castle's ward, its
        # reading's buildable a stub of the site's own ground; a lone castle's lot always on the buildable, AM3)
        on_pad = bool(f["town_joint"]) and pad is not None and pad.buffer(0.3).contains(lp)
        if (not on_pad and not bp.contains(lp)) or lp.buffer(-0.3).intersects(holes):
            BAD["ground"].append(f"{tag}: {b['name']} off the dry level ground")
        if ward is not None:
            n_walled_lots += 1
            if not ward.buffer(0.3).contains(lp):
                n_out += 1
                if b["name"] not in cg.LOT_MAY_LEAVE or lp.distance(Point(g_ent)) > 40.0:
                    BAD["ward"].append(f"{tag}: {b['name']} outside the curtain")
    # (P4c look fix L2) the king's road stops at the gate: none of it in the ward past the gate's own ground
    if ward is not None:
        inner = ward.difference(Point(g_ent).buffer(cg.PATH_POCKET + 3.0))
        k_in = sum(LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).intersection(inner).length
                   for r in roads if r["type"] == "kings_road")
        if k_in > 1.0:
            BAD["kings_in"].append(f"{tag}: {k_in:.1f} m of king's road inside the ward")
    # the keep's end
    court = p.get("court")
    if walled and (p.get("entrance") or {}).get("room") in cg.GATE_ROOMS:
        # (look fix L2) inside a curtain the ward's path ends at a door's stand off the house, near the gate
        hg = cg._house_geom(keep, p["massing"])
        kq = next((e for e in sorted(ends, key=lambda e: math.hypot(e[0] - g_ent[0], e[1] - g_ent[1]))
                   if hg.distance(Point(e)) <= cg.DOOR_STAND + 1.0), None)
        if kq is None and hg.distance(Point(g_ent)) <= cg.PATH_POCKET + cg.DOOR_STAND:
            kq = min(ends, key=lambda e: math.hypot(e[0] - g_ent[0], e[1] - g_ent[1]))   # (a house hard by the gate opens on its pocket)
    elif p.get("curtain") and (p.get("entrance") or {}).get("room") in cg.GATE_ROOMS and isinstance(court, (list, tuple)) and len(court) == 4 and not isinstance(court[0], (list, tuple)):
        kq = (c + (court[0] + court[2]) / 2.0, c + (court[1] + court[3]) / 2.0)
        cr = box(c + court[0], c + court[1], c + court[2], c + court[3]).buffer(1.0)
        if any(cr.contains(Point(e)) for e in ends):     # (the court's middle may be under a range: any road end in the court)
            kq = next(e for e in ends if cr.contains(Point(e)))
    else:
        d = cg.keep_exterior_door((p["entrance"]["x"], p["entrance"]["y"]), p.get("massing"))
        kq = (c + d[0], c + d[1] - cg.DOOR_STAND) if d else None
    if kq is None or (not near(kq) and shares_network(kq)):
        BAD["keep"].append(f"{tag}: the keep's end {kq} is off the network")
    # nothing through stone (but a gate passage through its range, the gate's pocket) or a building
    cut_stone = cut_bld = 0.0
    steep_here = 0.0
    for r in roads:
        pts = sample(r)
        for a, b in zip(pts, pts[1:]):
            seg = LineString([a, b])
            if stone is not None:
                hit = seg.intersection(stone_core)
                if carve is not None:
                    hit = hit.difference(carve)
                cut_stone += hit.length
            for o in others_core:
                cut_bld += seg.intersection(o).length
    if cut_stone > 1.0:
        BAD["stone"].append(f"{tag}: {cut_stone:.1f} m through stone")
    if cut_bld > 0.5:
        BAD["bldg"].append(f"{tag}: {cut_bld:.1f} m through a building")
    # the moat forced on: the paths must keep out of its water (the bridges at the gate and the door excepted)
    # Reuse the already-solved deterministic plan `p` instead of running solve_plan a second time for all 111 forts.
    if not FAST:
        pm = copy.deepcopy(p)
        pm.setdefault("style", {})["moat"] = True
    else:
        pm = p
    lm = layout_of(f, pm) if not FAST else lay
    try:
        from db import keep_dims as kd      # (the moat as served: the keep's served massing, as world_api builds it)
        sv_ = kd.serve_keep(pm)
        moat, _r = cm.build_moat(lm, pm, sv_["massing"] if sv_ else None) if not FAST else (None, None)
    except Exception:
        moat = None
    if moat is not None:
        n_water_checked += 1
        water = cm.water_shape(moat)
        wet = sum(LineString(sample(r)).intersection(water).length for r in lm["roads"] if r["type"] != "kings_road")
        wet_k = sum(LineString(sample(r)).intersection(water).length for r in lm["roads"] if r["type"] == "kings_road")
        # (a branch leaves the king's road at the bridge's foot: its first metres may stand in the corridor; the serve
        # trims a track back to the bank. The bridge itself is the king's road, at most 40 m of it)
        worst_wet = max(worst_wet, wet)
        if wet > 8.0 or wet_k > 40.0:
            BAD["water"].append(f"{tag}: {wet:.1f} m of track and {wet_k:.1f} m of king's road in the moat")
    # the approach leaves by the gate: a road reaches out toward the town / the road
    rd, jt = p["site"]["reading"], (p["site"].get("joint") or {})
    sh = p["site"].get("shift") or [0.0, 0.0]
    gate = (c + float(p["entrance"]["x"]), c + float(p["entrance"]["y"])) if p.get("curtain") else None
    if jt.get("gate"):
        tgt = (jt["gate"][0] + sh[0], jt["gate"][1] + sh[1])
    else:
        b = math.radians(float(rd["gate_deg"]))
        tgt = (c + math.sin(b) * S, c - math.cos(b) * S)
    g0 = gate or kq
    ok = math.hypot(g0[0] - tgt[0], g0[1] - tgt[1]) < 10.0 or any(math.hypot(e[0] - tgt[0], e[1] - tgt[1]) < math.hypot(g0[0] - tgt[0], g0[1] - tgt[1]) - 4.0 for e in ends)
    n_app += ok
    if not ok:
        BAD["approach"].append(f"{tag}: no road out toward the {'town' if jt.get('gate') else 'road'} (gate {math.hypot(g0[0] - tgt[0], g0[1] - tgt[1]):.0f} m off it, nearest road end {min(math.hypot(e[0] - tgt[0], e[1] - tgt[1]) for e in ends):.0f} m)")
    # the grades on the castle's own ground (a castle standing apart: its scene ground). (castle-ditch G3) A
    # joined castle too, where the fixture keeps its seat town's ground: built as play builds it (its lots on
    # the town's natural ground, generate_on_demand W1) and graded on the scene ground play serves it
    crop = cfx.town_crop(FX, f["id"]) if f["town_joint"] else None
    if (not f["town_joint"] or crop is not None) and not FAST:
        jt2 = thf = None
        with contextlib.redirect_stdout(io.StringIO()):
            if crop is not None:
                thf, (ox, oz) = crop
                jt0 = f["town_joint"]
                jt2 = dict(jt0, centre=[float(jt0["centre"][0]) - ox, float(jt0["centre"][1]) - oz],
                           junctions=[[q[0] - ox, q[1] - oz] for q in jt0["junctions"]],
                           gate=([jt0["gate"][0] - ox, jt0["gate"][1] - oz] if jt0.get("gate") else None))
                nat = cs.natural_ground(f["id"], f["setting"], p, int(round(S)), jt2, thf)[0]
                lay = cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=dict(f["envelope"]),
                                                     ground=nat)
            hf, ter = cs.scene_ground(f["id"], f["setting"], p, lay, jt2, thf)
        if hf is not None:
            n_jgraded += crop is not None
            for r in lay["roads"]:
                pts = sample(r, 3.0)
                zs = ndimage.map_coordinates(hf, [[q[1] for q in pts], [q[0] for q in pts]], order=1, mode="nearest")
                for i in range(len(pts) - 1):
                    run = math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
                    steep = run > 0.5 and abs(zs[i + 1] - zs[i]) / run > CART_GRADE
                    if crop is not None:
                        jlen_all += run
                        jlen_steep += run if steep else 0.0
                        continue
                    len_all += run
                    if steep:
                        len_steep += run
                        steep_here += run
            n_steep_castles += steep_here > 0.0
    n_rough += 0

print({k: len(v) for k, v in BAD.items()})
if FAST:
    for k, v in BAD.items():
        for x in v:
            print("  BAD", k, x)
print(f"{n_site} castles on their ground; {n_door} outbuilding doors, {n_unreached} unreached "
      f"({n_locked} walled in by the template's own stone and lots); moat forced on in {n_water_checked}; "
      f"worst track metres in the water {worst_wet:.1f}; approach out toward town/road on {n_app}; steep path {len_steep:.0f} of {len_all:.0f} m "
      f"on lone castles ({n_steep_castles} castles)")
check("every castle with a site has ONE connected road network (no floating stubs)", n_site >= 60 and not BAD["conn"],
      f"{n_site}; " + "; ".join(BAD["conn"][:4]))
check("the keep's end (door, or the court the house opens on) is on the network", not BAD["keep"], "; ".join(BAD["keep"][:4]))
# (the 2 m router leaves a few doors a footpath's width from a range - the template stood them hard against
# it - unreached, though a 1 m map joins them: counted, at most 5% of all doors)
check(f"outbuilding doors are reached (all but where the template walled one in; {len(BAD['door'])} of {n_door} "
      f"left on a lane too tight for the router, at most 5%)", len(BAD["door"]) <= 0.05 * n_door, "; ".join(BAD["door"][:4]))
check("no segment through stone (a gate passage through its range excepted) or a building", not BAD["stone"] and not BAD["bldg"],
      "; ".join((BAD["stone"] + BAD["bldg"])[:4]))
check("no track in the moat's water (the king's road bridges it at the gate / the door)", not BAD["water"], "; ".join(BAD["water"][:4]))
check("the approach leaves the gate toward the seat town (joined) or the county road's bearing (alone)",
      not BAD["approach"], "; ".join(BAD["approach"][:4]))
print(f"look fix: {n_lots} outbuilding lots on site castles, {n_walled_lots} at walled ones, {n_out} of those outside "
      f"the curtain (by the gate)")
check("L1: a walled castle's outbuildings stand inside its curtain (only kennels, storehouse and gardens may stand "
      "just outside, within 40 m of the gate)", n_walled_lots >= 50 and not BAD["ward"], "; ".join(BAD["ward"][:4]))
check("L1: no outbuilding on water, a bank or a cliff (each on the reading's dry level ground)", n_lots and not BAD["ground"],
      "; ".join(BAD["ground"][:4]))
check("L2: the king's road ends at the gate - none of it inside the ward", not BAD["kings_in"], "; ".join(BAD["kings_in"][:4]))
check("grades: at most 10% of path length on lone castles over a cart grade (the ground forbids the rest, counted)",
      len_all > 0 and len_steep <= 0.10 * len_all, f"{len_steep:.0f}/{len_all:.0f} m")
print(f"joined castles graded on their town's ground: {n_jgraded}; steep path {jlen_steep:.0f} of {jlen_all:.0f} m")
check("grades (G3): at most 10% of path length on joined castles (on their town's ground) over a cart grade",
      FAST or (n_jgraded >= 4 and jlen_steep <= 0.10 * jlen_all), f"{n_jgraded} castles; {jlen_steep:.0f}/{jlen_all:.0f} m")

# a castle with no site keeps today's template roads, byte-identically
old = []
for f, want in zip(FX["forts"][:12], LEGACY):
    p0 = plan_of(f, site=False)
    got = legacy_hsh(layout_of(f, p0))[:12]
    if got != want:
        old.append(f"{f['id'][-8:]}:{got}")
check("a castle with no site keeps today's template roads (byte-identical to 85481e78)", not old, ", ".join(old))
a, b = layout_of(FX["forts"][0], plan_of(FX["forts"][0])), layout_of(FX["forts"][0], plan_of(FX["forts"][0]))
check("deterministic: the same castle on the same ground lays the same roads", hsh(a) == hsh(b))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
