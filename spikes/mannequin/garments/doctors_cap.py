"""doctors_cap -- the pileus of the physician and the scholar: a close round cap with a
slim rolled band and a short stalk ending in a knob at the crown (2026-12-10, lane P1).
Built by round_cap.round_cap(kind="doctor"); the hair shows below its band."""
from __future__ import annotations

from . import hairmass as hm
from . import round_cap as rc
from .headkit import HEAD, Z_SCALP

ID = "doctors_cap"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits ~14 mm off the skull over hair
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,))}

BAND_H = rc.CAP_BAND_H     # hairmass.hat_band: the hair is cut inside the crown above this


def author(body, params=None):
    return rc.round_cap(body, "doctor")


fit_over = hm.refit


def weights(W, g, neutral):
    out = W * 0.0
    out[:, neutral.J["head"]] = 1.0
    return out
