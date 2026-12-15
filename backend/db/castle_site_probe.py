"""CASTLE SITE probe (P4c C2, PLAN_P4C): castle_site.site over the forts of a forged world.

The forts are the castle fixtures (db/castle_fixtures: two worlds forged once from fixed seeds
as setting_probe forges one - MapGenerator + export_terrain_data + the real POIGenerator - and
kept, so every run reads the same forts; `--reforge` forges them again): every Fortification
carries its forge setting (C1) and, for a seat castle, its `town_joint` (P4a). Over those forts:
  - every relief reading occurs (flat, scarp, ridge, spur); river and coast are read on the same
    forts' settings with the water moved within reach (on the forged worlds measured, no fort
    stands within reach of a river or the sea - the closest were ~470 m and ~650 m);
  - the heightfield is the grounds square at 1 m, and matches the setting: a river carved where
    the setting has one within reach, the sea below water where it has a coast, neither where
    it has none;
  - the buildable polygon is never in water nor on a scarp, nor on ground steeper than a cliff;
  - moat_ok is false on every scarp, ridge and spur (U2), and on ground of more relief than
    MOAT_RELIEF_M; the gate never opens onto a steep fall unless joined;
  - a joined castle honours its town joint: the gate faces the town, its junctions and
    reserved square come across into the grounds' frame unmoved, the buildable lies inside the
    reserved square (U1);
  - deterministic (same input, same output) and under ~1 s a fort;
  - an old world's fort (no setting) has no site.

Pure python, no kuzu world, no LLM:
    backend\\.venv\\Scripts\\python.exe backend\\db\\castle_site_probe.py
"""
import copy
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402
import shapely  # noqa: E402
from scipy import ndimage  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402

from db import castle_site as cs  # noqa: E402
from db import town_plan as tp  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="castle_site_probe_")
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db import castle_fixtures as cfx  # noqa: E402

# THE FIXTURES (db/fixtures/castle_terrain_fixtures.json: two worlds forged once from fixed seeds -
# a crag or a ridge is a few castles in a hundred, and one world may hold only one; `--reforge`
# forges them again): every run reads the same forts (a fresh forge's ids are uuid4)
FX = cfx.load(reforge="--reforge" in sys.argv, work=WORK)
print(f"{len(FX['forts'])} forts with a setting (fixtures, seeds {FX['seeds']})")
CASES = [(f["id"], f["setting"], f["town_joint"], "forged") for f in FX["forts"]]
CASES += [(v["id"], v["setting"], None, "water") for v in FX["variants"]]

