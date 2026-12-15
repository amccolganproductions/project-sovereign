"""hairmass -- hair (and beards) as CARVED MASSES, the way a polychrome wooden
saint or a chess piece has hair: one bold mass with a clear silhouette, a
hairline that frames the face, and a few deep clean grooves that describe the
locks. Never a thin shell hugging the skull, never strands.

Not a garment (not registered); the hair_* and beard_* modules call it. Built
on headkit's head frame and hairkit's two profiles (HUG: the skull lifted by
the mass's thickness; FALL: the taut chain over head, neck and shoulders).

The mass is one grid of columns round the head's axis, rows from the crown
(a pole) down to each column's own end. Its look comes from three fields,
all functions of (column, arc length from the crown):

  LOCKS    columns come in groups of `cpl` per lock; a groove is cut along
           every lock boundary, deepening from nothing at the crown (the locks
           radiate from it) to `groove` metres. The cross-section of a lock is
           flat on top with a chamfer into a sharp V: chisel planes.
  TEXTURE  straight = the grooves run straight down (long vertical planes);
           wavy = every column slides sideways along its row by a sine of the
           arc length, so the grooves run as S-curves and stay sharp;
           curly = a staggered lattice of rounded knobs, cut by crevices, in
           place of long locks (ringlet lobes, elongated, on long hair).
  ENDS     each lock ends in a point (`tips`: lock centres longer than the
           grooves) and the whole edge is curled under with a radius that
           shows the mass's thickness -- the cut end of a carved block.

`untension` (the modules' post_fit): the ship bake's fit runs fit.tension,
which fills every hollow of cloth on the body -- right for a bodice, but on a
carved mass it would fill the grooves. The hair modules take that step back
out (the same function on the same input, subtracted), so the grooves survive
on every body.
"""
from __future__ import annotations

import numpy as np

from . import base, tailor, hairkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST

TEXTURES = ("straight", "wavy", "curly")


def texture_of(word):
    """The sheet's hair_texture -> straight | wavy | curly."""
    w = str(word or "").lower()
    if "curl" in w:
        return "curly"
    if w in ("wavy", "thick"):
        return "wavy"
    return "straight"


# ---------------------------------------------------------------------------
# the fields
# ---------------------------------------------------------------------------
def lock_coord(n_cols, cpl, part=False):
    """Lock coordinate u per column (lock units). Grooves sit at integer u.
    part: a groove (the parting) on the face's midline, else a lock centre."""
    j = np.arange(n_cols, dtype=float)
    return j / cpl + (0.0 if part else 0.5)


def groove_profile(u, flat=0.35, power=1.5):
    """0 on the flat top of a lock, 1 at the bottom of the groove."""
    d = 1.0 - np.abs((u % 1.0) - 0.5) * 2.0    # 0 at a lock centre, 1 at a groove
    x = np.clip((d - flat) / (1.0 - flat), 0.0, 1.0)
    return x ** power


def knob_field(u, v, stagger=True):
    """Rounded knobs on a staggered lattice: 1 at a knob's crown, 0 in the
    crevices. u: lock units round the head, v: knob units down."""
    k = np.floor(v)
    uu = u + (0.5 * (k % 2) if stagger else 0.0)
    du = (uu % 1.0) - 0.5
    dv = (v % 1.0) - 0.5
    d = np.sqrt(du ** 2 + dv ** 2) / 0.5
    return np.sqrt(np.clip(1.0 - (d / 1.18) ** 2, 0.0, 1.0))


def grid_normals(G, head, cyclic=True):
    """Outward unit normals of a (rows, cols, 3) grid by central differences
    (row 0 may be a pole)."""
    R, C = G.shape[:2]
    dr = np.zeros_like(G)
    dr[1:-1] = G[2:] - G[:-2]
    dr[0] = G[1] - G[0]
    dr[-1] = G[-1] - G[-2]
    if cyclic:
        dc = np.roll(G, -1, axis=1) - np.roll(G, 1, axis=1)
    else:
        dc = np.zeros_like(G)
        dc[:, 1:-1] = G[:, 2:] - G[:, :-2]
        dc[:, 0] = G[:, 1] - G[:, 0]
        dc[:, -1] = G[:, -1] - G[:, -2]
    n = np.cross(dc, dr)
    out = G - head.C
    flip = (n * out).sum(-1) < 0
    n[flip] *= -1
    nn = np.linalg.norm(n, axis=-1, keepdims=True)
    up = np.array([0.0, 1.0, 0.0])
    n = np.where(nn > 1e-12, n / np.maximum(nn, 1e-12), up)
    return n


def arc_rows(G):
    """Arc length from the first row, per vertex."""
    d = np.linalg.norm(np.diff(G, axis=0), axis=-1)
    return np.concatenate([np.zeros((1, G.shape[1])), np.cumsum(d, axis=0)], 0)


HEM_CALM = 0.012        # m above a fringe's free edge over which its grooves die out


def calm_hem(G, G0, cols, last, band=HEM_CALM):
    """The grooves of carved grid G (G0: before the carving) fade out over the
    last `band` m of each column in `cols` above its free edge at row `last`
    (an int, or one per column), so the edge itself runs uncut. Under a coif
    a groove met the fringe's edge with a dent ~9 mm deep, and the edge's
    curl-under (finish), rolled from a dented edge, folded out through the
    front there: a dark notch in the band at the brow with the coif's inside
    showing through (Nichola of Deepford, 2026-11-15; the brow's centre is
    a groove: groove_profile cuts at half-integer u, where lock_coord puts
    the midline). The grooves still run down the band and end at the hem."""
    s = arc_rows(G0)
    last = np.broadcast_to(np.asarray(last), (G.shape[1],))
    for j in cols:
        r = int(last[j])
        t = hk.smoothstep(0.0, band, s[r, j] - s[:r + 1, j])
        G[:r + 1, j] = G0[:r + 1, j] + (G[:r + 1, j] - G0[:r + 1, j]) * t[:, None]
    return G


