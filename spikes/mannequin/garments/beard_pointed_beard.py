"""beard:pointed_beard -- a beard trimmed to a point below the chin: a carved
mass over the jaw (the cheekbones bare), its locks drawn in to one point
jutting a little forward, with a moustache over the upper lip.
Params: tex straight | wavy | curly; over="chaperon"|"cowl"; trim="coif"|"hood"."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:pointed_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
BOTTOM = [(0, -0.48), (6, -0.42), (14, -0.30), (26, -0.17), (42, -0.07)]


def author(body, params):
    return beardkit.beard_with_moustache(body, params, bottom=BOTTOM, thick_full=0.013,
                                         jut=0.014, n_rows=12, groove=0.005,
                                         tex=params.get("tex", "straight"))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