kinds = {"forged": {}, "water": {}}
BAD = {k: [] for k in ("shape", "river", "coast", "dry", "build", "moat", "gate", "joint", "json")}
times = []
n_joint = n_junct = 0
for fid, st, joint, src in CASES:
    t0 = time.perf_counter()
    P, s = cs.build(fid, st, st["grounds_m"], joint)
    times.append(time.perf_counter() - t0)
    r, hf, S = s["reading"], s["hf"], s["grounds_size"]
    kinds[src][r["kind"]] = kinds[src].get(r["kind"], 0) + 1
    tag = f"{src} {fid[-8:]} {r['kind']}"
    try:
        json.dumps(r)
        json.dumps(s["joint"])
    except TypeError as e:
        BAD["json"].append(f"{tag}: {e}")
    if hf.shape != (round(st["grounds_m"]),) * 2 or S != round(st["grounds_m"]) or hf.dtype != np.float32:
        BAD["shape"].append(f"{tag} {hf.shape}")
    # the heightfield matches the setting
    rv, co, Rm = st.get("river"), st.get("coast"), S / 2.0
    rv_near = isinstance(rv, dict) and (rv.get("through") or rv["dist"] / tp.WORLD_PER_M <= 1.38 * Rm)
    co_near = isinstance(co, dict) and co.get("dist") is not None and max(
        70.0, co["dist"] / tp.WORLD_PER_M) <= 1.36 * Rm
    if bool(rv_near) != (P.river is not None):
        BAD["river"].append(f"{tag}: setting near={rv_near} plan={P.river is not None}")
    elif P.river is not None and P.river_poly.intersects(P.mapbox):
        ln = LineString(P.river["line"]).intersection(P.mapbox.buffer(-3.0))
        pts = [q for g in tp._lines_of(ln) for q in g.coords] if not ln.is_empty else []
        bank = P.river_poly.buffer(14.0).difference(P.river_poly.buffer(8.0)).intersection(P.mapbox.buffer(-3.0))
        # (D-h) a river that only clips a corner of the grounds has no banks of its own to measure
        if pts and not bank.is_empty and (ln.length >= 20.0 and bank.area >= 60.0):
            hr = np.median([hf[min(S - 1, int(z)), min(S - 1, int(x))] for x, z in pts])
            bp = [tuple(q) for g in tp._polys_of(bank) for q in list(g.exterior.coords)[::3]]
            hb = np.median([hf[min(S - 1, int(z)), min(S - 1, int(x))] for x, z in bp])
            if not hr < hb - 1.0:
                BAD["river"].append(f"{tag}: river bed {hr:.1f} m not below its banks {hb:.1f} m")
    if bool(co_near) != (P.sea is not None):
        BAD["coast"].append(f"{tag}: setting near={co_near} plan={P.sea is not None}")
    elif P.sea is not None:
        sea_in = P.sea.intersection(P.mapbox.buffer(-2.0)).buffer(-2.0)
        if not sea_in.is_empty:
            q = sea_in.representative_point()
            if not hf[int(q.y), int(q.x)] < 0.0:
                BAD["coast"].append(f"{tag}: the sea at {q} stands {hf[int(q.y), int(q.x)]:.1f} m")
    if P.sea is None and float(hf.min()) < 0.0:
        BAD["coast"].append(f"{tag}: ground below the sea with no coast ({float(hf.min()):.1f} m)")
    # the buildable ground: dry, not a cliff
    if not r["buildable"]:
        BAD["build"].append(f"{tag}: no buildable ground")
    else:
        bp = Polygon(r["buildable"][0], r["buildable"][1:])
        wet = P.water_all.buffer(2.0) if P.water_all is not None else None
        if wet is not None and bp.intersection(wet).area > 1.0:
            BAD["dry"].append(f"{tag}: {bp.intersection(wet).area:.0f} m2 of the buildable ground in water")
        if P.scarp_poly is not None and bp.intersection(P.scarp_poly).area > 1.0:
            BAD["build"].append(f"{tag}: {bp.intersection(P.scarp_poly).area:.0f} m2 on a scarp")
        inner = bp.buffer(-4.0)
        if not inner.is_empty:
            xs, zs = np.meshgrid(np.arange(2, S - 2, 4.0), np.arange(2, S - 2, 4.0))
            m = shapely.contains_xy(inner, xs.ravel(), zs.ravel())
            if m.any():
                # (the ground's grade over a few metres: a cliff is sustained, one 1 m step is not)
                gz, gx = np.gradient(ndimage.uniform_filter(hf, 5, mode="nearest"), 1.0)
                g = np.hypot(gx, gz)[zs.ravel()[m].astype(int), xs.ravel()[m].astype(int)]
                if float(g.max()) > tp.SCARP_GRADE:
                    BAD["build"].append(f"{tag}: buildable ground at grade {float(g.max()):.2f} (a cliff)")
                if float(hf[zs.ravel()[m].astype(int), xs.ravel()[m].astype(int)].min()) < 0.0:
                    BAD["dry"].append(f"{tag}: buildable ground below the sea")
    # U2: no wet moat by a drop, nor on rolling ground - except by a river (user 11-16: a river moat fills from
    # the river at its level, dug down to it, so relief does not bar it; a drop still does)
    if r["moat_ok"] and (r["kind"] in ("scarp", "ridge", "spur")
                         or (r["relief_m"] > cs.MOAT_RELIEF_M and r["kind"] != "river")):
        BAD["moat"].append(f"{tag}: moat_ok with relief {r['relief_m']}")
    if r["kind"] in ("scarp", "ridge", "spur") and (r["moat_ok"] or not r.get("crest")):
        BAD["moat"].append(f"{tag}: moat_ok={r['moat_ok']} crest={bool(r.get('crest'))}")
    # the gate: the town's way when joined; else never onto a steep fall (unless all round)
    if joint:
        n_joint += 1
        jt = s["joint"]
        if abs(tp._adiff(r["gate_deg"], joint["facing_deg"])) > 0.11 or r["gate_from"] != "town":
            BAD["joint"].append(f"{tag}: gate {r['gate_deg']} not the town's facing {joint['facing_deg']}")
        # the town's frame -> the grounds' frame is one shift: the castle's centre onto (c, c)
        sh = np.asarray(P.C) - np.asarray(joint["centre"], dtype=float)
        res_l = Polygon(jt["reserved"])
        moved = [1 for qt, ql in zip(joint["reserved"], jt["reserved"])
                 if float(np.hypot(*(np.asarray(qt) + sh - ql))) > 0.08]
        if moved or len(jt["reserved"]) != len(joint["reserved"]) or not res_l.contains(Point(P.C)):
            BAD["joint"].append(f"{tag}: the reserved square moved")
        for qt, ql in zip(joint["junctions"], jt["junctions"]):
            n_junct += 1
            if float(np.hypot(*(np.asarray(qt) + sh - ql))) > 0.08:
                BAD["joint"].append(f"{tag}: a junction moved")
        if len(jt["junctions"]) != len(joint["junctions"]):
            BAD["joint"].append(f"{tag}: junctions lost")
        if r["buildable"] and not res_l.buffer(0.5).contains(Polygon(r["buildable"][0])):
            BAD["joint"].append(f"{tag}: the buildable ground leaves the reserved square")
    else:
        k = int(round(r["gate_deg"] / (360.0 / cs.N_RAYS))) % cs.N_RAYS
        if (360.0 * k / cs.N_RAYS) in r["steep_deg"] and len(r["steep_deg"]) < cs.N_RAYS:
            BAD["gate"].append(f"{tag}: the gate {r['gate_deg']} opens onto a drop")
