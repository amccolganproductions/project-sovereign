"""jewelled_crespine -- SHOP-ONLY, very fancy: the hair gathered at each temple
into a caul of gold net set with pearls -- the TEMPLERS, two rounded cylinders
standing beside the face over the ears -- the rest of the hair under a close
gold-net caul over the crown, and over the brow a jewelled fillet of
goldsmith's work joining the two templers: raised gold bosses with a pearl
between each pair. Hides the hair (head_plan.HAIR_HIDDEN_BY).

The distinctly rich version of the crispinette (which the map draws as the
barbette and fillet, a plain linen pillbox): here every surface is gold net,
faceted -- the net's mesh carved as alternate cells standing proud -- and set
with pearls. Painted gold whatever the silk (gamemap/adapter.py HEAD_FIXED);
the pearls are its TRIM (the MAP entry's trim_hex, pearl white).

The templers and the fillet are RIGID (softkit.rigid_map after the fit): a
goldsmith's caul does not bend with the cloth fit.
"""
from __future__ import annotations

import numpy as np

from . import coverkit, hairkit, softkit, tailor
from . import headkit as hk
from .hairmass import half_ovoid
from .headkit import Z_SCALP, Z_NAPE, Z_TAIL, HEAD

ID = "jewelled_crespine"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD,)), Z_TAIL: ("surface", (HEAD,))}

# the caul's edge: across the brow at the hairline, behind the templers, round the nape
CAUL_EDGE = [(0, 0.74), (30, 0.73), (50, 0.62), (66, 0.45), (80, 0.30), (100, 0.20),
             (130, 0.11), (180, 0.08)]
NET = 0.0013           # the net's alternate cells stand this much proud
TEMPLE_AZ = 84.0       # each templer's azimuth
TEMPLE_R = 0.027       # its radius
TEMPLE_H = (0.30, 0.76)
FILLET_H = [(0, 0.745), (60, 0.735), (84, 0.775), (110, 0.70), (180, 0.64)]


def _caul(m, head):
    alphas = hairkit.column_alphas(48, dense=((66, 18, 0.9),))
    y_end = head.y(hk.knots(alphas, CAUL_EDGE))

    def thick(h, a):
        back = 0.5 * (1 - np.cos(a))
        return 0.0085 + 0.005 * hk.smoothstep(0.3, 0.85, h) * (0.4 + 0.6 * back)
    G, _ = hairkit.hug_shell(head, alphas, y_end, thick, n_rows=12)
    rows, cols = np.meshgrid(np.arange(len(G)), np.arange(len(alphas)), indexing="ij")
    cell = ((rows + cols) % 2).astype(float)
    cell[0] = 0.0
    cell[-1] = 0.0
    G = G + softkit.outward(head, G) * (NET * cell)[..., None]
    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.003, depth=0.006)


