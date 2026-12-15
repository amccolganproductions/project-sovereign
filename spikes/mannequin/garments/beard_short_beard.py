"""beard:short_beard -- a short beard, close over the jaw and chin: a carved
mass from the sideburns down across the cheeks (the cheekbones bare) to the
corners of the mouth, under the lower lip and round under the jaw to the
throat, with a moustache over the upper lip; the lips show between them.
Params: tex straight | wavy | curly; over="chaperon"|"cowl" (lies on the cape
of a hood worn down); trim="coif"|"hood" (the sideburns stop at its edge)."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:short_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
BOTTOM = [(0, -0.11), (25, -0.08), (45, -0.03)]


def author(body, params):
    return beardkit.beard_with_moustache(body, params, bottom=BOTTOM, thick_full=0.0075,
                                         short=True, n_rows=10, groove=0.0028,
                                         tex=params.get("tex", "straight"), knob=0.016)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
