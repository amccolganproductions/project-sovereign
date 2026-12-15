"""thor_hammer -- a forged Mjolnir amulet on a leather neck cord (Lane B, the
wardrobe; slot jewel, LAYER 2.85).

A stout leather thong round the neck, dipping onto the upper chest, and a bold
short-hafted Norse hammer pendant (~7.5 cm tall, ~1.5x real size so the Mjolnir
silhouette reads at game distance) hanging head-down from a thick bail: flared
striking cheeks, a peaked gable lower edge, a collared short haft and pommel
cap. The hammer and its bail are TRIM (painted extras.trim_hex: forged iron,
bronze or silver); the cord takes the piece's base colour (leather).

LAYER 2.85 sits over body/over garments, plate gorgets (2.7) and fur collars
(2.8), while staying under cloaks (3.0) and beards/hair in the head pass.
"""
from __future__ import annotations

import numpy as np

from . import wkit
from .base import TORSO, NECK, Z_BODICE

ID = "thor_hammer"
SLOT = "jewel"
LAYER = 2.85
OPAQUE = False
MERGE = True
WHO = "norse"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}

N = 34


def params_for(layer):
    return {}


def _mjolnir_head(centre, R):
    """Closed sculpted Mjolnir mallet head: flared striking faces at the ends,
    slight waisting inward, and a bold Norse gable peak on the bottom edge."""
    xs = np.array([-0.036, -0.025, -0.011, 0.0, 0.011, 0.025, 0.036])
    y_top = np.array([0.014, 0.0125, 0.013, 0.0155, 0.013, 0.0125, 0.014])
    y_bot = np.array([-0.016, -0.0145, -0.0175, -0.0225, -0.0175, -0.0145, -0.016])
    hzs = np.array([0.0085, 0.0080, 0.0090, 0.0105, 0.0090, 0.0080, 0.0085])
    sides = 8
    ph = 2 * np.pi * np.arange(sides) / sides
    sp = np.sign(np.sin(ph)) * np.abs(np.sin(ph)) ** 0.55
    cp = np.sign(np.cos(ph)) * np.abs(np.cos(ph)) ** 0.55
    pts = []
    for x, yt, yb, hz in zip(xs, y_top, y_bot, hzs):
        yc = 0.5 * (yt + yb)
        hy = 0.5 * (yt - yb)
        for s_, c_ in zip(sp, cp):
            pts.append([x, yc + hy * s_, hz * c_])
    k = len(xs)
    pts.append([xs[0], 0.5 * (y_top[0] + y_bot[0]), 0.0])
    pts.append([xs[-1], 0.5 * (y_top[-1] + y_bot[-1]), 0.0])
    L = np.array(pts, float)
    V = np.asarray(centre, float) + L @ np.asarray(R, float).T
    rings = np.arange(k * sides).reshape(k, sides)
    c0, c1 = k * sides, k * sides + 1
    F = []
    for r in range(k - 1):
        a, b = rings[r], rings[r + 1]
        for i in range(sides):
            j = (i + 1) % sides
            F += [(a[i], b[i], b[j]), (a[i], b[j], a[j])]
    for i in range(sides):
        j = (i + 1) % sides
        F.append((c0, rings[0][i], rings[0][j]))
        F.append((c1, rings[-1][j], rings[-1][i]))
    F = wkit.orient_out(V, np.array(F, np.int64), centre)
    return V, F


def author(body, params):
    sp, Nn = wkit.necklace(body, N, 0.078, 0.082, 0.034, 0.155, 0.028)
    m = wkit.WMesh()
    spine = m.add(sp, Z_BODICE)
    up = np.array([0.0, 1.0, 0.0])
    V, _, rings = wkit.tube(sp, up, 0.0057, 0.0057, sides=4, closed=True, phase=np.pi / 4)
    F = np.array(
        [(rings[i][j], rings[(i + 1) % N][j], rings[i][(j + 1) % 4])
         for i in range(N) for j in range(4)]
        + [(rings[i][(j + 1) % 4], rings[(i + 1) % N][j], rings[(i + 1) % N][(j + 1) % 4])
           for i in range(N) for j in range(4)],
        np.int64,
    )
    if (V[F[:, 0]] * np.cross(V[F[:, 1]], V[F[:, 2]])).sum() < 0:
        F = F[:, [0, 2, 1]]
    ids = m.add_piece(V, F, Z_BODICE)
    for i in range(N):
        m.hook[ids[rings[i]]] = spine[i]

    # rigid Mjolnir pendant at the bottom of the cord (sp[0]), flat facing out
    n0 = Nn[0]
    R = wkit.rot_cols(np.cross(up, n0), up, n0)
    top = sp[0] + n0 * 0.005
    parts = (
        # suspension bail ring
        (top - up * 0.007, (0.0070, 0.0090, 0.0052), 0.75, 8, 4),
        # flared pommel cap atop the short haft
        (top - up * 0.018, (0.0125, 0.0058, 0.0072), 0.50, 8, 3),
        # short stout haft
        (top - up * 0.034, (0.0092, 0.0165, 0.0068), 0.38, 8, 4),
        # decorative mid-haft collar band
        (top - up * 0.032, (0.0118, 0.0050, 0.0080), 0.50, 8, 3),
    )
    for c, h, e, nu, nv in parts:
        V, F = wkit.superq(c, R, h, e=e, nu=nu, nv=nv)
        m.add_piece(V, F, Z_BODICE, trim=1.0, hook=spine[0])

    Vh, Fh = _mjolnir_head(top - up * 0.058, R)
    m.add_piece(Vh, Fh, Z_BODICE, trim=1.0, hook=spine[0])
    return m.arrays()


def fit_over(P, b, body, lower):
    P = wkit.finish(P, b, body, lower)
    P = wkit.lift_spine(P, b, body, lower, gap=0.008)
    S = wkit.cloth_samples(lower, body)
    axis = np.array([0.0, body.joint("neck")[2]])
    s = wkit.height_ratio(b, body)
    sp = np.arange(N)
    ph = 2 * np.pi * sp / N
    front = (np.cos(ph) > 0.2) & (P[sp, 1] < body.joint("neck")[1] - 0.05 * s)
    if front.any():
        Q = P[sp[front]]
        d = Q[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Q[:, 1], half_w=np.radians(4), half_h=0.02 * s)
        need = np.nan_to_num(rc + 0.008 - r, nan=0.0).clip(0.0, 0.08 * s)
        full = np.zeros(N)
        full[sp[front]] = need
        for _ in range(3):
            full = np.maximum(full, 0.5 * (np.roll(full, 1) + np.roll(full, -1)) * front)
        u = np.c_[np.sin(th), np.cos(th)]
        P = P.copy()
        P[sp[front], 0] += u[:, 0] * full[sp[front]]
        P[sp[front], 2] += u[:, 1] * full[sp[front]]
    P = wkit.apply_hooks(P, b, body)
    pend = (b["trim"] > 0.5) & (b["hook"] == sp[0])
    if pend.any():
        Qp = wkit.clear_rigid(P[pend], S, axis, gap=0.006)
        shift = Qp[0, [0, 2]] - P[pend][0, [0, 2]]
        if np.linalg.norm(shift) > 1e-6:
            ang = np.angle(np.exp(1j * ph))
            w_cord = np.exp(-(ang / 0.42) ** 2)
            P = P.copy()
            P[sp, 0] += shift[0] * w_cord
            P[sp, 2] += shift[1] * w_cord
            P = wkit.apply_hooks(P, b, body)
            P[pend] = wkit.clear_rigid(P[pend], S, axis, gap=0.006)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