def _templer(m, head, side):
    """One templer: a rounded gold-net cylinder over the ear, its axis
    upright, set against the side of the head, pearls at alternate nodes."""
    a = np.radians(TEMPLE_AZ) * side
    h0, h1 = TEMPLE_H
    ys = np.linspace(head.y(h0), head.y(h1), 7)
    # stand it just off the widest the head is over that height, at that azimuth
    S = head.wedge(head.S + head.SN * 0.006, a, 8.0)
    band = S[(S[:, 1] > ys[0] - 0.01) & (S[:, 1] < ys[-1] + 0.01)]
    r_head = float(band[:, 0].max()) if len(band) else head.half_w + 0.02
    cr = r_head + TEMPLE_R * 0.62
    c = head.from_ry(np.array([[cr, 0.0]]), a)[0]
    n_s = 12
    ph = 2 * np.pi * np.arange(n_s) / n_s
    rings = []
    for k, y in enumerate(ys):
        u = (y - ys[0]) / (ys[-1] - ys[0])
        # rounded ends: the cylinder swells to its middle and closes to domes
        rr = TEMPLE_R * (0.80 + 0.20 * np.sin(np.pi * u) ** 0.6)
        net = NET * ((np.arange(n_s) + k) % 2)
        P = np.c_[c[0] + (rr + net) * np.sin(ph), np.full(n_s, y), c[2] + (rr + net) * np.cos(ph)]
        rings.append(m.add(P, Z_NAPE))
    bot = m.add(np.array([[c[0], ys[0] - 0.42 * TEMPLE_R, c[2]]]), Z_NAPE)[0]
    top = m.add(np.array([[c[0], ys[-1] + 0.42 * TEMPLE_R, c[2]]]), Z_NAPE)[0]
    F = [(bot, rings[0][(j + 1) % n_s], rings[0][j]) for j in range(n_s)]
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for j in range(n_s):
            j2 = (j + 1) % n_s
            F += [(r0[j], r1[j], r1[j2]), (r0[j], r1[j2], r0[j2])]
    F += [(top, rings[-1][j], rings[-1][(j + 1) % n_s]) for j in range(n_s)]
    F = np.array(F, np.int64)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    cen = V[F].mean(1)
    ax = np.c_[np.full(len(cen), c[0]), cen[:, 1], np.full(len(cen), c[2])]
    if (((cen - ax) * fn).sum(1) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)
    # the pearls: on the rings between the ends, at alternate nodes, the side toward the head left bare
    away = np.array([np.sin(a), 0.0, np.cos(a)])       # from the head out through the templer
    for k in range(1, len(ys) - 1):
        for j in range(n_s):
            d = np.array([np.sin(ph[j]), 0.0, np.cos(ph[j])])
            if (j + k) % 2 or d @ away < -0.3:
                continue
            _pearl(m, V[rings[k][j]], d, 0.0034, Z_NAPE)
    return c


def _pearl(m, p, n, r, zone):
    n = np.asarray(n, float) / np.linalg.norm(n)
    t1 = np.cross(n, [0.0, 1.0, 0.0])
    if np.linalg.norm(t1) < 1e-6:
        t1 = np.cross(n, [1.0, 0.0, 0.0])
    t1 /= np.linalg.norm(t1)
    t2 = np.cross(n, t1)
    half_ovoid(m, np.asarray(p, float) + n * (r * 0.25), t1 * r, t2 * r, n * r, nu=6, nv=2, zone=zone,
               back=100.0, trim=1.0)


def _fillet(m, head):
    """The jewelled fillet: a gold band round the head at the brow, over the
    tops of the templers, with raised square bosses and a pearl between."""
    n = 40
    al = 2 * np.pi * np.arange(n) / n
    hs = hk.knots(al, FILLET_H)
    lifts = hk.knots(al, [(0, 0.012), (60, 0.013), (84, 0.010 + TEMPLE_R * 1.15), (110, 0.016), (180, 0.016)])
    C, N = zip(*[coverkit.surface_point(head, a, head.y(h), float(lf)) for a, h, lf in zip(al, hs, lifts)])
    C = np.array(C)
    out = hairkit.radial(head, C)
    coverkit.tube(m, C, 0.0055, sides=4, zone=Z_TAIL, closed=True, toward=-out, open_deg=50.0)
    # goldsmith's work: a boss, then a pearl, round the front half; bosses only behind
    for i in range(0, n, 2):
        d = abs(np.degrees(np.angle(np.exp(1j * al[i]))))
        p = C[i] + out[i] * 0.004
        if (i // 2) % 2 == 0:
            t1 = np.array([0.0, 1.0, 0.0])
            t2 = np.cross(out[i], t1)
            half_ovoid(m, p, t1 * 0.0052, t2 * 0.0052, out[i] * 0.0036, nu=4, nv=1, zone=Z_TAIL, back=95.0)
        elif d < 110:
            _pearl(m, p, out[i], 0.0042, Z_TAIL)


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    _caul(m, head)
    for side in (1.0, -1.0):
        _templer(m, head, side)
    _fillet(m, head)
    return m.arrays()


def weights(W, g, neutral):
    W = np.zeros_like(W)
    W[:, neutral.J["head"]] = 1.0
    return W


def fit_over(P, b, body, lower):
    P = softkit.keep_carving(P, b, body, lower)
    rigid = np.isin(b["zone"], (Z_NAPE, Z_TAIL))
    if rigid.any() and getattr(body, "mesh", "lod") != "lod":
        P = P.copy()
        P[rigid] = softkit.rigid_map(b, body)[rigid]
    return P
