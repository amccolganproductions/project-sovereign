"""penner -- the clerk's pen-case and inkhorn hung together from the belt on a
cord (wardrobe variety 2026-12-10, lane P5; slot belt, LAYER 2.6; the game's
hanging row, like the paternoster and the keys).

A leather belt loop at the left hip-front; from it a cord falls in a narrow
inverted V to two things hanging side by side: the PENNER, a long narrow
tooled leather case (~21 x 4.4 x 2.4 cm, ~1.2x real size so it reads at 8-12 m)
with a fitted cap at its top and two carved bands round its body, the cord
running through a ring on the cap; and the INKHORN, a small horn bottle
(~6 cm tall) tapering to a neck with a stopper. The case, its cap, the cord
and the stopper take the piece's colour (adapter PIECE_FIXED: leather); the
inkhorn is TRIM (adapter PIECE_TRIM: pale horn).

Fitted as the 2026-11-14 hanging things are (paternoster.py): anchored on the
fitted belt, girdle or cord at its azimuth (the waist cloth if unbelted),
scaled by height, swung out about the belt hitch until both clear the cloth
underneath; skin from the pelvis at the belt into skirt weights down its
length, every part rigid on its hook (seated it rides on the lap).
"""
from __future__ import annotations

import numpy as np

from . import base, paternoster, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "penner"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

THETA = 0.60          # the hang row's place (wearer's left hip-front): clear of pouch (-0.62), seax (+0.35), sword (+0.92)


def params_for(layer):
    return {}


anchor_y = paternoster.anchor_y
_frame = paternoster._frame
_belt_anchor = paternoster._belt_anchor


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

    # the two hanging things, side by side along the hip: the case toward the
    # front (-t), the inkhorn behind it (+t), each a little forward of the belt
    c_case = A - t * 0.020 + u * 0.020 - yv * 0.150
    c_ink = A + t * 0.030 + u * 0.020 - yv * 0.088
    s_case = m.add(c_case[None], Z_SKIRT)[0]
    s_ink = m.add(c_ink[None], Z_SKIRT)[0]

    # belt hitch strap loop over the belt
    Vh, Fh = wkit.superq(A + u * 0.009 - yv * 0.004, R, (0.0095, 0.024, 0.0105), e=0.35, nu=6, nv=3)
    m.add_piece(Vh, Fh, Z_BODICE, hook=s_belt)

    # the case: a long narrow box with rounded arrises; two raised tooled
    # bands round it, a deeper cap at its top, a ring on the cap for the cord
    hc = (0.022, 0.092, 0.012)
    Vc, Fc = wkit.superq(c_case, R, hc, e=0.30, nu=8, nv=6)
    m.add_piece(Vc, Fc, Z_SKIRT, hook=s_case)
    for dy in (-0.030, 0.030):
        Vb, Fb = wkit.superq(c_case + yv * dy, R, (0.0236, 0.0045, 0.0134), e=0.30, nu=8, nv=3)
        m.add_piece(Vb, Fb, Z_SKIRT, hook=s_case)
    c_cap = c_case + yv * (hc[1] + 0.004)
    Vp, Fp = wkit.superq(c_cap, R, (0.0245, 0.026, 0.0140), e=0.35, nu=8, nv=4)
    m.add_piece(Vp, Fp, Z_SKIRT, hook=s_case)
    c_ring = c_cap + yv * 0.033
    ph = 2 * np.pi * np.arange(8) / 8
    ring = c_ring + np.outer(0.0085 * np.cos(ph), t) + np.outer(0.0085 * np.sin(ph), yv)
    Vr, Fr, _ = wkit.tube(ring, u, 0.0040, 0.0040, sides=4, closed=True, phase=np.pi / 4)
    m.add_piece(Vr, Fr, Z_SKIRT, hook=s_case)

    # the inkhorn (TRIM): a short horn tapering from a rounded foot to a neck,
    # the stopper (leather) in its mouth, a leather collar for the cord
    s_prof = np.linspace(0.0, 1.0, 7)
    path = c_ink[None, :] + np.outer(-0.032 + 0.058 * s_prof, yv) + np.outer(0.004 * np.sin(np.pi * s_prof), t)
    rad = 0.0150 - 0.0060 * s_prof ** 1.3
    Vi, Fi, _ = wkit.tube(path, u, rad, rad, sides=8, closed=False, caps=True)
    Fi = wkit.orient_out(Vi, Fi, c_ink)
    m.add_piece(Vi, Fi, Z_SKIRT, trim=1.0, hook=s_ink)
    top_i = path[-1]
    Vs, Fs = wkit.superq(top_i + yv * 0.008, R, (0.0080, 0.0110, 0.0080), e=0.55, nu=8, nv=3)
    m.add_piece(Vs, Fs, Z_SKIRT, hook=s_ink)
    Vk, Fk = wkit.superq(top_i - yv * 0.004, R, (0.0108, 0.0050, 0.0108), e=0.45, nu=8, nv=3)
    m.add_piece(Vk, Fk, Z_SKIRT, hook=s_ink)

    # the cord: from the case's ring up to the belt loop and down to the
    # inkhorn's collar (an inverted V), each station on its nearest hook
    p_case = c_ring + yv * 0.006
    p_ink = top_i + yv * 0.002
    p_top = A - yv * 0.020 + u * 0.016
    cord = np.vstack([p_case + (p_top - p_case) * f for f in (0.0, 0.33, 0.66)]
                     + [p_top]
                     + [p_top + (p_ink - p_top) * f for f in (0.4, 1.0)])
    Vo, Fo, rings = wkit.tube(cord, u, 0.0040, 0.0040, sides=4, closed=False, caps=True, phase=np.pi / 4)
    ids = m.add_piece(Vo, Fo, Z_SKIRT)
    hooks = [s_case, s_case, s_belt, s_belt, s_ink, s_ink]
    for k, h in enumerate(hooks):
        m.hook[ids[rings[k]]] = h
    m.hook[ids[len(cord) * 4]] = s_case          # the two cap centres (tube caps=True)
    m.hook[ids[len(cord) * 4 + 1]] = s_ink
    m.zone[ids[rings[3]]] = Z_BODICE

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


weights = paternoster.weights


def hang_fit(P, b, body, lower, theta, pivot_out=0.010, gap=0.006):
    """paternoster.fit_over at azimuth `theta` (shared by hunting_horn.py):
    on the belt, scaled by height, swung out about the belt hitch (0..40
    degrees) until the hanging part clears the cloth, then a radial nudge."""
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = _belt_anchor(lower, body, theta, body.joint("hips")[1] + 0.075 * s)
    Q = A + s * (b["neutral_V"] - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, t = _frame(theta)
    piv = A + u * pivot_out * s
    rot_ax = -t / np.linalg.norm(t)
    best = Q
    for deg in np.arange(0.0, 42.0, 2.0):
        ang = np.radians(deg)
        X = Q - piv
        Qr = (X * np.cos(ang) + np.cross(rot_ax, X) * np.sin(ang)
              + np.outer(X @ rot_ax, rot_ax) * (1.0 - np.cos(ang))) + piv
        low = Qr[:, 1] < A[1] - 0.022 * s
        d = Qr[low][:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Qr[low, 1], half_w=np.radians(5), half_h=0.02 * s)
        best = Qr
        if np.nan_to_num(rc + gap - r, nan=-1.0).max() <= 0.0:
            break
    best = wkit.clear_rigid(best, S, axis, gap=0.005)
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best


def fit_over(P, b, body, lower):
    return hang_fit(P, b, body, lower, THETA)