check("every fort's heightfield is the grounds square at 1 m (float32 metres), JSON-safe reading",
      not BAD["shape"] and not BAD["json"], "; ".join((BAD["shape"] + BAD["json"])[:4]))
check("the heightfield matches the setting: a river carved (its bed below its banks) where the setting "
      "has one within reach, none where it has none", not BAD["river"], "; ".join(BAD["river"][:4]))
check("the heightfield matches the setting: the sea below water where it has a coast, no ground below "
      "the sea where it has none", not BAD["coast"], "; ".join(BAD["coast"][:4]))
check("the buildable ground is never in water (nor 2 m of it) nor below the sea", not BAD["dry"],
      "; ".join(BAD["dry"][:4]))
check("every fort has buildable ground, never on a scarp nor steeper than a cliff", not BAD["build"],
      "; ".join(BAD["build"][:4]))
check("U2: moat_ok false on every scarp, ridge and spur (each with its crest) and on rolling ground "
      "(a river site excepted: its moat is dug to the river's level)",
      not BAD["moat"], "; ".join(BAD["moat"][:4]))
check("a lone castle's gate never opens onto a steep fall (turned to the nearest approach, a spur's neck)",
      not BAD["gate"], "; ".join(BAD["gate"][:4]))
check("A9/U1: a joined castle's gate faces its town, its reserved square and junctions come across "
      "unmoved, its buildable ground stays in the reserved square",
      n_joint >= 10 and n_junct >= 4 and not BAD["joint"], f"joints {n_joint} junctions {n_junct} "
      + "; ".join(BAD["joint"][:4]))
fk, wk = kinds["forged"], kinds["water"]
print(f"reading kinds: forged {fk}  water variants {wk}")
check("every relief reading occurs over the forged world's forts (flat, scarp, ridge, spur)",
      all(fk.get(k, 0) >= 1 for k in ("flat", "scarp", "ridge", "spur")), f"{fk}")
