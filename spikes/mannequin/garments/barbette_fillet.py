"""barbette_fillet -- a noblewoman's linen: the BARBETTE, a band passing under
the chin and up the sides of the face over the crown, and the FILLET, a
stiffened linen band round the head at the brow, flat-topped (the pillbox
form), flaring a little to its top. Hair shows below the fillet band (cut
inside the crown via head_plan.HAIR_UNDER_BAND, like brimmed hats)."""
from . import coverkit
from .headkit import Z_SCALP, Z_FACE, HEAD, NECK

ID = "barbette_fillet"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = False         # sits lifted over hair; fillet and cheek strap must not sight-cull brow or cheeks
WHO = "noble_women"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FACE: ("surface", (HEAD, NECK))}

# hairmass.cut_under_hat drops hair above BAND_H less `below=0.012` m (for
# brimmed hats whose brim hides a 1.2 cm under-cut). A pillbox fillet has no
# brim, so shifting FILLET_BASE up by +0.06 in h (~13.5 mm) keeps the cut
# ~1-2 mm INSIDE the bottom rim with no bare scalp sliver showing beneath it.
BAND_H = [(a, round(h + 0.06, 4)) for a, h in coverkit.FILLET_BASE]


def author(body, params):
    return coverkit.barbette_fillet(body, params)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
