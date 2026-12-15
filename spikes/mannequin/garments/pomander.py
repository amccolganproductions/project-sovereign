"""pomander -- a pierced filigree scent ball on a short chain at the belt (Lane
B, the wardrobe; slot belt, LAYER 2.6).

A silk or leather belt strap loop at the left hip-front, four heavy alternating
chain links (~6.5 cm drop), and a pierced spherical pomander (~6.2 cm across,
~1.5x real 4 cm size) built as a recessed scented ambergris/spice core enclosed
in a proud openwork metal cage (equatorial band, four meridian ribs framing
eight deep dark window octants, crown cap and bottom finial). The chain, clasp
and pierced filigree cage are TRIM (painted extras.trim_hex: gilt, silver or
brass); the belt strap loop and recessed inner spice ball take the base colour
so the eight openings read clearly at 8-12 m.
"""
from __future__ import annotations

import numpy as np

from . import base, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "pomander"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "wealthy"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

THETA = 0.58          # wearer's left hip-front: symmetric to pouch (-0.62), clear of belt tongues, sword (+0.92) and left hand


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


def _circle_ring(centre, e1, e2, normal, radius, w=0.0058, h=0.0058, k=12):
    ph = 2 * np.pi * np.arange(k) / k
    path = (centre[None, :]
            + np.outer(radius * np.cos(ph), e1)
            + np.outer(radius * np.sin(ph), e2))
    V, F, _ = wkit.tube(path, normal, w, h, sides=4, closed=True, phase=np.pi / 4)
    return V, F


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

    link_pts = np.array([A + u * 0.017 - yv * (0.036 + i * 0.0165) for i in range(4)])
    s_links = m.add(link_pts, Z_SKIRT)
    c_ball = A + u * 0.019 - yv * 0.127
    s_ball = m.add(c_ball[None], Z_SKIRT)[0]

    # belt attachment loop (base colour) + metal belt ring (trim)
    Vl, Fl = wkit.superq(A + u * 0.009 - yv * 0.004, R, (0.0095, 0.024, 0.0105),
                         e=0.35, nu=6, nv=4)
    m.add_piece(Vl, Fl, Z_BODICE, trim=0.0, hook=s_belt)
    Vc, Fc = wkit.superq(A + u * 0.015 - yv * 0.024, R, (0.0090, 0.0075, 0.0065),
                         e=0.65, nu=6, nv=3)
    m.add_piece(Vc, Fc, Z_BODICE, trim=1.0, hook=s_belt)

    # short suspension chain: 4 alternating orthogonal oval links (>= 11 mm thick)
    for i in range(4):
        hl = (0.0095, 0.0125, 0.0055) if i % 2 == 0 else (0.0055, 0.0125, 0.0095)
        Vk, Fk = wkit.superq(link_pts[i], R, hl, e=0.65, nu=6, nv=3)
        m.add_piece(Vk, Fk, Z_SKIRT, trim=1.0, hook=s_links[i])

    # recessed dark/dyed scented spice core inside the pierced orb (base colour)
    Vo, Fo = wkit.superq(c_ball, R, (0.0235, 0.0235, 0.0235), e=0.95, nu=10, nv=5)
    m.add_piece(Vo, Fo, Z_SKIRT, trim=0.0, hook=s_ball)

    # proud openwork gilt/silver filigree cage: equator + two orthogonal meridians = 8 windows
    r_cage = 0.0268
    for e1, e2, up_n in ((t, u, yv), (t, yv, u), (u, yv, t)):
        Vr, Fr = _circle_ring(c_ball, e1, e2, up_n, r_cage, w=0.0058, h=0.0058, k=12)
        m.add_piece(Vr, Fr, Z_SKIRT, trim=1.0, hook=s_ball)

    # top suspension crown cap & bottom finial bead
    Vt, Ft = wkit.superq(c_ball + yv * 0.032, R, (0.0105, 0.0075, 0.0105), e=0.65, nu=8, nv=3)
    m.add_piece(Vt, Ft, Z_SKIRT, trim=1.0, hook=s_ball)
    Vb, Fb = wkit.superq(c_ball - yv * 0.033, R, (0.0090, 0.0085, 0.0090), e=0.70, nu=8, nv=3)
    m.add_piece(Vb, Fb, Z_SKIRT, trim=1.0, hook=s_ball)

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    J = neutral.J
    W = np.zeros_like(W_bound)
    W[:, J["hips"]] = 0.75
    W[:, J["spine_lower"]] = 0.25
    top = anchor_y(neutral) - 0.02
    return base.blend_skirt(W, g["V"], neutral, top=top, depth=0.16)


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = _belt_anchor(lower, body, THETA, body.joint("hips")[1] + 0.075 * s)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, t = _frame(THETA)
    piv = A + u * 0.010 * s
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
