"""veil_wimple -- the married woman's linen: the WIMPLE wrapped under the jaw
and round the neck, rising up the sides of the face to the temples and
spreading a little on the upper chest; over it the VEIL, from the crown,
across the forehead, falling past the sides of the face to the shoulders and
down the back. On the faceless egg the front of the head stays bare as an
oval, framed by the two. Hides the hair."""
from . import coverkit
from .headkit import Z_SCALP, Z_BACK, Z_FACE, Z_CHEST, HEAD, NECK, TORSO

ID = "veil_wimple"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD)),
        Z_FACE: ("surface", (HEAD, NECK)), Z_CHEST: ("surface", (TORSO, NECK))}


def author(body, params):
    return coverkit.veil_wimple(body, params)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
