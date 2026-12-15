"""beard:full_beard -- a full beard: a carved mass thick over the jaw and chin,
rounded a hand below it, from the sideburns down across the cheeks (the
cheekbones bare) with a moustache over the upper lip; the lips show between
them; deep grooves run down its locks, each lock ending in a blunt point.
Params: tex straight | wavy | curly; over="chaperon"|"cowl"; trim="coif"|"hood"."""
from . import beardkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_FACE, Z_NAPE, Z_CHEST, HEAD, NECK, TORSO

ID = "beard:full_beard"
SLOT = "beard"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_FACE: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK)),
        Z_CHEST: ("surface", (TORSO, NECK))}
# the lower outline: a broad round U a hand below the chin. (User, 2026-11-11:
# "looks slightly funky at the bottom" -- a deep narrow middle drawn in by
# `narrow`, ending in long lock points, hung below the collar as a forked
# tongue with tusks. Now broad and shallow, barely drawn in, no points: the
# blunt rounded end of a carved block, its locks shown by the grooves alone.)
BOTTOM = [(0, -0.24), (22, -0.22), (40, -0.12)]


def author(body, params):
    curly = params.get("tex") == "curly"
    return beardkit.beard_with_moustache(body, params, bottom=BOTTOM, thick_full=0.017,
                                         n_rows=18 if curly else 12, groove=0.0055,
                                         tips=0.0, knob=0.026, narrow=0.08,
                                         tex=params.get("tex", "straight"))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
