"""Shared cutting and sewing for garment modules: the pieces a garment is made
of, authored on the NEUTRAL body in its rest pose (glTF frame, +Y up, +Z
forward). Each returns plain arrays; a garment module strings them together.

  bodice()   the fitted/loose upper garment: the body's own torso+arm faces,
             lifted off the skin by an ease, smoothed so the cloth bridges the
             body's detail, cut at the neck, the wrists and a hip line.
  skirt()    rings from a boundary loop down to a hem height; each column's
             profile is the outer convex hull of the body under it (so it
             clears belly, seat and legs) plus a flare, with soft flutes.
  cape()     an open grid from a neckline, over the shoulders, down to a hem:
             per column the same hull drape, but in the arms-down pose.
  lip()      a rolled edge -- visible thickness at every free edge.
"""
from __future__ import annotations

import numpy as np

from . import base
from .base import Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF, Z_CAPE, Z_EDGE


class Mesh:
    def __init__(self):
        self.V = np.zeros((0, 3))
        self.F = []
        self.zone = np.zeros(0, np.int64)
        self.rim_src = np.zeros(0, np.int64)     # -1, or the edge vertex a lip vertex rolls from
        self.trim = np.zeros(0)                  # 1 = a TRIM band vertex (COLOR_0.B = 0.5, extras.trim_hex)

    def add(self, P, zone, src=None, trim=0.0):
        s = len(self.V)
        self.V = np.vstack([self.V, np.asarray(P, float)])
        self.zone = np.r_[self.zone, np.full(len(P), zone, np.int64)]
        self.rim_src = np.r_[self.rim_src, np.full(len(P), -1, np.int64) if src is None
                             else np.asarray(src, np.int64)]
        if len(self.trim) != s:
            # a caller compacted V/zone/rim_src without the trim column (no trim there)
            self.trim = np.zeros(s)
        self.trim = np.r_[self.trim, np.full(len(P), float(trim))]
        return np.arange(s, s + len(P))

    def faces(self, f):
        self.F += [tuple(map(int, x)) for x in f]

    def arrays(self):
        trim = self.trim if len(self.trim) == len(self.V) else np.zeros(len(self.V))
        return dict(V=self.V, F=np.array(self.F, np.int64), zone=self.zone, rim_src=self.rim_src,
                    trim=trim)


# ---------------------------------------------------------------------------
# loops
# ---------------------------------------------------------------------------
def arc_azimuths(P, centre):
    """Monotonic azimuths (from +Z toward +X) for an ordered loop, by arc
    length, rotated to agree with the raw angles (see faceless.loop_azimuths:
    segmentation-cut loops double back in plan, raw angles fold)."""
    raw = np.unwrap(np.arctan2(P[:, 0] - centre[0], P[:, 2] - centre[2]))
    sign = -1.0 if raw[-1] < raw[0] else 1.0
    seg = np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1)
    s = np.r_[0.0, np.cumsum(seg)[:-1]] / seg.sum()
    base_ = sign * 2 * np.pi * s
    return base_ + np.angle(np.mean(np.exp(1j * (raw - base_))))


def edge_directions(V, F, loop):
    """For each loop vertex: e = the surface direction pointing OFF the edge
    (away from the garment), n = the garment normal there."""
    E = base.mesh_edges(F)
    nb = [[] for _ in range(len(V))]
    for a, b in E:
        nb[a].append(b)
        nb[b].append(a)
    on_loop = np.zeros(len(V), bool)
    on_loop[loop] = True
    N = base.vertex_normals(V, F)
    e = np.zeros((len(loop), 3))
    for i, v in enumerate(loop):
        inner = [q for q in nb[v] if not on_loop[q]]
        if inner:
            d = V[v] - V[inner].mean(0)
        else:
            d = np.zeros(3)
        d -= (d @ N[v]) * N[v]
        e[i] = d / max(np.linalg.norm(d), 1e-9)
    # smooth along the loop so the rolled edge runs evenly
    for _ in range(3):
        e = 0.5 * e + 0.25 * (np.roll(e, 1, axis=0) + np.roll(e, -1, axis=0))
    n = N[loop].copy()
    for _ in range(2):
        n = 0.5 * n + 0.25 * (np.roll(n, 1, axis=0) + np.roll(n, -1, axis=0))
    e -= (e * n).sum(1, keepdims=True) * n
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    return e, n


