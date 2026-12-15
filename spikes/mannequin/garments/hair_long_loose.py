"""hair:long_loose -- long hair worn loose (a maiden's, a girl's, or a long-
haired man's), carved as ONE MASS (longkit): the shoulder bob continued down
-- over the head a helmet of hair with a parted fringe line, then a broad
grooved panel lying on the back (narrower than the shoulders) and a thick
hank each side lying on the chest by the neck, every end a row of blunt
carved points. (The separate tapering locks of lockkit read as stiff strips
flaring off the neck: replaced 2026-11-11.)

Params:
  `len`   "long" (default: to the shoulder blades) | "waist";
  `tex`   "straight" | "wavy" (S-curved grooves) | "curly" (a lattice of
          knobs, knobkit; ringlet lobes down the fall);
  `on`    wardrobe pieces it lies ON ("fur_collar", "fur_mantle", "plate"...,
          '+'-joined; head_plan.HAIR_ON);
  `under: "coif"` -> what shows below a coif."""
import numpy as np

from . import hairkit, hairmass as hm, longkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, Z_BACK, Z_CHEST, HEAD, NECK, TORSO

ID = "hair:long_loose"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        Z_BACK: ("surface", (TORSO, NECK, HEAD)), Z_CHEST: ("surface", (TORSO, NECK))}


def nape_length(head, alphas, kind="long"):
    """What shows below a coif: the back, to the shoulder blades (or waist)."""
    if kind == "waist":
        y_back = head.y_hip + 0.10
    else:
        y_back = head.y_shoulder - 0.42 * (head.y_shoulder - head.y_hip)
    return hk.knots(alphas, [(86, head.y_neck - 0.02), (120, head.y_neck - 0.05),
                             (145, y_back + 0.06), (160, y_back), (180, y_back)])


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (2026-11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    kind = params.get("len", "long")
    if params.get("under") == "coif" and hk.ship_head() is not None:
        # the carved mass, thin under the coif, out from under its edge
        return longkit.under_coif(body, kind, on=params.get("on"))
    if params.get("under") == "coif":
        return hairkit.nape_author(body, params, lambda hd, al: nape_length(hd, al, kind),
                                   clear=0.02, curl_r=0.005, fringe=True)
    return longkit.long_hair(body, kind, params.get("tex", "straight"), on=params.get("on"))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=10)
