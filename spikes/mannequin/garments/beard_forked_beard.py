"""beard:forked_beard -- a beard divided below the chin into two points: a
carved mass over the jaw (the cheekbones bare) with a moustache over the
upper lip, its locks drawn into two points either side of the chin.
Params: tex straight | wavy | curly; over="chaperon"|"cowl"; trim="coif"|"hood"."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:forked_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
BOTTOM = [(0, -0.22), (4, -0.30), (10, -0.54), (15, -0.47), (24, -0.22), (40, -0.08)]


def author(body, params):
    return beardkit.beard_with_moustache(body, params, bottom=BOTTOM, thick_full=0.014,
                                         jut=0.010, n_rows=12, groove=0.005,
                                         tex=params.get("tex", "straight"))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
