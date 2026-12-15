"""beard:moustache -- a moustache alone: a carved crescent from under the
nose over the upper lip, parted in the middle, its ends drooping well past
the corners of the mouth; the lips and the chin stay bare."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, HEAD

ID = "beard:moustache"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,))}


def author(body, params):
    return beardkit.moustache(body, thick=0.0085, n_cols=15, n_rows=6, droop=1.35)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
