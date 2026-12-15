"""coif -- the close linen cap of the century, worn by men of every station
(and under a knight's helm): it covers the crown and the ears and ties under
the chin. The hair shows only at the nape, below its edge (the hair modules'
`under: "coif"` pieces start inside that edge)."""
from . import coverkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FACE, HEAD, NECK

ID = "coif"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK))}


def author(body, params):
    return coverkit.coif(body, params)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
