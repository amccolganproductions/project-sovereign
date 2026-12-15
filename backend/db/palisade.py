"""A castle's timber PALISADE line (PLAN_CT2 PAL; drawn by game/src/render/timberWorks.ts buildPalisade). Pure; shapely.

The user on castle_town4 (11-19): "the wooden walls clip some of the buildings ... they zig zag rapidly", "the walls can
really sit right on the cusp of the ditches". The ward a palisade stood on (castle_grammar/curtain.curtain_outline) is
the union of the would-be curtain's massing boxes - and a diagonal curtain run is served as a STAIRCASE of axis-aligned
boxes (castle_moat.wall_runs' docstring), so its outline steps 0.4-3 m at a time (ct22: 108 vertices, alternating
bearings 90 deg apart) and the client's 1.2 m mitred inset turned every step into a spike. Here the line is
  1. what the castle holds: its ward, its keep and its roofed lots (LOT_M round each; a garden is cut to fit the line,
     fit_gardens, never held - the user on castle_town5: gardens no longer bend the line), closed over its notches
     (CLOSE_M) - a staircase reads as the straight line through its outer corners - and simplified (SIMPLIFY_M);
  2. carried out to its ditch or moat where one rings it: the palisade stands LIP_M inside the band's inner edge (the
     bank from the ditch's spoil, never down its slope - the gate tower's posts stand 1.4 m out from the line);
  3. never over a town house, a yard, a garden plot or the water (each AVOID_M clear), on the keep's side;
  4. where the town's BUILT wall meets it (served walls, townWall.ts): the castle's shared arc is the town wall's
     (drawn as the town's, smoothed as this line is, carried out to the ditch's lip on this line's own ring), and the
     palisade stops butted against that wall, its legs and towers - never doubling or crossing them.
Returns runs [{"pts": [[x, z], ...], "closed": bool}] in the caller's frame, or None.
"""
import math

CLOSE_M = 10.0      # a notch narrower than ~2x this is closed over (the staircase's steps, a tower's re-entrants)
SIMPLIFY_M = 0.6    # what is left of a step after closing (a 0.3 m sag between outer corners) is straightened
LOT_M = 2.0         # the line keeps this clear of the castle's own lots and keep
LIP_M = 1.6         # the line stands this far inside the ditch's (moat's) band
REACH_M = 12.0      # a ditch farther than this from what the castle holds is not the palisade's
AVOID_M = 1.5       # off a town house, yard, garden plot, the water
WALL_T = 1.7        # townWall.ts T_WALL (a timber town wall, walls.kind "ditch": its stakes, STAKE_T)
STAKE_T = 0.3
ARC_ZONE_M = 9.0    # palisade within this of the town wall's castle arc is that wall's (dropped, its ends butted on)
TOWER_D = {"interval": 6.0, "corner": 6.6, "end": 6.4, "junction": 6.8}   # townWall.ts D_TOWER
TOWER_TIMBER = {"interval": 2.94, "corner": 3.5, "end": 3.36, "junction": 3.78}   # townWall.ts D_TIMBER
ARC_TOWER_M = 6.0   # a would-be tower (castle_line) farther than this off the straightened arc is dropped
GARDEN_IN = 2.25    # a garden inside stands this clear of the stakes: their walk (timberWorks.ts, 1.25 m in) and a metre
GARDEN_OUT = 1.2    # outside: the stakes' half-thickness and a metre
GARDEN_KEEP = 0.4   # a garden cut to under this share of its area is dropped (its building keeps none) ...
GARDEN_MIN_M = 3.0  # ... or to under this across


def _polys(g):
    return [g] if g.geom_type == "Polygon" else [p for p in getattr(g, "geoms", ()) if p.geom_type == "Polygon"]


