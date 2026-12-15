"""beaver_hat -- the Flemish beaver hat (Chaucer's Merchant, "upon his heed a Flaundryssh
bevere hat"; 2026-12-10, lane P1): a tall crown of felted beaver, tapering to a softly
domed top whose edge rounds well over, a little uneven as felt is, a low raised hat-band
round its foot, and a narrow brim rolled up all round in a fat soft roll. Undyed: its
colour is the fur's own (adapter HEAD_FIXED_HEX). The hair shows below its band."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "beaver_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.70), (60, 0.67), (120, 0.645), (180, 0.635)]
ROLL_R = 0.0145        # the rolled brim's radius (m at a 0.225 head): a fat soft roll, not a flat disc
TAPER = 0.78           # the crown's top against its foot
SHOULDER = 0.018       # the radius (m) the top rounds over into the wall: felt, never a lid's sharp rim
DOME = 0.006           # the top's soft rise at its middle (m)
# (polish 2026-12-10: a straight crisp cylinder, a flat sharp-edged top and a flat brim
# read as a modern top hat)


def _felt(alphas, a, b, c, d):
    """Felt's irregularity round the hat: two soft, uneven lobes (a fixed pattern)."""
    return 1.0 + a * np.sin(2 * alphas + b) + c * np.sin(3 * alphas + d)


def author(body, params=None):
    head = hk.Head(body)
    s = head.s
    sc = s / 0.225
    clear = max(0.014, 0.062 * s)
    dome_clear = clear + 0.0045

    alphas = hairkit.column_alphas(32)
    r_in, y_band, r_sk, y_sk = rc._skull_frame(head, alphas, BAND_H, clear)

    R = ROLL_R * sc * _felt(alphas, 0.07, 1.9, 0.05, 0.4)     # the roll, fuller in places
    r_g = r_in + 0.6 * R               # the crown's foot meets the top of the roll (as round_cap)
    y_g = y_band + 1.85 * R
    y_hb = y_g + 0.014 * sc            # the hat-band's top
    y_top = head.y(1.41)               # the top's edge; its middle rises DOME over it
    tilt = 0.003 * sc * np.sin(alphas + 0.5)        # the top not quite level
    Rs = SHOULDER * sc
    r_top = TAPER * r_g * _felt(alphas, 0.025, 0.7, 0.015, 2.2)
    # a slight backward lean: the crown's top sits a few mm behind its foot
    z_back = -0.012 * s
    lean = lambda yr: z_back * np.clip((yr - y_g) / (y_top - y_g), 0.0, 1.0)
    apex = np.array([head.axis[0], y_top + DOME * sc, head.axis[1] + z_back])

    rows = []
    # the softly domed top, then its edge rounding over in a quarter round into the wall
    for f in (0.4, 0.72):
        rows.append(rc._pts(head, alphas, f * (r_top - Rs), y_top + tilt + DOME * sc * (1 - f * f), z_back))
    for ph in np.radians((0.0, 30.0, 60.0, 90.0)):
        yr = y_top + tilt - Rs * (1.0 - np.cos(ph))
        rows.append(rc._pts(head, alphas, r_top - Rs * (1.0 - np.sin(ph)), yr, lean(yr)))
    # the tapering wall, a little full in the middle as felt is, down to the hat-band
    y_w = y_top - Rs
    for u in (0.3, 0.62, 1.0):
        yr = y_w + tilt * (1 - u) + (y_hb - y_w) * u
        rr = r_top + (r_g - r_top) * u + 0.0015 * sc * np.sin(np.pi * u)
        rr = np.maximum(rr, rc._dome_min_r(r_sk, y_sk, y_band, yr, dome_clear) - lean(yr) * np.cos(alphas))
        rows.append(rc._pts(head, alphas, rr, yr, lean(yr)))
    # the raised hat-band (a carved step, ~3 mm proud), sitting on the roll
    band = 0.003 * sc
    rows.append(rc._pts(head, alphas, r_g + band, y_hb - 0.0015 * sc))
    rows.append(rc._pts(head, alphas, r_g + band, y_g + 0.002 * sc))
    # the narrow brim, ROLLED up all round
    rows.extend(rc.roll_rows(head, alphas, r_in, y_band, R))
    rows.append(rc._pts(head, alphas, r_in, y_band))
    rows.append(rc._pts(head, alphas, r_in + 0.002, y_band + 0.008))
    return rc.lathe(rows, apex).arrays()


fit_over = hm.refit


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
