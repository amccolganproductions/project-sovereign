"""
castle_moat.py — the moat a castle's plan rolled, served OUTSIDE its curtain.

The user, 2026-09-25, of Far Mere Keep's grounds: "there is a grey/blue
rectangle around the castle. Is that supposed to be a moat? … I think the moat
should really be outside the castle walls, right?" It was: castle_grounds
stamped four 'moat' lots round the KEEP's footprint before castles had a
curtain, and nobody moved them when the curtain came — so the water stood
inside the walls, as an opaque box, with no way over it.

Whether a castle HAS a moat is still the plan's `style.moat` (rolled per
archetype by the grammar) and nothing else. WHERE it lies is decided here, at
SERVE time, from the curtain the castle actually has, so every world gets it
without a reroll and no cache is ever rewritten:

  template   the grounds template's own ring (castle_grounds: the four corner
             drums, the five curtain runs, the gatehouse) — a RECTANGLE round
             the whole of it, walls, drums and the gatehouse's turrets inside
             the water's inner edge with a berm to spare;
  curtain    a walled plan's own curtain (its massing, as db/keep_dims serves
             it) — the water FOLLOWS the curtain's outline: the outline's
             outward offset, round every drum and along every chamfer;
  keep       no curtain at all — the old inner moat, round the keep (inside its
             reserved curtain line, RESERVE_CLEAR_M to spare);
  reserve    no curtain, and the keep's own moat will not fit inside that line:
             round the line's outer side, where the curtain built later stands
             already behind its water;
  ditch      dry ground (the site's moat_ok False), or (PLAN_T AT4) a ring whose
             natural ground falls more than MOAT_LINE_FALL_M: a rock-cut ditch on
             the same ring, open where the ground falls away (wet False). A river
             moat (by a river: user 11-16) is fed from the river and never falls
             dry for its ring's fall: its water is the river's own level.

The cached 'moat' lots (every world forged before this) are IGNORED: they are
kept out of the doors (generate_on_demand.NON_ENTERABLE_SHAPES), the client
builds nothing from them, and nothing here reads them.

THE SERVED SHAPE (layout["moat"]) is a STROKE: a closed centreline and a
width — the water is every point nearer the line than width/2 — less the
`cuts` (rounded rects of dry land kept round an outbuilding a cached layout
stood on the bank). It is what the client carves the ground with and floats
the water on (render/castleMoat.ts), and what the roads here are tested
against, so the two can never disagree:

    {"source": "template" | "curtain" | "keep",
     "line": [[x, z], ...],            closed (last joins first), layout frame
     "width": w,                        water band, bank lip to bank lip
     "cuts": [{"x","z","ux","uz","vx","vz","hw","hl","r"}],
     "bridges": [{"x1","z1","x2","z2","w"}]}

THE CROSSINGS. The king's road — the gatehouse approach — crosses the water
on a BRIDGE (a timber deck on stone piers, abutments on either bank, drawn in
the castle's own stone: settlementBuildings). Where the cached road stopped
short of the water (a walled plan's approach ended at the old moat's outer
edge), it is carried on over the bridge to the door. EVERY OTHER road or
track that would cross the water is STOPPED AT THE BANK: the part over the
water (and a bank's width either side) is cut out, and a stub under two
metres is dropped. No track runs into the water.
"""
import math

# --- the template ring (castle_grounds) --------------------------------------
TEMPLATE_BERM = 1.5     # a drum's battered foot -> the water's inner lip
TEMPLATE_WIDTH = 7.0    # the water, lip to lip
TEMPLATE_MIN = 4.0
EDGE_CLEAR = 3.0        # the outer lip stays this far inside the grounds square

# --- a walled plan's own curtain, or the keep alone ---------------------------
# The grass between a curtain's battered foot and the water's inner lip. It
# was 0.8 m — the water lapped the batter and the stone seemed to stand IN
# it (player, 2026-10-18: "the moat and courtyard divide looks very
# unnatural"); a real moat leaves a berm a man can walk.
WALLED_BERM = 1.8
# The inner lip is the curtain's outline CLOSED over this radius (a buffer
# out, then in) before the berm: the water no longer snakes in round every
# drum and out again along every run between two of them — a ditch is dug
# along the line of the walls, its bank swinging smoothly from one drum's
# foot to the next, the berm a little wider in the bays.
WALLED_SMOOTH = 14.0
WALLED_WIDTH = 6.0
WALLED_MIN = 3.2
CHANNEL = 1.5           # water kept along the inner lip that no cut removes

# --- how the client draws the curtain (settlementBuildings) -------------------
# drumTower / polyTower: the battered foot and the parapet ring are d * 1.16.
TOWER_FOOT = 1.16
# curtainWall and keepMassing's runs: the battered foot is T + 1.3 wide.
WALL_BATTER = 1.3
# keepMassing draws a run 0.1 m into each of its ends (len + 0.2).
RUN_EXTEND = 0.1
# a keep block's plinth stands this far out of its face (a margin over it)
BLOCK_PLINTH = 0.3
# the template gatehouse: a plinth W + 0.6 x L + 0.6, and two turrets d 3.8
# at (+-(W/2 - 0.2), out * (L/2 - 0.6)) (settlementBuildings gatehouse)
GATE_PLINTH = 0.3
GATE_TURRET_D = 3.8

# --- what the water keeps clear of --------------------------------------------
ROAD_CLEAR = 1.4        # a track's edge (half its 1.3 m ribbon) and a margin
LOT_CLEAR = 0.9         # an outbuilding keeps this much dry bank round it
STUB_MIN = 2.0          # a road piece shorter than this after the cut goes
BANK_CUT = 0.6          # a road stopped at the bank ends this far short of the lip

# --- the bridge ---------------------------------------------------------------
BRIDGE_W = 4.6          # the deck, rail to rail (the king's road ribbon is 5.4)
BRIDGE_ABUT = 1.8       # each abutment reaches this far onto its bank
DOOR_GAP = 1.0          # castle_grounds.ROAD_GAP: a road stops this short of stone
KNEE_CLEAR = 1.5        # the approach turns onto the bridge this far off the far lip
ENCLOSE_REACH = 8.0     # a castle's separate pieces are closed over this much ground

TEMPLATE_NAMES = {"wall": "Curtain Wall", "tower": "Tower", "gate": "Gatehouse"}


# ---------------------------------------------------------------------------
# small geometry
# ---------------------------------------------------------------------------

def _lot_rect(b, grow=0.0):
    """A lot's footprint as a shapely polygon (its angle turned as the client
    turns it: Frame(x, z, -angle) — layout x = x + lx cos t - lz sin t,
    z = z + lx sin t + lz cos t)."""
    from shapely.geometry import Polygon

    t = math.radians(float(b.get("angle", 0.0) or 0.0))
    c, s = math.cos(t), math.sin(t)
    hw, hl = float(b["w"]) / 2.0 + grow, float(b["l"]) / 2.0 + grow
    x, z = float(b["x"]), float(b["z"])
    return Polygon([(x + lx * c - lz * s, z + lx * s + lz * c)
                    for lx, lz in ((-hw, -hl), (hw, -hl), (hw, hl), (-hw, hl))])


def _cut_of(b, clear):
    """A lot as a served cut: the client's GroundRect (centre, unit axes, half
    extents) and the rounding radius of its dry bank."""
    t = math.radians(float(b.get("angle", 0.0) or 0.0))
    return {"x": round(float(b["x"]), 3), "z": round(float(b["z"]), 3),
            "ux": round(math.cos(t), 6), "uz": round(math.sin(t), 6),
            "vx": round(-math.sin(t), 6), "vz": round(math.cos(t), 6),
            "hw": round(float(b["w"]) / 2.0, 3), "hl": round(float(b["l"]) / 2.0, 3),
            "r": round(clear, 3)}


