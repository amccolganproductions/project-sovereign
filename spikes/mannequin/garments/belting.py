"""Shared by the four belts (hip_belt, waist_belt, girdle, cord); not a
garment itself, not registered.

A belt is a short vertical BAND round the torso -- three rings (top, a
slightly bulging middle, bottom) with both edges rolled -- plus, for some,
a hanging END: a strip from the front of the belt down over the skirt.

  * The band (four rings, the middle two bulging a little, both edges
    rolled) is authored close round the neutral's torso at its height and
    bound to the torso surface; the fit's layering then pushes it out over
    whatever it is worn on (a close cotehardie, a jupon over mail, a loose
    habit). The framework's layer push cannot do it for a belt (it measures
    against the NEAREST lower surface -- under a belt, often the hose inside
    the skirt -- and exempts everything within 3 cm of an open edge, which
    is all of a 4 cm band), so fit_over() -- an optional hook fit.fit() calls
    with the fitted layers underneath -- sets every column of the band GAP
    outside the widest cloth at its height, keeps the band straight and
    rigid-ish (low-passed round the body, never back inside), and lifts the
    hanging end onto the skirt.
  * Skin weights: the band goes with the pelvis and spine only (the body's
    weights at hip height carry some thigh, and a belt that followed the
    thighs would bend when the figure sits). The END takes skirt weights, so
    a seated figure's belt-end lies along the lap instead of spearing down
    through the thighs. (The brief says the ends skin to the pelvis; they do
    at the top, and blend into the skirt's weights down their length.)
"""
import numpy as np

from . import base, cut, tailor, tune
from . import fit as gfit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT, Z_HEM

