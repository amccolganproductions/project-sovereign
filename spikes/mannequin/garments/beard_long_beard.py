"""beard:long_beard -- a long beard falling from the chin to lie on the chest:
a carved mass over the jaw (the cheekbones bare) with a moustache over the
upper lip, long straight locks cut by deep grooves, ending in points.
Params: tex straight | wavy | curly; over="chaperon"|"cowl"; trim="coif"|"hood"."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:long_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
BOTTOM = [(0, -1.0), (12, -0.96), (24, -0.66), (34, -0.30), (46, -0.10)]


def author(body, params):
    curly = params.get("tex") == "curly"
    return beardkit.beard_with_moustache(body, params, bottom=BOTTOM, thick_full=0.016,
                                         chest=True, n_rows=24 if curly else 16, groove=0.006,
                                         tips=0.035, tex=params.get("tex", "straight"),
                                         recede=0.12, narrow=0.5, knob=(0.026, 0.06, 0.05))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