def slide_rows(G, shift, cyclic=True):
    """Move every vertex along its own row by `shift` (columns, fractional):
    the row polyline is interpolated, so the vertex stays on the mass."""
    R, C = G.shape[:2]
    out = G.copy()
    for r in range(R):
        x = np.arange(C) + shift[r]
        if cyclic:
            ring = np.vstack([G[r], G[r, :1]])
            xm = x % C
            i0 = np.floor(xm).astype(int)
            f = (xm - i0)[:, None]
            out[r] = ring[i0] * (1 - f) + ring[i0 + 1] * f
        else:
            xm = np.clip(x, 0, C - 1)
            i0 = np.minimum(np.floor(xm).astype(int), C - 2)
            f = (xm - i0)[:, None]
            out[r] = G[r, i0] * (1 - f) + G[r, i0 + 1] * f
    return out


def carve(G, head, cpl, groove, tex="straight", part=False, cyclic=True, start=0.03,
          ramp=0.05, wave=(0.45, 0.075), knob=None, knob_depth=None, flat=0.35,
          part_depth=None, groove_scale=None, wave_w=None):
    """Cut the locks into grid G (rows, cols, 3) in place and return it.
    start/ramp: the grooves begin `start` m below the first row and reach
    full depth over `ramp` m. wave = (amplitude in locks, wavelength m).
    knob = (knob length m down the mass, ringlet length m below `knob[1]`...)
    groove_scale(s, j) -> extra per-vertex depth factor (optional)."""
    R, C = G.shape[:2]
    s = arc_rows(G)
    w = hk.smoothstep(start, start + ramp, s)
    u = np.broadcast_to(lock_coord(C, cpl, part)[None, :], (R, C)).copy()
    if tex == "wavy":
        amp, lam = wave
        # the same phase on every column: the grooves run as parallel S-curves
        shift = amp * cpl * np.sin(2 * np.pi * s / lam) * w
        if wave_w is not None:
            # no wave where the edge runs steeply across the columns (the
            # sides of the face): sliding there mixed rows of very different
            # heights into a jagged edge
            shift = shift * np.asarray(wave_w)[None, :]
        G[:] = slide_rows(G, shift, cyclic)
        s = arc_rows(G)
    n = grid_normals(G, head, cyclic)
    if tex == "curly" and knob is not None:
        klen = knob if np.isscalar(knob) else knob[0]
        v = s / klen
        if not np.isscalar(knob):
            # ringlets: below knob[1] the knobs stretch to knob[2] long
            k0, s_long, k1 = knob
            v = np.where(s < s_long, s / k0, s_long / k0 + (s - s_long) / k1)
        b = knob_field(u, v)
        depth = (knob_depth or groove) * (1.0 - b)
        # and a light lock groove so the knobs still read as rows of locks
        depth = depth * w
    else:
        depth = groove * groove_profile(u, flat) * w
    if groove_scale is not None:
        depth = depth * groove_scale(s, u)
    if part and part_depth:
        nl = C / cpl
        d = np.abs(((u + nl / 2) % nl) - nl / 2)        # lock units from the parting (front)
        pz = part_depth * np.exp(-(d / 0.3) ** 2) * hk.smoothstep(0.0, 0.03, s)
        depth = np.maximum(depth, pz)
    G -= n * depth[..., None]
    return G


# ---------------------------------------------------------------------------
# the mass
# ---------------------------------------------------------------------------
def columns(n_locks, cpl, dense=None):
    """Cyclic column azimuths, n_locks * cpl of them, evenly spaced (the lock
    grid must stay regular for the grooves to run clean)."""
    n = n_locks * cpl
    return 2 * np.pi * np.arange(n) / n


def tuck_paths(head, alphas, paths, slope, clear, extra=None, from_h=None):
    """Below the chin, hair falls IN toward the neck and shoulders by `slope`
    (m in per m down) instead of hanging plumb from the widest point of the
    head like a curtain (which read as a hood), never closer than `clear` to
    the body or what is worn under."""
    S, SN = head.no_arms()
    low = S[:, 1] < (head.y_chin if from_h is None else head.y(from_h)) + 0.02
    obst = S[low] + SN[low] * clear
    if extra is not None and len(extra):
        obst = np.vstack([obst, extra])
    y0 = head.y_chin + 0.01 if from_h is None else float(head.y(from_h))
    out = []
    for a, P in zip(alphas, paths):
        ry = head.to_ry(P, a)
        ob = head.wedge(obst, a, 6.0)
        r = ry[:, 0].copy()
        floor = np.zeros(len(r))
        below = ry[:, 1] < y0
        for i in np.nonzero(below)[0]:
            yi = ry[i, 1]
            q = ob[np.abs(ob[:, 1] - yi) < 0.008, 0]
            floor[i] = q.max() if len(q) else 0.0
            r[i] = r[i] - slope * (y0 - yi)
        # a little smoothing so the tuck curves, then never into the body
        for _ in range(3):
            r[1:-1] = np.where(below[1:-1], 0.5 * r[1:-1] + 0.25 * (r[:-2] + r[2:]), r[1:-1])
        r = np.where(below, np.maximum(r, floor), r)
        out.append(head.from_ry(np.c_[r, ry[:, 1]], a))
    return out


def tip_ends(y_end, u, tips, w=None):
    """Each lock ends in a blunt point: the lock centre hangs `tips` m lower
    than the groove on either side."""
    c = 1.0 - np.abs((u % 1.0) - 0.5) * 2.0       # 0 at a groove, 1 at a lock centre
    drop = tips * c ** 0.8
    if w is not None:
        drop = drop * w
    return y_end - drop


