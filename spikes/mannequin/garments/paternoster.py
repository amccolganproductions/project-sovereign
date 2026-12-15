"""paternoster -- a loop of prayer beads hanging from the belt at the hip, a
dozen fat beads and a small cross at the bottom (Lane B, the wardrobe; slot
belt, LAYER 2.6).

A silk or leather belt loop at the left hip-front holding an open teardrop cord
loop (~17 cm drop) strung with twelve fat carved beads (six down each strand),
a larger gaud knop at the bottom junction, and a small carved terminal cross
hanging below (~26 cm total drop). The twelve prayer beads, gaud knop and cross
are TRIM (painted extras.trim_hex: boxwood, amber, bone or coral); the belt
hitch and cord take the piece's base colour.

Per soul (fit_over): anchored on the fitted belt, girdle or monastic cord at
its azimuth (or the waist cloth if unbelted), scaled by height, and swung out
about the belt hitch until the bead loop and cross clear the tunic, habit or
gown skirt underneath. Skin: pelvis at the belt blending into skirt weights
down its length (`HOOK_WEIGHTS = True` keeps every bead and the cross rigid).
"""
from __future__ import annotations

import numpy as np

from . import base, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "paternoster"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

THETA = 0.60          # wearer's left hip-front: symmetric to pouch (-0.62), clear of cord (+0.42), sword (+0.92) and left hand
N_LOOP = 14           # 0 = top hitch, 1..6 & 8..13 = 12 fat prayer beads, 7 = bottom gaud knop


def params_for(layer):
    return {}


def anchor_y(body):
    return body.joint("hips")[1] + 0.075


def _frame(theta):
    u = np.array([np.sin(theta), 0.0, np.cos(theta)])
    t = np.array([np.cos(theta), 0.0, -np.sin(theta)])
    return u, t


