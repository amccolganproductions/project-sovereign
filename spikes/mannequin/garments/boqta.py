"""boqta -- the tall headdress of a married Mongol (Tengri) noblewoman: a close
silk cap over the bound-up hair, and rising from its crown a tall column of
silk-covered bark, about 35 cm, faceted, flaring a little to a flat top, with
gilt bands at its foot, its middle and its rim (TRIM: extras.trim_hex, the MAP
entry's gold) and a plume of feathers springing from the top. Hides the hair
(head_plan.HAIR_HIDDEN_BY).

The column, its bands, its top and the plume are RIGID: every vertex follows
the `head` joint alone (it moves as one with the head through every pose),
and after the fit they are set back to the neutral's shape carried into this
soul's head frame (softkit.rigid_map, the kettle hat's post_fit), so the fit's
tension and layer pushes never bend it. Its foot is sunk into the cap, so the
cap's own fit never leaves a gap under it.
"""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, softkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_TAIL, HEAD

ID = "boqta"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "noble_women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_TAIL: ("surface", (HEAD,))}

# the cap's edge: across the brow, over the ears, round the nape
CAP_EDGE = [(0, 0.72), (30, 0.71), (50, 0.64), (66, 0.42), (80, 0.22), (100, 0.17),
            (130, 0.10), (180, 0.07)]
HEIGHT = 0.34          # the column, foot to rim (neutral)
R_FOOT = 0.030
R_TOP = 0.047
SIDES = 12
SINK = 0.014           # the foot sunk into the cap
BANDS = ((0.00, 0.030), (0.47, 0.018), (0.955, 0.024))   # (where up the column, how tall): gilt
BAND_PROUD = 0.003


def _cap(m, head):
    alphas = hairkit.column_alphas(36, dense=((66, 18, 0.9),))
    y_end = head.y(hk.knots(alphas, CAP_EDGE))

    def thick(h, a):
        back = 0.5 * (1 - np.cos(a))
        t = 0.0105 + 0.0055 * hk.smoothstep(0.3, 0.85, h) * (0.5 + 0.5 * back)
        if hk.ship_head() is not None:
            d = abs(np.degrees(np.angle(np.exp(1j * a))))
            t = t + 0.008 * np.exp(-((d - 100.0) / 24.0) ** 2) * np.exp(-((h - 0.42) / 0.16) ** 2)
        return t
    G, _ = hairkit.hug_shell(head, alphas, y_end, thick, n_rows=9)
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.0045, depth=0.009)
    return G


def _ring(c, r, y, ph=0.0):
    a = 2 * np.pi * (np.arange(SIDES) + ph) / SIDES
    return np.c_[c[0] + r * np.sin(a), np.full(SIDES, y), c[1] + r * np.cos(a)]


def _column(m, head, G):
    """The faceted column with its gilt bands and flat top (one closed wall,
    its foot open inside the cap)."""
    top_cap = G[0, 0]
    c = np.array([top_cap[0], top_cap[2] - 0.004])     # set a little back of the crown's top
    y0 = top_cap[1] - SINK
    y1 = top_cap[1] + HEIGHT

    def r_at(u):
        return R_FOOT + (R_TOP - R_FOOT) * u ** 1.6

    # rings up the wall: plain wall rings, and at each band a step out, the band, a step in
    prof = [(0.0, 0.0, 0.0)]                 # (u, extra radius, trim)
    for u0, tall in BANDS:
        du = tall / HEIGHT
        a, b = max(u0 - du / 2, 0.0), min(u0 + du / 2, 1.0)
        prof += [(a, 0.0, 0.0), (a + 1e-3, BAND_PROUD, 1.0), (b - 1e-3, BAND_PROUD, 1.0), (b, 0.0, 0.0)]
    prof += [(u, 0.0, 0.0) for u in (0.2, 0.33, 0.62, 0.8)]
    prof = sorted(prof, key=lambda p: p[0])
    prof = [p for i, p in enumerate(prof) if i == 0 or p[0] > prof[i - 1][0] + 1e-6]
    rings = []
    for u, extra, tr in prof:
        y = y0 + (y1 - y0) * u
        rings.append(m.add(_ring(c, r_at(u) + extra, y), Z_TAIL, trim=tr))
    # the rim: a gilt lip round the flat top, then the top itself
    rim = m.add(_ring(c, R_TOP + BAND_PROUD + 0.002, y1 + 0.003), Z_TAIL, trim=1.0)
    inner = m.add(_ring(c, R_TOP - 0.004, y1 + 0.006), Z_TAIL, trim=1.0)
    top = m.add(_ring(c, R_TOP - 0.012, y1 + 0.004), Z_TAIL)
    centre = m.add(np.array([[c[0], y1 + 0.004, c[1]]]), Z_TAIL)[0]
    seq = rings + [rim, inner, top]
    F = []
    for r0, r1 in zip(seq[:-1], seq[1:]):
        for j in range(SIDES):
            j2 = (j + 1) % SIDES
            F += [(r0[j], r1[j], r1[j2]), (r0[j], r1[j2], r0[j2])]
    F += [(top[j], centre, top[(j + 1) % SIDES]) for j in range(SIDES)]
    F = np.array(F, np.int64)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    axis_pt = np.c_[np.full(len(cen), c[0]), cen[:, 1] - 0.05, np.full(len(cen), c[1])]
    if (((cen - axis_pt) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    return c, y1


def _plume(m, c, y1):
    """Feathers springing from the top: tapered rolls curving up and back."""
    from .hairmass import smooth_path
    base_pt = np.array([c[0], y1 + 0.002, c[1]])
    for k, (az, lean, L) in enumerate([(180, 0.55, 0.13), (150, 0.45, 0.115), (210, 0.45, 0.115),
                                       (120, 0.30, 0.09), (240, 0.30, 0.09), (0, 0.18, 0.07)]):
        a = np.radians(az)
        d = np.array([np.sin(a), 0.0, np.cos(a)])
        ctrl = np.array([base_pt + d * 0.004,
                         base_pt + np.array([0, 0.45 * L, 0]) + d * (0.25 * lean * L),
                         base_pt + np.array([0, 0.85 * L, 0]) + d * (0.65 * lean * L),
                         base_pt + np.array([0, 1.0 * L, 0]) + d * (1.25 * lean * L)])
        path = smooth_path(ctrl, 10)
        r = np.linspace(0.0062, 0.0022, len(path))
        coverkit.tube(m, path, r, sides=5, zone=Z_TAIL, cap=True, toward=None, open_deg=0.0)


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    G = _cap(m, head)
    c, y1 = _column(m, head, G)
    _plume(m, c, y1)
    return m.arrays()


def weights(W, g, neutral):
    W = np.zeros_like(W)
    W[:, neutral.J["head"]] = 1.0
    return W


def fit_over(P, b, body, lower):
    P = softkit.keep_carving(P, b, body, lower)
    rigid = b["zone"] == Z_TAIL
    if rigid.any() and getattr(body, "mesh", "lod") != "lod":
        P = P.copy()
        P[rigid] = softkit.rigid_map(b, body)[rigid]
    return P
