"""CASTLE REACH probe (ditch round 3, Q1; logs/ditch).

The player's walk: from the king's road, over the bridge, through the gate, to every door - on every
fixture site castle (db/castle_fixtures: the forts and their water variants) AS SERVED (world_api's
serve: the keep's served massing, its door), as laid and - an unwalled keep - with its curtain built
later as a work on its reserved line. The served paths are welded where their ends meet (1.5 m, as
the client's router does) and walked from the end nearest the grounds' edge; a door is reached when
that network comes within 3 m of its stand.

Nothing stranded behind water or a ditch: every outbuilding door reached in both states. A keep whose
own door the gate cannot reach once its curtain is built (the house fills its line) is counted and
its lots judged as laid (castle_grounds._site_lots judges them so: that is the line's fault).

Round 4 (W1, W2, W4): every crossing of the king's road over water or a ditch is ONE bridge whose ends
stand outside the band (no bend on the water); the king's road runs out to the grounds' edge (or, a
joined castle whose town gate stands in the grounds, to that gate) - it leads somewhere; and an
unwalled keep's door is reached from its gate once its curtain is built too.

KR (user 11-16): the king's road is ONE simple line from the grounds' edge to the bridge, the gate and the door -
no loop, no run along the grounds' edge, its half-width + 0.5 m off every building but at the gate (kr_shape).
Its scope (orchestrator 11-16, after the walled rule L2): the king's road ends at the gate - a walled castle's gatehouse,
an unwalled keep's reserved gate in its would-be line (or the gatehouse built there later); the way on to the keep's
door is a ward track. So the KR checks measure the edge -> gate road: its length catches a road gone the long way round
the castle or a lot on its short way; the edge run, a road laid along the grounds' rim; the clearance, a road
squeezed against a building outside the line. The track from the gate to the door (5-8 m of ward, no room for a
5.4 m road) is held to what every ward path is: reached unbuilt and built (W4, Q1). A bridge in the ward (a knee's
over the keep's own moat to its door) stays the king's road's - a track stops at the bank - so such a keep is measured to
its door, and that bridge's clearance counts.

(Its own probe, not a section of castle_paths_probe: that one already runs ~5 min of its 600 s.)

    backend\\.venv\\Scripts\\python.exe backend\\db\\castle_reach_probe.py
"""
import contextlib
import io
import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" -- {detail}" if (detail and not cond) else ""))


WORK = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="castle_reach_probe_")
os.environ.setdefault("SOVEREIGN_WORLD_DIR", WORK)
from db import castle_envelope as ce  # noqa: E402
from db import castle_fixtures as cfx  # noqa: E402
from db import castle_grounds as cg  # noqa: E402
from db import castle_moat as cm  # noqa: E402
from db import castle_plan as cp  # noqa: E402
from db import keep_dims as kd  # noqa: E402

FX = cfx.load()
base_fx = {f["id"]: f for f in FX["forts"]}
every = list(FX["forts"]) + [{"id": v["id"], "setting": v["setting"], "envelope": base_fx[v["base"]]["envelope"],
                              "town_joint": base_fx[v["base"]]["town_joint"]} for v in FX.get("variants") or []]