# ---------------------------------------------------------------------------
# CHUNKY LOCKS (the carved look, 2026-11-15): a hem is never one clean line
# and never a row of fine teeth. It breaks into a FEW big lobes of uneven
# width and length, each blunt at its point, a V between it and the next --
# the way a carver ends a fringe or a fall of hair. The pattern is seeded by
# the style AND the soul's `locks` variant (head_plan gives each soul one of
# LOCK_VARIANTS), so the same style ends differently head to head.
# ---------------------------------------------------------------------------
LOCK_VARIANTS = 8
LOCK_R = 0.09            # metres per radian round the head: a column's place along a hem
_LOCKS = {"seed": 0}


def set_locks(gid, params):
    """Called by the binding builders before a hair / beard module authors:
    seeds this piece's lock pattern from its id and its `locks` variant."""
    import zlib
    _LOCKS["seed"] = zlib.crc32(f"{gid}:{(params or {}).get('locks', 0)}".encode())


def lock_drop(pos, amp, widths=(0.03, 0.06), salt=0, period=None):
    """How far (m, >= 0) the hem drops below its line at each place `pos`
    (metres along the hem, one per column): big lobes `widths` wide, their
    points 0.45..1 x amp long (never two short ones side by side), 0 at the
    V between two. period: the hem's whole length when it closes on itself
    (the lobes then tile it exactly). salt: tells apart the hems of one piece."""
    pos = np.asarray(pos, float)
    if amp <= 0 or len(pos) == 0:
        return np.zeros(len(pos))
    rng = np.random.default_rng((_LOCKS["seed"] + 7919 * (salt + 1)) & 0xFFFFFFFF)
    lo, hi = widths
    span = float(period) if period else float(pos.max() - pos.min()) + 1e-9
    p0 = 0.0 if period else float(pos.min())
    n = max(1 if not period else 2, int(round(span / rng.uniform(lo, hi))))
    w = rng.uniform(lo, hi, n)
    w *= span / w.sum()
    cuts = p0 + np.concatenate([[0.0], np.cumsum(w)])
    if period:
        off = rng.uniform(0, w[0])
        x = (pos - off) % span
    else:
        x = np.clip(pos, cuts[0], cuts[-1] - 1e-9)
    k = np.clip(np.searchsorted(cuts, x, side="right") - 1, 0, n - 1)
    lam = rng.uniform(0.45, 1.0, n)
    o = int(rng.integers(2))
    lam[o::2] = np.maximum(lam[o::2], 0.8)
    skew = rng.uniform(0.35, 0.65, n)
    q = (x - cuts[k]) / w[k]
    side = np.where(q < skew[k], q / skew[k], (1.0 - q) / (1.0 - skew[k]))
    return amp * lam[k] * np.sin(0.5 * np.pi * np.clip(side, 0.0, 1.0)) ** 0.6


def finish(m, head, curl_r, curl_d, segs=3, which=None, to_skin=False):
    """Curl every free edge under (or the loops `which` picks): the edge of a
    carved mass shows its thickness, rounded back toward the head.
    to_skin: the curl's inner ring is carried in to ~1 mm off the skin, so a
    mass lifted off the skull meets it at its edge instead of hovering (user
    11-15: "some of the hair floats above the head", shorn_front)."""
    F = np.array(m.F)
    loops = base.boundary_loops(F)
    tree = None
    if to_skin:
        from scipy.spatial import cKDTree
        tree = cKDTree(head.S)
    for loop in loops:
        if which is not None and not which(m.V[loop]):
            continue
        r = curl_r(m.V[loop]) if callable(curl_r) else curl_r
        d = curl_d(m.V[loop]) if callable(curl_d) else curl_d
        inset = None
        if tree is not None:
            gap = tree.query(m.V[loop])[0]
            inset = np.maximum(np.asarray(r, float) * 2.0, gap - 0.0005)
            # a SQUARE step straight down to the skin (user 11-11), not tucked
            # back up under the mass: a tuck left a hollow under the hairline
            # that read as a gap, the cap hovering like a helmet (user 11-15)
            d = 0.0
        hk.curl(m, loop, r, d, segs=segs, F=F, inset=inset)
        F = np.array(m.F)
    return m


EDGE_TAPER_M = 0.02     # the band above a hug mass's edge where it thins to the head
EDGE_LIFT = 0.2         # its lift at the edge, as a share of its lift above the band


def _taper_to_skin(G, head, both=False):
    """Grid G (rows, cols, 3), rows running from the crown to the edge: pull
    the last EDGE_TAPER_M of each column toward the skin under it (and the
    first, `both`, when the first row is an edge too: a balding fringe's top,
    a tonsure's ring)."""
    from scipy.spatial import cKDTree
    R, C = G.shape[:2]
    P = G.reshape(-1, 3)
    _, idx = cKDTree(head.S).query(P)
    skin = head.S[idx].reshape(R, C, 3)
    s = arc_rows(G)                                   # arc length from the first row, per column
    from_end = s[-1:, :] - s                          # metres above the edge
    f = EDGE_LIFT + (1.0 - EDGE_LIFT) * hk.smoothstep(0.0, EDGE_TAPER_M, from_end)
    if both:
        f = np.minimum(f, EDGE_LIFT + (1.0 - EDGE_LIFT) * hk.smoothstep(0.0, EDGE_TAPER_M, s))
    return skin + (G - skin) * f[..., None]


