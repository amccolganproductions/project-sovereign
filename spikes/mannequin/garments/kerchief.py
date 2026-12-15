"""kerchief -- the working woman's coverchief: a square of linen folded corner
to corner, laid over the crown with the fold across the brow, its two ends
drawn back round the head and knotted at the nape, the third corner (the
point) hanging down behind under the knot. It covers the crown, the ears and
the back of the head to the coif's edge (coverkit.COIF_EDGE), the hair bound
up under it (head_plan.HAIR_HIDDEN_BY, as the soroka).

Carved: the folded edge is a thick roll across the brow; shallow gathers run
from the crown into the knot; the knot is a carved lump with its two ends
standing out; the point is a small sheet lying over the nape.
"""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, softkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_NAPE, Z_BACK, HEAD, NECK, TORSO

ID = "kerchief"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_BACK: ("surface", (NECK, TORSO, HEAD))}

N_COLS = 40
N_ROWS = 10
KNOT_H = 0.13          # the knot's centre, head units, at the back
POINT_DROP = 0.075     # the point hangs this far below the knot (m, neutral)
POINT_SPAN = 30.0      # half-width of the point where it leaves the knot (deg)
POINT_CLEAR = 0.012    # the point lies this far off the neck (and over the collar under it)


def _thick(h, a):
    back = 0.5 * (1 - np.cos(a))
    # a little fuller than the coif over the crown, fuller still where the cloth
    # is drawn into the knot at the back
    return (0.0085 + 0.0045 * hk.smoothstep(0.3, 0.8, h) * (0.4 + 0.6 * back)
            + 0.005 * back ** 3 * hk.smoothstep(0.55, 0.15, h))


def _shell(m, head):
    alphas = hairkit.column_alphas(N_COLS, dense=((62, 20, 0.9),))
    # the coif's edge, 2 mm lower: the hair cut for a coif starts inside it
    y_end = head.y(hk.knots(alphas, coverkit.COIF_EDGE)) - 0.002
    G, _ = hairkit.hug_shell(head, alphas, y_end, _thick, n_rows=N_ROWS)
    # gathers: shallow folds converging on the knot over the back of the head
    deg = np.degrees(np.angle(np.exp(1j * alphas)))
    back = hk.smoothstep(92.0, 128.0, np.abs(deg))
    phase = np.radians(np.abs(deg) - 180.0) * 7.0
    fold = 0.0026 * np.cos(phase) ** 2 * back
    u = np.linspace(0, 1, N_ROWS + 1)
    w_row = hk.smoothstep(0.25, 0.85, u) * hk.smoothstep(1.02, 0.9, u)
    G = G + softkit.outward(head, G) * (fold[None, :] * w_row[:, None])[..., None]
    zones = np.where(G[..., 1] > head.y(0.2), Z_SCALP, Z_NAPE)
    zones[0] = Z_SCALP
    hk.grid_mesh(m, G, zones, pole=True, outward=hk.out_from(head.C))
    # the folded edge: a thick roll across the brow, thinner round the back
    F = np.array(m.F)
    loop = base.boundary_loops(F)[0]
    a = np.abs(np.degrees(np.arctan2(m.V[loop, 0] - head.axis[0], m.V[loop, 2] - head.axis[1])))
    roll = 0.0035 + 0.0035 * hk.smoothstep(75.0, 20.0, a)
    softkit.lip_loop(m, loop, roll, 2.2 * roll)
    return G, alphas


def _surface_r(G, alphas, a, y):
    """The shell's outer radius (about the axis) and height at azimuth a,
    height y (nearest column)."""
    j = int(np.argmin(np.abs(np.angle(np.exp(1j * (alphas - a))))))
    col = G[:, j]
    k = int(np.argmin(np.abs(col[:, 1] - y)))
    return col[k]


def _knot(m, head, G, alphas):
    c0 = _surface_r(G, alphas, np.pi, head.y(KNOT_H))
    out = np.array([0.0, 0.0, -1.0])
    c = c0 + out * 0.007
    # the knot: a carved lump, open against the head
    hairmass_half_ovoid(m, c, np.array([0.019, 0.0, 0.0]), np.array([0.0, 0.014, 0.0]),
                        out * 0.013, zone=Z_NAPE)
    # its two ends, standing out and down to either side
    for s in (-1.0, 1.0):
        P = np.array([c + np.array([s * 0.010, -0.002, -0.004]),
                      c + np.array([s * 0.026, -0.012, -0.008]),
                      c + np.array([s * 0.036, -0.028, -0.008])])
        P = hairkit_smooth(P, 7)
        softkit.bead_row(m, P, np.tile([0.0, 0.0, 1.0], (len(P), 1)),
                         np.linspace(0.0075, 0.0035, len(P)), Z_NAPE, sides=5, open_deg=40.0)
    return c


def hairmass_half_ovoid(m, c, a1, a2, a3, zone):
    from .hairmass import half_ovoid
    half_ovoid(m, c, a1, a2, a3, nu=10, nv=4, zone=zone, back=120.0)


def hairkit_smooth(P, n):
    from .hairmass import smooth_path
    return smooth_path(P, n)


def _point(m, head, knot):
    """The hanging corner: a small sheet from under the knot to its tip,
    lying over the nape (and over any hair falling from under the edge)."""
    body = head.body
    S, SN = head.S, head.SN
    low = S[:, 1] < knot[1]
    obst = S[low] + SN[low] * POINT_CLEAR
    extra = coverkit.under_points(body, 0.012, y_min=head.y_shoulder - 0.15)
    obst = np.vstack([obst, extra[extra[:, 1] < knot[1]]])
    n_c, n_r = 9, 6
    y_top = knot[1] + 0.004
    y_tip = knot[1] - POINT_DROP
    rows = []
    for u in np.linspace(0.0, 1.0, n_r + 1):
        y = y_top + (y_tip - y_top) * u
        span = np.radians(POINT_SPAN) * (1.0 - u) ** 0.85 + np.radians(1.5)
        row = []
        for v in np.linspace(-1.0, 1.0, n_c):
            a = np.pi + v * span
            pts = head.wedge(obst, a, 5.0)
            q = pts[np.abs(pts[:, 1] - y) < 0.008]
            r = q[:, 0].max() if len(q) else head.to_ry(knot[None], a)[0, 0]
            r_k = head.to_ry(knot[None], np.pi)[0, 0] - 0.004
            # from under the knot it falls straight until the body meets it
            row.append(head.from_ry(np.array([[max(r, r_k * (1.0 - 0.6 * u)), y]]), a)[0])
        rows.append(row)
    G = np.array(rows)
    zones = np.where(G[..., 1] > head.y_chin - 0.02, Z_NAPE, Z_BACK)
    n0 = len(m.F)
    hk.grid_mesh(m, G, zones, pole=False, cyclic=False,
                 outward=hk.out_from(np.array([0.0, knot[1] - 0.04, head.zc])))
    F = np.array(m.F)
    loop = base.boundary_loops(F[n0:])[0]
    softkit.lip_loop(m, loop, 0.003, 0.006)


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    G, alphas = _shell(m, head)
    knot = _knot(m, head, G, alphas)
    _point(m, head, knot)
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)


def fit_over(P, b, body, lower):
    return softkit.keep_carving(P, b, body, lower)
