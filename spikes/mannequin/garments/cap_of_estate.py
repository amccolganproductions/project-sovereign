"""cap_of_estate -- the cap of maintenance (2026-12-10, lane P1; shop-only, very fancy): a
full crown of crimson velvet (the garment's dye) swelling up out of a deep turned-up brim of
white ermine and drawn up behind into a soft point, the ceremonial cap of a lord or a king.
The brim is TRIM, painted extras.trim_hex (ermine, or miniver if the instance says so:
adapter HEAD_FUR_TRIM); its small black tails are their own part, ermine_tails.py, which
head_plan adds whenever this cap is worn. The hair shows below its band."""
from __future__ import annotations

import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "cap_of_estate"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = [(0, 0.69), (60, 0.665), (120, 0.645), (180, 0.635)]
N_COLS = 40
N_LOBES = 20


def cuff(body):
    """The ermine brim's frame on this body, shared with ermine_tails.py:
    -> (head, alphas, r_in, y_band, r_c, y_c, prof, r_sk, y_sk)."""
    head = hk.Head(body)
    s = head.s
    sc = s / 0.225
    clear = max(0.0165, 0.073 * s)        # a fur brim sits a little wider: thick hair passes under it
    alphas = hairkit.column_alphas(N_COLS)
    r_in, y_band, r_sk, y_sk = rc._skull_frame(head, alphas, BAND_H, clear)
    h = 0.30 * s                       # a deep brim (~6.8 cm), standing nearly upright
    depth = 0.078 * s
    flare = 0.022 * s
    lobe = rc.fur_lobes(alphas, N_LOBES, 0.0014 * sc)    # ermine is sleek: only a soft ripple
    r_c, y_c, prof = rc.cuff_profile(head, alphas, r_in, y_band, h, depth, flare, lobe)
    return head, alphas, r_in, y_band, r_c, y_c, prof, r_sk, y_sk


def author(body, params=None):
    head, alphas, r_in, y_band, r_c, y_c, prof, r_sk, y_sk = cuff(body)
    s = head.s
    sc = s / 0.225
    dome_clear = max(0.0165, 0.073 * s) + 0.0045

    # the velvet crown: full and soft, swelling out over the brim's gutter, its top drawn
    # up and back into a rounded point behind the crown of the head
    y_apex = head.y(1.46)
    z_back = -0.26 * s
    apex = np.array([head.axis[0], y_apex, head.axis[1] + z_back])
    rows, trims = [], []
    for u in (0.10, 0.24, 0.42, 0.62, 0.80, 0.93):
        yr = y_apex + (y_c - y_apex) * (u ** 1.05)
        shift = z_back * (1.0 - u) ** 1.25
        # the velvet's fullness: widest a third of the way down from the brim
        puff = 0.016 * sc * np.sin(np.pi * min(u * 1.08, 1.0)) ** 1.6
        rr = r_c * (u ** 0.62) + puff
        rr = np.maximum(rr, rc._dome_min_r(r_sk, y_sk, y_band, yr, dome_clear) - shift * np.cos(alphas))
        rows.append(rc._pts(head, alphas, rr, yr, shift))
        trims.append(0.0)
    rows.append(rc._pts(head, alphas, r_c, y_c))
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