def hug_mass(body, *, line, thick, n_locks=16, cpl=4, n_rows=12, groove=0.006, tex="straight",
             part=False, top=None, span=None, curl=(0.004, 0.008), wave=(0.4, 0.07),
             knob=None, knob_depth=None, flat=0.35, start=0.03, ramp=0.05, bias=1.0,
             part_depth=None, locks=0.014, lock_widths=(0.025, 0.05), locks_w=None):
    """A mass that follows the skull (shorn, cropped, a bowl, a tonsure, the
    balding fringe, the cap of a braided head). line(head, alphas) -> end
    heights (y); top(head, alphas) -> start heights (no pole) or None;
    span=(deg0, deg1): a partial grid (the balding horseshoe), else all round."""
    head = hk.Head(body)
    m = tailor.Mesh()
    cyclic = span is None
    if cyclic:
        alphas = columns(n_locks, cpl)
    else:
        alphas = np.radians(np.linspace(span[0], span[1], n_locks * cpl + 1))
    y_end = line(head, alphas)
    if locks:
        # the edge breaks into a few big lobes (lock_drop); locks_w(|azimuth| deg) -> where
        d = lock_drop(alphas * LOCK_R, locks, lock_widths, salt=11,
                      period=2 * np.pi * LOCK_R if cyclic else None)
        if locks_w is not None:
            d = d * locks_w(np.abs(np.degrees(np.angle(np.exp(1j * alphas)))))
        y_end = y_end - d
    y_top = None if top is None else top(head, alphas)
    G, _ = hairkit.hug_shell(head, alphas, y_end, thick, y_top=y_top, n_rows=n_rows,
                             bias=bias, cyclic=cyclic)
    if top is None:
        G[0] = G[0].mean(0)
    # THE HAIR COMES DOWN TO THE HEAD AT ITS EDGES (user 11-15: "some of the
    # hair floats above the head ... you just made the hair thicker rather
    # than bringing it closer"): over the last EDGE_TAPER_M before the
    # hairline / temples / nape the mass thins to EDGE_LIFT of its lift, as
    # real hair thins at its hairline; the crown keeps its body (user 11-11).
    G[:] = _taper_to_skin(G, head, both=top is not None)
    carve(G, head, cpl, groove, tex, part=part, cyclic=cyclic, wave=wave, knob=knob,
          knob_depth=knob_depth, flat=flat, start=start if top is None else 0.0,
          ramp=ramp, part_depth=part_depth)
    zones = np.full(G.shape[:2], Z_SCALP)
    hk.grid_mesh(m, G, zones, pole=top is None and cyclic, cyclic=cyclic,
                 outward=hk.out_from(head.C))
    finish(m, head, curl[0], curl[1], to_skin=True)
    return m.arrays()


def fall_mass(body, *, length, thick, n_locks=14, cpl=4, n_rows=16, groove=0.008,
              tex="straight", part=False, clear=0.014, land=None, tips=0.0, tips_from=None,
              curl=(0.007, 0.012), wave=(0.4, 0.08), knob=None, knob_depth=None, flat=0.35,
              start=0.03, ramp=0.06, front_spare=None, zone_fn=None, part_depth=None,
              extra=None, tuck=0.0, tuck_from=None, wave_spare=(55.0, 85.0), on=None):
    """A mass that falls from the crown (a bob, shoulder and long hair).
    length(head, alphas) -> end heights; land(alphas) -> columns that stop on
    the shoulder; tips: lock points (m); front_spare=(deg0, deg1): the fringe
    columns in front of deg0 keep a level edge (no points); on: fall_grid."""
    head, G, alphas, deg = fall_grid(body, length=length, thick=thick, n_locks=n_locks, cpl=cpl,
                                     n_rows=n_rows, groove=groove, part=part, clear=clear,
                                     land=land, tips=tips, front_spare=front_spare, extra=extra,
                                     tuck=tuck, tuck_from=tuck_from, on=on)
    m = tailor.Mesh()
    carve(G, head, cpl, groove, tex, part=part, cyclic=True, wave=wave, knob=knob,
          knob_depth=knob_depth, flat=flat, start=start, ramp=ramp, part_depth=part_depth,
          wave_w=hk.smoothstep(wave_spare[0], wave_spare[1], deg) if wave_spare else None)
    y = G[..., 1]
    if zone_fn is not None:
        zones = zone_fn(head, G)
    else:
        zones = np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    finish(m, head, curl[0], curl[1])
    return m.arrays()


def coif_edge_y(head, P):
    """Height of a coif's edge (coverkit.COIF_EDGE) at each point's azimuth."""
    from .coverkit import COIF_EDGE
    P = np.asarray(P, float)
    a = np.arctan2(P[..., 0] - head.axis[0], P[..., 2] - head.axis[1])
    return head.y(hk.knots(a.ravel(), COIF_EDGE)).reshape(a.shape)


def thin_under_coif(thick, keep=0.0045):
    """A style's thickness, but `keep` (thinner than a coif) over the skull
    where a coif covers it, growing to the style's own over the 6 head-%
    below the coif's edge."""
    from .coverkit import COIF_EDGE

    def t(h, a):
        e = hk.knots(np.array([a]), COIF_EDGE)[0]
        return keep + (thick(h, a) - keep) * hk.smoothstep(e, e - 0.06, h)
    return t


