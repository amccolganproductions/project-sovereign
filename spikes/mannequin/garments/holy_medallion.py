"""holy_medallion -- a round stamped disc medallion on a neck chain (Lane B,
the wardrobe; slot jewel, LAYER 2.85).

A faceted curb-link neck chain round the shoulders and dipping onto the chest,
holding a round carved disc pendant (~7.3 cm across, ~1.5x real 5 cm size) with
a raised coin bezel rim and a central haloed relief boss so the stamped medal
catches light at 8-12 m. The medallion disc and bail are TRIM (painted
extras.trim_hex: pewter, bronze, silver or gilt); the neck chain takes the
piece's base colour.
"""
from __future__ import annotations

import numpy as np

from . import wkit
from .base import TORSO, NECK, Z_BODICE

ID = "holy_medallion"
SLOT = "jewel"
LAYER = 2.85
OPAQUE = False
MERGE = True
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}

N = 34


def params_for(layer):
    return {}


def _medal_disc(centre, R, nu=16):
    """Closed revolved coin/medal disc: flat back, bevelled outer rim, raised
    front bezel ring, recessed coin field and proud central saint's boss.
    Minimum thickness >= 9.0 mm everywhere."""
    z_back = -0.0050
    rings_rz = (
        (0.0250, -0.0050),      # back inner flat
        (0.0350, -0.0044),      # back outer bevel
        (0.0365, 0.0002),       # outer rim equator (7.3 cm diameter)
        (0.0345, 0.0065),       # proud front bezel crest (11.5 mm thick rim)
        (0.0265, 0.0040),       # recessed front coin field (9.0 mm thick)
        (0.0155, 0.0042),       # base of central emblem
        (0.0120, 0.0080),       # proud central haloed relief boss (13.0 mm thick)
    )
    z_front = 0.0086
    ph = 2 * np.pi * np.arange(nu) / nu
    cp, sp = np.cos(ph), np.sin(ph)
    pts = [[0.0, 0.0, z_back]]
    for r, z in rings_rz:
        for c_, s_ in zip(cp, sp):
            pts.append([r * c_, r * s_, z])
    pts.append([0.0, 0.0, z_front])
    L = np.array(pts, float)
    V = np.asarray(centre, float) + L @ np.asarray(R, float).T
    nr = len(rings_rz)
    ring = lambda k: 1 + k * nu + np.arange(nu)
    top = len(L) - 1
    F = []
    for i in range(nu):
        j = (i + 1) % nu
        F.append((0, ring(0)[j], ring(0)[i]))
        F.append((top, ring(nr - 1)[i], ring(nr - 1)[j]))
    for k in range(nr - 1):
        a, b = ring(k), ring(k + 1)
        for i in range(nu):
            j = (i + 1) % nu
            F += [(a[i], a[j], b[i]), (a[j], b[j], b[i])]
    return V, np.array(F, np.int64)


def author(body, params):
    sp, Nn = wkit.necklace(body, N, 0.080, 0.084, 0.035, 0.160, 0.028)
    m = wkit.WMesh()
    spine = m.add(sp, Z_BODICE)
    up = np.array([0.0, 1.0, 0.0])
    # neck chain loop + bold carved curb-chain links down the two visible chest strands
    V, _, rings = wkit.tube(sp, up, 0.0057, 0.0057, sides=4, closed=True, phase=np.pi / 4)
    F = []
    for i in range(N):
        a, c2 = rings[i], rings[(i + 1) % N]
        for j in range(4):
            jj = (j + 1) % 4
            F += [(a[j], c2[j], a[jj]), (a[jj], c2[j], c2[jj])]
    F = np.array(F, np.int64)
    if (V[F[:, 0]] * np.cross(V[F[:, 1]], V[F[:, 2]])).sum() < 0:
        F = F[:, [0, 2, 1]]
    ids = m.add_piece(V, F, Z_BODICE)
    for i in range(N):
        m.hook[ids[rings[i]]] = spine[i]

    ext = np.vstack([sp[-1:], sp, sp[:1]])
    tang = ext[2:] - ext[:-2]
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-12)
    for idx_k, i in enumerate((2, 4, 6, N - 6, N - 4, N - 2)):
        Rl = wkit.rot_cols(np.cross(tang[i], Nn[i]), tang[i], Nn[i])
        hl = (0.0086, 0.0120, 0.0052) if idx_k % 2 == 0 else (0.0052, 0.0120, 0.0086)
        Vl, Fl = wkit.superq(sp[i], Rl, hl, e=0.65, nu=6, nv=3)
        m.add_piece(Vl, Fl, Z_BODICE, trim=0.0, hook=spine[i])

    n0 = Nn[0]
    R = wkit.rot_cols(np.cross(up, n0), up, n0)
    top = sp[0] + n0 * 0.005

    # suspension bail ring
    Vb, Fb = wkit.superq(top - up * 0.008, R, (0.0072, 0.0100, 0.0055), e=0.70, nu=8, nv=4)
    m.add_piece(Vb, Fb, Z_BODICE, trim=1.0, hook=spine[0])

    # round stamped disc pendant (~7.3 cm diameter)
    Vd, Fd = _medal_disc(top - up * 0.044 + n0 * 0.002, R, nu=16)
    m.add_piece(Vd, Fd, Z_BODICE, trim=1.0, hook=spine[0])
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