BIND = {
    Z_BODICE: ("surface", (TORSO,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

N_ROWS = 4


def _axis_and_radius(body, y_lo, y_hi, thetas, ease):
    arm = body.region([("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")])
    band = (body.V[:, 1] >= y_lo - 0.01) & (body.V[:, 1] <= y_hi + 0.01) & ~arm
    P = body.V[band]
    axis = np.array([0.0, 0.5 * (P[:, 2].min() + P[:, 2].max())])
    r = cut.ring_radius(P, axis, thetas, y_lo - 0.01, y_hi + 0.01)
    r = base.lowpass_loop(r[:, None], keep=5)[:, 0] + ease
    return axis, r


def author_belt(body, y_mid, height, cols=24, ease=0.012, bulge=0.003, clasp=0.0,
                end=None, lip_roll=0.003, lip_depth=0.007, tilt_front=0.0):
    """end: None or dict(theta, width, bottom_y, knots=[fractions], knot=m)."""
    th = 2 * np.pi * np.arange(cols) / cols
    y_top = y_mid + height / 2 - tilt_front * np.clip(np.cos(th), 0, 1)
    y_bot = y_mid - height / 2 - tilt_front * np.clip(np.cos(th), 0, 1)
    axis, r = _axis_and_radius(body, y_bot.min(), y_top.max(), th, ease)
    if clasp:
        # a heavier clasp at the centre front
        r = r + clasp * np.exp(-(np.angle(np.exp(1j * th)) / np.radians(9)) ** 2)
    m = tailor.Mesh()
    rings = cut.band(m, axis, th, r, y_top, y_bot, bulge=bulge)
    n_band = len(m.V)
    grid_rc = -np.ones((n_band, 2), np.int64)
    for rr, ids in enumerate(rings):
        grid_rc[ids, 0] = rr
        grid_rc[ids, 1] = np.arange(cols)
    edges = sorted(base.boundary_loops(np.array(m.F)), key=lambda l: m.V[l][:, 1].mean())
    cut.add_lips(m, [edges[-1], edges[0]], None, roll=lip_roll, depth=lip_depth)
    if end is not None:
        _hanging_end(m, body, axis, th, r, y_bot, end)
    out = m.arrays()
    rc = -np.ones((len(m.V), 2), np.int64)
    rc[:n_band] = grid_rc
    out["grid_rc"] = rc
    return out


def _hanging_end(m, body, axis, th, r, y_bot, end):
    """A strip hanging from the belt's lower edge at azimuth end['theta'] to
    end['bottom_y'], lying just outside the belt radius (the fit pushes it
    out over the skirt under it). Knots: widened, thickened bands."""
    t0 = end["theta"]
    k = int(np.argmin(np.abs(np.angle(np.exp(1j * (th - t0))))))
    r0 = r[k] + 0.004
    y0 = y_bot[k] + 0.012
    y1 = end["bottom_y"]
    n = end.get("segments", 8)
    ys = y0 + (y1 - y0) * np.linspace(0, 1, n + 1)
    w = np.full(n + 1, end["width"] / 2)
    lift = np.zeros(n + 1)
    for f in end.get("knots", ()):
        g = np.exp(-((np.linspace(0, 1, n + 1) - f) / 0.045) ** 2)
        w = w * (1 + 0.8 * g)
        lift = lift + end.get("knot", 0.006) * g
    c, s = np.cos(t0), np.sin(t0)
    tangent = np.array([c, 0.0, -s])                  # round the body, toward -theta
    L = np.zeros((n + 1, 3))
    R = np.zeros((n + 1, 3))
    for i, (y, wi, li) in enumerate(zip(ys, w, lift)):
        cen = np.array([axis[0] + (r0 + li) * s, y, axis[1] + (r0 + li) * c])
        L[i] = cen + tangent * wi
        R[i] = cen - tangent * wi
    zones = np.where(np.arange(n + 1) == n, Z_HEM, Z_SKIRT)
    li_ = m.add(L, Z_SKIRT)
    ri_ = m.add(R, Z_SKIRT)
    m.zone[li_] = zones
    m.zone[ri_] = zones
    # faces outward (+radial): L is toward +theta, rows run down
    f = []
    for i in range(n):
        a, b, c2, d = li_[i], ri_[i], li_[i + 1], ri_[i + 1]
        f += [(a, b, c2), (b, d, c2)]
    m.faces(f)
    loop = base.boundary_loops(np.array(m.F)[-2 * n:])
    Fe = np.array(m.F)
    for l in loop:
        # the loop's own ids already index m.V (faces were taken from m.F)
        e, nn = tailor.edge_directions(m.V, Fe, l)
        tailor.lip(m, l, e, nn, None, roll=0.0025, depth=0.006)


GAP = 0.010        # band clear of the cloth it is buckled over (its rolled edges turn in ~6 mm)
ARM_JOINTS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")


def _under_points(lower, body):
    """Surface samples (vertices, edge midpoints, face centres) of the fitted
    layers under the belt -- sleeves left out: in the rest pose a wide sleeve
    hangs at hip height, and a belt measured against it would balloon."""
    arm = [body.J[n] for n in ARM_JOINTS]
    pts = []
    for p in lower:
        V, F = p["positions"], p["indices"]
        armw = (p["weights"] * np.isin(p["joints"], arm)).sum(1)
        Fk = F[(armw < 0.3)[F].all(axis=1)]
        if len(Fk):
            pts.append(gfit.surface_samples(V, Fk))
    return np.vstack(pts) if pts else np.zeros((0, 3))


def fit_over(P, b, body, lower):
    """Per soul, on the fitted layers under it: every column of the band sits
    GAP outside the widest cloth at its height (a straight vertical band: all
    rows take the column's radius, plus the authored bulge), the ring is
    low-passed round the body and never allowed back inside; the hanging end
    rides with the band at its top and is lifted onto the skirt below; rolled
    edges follow their edge vertices."""
    rc = b["grid_rc"]
    band = rc[:, 0] >= 0
    rim = b["rim_src"] >= 0
    out = P.copy()
    idx = np.nonzero(band)[0]
    rows, cols = rc[band, 0].max() + 1, rc[band, 1].max() + 1
    grid = -np.ones((rows, cols), np.int64)
    grid[rc[idx, 0], rc[idx, 1]] = idx
    axis = P[grid.ravel()][:, [0, 2]].mean(0)
    d = P[grid][:, :, [0, 2]] - axis                  # (rows, cols, 2)
    r = np.linalg.norm(d, axis=2)
    edge = 0.5 * (r[0] + r[-1])
    bul = np.clip(r - edge[None], 0, 0.01)           # the authored bulge, as fitted
    need = r - bul                                    # (rows, cols): at least where it is
    # ... unless the belt DRAWS THE CLOTH IN (tune belt.cinch, as set for the
    # clothes it is worn over): then it closes onto them. Held at its own
    # bound radius it stayed a hoop round a cinched waist, 2-3 cm off the
    # bodice at the back (user, 2026-11-11: "can you not see the big gap?").
    own = need.copy()
    cin = tune.figure_v("belt.cinch", body)
    if float(np.median(P[band, 1])) < float(body.joint("hips")[1]) + 0.04 * body.height / 1.661:
        cin = 0.0                                     # a hip belt rides loose (fit.fit: no cinch there)
    under = _under_points(lower, body)
    if len(under):
        u = d.sum(0)
        th = np.arctan2(u[:, 0], u[:, 1])
        ys = P[grid][:, :, 1].mean(axis=1)            # each ring's height
        half = 0.5 * abs(ys[0] - ys[-1]) / max(rows - 1, 1) + 0.005
        for row in range(rows):
            y_lo, y_hi = ys[row] - half, ys[row] + half
            sel = (under[:, 1] >= y_lo) & (under[:, 1] <= y_hi)
            if sel.any():
                r_u = cut.ring_radius(under[sel], axis, th, y_lo, y_hi, half_width=np.radians(7))
                tgt = r_u + GAP * (1.0 - 0.6 * cin)        # drawn in, it lies closer too
                need[row] = np.maximum(tgt, own[row] - cin * np.clip(own[row] - tgt, 0.0, None))
    # per column a STRAIGHT line from the top ring to the bottom one (a band
    # may be a shallow cone where it sits on a flaring skirt, never a bulge
    # round a fold), raised until every ring clears what it must
    t = np.linspace(0.0, 1.0, rows)[:, None]
    line = need[0][None] + (need[-1] - need[0])[None] * t
    line = line + np.clip(need - line, 0, None).max(axis=0)[None]
    # smooth round the body, never back inside
    for row in range(rows):
        rs = base.lowpass_loop(line[row][:, None], keep=6)[:, 0]
        line[row] = np.maximum(rs, line[row])
    for row in range(rows):
        uu = d[row] / np.maximum(r[row], 1e-9)[:, None]
        ids = grid[row]
        out[ids, 0] = axis[0] + uu[:, 0] * (line[row] + bul[row])
        out[ids, 2] = axis[1] + uu[:, 1] * (line[row] + bul[row])
    delta = out - P
    out[rim & band[np.clip(b["rim_src"], 0, None)]] = (P + delta[np.clip(b["rim_src"], 0, None)])[
        rim & band[np.clip(b["rim_src"], 0, None)]]
    endv = ~band & ~rim
    if endv.any():
        # the end's top rides with the band's lowest ring, fading down it
        bot = grid[-1]
        dd = np.linalg.norm(P[endv][:, None, [0, 2]] - P[bot][None, :, [0, 2]], axis=2)
        near = bot[np.argmin(dd, axis=1)]
        ytop = P[bot, 1].min()
        fade = base.smoothstep(ytop - 0.25, ytop, P[endv, 1])[:, None]
        Q = P[endv] + fade * delta[near]
        if len(under):
            # ... and never inside the cloth it hangs over
            dq = Q[:, [0, 2]] - axis
            rq = np.linalg.norm(dq, axis=1)
            tq = np.arctan2(dq[:, 0], dq[:, 1])
            du = under[:, [0, 2]] - axis
            ru = np.linalg.norm(du, axis=1)
            tu = np.arctan2(du[:, 0], du[:, 1])
            for k in range(len(Q)):
                dt = np.abs(np.angle(np.exp(1j * (tu - tq[k]))))
                w = (dt < np.radians(6)) & (np.abs(under[:, 1] - Q[k, 1]) < 0.03)
                if w.any():
                    need = (ru[w] * np.cos(dt[w])).max() + 0.7 * GAP
                    if rq[k] < need:
                        Q[k, [0, 2]] = axis + dq[k] * (need / max(rq[k], 1e-9))
        out[endv] = Q
        rim_e = rim & ~band[np.clip(b["rim_src"], 0, None)]
        out[rim_e] = P[rim_e] + (out - P)[b["rim_src"][rim_e]]
    return out


def weights(W_bound, g, neutral):
    """The band takes the body's OWN weights where it sits (so it goes with the
    cloth it is buckled over -- with pelvis-only weights a seated figure's
    belt stood off the small of the back: the cloth there follows the thighs),
    made rigid down each column (every ring of a column the same weights) and
    smoothed a little round the ring; no arm weight. The hanging end blends
    into skirt weights down its length."""
    J = neutral.J
    W = W_bound.copy()
    for n in ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R"):
        W[:, J[n]] = 0.0
    W[:, J["hips"]] += 1e-6
    W = W / W.sum(1, keepdims=True)
    rc = g["grid_rc"]
    band = rc[:, 0] >= 0
    cols = rc[band, 1].max() + 1
    colW = np.zeros((cols, W.shape[1]))
    np.add.at(colW, rc[band, 1], W[band])
    colW /= colW.sum(1, keepdims=True)
    for _ in range(2):
        colW = 0.5 * colW + 0.25 * (np.roll(colW, 1, axis=0) + np.roll(colW, -1, axis=0))
    W[band] = colW[rc[band, 1]]
    # the band's rolled edges ride with their edge vertices
    rim = (g["rim_src"] >= 0) & ~np.isin(g["zone"], SKIRT_ZONES)
    W[rim] = W[g["rim_src"][rim]]
    end = np.isin(g["zone"], SKIRT_ZONES)            # the hanging end (and its lips)
    if end.any():
        top = neutral.joint("hips")[1] + 0.02
        W2 = base.blend_skirt(W, g["V"], neutral, top=top, depth=0.15)
        W[end] = W2[end]
    return W
