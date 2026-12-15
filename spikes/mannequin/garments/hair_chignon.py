"""hair:chignon -- a woman's hair parted in the middle, drawn back smooth into
the carved cap (plaitkit.cap), and wound into a round knot at the NAPE: two
turns of plait lobes, the second smaller on the first, round a domed centre
(plaitkit.knot), resting on the back of the head just above the cap's edge.
The more hair, the bigger the knot.

Params: `len` shoulder | long (default) | waist -> the knot's size;
`under: "hat"` -> cut at a brimmed hat's band (hairmass.cut_under_hat)."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:chignon"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,))}

# the knot: (ring radius, lobe radius) by length; its centre at the back midline at KNOT_H
SIZE = {"shoulder": (0.025, 0.0125), "long": (0.028, 0.0135), "waist": (0.031, 0.0145)}
KNOT_H = 0.33          # h (chin 0, crown 1): low on the back of the head, above the nape's edge (0.13)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    head = hk.Head(body)
    capm = plaitkit.cap(body)
    R1, r1 = SIZE.get(params.get("len", "long"), SIZE["long"])
    # the knot sits ON the cap: it rests on the skin lifted by the cap's thickness (the cap's
    # own grid is too sparse to rest on)
    p, nn = plaitkit.skull_point(head, np.pi, KNOT_H, plaitkit.CAP_THICK)
    near = head.S + head.SN * (plaitkit.CAP_THICK + 0.002)
    near = near[np.linalg.norm(near - p, axis=1) < 0.09]
    m = tailor.Mesh()
    # (faced a little down: it is wound low, under the swell of the back of the head)
    plaitkit.knot(m, head, p, nn, R1, r1, lean=(0.0, -0.15, 0.0), near=near, dome_h=0.020,
                  second=0.6, n_lobes=8)
    return hm.merge(capm, m.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
