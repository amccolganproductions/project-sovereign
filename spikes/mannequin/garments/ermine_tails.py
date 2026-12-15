"""ermine_tails -- the small black tails on the cap of estate's ermine brim (2026-12-10,
lane P1): a figure part takes two paints (its dye and its TRIM), so the black tips that
mark white ermine are a part of their own, painted black (extras.hex), carved as little
spade-shaped lumps standing ~2.5 mm proud of the brim's outer face in two staggered rows.
Never mapped from a game garment: head_plan.HEAD_EXTRA_PARTS adds it with the cap."""
from __future__ import annotations

import numpy as np

from . import hairmass as hm, tailor
from . import cap_of_estate as coe
from .headkit import HEAD, Z_SCALP

ID = "ermine_tails"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03
OPAQUE = False
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

HEX = "#1d1a1b"
N_TAILS = 11           # round each row
ROWS = (0.30, 0.66)    # where on the outer face, 0 = the outer top, 1 = the bottom roll


def _outer(head, alpha, prof_a, v):
    """Point, outward normal and downward tangent on the brim's outer face at azimuth alpha
    (radians), v in 0..1 from the outer top (prof[3]) through the belly (prof[4]) to the
    bottom roll (prof[5]); prof_a: that column's (r, y) profile."""
    (r0, y0), (r1, y1), (r2, y2) = prof_a[3], prof_a[4], prof_a[5]
    if v <= 0.5:
        w = v / 0.5
        r, y = r0 + (r1 - r0) * w, y0 + (y1 - y0) * w
        dr, dy = r1 - r0, y1 - y0
    else:
        w = (v - 0.5) / 0.5
        r, y = r1 + (r2 - r1) * w, y1 + (y2 - y1) * w
        dr, dy = r2 - r1, y2 - y1
    rad = np.array([np.sin(alpha), 0.0, np.cos(alpha)])
    p = np.array([head.axis[0], 0.0, head.axis[1]]) + r * rad
    p[1] = y
    down = dr * rad + np.array([0.0, dy, 0.0])
    down /= np.linalg.norm(down)
    side = np.cross(down, rad)
    side /= np.linalg.norm(side)
    n = np.cross(side, down)
    if n @ rad < 0:
        n = -n
    return p, n, down, side


def _tail(m, p, n, down, side, sc):
    """One spade-shaped tail: 4 stations top to tip x 6 round, two poles (48 triangles)."""
    L, W, H, sink = 0.0068 * sc, 0.0029 * sc, 0.0026 * sc, 0.0014 * sc
    NK = 6
    k = np.arange(NK) * 2 * np.pi / NK + np.pi / NK
    rings = []
    for v in (-0.62, -0.10, 0.40, 0.80):
        wide = np.sqrt(max(1.0 - v * v, 0.0)) * (1.0 + 0.30 * v)      # fuller toward the tip
        c = p + down * (L * v)
        P = c + side * (W * wide * np.cos(k))[:, None] + n * (np.where(np.sin(k) > 0, H, sink) * wide * np.sin(k))[:, None]
        rings.append(m.add(P, Z_SCALP, trim=0.0))
    top = int(m.add((p - down * L)[None], Z_SCALP)[0])
    tip = int(m.add((p + down * L * 1.0 + n * 0.0006 * sc)[None], Z_SCALP)[0])
    F = []
    for i in range(NK):
        j = (i + 1) % NK
        F.append((top, int(rings[0][j]), int(rings[0][i])))
        for a, b in zip(rings[:-1], rings[1:]):
            F += [(int(a[i]), int(a[j]), int(b[i])), (int(a[j]), int(b[j]), int(b[i]))]
        F.append((tip, int(rings[-1][i]), int(rings[-1][j])))
    F = np.array(F, np.int64)
    # wind outward from the tail's own centre
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    bad = ((V[F].mean(1) - (p + n * 0.0004 * sc)) * fn).sum(1) < 0
    F[bad] = F[bad][:, [0, 2, 1]]
    m.faces(F)


def author(body, params=None):
    head, alphas, r_in, y_band, r_c, y_c, prof, _, _ = coe.cuff(body)
    sc = head.s / 0.225
    # each column's (r, y) profile, so a tail can sit between columns
    R = np.array([[np.asarray(r, float) * np.ones(len(alphas)) for r, _ in prof]])[0]
    Y = np.array([[np.asarray(y, float) * np.ones(len(alphas)) for _, y in prof]])[0]
    m = tailor.Mesh()
    for row, v in enumerate(ROWS):
        for i in range(N_TAILS):
            a = 2 * np.pi * (i + 0.5 * row + 0.25) / N_TAILS
            pa = [(float(np.interp(a, alphas, R[k], period=2 * np.pi)),
                   float(np.interp(a, alphas, Y[k], period=2 * np.pi))) for k in range(len(prof))]
            p, n, down, side = _outer(head, a, pa, v)
            _tail(m, p, n, down, side, sc)
    return m.arrays()


fit_over = hm.refit


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
