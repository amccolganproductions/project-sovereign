"""slavic_lunnitsa -- a horns-down crescent-moon pendant on a neck cord, worn
by Slavic women (Lane B, the wardrobe; slot jewel, LAYER 2.85).

A linen or leather cord round the neck onto the upper chest, holding a bold
crescent-moon amulet (~7.4 cm wide, ~1.5x real size) with its horns pointing
downward, beaded horn-tip finials and a central cusp drop inside the arch
(three-horned / beaded Slavic lunnitsa). The crescent pendant and bail are
TRIM (painted extras.trim_hex: bronze or silver); the cord uses the piece's
base colour.
"""
from __future__ import annotations

import numpy as np

from . import wkit
from .base import TORSO, NECK, Z_BODICE

ID = "slavic_lunnitsa"
SLOT = "jewel"
LAYER = 2.85
OPAQUE = False
MERGE = True
WHO = "slavic women"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}

N = 34


def params_for(layer):
    return {}


def author(body, params):
    # sits on the upper chest above the fullest bust curve so the wide crescent lies flat
    sp, Nn = wkit.necklace(body, N, 0.076, 0.080, 0.032, 0.135, 0.028)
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

    n0 = Nn[0]
    x_ax = np.cross(up, n0)
    x_ax /= np.linalg.norm(x_ax)
    y_ax = np.cross(n0, x_ax)
    R = wkit.rot_cols(x_ax, y_ax, n0)
    top = sp[0] + n0 * 0.005

    # suspension bail at the top arch of the crescent
    Vb, Fb = wkit.superq(top - y_ax * 0.007, R, (0.0072, 0.0092, 0.0052), e=0.65, nu=8, nv=4)
    m.add_piece(Vb, Fb, Z_BODICE, trim=1.0, hook=spine[0])

    # horns-down crescent moon: alpha = 0 at top arch, +-118 deg pointing down & inward
    c_arc = top - y_ax * 0.043
    k_arc = 13
    max_a = np.radians(118.0)
    alphas = np.linspace(-max_a, max_a, k_arc)
    taper = np.cos(0.5 * np.pi * np.abs(alphas) / max_a)
    r_out = 0.0375
    w_rad = 0.0045 + 0.0072 * (taper ** 0.80)          # 23.4 mm belly at top -> 9.0 mm at horn tips
    hz_arc = 0.0044 + 0.0022 * (taper ** 0.70)         # 13.2 mm thick at top -> 8.8 mm at horn tips
    r_mid = r_out - w_rad
    arc_path = (c_arc[None, :]
                + np.outer(r_mid * np.sin(alphas), x_ax)
                + np.outer(r_mid * np.cos(alphas), y_ax))
    Vc, Fc, _ = wkit.tube(arc_path, n0, w_rad, hz_arc, sides=6, closed=False, caps=True)
    Fc[-12:] = Fc[-12:, [0, 2, 1]]                      # wkit.tube orients open end-caps inward
    m.add_piece(Vc, Fc, Z_BODICE, trim=1.0, hook=spine[0])

    # granulation / bead finials on the two downward horn tips
    for end_pt in (arc_path[0], arc_path[-1]):
        Vk, Fk = wkit.superq(end_pt, R, (0.0062, 0.0062, 0.0054), e=0.85, nu=6, nv=4)
        m.add_piece(Vk, Fk, Z_BODICE, trim=1.0, hook=spine[0])

    # central drop cusp inside the upper arch (classic Slavic three-horned lunnitsa)
    c_drop = c_arc + y_ax * 0.011
    Vd, Fd = wkit.superq(c_drop, R, (0.0065, 0.0090, 0.0054), e=0.75, nu=6, nv=4)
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
    front = (np.cos(ph) > 0.2) & (P[sp, 1] < body.joint("neck")[1] - 0.045 * s)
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