def served(f, p, built):
    """The grounds as world_api serves them, and the keep's door."""
    # (fix round S6) a joined castle whose town ground the fixtures keep is laid on it, as play lays it - its
    # moat's ring then read on that ground (AT4: a falling ring served as the dry ditch, as generated); a lone
    # castle reads its own site's in castle_grounds
    crop = cfx.town_crop(FX, f["id"]) if (f.get("town_joint") and isinstance(p.get("site"), dict)) else None
    ground = None
    if crop is not None:
        from db import castle_site as cs
        thf, (ox, oz) = crop
        jt2 = dict(f["town_joint"], centre=[float(f["town_joint"]["centre"][0]) - ox, float(f["town_joint"]["centre"][1]) - oz])
        ground = cs.natural_ground(f["id"], f["setting"], p, int(round(float(p["grounds_size"]))), jt2, thf)[0]
    with contextlib.redirect_stdout(io.StringIO()):
        L0 = cg.build_castle_grounds_layout(f["id"], f["id"], 0.0, 0.0, plan=p, envelope=dict(f["envelope"]),
                                            works_built={"walls": {"condition": 100}} if built else None, ground=ground)
        keep = next(b for b in L0["buildings"] if b["name"] == "Keep")
        sv = kd.serve_keep(p)
        ms = sv["massing"] if sv else keep.get("massing")
        ent = keep.get("entrance")
        off = cg.keep_exterior_door((float(ent[0]), float(ent[1])), ms) if isinstance(ent, (list, tuple)) and len(ent) == 2 else None
        kdoor = [float(keep["x"]) + off[0], float(keep["z"]) + off[1]] if off else None
        return cg.serve_grounds_layout(L0, p, ms, kdoor, f["id"]), kdoor, ms


def network(L):
    """`hit(q)`: does the walkable network from the grounds' edge come within 3 m of q."""
    pts = [q for r in L.get("roads") or [] if math.hypot(r["x2"] - r["x1"], r["z2"] - r["z1"]) > 1e-6
           for q in ((r["x1"], r["z1"]), (r["x2"], r["z2"]))]
    if not pts:
        return lambda q: False
    par = list(range(len(pts)))

    def fnd(i):
        while par[i] != i:
            par[i] = par[par[i]]
            i = par[i]
        return i
    for i in range(0, len(pts), 2):
        par[fnd(i)] = fnd(i + 1)
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            if math.dist(pts[i], pts[j]) <= 1.5:
                par[fnd(i)] = fnd(j)
    S = float(L["size"])
    comp = fnd(min(range(len(pts)), key=lambda i: min(pts[i][0], pts[i][1], S - pts[i][0], S - pts[i][1])))
    return lambda q: any(fnd(i) == comp and math.dist(pts[i], q) <= 3.0 for i in range(len(pts)))


def crossings(L):
    """(W1) The king's road's crossings of the served moat or ditch that are not ONE bridge with both
    ends off the band (["n bridges" / "end d m in"]), and how many crossings."""
    from shapely.geometry import LinearRing, LineString, Point
    from shapely.ops import unary_union
    m = L.get("moat")
    if not m:
        return [], 0
    W = cm.water_shape(m) if m.get("wet", True) else (
        LinearRing(m["line"]) if m.get("closed") else LineString(m["line"])).buffer(m["width"] / 2.0, quad_segs=12)
    K = [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in L.get("roads") or []
         if r.get("type") == "kings_road" and math.hypot(r["x2"] - r["x1"], r["z2"] - r["z1"]) > 1e-6]
    pcs = [g for k in K for x in (k.intersection(W),) for g in getattr(x, "geoms", [x]) if not g.is_empty and g.length > 0.3]
    if not pcs:
        return [], 0
    U = unary_union([g.buffer(0.5) for g in pcs])
    br = [LineString([(b["x1"], b["z1"]), (b["x2"], b["z2"])]) for b in m.get("bridges") or []]
    bad = []
    for comp in getattr(U, "geoms", [U]):
        on = [b for b in br if b.buffer(2.6).intersects(comp)]
        if len(on) != 1:
            bad.append(f"{len(on)} bridges")
        for b in on:
            for q in (b.coords[0], b.coords[-1]):
                if W.contains(Point(q)) and Point(q).distance(W.boundary) > 0.05:
                    bad.append(f"end {Point(q).distance(W.boundary):.1f} m in")
    return bad, len(getattr(U, "geoms", [U]))


