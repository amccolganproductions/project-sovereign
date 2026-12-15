"""priests_cap -- the medieval cleric's close round skull-cap (pileus): sits on
the upper skull above the brow and ears with a distinct low upright side wall
and a rounded crown dome."""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "priests_cap"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "clergy"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BASE = [(0, 0.75), (55, 0.71), (105, 0.67), (180, 0.65)]
SHOULDER = [(0, 0.92), (90, 0.89), (180, 0.86)]
_NEUTRAL_CACHE = {}


def _neutral():
    if "n" not in _NEUTRAL_CACHE:
        _NEUTRAL_CACHE["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL_CACHE["n"]


def author(neutral, params):
    head = hk.Head(neutral)
    sc = head.s / 0.225
    m = tailor.Mesh()

    n_cols = 26
    alphas = hairkit.column_alphas(n_cols)
    hb = hk.knots(alphas, BASE)
    hs = hk.knots(alphas, SHOULDER)

    # rim sits ~11 mm off the skull; shoulder query enforces >=11 mm over upper skull too
    B = np.array([coverkit.surface_point(head, a, head.y(h), 0.011 * sc)[0]
                  for a, h in zip(alphas, hb)])
    S_min = np.array([coverkit.surface_point(head, a, head.y(h), 0.011 * sc)[0]
                      for a, h in zip(alphas, hs)])

    ctr = np.array([head.axis[0], 0.0, head.axis[1]])
    d_b = B - ctr
    d_b[:, 1] = 0.0
    r_b = np.linalg.norm(d_b, axis=1)
    rad_dir = d_b / np.maximum(r_b[:, None], 1e-9)

    d_s = S_min - ctr
    d_s[:, 1] = 0.0
    r_s_min = np.linalg.norm(d_s, axis=1)

    # low upright side wall: rises ~3.8 cm nearly vertically from rim to a crisp
    # clerical pileus shoulder ridge, never closer than 11 mm to the skull
    y_sh = head.y(hs)
    r_sh = np.maximum(r_b - 0.0020 * sc, r_s_min + 0.0015 * sc)
    P_wall_mid = np.c_[
        ctr[0] + (0.5 * (r_b + r_sh) + 0.0010 * sc) * rad_dir[:, 0],
        0.5 * (B[:, 1] + y_sh),
        ctr[2] + (0.5 * (r_b + r_sh) + 0.0010 * sc) * rad_dir[:, 2],
    ]
    P_wall_top = np.c_[
        ctr[0] + r_sh * rad_dir[:, 0],
        y_sh,
        ctr[2] + r_sh * rad_dir[:, 2],
    ]

    # crisp bevelled corner turning onto the low round crown dome
    y_apex = head.y_crown + 0.014 * sc
    pole_pt = np.array([0.0, y_apex, head.zc - 0.004 * sc])

    P_bevel = np.c_[
        ctr[0] + (r_sh - 0.0045 * sc) * rad_dir[:, 0],
        y_sh + 0.14 * (y_apex - y_sh),
        ctr[2] + (r_sh - 0.0045 * sc) * rad_dir[:, 2],
    ]

    # dome rows arched smoothly from bevel shoulder over the skull crown
    dome_rows = []
    for ph_frac in (0.28, 0.56, 0.80):
        ph = 0.5 * np.pi * ph_frac
        sr = np.sin(ph)
        cy = np.cos(ph)
        P_d = np.c_[
            pole_pt[0] + sr * (P_bevel[:, 0] - pole_pt[0]),
            P_bevel[:, 1] + cy * (y_apex - P_bevel[:, 1]),
            pole_pt[2] + sr * (P_bevel[:, 2] - pole_pt[2]),
        ]
        dome_rows.append(P_d)

    # ensure every dome vertex clears the skull by >= 10.5 mm
    G = np.stack([
        np.repeat(pole_pt[None], n_cols, axis=0),
        dome_rows[0],
        dome_rows[1],
        dome_rows[2],
        P_bevel,
        P_wall_top,
        P_wall_mid,
        B,
    ], axis=0)
    flat = tailor.push_out(G.reshape(-1, 3), neutral, 0.0105 * sc)
    G = flat.reshape(G.shape)
    G[0] = G[0].mean(0)

    hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=hk.out_from(head.C))
    hk.roll_all(m, roll=0.0045 * sc, depth=0.009 * sc)
    return m.arrays()


def fit_over(P, b, body, lower):
    """Keep the crisp corner between upright side wall and crown dome."""
    from . import fit as gfit, hairmass as hm, tune
    if getattr(body, "mesh", "lod") != "lod" and hasattr(gfit, "tension"):
        try:
            neutral = _neutral()
            P0 = base.apply_binding(b, body, neutral)
            P0 = gfit.post_smooth(P0, b, getattr(body, "smooth_scale", 1.0))
            T = gfit.tension(P0, b, body=body, max_out=tune.v("hang.bridge", b, body))
            P = P - (T - P0)
        except Exception:
            pass
    return hm.clear_again(P, b, body, lower)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
