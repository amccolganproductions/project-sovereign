"""hair:cropped -- short all over, carved: a mass a little over a centimetre
thick on the crown, thinner at the sides and nape, locks radiating from the
crown cut by clean grooves, a short blunt fringe on the brow.
Params: `tex` straight | wavy | curly (curly = a cap of rounded knobs);
`balding: True` -> the horseshoe fringe; `under: "coif"` -> a short fringe
of it below a coif's edge."""
import numpy as np

from . import hairkit, hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:cropped"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), hk.Z_FALL: ("surface", (HEAD,)),
        hk.Z_BACK: ("surface", (HEAD, hk.NECK))}

FRINGE = [(0, 0.71), (24, 0.71), (40, 0.70), (56, 0.62), (68, 0.52), (76, 0.43), (82, 0.39),
          (90, 0.50), (98, 0.58), (110, 0.59), (120, 0.50), (130, 0.36), (148, 0.20),
          (165, 0.14), (180, 0.13)]
BALD_TOP = [(60, 0.50), (80, 0.62), (100, 0.68), (140, 0.72), (180, 0.73)]


def thick(h, a):
    return 0.008 + 0.007 * hk.smoothstep(0.45, 0.9, h)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (2026-11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    tex = params.get("tex", "straight")
    if params.get("under") == "coif":
        return hairkit.nape_author(body, params, lambda hd, al: np.full(len(al), 10.0),
                                   thick=0.0055, curl_r=0.004, fringe=True)
    if params.get("balding"):
        return hm.hug_mass(body, line=hm.line_fn(FRINGE), top=hm.line_fn(BALD_TOP), span=(62.0, 298.0),
                           thick=lambda h, a: 0.009 + 0 * h, n_locks=12, cpl=4, n_rows=6,
                           groove=0.004, curl=(0.0045, 0.006), start=0.0, ramp=0.01)
    if tex == "curly":
        return hm.hug_mass(body, line=hm.line_fn(FRINGE), thick=lambda h, a: thick(h, a) + 0.004,
                           n_locks=12, cpl=4, n_rows=22, tex="curly", knob=0.036, knob_depth=0.010,
                           groove=0.008, curl=(0.006, 0.008), start=0.0, ramp=0.02)
    return hm.hug_mass(body, line=hm.line_fn(FRINGE), thick=thick, n_locks=14, cpl=4, n_rows=12,
                       tex=tex, groove=0.0065, curl=(0.006, 0.008), wave=(0.22, 0.08))


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