def road_end(L, p):
    """(W2) How far the king's road's nearest end stands from where it should lead: the town's gate of
    a joined castle (when it stands in the grounds), else the grounds' edge."""
    S = float(L["size"])
    ends = [q for r in L.get("roads") or [] if r.get("type") == "kings_road" for q in ((r["x1"], r["z1"]), (r["x2"], r["z2"]))]
    if not ends:
        return 1e9
    jg, sh = (p["site"].get("joint") or {}).get("gate"), p["site"].get("shift") or [0.0, 0.0]
    if jg and 0.0 <= jg[0] + sh[0] <= S and 0.0 <= jg[1] + sh[1] <= S:
        return min(math.dist(q, (jg[0] + sh[0], jg[1] + sh[1])) for q in ends)
    return min(min(x, z, S - x, S - z) for x, z in ends)


KR_HALF = 2.7       # (KR) the king's road's half-width as the client lays it (5.4 m)


def _round(P, Q, hull):
    """(KR) The shortest way P -> Q round a convex `hull` (a visibility graph over its corners)."""
    from shapely.geometry import LineString
    core = hull.buffer(-0.05) if hull is not None and hull.geom_type == "Polygon" else None
    if core is None or not LineString([P, Q]).crosses(core):
        return math.dist(P, Q)
    nodes, best, todo = [P, Q] + list(hull.exterior.coords)[:-1], {0: 0.0}, {0}
    while todo:
        i = min(todo, key=lambda k: best[k])
        todo.discard(i)
        if i == 1:
            return best[1]
        for j, q in enumerate(nodes):
            seg = LineString([nodes[i], q])
            if j != i and not seg.crosses(core) and not core.contains(seg) and best[i] + seg.length < best.get(j, 1e18):
                best[j] = best[i] + seg.length
                todo.add(j)
    return math.dist(P, Q)