def lip(m: Mesh, loop, e, n, zone, roll=0.005, depth=0.012):
    """Roll the free edge over: out and past the edge, round, then back inside.
    Gives every hem, cuff and neckline a visible thickness."""
    P = m.V[loop]
    zl = m.zone[loop].copy()
    r1 = m.add(P + e * roll * 1.1 - n * roll * 0.3, 0, src=loop)
    r2 = m.add(P - e * depth - n * roll * 1.4, 0, src=loop)
    for r in (r1, r2):
        # zone=None: each lip vertex binds like the edge vertex it rolls from
        m.zone[r] = zl if zone is None else zone
    m.faces(base.strip(loop, r1))
    m.faces(base.strip(r1, r2))
    return r2


def edge_band(m: Mesh, loop, e, n, zone, width=0.022, proud=0.004, roll=0.004, depth=0.012,
              trim=True, smooth=6):
    """A carved, raised edge: the free edge carries on past the cut line as a
    BAND `width` wide standing `proud` of the cloth -- a step up at the cut
    line, the band, a rounded outer edge, then turned back underneath -- so a
    hem, cuff or neckline reads as a thick carved layer, not a knife edge
    (tailor.lip's 5 mm roll is invisible at game distance). The band's four
    rings are TRIM vertices (COLOR_0.B = 0.5, painted extras.trim_hex) unless
    trim=False. It lies BEYOND the cut, never over the cloth: a band laid on
    the cloth was buried wherever a soul's fit lifted the cloth under it.
    Every band vertex binds like (and is pinned with) the edge vertex it
    grows from (rim_src). Returns the new open edge (the underside ring)."""
    P = m.V[loop]
    zl = m.zone[loop].copy()
    t = 1.0 if trim else 0.0
    # a band is wider than a roll: its direction must run evenly along the
    # edge, or an irregular clipped opening (the sideless surcoat's) gives a
    # ragged band
    e, n = np.array(e, float), np.array(n, float)
    for _ in range(smooth):
        e = 0.5 * e + 0.25 * (np.roll(e, 1, axis=0) + np.roll(e, -1, axis=0))
        n = 0.5 * n + 0.25 * (np.roll(n, 1, axis=0) + np.roll(n, -1, axis=0))
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    e -= (e * n).sum(1, keepdims=True) * n
    e /= np.maximum(np.linalg.norm(e, axis=1, keepdims=True), 1e-9)
    rings = []
    for off in (n * proud + e * 0.25 * proud,                  # the step up
                e * width + n * proud,                         # the band
                e * (width + 0.8 * roll) + n * (0.25 * proud),  # its rounded outer edge
                e * (width - depth) - n * roll):               # turned back underneath
        r = m.add(P + off, 0, src=loop, trim=t)
        m.zone[r] = zl if zone is None else zone
        rings.append(r)
    prev = loop
    for r in rings:
        m.faces(base.strip(prev, r))
        prev = r
    return rings[-1]


