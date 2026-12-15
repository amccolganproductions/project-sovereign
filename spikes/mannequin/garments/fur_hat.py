"""fur_hat -- the steppe and Rus fur-brimmed cap (2026-12-10, lane P1): a domed cloth crown
(the garment's dye) rising out of a deep turned-up FUR brim. The brim is TRIM, painted
extras.trim_hex: the instance's fur trim (coney, fox, budge, sable ...) when it has one,
else a plain fur brown (adapter HEAD_FUR_TRIM). Carved fur lumps round the brim's outer
face. The hair shows below its band."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "fur_hat"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.69), (60, 0.665), (120, 0.645), (180, 0.635)]
N_LOBES = 13


def author(body, params=None):
    head = hk.Head(body)
    s = head.s
    sc = s / 0.225
    clear = max(0.0165, 0.073 * s)        # a fur brim sits a little wider: thick hair passes under it
    dome_clear = clear + 0.0045

    alphas = hairkit.column_alphas(39)
    r_in, y_band, r_sk, y_sk = rc._skull_frame(head, alphas, BAND_H, clear)

    h = 0.29 * s                       # the fur brim's height above the band (~6.5 cm)
    depth = 0.085 * s                  # its thickness at the top (~19 mm)
    flare = 0.030 * s                  # the top leans out (a turned-up brim, not a band)
    lobe = rc.fur_lobes(alphas, N_LOBES, 0.0036 * sc)
    r_c, y_c, prof = rc.cuff_profile(head, alphas, r_in, y_band, h, depth, flare, lobe)

    # the domed cloth crown, full above the brim
    y_top = head.y(1.25)
    apex = np.array([head.axis[0], y_top, head.axis[1]])
    rows, trims = [], []
    for u in (0.22, 0.48, 0.72, 0.90):
        yr = y_top + (y_c - y_top) * (u ** 1.25)
        puff = 0.006 * sc * np.sin(np.pi * min(u * 1.1, 1.0)) ** 1.3
        rr = r_c * (np.sin(0.5 * np.pi * u) ** 0.62) + puff
        rr = np.maximum(rr, rc._dome_min_r(r_sk, y_sk, y_band, yr, dome_clear))
        rows.append(rc._pts(head, alphas, rr, yr))
        trims.append(0.0)
    rows.append(rc._pts(head, alphas, r_c, y_c))          # the crown's foot, in the gutter
    trims.append(0.0)
    for rr, yr in prof:
        rows.append(rc._pts(head, alphas, rr, yr))
        trims.append(1.0)
    rows.append(rc._pts(head, alphas, r_in, y_band))
    rows.append(rc._pts(head, alphas, r_in + 0.002, y_band + 0.008))
    trims += [1.0, 1.0]
    return rc.lathe(rows, apex, trims).arrays()


fit_over = hm.refit


def weights(W, g, neutral):
    out = np.zeros_like(W)
    out[:, neutral.J["head"]] = 1.0
    return out