def fall_under_coif(body, *, length, thick, cpl=4, groove=0.011, tex="straight", wave=(0.25, 0.10),
                    curl=(0.008, 0.014), sides=(40.0, 100.0), **kw):
    """A falling style (a bob) as it shows under a COIF: the style's own
    carved mass, thin over the skull inside the coif and its own thickness
    from under the coif's edge down -- so its fringe, the hair beside the
    cheeks and the ends at the nape are the style's own carved edge -- and
    everything the coif covers left out."""
    from .coverkit import COIF_EDGE

    def length_c(hd, al):
        # beside the cheeks (`sides`) the coif, tied under the chin, covers
        # the hair: those columns end inside it, eased in over 14 degrees so
        # the hair's edge runs clean (dropping faces there left a saw edge)
        y = length(hd, al)
        if sides is None:
            return y
        d = np.abs(np.degrees(np.angle(np.exp(1j * np.asarray(al)))))
        w = hk.smoothstep(sides[0] - 14.0, sides[0], d) * hk.smoothstep(sides[1] + 14.0, sides[1], d)
        e = hd.y(hk.knots(al, COIF_EDGE)) + 0.03
        return y * (1 - w) + np.maximum(y, e) * w
    head, G, alphas, deg = fall_grid(body, length=length_c, thick=thin_under_coif(thick), cpl=cpl,
                                     groove=groove, **kw)
    G0 = G.copy()
    carve(G, head, cpl, groove, tex, cyclic=True, wave=wave, start=0.035, ramp=0.06,
          wave_w=hk.smoothstep(55.0, 85.0, deg))
    inside = G0[..., 1] > coif_edge_y(head, G0) + 0.004
    G[inside] = G0[inside]
    # the fringe's free edge uncut (calm_hem)
    calm_hem(G, G0, np.nonzero(deg < 40.0)[0], G.shape[0] - 1)
    m = tailor.Mesh()
    y = G[..., 1]
    zones = np.where(y > head.y_chin - 0.02, Z_SCALP, np.where(y > head.y_neck - 0.03, Z_FALL, Z_BACK))
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    drop_under_coif(m, head)
    inner = lambda P: P[:, 1] > coif_edge_y(head, P) - 0.002
    finish(m, head, lambda P: np.where(inner(P), 0.002, curl[0]),
           lambda P: np.where(inner(P), 0.003, curl[1]), segs=2)
    return m.arrays()


def hat_band(hid):
    """The band knots (azimuth deg, head-%) of a brimmed hat module: where
    its crown meets the head (straw_hat / bycocket / feather_hat / kam_hat
    BAND_H)."""
    import importlib
    return importlib.import_module(f".{hid}", __package__).BAND_H


def keep_no_bowties(F, keep):
    """NO BOWTIES: dropping faces (a cut under a hat or a coif) can leave two
    kept faces meeting at one vertex only, a vertex with two boundary edges
    leaving it -- base.boundary_loops then walked a loop that never returned
    to its start and grew without end (measured: a worker at 45 GB under a
    hat, 11-15; at 69 GB under a coif, 12-09, a rolled bob's locks 0 and 3).
    Give back the dropped faces round any such vertex until none is left.
    Only ever adds faces; `keep` comes back unchanged where there is none.
    F (n, 3) int, keep (n,) bool -> keep."""
    F = np.asarray(F, np.int64)
    keep = np.asarray(keep, bool).copy()
    n_v = int(F.max()) + 1 if len(F) else 0
    for _ in range(32):
        K = F[keep]
        e = np.concatenate([K[:, [0, 1]], K[:, [1, 2]], K[:, [2, 0]]])
        _, inv, cnt = np.unique(np.sort(e, axis=1), axis=0, return_inverse=True, return_counts=True)
        b = e[cnt[inv.ravel()] == 1]
        out_deg = np.bincount(b[:, 0], minlength=n_v)
        bad = out_deg > 1
        if not bad.any():
            break
        keep |= bad[F].any(axis=1)
    return keep


def cut_under_hat(arr, body, band, below=0.012, press=None):
    """A style's OWN mass under a brimmed hat (2026-11-15, bug
    20261115-000456: "too much of the hair is cut from under the hat, leaving
    the scalp visible"). The coif's cut (the `under: coif` variant) left only
    what shows below a COIF's edge -- which runs down over the ears to the
    jaw and the nape -- so under a straw hat, whose crown stops at the brow
    band, the temples, the sides and the back of the head between the band
    and that low edge were bare scalp. Here the whole style is built and only
    the faces inside the crown are dropped: every corner above the band less
    `below` (the brim hides the cut).
    press (m, or None = as before; 2026-12-10 lane H2): the corners kept INSIDE the crown (of a
    face that reaches below it) are drawn in to no more than `press` off the skin, so a long face
    of a thick mass reaching from below the band up into the crown cannot stand out through the
    hat's crown wall (measured: 3-7 mm through a bycocket at the temples)."""
    head = hk.Head(body)
    V = np.asarray(arr["V"])
    F = np.asarray(arr["F"], np.int64)
    a = np.arctan2(V[:, 0] - head.axis[0], V[:, 2] - head.axis[1])
    inside = V[:, 1] > head.y(hk.knots(a, band)) - below
    keep = keep_no_bowties(F, ~inside[F].all(axis=1))
    if press is not None:
        from scipy.spatial import cKDTree
        up = np.zeros(len(V), bool)
        up[F[keep].ravel()] = True
        up &= inside
        if up.any():
            d, j = cKDTree(head.S).query(V[up])
            V = V.copy()
            V[up] = head.S[j] + (V[up] - head.S[j]) * np.minimum(1.0, press / np.maximum(d, 1e-9))[:, None]
            arr = dict(arr, V=V)
    F = F[keep]
    used = np.zeros(len(V), bool)
    used[F.ravel()] = True
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(used.sum())
    out = {}
    for k, v in arr.items():
        if k == "F":
            continue
        if isinstance(v, np.ndarray) and v.ndim >= 1 and len(v) == len(V):
            v = v[used]
            if k == "rim_src":
                v = np.where(v >= 0, remap[np.maximum(v, 0)], -1)
        out[k] = v
    out["F"] = remap[F]
    return out


def drop_under_coif(m, head, depth=0.015, sides=None):
    """Drop the faces a coif covers (every corner `depth` or more inside its
    edge) and the vertices left unused. sides=(deg0, deg1): and the hair
    beside the cheeks between those azimuths (the coif is tied under the
    chin over it: grey hair framing an old knight's face with his beard read
    as a hood)."""
    from .coverkit import compact
    F = np.array(m.F)
    deep = m.V[:, 1] > coif_edge_y(head, m.V) + depth
    drop = deep[F].all(axis=1)
    if sides is not None:
        c = m.V[F].mean(1)
        a = np.abs(np.degrees(np.arctan2(c[:, 0] - head.axis[0], c[:, 2] - head.axis[1])))
        drop |= (a > sides[0]) & (a < sides[1])
    m.F = [tuple(f) for f in F[keep_no_bowties(F, ~drop)]]
    compact(m)
    return m


