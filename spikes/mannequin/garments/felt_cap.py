"""felt_cap -- the close round cap of fulled wool felt, its edge rolled up into a fat
brim: the everyday cap of a labourer, a servant, a townsman or a child (2026-12-10,
lane P1). Built by round_cap.round_cap(kind="felt"); the hair shows below its band."""
from __future__ import annotations

from . import hairmass as hm
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "felt_cap"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = rc.CAP_BAND_H     # hairmass.hat_band: the hair is cut inside the crown above this


def author(body, params=None):
    return rc.round_cap(body, "felt")


fit_over = hm.refit


def weights(W, g, neutral):
    out = W * 0.0
    out[:, neutral.J["head"]] = 1.0
    return out