def _cut_shape(cut):
    from shapely.geometry import Polygon

    pts = [(cut["x"] + cut["ux"] * a * cut["hw"] + cut["vx"] * b * cut["hl"],
            cut["z"] + cut["uz"] * a * cut["hw"] + cut["vz"] * b * cut["hl"])
           for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return Polygon(pts).buffer(cut["r"], quad_segs=8)


def water_shape(moat):
    """The served moat's water as a shapely geometry: the stroke of its line,
    less its cuts, but never the first `channel` metres of water along the
    inner lip — exactly what the client floats water on (castleMoat.ts
    moatSdf > 0: min(band, max(outside the cuts, in the channel)))."""
    from shapely.geometry import LinearRing, Polygon
    from shapely.ops import unary_union

    from shapely.geometry import LineString

    ring = LinearRing(moat["line"]) if moat.get("closed", True) else LineString(moat["line"])
    half = float(moat["width"]) / 2.0
    band = ring.buffer(half, quad_segs=12)
    cuts = [_cut_shape(c) for c in moat.get("cuts") or []]
    if cuts:
        cut = unary_union(cuts)
        ch = float(moat.get("channel") or 0.0)
        if ch > 0.0:
            inner = Polygon(moat["line"]).buffer(-half, quad_segs=12)
            if not inner.is_empty:
                cut = cut.difference(inner.buffer(ch, quad_segs=12))
        band = band.difference(cut)
    return band


# ---------------------------------------------------------------------------
# the curtain, as drawn
# ---------------------------------------------------------------------------

def template_curtain(buildings):
    """The template ring's lots (castle_grounds), or None when the layout has
    none: {"walls": [...], "towers": [...], "gate": lot or None}."""
    walls = [b for b in buildings if b.get("shape") == "wall" and b.get("name") == TEMPLATE_NAMES["wall"]]
    towers = [b for b in buildings if b.get("shape") == "tower" and b.get("name") == TEMPLATE_NAMES["tower"]]
    gates = [b for b in buildings if b.get("shape") == "gate"]
    if not walls or len(towers) < 3:
        return None
    return {"walls": walls, "towers": towers, "gate": gates[0] if gates else None}


def _template_parts(tc, size):
    """The template ring's footprint as drawn, in shapely: each run with its
    battered foot, each drum at its foot's radius, the gatehouse with its
    plinth and its two outer turrets."""
    from shapely.geometry import Point

    parts = []
    for b in tc["walls"]:
        # the run lies along the lot's longer side (curtainWall: alongX =
        # w >= l); its battered foot is T + WALL_BATTER across
        w, l = float(b["w"]), float(b["l"])
        if w >= l:
            parts.append(_lot_rect({**b, "l": l + WALL_BATTER}))
        else:
            parts.append(_lot_rect({**b, "w": w + WALL_BATTER}))
    for b in tc["towers"]:
        r = (float(b["w"]) + float(b["l"])) / 4.0 * TOWER_FOOT
        parts.append(Point(float(b["x"]), float(b["z"])).buffer(r, quad_segs=16))
    g = tc["gate"]
    if g is not None:
        parts.append(_lot_rect(g, GATE_PLINTH))
        W, L = float(g["w"]), float(g["l"])
        t = math.radians(float(g.get("angle", 0.0) or 0.0))
        c, s = math.cos(t), math.sin(t)
        cx = cz = size / 2.0
        # settlementBuildings' `out`: the gate frame's +z toward the grounds'
        # edge (its sign of (slot - centre) . ez), -1 when it cannot tell
        ezx, ezz = -s, c
        dot = (float(g["x"]) - cx) * ezx + (float(g["z"]) - cz) * ezz
        out = (1 if dot > 0 else -1) if abs(dot) > 1e-9 else -1
        for sx in (-1, 1):
            lx, lz = sx * (W / 2.0 - 0.2), out * (L / 2.0 - 0.6)
            parts.append(Point(float(g["x"]) + lx * c - lz * s, float(g["z"]) + lx * s + lz * c)
                         .buffer(GATE_TURRET_D / 2.0 * TOWER_FOOT, quad_segs=12))
    return parts


def wall_runs(blocks):
    """settlementBuildings.wallRuns, verbatim: a walled plan's curtain comes
    as axis-aligned boxes only, a diagonal run as a staircase of equal
    bounding boxes whose centres lie on its line. [(a, b, T, h)] in the
    massing's own frame."""
    out = []
    i = 0

    def sz(m):
        return (m["x2"] - m["x1"], m["y2"] - m["y1"])

    def ctr(m):
        return ((m["x1"] + m["x2"]) / 2.0, (m["y1"] + m["y2"]) / 2.0)

    def norm2(x, z):
        l = math.hypot(x, z) or 1.0
        return (x / l, z / l)
    while i < len(blocks):
        run = [blocks[i]]
        while i + len(run) < len(blocks):
            prev, nxt = run[-1], blocks[i + len(run)]
            (pw, pl), (nw, nl) = sz(prev), sz(nxt)
            (px, pz), (nx, nz) = ctr(prev), ctr(nxt)
            step = math.hypot(nx - px, nz - pz)
            same = abs(pw - nw) < 0.08 and abs(pl - nl) < 0.08
            if not same or step < 0.3 or step > max(pw, pl):
                break
            if len(run) >= 2:
                (ax, az), (bx, bz) = ctr(run[0]), ctr(run[1])
                d0, d1 = norm2(bx - ax, bz - az), norm2(nx - px, nz - pz)
                if d0[0] * d1[0] + d0[1] * d1[1] < 0.995:
                    break
            run.append(nxt)
        w0, l0 = sz(run[0])
        if len(run) == 1:
            cx, cz = ctr(run[0])
            along_x = w0 >= l0
            ln, T = max(w0, l0), min(w0, l0)
            a = (cx - ln / 2.0, cz) if along_x else (cx, cz - ln / 2.0)
            b = (cx + ln / 2.0, cz) if along_x else (cx, cz + ln / 2.0)
            out.append((a, b, T, run[0].get("h", 0.0)))
        else:
            c0, cn = ctr(run[0]), ctr(run[-1])
            span = math.hypot(cn[0] - c0[0], cn[1] - c0[1])
            piece = span / (len(run) - 1)
            ux, uz = (cn[0] - c0[0]) / span, (cn[1] - c0[1]) / span
            if abs(uz) > 0.25:
                T = (w0 - piece * abs(ux)) / abs(uz)
            else:
                T = (l0 - piece * abs(uz)) / abs(ux)
            if not (0.8 < T < 4):
                T = 2.0
            out.append(((c0[0] - ux * piece / 2.0, c0[1] - uz * piece / 2.0),
                        (cn[0] + ux * piece / 2.0, cn[1] + uz * piece / 2.0), T, run[0].get("h", 0.0)))
        i += len(run)
    return out


def end_chunk(a, b, T, at_b):
    """A run's last stretch at one end: its body over the final min(T, len)
    metres, end face included — what "this end meets something" is tested
    with (curtain_gap_sweep): an end that carries on through a neighbouring
    run (a sharp corner of a curtain read back from its staircase of boxes
    crosses its neighbour) meets it though its tip stands clear."""
    from shapely.geometry import LineString

    (ax, az), (bx, bz) = a, b
    ln = math.hypot(bx - ax, bz - az)
    if ln < 1e-6:
        return None
    ux, uz = (bx - ax) / ln, (bz - az) / ln
    k = min(T, ln)
    if at_b:
        seg = [(bx - ux * k, bz - uz * k), (bx, bz)]
    else:
        seg = [(ax, az), (ax + ux * k, az + uz * k)]
    return LineString(seg).buffer(T / 2.0, cap_style="flat")


def _coords(g):
    """Every vertex of a (multi)line intersection."""
    if hasattr(g, "geoms"):
        out = []
        for q in g.geoms:
            out += list(q.coords)
        return out
    return list(g.coords)


def _block_shape(b, foot=True):
    """A served massing block's footprint (plan frame) as drawn: a polygon
    tower at its circumradius (x TOWER_FOOT: the battered foot and the
    parapet ring), a drum likewise, a turned or plain box with its plinth.
    None for a curtain `wall` block (see wall_runs)."""
    from shapely.geometry import Point, Polygon, box

    if b.get("kind") == "wall":
        return None
    k = TOWER_FOOT if foot else 1.0
    try:
        if b.get("sides") and b.get("centre") and b.get("radius"):
            n = int(b["sides"])
            cx, cy = float(b["centre"][0]), float(b["centre"][1])
            R = float(b["radius"]) * k
            rot = math.radians(float(b.get("rot", 0.0)))
            return Polygon([(cx + R * math.cos(rot + 2 * math.pi * j / n),
                             cy + R * math.sin(rot + 2 * math.pi * j / n)) for j in range(n)])
        if b.get("shape") == "cyl":
            cx, cy = (float(b["x1"]) + float(b["x2"])) / 2.0, (float(b["y1"]) + float(b["y2"])) / 2.0
            r = (float(b["x2"]) - float(b["x1"]) + float(b["y2"]) - float(b["y1"])) / 4.0 * k
            return Point(cx, cy).buffer(r, quad_segs=16)
        if b.get("yaw") is not None and b.get("centre") and b.get("length"):
            cx, cy = float(b["centre"][0]), float(b["centre"][1])
            t = math.radians(float(b["yaw"]))
            ux, uy = math.cos(t), math.sin(t)
            hl = float(b["length"]) / 2.0 + (BLOCK_PLINTH if foot else 0.0)
            hd = float(b["depth"]) / 2.0 + (BLOCK_PLINTH if foot else 0.0)
            return Polygon([(cx + ux * hl * a - uy * hd * c, cy + uy * hl * a + ux * hd * c)
                            for a, c in ((-1, -1), (1, -1), (1, 1), (-1, 1))])
        g = BLOCK_PLINTH if foot else 0.0
        return box(float(b["x1"]) - g, float(b["y1"]) - g, float(b["x2"]) + g, float(b["y2"]) + g)
    except (KeyError, TypeError, ValueError, IndexError):
        return None


def _run_shape(a, b, T, foot=True):
    from shapely.geometry import LineString

    dx, dz = b[0] - a[0], b[1] - a[1]
    ln = math.hypot(dx, dz)
    if ln < 1e-6:
        return None
    ux, uz = dx / ln, dz / ln
    a2 = (a[0] - ux * RUN_EXTEND, a[1] - uz * RUN_EXTEND)
    b2 = (b[0] + ux * RUN_EXTEND, b[1] + uz * RUN_EXTEND)
    half = (T + (WALL_BATTER if foot else 0.0)) / 2.0
    return LineString([a2, b2]).buffer(half, cap_style="flat")


def _to_layout(geom, lot):
    """Plan frame -> layout frame for a lot at (x, z) turned `angle` degrees
    (the client's Frame(x, z, -angle))."""
    from shapely import affinity

    g = affinity.rotate(geom, float(lot.get("angle", 0.0) or 0.0), origin=(0, 0))
    return affinity.translate(g, float(lot["x"]), float(lot["z"]))


def massing_parts(keep_lot, massing, curtain_only=False):
    """Every served massing block's drawn footprint in the LAYOUT frame, the
    curtain's runs included (as wallRuns reads them)."""
    parts = []
    walls = [m for m in massing or [] if m.get("kind") == "wall"]
    for m in massing or []:
        if curtain_only and m.get("kind") not in ("tower", "gate"):
            continue
        s = _block_shape(m)
        if s is not None and not s.is_empty:
            parts.append(_to_layout(s, keep_lot))
    for a, b, T, _h in wall_runs(walls):
        s = _run_shape(a, b, T)
        if s is not None:
            parts.append(_to_layout(s, keep_lot))
    return parts


def _enclosure(parts):
    """The ground a curtain closes, walls included: the union of its drawn
    parts, closed over hairline gaps, every piece with its holes filled. A
    castle in more than one piece (a ward or a barbican standing apart) is
    closed again over the ground between them, up to ENCLOSE_REACH, and
    failing that is taken whole by its convex hull: the water goes round
    every stone of it, never through one."""
    from shapely.geometry import MultiPolygon, Polygon
    from shapely.ops import unary_union

    if not parts:
        return None

    def pieces(g):
        ps = list(g.geoms) if isinstance(g, MultiPolygon) else [g]
        return [Polygon(q.exterior) for q in ps if isinstance(q, Polygon) and not q.is_empty and q.area > 0.5]
    u = unary_union(parts)
    ps = pieces(u.buffer(0.6, quad_segs=4).buffer(-0.6, quad_segs=4))
    if not ps:
        return None
    if len(ps) > 1:
        closed = pieces(unary_union(ps).buffer(ENCLOSE_REACH, quad_segs=8).buffer(-ENCLOSE_REACH, quad_segs=8))
        if len(closed) == 1:
            return unary_union([closed[0]] + ps).buffer(0)
        return unary_union(ps).convex_hull
    return ps[0]


# ---------------------------------------------------------------------------
# the moat
# ---------------------------------------------------------------------------

def _roads_other(roads):
    return [r for r in roads or [] if r.get("type") != "kings_road"]


def _seg(r):
    from shapely.geometry import LineString

    return LineString([(float(r["x1"]), float(r["z1"])), (float(r["x2"]), float(r["z2"]))])


def moat_ring(layout, plan, keep_massing=None):
    """(source, enclosure polygon, berm, max width, min width) for a castle
    whose plan rolled a moat, else None. `keep_massing` is the Keep lot's
    SERVED massing (db/keep_dims), else the lot's own.

    A castle on its ground (P4c: `plan["site"]`, castle_site's reading) has a wet moat only
    where the reading allows one (`moat_ok`: flat ground, a river, a low shore - U2, A8), for
    every source (whether it HAS one is still the plan's roll). A spur's ditch across its neck
    is build_moat's (`_ditch`)."""
    if not (plan and (plan.get("style") or {}).get("moat")):
        return None
    rd = site_reading(plan)
    if rd is not None and (not rd.get("moat_ok") or _ring_falls(layout, plan)):
        return None
    blds = layout.get("buildings") or []
    size = float(layout.get("size") or 100.0)
    tc = template_curtain(blds)
    built = _built_ring(layout, plan)
    if tc is not None and built is None:
        from shapely.geometry import box

        u = _enclosure(_template_parts(tc, size))
        if u is None:
            return None
        x0, z0, x1, z1 = u.bounds
        return ("template", box(x0, z0, x1, z1), TEMPLATE_BERM, TEMPLATE_WIDTH, TEMPLATE_MIN)
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    if keep is None:
        return None
    massing = keep_massing if keep_massing is not None else keep.get("massing")
    if plan.get("curtain") and any(m.get("kind") == "wall" for m in massing or []):
        enc = _enclosure(massing_parts(keep, massing))
        if enc is not None:
            return ("curtain", enc, WALLED_BERM, WALLED_WIDTH, WALLED_MIN)
    # no curtain at all: the keep's own moat
    parts = massing_parts(keep, massing) if massing else [_lot_rect(keep, BLOCK_PLINTH)]
    enc = _enclosure(parts)
    if enc is None:
        return None
    res = built or _reserved(layout)
    if res is None:
        return ("keep", enc, WALLED_BERM, WALLED_WIDTH, WALLED_MIN)
    from shapely.geometry import Polygon

    outer, allowed = res
    # (A2) wholly inside the reserved line with RESERVE_CLEAR_M to spare, or else wholly OUTSIDE
    # it, where a curtain built on the line later will find its moat already dug ("reserve")
    inside = None if allowed.is_empty else _fit_search(lambda b, w: ("keep", enc, b, w, WALLED_MIN) if (
        len(ln := _line_of(_inner_lip(enc, b).buffer(w / 2.0, quad_segs=12))) >= 3
        and allowed.contains(Polygon(ln).buffer(w / 2.0, quad_segs=12))) else None)
    if inside is not None:
        return inside
    if rd is None:      # (S2) an old world's grounds: its lots and tracks stand where the template put them,
        return None     # on the ground outside the line - no water is dug round them (A2: the moat left out)
    berm = _outside_berm(layout, outer)
    return None if berm is None else ("reserve", outer, berm, WALLED_WIDTH, WALLED_MIN)


MOAT_DEPTH = 1.5        # a wet moat's water stands this far below the lowest natural ground along its ring (PLAN_T AT4)
MOAT_LINE_FALL_M = 4.0  # (AT4) a wet moat only where the natural ground along its ring falls no more than this;
#   user 2026-11-16 chose 4 m over AT4's 2 m (2 m left 2 of 33 fixture moats wet; 4 m keeps 24): on the high side
#   the moat is simply cut deeper, up to ~5.5 m to the water, like a deep rock-cut moat
RING_BANK = 1.0         # the bank read beyond each lip (the client's grass rounds over MOAT.lip 0.9 m out)
DITCH_DEPTH = 3.0       # a rock-cut ditch's floor
DITCH_ARC = 55.0        # the ditch runs this far either side of the neck's bearing
DROP_TOL_DEG = 360.0 / 16   # castle_site.N_RAYS ray spacing: ring bearings facing a drop stay open
DITCH_MIN_RUN = 3.0     # (W3) an open ditch run is at least this many of its widths long, or not dug
FOOT_BERM_M = 1.0       # (CT-G) a rule-2 walled seat's ditch keeps this much more berm off its curtain's foot
SCARP_CLEAR_M = 10.0    # (ab3-fix, user 11-17: "The scarp is a natural ditch!") a rule-2 seat's ditch is open this near rock
RESERVE_CLEAR_M = 3.0   # an unwalled keep's moat/ditch stays this far inside its reserved curtain
BERM_MIN = 1.0          # berm round an unwalled keep never shrinks below this
DITCH_OUT_M = 5.0       # (PLAN_CT2 PAL) a rule-2 seat's dry ditch round its reserved line stands this much further out


def _inner_lip(enc, berm):
    inner = enc.buffer(berm + WALLED_SMOOTH, quad_segs=12).buffer(-WALLED_SMOOTH, quad_segs=12)
    return inner if (inner.geom_type == "Polygon" and inner.contains(enc)) else enc.buffer(berm, quad_segs=12)


def _reserved(layout):
    """An unwalled keep's reserved curtain (layout["reserved_curtain"], keep-centred), in layout
    coords: (its OUTER side - the ground a curtain built on it would close, walls included -, the
    ground inside it RESERVE_CLEAR_M off its inner side), else None."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    rc = layout.get("reserved_curtain") if isinstance(layout, dict) else None
    if not isinstance(rc, dict) or not rc.get("outlines"):
        return None
    c = float(layout.get("size") or 100.0) / 2.0
    sh = lambda pts: [(c + float(x), c + float(z)) for x, z in pts]
    outs = [p for r in (rc.get("outlines") or ()) if len(r) >= 3 and not (p := Polygon(sh(r)).buffer(0)).is_empty]
    if not outs:
        return None
    bands = [p for q in (rc.get("band") or ()) if len(q.get("outer") or ()) >= 3
             and not (p := Polygon(sh(q["outer"]), [sh(h) for h in (q.get("holes") or ()) if len(h) >= 3]).buffer(0)).is_empty]
    inner = unary_union(outs).buffer(0)
    outer = _enclosure([inner] + bands)
    inner = (inner.difference(unary_union(bands).buffer(0)) if bands
             else inner.buffer(-float(rc.get("wall_thickness") or 2.0), quad_segs=12))
    if outer is None:
        return None
    return outer, (Polygon() if inner.is_empty else inner.buffer(-RESERVE_CLEAR_M, quad_segs=12))


def _built_ring(layout, plan):
    """(S6) An unwalled keep's curtain BUILT later as a work, on its ground (castle_grounds laid the
    ring's lots on the reserved line; `curtain_level` stamped, no reserved_curtain served): the ring
    as drawn in place of the reserved line - (its outer side, the ground inside it BERM_MIN
    off its stone) as _reserved - so the moat keeps its place round it, never the template's box.
    None for anything else (an old world's template ring and its fallback are unchanged)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    if not (isinstance(layout, dict) and layout.get("curtain_level") and not layout.get("reserved_curtain_fallback")
            and site_reading(plan) is not None and not plan.get("curtain")):
        return None
    tc = template_curtain(layout.get("buildings") or [])
    if tc is None:
        return None
    parts = _template_parts(tc, float(layout.get("size") or 100.0))
    outer = _enclosure(parts)
    if outer is None:
        return None
    # (the wall stands now: the moat inside keeps a berm off its stone, no longer a line's clearance)
    inner = outer.difference(unary_union(parts).buffer(RESERVE_CLEAR_M - 1.0, quad_segs=12))
    inner = max(getattr(inner, "geoms", [inner]), key=lambda q: q.area) if not inner.is_empty else Polygon()
    return outer, (inner if inner.geom_type == "Polygon" else Polygon())


def _outside_width(layout, outer, berm):
    """build_moat's width rule: up to WALLED_WIDTH, the outer lip EDGE_CLEAR inside the square."""
    from shapely.geometry import box

    size = float(layout.get("size") or 100.0)
    room = _inner_lip(outer, berm).exterior.distance(box(0.0, 0.0, size, size).exterior) - EDGE_CLEAR
    return max(WALLED_MIN, min(WALLED_WIDTH, room))


def _outside_berm(layout, outer, wide=False):
    """The berm (WALLED_BERM, else down to BERM_MIN) at which a moat at least WALLED_MIN wide round
    the reserved line's outer side keeps EDGE_CLEAR inside the grounds square, else None. `wide` (a rule-2 seat's
    ditch) tries DITCH_OUT_M more first."""
    from shapely.geometry import box

    size = float(layout.get("size") or 100.0)
    sq = box(EDGE_CLEAR, EDGE_CLEAR, size - EDGE_CLEAR, size - EDGE_CLEAR)
    for berm in ((WALLED_BERM + DITCH_OUT_M,) if wide else ()) + (WALLED_BERM, BERM_MIN):
        if sq.contains(_inner_lip(outer, berm).buffer(WALLED_MIN, quad_segs=12)):
            return berm
    return None


def _fit_search(ok_fn):
    """(A2) First narrow width toward WALLED_MIN, then shrink berm toward BERM_MIN; else None."""
    if (got := ok_fn(WALLED_BERM, WALLED_WIDTH)) is not None:
        return got
    for fixed_b, lo, hi in ((True, WALLED_MIN, WALLED_WIDTH), (False, BERM_MIN, WALLED_BERM)):
        probe = (lambda x: ok_fn(WALLED_BERM, x)) if fixed_b else (lambda x: ok_fn(x, WALLED_MIN))
        if probe(lo) is None:
            continue
        a, b = lo, hi
        for _ in range(12):
            m = (a + b) / 2.0
            a, b = (m, b) if probe(m) is not None else (a, m)
        v = max(lo, math.floor(a * 1000.0) / 1000.0)
        return probe(v) or probe(lo)
    return None


def site_reading(plan):
    """castle_site's reading of a castle on its ground (P4c), else None (an old world's)."""
    st = (plan or {}).get("site") if isinstance(plan, dict) else None
    return st.get("reading") if isinstance(st, dict) and isinstance(st.get("reading"), dict) else None


RIVER_FREEBOARD_M = 0.5    # a river moat's water stands at least this under its lowest bank (as town_plan
#   keeps a river's own banks lvl + 0.5 over it); a river higher than that would flood the ring out


def river_level(plan):
    """(user 11-16) A RIVER MOAT's feed: the river's water level (metres) where its channel meets it
    (castle_site's reading river.level_m), for a castle read as standing by a river within reach;
    else None (no river, an old reading without the level, or a river beside a drop)."""
    rd = site_reading(plan)
    rv = (rd or {}).get("river") if (rd or {}).get("kind") == "river" else None
    return float(rv["level_m"]) if isinstance(rv, dict) and rv.get("level_m") is not None else None


def _grade(layout, depth, plan=None):
    """A wet moat's water level: (AT4) MOAT_DEPTH below the lowest natural ground along its ring and
    its banks (layout["terrace"]["moat_ring"]), else (no record: a layout from before it) the old
    terrace level less the depth. A river moat (user 11-16: "its water sits at the river's own level,
    dug down to meet it") stands at the river's level, unless that is not RIVER_FREEBOARD_M under its
    lowest bank (it would flood out): then the AT4 level, and its channel steps down to it."""
    ter = layout.get("terrace") or {}
    mr = ter.get("moat_ring")
    if isinstance(mr, dict):
        low, rl = min(float(mr["min_m"]), float(mr["bank_m"])), river_level(plan)
        return round(rl if (rl is not None and rl <= low - RIVER_FREEBOARD_M) else low - depth, 2)
    return None if ter.get("z_m") is None else round(float(ter["z_m"]) - depth, 2)


def _ring_falls(layout, plan=None):
    """(PLAN_T AT4) The natural ground along the wet ring falls more than MOAT_LINE_FALL_M: water would
    climb the slope, so the WHOLE moat is the dry ditch (never a split ring). Never a river moat's:
    fed at the river's level, its ring is dug down to it however far the ground falls (user 11-16)."""
    mr = ((layout.get("terrace") or {}) if isinstance(layout, dict) else {}).get("moat_ring")
    return (isinstance(mr, dict) and river_level(plan) is None
            and float(mr["max_m"]) - float(mr["min_m"]) > MOAT_LINE_FALL_M)


def _wet_line(layout, ring):
    """The wet ring's (castle side, centreline, width) from moat_ring's tuple (build_moat's rule)."""
    from shapely.geometry import box

    size = float(layout.get("size") or 100.0)
    source, enc, berm, w_max, w_min = ring
    inner = enc.buffer(berm, join_style="mitre", quad_segs=12) if source == "template" else _inner_lip(enc, berm)
    room = min(w_max, inner.exterior.distance(box(0.0, 0.0, size, size).exterior) - EDGE_CLEAR)
    width = max(w_min, min(w_max, room))
    line = _line_of(inner.buffer(width / 2.0, join_style="mitre" if source == "template" else "round", quad_segs=12))
    return inner, line, width


def ring_ground(layout, plan, hf, keep_massing=None):
    """(PLAN_T AT4) The NATURAL ground (`hf`, metres on the grounds grid: castle_site.scene_ground of
    a layout with no buildings) under the wet moat the plan would dig: {"min_m", "max_m"} along its
    centreline (1 m samples), "bank_m" the lowest ground on the band and RING_BANK past each lip.
    None when there is no wet ring. Recorded on layout["terrace"]["moat_ring"] at generation (the
    served moat has no ground to read); the client ignores it."""
    import numpy as np
    import shapely
    from scipy import ndimage
    from shapely.geometry import LinearRing

    lay = {**layout, "terrace": {k: v for k, v in (layout.get("terrace") or {}).items() if k != "moat_ring"}}
    ring = moat_ring(lay, plan, keep_massing)
    if ring is None or hf is None:
        return None
    _inner, line, width = _wet_line(lay, ring)
    lr = LinearRing(line)
    pts = [lr.interpolate(t) for t in np.arange(0.0, lr.length, 1.0)]
    cl = ndimage.map_coordinates(np.asarray(hf, dtype=np.float64), [[q.y for q in pts], [q.x for q in pts]],
                                 order=1, mode="nearest")
    n, m = hf.shape
    X, Z = np.meshgrid(np.arange(m, dtype=float), np.arange(n, dtype=float))
    band = shapely.contains_xy(lr.buffer(width / 2.0 + RING_BANK, quad_segs=12), X, Z)
    bank = float(hf[band].min()) if band.any() else float(cl.min())
    return {"min_m": round(float(cl.min()), 2), "max_m": round(float(cl.max()), 2), "bank_m": round(bank, 2)}


def stamp_ring(layout, plan, fort_id, setting, joint=None, town_hf=None, nat=None):
    """(AT4) layout["terrace"]["moat_ring"] = ring_ground on the castle's natural ground (castle_site's
    scene ground with no building on it: no bench, no path cut; `nat` when the caller has it), at generation,
    round the moat the Keep's SERVED massing digs (fix round S2: as world_api serves build_moat; the raw blocks
    could read the keep's ring where the served moat is the reserve's). -> the record or None."""
    from db import castle_site

    ter = layout.get("terrace")
    if not isinstance(ter, dict):
        return None
    ter.pop("moat_ring", None)
    if nat is None:
        nat, _t = castle_site.scene_ground(fort_id, setting, plan, {"size": layout["size"], "buildings": []}, joint, town_hf)
    keep = next((b for b in layout.get("buildings") or [] if b.get("name") == "Keep"), None)
    got = (ring_ground(layout, plan, nat, castle_site.served_massing(plan, keep) if keep is not None else None)
           if nat is not None else None)
    if got:
        ter["moat_ring"] = got
    return got


def _river_channel(layout, plan, moat):
    """(P4c D-f) a wet moat by a river joined to it: a short channel from the moat's line to the
    river's nearest water (castle_site's reading, moved into the scene by the site's shift),
    clipped to the grounds."""
    from shapely.geometry import LinearRing, LineString, Point, box
    from shapely.ops import nearest_points

    rd, st = site_reading(plan), plan["site"]
    rv = (rd or {}).get("river")
    if not rv or rd.get("kind") != "river":
        return None
    size = float(layout.get("size") or 100.0)
    sh = st.get("shift") or [0.0, 0.0]
    b = math.radians(float(rv["side_deg"]))
    q = (size / 2.0 + sh[0] + math.sin(b) * float(rv["dist_m"]), size / 2.0 + sh[1] - math.cos(b) * float(rv["dist_m"]))
    p = nearest_points(LinearRing(moat["line"]), Point(q))[0]
    seg = LineString([(p.x, p.y), q]).intersection(box(0.5, 0.5, size - 0.5, size - 0.5))
    if seg.is_empty or seg.geom_type != "LineString" or seg.length < 0.5:
        return None
    (x1, z1), (x2, z2) = seg.coords[0], seg.coords[-1]
    return {"x1": round(x1, 3), "z1": round(z1, 3), "x2": round(x2, 3), "z2": round(z2, 3),
            "w": round(min(float(moat["width"]), 4.0), 3), "reaches_river": bool(Point(q).within(box(0, 0, size, size)))}


def seat_rock(plan):
    """(ab3-fix) A rule-2 reading's scarp rock (castle_site's `scarp`) in the layout's frame (the site's shift), or
    None: a seat's ditch keeps SCARP_CLEAR_M off it (castle_terrain_probe reads the same rock)."""
    rd = (plan.get("site") or {}).get("reading") or {}
    if not rd.get("scarp"):
        return None
    from shapely import affinity
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    sh0 = (plan.get("site") or {}).get("shift") or [0.0, 0.0]
    return affinity.translate(unary_union([Polygon(q[0], q[1:]).buffer(0) for q in rd["scarp"]]), sh0[0], sh0[1])


def _ditch(layout, plan, keep_massing=None):
    """(P4c D-f, U2; A1/A2) Dry rock-cut ditch where a rolled moat cannot hold water: across the
    neck on a spur, open on any drop elsewhere (closed when none fall), clear of reserved_curtain."""
    from shapely.geometry import LinearRing, LineString, Point, Polygon, box

    rd = site_reading(plan)
    # (lots-spread) a rule-2 seat (CT-1b's rd["seat"]) whose wet ring fits neither inside its reserved line nor round
    # it (v9, v20: water seats under the site window, their unwalled keep's line near the grounds' edge) is ditched
    # as a dry seat is, open on its defended bearings: never left bare beside the water (crown-off ditched them)
    # (a WATER seat only: a dry seat whose ring has no room keeps no moat, as before - 13 flat seats grew stub ditches)
    # (and on the keep as it stands: a curtain built later on its line keeps its old rule - v4's lots, laid with the
    # reach of that later curtain, moved when its probe grew a ditch)
    noring = (rd is not None and (rd.get("seat") or {}).get("source") == "water" and _built_ring(layout, plan) is None
              and moat_ring(layout, plan, keep_massing) is None)
    if not (rd and (not rd.get("moat_ok") or _ring_falls(layout, plan) or noring) and (plan.get("style") or {}).get("moat")):
        return None
    blds, size = layout.get("buildings") or [], float(layout.get("size") or 100.0)
    tc = template_curtain(blds)
    keep = next((b for b in blds if b.get("name") == "Keep"), None)
    massing = keep_massing if keep_massing is not None else (keep or {}).get("massing")
    built = _built_ring(layout, plan)
    if tc is not None and built is None:
        walled, enc = True, _enclosure(_template_parts(tc, size))
    elif keep is not None and plan.get("curtain") and any(m.get("kind") == "wall" for m in massing or []):
        walled, enc = True, _enclosure(massing_parts(keep, massing))
    else:
        walled = False
        enc = _enclosure(massing_parts(keep, massing) if massing else [_lot_rect(keep, BLOCK_PLINTH)]) if keep else None
    if enc is None:
        return None
    drops = [float(d) for d in (rd.get("falls_deg") or ())] + [float(d) for d in (rd.get("steep_deg") or ())]
    if rd.get("crown") and "cliff_deg" in rd:
        # (crown fix D1) a crown falls on every side: a crowned keep's ditch is open only on its real drops (castle_site)
        drops = [float(d) for d in rd["cliff_deg"]]
    adiff = lambda a, b: abs((a - b + 180.0) % 360.0 - 180.0)
    # (`ditch_arc`, assemble._seat_ditch: the fuller ditch would cost an outbuilding or a door's road the old rule
    # keeps - a half-arc about the gate's bearing, or "old": the old rule)
    arc = (rd.get("seat") or {}).get("ditch_arc")
    seat, origin, rock = rd.get("seat") is not None and arc != "old", None, None
    if seat:
        # (CT-1b, PLAN_CT D3; the user 11-17: "What's the logic with only portions of a ditch?", "Such a random ditch")
        # a scored seat's ditch is continuous and open ONLY on its defended bearings (cliff_deg + water_deg), read
        # from the reading's ray origin (the seat + the site's shift) within half a ray: no spur clamp (v12's ditch lay
        # at the neck, its road came in opposite), no gentle-fall holes, no plateau cut - the square still bounds it.
        # None defended: a closed ring; else the run the approach (the gate's bearing) crosses
        drops = [float(d) for d in (rd.get("cliff_deg") or ())] + [float(d) for d in (rd.get("water_deg") or ())]
        sh0 = (plan.get("site") or {}).get("shift") or [0.0, 0.0]
        o0 = rd.get("crown") or [float((plan.get("site") or {}).get("grounds_size") or size) / 2.0] * 2
        origin = (float(o0[0]) + float(sh0[0]), float(o0[1]) + float(sh0[1]))
        # (ab3-fix, user 11-17: "I didn't mean that the ditch should be by the scarp ... The scarp is a natural ditch!")
        # the bearings miss a scarp the seat's rays do not read as a cliff: no ditch point within SCARP_CLEAR_M of the
        # rock itself (castle_site's `scarp`, the town_plan scarp cells), measured on the ring
        rock = seat_rock(plan)
        if not enc.buffer(0.5).contains(Point(origin)):
            # (lots-spread) a seat in its house's re-entrant (e437fc12: an L hall-and-tower, the seat in its notch) reads
            # its bearings from inside a concave ring: the ditch ran into the notch a metre off the seat, its points on the
            # defended side reading as open bearings, and closed. The ditch rings the house's hull: never into a notch
            enc = enc.convex_hull
    spur = (rd.get("kind") == "spur" or rd.get("neck_deg") is not None) and not seat
    # (S7) a ditch point stands on the buildable plateau, no farther off it than a ditch dug at the
    # plateau's edge would (berm + half its width), and inside the grounds square
    plateau = None
    if rd.get("buildable") and not seat:
        from shapely import affinity

        sh = ((plan.get("site") or {}).get("shift") or [0.0, 0.0])
        plateau = affinity.translate(Polygon(rd["buildable"][0], rd["buildable"][1:]).buffer(0), sh[0], sh[1])
    # (S4) an open ditch keeps the run facing the approach: the neck on a spur, else the gate's bearing
    want = float(rd["neck_deg"]) if spur and rd.get("neck_deg") is not None else rd.get("gate_deg")

    def _stroke(berm, width, e=enc, plain=walled and spur, clip=None):
        c = Point(origin) if origin is not None else e.centroid
        brg = lambda x, z: math.degrees(math.atan2(x - c.x, -(z - c.y)))
        mid = (e.buffer(berm + width / 2.0, quad_segs=12) if plain
               else _inner_lip(e, berm).buffer(width / 2.0, quad_segs=12))
        ring = _line_of(mid)
        if len(ring) < 3 or (spur and rd.get("neck_deg") is None):
            return None
        inner = Polygon(ring).buffer(-width / 2.0, quad_segs=12)
        e_ = EDGE_CLEAR + width / 2.0
        sq = box(e_, e_, size - e_, size - e_) if clip is None else clip
        # (crown fix D1) a keep seated on its crown stands at its hilltop's lip (the crown's buildable is the hilltop
        # alone, its slopes falling on every side): its ditch rings it as it did uncrowned, cut into the slope where it
        # must, and stays open only along a real drop (its cliff bearings above) - never held to the hilltop. A crowned
        # spur's, across its neck, stays on the ground the castle stands on (its hilltop and its own footing): off it
        # lie the spur's flanks, its drops
        on = (None if plateau is None or (rd.get("crown") and not spur)
              else (plateau.union(e) if rd.get("crown") else plateau).buffer(berm + width / 2.0 + 0.25))
        pts = [[ax + (bx - ax) * s / n_s, az + (bz - az) * s / n_s]
               for i, (ax, az) in enumerate(ring) for bx, bz in (ring[(i + 1) % len(ring)],)
               for n_s in (max(1, int(math.ceil(math.hypot(bx - ax, bz - az) / 2.0))),) for s in range(n_s)]
        keep_pt = [(adiff(brg(x, z), float(rd["neck_deg"])) <= DITCH_ARC if spur
                    else all(adiff(brg(x, z), d) > (DROP_TOL_DEG / 2.0 if seat else DROP_TOL_DEG) for d in drops)
                    and not (seat and arc is not None and adiff(brg(x, z), float(want or 0.0)) > float(arc)))
                   and sq.contains(Point(x, z)) and (on is None or on.contains(Point(x, z)))
                   and (rock is None or rock.distance(Point(x, z)) >= SCARP_CLEAR_M) for x, z in pts]
        if all(keep_pt) and not spur:
            return ring, True, round(width, 3), inner
        if not any(keep_pt) or all(keep_pt):
            return None
        s0, n = next(i for i, ok in enumerate(keep_pt) if not ok), len(pts)
        runs, cur = [], []
        for k in range(1, n + 1):
            if keep_pt[(s0 + k) % n]:
                cur.append(pts[(s0 + k) % n])
            elif cur:
                runs += [cur] if len(cur) >= 2 else []
                cur = []
        # (W3) a run shorter than DITCH_MIN_RUN widths is a pit, not a ditch; off a spur's neck the run kept
        # is the one the approach crosses (the gate's bearing out of the ward), else the longest reaching the
        # gate's bearing (DROP_TOL_DEG), else the one whose middle is nearest it, within DITCH_ARC - never one
        # off to the side or behind
        runs = [r for r in runs if LineString(r).length >= DITCH_MIN_RUN * width]
        if not runs:
            return None
        off = lambda r: min(adiff(brg(x, z), float(want)) for x, z in r) if want is not None else 180.0
        if spur:
            pick = max([r for r in runs if off(r) <= DROP_TOL_DEG] or runs, key=lambda r: LineString(r).length)
        else:
            gb = math.radians(float(want or 0.0))
            appr = LineString([(c.x, c.y), (c.x + math.sin(gb) * 2 * size, c.y - math.cos(gb) * 2 * size)])
            crossed = [r for r in runs if LineString(r).intersects(appr)]
            mid = lambda r: (lambda q: adiff(brg(q.x, q.y), float(want or 0.0)))(LineString(r).interpolate(0.5, normalized=True))
            # (ab3-fix) a seat's ditch rings its open sides: the approach's run, else its longest ("just around the back")
            # - (ditch-reds, the user on 4b9b3333: "the ditch moat seems pointless") only one whose middle faces a real
            # open side (its ray neither defended nor steep); else none
            ray = lambda r: (lambda q: round(DROP_TOL_DEG * round((brg(q.x, q.y) % 360.0) / DROP_TOL_DEG), 1) % 360.0)(
                LineString(r).interpolate(0.5, normalized=True))
            shut = set(drops) | {float(d) for d in (rd.get("steep_deg") or ())}
            facing = crossed or [r for r in runs if off(r) <= DROP_TOL_DEG] or (
                [r for r in runs if ray(r) not in shut] if seat else [])
            if seat and not facing:
                return None
            pick = max(facing, key=lambda r: LineString(r).length) if facing else min(runs, key=mid)
            if not facing and mid(pick) > DITCH_ARC:     # (beside the approach at most, never behind it)
                return None
        ls = LineString(pick).simplify(0.12, preserve_topology=True)
        line = [[round(x, 3), round(z, 3)] for x, z in ls.coords] if ls.length >= STUB_MIN else []
        return (line, False, round(width, 3), inner) if len(line) >= 2 else None

    res = None if walled else (built or _reserved(layout))
    if res is None:
        # (CT-G, the user: "the walls are seriously clipping") a rule-2 seat's ditch keeps FOOT_BERM_M more off the
        # curtain's foot: the wall stands on its floor, never on the ditch's lip
        got = _stroke(WALLED_BERM + (FOOT_BERM_M if seat and (plan.get("site") or {}).get("floor_rule") else 0.0), WALLED_WIDTH)
    else:
        # (A2) as a wet moat (moat_ring): wholly inside the reserved line, else round its outer side
        outer, allowed = res
        got = None if allowed.is_empty else _fit_search(lambda b, w: (st := _stroke(b, w)) and (st if allowed.contains(
            (LinearRing(st[0]) if st[1] else LineString(st[0])).buffer(st[2] / 2.0, quad_segs=12)) else None))
        if got is None and noring and not allowed.is_empty:
            # (lots-spread) a water seat's house all but fills its line (v20: the narrowest ring left it by 0.9 m2): the
            # ditch rings the house inside the line, open where it would leave it - never a stub at the grounds' edge
            got = _stroke(BERM_MIN, WALLED_MIN, clip=allowed.buffer(-WALLED_MIN / 2.0))
        # (PLAN_CT2 PAL, the user on ct22: "the ditches were originally made without walls in mind ... the walls can
        # really sit right on the cusp of the ditches, and maybe the ditches should be 5m further out") a rule-2 seat's
        # ditch round its reserved line keeps DITCH_OUT_M more berm where the grounds hold it: its palisade (palisade.py)
        # stands on the inner lip, clear of the lots placed off the line
        if got is None and (berm := _outside_berm(layout, outer, wide=seat and not (rd.get("seat") or {}).get("ditch_near"))) is not None:
            got = _stroke(berm, _outside_width(layout, outer, berm), e=outer, plain=False)
        elif got is None:     # the line near the grounds' edge: the ditch open where it would leave them
            e_ = EDGE_CLEAR + WALLED_MIN / 2.0
            got = _stroke(WALLED_BERM, WALLED_MIN, e=outer, plain=False, clip=box(e_, e_, size - e_, size - e_))
    if got is None:
        return None
    line, closed, width, inner = got
    return {"source": "ditch", "wet": False, "closed": closed, "line": line, "width": width,
            "cuts": [], "bridges": [], "channel": 0.0, "_inner": inner}
    # (AT4) no level "grade" is served: a ditch's floor follows the natural ground, DITCH_DEPTH under it


def _line_of(poly, simplify=0.12):
    """A polygon's exterior as a closed [[x, z], ...] (no repeated last
    point), counter-clockwise, lightly simplified."""
    from shapely.geometry import Polygon
    from shapely.geometry.polygon import orient

    p = orient(Polygon(poly.exterior), 1.0).simplify(simplify, preserve_topology=True)
    pts = [(round(x, 3), round(z, 3)) for x, z in p.exterior.coords[:-1]]
    return [list(q) for q in pts]


def _square_crossings(layout, roads, water, inner):
    """(W1) ONE straight span per crossing: where the king's road bends on the water (each straight
    piece was its own short bridge ending in it), the castle side's leg runs on straight over the
    band to a bend KNEE_CLEAR past its far abutment, and on from there to the road it left (else the
    bends' two outer neighbours are joined by one chord). Its bends stand before and after the band,
    never on it; a new line through a lot the road did not touch, or over the water twice, is not
    taken. The roads, the king's road's pieces replaced."""
    from shapely.geometry import LineString, Point, box
    from shapely.ops import unary_union

    kings = [r for r in roads if r.get("type") == "kings_road"]
    nodes, adj = [], {}

    def nid(x, z):
        for i, q in enumerate(nodes):
            if math.hypot(q[0] - x, q[1] - z) < 0.3:
                return i
        nodes.append((float(x), float(z)))
        return len(nodes) - 1
    for k, r in enumerate(kings):
        i, j = nid(r["x1"], r["z1"]), nid(r["x2"], r["z2"])
        if i != j:
            adj.setdefault(i, []).append((j, k))
            adj.setdefault(j, []).append((i, k))
    wet = {i for i in adj if len(adj[i]) == 2 and water.distance(Point(nodes[i])) < BRIDGE_ABUT}
    size = float(layout.get("size") or 100.0)
    sq = box(0.5, 0.5, size - 0.5, size - 0.5)
    lots = [_lot_rect(b) for b in layout.get("buildings") or [] if b.get("shape") != "moat"]
    drop, add, seen = set(), [], set()
    for i0 in sorted(wet):
        if i0 in seen:
            continue
        run, todo = {i0}, [i0]
        while todo:
            v = todo.pop()
            for w, _k in adj[v]:
                if w in wet and w not in run:
                    run.add(w)
                    todo.append(w)
        seen |= run
        ends = [(v, w, k) for v in run for w, k in adj[v] if w not in run]
        if len(ends) != 2:
            continue
        segs = {k for v in run for _w, k in adj[v]}
        old = unary_union([_seg(kings[k]) for k in segs])
        if not old.intersects(water):       # (a road along the bank, not over it)
            continue
        (v1, I, ki), (_v2, O, ko) = sorted(ends, key=lambda e: inner.distance(Point(nodes[e[1]])))
        pi, po = nodes[I], nodes[O]
        cands = []
        d = math.hypot(nodes[v1][0] - pi[0], nodes[v1][1] - pi[1])
        if d > 1e-6:
            ux, uz = (nodes[v1][0] - pi[0]) / d, (nodes[v1][1] - pi[1]) / d
            hit = LineString([pi, (pi[0] + ux * 80.0, pi[1] + uz * 80.0)]).intersection(water)
            first = min(getattr(hit, "geoms", [hit]), key=lambda g: Point(pi).distance(g), default=None)
            if first is not None and not first.is_empty:
                t = max(((q[0] - pi[0]) * ux + (q[1] - pi[1]) * uz) for q in first.coords) + BRIDGE_ABUT + KNEE_CLEAR
                knee = (pi[0] + ux * t, pi[1] + uz * t)
                if (po[0] - knee[0]) * ux + (po[1] - knee[1]) * uz > 0.5 * math.hypot(po[0] - knee[0], po[1] - knee[1]):   # (no hook)
                    cands.append([pi, knee, po])
        cands.append([pi, po])
        for pts in cands:
            line = LineString(pts)
            over = LineString(pts[:2]).intersection(water)
            if (over.is_empty or over.geom_type != "LineString" or not sq.contains(line)
                    or (len(pts) == 3 and LineString(pts[1:]).distance(water) < 0.3)
                    or any(line.intersects(lt) and not old.intersects(lt) for lt in lots)):
                continue
            drop |= segs
            # (a track that left the road at a bend now gone meets a joint of the new line, on its bank)
            dry = [line.interpolate(0.25 * j) for j in range(int(line.length / 0.25) + 1)]
            dry = [q for q in dry if water.distance(q) > BANK_CUT + 0.1] or dry
            joins = [(r, q, min(dry, key=lambda g: g.distance(Point(q)))) for r in roads if r.get("type") != "kings_road"
                     for q in ((r["x1"], r["z1"]), (r["x2"], r["z2"]))
                     if any(math.hypot(q[0] - nodes[v][0], q[1] - nodes[v][1]) < 0.3 for v in run)]
            s_knee = line.project(Point(pts[1])) if len(pts) == 3 else line.length
            ss = sorted({0.0, s_knee, line.length} | {round(line.project(j), 3) for _r, _q, j in joins})
            for s0, s1 in zip(ss, ss[1:]):
                if s1 - s0 > 0.05:
                    a_, b_ = line.interpolate(s0), line.interpolate(s1)
                    add.append({**kings[ki if s1 <= s_knee + 1e-6 else ko], "x1": round(a_.x, 3), "z1": round(a_.y, 3),
                                "x2": round(b_.x, 3), "z2": round(b_.y, 3)})
            add += [{**r, "x1": round(q[0], 3), "z1": round(q[1], 3), "x2": round(j.x, 3), "z2": round(j.y, 3)}
                    for r, q, j in joins if j.distance(Point(q)) > 0.3]
            break
    if not drop:
        return roads
    gone = {id(kings[k]) for k in drop}
    return [r for r in roads if id(r) not in gone] + add


def build_moat(layout, plan, keep_massing=None, keep_door=None):
    """layout["moat"] for a moated castle (see the module docstring), and the
    ROADS as they must be served round it: (moat or None, roads). Pure: the
    layout is not touched."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union

    roads = [dict(r) for r in layout.get("roads") or []]
    ring = moat_ring(layout, plan, keep_massing)
    ditch = _ditch(layout, plan, keep_massing) if ring is None else None
    if ring is None and ditch is None:
        return None, roads
    # (S1) a ditch, open or closed, is crossed as the water is: the king's road on a bridge (its
    # abutments on either bank, one span per crossing), every other road stopped at its lip
    size = float(layout.get("size") or 100.0)

    # --- how wide the water may be --------------------------------------------
    # The outer lip stays EDGE_CLEAR inside the grounds square. A track the
    # water would cross is stopped at its bank (below), never the water
    # narrowed for it: a walled plan's cached tracks fan out round the OLD
    # moat's band, and would have left a ditch.
    if ditch is not None:
        moat, line, width = ditch, ditch["line"], ditch["width"]
        inner = ditch.pop("_inner")     # (the ring's castle side, an open ditch's too)
    else:
        source = ring[0]
        inner, line, width = _wet_line(layout, ring)

    # --- dry bank round an outbuilding that stands in the water ----------------
    moat = ditch if ditch is not None else {"source": source, "line": line, "width": round(width, 3), "cuts": [],
                                            "bridges": [], "channel": CHANNEL if source != "template" else 0.0}
    water = water_shape(moat)
    for b in layout.get("buildings") or []:
        if b.get("shape") in ("wall", "tower", "gate", "moat") or b.get("name") == "Keep":
            continue
        if _lot_rect(b, LOT_CLEAR).intersects(water):
            moat["cuts"].append(_cut_of(b, LOT_CLEAR))
    # A walled plan's outbuildings stand where the grounds shoved them, 3 m
    # off the curtain's box (castle_grounds' big-keep mode) — right where the
    # water runs. The bank juts out round each one, but the water goes on
    # past it in a channel along the wall (`channel`), never dammed: as wide
    # as the nearest such building leaves, down to none.
    if moat["cuts"] and moat["channel"] > 0.0:
        from shapely.geometry import Polygon

        lip = Polygon(line).buffer(-width / 2.0, quad_segs=12)
        near = min(_cut_shape({**c, "r": 0.0}).distance(lip) for c in moat["cuts"])
        moat["channel"] = round(max(0.0, min(CHANNEL, near - 0.25)), 3)
    water = water_shape(moat)

    # --- the king's road over the water --------------------------------------
    kings = [r for r in roads if r.get("type") == "kings_road"]
    keep = next((b for b in layout.get("buildings") or [] if b.get("name") == "Keep"), None)
    # (fix round S4) W1's square crossings and bank-to-bank spans only on a castle on its ground: an old
    # world's moat (no site reading - its "curtain" or "keep" source too) keeps the base's bridges exactly
    w1 = site_reading(plan) is not None and moat["source"] != "template"
    if kings and w1:     # (W1; before a ditch's road end is nudged off its node)
        roads = _square_crossings(layout, roads, water, inner)
        kings = [r for r in roads if r.get("type") == "kings_road"]
    for r in (kings if ditch is not None else []):
        for a, b in (("1", "2"), ("2", "1")):
            pa, pb = Point(float(r["x" + a]), float(r["z" + a])), Point(float(r["x" + b]), float(r["z" + b]))
            if (d := pa.distance(pb)) > 1e-6 and water.contains(pb) and not water.contains(pa) and inner.distance(pb) < 1.0:
                ux, uz = (pb.x - pa.x) / d, (pb.y - pa.y) / d
                if (q := next((Point(pb.x + ux * 0.1 * k_, pb.y + uz * 0.1 * k_) for k_ in range(1, 16)
                               if inner.contains(Point(pb.x + ux * 0.1 * k_, pb.y + uz * 0.1 * k_))), None)) is not None:
                    r["x" + b], r["z" + b] = round(q.x + ux * 0.2, 3), round(q.y + uz * 0.2, 3)
    # Does the road already run in over the water (the template's, through
    # its gatehouse to the keep's door) — or stop outside it?
    crosses = any(_seg(r).intersects(inner) for r in kings)
    # THE APPROACH, where the road never crossed the water to the door: a
    # walled plan's cached approach ended at the OLD moat's outer edge (a door
    # spur crossed the band), and the band served now may reach past that.
    # The last leg runs straight out of the door — the castle grammar sets
    # every entrance in the plan's south face, so out is the Keep lot's -z,
    # turned by its angle — over the water to a knee clear of the far lip;
    # the cached road is cut back off the water and joined to that knee.
    if keep_door is not None and kings and not crosses:
        door = Point(float(keep_door[0]), float(keep_door[1]))
        tt = math.radians(float((keep or {}).get("angle", 0.0) or 0.0))
        ox, oz = math.sin(tt), -math.cos(tt)
        stop = (door.x + ox * DOOR_GAP, door.y + oz * DOOR_GAP)
        t = DOOR_GAP
        while t < 60.0 and Point(door.x + ox * t, door.y + oz * t).buffer(KNEE_CLEAR).intersects(water):
            t += 0.25
        knee = (door.x + ox * t, door.y + oz * t)
        if t < 60.0 and LineString([stop, knee]).intersects(water):
            cut = water.buffer(KNEE_CLEAR, quad_segs=6)
            kept = []
            for r in kings:
                rest = _seg(r).difference(cut)
                for pc in ([rest] if isinstance(rest, LineString) else list(getattr(rest, "geoms", []))):
                    if pc.is_empty or pc.length < STUB_MIN:
                        continue
                    (ax, az), (bx, bz) = pc.coords[0], pc.coords[-1]
                    kept.append({**r, "x1": round(ax, 3), "z1": round(az, 3), "x2": round(bx, 3), "z2": round(bz, 3)})
            if kept:
                net = unary_union([_seg(r) for r in kept])
                from shapely.ops import nearest_points
                join = nearest_points(Point(knee), net)[1]
                roads = [r for r in roads if r.get("type") != "kings_road"] + kept
                link = LineString([knee, (join.x, join.y)])
                if link.length >= 0.3 and not link.intersects(water):
                    roads.append({"x1": round(knee[0], 3), "z1": round(knee[1], 3),
                                  "x2": round(join.x, 3), "z2": round(join.y, 3),
                                  "type": "kings_road", "served": "approach"})
                roads.append({"x1": round(knee[0], 3), "z1": round(knee[1], 3),
                              "x2": round(stop[0], 3), "z2": round(stop[1], 3),
                              "type": "kings_road", "served": "bridge"})
                kings = [r for r in roads if r.get("type") == "kings_road"]
    # Its OUTER end — the end of the whole approach farthest from the castle
    # — moved out beyond the far bank when the water reaches it (the
    # template's road starts at 8k, which a broad moat can swallow).
    outer_lip = unary_union([water, inner])
    if kings:
        cand = [(r, a, b) for r in kings for a, b in (("1", "2"), ("2", "1"))]
        r, a, b = max(cand, key=lambda c: inner.distance(Point(float(c[0]["x" + c[1]]), float(c[0]["z" + c[1]]))))
        p = Point(float(r["x" + a]), float(r["z" + a]))
        q = Point(float(r["x" + b]), float(r["z" + b]))
        d = p.distance(q)
        if d > 1e-6 and p.buffer(2.0).intersects(water):
            ux, uz = (p.x - q.x) / d, (p.y - q.y) / d
            t = 0.0
            while t < 40.0 and Point(p.x + ux * t, p.y + uz * t).buffer(2.0).intersects(outer_lip):
                t += 0.5
            nx = min(size - 0.5, max(0.5, p.x + ux * (t + 2.0)))
            nz = min(size - 0.5, max(0.5, p.y + uz * (t + 2.0)))
            r["x" + a], r["z" + a] = round(nx, 3), round(nz, 3)
    if kings and w1:
        roads = _square_crossings(layout, roads, water, inner)
        kings = [r for r in roads if r.get("type") == "kings_road"]
    cand = []
    for r in kings:
        seg = _seg(r)
        hit = seg.intersection(water)
        pieces = [hit] if isinstance(hit, LineString) else list(getattr(hit, "geoms", []))
        for pc in pieces:
            if pc.is_empty or pc.length < 0.01:
                continue
            (ax, az), (bx, bz) = pc.coords[0], pc.coords[-1]
            ln = math.hypot(bx - ax, bz - az)
            ux, uz = (bx - ax) / ln, (bz - az) / ln
            # (W1) a road that ends on the water (a door's stand at the lip): its span still reaches the bank
            t1, t2 = BRIDGE_ABUT, BRIDGE_ABUT
            while w1 and t1 < 12.0 and water.contains(Point(ax - ux * t1, az - uz * t1)):
                t1 += 0.25
            while w1 and t2 < 12.0 and water.contains(Point(bx + ux * t2, bz + uz * t2)):
                t2 += 0.25
            cand.append({
                "x1": round(ax - ux * t1, 3), "z1": round(az - uz * t1, 3),
                "x2": round(bx + ux * t2, 3), "z2": round(bz + uz * t2, 3),
                "w": BRIDGE_W,
            })
    # (bugs-1124 L2) a grazing chord (a road running down the moat, an end still in the water) is no crossing: dropped
    # when a span with both ends on dry bank exists; of two spans that cross each other (an X) the shorter stays
    dry = [b_ for b_ in cand if not water.contains(Point(b_["x1"], b_["z1"])) and not water.contains(Point(b_["x2"], b_["z2"]))]
    cand = dry or cand
    for b_ in sorted(cand, key=lambda b_: math.hypot(b_["x2"] - b_["x1"], b_["z2"] - b_["z1"])):
        if not any(LineString([(b_["x1"], b_["z1"]), (b_["x2"], b_["z2"])]).crosses(
                LineString([(o["x1"], o["z1"]), (o["x2"], o["z2"])])) for o in moat["bridges"]):
            moat["bridges"].append(b_)

    # one bridge per crossing: pieces of one line that touch are one span
    merged = []
    for br in moat["bridges"]:
        ux, uz = br["x2"] - br["x1"], br["z2"] - br["z1"]
        ln = math.hypot(ux, uz) or 1.0
        ux, uz = ux / ln, uz / ln
        for m2 in merged:
            vx, vz = m2["x2"] - m2["x1"], m2["z2"] - m2["z1"]
            lm = math.hypot(vx, vz) or 1.0
            if abs(ux * vx / lm + uz * vz / lm) < 0.999:
                continue
            if abs(-(br["x1"] - m2["x1"]) * vz / lm + (br["z1"] - m2["z1"]) * vx / lm) > 0.3:
                continue
            ts = [((px - m2["x1"]) * vx + (pz - m2["z1"]) * vz) / lm
                  for px, pz in ((br["x1"], br["z1"]), (br["x2"], br["z2"]))]
            if min(ts) > lm + 0.2 or max(ts) < -0.2:
                continue
            lo, hi = min(0.0, *ts), max(lm, *ts)
            x0, z0 = m2["x1"], m2["z1"]
            m2.update({"x1": round(x0 + vx / lm * lo, 3), "z1": round(z0 + vz / lm * lo, 3),
                       "x2": round(x0 + vx / lm * hi, 3), "z2": round(z0 + vz / lm * hi, 3)})
            break
        else:
            merged.append(dict(br))
    moat["bridges"] = merged

    # --- every other road stops at the bank ------------------------------------
    keep_out = water.buffer(BANK_CUT, quad_segs=6)
    served = []
    for r in roads:
        if r.get("type") == "kings_road":
            served.append(r)
            continue
        seg = _seg(r)
        if not seg.intersects(keep_out):
            served.append(r)
            continue
        rest = seg.difference(keep_out)
        pieces = [rest] if isinstance(rest, LineString) else list(getattr(rest, "geoms", []))
        for pc in pieces:
            if pc.is_empty or pc.length < STUB_MIN:
                continue
            (ax, az), (bx, bz) = pc.coords[0], pc.coords[-1]
            served.append({**r, "x1": round(ax, 3), "z1": round(az, 3), "x2": round(bx, 3), "z2": round(bz, 3),
                           "served": "bank"})
    moat["landing"] = _landing(layout, water, plan)
    if moat.get("wet", True) and site_reading(plan) is not None:
        # (P4c D-f; AT4) the water's level, served (MOAT_DEPTH under the ring's lowest natural
        # ground and banks), and a river moat's channel to the river
        moat["grade"] = _grade(layout, MOAT_DEPTH, plan)
        ch = _river_channel(layout, plan, moat)
        if ch is not None:
            # (user 11-16) the channel's water: the river's level at its mouth, and the step down to the
            # moat's where the river stands too high for the ring (0: one water level)
            rl = river_level(plan)
            if rl is not None and moat["grade"] is not None:
                ch.update({"river_m": round(rl, 2), "step_m": round(max(0.0, rl - moat["grade"]), 2)})
            moat["channel_to_river"] = ch
    return moat, served


# The gate's LANDING: where a lord with no pose stands on arriving
# (SettlementTier.addPresence) and his muster gathers round him in a ring up
# to 4.4 m out (world_api settlement life) — (size/2, size*0.22) on every
# grounds, on the king's road below the gate. It never asked where the water
# was: when the moat grew a berm and a metre of width (2026-10-18) the ring's
# far side stood IN it. So the landing is served with the moat, walked out
# along the road from the castle until the whole ring keeps LANDING_CLEAR of
# the water (the ring, a body, and the bank's lip as the client digs it).
LANDING_CLEAR = 6.0


def _landing(layout, water, plan=None):
    from shapely.geometry import Point

    size = float(layout.get("size") or 100.0)
    x, z = size / 2.0, size * 0.22
    st = (plan or {}).get("site") if isinstance(plan, dict) else None
    gd = (site_reading(plan) or {}).get("gate_deg") if isinstance(st, dict) and isinstance(st.get("ground"), dict) else None
    if gd is not None:
        # (PLAN_CT CT-7) a packet castle's frame is turned and its gate faces the town's approach: the landing stands as
        # far out from the middle (0.28 x size) on the reading's (local) gate bearing, walked out along it
        ux, uz = math.sin(math.radians(float(gd))), -math.cos(math.radians(float(gd)))
        x, z = size / 2.0 + ux * 0.28 * size, size / 2.0 + uz * 0.28 * size
        t = 0.0
        while t < 30.0 and min(x + ux * t, z + uz * t, size - x - ux * t, size - z - uz * t) > 2.0 and \
                Point(x + ux * t, z + uz * t).buffer(LANDING_CLEAR, quad_segs=8).intersects(water):
            t += 0.25
        return [round(x + ux * t, 3), round(z + uz * t, 3)]
    t = 0.0
    while t < 30.0 and z - t > 2.0 and Point(x, z - t).buffer(LANDING_CLEAR, quad_segs=8).intersects(water):
        t += 0.25
    return [round(x, 3), round(z - t, 3)]