def _belt_anchor(lower, body, theta, y_default):
    A, on_belt = wkit.belt_anchor(lower, body, theta, y_default)
    if on_belt:
        return A, True
    axis = np.array([0.0, body.joint("hips")[2]])
    for p in lower:
        if p["name"].endswith(("girdle", "cord")) and len(p["indices"]):
            V = p["positions"][np.unique(p["indices"])]
            d = V[:, [0, 2]] - axis
            th = np.arctan2(d[:, 0], d[:, 1])
            dt = np.abs(np.angle(np.exp(1j * (th - theta))))
            k = dt < np.radians(8)
            if k.sum() >= 4:
                Vw = V[k]
                band = Vw[:, 1] >= Vw[:, 1].max() - 0.05
                dw = d[k][band] if band.any() else d[k]
                dtw = dt[k][band] if band.any() else dt[k]
                if band.any():
                    Vw = Vw[band]
                r = (np.linalg.norm(dw, axis=1) * np.cos(dtw)).max()
                y = 0.5 * (Vw[:, 1].min() + Vw[:, 1].max())
                return np.array([axis[0] + r * np.sin(theta), y, axis[1] + r * np.cos(theta)]), True
    return A, False


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = anchor_y(body)
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.024
    u, t = _frame(THETA)
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    R = wkit.rot_cols(t, yv, u)

    m = wkit.WMesh()
    s_belt = m.add(A[None], Z_BODICE)[0]

    # closed teardrop loop of 14 stations: 0 = top knot, 7 = bottom gaud, 1..6 & 8..13 = 12 beads
    loop_pts = np.zeros((N_LOOP, 3))
    for k in range(N_LOOP):
        if k <= 7:
            uf = k / 7.0
            sgn = 1.0 if 0 < k < 7 else 0.0
        else:
            uf = (N_LOOP - k) / 7.0
            sgn = -1.0
        dy = -0.018 - 0.174 * uf
        dt = sgn * 0.032 * (np.sin(np.pi * uf) ** 0.65) * (0.78 + 0.32 * uf)
        du = 0.016 - 0.0025 * (dt / 0.032) ** 2
        loop_pts[k] = A + t * dt + yv * dy + u * du

    s_loop = m.add(loop_pts, Z_SKIRT)
    c_cross = loop_pts[7] - yv * 0.038
    s_cross = m.add(c_cross[None], Z_SKIRT)[0]

    # belt hitch strap loop over the belt (base colour)
    Vh, Fh = wkit.superq(A + u * 0.009 - yv * 0.004, R, (0.0095, 0.024, 0.0105),
                         e=0.35, nu=6, nv=3)
    m.add_piece(Vh, Fh, Z_BODICE, trim=0.0, hook=s_belt)

    # prayer cord loop (>= 8.1 mm flat-to-flat)
    Vc, Fc, rings = wkit.tube(loop_pts, u, 0.0057, 0.0057, sides=4, closed=True, phase=np.pi / 4)
    ids_c = m.add_piece(Vc, Fc, Z_SKIRT, trim=0.0)
    for k in range(N_LOOP):
        m.hook[ids_c[rings[k]]] = s_loop[k]

    # 12 fat carved beads (6 down each strand) + 1 bottom gaud knop
    ext = np.vstack([loop_pts[-1:], loop_pts, loop_pts[:1]])
    tang = ext[2:] - ext[:-2]
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-12)
    for k in range(1, N_LOOP):
        if k == 7:
            Rb = R
            hb = (0.0108, 0.0096, 0.0108)
        else:
            Rb = wkit.rot_cols(np.cross(tang[k], u), tang[k], u)
            hb = (0.0094, 0.0080, 0.0094)
        Vb, Fb = wkit.superq(loop_pts[k], Rb, hb, e=0.80, nu=8, nv=3)
        m.add_piece(Vb, Fb, Z_SKIRT, trim=1.0, hook=s_loop[k])

    # small terminal cross hanging below the gaud knop
    p7 = loop_pts[7]
    cross_parts = (
        (p7 - yv * 0.015, (0.0054, 0.0082, 0.0054), 0.65, 6, 3),   # connecting bail
        (p7 - yv * 0.043, (0.0068, 0.0240, 0.0058), 0.32, 6, 4),   # upright
        (p7 - yv * 0.035, (0.0195, 0.0068, 0.0058), 0.32, 6, 4),   # crossbar
    )
    for cp, hc, ec, nu, nv in cross_parts:
        Vx, Fx = wkit.superq(cp, R, hc, e=ec, nu=nu, nv=nv)
        m.add_piece(Vx, Fx, Z_SKIRT, trim=1.0, hook=s_cross)

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    J = neutral.J
    W = np.zeros_like(W_bound)
    W[:, J["hips"]] = 0.75
    W[:, J["spine_lower"]] = 0.25
    top = anchor_y(neutral) - 0.02
    return base.blend_skirt(W, g["V"], neutral, top=top, depth=0.18)


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = _belt_anchor(lower, body, THETA, body.joint("hips")[1] + 0.075 * s)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, t = _frame(THETA)
    piv = A + u * 0.009 * s
    rot_ax = -t / np.linalg.norm(t)
    best = Q
    for deg in np.arange(0.0, 42.0, 2.0):
        ang = np.radians(deg)
        X = Q - piv
        Xr = (X * np.cos(ang) + np.cross(rot_ax, X) * np.sin(ang)
              + np.outer(X @ rot_ax, rot_ax) * (1.0 - np.cos(ang)))
        Qr = Xr + piv
        low = Qr[:, 1] < A[1] - 0.022 * s
        d = Qr[low, :][:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Qr[low, 1], half_w=np.radians(5), half_h=0.02 * s)
        best = Qr
        if np.nan_to_num(rc + 0.006 - r, nan=-1.0).max() <= 0.0:
            break
    best = wkit.clear_rigid(best, S, axis, gap=0.005)
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best