# ---------------------------------------------------------------------------
# the bodice
# ---------------------------------------------------------------------------
def bodice(body, hip_y, ease, smooth_iters=8, neck_cut=0.3, wrist_margin=0.01, min_gap=0.004):
    """ease(Vbody, idx) -> per-vertex offset (m) along the body normal.
    Returns (Mesh, loops dict: neck, wrist_L, wrist_R, hip)."""
    V, F = body.V, body.F
    from .cut import above_with_arms        # (+ the hanging arms: relaxed rest)
    keep = above_with_arms(body, hip_y) & (body.weight("neck", "head") < neck_cut)
    # the wrist cut is geometric: past the wrist joint along the forearm. By
    # weight it fell a hand's breadth short (the relaxed weights spread `hand`
    # up the forearm)
    for side, sgn in (("L", 1), ("R", -1)):
        el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
        d = wr - el
        t = ((V - el) @ d) / (d @ d)
        keep &= ~((np.sign(V[:, 0]) == sgn) & (t > 1.0 - wrist_margin / np.linalg.norm(d)))
    fk = keep[F].all(axis=1)
    used = np.unique(F[fk])
    remap = -np.ones(len(V), np.int64)
    remap[used] = np.arange(len(used))
    Fs = remap[F[fk]]
    # the armpit crease of a hanging arm (cut.crease_weight, Lane T): close on
    # its own skin and held through the smoothing; zero on an A-pose rest
    from .cut import crease_weight, crease_ease
    crease = crease_weight(body)[used]
    P = V[used] + crease_ease(ease(V[used], used), crease)[:, None] * body.N[used]
    loops = base.boundary_loops(Fs)
    if len(loops) != 4:
        # stray single-face holes are sealed by keeping only the four longest
        loops = sorted(loops, key=len, reverse=True)[:4]
    cen = [P[l].mean(0) for l in loops]
    # the wrists are the two loops furthest out to the sides (with the arms
    # hanging in the rest pose they lie BELOW the hip line); of the others
    # the neck is the higher
    side = np.argsort([-abs(c[0]) for c in cen])
    wi, rest = list(side[:2]), sorted(side[2:], key=lambda k: cen[k][1])
    hip = loops[rest[0]]
    neck = loops[rest[-1]]
    wr_L = loops[wi[0]] if cen[wi[0]][0] > 0 else loops[wi[1]]
    wr_R = loops[wi[1]] if cen[wi[0]][0] > 0 else loops[wi[0]]
    loopd = {"neck": neck, "wrist_L": wr_L, "wrist_R": wr_R, "hip": hip}
    # smooth: the cloth bridges navel, nipples and the LOD's facets
    on_loop = np.zeros(len(P), bool)
    for l in loopd.values():
        on_loop[l] = True
    held = (~on_loop) * (1.0 - crease)              # smoothing weight: 0 = held
    P = base.laplacian_smooth(P, Fs, held, iters=body.iters(smooth_iters) if hasattr(body, "iters") else smooth_iters)
    for k, l in loopd.items():
        # wrists to a clean ellipse (keep 2): a jagged cut there rolled into
        # spikes that read as dagged sleeves
        keep = 2 if k.startswith("wrist") else 4
        P[l] = P[l] + 0.85 * (base.lowpass_loop(P[l], keep=keep) - P[l])
    for side in ("L", "R"):
        l = loopd[f"wrist_{side}"]
        d = body.joint(f"hand.{side}") - body.joint(f"forearm.{side}")
        d /= np.linalg.norm(d)
        c = P[l].mean(0)
        P[l] = P[l] - np.outer((P[l] - c) @ d, d)
    P = base.laplacian_smooth(P, Fs, held, iters=2)
    from .cut import push_own
    P = push_own(P, body, min_gap, body.weight(*base.ARMS, "hand.L", "hand.R")[used])
    m = Mesh()
    arm = body.region([base.ARMS])[used]
    zone = np.where(arm, Z_SLEEVE, Z_BODICE)
    s = m.add(P, Z_BODICE)
    m.zone[s] = zone
    m.faces(Fs)
    return m, loopd


def push_out(P, body, gap, face_ok=None):
    """Move points that sit closer than `gap` to the body (or inside it) out
    along the body normal at their closest point."""
    f, bc, q, d = base.closest_points(P, body.V, body.F, face_ok)
    n = (bc[:, :, None] * body.N[body.F[f]]).sum(1)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    sd = ((P - q) * n).sum(1)
    move = np.clip(gap - sd, 0, None)
    return P + move[:, None] * n


