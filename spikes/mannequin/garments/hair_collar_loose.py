"""hair:collar_loose -- straight hair parted in the middle and hanging loose to
the collar (or to the shoulders at that length), for a man or a woman: the
rolled bob's carved mass (hairmass.fall_mass) WITHOUT its curl -- no fringe,
the brow left open either side of the parting, the hair falling past the
temples and the ears in long planes whose ends hang straight down, never
rolled under.

Params: `len` collar (default) | shoulder; `tex` straight | wavy | curly
(curly: the rolled bob's cloud of ringlets on this length, curlkit); `on` --
wardrobe pieces it lies ON (head_plan.HAIR_ON; not the curly cloud);
`under: "coif"` -> only what shows below a coif; `under: "hat"` -> cut at a
brimmed hat's band."""
import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, Z_FALL, HEAD, NECK, TORSO

ID = "hair:collar_loose"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_FALL: ("surface", (HEAD, NECK)),
        hk.Z_BACK: ("surface", (HEAD, NECK, TORSO))}

# where each column ends, h by |azimuth|: the open brow at the hairline either side of the parting,
# then falling past the temple and the cheek to the jaw, the collar at the back
LENGTH = [(0, 0.80), (14, 0.79), (26, 0.74), (36, 0.62), (44, 0.44), (52, 0.24), (62, 0.08),
          (80, -0.01), (110, -0.05), (150, -0.10), (180, -0.12)]
LENGTH_SHOULDER = [(0, 0.80), (14, 0.79), (26, 0.74), (36, 0.62), (44, 0.42), (52, 0.18),
                   (62, -0.02), (80, -0.11), (110, -0.15), (150, -0.21), (180, -0.25)]


def length(head, alphas, kind="collar"):
    return head.y(hk.knots(alphas, LENGTH_SHOULDER if kind == "shoulder" else LENGTH))


def thick(h, a):
    # thinner over the brow beside the parting (it lies flat there), the full mass behind
    front = np.cos(a) > 0.55
    t = 0.015 + 0.005 * hk.smoothstep(0.75, 0.3, h)
    return np.where(front, t - 0.004 * hk.smoothstep(0.85, 0.7, h), t)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (2026-11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    kind = params.get("len", "collar")
    ln = lambda hd, al: length(hd, al, kind)
    if params.get("under") == "coif":
        if hk.ship_head() is not None:
            # (as the rolled bob's: thin under the coif, the hair by the cheeks inside it)
            return hm.fall_under_coif(body, length=ln, thick=thick, n_locks=14,
                                      n_rows=18 if kind == "shoulder" else 14, clear=0.013, tips=0.008,
                                      front_spare=(30.0, 48.0), tuck=0.7 if kind == "shoulder" else 0.45,
                                      on=params.get("on"))
        return hairkit.nape_author(body, {}, ln, thick=0.006, curl_r=0.009, fringe=False)
    tex = params.get("tex", "straight")
    if tex == "curly":
        from . import curlkit
        return curlkit.bob_curly(body, ln, thick, kind)
    # parted: a groove on the face's midline; drawn in a little toward the neck (a mass that fell
    # straight from the widest of the head stood out like a tent), the ends never rolled under
    return hm.fall_mass(body, length=ln, thick=thick, n_locks=14, cpl=4,
                        n_rows=18 if kind == "shoulder" else 14, groove=0.011, tex=tex, part=True,
                        part_depth=0.006, clear=0.013, tips=0.016, front_spare=(30.0, 48.0),
                        curl=(0.006, 0.011), wave=(0.25, 0.10), start=0.035, ramp=0.06,
                        tuck=0.7 if kind == "shoulder" else 0.45, on=params.get("on"))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