def fall_grid(body, *, length, thick, n_locks=14, cpl=4, n_rows=16, groove=0.008, part=False,
              clear=0.014, land=None, tips=0.0, front_spare=None, extra=None, tuck=0.0,
              tuck_from=None, on=None):
    """fall_mass's grid before any carving: (head, G (rows, cols, 3) with
    row 0 the crown, alphas, |azimuth| in degrees). knobkit cuts curly hair
    from it. on: the wardrobe pieces it lies on (with the default `extra`)."""
    head = hk.Head(body)
    alphas = columns(n_locks, cpl)
    u = lock_coord(len(alphas), cpl, part)
    y_end = length(head, alphas)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))
    if tips:
        w = np.ones(len(alphas))
        if front_spare is not None:
            w = hk.smoothstep(front_spare[0], front_spare[1], deg)
        # (was tip_ends: a point per lock, a row of fine teeth) a few big lobes
        y_end = y_end - w * lock_drop(alphas * LOCK_R, max(2.4 * tips, 0.022), (0.035, 0.07), salt=12,
                                      period=2 * np.pi * LOCK_R)
    lm = land(alphas) if land is not None else None
    if extra is None:
        # what is worn under: the hair hangs clear of the loosest tunic by
        # more than its grooves are deep, so the fit's layer push (which
        # would fill a groove lying within its gap) has nothing to do on the
        # neutral
        # (below the collar only: a neckline lifted that far stood a bob's
        # ends out from the neck like a cone -- the fit's layer push sees to
        # the collar)
        # (the garments as the FIT leaves them: hung and spanned, a tunic's
        # back stands further out than its binding's shape, and a shoulder
        # bob's ends cut on the binding lay inside it -- the cote's back
        # showed through them)
        extra = surface_samples_under(body, head.y_hip, lift=0.010 + 0.6 * groove, fitted=True)
        extra = extra[extra[:, 1] < head.y_neck - 0.035]
        if hk.ship_head() is not None:
            # ... but BEHIND the neck the collar's raised band counts, lifted
            # less (the fit clears the lower layers without their rolled
            # edges, so a bob's ends cut inside the band kept it showing
            # through them)
            band = surface_samples_under(body, head.y_neck - 0.035, lift=0.007, fitted=True)
            band = band[band[:, 2] < head.axis[1] - 0.03]
            extra = np.vstack([extra, band])
        # and never the sleeves (the A-pose holds them out)
        x_sh = abs(float(body.joint("upperarm.L")[0]))
        extra = extra[(np.abs(extra[:, 0]) < x_sh - 0.01) | (extra[:, 1] > head.y_shoulder + 0.03)]
        if on:
            # 2026-12-10 lane H1: and the wardrobe pieces it lies ON (head_plan.HAIR_ON: a fur
            # collar, a mantle's fur, plate's gorget), whole, as longkit.obstacles takes them
            from .coverkit import worn_points
            W = worn_points(body, on, 0.010 + 0.6 * groove)
            W = W[(W[:, 1] > head.y_hip) & ((np.abs(W[:, 0]) < x_sh - 0.01) | (W[:, 1] > head.y_shoulder + 0.03))]
            extra = np.vstack([extra, W])
    paths, y_end = hairkit.fall_paths(head, alphas, y_end, thick, clear=clear, land=lm,
                                      extra=extra)
    if tuck:
        paths = tuck_paths(head, alphas, paths, tuck, clear, extra, from_h=tuck_from)
    b = np.array([hk.arc_at_y(P, y) for P, y in zip(paths, y_end)])
    G = hk.sample_grid(paths, np.zeros(len(paths)), b, n_rows, bias=1.0)
    G[0] = G[0].mean(0)
    return head, G, alphas, deg


# ---------------------------------------------------------------------------
# hairlines (h by |azimuth|, the ship head: menton 0, crown 1; the ear sits at
# about 100 degrees, h 0.30 - 0.57)
# ---------------------------------------------------------------------------
# a close crop: the forehead, the temple recess, a short sideburn in front of
# the ear, up over it, down behind it to the nape
HAIRLINE = [(0, 0.80), (24, 0.79), (40, 0.75), (56, 0.64), (68, 0.53), (76, 0.44), (82, 0.40),
            (90, 0.50), (98, 0.60), (110, 0.61), (120, 0.52), (130, 0.38), (148, 0.22),
            (165, 0.16), (180, 0.15)]


def line_fn(knots):
    return lambda head, alphas: head.y(hk.knots(alphas, knots))


def surface_samples_under(body, y_min, lift=0.008, fitted=False):
    """The body and the garments a hanging piece must clear (on the neutral);
    fitted: as the ship bake's fit leaves them (coverkit.under_points_fitted)."""
    from .coverkit import under_points, under_points_fitted
    if fitted and hk.ship_head() is not None:
        return under_points_fitted(body, lift, y_min=y_min)
    return under_points(body, lift, y_min=y_min)


