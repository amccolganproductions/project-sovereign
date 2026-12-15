"""chaperon -- the fourteenth-century hood: a hood joined to a shoulder cape
(the gugel), its crown drawn out behind into a long tail, the liripipe.
`wear: "up"`   over the head, the face opening framing the front of the egg,
               the cape round the shoulders, the liripipe hanging from the
               point of the hood down the back;
`wear: "down"` thrown back: the face opening lies round the base of the neck
               as a thick roll, the cape round the shoulders, the hood a soft
               pouch on the upper back with the liripipe hanging from it.
`on`           (worn down) the wardrobe pieces it lies ON, e.g. "fur_mantle"
               (coverkit.worn_points): the cape is cut over them.
The cape covers the tops of the arms and follows them (a short cape that did
not would be cut through by a lowered arm)."""
from . import coverkit
from .headkit import (Z_SCALP, Z_FACE, Z_SHOULDER, Z_NAPE, Z_BACK, Z_TAIL,
                      HEAD, NECK, TORSO, ARMS)

ID = "chaperon"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK)),
        Z_SHOULDER: ("surface", (TORSO, ARMS, NECK)), Z_NAPE: ("surface", (NECK, TORSO, HEAD)),
        Z_BACK: ("surface", (TORSO, NECK)), Z_TAIL: ("surface", (TORSO, NECK, HEAD))}


def author(body, params):
    if params.get("wear", "down") == "up":
        head, m, G, tip = coverkit.hood_up(body, params, peak=True, cape="short")
    else:
        head, m, tip = coverkit.hood_down(body, params, pouch=True, cape="shoulder")
    coverkit.liripipe(m, head, tip, head.y_hip + 0.14, on=params.get("on"))
    return m.arrays()


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral, arm_zones=(Z_SHOULDER,))