check("river and coast are read with the water within reach (the forts' own settings, water moved in)",
      wk.get("river", 0) >= 2 and wk.get("coast", 0) >= 2, f"{wk}")

# deterministic, and at a smaller grounds size too (A5: the site is rebuilt at the final size)
nd = []
for fid, st, joint, src in CASES[:12] + CASES[-6:]:
    for g in (st["grounds_m"], 120.0):
        a, b = cs.site(fid, st, g, joint), cs.site(fid, copy.deepcopy(st), g, copy.deepcopy(joint))
        if (a["hf"].tobytes() != b["hf"].tobytes() or json.dumps(a["reading"], sort_keys=True)
                != json.dumps(b["reading"], sort_keys=True) or a["hf"].shape != (round(g),) * 2):
            nd.append(f"{fid[-8:]} @ {g}")
check("deterministic: the same fort, setting and size give the same heightfield and reading (and a "
      "120 m grounds gives a 120 m field)", not nd, "; ".join(nd[:4]))
check("under ~1 s a fort", max(times) < 1.0, f"max {max(times):.2f} s")
print(f"time per fort: mean {np.mean(times):.3f} s, max {max(times):.3f} s")
check("an old world's fort (no setting) has no site: today's flat castle",
      cs.site("loc_old", None, 150.0) is None and cs.site("loc_old", {}, 0) is None)

# (FIT-1a) THE KEEP TAKES THE CROWN: with crown_rule injected into each forged fort's setting (no town junctions),
# the keep's seat (the reading's crown, else the centre) stands within 2 m of the highest buildable ground in reach -
# found here by a plain scan: dry, off the rock, inside a joined castle's reserve, with room for the ward round it
# (the same 12 m-smoothed ground and room share castle_site reads) - wherever the ground has more than 5 m of relief
CR = {"n": 0, "moved": 0, "bad": [], "rise": []}
for fid, st, joint, src in CASES:      # (review B6: the water variants too - the river and coast crowns)
    if joint and joint.get("junctions"):
        continue
    P, s = cs.build(fid, dict(st, crown_rule=1), st["grounds_m"], joint)
    r0, r = cs.site(fid, st, st["grounds_m"], joint)["reading"], s["reading"]
    if r0["relief_m"] <= 5.0:
        continue
    CR["n"] += 1
    hs = ndimage.uniform_filter(P.h_land, 3, mode="nearest")
    ok = ~P.wet & ~P.stream_cells & ~P.scarp
    if s["joint"] and len(s["joint"]["reserved"]) >= 3:
        ok &= shapely.contains_xy(Polygon(s["joint"]["reserved"]).buffer(0), P.X, P.Z)
    if P.water_all is not None:     # (review B2: BANK_MARGIN_M off the water, on the castle's own bank)
        ok &= ~shapely.contains_xy(P.water_all.buffer(cs.BANK_MARGIN_M), P.X, P.Z)
    ok = ndimage.binary_erosion(ok)
    k, n = max(1, int(round(10.0 / P.c))), P.h_land.shape[0]
    top = None
    for i, j in zip(*np.nonzero(ok & (P.grade_land <= cs.FALL_GRADE) & (np.hypot(P.X - P.C[0], P.Z - P.C[1]) <= cs.CROWN_REACH * P.R))):
        if top is not None and hs[i, j] <= top:
            continue
        if P.river is not None and P.bank_side((P.X[i, j], P.Z[i, j])) != P.bank_side(P.C):
            continue
        w = (slice(max(0, i - k), i + k + 1), slice(max(0, j - k), j + k + 1))
        if (ok[w] & (P.h_land[w] >= hs[i, j] - cs.PLATEAU_DROP_M)).sum() >= cs.CROWN_ROOM_SHARE * (2 * k + 1) ** 2:
            top = hs[i, j] if top is None else max(top, hs[i, j])
    i0, j0 = int(round(P.C[1] / P.c)), int(round(P.C[0] / P.c))
    # (review B6) the keep's seat read off the ground at the crown, not the reading's own crown_m
    seat = float(cs._samp(P, hs, r["crown"])[0]) if r.get("crown") else float(hs[i0, j0])
    if r.get("crown"):
        CR["moved"] += 1
        CR["rise"].append(seat - float(hs[i0, j0]))
        if not Polygon(r["buildable"][0]).buffer(1.0).contains(Point(r["crown"])):
            CR["bad"].append(f"{fid[-8:]}: the crown {r['crown']} is off its buildable ground")
    kg = int(round(r["gate_deg"] / (360.0 / cs.N_RAYS))) % cs.N_RAYS
    # (crown fix G1) a crown falls on every side: from it a real drop is a cliff bearing (castle_site's cliff_deg)
    if not joint and (360.0 * kg / cs.N_RAYS) in r.get("cliff_deg", r["steep_deg"]) and len(r["steep_deg"]) < cs.N_RAYS:
        CR["bad"].append(f"{fid[-8:]}: from its crown the gate {r['gate_deg']} opens onto a drop")
    if top is not None and seat < top - 2.0:
        CR["bad"].append(f"{fid[-8:]} {r['kind']}: the keep's seat {seat:.1f} m, the highest buildable ground {top:.1f} m")