def _rect(b):
    from shapely.geometry import Polygon
    a = math.radians(float(b.get("angle") or 0.0))
    ux, uz = math.cos(a), math.sin(a)
    hw, hl = float(b["w"]) / 2.0, float(b["l"]) / 2.0
    return Polygon([(b["x"] + ux * sx * hw - uz * sz * hl, b["z"] + uz * sx * hw + ux * sz * hl)
                    for sx, sz in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def _keep(keep):
    """The keep as it stands (its massing's blocks; its lot is the plan's whole box), else its lot."""
    from db import castle_moat as cm
    if not keep or "w" not in keep:
        return []
    parts = cm.massing_parts(keep, keep.get("massing")) if keep.get("massing") else []
    return parts or [_rect(keep)]


def smooth(g):
    """The outline closed over its steps and straightened: one Polygon (its exterior), or None."""
    from shapely.geometry import Polygon
    c = g.buffer(CLOSE_M, quad_segs=8).buffer(-CLOSE_M, quad_segs=8)
    ps = _polys(c)
    if not ps:
        return None
    return Polygon(max(ps, key=lambda p: p.area).exterior).simplify(SIMPLIFY_M, preserve_topology=True)


def _band(moat):
    from shapely.geometry import LineString
    if not isinstance(moat, dict) or len(moat.get("line") or ()) < 2 or not moat.get("width"):
        return None
    ln = [tuple(p) for p in moat["line"]]
    return LineString(ln + ([ln[0]] if moat.get("closed") else [])).buffer(float(moat["width"]) / 2.0, quad_segs=8)


POSTERN_W = 1.2     # (PLAN_SALLY D10) the sally door: a man's width through the stakes or the wall
_ROAD_W = {"kings_road": 6.0, "arterial": 5.0, "street": 4.0, "lane": 3.0, "path": 2.0}


def postern(lines, ward, away, roads=(), bars=(), B=None, far=False, run_m=3.0, fallback=False, soft=()):
    """(PLAN_SALLY S2a, D10) The back way out: a POSTERN_W door on a straight run of `lines` (point lists) at least
    `run_m` long and 15 m or more from `away` (the main gate): the run facing most AWAY from it (curtain.py's rule: its
    out-normal at least 0.18 against the gate's way out of the ward's middle) - or, `far`, the run whose middle stands
    farthest from it (the castle's arc, a town wall: they face the country all round). Out is off `ward`. Never
    on a way (`roads`), and its way through - 2.5 m in, over the ditch `B` by a plank, 1.5 m out - clear of `bars` (lots,
    houses, towers, the water). {x, z, bearing_deg (out), w, plank (m over the ditch, 0 none)}, or None.
    (S2 review) `fallback` (the enclosure's only door): when that fails the rules relax in steps - a shorter run, 8 m
    off the gate, any run facing away, the run farthest from the gate - and at the last that run's middle stands the
    door as it is: never no door. `away` None (no gate found) is then the ward's middle. (final review) `soft`: those of
    `bars` the last resort may cross (a town's row and yard plots), with the ways; the water, houses, lots, towers and
    gates still bar it, and only when even that fails does the door stand as it is."""
    if not lines or ward is None or (away is None and not fallback):
        return None
    if away is None:
        away = (ward.centroid.x, ward.centroid.y)
    got = _postern_pass(lines, ward, away, roads, bars, B, far, run_m, 15.0, 0.18)
    rm = min(run_m, 1.8)
    for dmin, scmin, fr in ((15.0, 0.18, far), (8.0, 0.18, far), (8.0, 0.0, far), (0.0, 0.0, True)) if fallback else ():
        if got is not None:
            break
        got = _postern_pass(lines, ward, away, roads, bars, B, fr, rm, dmin, scmin)
    sid = {id(s) for s in soft}
    hard = [b for b in bars if id(b) not in sid]
    for lz, hb in ((False, hard), (True, hard), (True, ())) if fallback else ():
        if got is not None:
            break
        got = _postern_pass(lines, ward, away, (), hb, B, True, rm, 0.0, 0.0, loose=lz)
    return got


def _postern_pass(lines, ward, away, roads, bars, B, far, run_m, dmin, scmin, loose=False):
    """One placing pass of postern(): runs `run_m`+ long, `dmin` m+ off the gate, facing away by `scmin`+ (or `far`);
    `loose`: no way test, a ditch too wide left unplanked."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    rd = [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).buffer(_ROAD_W.get(r.get("type"), 3.0) / 2.0 + 1.5)
          for r in roads or () if (r.get("x1"), r.get("z1")) != (r.get("x2"), r.get("z2"))]
    bar = unary_union(rd + [b for b in bars if b is not None and not b.is_empty])
    cands = []
    c = ward.centroid      # (the gate's way out from the ward's middle: a run faces away when its out-normal opposes it)
    gx, gz = away[0] - c.x, away[1] - c.y
    gl = math.hypot(gx, gz) or 1.0
    for pts in lines:
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            L = math.hypot(bx - ax, bz - az)
            if L < run_m:
                continue
            ux, uz = (bx - ax) / L, (bz - az) / L
            mx, mz = (ax + bx) / 2.0, (az + bz) / 2.0
            nx, nz = (uz, -ux) if not ward.contains(Point(mx + uz, mz - ux)) else (-uz, ux)
            dx, dz = mx - away[0], mz - away[1]
            sc = math.hypot(dx, dz) if far else -(nx * gx + nz * gz) / gl
            if math.hypot(dx, dz) >= dmin and (far or sc >= scmin):
                cands.append((-sc, -L, ax, az, ux, uz, nx, nz, L))
    edge = min(1.5, run_m / 2.0)
    for _s, _l, ax, az, ux, uz, nx, nz, L in sorted(cands):
        for s in sorted((edge + 0.5 * i for i in range(int((L - 2 * edge) / 0.5) + 1)), key=lambda s: abs(s - L / 2.0)):
            px, pz = ax + ux * s, az + uz * s
            plank, inn, k0 = 0.0, False, 0.0
            for k in range(1, 65) if B is not None else ():
                q = Point(px + nx * k * 0.25, pz + nz * k * 0.25)
                if B.contains(q):
                    inn, k0 = True, (k0 if inn else max(0.0, k * 0.25 - 0.5))
                elif inn:
                    plank = round(k * 0.25 + 0.3, 2)
                    break
                elif k * 0.25 > 4.0:
                    break
            if inn and not plank and not loose:
                continue        # (a ditch too wide for a plank here)
            way = LineString([(px - nx * 2.5, pz - nz * 2.5), (px + nx * (plank + 1.5), pz + nz * (plank + 1.5))])
            if loose or bar.is_empty or not way.buffer(0.7, cap_style=2).intersects(bar):
                return {"x": round(px, 2), "z": round(pz, 2), "bearing_deg": round(math.degrees(math.atan2(nz, nx)), 2),
                        "w": POSTERN_W, "plank": plank, "plank_at": round(k0, 2)}
    return None


def postern_pocket(p):
    """The ground a garden leaves round a postern's way through (fit_gardens `bars`)."""
    from shapely.geometry import LineString
    a = math.radians(p["bearing_deg"])
    nx, nz = math.cos(a), math.sin(a)
    return LineString([(p["x"] - nx * 3.0, p["z"] - nz * 3.0),
                       (p["x"] + nx * (p["plank"] + 2.0), p["z"] + nz * (p["plank"] + 2.0))]).buffer(1.4, cap_style=2)


def _gate_ref(roads, ring, moat=None):
    """The main gate a lone castle's line opens to: its moat's bridge, else where the widest way crosses the line."""
    from shapely.geometry import LineString
    brs = (moat or {}).get("bridges") or [] if isinstance(moat, dict) else []
    if brs:
        b = max(brs, key=lambda b: float(b.get("w") or 0.0))
        return ((b["x1"] + b["x2"]) / 2.0, (b["z1"] + b["z2"]) / 2.0)
    best = None
    for r in roads or ():
        x = LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).intersection(ring) if (r["x1"], r["z1"]) != (r["x2"], r["z2"]) else None
        for g in getattr(x, "geoms", [x]) if x is not None and not x.is_empty else ():
            if g.geom_type == "Point" and (best is None or _ROAD_W.get(r.get("type"), 3.0) > best[0]):
                best = (_ROAD_W.get(r.get("type"), 3.0), (g.x, g.y))
    return best[1] if best else None


def fit_gardens(lots, E, runs=None, band=None, bars=()):
    """(the user on castle_town5, 11-19: "Could those particular buildings cope with either no garden or a garden that's
    cut to fit? ... moving the walls more isn't reasonable") Ground the line crosses is CUT TO FIT, never the line moved
    round it: each garden lot (a rect) the stakes' ground reaches is shrunk to the biggest rect of its own frame on its
    own side of the line - GARDEN_IN clear inside (the stakes and their walk, timberWorks.ts, and a metre), GARDEN_OUT
    outside - or, under GARDEN_KEEP of its area or GARDEN_MIN_M across, served `dropped` (kept in its place in the list:
    lots are known by index). `E`: the line's ring as a Polygon; (review S) `runs`: the line as served - its legs carried
    on outside E to the town wall are cleared as the stakes are; `band`: the ditch, never a garden's. Returns a new list
    when any changed, else `lots`. (arclip review B4) `bars`: more ground no garden keeps (the town wall's moved arc and
    its towers); `E` None: no line, only those."""
    from shapely.affinity import rotate, translate
    from shapely.geometry import LineString, box
    from shapely.ops import unary_union
    from shapely.prepared import prep
    if E is not None:
        inn, out = E.buffer(-GARDEN_IN, join_style=2), E.buffer(GARDEN_OUT, join_style=2)
    legs = [LineString(r["pts"]).difference(E.buffer(0.1)) for r in runs or [] if not r.get("closed")] if E is not None else []
    bar = unary_union([l.buffer(GARDEN_IN) for l in legs if not l.is_empty] + ([band] if band is not None else [])
                      + list(bars))
    got, hit = [], False
    for g in lots:
        if not isinstance(g, dict) or g.get("shape") != "garden" or "w" not in g:
            got.append(g)
            continue
        R = _rect(g)
        # (review S) a garden's side is where it was placed: one in the ward is the ward's though the line, standing on
        # the ditch's lip, passes inside its middle
        room = R if E is None else R.intersection(inn) if (g.get("where") == "ward" or E.contains(R.centroid)) else R.difference(out)
        if not bar.is_empty:
            room = room.difference(bar)
        if room.area >= R.area - 0.25:      # (a corner's nick under a quarter of a square metre is left be)
            got.append(g)
            continue
        hit = True
        a = float(g.get("angle") or 0.0)
        P = prep(rotate(translate(room, -g["x"], -g["z"]), -a, origin=(0, 0)).buffer(0.01, join_style=2))
        hw, hl = float(g["w"]) / 2.0, float(g["l"]) / 2.0
        best = None     # (the biggest rect left: trimmed from one side or two that meet, 0.25 m steps)
        st = lambda h: [i * 0.25 for i in range(int(h * 1.2 / 0.25) + 1)]
        for sx in (-1, 1):
            for sz in (-1, 1):
                for tx in st(hw):
                    for tz in st(hl):
                        x0, x1 = (-hw + tx, hw) if sx < 0 else (-hw, hw - tx)
                        z0, z1 = (-hl + tz, hl) if sz < 0 else (-hl, hl - tz)
                        if x1 - x0 > 0.5 and z1 - z0 > 0.5 and (best is None or (x1 - x0) * (z1 - z0) > best[0]) \
                                and P.contains(box(x0, z0, x1, z1)):
                            best = ((x1 - x0) * (z1 - z0), x0, z0, x1, z1)
        if best is None or best[0] < GARDEN_KEEP * R.area or min(best[3] - best[1], best[4] - best[2]) < GARDEN_MIN_M:
            got.append({**g, "dropped": True})
            continue
        _, x0, z0, x1, z1 = best
        c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
        mx, mz = (x0 + x1) / 2.0, (z0 + z1) / 2.0
        n = {**g, "x": round(g["x"] + mx * c - mz * s, 3), "z": round(g["z"] + mx * s + mz * c, 3),
             "w": round(x1 - x0, 2), "l": round(z1 - z0, 2), "cut": True}
        if "footprint" in g:
            n["footprint"] = [[round(x, 2), round(z, 2)] for x, z in _rect(n).exterior.coords[:-1]]
        got.append(n)
    return got if hit else lots


def line(ward, own, moat=None, avoid=(), walls=None, arc=None, ring_out=None):
    """`ward`: shapely geometry (the ward or reserved line); `own`: the keep's and lots' polygons; `moat`: a LayoutMoat
    record (line, width, closed) or None; `avoid`: polygons the line must clear; `walls`: the town wall as drawn
    ({lines, towers}) or None; `arc`: the castle's arc of that wall (a LineString, already the town wall's) or None;
    `ring_out`: a dict that is given the line's ring as a Polygon (`E`), for fit_gardens."""
    from shapely.geometry import LineString, MultiLineString, Point
    from shapely.geometry.polygon import orient
    from shapely.ops import linemerge, nearest_points, unary_union

    if ward is None or ward.is_empty:
        return None
    B = _band(moat)
    if B is not None and B.intersection(ward).area < 0.3 * B.area:
        # (review B2) a lot beyond the ditch (or on it: placed on the green, spread out) is not the line's to hold - it
        # would drag the line over the ditch; it is cleared as a town lot is
        c0 = ward.centroid
        out_ = [p for p in own if p.intersects(B) or LineString([c0, p.representative_point()]).intersects(B)]
        own = [p for p in own if not any(p is q for q in out_)]
        avoid = list(avoid) + out_
    held = unary_union([ward] + [p.buffer(LOT_M, join_style=2) for p in own])
    E = smooth(held)
    if E is None:
        return None
    best = lambda ps: max(ps, key=lambda p: (p.intersection(held).area, p.area))     # (the castle's own piece)
    lip = B.buffer(LIP_M, quad_segs=8) if B is not None else None
    lipped = B is not None and B.distance(E.exterior) <= REACH_M and B.intersection(E).area < 0.3 * B.area
    if lipped:
        # the ditch rings what the castle holds: the line stands on its inner lip (the gap closed over to it)
        F = unary_union([E, B]).buffer(REACH_M, quad_segs=8).buffer(-REACH_M, quad_segs=8)
        F = F.difference(lip).buffer(-1.0).buffer(1.0)      # (slivers round an open ditch's ends)
        if _polys(F):
            # (review B2: smoothing closes back over the ditch's concave cuts and an open ditch's end slots - the lip
            # taken off again after it)
            E = smooth(best(_polys(F))) or E
            E = best(_polys(E.difference(lip))) if _polys(E.difference(lip)) else E
    elif B is not None and B.intersection(E).area >= 0.3 * B.area:
        E = smooth(unary_union([E, lip])) or E     # (a moat round the keep alone: rung, never crossed)
    # (a ditch out of reach of what the castle holds is not its line's: left alone)
    near = E.buffer(AVOID_M + 1.0)      # (nit 3: only what stands near the line - a town's hundreds of plots)
    av = [a for a in avoid if a is not None and not a.is_empty and a.intersects(near) and not a.within(held)]
    if av:
        E = E.difference(unary_union(av).buffer(AVOID_M, join_style=2))
    if not _polys(E):
        return None
    E = best(_polys(E))
    # (review B2) the line never cuts a lot it holds: one the clearances above bit into is rung close (a town lot, the
    # ditch itself, never crossed)
    cut = [p for p in own if not E.buffer(0.05).contains(p)]
    if cut:
        E = unary_union([E] + [p.buffer(0.6, join_style=2) for p in cut])
        bar = [g for g in [B] + av if g is not None]
        E = best(_polys(E.difference(unary_union(bar)))) if bar and _polys(E.difference(unary_union(bar))) else best(_polys(E))
    E = orient(E.simplify(SIMPLIFY_M, preserve_topology=True), 1.0)
    ring = LineString(E.exterior.coords)     # (counter-clockwise: the ward on each run's left, as buildPalisade reads it)
    if ring_out is not None:
        ring_out["E"], ring_out["lip"] = E, lipped
    if not walls:
        return [{"pts": [[round(x, 2), round(z, 2)] for x, z in ring.coords[:-1]], "closed": True}]
    # the town's built wall: its face (and towers') is where the palisade stops - (review S3) a timber wall's stakes
    # and stage as townWall.ts draws them; a stone D-tower stands out to the country, its flat back T/2 short of a disc
    # round its point on the town's side
    timber = walls.get("kind") == "ditch"
    T = STAKE_T if timber else WALL_T
    # ((arclip review S) a drum - a rule-2 end or junction tower - is a full round, its battered foot 0.58 of it)
    tr = (lambda t: TOWER_TIMBER.get(t.get("kind"), 3.08) * 0.58) if timber else (
        lambda t: TOWER_D.get(t.get("kind"), 6.4) * 0.58 if t.get("drum") else TOWER_D.get(t.get("kind"), 6.0) / 2.0 - WALL_T / 2.0)
    axis = [LineString(l) for l in walls.get("lines") or [] if len(l) >= 2] + ([arc] if arc is not None else [])
    tight = [a.buffer(T / 2.0 + 0.2, cap_style=2) for a in axis]
    tight += [Point(t["x"], t["z"]).buffer(tr(t) + 0.2) for t in walls.get("towers") or []]
    tight = unary_union(tight) if tight else None
    axis = unary_union(axis) if axis else None
    tw_pts = [(Point(t["x"], t["z"]), tr(t) + 0.5) for t in walls.get("towers") or []]

    def tie(p):
        # (review S3: the walk's edge carried on from the stakes' end to the wall's own line, or its tower's point)
        tp = min(tw_pts, key=lambda q: q[0].distance(p), default=None)
        if tp is not None and tp[0].distance(p) <= tp[1]:
            return [round(tp[0].x, 2), round(tp[0].y, 2)]
        if axis is None or axis.distance(p) > T / 2.0 + 1.5:
            return None
        q = nearest_points(axis, p)[0]
        return [round(q.x, 2), round(q.y, 2)]
    wide = arc.buffer(ARC_ZONE_M) if arc is not None else tight
    if wide is None or not ring.intersects(wide):
        return [{"pts": [[round(x, 2), round(z, 2)] for x, z in ring.coords[:-1]], "closed": True}]
    cut = ring.difference(wide) if wide is not None else ring
    pieces = [g for g in getattr(linemerge(cut) if cut.geom_type == "MultiLineString" else cut, "geoms", [cut])
              if g.geom_type == "LineString" and g.length > 0.5]
    bar = unary_union([g for g in [B] + av if g is not None]) if (B is not None or av) else None
    out = []
    for g in pieces:
        pts = list(g.coords)
        # (review S1) which way round the piece runs, read on the piece itself (the ward on its left: linemerge may
        # turn a piece round), before its ends are carried on outside E
        m = g.interpolate(0.5, normalized=True)
        a, b = g.interpolate(max(0.0, g.project(m) - 0.25)), g.interpolate(min(g.length, g.project(m) + 0.25))
        L = math.hypot(b.x - a.x, b.y - a.y) or 1.0
        fwd = E.buffer(0.05).contains(Point(m.x - (b.y - a.y) / L * 0.3, m.y + (b.x - a.x) / L * 0.3))
        if tight is not None and wide is not None:
            # each end the zone cut off is carried straight on to the wall's face - its nearer face, a closed circuit's
            # inner one too (review S1) - unless that would cross the ditch or a lot
            for i in (0, -1):
                p = Point(pts[i])
                if wide.distance(p) < 0.05 and tight.distance(p) < ARC_ZONE_M + 3.0:
                    q = nearest_points(tight.boundary, p)[0]
                    if bar is None or not LineString([p, q]).intersects(bar):
                        pts.insert(0 if i == 0 else len(pts), (q.x, q.y))
                    else:
                        # (review S) where a straight leg would cross the ditch or a lot, the line's own ring (clear of
                        # both) is carried on into the zone to the wall: never an open end short of it, a walkable hole
                        d0, Lr = ring.project(p), ring.length
                        for sgn in (1, -1):
                            if g.distance(ring.interpolate((d0 + sgn * 0.5) % Lr)) < 0.05:
                                continue        # (that way is the piece itself)
                            walk = []
                            for k in range(1, int((ARC_ZONE_M + 12.0) / 0.5)):
                                w = ring.interpolate((d0 + sgn * 0.5 * k) % Lr)
                                walk.append((w.x, w.y))
                                if tight.distance(w) < 0.05:
                                    pts = walk[::-1] + pts if i == 0 else pts + walk
                                    break
                            break
        left = LineString(pts).difference(tight) if tight is not None else LineString(pts)
        for h in getattr(left, "geoms", [left]):
            if h.geom_type != "LineString" or h.length <= 1.0:
                continue
            c = list(h.coords) if fwd else list(h.coords)[::-1]
            run = {"pts": [[round(x, 2), round(z, 2)] for x, z in c], "closed": False}
            ties = [tie(Point(c[0])), tie(Point(c[-1]))]
            if any(ties):
                run["ties"] = ties
            out.append(run)
    return out or None


def _off_ditch(p, r, B):
    """`p` (a Point, off the ditch `B`) moved away from it until a disc of `r` round it stands 0.3 m clear of it
    ((arclip review S) stepped again where a bend's other side comes nearer)."""
    from shapely.geometry import Point
    from shapely.ops import nearest_points
    for _ in range(6):
        d = B.distance(p)
        if d >= r + 0.29 or d < 1e-6:
            break
        n = nearest_points(B, p)[0]
        k = (r + 0.3 - d) / d
        p = Point(p.x + (p.x - n.x) * k, p.y + (p.y - n.y) * k)
    return p


def _gate_off(q, arc, F, B, stone, brs=()):
    """(arclip review B3) The castle's gate at `q` on the lip's arc stepped in across it (to the ward, `F`) until the
    gatehouse townWall.ts stands there (its widest: a 5 m passage, a stone gate's 2.6 m piers, 7 m deep) is 0.3 m off
    the ditch `B` - its outer face at the bridge's landing; within 3.8 m of the wall, which is still cut at it.
    Gives (p, bearing): with a bridge of `brs` landing there (user 11-19 ct47: 'the bridge is not aligned') the
    gatehouse stands ON the bridge's axis, its passage along it (that bearing, served; else None), its outer face at the
    deck's inner end or stepped on in along the axis."""
    from shapely.geometry import LineString, Point, Polygon
    h, d = (2.5 + 2.6, 3.5) if stone else (2.5 + 0.4, 0.25)
    box = lambda p, ux, uz, nx, nz: Polygon([(p.x + ux * su * h + nx * sd * d, p.y + uz * su * h + nz * sd * d)
                                             for su, sd in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
    ln = lambda b: LineString([(b["x1"], b["z1"]), (b["x2"], b["z2"])])
    br = min(brs or (), key=lambda b: ln(b).distance(q), default=None)
    if br is not None and ln(br).distance(q) < 6.0 and ln(br).length > 1.0:
        (ix, iz), (ox, oz) = sorted(((br["x1"], br["z1"]), (br["x2"], br["z2"])), key=lambda e: q.distance(Point(e)))
        nx, nz = (ix - ox) / ln(br).length, (iz - oz) / ln(br).length      # (in along the bridge from its inner end)
        for i in range(39):
            p = Point(ix + nx * (d + 0.1 * i), iz + nz * (d + 0.1 * i))
            if box(p, -nz, nx, nx, nz).distance(B) >= 0.3:
                if arc.distance(p) < 3.9:       # (the wall still cut at it, townWall.ts)
                    return p, math.degrees(math.atan2(nz, nx))
                break
    segs = [(a, b) for g in getattr(arc, "geoms", [arc]) for a, b in zip(g.coords, g.coords[1:]) if a != b]
    a, b = min(segs, key=lambda s: q.distance(LineString(s)))
    L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
    ux, uz = (b[0] - a[0]) / L, (b[1] - a[1]) / L
    nx, nz = (-uz, ux) if F.contains(Point(q.x - uz, q.y + ux)) else (uz, -ux)
    p = q
    for i in range(39):
        p = Point(q.x + nx * 0.1 * i, q.y + nz * 0.1 * i)
        if box(p, ux, uz, nx, nz).distance(B) >= 0.3:
            break
    return p, None


def smooth_arc(ward, arc_pts, lip=None, keep_ends=True):
    """The town wall's castle arc (a staircase on the ward's edge) as the straightened ward's own stretch between the
    arc's ends, or None. `lip` (to_lip): that stretch of the ward carried out to its ditch instead - its ends where the
    arc's junctions fall on it, or (`keep_ends`: a curtain stands on to them) the junctions kept, the wall carried out
    from each to the lip."""
    from shapely.geometry import LineString, Point
    from shapely.ops import substring
    S = smooth(ward) if lip is None else lip
    if S is None or len(arc_pts) < 2:
        return None
    ring = LineString(S.exterior.coords)
    a, b = ring.project(Point(arc_pts[0])), ring.project(Point(arc_pts[-1]))
    mid = LineString(arc_pts).interpolate(0.5, normalized=True)
    L = ring.length
    lo, hi = min(a, b), max(a, b)
    if hi - lo < 1e-3 or L - (hi - lo) < 1e-3:
        return None     # (nit 1: both ends on one point of the ring)
    inner = substring(ring, lo, hi)
    outer = LineString(list(substring(ring, hi, L).coords) + list(substring(ring, 0, lo).coords)[1:])
    got = inner if inner.distance(mid) <= outer.distance(mid) else outer
    pts = list(got.coords)
    if Point(pts[0]).distance(Point(arc_pts[0])) > Point(pts[-1]).distance(Point(arc_pts[0])):
        pts.reverse()
    if lip is None:
        pts[0], pts[-1] = tuple(arc_pts[0]), tuple(arc_pts[-1])     # (its ends stay the junctions)
    elif keep_ends:
        pts = [tuple(arc_pts[0])] + pts + [tuple(arc_pts[-1])]
    return LineString(pts)


def _wall_bars(towers, gates):
    """A town wall's towers and gates as ground a sally door keeps clear of (townWall.ts drops a tower within a gate's
    half-width + 2 m of it; a gatehouse stands ~4 m either side of its passage)."""
    from shapely.geometry import Point
    return [Point(t["x"], t["z"]).buffer(TOWER_D.get(t.get("kind"), 6.4) * 0.58 + 2.5) for t in towers or ()] + \
        [Point(g["x"], g["z"]).buffer(6.0) for g in gates or ()]


def _town_sally(walls, layout, bars=(), soft=()):
    """(PLAN_SALLY D10) A walled town's way out at the town stage, where its castle's arc has no sally door: one of its
    wall's minor gates (`postern`, the farthest from its main gate) tagged `sally`, else a fresh POSTERN_W `sally` door
    on the clear wall run farthest from it. The walls dict (a new one when changed)."""
    from shapely.geometry import Polygon
    gates = list(walls.get("gates") or [])
    main = [g for g in gates if g.get("kind") == "gate" and not g.get("castle_gate")]
    ref = max(main, key=lambda g: _ROAD_W.get(g.get("road_type"), 3.0), default=None)
    if len(walls.get("poly") or ()) < 3:
        return walls
    d = lambda g: math.hypot(g["x"] - ref["x"], g["z"] - ref["z"]) if ref is not None else 0.0
    minor = [i for i, g in enumerate(gates) if g.get("kind") == "postern" and not g.get("castle_gate")]
    if minor:
        i = max(minor, key=lambda i: d(gates[i]))
        gates[i] = {**gates[i], "sally": True}
        return {**walls, "gates": gates}
    arcs = {json_key(a) for a in (walls.get("ward_arcs") or []) + (walls.get("castle_arc") or [])}
    lines = [l for l in walls.get("line") or walls.get("lines") or [] if len(l) >= 2 and json_key(l) not in arcs]
    sp = postern(lines, Polygon(walls["poly"]).buffer(0), (ref["x"], ref["z"]) if ref is not None else None,
                 layout.get("roads"), list(bars) + _wall_bars(walls.get("towers"), gates), None, far=True, run_m=6.0,
                 fallback=True, soft=soft)
    if sp is None:
        return walls
    return {**walls, "gates": gates + [{"x": sp["x"], "z": sp["z"], "road_type": "lane", "kind": "sally", "sally": True,
                                         "bearing_deg": sp["bearing_deg"], "plank": 0.0}]}


def json_key(line):
    return tuple((round(float(x), 2), round(float(z), 2)) for x, z in line)


def town_avoid(layout, skip=(), soft_out=None):
    """The town ground a castle's line and its doors keep off: its houses (not the castle's lots, nor `skip` ids), its
    row and yard plots, its river, streams and coast. `soft_out` (a list): the plots go into it too (postern's `soft`)."""
    from shapely.geometry import LineString, Polygon
    avoid = [_rect(b) for b in layout.get("buildings") or [] if "w" in b and not b.get("fort_lot") and id(b) not in skip
             and b.get("shape") not in ("moat", "well", "wall", "gate", "tower")]
    n0 = len(avoid)
    avoid += [Polygon(p["poly"]).buffer(0) for p in layout.get("plots") or [] if p.get("kind") in ("row", "yard")
              and len(p.get("poly") or ()) >= 3]
    if soft_out is not None:
        soft_out.extend(avoid[n0:])
    wt = layout.get("water") or {}
    rv = wt.get("river") or {}
    if len(rv.get("line") or ()) >= 2:
        avoid.append(LineString(rv["line"]).buffer(float(rv.get("width") or 8.0) / 2.0))
    avoid += [LineString(s["line"]).buffer(float(s.get("width") or 3.0) / 2.0) for s in wt.get("streams") or []
              if len(s.get("line") or ()) >= 2]
    if len((wt.get("coast") or {}).get("poly") or ()) >= 3:
        avoid.append(Polygon(wt["coast"]["poly"]).buffer(0))
    for f in layout.get("features") or []:
        ch = ((f.get("moat") or {}).get("channel_to_river") or {}) if isinstance(f, dict) and f.get("kind") == "castle" and isinstance(f.get("moat"), dict) else {}
        avoid += [LineString(lg["line"]).buffer(float(lg.get("w") or 3.0) / 2.0)
                  for lg in (ch.get(k) for k in ("feed", "overflow")) if isinstance(lg, dict) and len(lg.get("line") or ()) >= 2]
    avoid += [Polygon(r["poly"]).buffer(0) for r in layout.get("reserved") or []
              if isinstance(r, dict) and r.get("kind") == "mill" and len(r.get("poly") or ()) >= 3]
    return avoid


def for_town(layout, got=None):
    """A town's castle (an unwalled fit with no stone in its plan): (palisade runs, walls with the arc smoothed and drawn
    by the town) - the walls dict is a new one when changed, else the same. (None, walls) when there is none. `got`: a
    dict given `lots`, the castle's lots with its gardens cut to fit the line (fit_gardens), when any was."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import nearest_points, unary_union
    walls = layout.get("walls") if isinstance(layout.get("walls"), dict) else None
    cf = next((f for f in layout.get("features") or [] if isinstance(f, dict) and f.get("kind") == "castle"), None)
    # (review B1) only a rule-2 town castle as world_api._town_castle_view serves it (its keep and lots: castle_link's
    # T2 layout) - a rule-1 fitted town's castle (fit, unwalled, its arc snapped: PLAN_FIT) is served as it was
    # (T4b) a castle walled by works whose shared arc a BUILT town wall owns (`arc_to_town`, world_api): only the arc is
    # drawn here, as for the unwalled castle - the curtain's other lots stand, no palisade
    ringed = bool(cf and cf.get("walled") is True and cf.get("arc_to_town"))
    if (not cf or not cf.get("fit") or not (cf.get("walled") is False or ringed) or not isinstance(cf.get("keep"), dict)
            or not isinstance(cf.get("lots"), list)):
        return None, walls
    keep, lots = cf["keep"], cf["lots"]
    if not ringed and (any(m.get("kind") == "wall" for m in keep.get("massing") or [])
                       or any(s.get("shape") == "wall" for s in lots)):
        return None, walls
    rings = [p[0] for p in cf.get("ward") or [] if p and len(p[0]) >= 3]
    if not rings:
        return None, walls
    ward = unary_union([Polygon(r).buffer(0) for r in rings])
    own = _keep(keep)
    own += [Polygon(s["footprint"]).buffer(0) for s in lots if len(s.get("footprint") or ()) >= 3 and s.get("shape") not in ("well", "garden")]
    plots = []
    avoid = town_avoid(layout, {id(cf.get("keep"))}, plots)
    # (S2 review nit) a postern's way keeps off the wells too, the castle's and the town's (as for_grounds')
    wells = [_rect(b) for b in layout.get("buildings") or [] if b.get("shape") == "well" and "w" in b and "l" in b] + \
        [Polygon(s["footprint"]).buffer(0) for s in lots if s.get("shape") == "well" and len(s.get("footprint") or ()) >= 3]
    built =bool(walls and walls.get("built", True) and (walls.get("line") or walls.get("lines")))
    arc, wv, fitb = None, walls, []     # (fitb, arclip review B4: ground no garden keeps - the moved arc, its towers)
    if built:
        arcs = [a for a in walls.get("castle_arc") or [] if len(a) >= 2]
        lines = [l for l in walls.get("line") or walls.get("lines") or [] if l not in arcs]
        if arcs:
            # (the shared arc stands no castle curtain: the town's wall is drawn along it, straightened)
            sm0 = [smooth_arc(ward, a) for a in arcs]
            moat = cf.get("moat") if isinstance(cf.get("moat"), dict) else None
            # (the user on castle_town5, 11-19) where a ditch rings the castle the arc stands on its inner lip as the
            # palisade does - (arclip review B4) on the palisade's own ring (line()'s E: the castle's lots held, the
            # town's houses, plots and water cleared), the two one line along the ditch. Its junction towers move out
            # with it (an unwalled castle's); a curtain's ends (`ringed`) keep theirs, the arc carried out from them
            r0 = {}
            line(ward, own, moat, avoid, None, None, r0)
            F = r0.get("E") if r0.get("lip") else None
            if F is not None:
                # (that ring's straightening can cut a bend's corner off the lip: a stone wall's foot is kept off the ditch)
                ps = _polys(F.difference(_band(moat).buffer(LIP_M, quad_segs=8)))
                F = max(ps, key=lambda p: p.area).simplify(0.05, preserve_topology=True) if ps else F
            sm = [smooth_arc(ward, a, F, ringed) for a in arcs] if F is not None else sm0
            B = _band(moat) if F is not None else None
            stone = walls.get("kind") != "ditch"
            rad = lambda t: (TOWER_TIMBER.get(t.get("kind"), 3.08) * 0.58 if not stone else
                             TOWER_D.get(t.get("kind"), 6.4) * 0.58 if t.get("drum") else
                             WALL_T / 2.0 + TOWER_D.get(t.get("kind"), 6.0) * 0.55)    # (as townWall.ts stands each)
            ends = {}
            if B is not None and not ringed:
                for a, s in zip(arcs, sm):
                    if s is not None:
                        for i in (0, -1):
                            ends[tuple(a[i])] = s.coords[i]
            un = lambda ss: unary_union([s for s in ss if s is not None]) if any(s is not None for s in ss) else None
            arc0, arc = un(sm0), un(sm)
            # ((arclip review S) a curtain's radial ends stand no castle_line tower: those keep to the lip's stretch)
            arcT = un([smooth_arc(ward, a, F, False) for a in arcs]) if F is not None and ringed else arc
            arcT = arcT if arcT is not None else arc
            blk = unary_union(own + [a for a in avoid if arc is not None and a.distance(arc) < 12.0]) if B is not None else None
            # (review S2) the would-be towers stand on the straightened arc (projected; one far off it dropped), and the
            # palisade is cut at them as at every town tower; on the lip, a junction's drum stands clear of the ditch
            # (pulled in, the arc's end run on into it)
            towers, pulled, moved = [], {}, {}
            for t0 in walls.get("towers") or []:
                t = {k: v for k, v in t0.items() if k not in ("castle_line", "castle_tower")}
                p0 = Point(t["x"], t["z"])
                q = e = None
                if t0.get("castle_line") and arc is not None:
                    if nearest_points(arc0 if arc0 is not None else arc, p0)[0].distance(p0) > ARC_TOWER_M:
                        continue
                    q = nearest_points(arcT, p0)[0]
                    if B is not None and stone and not t0.get("drum") and B.distance(q) < rad(t) + 0.3:
                        # (arclip review B2) a D-tower stands ON the wall, its round front proud to the country: where
                        # the lip leaves its front no room off the ditch, none - never one pulled in behind the wall
                        continue
                elif t0.get("kind") == "junction" and ends:
                    e = next((k for k in ends if p0.distance(Point(k)) < 0.5), None)
                    if e is not None:
                        q = Point(ends[e])
                if q is not None and B is not None:
                    q2 = _off_ditch(q, rad(t), B)
                    if t0.get("kind") == "junction" and q2.distance(q) > 0.05:
                        pulled[(round(q.x, 4), round(q.y, 4))] = (q2.x, q2.y)    # (the arc's end runs on into it)
                    q = q2
                    if t0.get("castle_line") and blk.intersects(q.buffer(rad(t))):
                        continue        # (review B2: nor one standing on a castle lot, a house, the water)
                    fitb.append(q.buffer(rad(t) + 1.0))
                if q is not None:
                    t.update(x=round(q.x, 2), z=round(q.y, 2))
                    if e is not None:
                        moved[e] = [t["x"], t["z"]]
                towers.append(t)
            if pulled:
                pk = lambda c: [pulled[k]] if (k := (round(c[0], 4), round(c[1], 4))) in pulled else []
                sm = [s if s is None else LineString(pk(s.coords[0]) + list(s.coords) + pk(s.coords[-1])) for s in sm]
                arc = unary_union([s for s in sm if s is not None])
            new = [[[round(x, 2), round(z, 2)] for x, z in s.coords] for s in sm if s is not None]
            jn = lambda p: moved.get(next((k for k in moved if Point(k).distance(Point(p)) < 0.5), None))
            if moved:
                # (arclip review B1) a town leg that ran to a junction runs on to it where it moved: its last stretch
                # re-aimed, or (were that to cross the ditch or a castle lot) carried on from the old junction
                bar1 = unary_union([B] + own)

                def aim(l):
                    l = [list(p) for p in l]
                    for i, j in ((0, 1), (-1, -2)):
                        m = jn(l[i]) if len(l) >= 2 else None
                        if m is not None and not LineString([l[j], m]).intersects(bar1):
                            l[i] = m
                        elif m is not None:
                            l.insert(0 if i == 0 else len(l), m)
                    return l
                lines = [aim(l) for l in lines]
            if F is not None and arc is not None:
                fitb.append(arc.buffer(WALL_T / 2.0 + 1.0))
            # the castle's gate on the arc (the town plan's arc can run past it - ct47, ct02): the town wall's own gate
            # there, its passage the castle's way in (never a blind wall at the end of its bridge); on the lip, where
            # its gate way crosses the arc (the bridge's landing)
            gm = cf.get("street_end") or cf.get("gate_mouth")
            gates = list(walls.get("gates") or [])
            if F is not None and arc0 is not None and arc is not None:
                # (arclip review B3) a gate the plan stood on the arc where it was is not left standing off the moved wall
                gates = [g for g in gates if not (arc0.distance(Point(g["x"], g["z"])) < 4.0
                                                  and arc.distance(Point(g["x"], g["z"])) >= 4.0)]
            q = None
            gw = [tuple(p) for p in cf.get("gate_way") or ()]
            if arc is not None and gm and F is not None and len(gw) >= 2:
                # (review B3: the way run back past its mouth too - the arc can stand a little on the keep's side of it)
                dx, dz = gw[1][0] - gw[0][0], gw[1][1] - gw[0][1]
                k = 15.0 / (math.hypot(dx, dz) or 1.0)
                x = LineString([(gw[0][0] - dx * k, gw[0][1] - dz * k)] + gw).intersection(arc)
                q = min([g for g in getattr(x, "geoms", [x]) if g.geom_type == "Point"],
                        key=lambda g: g.distance(Point(gm)), default=None)
                q = q if q is not None and q.distance(Point(gm)) < 14.0 else None
            if q is None and arc is not None and gm and arc.distance(Point(gm)) < 6.0:
                q = nearest_points(arc, Point(gm))[0]
            brg = None
            if q is not None and B is not None:
                q, brg = _gate_off(q, arc, F, B, stone, (cf.get("moat") or {}).get("bridges")
                                   if isinstance(cf.get("moat"), dict) else ())
            if q is not None:
                gates.append({"x": round(q.x, 2), "z": round(q.y, 2), "road_type": "street", "kind": "gate",
                              "bearing_deg": 0.0 if brg is None else round(brg, 2), "castle_gate": True,
                              **({"bridge_axis": True} if brg is not None else {})})
            S = smooth(ward) if F is None else F
            if F is not None and ringed:
                # ((arclip review S) a curtain's ends carried out to the lip bound the ward too: the ward with the
                # ground the arc carries out, so each stretch's country side reads off it, townWall.ts)
                gp = [Polygon(list(s.coords) + list(s0.coords)[::-1]).buffer(0) for s, s0 in zip(sm, sm0)
                      if s is not None and s0 is not None]
                S = max(_polys(unary_union([smooth(ward) or ward] + gp)), key=lambda p: p.area)
            # (PLAN_SALLY S2a) the castle's back way: a sally door in the town's wall on its arc, facing away from the
            # castle's gate, clear of its towers and gates, over the ditch by a plank
            ref = (q.x, q.y) if q is not None else tuple(gm) if gm else None
            # ((S2 review) a ringed castle has no palisade after: its arc door is its only one - never none)
            if new and S is not None and (ref is not None or ringed):
                sp = postern(new, S, ref, layout.get("roads"), own + avoid + wells + _wall_bars(towers, gates),
                             _band(cf.get("moat") if isinstance(cf.get("moat"), dict) else None), far=True,
                             fallback=ringed, soft=plots)
                if sp is not None:
                    gates.append({"x": sp["x"], "z": sp["z"], "road_type": "lane", "kind": "sally", "sally": True,
                                  "castle_sally": True,
                                  "bearing_deg": sp["bearing_deg"], "plank": sp["plank"], "plank_at": sp["plank_at"]})
                    fitb.append(postern_pocket(sp))
            # (review S2) the arc's country side is read against the ward it bounds (townWall.ts `ward_arcs`), never
            # the town's poly - that holds the castle's moat and its closed notches, 3 m out from the arc
            wv = {**walls, "castle_arc": [], "towers": towers, "gates": gates,
                  **({"line": lines + new} if "line" in walls else {}), **({"lines": lines + new} if "lines" in walls else {}),
                  **({"junctions": [jn(j) or j for j in walls.get("junctions") or []]} if moved else {}),
                  **({"ward_arcs": new, "ward_poly": [[round(x, 2), round(z, 2)] for x, z in S.exterior.coords[:-1]]}
                     if new and S is not None else {})}
            drawn = {"lines": lines, "towers": towers, "kind": walls.get("kind")}
        else:
            drawn = {"lines": lines, "towers": [t for t in walls.get("towers") or [] if not t.get("castle_tower")],
                     "kind": walls.get("kind")}
    band = _band(cf.get("moat") if isinstance(cf.get("moat"), dict) else None)
    if built and not any(g.get("sally") for g in (wv or {}).get("gates") or []):
        wv = _town_sally(wv, layout, own + avoid, plots)       # (PLAN_SALLY S2a: the town stage's way out)
    if ringed:
        if fitb and got is not None:
            fitted = fit_gardens(lots, None, None, band, fitb)
            if fitted is not lots:
                got["lots"] = fitted
        return None, wv
    ring = {}
    runs = line(ward, own, cf.get("moat") if isinstance(cf.get("moat"), dict) else None, avoid,
                drawn if built else None, arc, ring)
    if runs and ring.get("E") is not None and not (built and arc is not None and any(
            g.get("castle_sally") for g in wv.get("gates") or [])):
        # (PLAN_SALLY S2a) the palisade's postern (no sally door on the castle's arc): the run facing away from the
        # castle's gate (else the town's middle), clear of the castle's lots and the town's houses, plots and water
        gm = cf.get("street_end") or cf.get("gate_mouth")
        ref = tuple(gm) if gm else (float(layout.get("size") or 0) / 2.0,) * 2
        sp = postern([r["pts"] + (r["pts"][:1] if r.get("closed") else []) for r in runs], ring["E"], ref,
                     layout.get("roads"), own + avoid + wells + (_wall_bars(drawn.get("towers") or [], wv.get("gates") or [])
                                                                 if built else []), band, fallback=True, soft=plots)
        if sp is not None:
            fitb = fitb + [postern_pocket(sp)]
            if got is not None:
                got["postern"] = sp
    # (arclip review B4) the gardens are cut to the line and the moved arc wherever either stands - a palisade wholly
    # in the arc's zone too
    if (runs or fitb) and ring.get("E") is not None and got is not None:
        fitted = fit_gardens(lots, ring["E"], runs, band, fitb)
        if fitted is not lots:
            got["lots"] = fitted
    return runs, wv


def for_grounds(layout, got=None, water=()):
    """A lone castle's (castle_grounds, its reserved curtain served while no curtain stands): runs in the grounds' frame
    (the reserved line keep-centred, through the keep lot's frame as settlementBuildings draws it), or None. With `got`,
    a dict: given `buildings`, its gardens cut to fit the line (fit_gardens), when any was, and `postern` (PLAN_SALLY
    S2a). `water`: polygons the postern's way keeps off (the river)."""
    from shapely.geometry import Polygon
    rc = layout.get("reserved_curtain") or {}
    keep = next((b for b in layout.get("buildings") or [] if b.get("name") == "Keep"), None)
    if not rc.get("outlines") or keep is None or any(b.get("shape") == "wall" for b in layout.get("buildings") or []):
        return None
    yaw = -math.radians(float(keep.get("angle") or 0.0))
    c, s = math.cos(yaw), math.sin(yaw)
    at = lambda lx, lz: (keep["x"] + lx * c + lz * s, keep["z"] - lx * s + lz * c)     # (settlementBuildings Frame.at)
    ward = Polygon([at(x, z) for x, z in rc["outlines"][0]]).buffer(0)
    own = _keep(keep) + [_rect(b) for b in layout["buildings"] if b is not keep and "w" in b
                         and b.get("shape") not in ("moat", "well", "garden")]
    ring = {}
    runs = line(ward, own, layout.get("moat"), ring_out=ring)
    pocket = ()
    if runs and ring.get("E") is not None:
        # (PLAN_SALLY S2a) the postern: on the run facing away from the gate, its way clear of the lots, the well and
        # the river (`water`, world_api's _castle_river: a castle with none needs no test); a garden pocket round it
        from shapely.geometry import LineString
        E = ring["E"]
        wells = [_rect(b) for b in layout["buildings"] if b.get("shape") == "well" and "w" in b]
        p = postern([r["pts"] + r["pts"][:1] for r in runs], E, _gate_ref(layout.get("roads"), LineString(E.exterior.coords),
                    layout.get("moat")), layout.get("roads"), own + wells + list(water), _band(layout.get("moat")),
                    fallback=True)
        if p is not None:
            pocket = (postern_pocket(p),)
            if got is not None:
                got["postern"] = p
    if runs and ring.get("E") is not None and got is not None:
        fitted = fit_gardens(layout["buildings"], ring["E"], runs, _band(layout.get("moat")), pocket)
        if fitted is not layout["buildings"]:
            got["buildings"] = fitted
    return runs
