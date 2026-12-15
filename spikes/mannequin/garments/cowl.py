"""cowl -- the clergy's hood with its short shoulder cape, plain and rounded
(no liripipe). `wear: "down"` (usual, over the habit): the hood lies on the
upper back, its opening rolled round the neck; `wear: "up"`: over the head,
the face opening framing the front of the egg."""
from . import coverkit
from .headkit import (Z_SCALP, Z_FACE, Z_SHOULDER, Z_NAPE, Z_BACK, HEAD, NECK, TORSO, ARMS)

ID = "cowl"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "clergy"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK)),
        Z_SHOULDER: ("surface", (TORSO, ARMS, NECK)), Z_NAPE: ("surface", (NECK, TORSO, HEAD)),
        Z_BACK: ("surface", (TORSO, NECK))}


def author(body, params):
    if params.get("wear", "down") == "up":
        head, m, G, tip = coverkit.hood_up(body, params, peak=False, cape="short", ease=0.014)
    else:
        head, m, tip = coverkit.hood_down(body, params, pouch=True, cape="short")
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral, arm_zones=(Z_SHOULDER,))