print(f"crown: {CR['moved']} of {CR['n']} forts with relief > 5 m take a crown, rising "
      f"{np.mean(CR['rise'] or [0]):.1f} m on average (max {max(CR['rise'] or [0]):.1f} m)")
check("FIT-1a: with crown_rule, the keep's seat stands within 2 m of the highest buildable ground in reach "
      "(every fort with relief > 5 m), on its buildable ground, a lone one's gate never onto a drop", CR["n"] >= 20 and not CR["bad"],
      f"{CR['n']} forts; " + "; ".join(CR["bad"][:4]))

# (PLAN_CT CT-1bp) RULE 2 beside rule 1 (the "within 2 m of the top" check above stays for rule 1 until CT-12): with
# crown_rule 2 the keep's seat is the scorer's - every reading carries its seat record (source, score, reject) and its
# defended bearings; a non-centre seat qualified (no reject: ROOM and an open approach), stands on its buildable ground,
# and its gate opens off a defended bearing. Lone castles only (the seat of a joined one is its town's).
R2 = {"n": 0, "src": {}, "bad": []}
for fid, st, joint, src in CASES:
    if joint and joint.get("junctions"):
        continue
    P, s = cs.build(fid, dict(st, crown_rule=2), st["grounds_m"], joint)
    r = s["reading"]
    R2["n"] += 1
    sd = r.get("seat")
    if not sd or "cliff_deg" not in r or "water_deg" not in r:
        R2["bad"].append(f"{fid[-8:]}: no seat record / defended bearings")
        continue
    R2["src"][sd["source"]] = R2["src"].get(sd["source"], 0) + 1
    if sd["source"] == "centre":
        continue
    gd = r.get("gate_deg")
    if sd.get("reject") is not None:
        R2["bad"].append(f"{fid[-8:]} {sd['source']}: rejected ({sd['reject']}) yet seated")
    elif not r.get("crown") or not Polygon(r["buildable"][0]).buffer(1.0).contains(Point(r["crown"])):
        R2["bad"].append(f"{fid[-8:]} {sd['source']}: the seat {r.get('crown')} is off its buildable ground")
    elif gd is not None and any(abs((gd - d + 180.0) % 360.0 - 180.0) <= 5.0 for d in r["cliff_deg"] + r["water_deg"]):
        R2["bad"].append(f"{fid[-8:]} {sd['source']}: the gate {gd} opens onto a defended bearing")
print(f"CT-1bp rule 2: {R2['n']} lone castles, seats {R2['src']}")
check("CT-1bp: with crown_rule 2 every lone castle has a seat record and defended bearings; a non-centre seat qualified, "
      "on its buildable ground, its gate off a defended bearing", R2["n"] >= 20 and not R2["bad"], "; ".join(R2["bad"][:4]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