# ---------------------------------------------------------------------------
# plaits: a chain of alternating lobes, carved (each lobe a half-ovoid, open
# on the side that lies against the body: a closed lobe's hidden back face
# made the fit's skin push drive it into the body)
# ---------------------------------------------------------------------------
def half_ovoid(m, c, a1, a2, a3, nu=7, nv=4, zone=Z_BACK, back=105.0, trim=0.0):
    """Ovoid centred c with semi-axes a1 (along), a2 (across), a3 (out of the
    body); its back (-a3) beyond `back` degrees from the front pole is open.
    trim=1: a TRIM piece (a ribbon: COLOR_0.B = 0.5, painted extras.trim_hex)."""
    tht = np.radians(np.linspace(0.0, back, nv + 1))[1:]
    ph = 2 * np.pi * np.arange(nu) / nu
    pole = m.add((c + a3)[None], zone, trim=trim)[0]
    rings = []
    for t in tht:
        P = c + np.cos(t) * a3 + np.sin(t) * (np.cos(ph)[:, None] * a1 + np.sin(ph)[:, None] * a2)
        rings.append(m.add(P, zone, trim=trim))
    F = [(pole, rings[0][i], rings[0][(i + 1) % nu]) for i in range(nu)]
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for i in range(nu):
            i2 = (i + 1) % nu
            F += [(r0[i], r1[i], r1[i2]), (r0[i], r1[i2], r0[i2])]
    F = np.array(F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    if ((V[F].mean(1) - c) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    m.faces(F)


def merge(*arrs):
    """Several authored pieces (Mesh.arrays() dicts) as one."""
    V, F, Z, R, T = [], [], [], [], []
    off = 0
    for a in arrs:
        V.append(a["V"])
        F.append(np.asarray(a["F"], np.int64).reshape(-1, 3) + off)
        Z.append(a["zone"])
        rs = a["rim_src"]
        R.append(np.where(rs >= 0, rs + off, -1))
        t = a.get("trim")
        T.append(np.zeros(len(a["V"])) if t is None or len(t) != len(a["V"]) else np.asarray(t, float))
        off += len(a["V"])
    return dict(V=np.vstack(V), F=np.vstack(F), zone=np.concatenate(Z), rim_src=np.concatenate(R),
                trim=np.concatenate(T))


def resample(P, n):
    L = hk.arc(P)
    return hk.at_arc(P, np.linspace(0, L[-1], n))


def smooth_path(ctrl, n=60):
    """Catmull-Rom through control points, resampled evenly."""
    ctrl = np.asarray(ctrl, float)
    Q = np.vstack([2 * ctrl[0] - ctrl[1], ctrl, 2 * ctrl[-1] - ctrl[-2]])
    pts = []
    for i in range(1, len(Q) - 2):
        p0, p1, p2, p3 = Q[i - 1], Q[i], Q[i + 1], Q[i + 2]
        for t in np.linspace(0, 1, 12, endpoint=False):
            t2, t3 = t * t, t * t * t
            pts.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
                              + (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    pts.append(ctrl[-1])
    return resample(np.array(pts), n)


def plait(m, path, out_dir, r0, r1, n_lobes, zone=Z_BACK, tuft=True, ribbon=False, scalp_above=None):
    """A plait along `path` (top to end), lying on the surface whose outward
    direction at each point is out_dir (n, 3). Lobes alternate left/right and
    slant like the strands of a three-strand plait; a tuft at the end.
    ribbon: a ribbon plaited in -- every third lobe, and the tie at the end,
    is TRIM (painted extras.trim_hex).
    scalp_above: lobes centred above this height lie on the cap: Z_SCALP (bound
    to the head, never settled), the rest `zone`."""
    path = resample(np.asarray(path, float), 4 * n_lobes + 1)
    T = np.gradient(path, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    od = np.asarray(out_dir, float)
    if od.ndim == 1:
        od = np.repeat(od[None], len(path), 0)
    elif len(od) != len(path):
        od = resample(od, len(path))
    od = od - (od * T).sum(1, keepdims=True) * T
    od /= np.linalg.norm(od, axis=1, keepdims=True)
    S = np.cross(T, od)
    seg = hk.arc(path)[-1] / n_lobes
    for k in range(n_lobes):
        i = 4 * k + 2
        f = k / max(n_lobes - 1, 1)
        r = r0 + (r1 - r0) * f
        sgn = 1.0 if k % 2 == 0 else -1.0
        ang = np.radians(32.0) * sgn
        ax = np.cos(ang) * T[i] + np.sin(ang) * S[i]
        ac = np.cos(ang) * S[i] - np.sin(ang) * T[i]
        c = path[i] + S[i] * sgn * 0.30 * r
        rib = 1.0 if ribbon and k % 3 == 1 else 0.0
        z = Z_SCALP if scalp_above is not None and c[1] > scalp_above else zone
        half_ovoid(m, c, ax * 0.78 * seg, ac * 0.80 * r, od[i] * (0.85 + 0.06 * rib) * r, zone=z,
                   trim=rib)
    if tuft:
        # the tied end: a short flared tuft past the last lobe (and its tie)
        p, t, o = path[-1], T[-1], od[-1]
        s = np.cross(t, o)
        half_ovoid(m, p + t * 0.6 * r1, t * 1.4 * r1 * 1.6, s * 1.05 * r1, o * 0.8 * r1, nu=7, nv=3, zone=zone)
        if ribbon:
            half_ovoid(m, p - t * 0.15 * r1, t * 0.45 * r1, s * 0.95 * r1, o * 0.95 * r1, nu=7, nv=2,
                       zone=zone, trim=1.0)
    return m


# ---------------------------------------------------------------------------
# the fit
# ---------------------------------------------------------------------------
_NEUTRAL = {}


def _neutral():
    if "n" not in _NEUTRAL:
        _NEUTRAL["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL["n"]


def untension(P, b, body):
    """post_fit for carved hair: take fit.tension's push back out (it fills
    hollows in cloth on the body -- here, the grooves). The same function on
    the same input, subtracted; a framework without it (or the LOD bake) is
    left alone."""
    from . import fit as gfit
    if getattr(body, "mesh", "lod") == "lod" or not hasattr(gfit, "tension"):
        return P
    try:
        neutral = _neutral()
        P0 = base.apply_binding(b, body, neutral)
        P0 = gfit.post_smooth(P0, b, getattr(body, "smooth_scale", 1.0))
        T = gfit.tension(P0, b)
    except Exception:          # a reshaped framework: keep its fit as it is
        return P
    return P - (T - P0)


def refit(P, b, body, lower):
    """fit_over for carved hair (runs after post_fit, with the fitted layers
    under it): take tension back out, then clear the skin and the garments
    under it again exactly as fit.fit does (the layer push limited to
    LAYER_REACH, the lower layers handed over without their rolled edges --
    the rim trap). Taking tension out after the layer push alone pulled a
    long panel of hair back through the tunic it lies on."""
    from . import fit as gfit
    P = untension(P, b, body)
    return clear_again(P, b, body, lower)


def clear_again(P, b, body, lower):
    """The skin and layer clearance of fit.fit, run again after untension on
    the framework's own terms, with the lower layers WITHOUT their rolled
    edges (the rim trap)."""
    from . import fit as gfit
    if getattr(body, "mesh", "lod") == "lod":
        return P
    try:
        surf = b["mode"] == 0
        P[surf] = tailor.push_out(P[surf], body, gfit.SKIN_GAP)
        try:
            from .cut import RIM_CLEAR
        except Exception:
            RIM_CLEAR = 0.025
        low = [dict(p, indices=p["indices"][(gfit._boundary_distance(p["positions"], p["indices"])
                                             > RIM_CLEAR)[p["indices"]].all(axis=1)])
               for p in lower if len(p["indices"])]
        low = [p for p in low if len(p["indices"])]
        if b["meta"].get("slot") == "hair":
            P = settle(P, b, body, [p for p in lower if len(p["indices"])])
        if low:
            uV = np.concatenate([p["positions"] for p in low])
            offs = np.cumsum([0] + [len(p["positions"]) for p in low])
            uF = np.concatenate([p["indices"] + o for p, o in zip(low, offs[:-1])])
            P = gfit.resolve_layers(P, b["faces"], uV, uF, reach=0.03)
            P = gfit.reverse_push(P, b["faces"], gfit.surface_samples(uV, uF), gfit.LAYER_GAP,
                                  b["rim_src"], max_out=0.03)
    except Exception as e:          # a reshaped framework: say so, keep the fit
        print(f"  [hairmass.clear_again skipped on {b['meta']['id']}: {e!r}]")
    return P


# Hanging hair RESTS on what it hangs over (bug batch 11-15: "hair floats above the body like it is
# suspended by magnets"). Long hair, plaits and the hanks are authored on the neutral over the
# loosest of coverkit.UNDER (a wide ankle cote, fitted, lifted 1.7 cm) and keep that offset from
# the BODY on every soul; the fit then only ever pushes hair OUT of the clothes actually worn. Over
# a slimmer gown the innermost hair stood 3-5 cm off the back and the chest (measured on the 11-15
# souls: p50 2.9-4.9 cm, up to 10 cm). Here the hanging zones are drawn back in, the mass moving as
# one (every vertex by the least gap within SETTLE_CELL of it, so its carved thickness is kept),
# until its inner face lies SETTLE_GAP off the cloth or skin under it; eased in below where it
# leaves the head (SETTLE_FADE) so the fall from the scalp is untouched. Only with the soul's own
# lower layers in hand (the head pass), never against the bare skin.
SETTLE_GAP = 0.008       # = fit.LAYER_GAP: the layer push then leaves it where it is
SETTLE_CELL = 0.02
SETTLE_FADE = 0.08
SETTLE_MAX = 0.08


def settle(P, b, body, lower):
    zone = np.asarray(b.get("zone", ()))
    if not len(lower) or len(zone) != len(P):
        return P
    hang = np.isin(zone, (Z_BACK, Z_CHEST))
    if not hang.any():
        return P
    H = np.nonzero(hang)[0]
    Q = P[H]
    reg = body.region(list(base.TORSO) + list(base.NECK))
    srcs = [(body.V, body.F[reg[body.F].all(axis=1)])] + [(p["positions"], p["indices"]) for p in lower]
    best = np.full(len(Q), np.inf)
    near = Q.copy()
    for V, F in srcs:
        if not len(F):
            continue
        _, _, q, d = base.closest_points(Q, V, F)
        k = d < best
        best[k], near[k] = d[k], q[k]
    u = near - Q
    u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-9)
    # per vertex: the least gap of the mass in its neighbourhood on the same side, and its direction
    dx = np.abs(Q[:, None, 0] - Q[None, :, 0]) < SETTLE_CELL
    dy = np.abs(Q[:, None, 1] - Q[None, :, 1]) < SETTLE_CELL
    same = (u @ u.T) > 0.5
    nb = dx & dy & same
    gap = np.where(nb, best[None, :], np.inf)
    j = gap.argmin(axis=1)
    m = gap[np.arange(len(Q)), j]
    s = np.clip(m - SETTLE_GAP, 0.0, SETTLE_MAX)
    # eased in from the top of each hanging zone
    y_top = np.array([Q[zone[H] == zone[h], 1].max() for h in H])
    s = s * hk.smoothstep(y_top, y_top - SETTLE_FADE, Q[:, 1])
    D = np.zeros_like(P)
    D[H] = s[:, None] * u[j]
    D = base.laplacian_smooth(D, b["faces"], hang, iters=3)
    # never further than the gap there allows (smoothing must not carry a vertex into the cloth)
    lim = np.zeros(len(P))
    lim[H] = np.clip(m - SETTLE_GAP, 0.0, SETTLE_MAX)
    n = np.linalg.norm(D, axis=1)
    D *= np.minimum(1.0, lim / np.maximum(n, 1e-9))[:, None]
    return P + D