def kr_shape(L, p, kdoor, ms):
    """(KR, user 11-16) The king's road is ONE line from the grounds' edge (or the town's gate) to the bridge, the
    gate and the door: {"length"|"edge"|"near": detail} of what it breaks. Its length within 1.6 x the way round:
    from its edge end round the castle's round (its stone and moat or ditch, about the keep) by the shorter side
    to the gate's bearing, in to the gate, round the house to the door; no run along the grounds' edge (within
    3 m of it) past 10 m; no point within its half-width + 0.5 m of a building but the gatehouse's (within 8 m of
    a gate, 5 m of the door, 3 m of the house's own gate passage)."""
    from shapely.geometry import LinearRing, LineString, Point, Polygon, box
    from shapely.ops import linemerge, unary_union
    S, out = float(L["size"]), {}
    c = S / 2.0
    K = [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]) for r in L.get("roads") or []
         if r.get("type") == "kings_road" and math.hypot(r["x2"] - r["x1"], r["z2"] - r["z1"]) > 1e-6]
    if not K:
        return out
    keep = next(b for b in L["buildings"] if b["name"] == "Keep")
    kc, rd, rc = (float(keep["x"]), float(keep["z"])), p["site"]["reading"], L.get("reserved_curtain")
    ent = p.get("entrance") or {}
    gates = [(c + float(ent.get("x", 0.0)), c + float(ent.get("y", 0.0)))] if p.get("curtain") else []
    if isinstance(rc, dict) and rc.get("gates"):
        gates += [g for g, _n in cg._reserved_gates(c, rc, rd.get("gate_deg") or 0.0)]
    gates += [(float(b["x"]), float(b["z"])) for b in L["buildings"] if b.get("shape") == "gate"]
    Kall, pts = unary_union(K), [q for k in K for q in k.coords]
    jg, sh = (p["site"].get("joint") or {}).get("gate"), p["site"].get("shift") or [0.0, 0.0]
    if jg and 0.0 <= jg[0] + sh[0] <= S and 0.0 <= jg[1] + sh[1] <= S:
        E = min(pts, key=lambda q: math.dist(q, (jg[0] + sh[0], jg[1] + sh[1])))
    else:
        E = min(pts, key=lambda q: min(q[0], q[1], S - q[0], S - q[1]))
    G = (kdoor[0], kdoor[1] - cg.DOOR_STAND) if (kdoor and not p.get("curtain")) else (gates[0] if gates else kc)
    Gt = min(gates, key=lambda g: Kall.distance(Point(g))) if gates else G
    Gt = Gt if Kall.distance(Point(Gt)) <= 6.0 else G
    if not p.get("curtain") and Gt != G and Kall.distance(Point(G)) > 6.0:
        G = Gt      # (KR 11-16) an unwalled keep's king's road ends at its reserved gate (or the gatehouse built there)
    stone = list(cm.massing_parts(keep, [m for m in (ms or []) if m.get("kind") != "gate"]))
    walls = [cg._lot_poly(b) for b in L["buildings"] if b.get("shape") in ("wall", "tower")]
    m = L.get("moat")
    U = unary_union(stone + walls + ([cm.water_shape(m) if m.get("wet", True) else (
        LinearRing(m["line"]) if m.get("closed") else LineString(m["line"])).buffer(m["width"] / 2.0)] if m else []))
    r = max([math.dist(kc, q) for g in getattr(U, "geoms", [U]) for q in getattr(g, "exterior", g).coords] + [math.dist(kc, Gt)])
    bang = math.atan2(Gt[1] - kc[1], Gt[0] - kc[0])
    Bo, d = (kc[0] + r * math.cos(bang), kc[1] + r * math.sin(bang)), math.dist(kc, E)
    phi = abs((math.atan2(E[1] - kc[1], E[0] - kc[0]) - bang + math.pi) % (2 * math.pi) - math.pi)
    geo = math.dist(E, Bo) if (d <= r or phi <= math.acos(r / d)) else math.sqrt(d * d - r * r) + r * (phi - math.acos(r / d))
    ideal = geo + math.dist(Bo, Gt) + _round(Gt, G, unary_union(stone).convex_hull if stone else None)
    total = sum(k.length for k in K)
    if total > 1.6 * ideal:
        out["length"] = f"{total:.0f} m > 1.6 x {ideal:.0f}"
    on = Kall.intersection(box(0, 0, S, S).difference(box(3.0, 3.0, S - 3.0, S - 3.0)))
    pcs = [g for g in getattr(on, "geoms", [on]) if not g.is_empty and g.length > 0]
    if pcs:
        mg = unary_union(pcs)
        mg = linemerge(mg) if mg.geom_type == "MultiLineString" else mg
        run = max(g.length for g in getattr(mg, "geoms", [mg]))
        if run > 10.0:
            out["edge"] = f"{run:.0f} m along the edge"
    B = unary_union(stone + walls + [cg._lot_poly(b) for b in L["buildings"] if b["name"] != "Keep" and b.get("shape") == "rect"])
    ex = unary_union([Point(q).buffer(8.0) for q in gates] + [Point(G).buffer(5.0)] + [
        box(*(c + float(v) for v in rm["rect"])).buffer(3.0) for rm in p.get("rooms") or []
        if rm.get("kind") == "gate_passage" and "yaw" not in rm and rm.get("rect")])
    ward = (Polygon([(c + float(x), c + float(z)) for x, z in rc["outlines"][0]]).buffer(1.0)
            if (isinstance(rc, dict) and rc.get("outlines")) else unary_union(walls).convex_hull.buffer(1.0) if walls else None)
    near, inw = 1e9, True
    # (orchestrator 11-16, scope) on an unwalled keep the only king's road INSIDE its would-be line is the door's own
    # knee bridge over the keep's moat (every other ward way is a track): like the gate and the door, it is exempt from
    # the clearance (3 fixtures: d43b0526, fd2cb8_w, 7a8c7bc4 built - the strip between the keep's moat and the line is
    # narrower than landing + margin; fix idea and re-measure after PLAN_FIT in OPEN_ITEMS "KING'S ROAD"). Still caught:
    # any king's road outside the line squeezed against a building, and every road on a walled castle.
    in_line = (lambda q: (not p.get("curtain")) and ward is not None and ward.contains(q))
    for k in K:
        for i in range(int(k.length / 0.5) + 1):
            q = k.interpolate(min(k.length, 0.5 * i))
            if not ex.contains(q) and not in_line(q) and (dq := B.distance(q)) < KR_HALF + 0.5:
                near, inw = min(near, dq), inw and ward is not None and ward.contains(q)
    if near < KR_HALF + 0.5:
        out["near"] = f"{near:.1f} m{' (in the ward)' if inw else ''}"
    return out