# ---------------------------------------------------------------------------
# hull drape: per-column profile that clears the body under it
# ---------------------------------------------------------------------------
def _outer_chain(top, bottom, pts):
    """Outer convex chain from `top` (r, y) down to `bottom` (r, y) over the
    points `pts` (k, 2): the largest-r hull, i.e. cloth pulled taut over the
    body. Monotone chain in (u = -y, v = r): the UPPER hull in v."""
    P = np.vstack([top, bottom, pts]) if len(pts) else np.vstack([top, bottom])
    P = P[(P[:, 1] <= top[1] + 1e-9) & (P[:, 1] >= bottom[1] - 1e-9)]
    U, Vv = -P[:, 1], P[:, 0]
    order = np.lexsort((Vv, U))
    hull = []
    for k in order:
        p = (U[k], Vv[k])
        while len(hull) >= 2:
            (u1, v1), (u2, v2) = hull[-2], hull[-1]
            cross = (u2 - u1) * (p[1] - v1) - (v2 - v1) * (p[0] - u1)
            if cross >= 0:
                hull.pop()
            else:
                break
        hull.append(p)
    H = np.array(hull)
    return np.c_[H[:, 1], -H[:, 0]]      # back to (r, y), y descending


def chain_r(H, y):
    """r of a chain (descending y) at heights y."""
    ys, rs = H[::-1, 1], H[::-1, 0]
    return np.interp(y, ys, rs)


def column_points(Pbody, axis_xz, theta, half_width):
    """Body points (r, y) within +-half_width of azimuth theta round the axis."""
    d = Pbody[:, [0, 2]] - axis_xz
    th = np.arctan2(d[:, 0], d[:, 1])
    dt = np.angle(np.exp(1j * (th - theta)))
    sel = np.abs(dt) < half_width
    r = np.linalg.norm(d[sel], axis=1) * np.cos(dt[sel])
    return np.c_[r, Pbody[sel, 1]]


# ---------------------------------------------------------------------------
# the skirt
# ---------------------------------------------------------------------------
def skirt(m: Mesh, body, loop, hem_y, flare_deg, n_rows, ease=0.02, flutes=10,
          flute_amp=0.018, obstacles=None, double=True):
    """Rings from the existing `loop` (vertex ids in m, ordered as its faces
    traverse it) down to hem_y. Returns the hem ring ids."""
    P0 = m.V[loop]
    axis = np.array([0.0, body.joint("hips")[2]])
    th0 = arc_azimuths(P0, np.array([axis[0], 0, axis[1]]))
    r0 = np.linalg.norm(P0[:, [0, 2]] - axis, axis=1)
    y0 = P0[:, 1]
    n0 = len(loop)
    if double:
        closing = th0[0] + (2 * np.pi if th0[-1] > th0[0] else -2 * np.pi)
        thm = 0.5 * (th0 + np.append(th0[1:], closing))
        th2 = np.empty(2 * n0)
        th2[0::2], th2[1::2] = th0, thm
        r2_ = np.empty(2 * n0)
        r2_[0::2], r2_[1::2] = r0, 0.5 * (r0 + np.roll(r0, -1))
        y2_ = np.empty(2 * n0)
        y2_[0::2], y2_[1::2] = y0, 0.5 * (y0 + np.roll(y0, -1))
    obst = body.V if obstacles is None else obstacles
    tan = np.tan(np.radians(flare_deg))
    prev = loop
    for r in range(1, n_rows + 1):
        t = r / n_rows
        dbl = double and r >= 2
        th = th2 if dbl else th0
        rr0 = r2_ if dbl else r0
        yy0 = y2_ if dbl else y0
        y = yy0 + (hem_y - yy0) * t
        R = np.zeros(len(th))
        for i, (a, rt, yt) in enumerate(zip(th, rr0, yy0)):
            pts = column_points(obst[obst[:, 1] < yt], axis, a, np.radians(9))
            pts = pts.copy()
            if len(pts):
                pts[:, 0] += ease
            bottom = np.array([rt + (yt - hem_y) * tan, hem_y])
            H = _outer_chain(np.array([rt, yt]), bottom, pts)
            R[i] = chain_r(H, y[i])
        # soft flutes, growing toward the hem
        R = R + flute_amp * t ** 1.3 * np.cos(flutes * th)
        P = np.c_[axis[0] + R * np.sin(th), y, axis[1] + R * np.cos(th)]
        ids = m.add(P, Z_HEM if r == n_rows else Z_SKIRT)
        m.faces(base.strip(prev, ids))
        prev = ids
    return prev
