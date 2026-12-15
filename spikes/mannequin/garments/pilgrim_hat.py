"""pilgrim_hat -- the traveller's broad-brimmed felt hat (the pilgrim's hat, 2026-12-10,
lane P1): a low round crown over the hair, ~14 mm off the skull, and a wide solid brim
that lies flat at the sides and behind and is turned UP in front (the brim pinned up off
the face), its edge rounded like a fulled-felt roll. The hair shows below its band."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "pilgrim_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair; the brim must not sight-cull the brow
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.70), (60, 0.68), (120, 0.66), (180, 0.65)]
# brim width (x head size) and its outer run's angle (deg, up +): turned up in front, flat
# at the sides, a touch down behind (the felt's own weight)
BRIM_W = [(0, 0.34), (30, 0.39), (70, 0.52), (130, 0.55), (180, 0.54)]   # (polish: the front a little shorter, so the crown shows over its turn-up)
# (polish 2026-12-10: the front turned up at 74 deg from a fold ~3 cm out barely showed from
# straight ahead -- it leaned out like a coolie hat's. Now the front panel stands nearly
# upright from a fold close to the crown, the badge's place, and the sides stay flat)
BRIM_UP = [(0, 88.0), (22, 85.0), (40, 50.0), (55, 10.0), (75, 2.0), (100, 1.0), (180, -5.0)]
# how far out (x the brim's width) the fold lies: close to the crown in front
BRIM_FOLD = [(0, 0.16), (25, 0.19), (55, 0.34), (70, 0.36), (180, 0.36)]


def author(body, params=None):
    head = hk.Head(body)
    s = head.s
    clear = max(0.014, 0.062 * s)
    dome_clear = clear + 0.0045
    t = max(0.012, 0.054 * s)

    alphas = hairkit.column_alphas(40, dense=((0, 30, 1.0), (38, 24, 1.4)))
    r_in, y_band, r_sk, y_sk = rc._skull_frame(head, alphas, BAND_H, clear)

    r_g = r_in + 0.006
    y_g = y_band + t
    y_top = head.y(1.17)
    apex = np.array([head.axis[0], y_top, head.axis[1]])

    rows = []
    # the low round crown, a little flattened on top
    for u in (0.30, 0.62, 0.88):
        yr = y_top + (y_g - y_top) * (u ** 1.45)
        rr = r_g * (np.sin(0.5 * np.pi * u) ** 0.70)
        rr = np.maximum(rr, rc._dome_min_r(r_sk, y_sk, y_band, yr, dome_clear))
        rows.append(rc._pts(head, alphas, rr, yr))
    rows.append(rc._pts(head, alphas, r_g, y_g))

    L = s * hk.knots(alphas, BRIM_W)
    up = np.radians(hk.knots(alphas, BRIM_UP))
    # the inner run lies nearly flat; the turn is in the outer run (a brim pinned up)
    phi_in = np.where(up > 0, 0.15 * up, up)
    rows.extend(rc.brim_rows(head, alphas, r_g, y_g, r_in, y_band, L, phi_in, up, t,
                             split=hk.knots(alphas, BRIM_FOLD)))
    rows.append(rc._pts(head, alphas, r_in, y_band))
    rows.append(rc._pts(head, alphas, r_in + 0.002, y_band + 0.008))
    return rc.lathe(rows, apex).arrays()


fit_over = hm.refit


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