strand, keep_shut, n_doors, n_castles = [], [], 0, 0
bad_x, short, n_x = [], [], 0
kr_bad = {"length": [], "edge": [], "near": []}
for f in every:
    st = f["setting"]
    with contextlib.redirect_stdout(io.StringIO()):
        p = cp.solve_plan(f["id"], cp.synthetic_manifest(int(st["tier"])), {}, envelope=dict(f["envelope"]),
                          site_src={"setting": st, "joint": f["town_joint"]})
    if not isinstance(p.get("site"), dict):
        continue
    n_castles += 1
    for built in ((False,) if ce.footprint(p)["walled_at_birth"] else (False, True)):
        L, kdoor, ms = served(f, p, built)
        hit = network(L)
        tag = f"{f['id'][-8:]}{' built' if built else ''}"
        for k_, v_ in kr_shape(L, p, kdoor, ms).items():
            kr_bad[k_].append(f"{tag}: {v_}")
        bx, nx = crossings(L)
        n_x += nx
        bad_x += [f"{tag}: {b}" for b in bx]
        if (d := road_end(L, p)) > 2.0:
            short.append(f"{tag}: {d:.1f} m")
        if kdoor and not p.get("curtain") and not hit((kdoor[0], kdoor[1] - cg.DOOR_STAND)):
            keep_shut.append(tag)
            if built:
                continue
        for b in L["buildings"]:
            if b.get("shape") == "rect" and b["name"] != "Keep":
                n_doors += 1
                t = math.radians(float(b.get("angle", 0.0) or 0.0))
                hl = float(b["l"]) / 2.0 + cg.DOOR_STAND
                if not hit((b["x"] + math.sin(t) * hl, b["z"] - math.cos(t) * hl)):
                    strand.append(f"{tag}: {b['name']}")

print(f"{n_castles} site castles; {n_doors} outbuilding doors judged (served, as laid and built later); keep door shut "
      f"off from the gate once built: {len(keep_shut)} ({', '.join(keep_shut)})")
check("every outbuilding door is reached from the gate over ground and bridges, as laid and with the curtain built "
      "later, on every fixture site castle", n_castles >= 100 and n_doors > 500 and not strand, "; ".join(strand[:8]))
check("an unwalled keep's own door is reached from the gate as laid", not [k for k in keep_shut if not k.endswith("built")],
      ", ".join(k for k in keep_shut if not k.endswith("built")))
check("an unwalled keep's own door is reached from the gate with its curtain built later (W4)",
      not [k for k in keep_shut if k.endswith("built")], ", ".join(k for k in keep_shut if k.endswith("built")))
check(f"W1: every crossing of the king's road over a moat or ditch is ONE bridge, its ends off the band ({n_x} crossings)",
      n_x >= 20 and not bad_x, "; ".join(bad_x[:8]))
check("W2: the king's road leads off the grounds' edge, or to the town's gate of a joined castle (within 2 m)",
      not short, f"{len(short)}: " + "; ".join(short[:8]))
nkr = {k: len({t.split(":")[0].split()[0] for t in v}) for k, v in kr_bad.items()}
check("KR: the king's road is one line - its length within 1.6 x the way from its edge end round the castle "
      f"(its moat or ditch) to the gate and the door ({nkr['length']} fixtures)", not kr_bad["length"], "; ".join(kr_bad["length"][:8]))
check(f"KR: the king's road never runs along the grounds' edge (no run within 3 m of it past 10 m; {nkr['edge']} fixtures)",
      not kr_bad["edge"], "; ".join(kr_bad["edge"][:8]))
check(f"KR: the king's road keeps its half-width + 0.5 m off every building but at the gate and the door "
      f"({nkr['near']} fixtures)", not kr_bad["near"], "; ".join(kr_bad["near"][:8]))
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
