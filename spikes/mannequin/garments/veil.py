"""veil -- a linen or silk veil alone: over the crown, across the forehead,
falling past the sides of the face to the shoulders and down the back; the
face and neck bare. Hides the hair."""
from . import coverkit
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "veil"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}


def author(body, params):
    return coverkit.veil(body, params)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
