"""hair:crown_braid -- the hair parted in the middle and drawn back smooth,
plaited, and the plait wound round the head like a coronet: over the brow
above the hairline, above the ears, round the back of the crown, its end
tucked under where it began (a fashion of every century of the game's
borrowing; it carves beautifully -- a ring of slanted lobes on a plain cap).

Params: `ribbon` -- a ribbon plaited in (every third lobe TRIM, painted
extras.trim_hex; head_plan gives noble women one)."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:crown_braid"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
BIND = {Z_SCALP: ("surface", (HEAD,))}
R = 0.019
# where the coronet runs, h by |azimuth|: over the brow just above the
# hairline, above the ears, round the back of the crown
CROWN = [(0, 0.835), (35, 0.82), (70, 0.77), (100, 0.72), (135, 0.69), (180, 0.68)]


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (bug batch 11-15)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    capm = plaitkit.cap(body)
    head = hk.Head(body)
    # from behind the left ear round the front to behind the right ear and
    # on round the back, overlapping where it began (the end tucked under)
    alphas = np.radians(np.linspace(-200.0, 175.0, 96))
    hs = hk.knots(alphas, CROWN)
    pts, outs = [], []
    for k, (a, h) in enumerate(zip(alphas, hs)):
        # the tucked end runs under the start: a little lower and closer in
        tuck = hk.smoothstep(-160.0, -200.0, np.degrees(a))
        p, n = plaitkit.skull_point(head, a, h - 0.03 * tuck, plaitkit.CAP_THICK + (0.75 - 0.5 * tuck) * R)
        pts.append(p)
        outs.append(n)
    path = hm.smooth_path(np.array(pts), 140)
    out = hm.resample(np.array(outs), 140)
    n = max(10, int(round(hk.arc(path)[-1] / (1.5 * R))))
    m = tailor.Mesh()
    hm.plait(m, path, out, R, R * 0.9, n, zone=Z_SCALP, tuft=False, ribbon=bool(params.get("ribbon")))
    return hm.merge(capm, m.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral, iters=6)
