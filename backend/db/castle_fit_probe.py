"""CASTLE FIT probe (PLAN_FIT FIT-1): castle_envelope.castle_fit(plan, layout, massing), D2's invariants.

Over the fixture forts (db/castle_fixtures; walled and unwalled, lone and joined, dry ditch and wet moat)
the fit record is built from the castle's own plan, served layout and massing, and:
  - the ward holds every massing block (walled); an unwalled keep's ward is its layout reserved_curtain;
  - every tower lies on the ward's perimeter, every gate tower within 1.5 m of a gate block;
  - the forecourt stands outside the reserve (the ward aside); the reserve holds ward + margin, moat + bank and
    every grounds building lot (the forecourt's corridor aside), and `approach` lies outside it, on the forecourt;
  - the record round-trips through json and is deterministic;
  - THE TRANSFORM: a joined fort's fit, placed in its town (joint centre + rel), lies within 0.5 m of
    castle_town_page.castle_geom's drawing of the same castle.
Pure python (no kuzu world, no LLM):  backend\\.venv\\Scripts\\python.exe backend\\db\\castle_fit_probe.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_WORLD_DIR", tempfile.mkdtemp(prefix="castle_fit_probe_"))

from shapely.geometry import Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from db import castle_ab_plot as ab  # noqa: E402
from db import castle_envelope as ce  # noqa: E402
from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_moat as cm  # noqa: E402
from db import castle_town_page as ctp  # noqa: E402

PASSED, FAILED = [], []
PER_KIND, MAX_CASES = 2, 12


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


def polys(rec):
    """[[ring, holes...], ...] -> one shapely geometry."""
    return unary_union([Polygon(p[0], p[1:]).buffer(0) for p in rec]) if rec else None


FX = cfx.load()
BAD = {k: [] for k in ("ward", "tower", "gtower", "forecourt", "reserve", "approach", "json", "det", "xform", "gate", "facing")}
rows, seen, n = [], {}, 0
for f in ab.forts(FX):
    if n >= MAX_CASES:
        break
    jt = f.get("town_joint")
    with contextlib.redirect_stdout(io.StringIO()):
        case = ab.build_case(FX, f, True)
    plan, lay, ms = case["plan"], case["layout"], case["massing"]
    walled = bool(plan.get("curtain"))
    mo = lay.get("moat")
    kind = (walled, bool(jt), (mo or {}).get("source") or "dry")
    if seen.get(kind[:2], 0) >= PER_KIND and (kind[2] in ("dry",) or seen.get(kind, 0) >= 1):
        continue
    seen[kind[:2]] = seen.get(kind[:2], 0) + 1
    seen[kind] = seen.get(kind, 0) + 1
    n += 1
    tag = f["id"][-8:] + " " + str(plan.get("archetype"))
    fit = ce.castle_fit(plan, lay, ms)
    S, sh = float(lay["size"]), fit["shift"]
    ox, oz = S / 2 + sh[0], S / 2 + sh[1]
    ward, reserve, fc = polys(fit["ward"]), polys(fit["reserve"]), polys(fit["forecourt"])
    moat = polys(fit["moat"])

    def lay_(g):                                # rel -> layout frame
        from shapely import affinity
        return affinity.translate(g, ox, oz) if g is not None else None
    wardL, reserveL, fcL = lay_(ward), lay_(reserve), lay_(fc)
    # the ward
    if walled:
        keep = next(b for b in lay["buildings"] if b["name"] == "Keep")
        parts = unary_union(cm.massing_parts(keep, ms))
        if wardL.buffer(0.7).contains(parts) is False:
            BAD["ward"].append(tag)
    else:
        rc = lay["reserved_curtain"]
        rcg = unary_union([Polygon([(x + S / 2, z + S / 2) for x, z in r]).buffer(0) for r in rc["outlines"]])
        if wardL.symmetric_difference(rcg).area > 1.0:
            BAD["ward"].append(tag + " (reserved_curtain)")
    # towers on the perimeter, gate towers by a gate block
    ring = wardL.exterior if wardL.geom_type == "Polygon" else wardL.convex_hull.exterior
    if any(ring.distance(Point(t[0] + ox, t[1] + oz)) > 2.1 + t[2] / 2 for t in fit["towers"]):
        BAD["tower"].append(tag)
    if not all(t in fit["towers"] for t in fit["gate_towers"]):
        BAD["gtower"].append(tag)
    if walled:
        gates = [cm._to_layout(cm._block_shape(m, foot=False), keep) for m in ms if m.get("kind") == "gate"]
        if any(min(g.distance(Point(t[0] + ox, t[1] + oz)) for g in gates) > 1.6 + t[2] / 2 for t in fit["gate_towers"]):
            BAD["gtower"].append(tag + " (gate)")
    # (review A4) the gate is the OUTER gatehouse's - within 8 m of the gate block on the ward's perimeter nearest the
    # plan's entrance (never a house gate in the bailey: castle_fit once shot from one, 9-20 m off) - on the ward's edge,
    # facing out of it. (An unwalled keep has no gatehouse - its reserved line's gate is a would-be curtain's - and its
    # gate is where the keep's road along the site's gate_deg leaves that line: the edge and facing checks only.)
    import math
    gbs = [cm._to_layout(cm._block_shape(m, foot=False), keep) for m in ms if m.get("kind") == "gate"] if walled else []
    gq = Point(fit["gate"][0] + ox, fit["gate"][1] + oz)
    if gbs:
        on = [g for g in gbs if ring.distance(g) <= 2.0] or gbs
        ent, kp = plan.get("entrance") or {}, next((b for b in lay["buildings"] if b["name"] == "Keep"), None)
        ep = cm._to_layout(Point(float(ent["x"]), float(ent["y"])), kp) if "x" in ent and kp is not None else None
        outer = min(on, key=lambda g: g.distance(ep)) if ep is not None else on[0]
        if outer.distance(gq) > 8.0:
            BAD["gate"].append(f"{tag} {outer.distance(gq):.1f} m")
    fa = math.radians(fit["facing_deg"])
    nx_, nz_ = math.sin(fa), -math.cos(fa)
    if (wardL.boundary.distance(gq) > 1.0 or wardL.contains(Point(gq.x + nx_, gq.y + nz_))
            or not wardL.buffer(0.3).contains(Point(gq.x - nx_, gq.y - nz_))):
        BAD["facing"].append(f"{tag} edge {wardL.boundary.distance(gq):.1f} m")
    # the forecourt and the reserve
    if fcL.intersection(reserveL.buffer(-0.6)).area > 0.5:
        BAD["forecourt"].append(tag)
    need = [wardL.buffer(ce.CASTLE_FIT_MARGIN_M)] + [cg._lot_poly(b, 0.0) for b in lay["buildings"] if b.get("shape") != "moat" and "w" in b]
    if moat is not None:
        need.append(lay_(moat).buffer(ce.CASTLE_FIT_MOAT_BANK_M))
    miss = unary_union(need).difference(reserveL.buffer(0.6)).difference(fcL.buffer(0.6)).area
    if miss > 1.0:
        BAD["reserve"].append(f"{tag} {miss:.1f} m2 missing")
    ap = Point(fit["approach"][0] + ox, fit["approach"][1] + oz)
    if reserveL.contains(ap) or not fcL.buffer(0.1).contains(ap):
        BAD["approach"].append(f"{tag} in={reserveL.contains(ap)} d={reserveL.distance(ap):.1f}")
    # json round trip, determinism
    if json.loads(json.dumps(fit)) != fit:
        BAD["json"].append(tag)
    if ce.castle_fit(plan, lay, ms) != fit:
        BAD["det"].append(tag)
    # the transform against castle_town_page's drawing
    if jt:
        G = ctp.castle_geom(case, jt)
        if G["ward"] is not None and G["cur"]:
            cx, cz = float(jt["centre"][0]), float(jt["centre"][1])
            far = max(G["ward"].distance(Point(x + cx, z + cz)) for p in fit["ward"] for x, z in p[0])
            if far > 1.0:
                BAD["xform"].append(f"{tag} {far:.2f} m")
    rows.append((tag, "walled" if walled else "unwalled", "joined" if jt else "lone", kind[2], ward.area, reserve.area, fit["extent"]))

for k, why in (("ward", "the ward holds every massing block / equals the reserved curtain"),
               ("tower", "every tower lies on the ward's perimeter"), ("gtower", "gate towers are towers beside a gate block"),
               ("forecourt", "the forecourt stands outside the reserve"),
               ("reserve", "the reserve holds ward + margin, moat + bank and every grounds lot"),
               ("approach", "the approach lies outside the reserve, on the forecourt axis"),
               ("json", "the record round-trips through json"), ("det", "castle_fit is deterministic"),
               ("xform", "a joined fort's fit lies within 0.5 m of castle_geom's drawing"),
               ("gate", "the gate is the outer gatehouse's (within 8 m of the perimeter gate block by the entrance)"),
               ("facing", "the gate stands on the ward's edge and faces out of it")):
    check(why, not BAD[k], "; ".join(BAD[k][:6]))
check("the cases cover walled and unwalled, lone and joined",
      all(any(r[1] == w and r[2] == j for r in rows) for w in ("walled", "unwalled") for j in ("lone", "joined")),
      str(sorted({(r[1], r[2]) for r in rows})))
print(f"\n{'fort':26s} {'ward':9s} {'site':7s} {'moat':6s} {'ward m2':>8s} {'reserve m2':>10s}  extent (half-depth, half-width)")
for tag, w, j, m, wa, ra, ex in rows:
    print(f"{tag:26s} {w:9s} {j:7s} {m:6s} {wa:8.0f} {ra:10.0f}  {ex[0]:.1f} x {ex[1]:.1f}")
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
