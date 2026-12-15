"""hair:queue -- a man's hair drawn straight back from the brow (no parting),
smooth over the crown and gathered at the nape, tied there with a wrapped
band, and the tail hanging down the middle of the back between the shoulders:
three heavy tapered locks side by side, the middle one longest.
Params: `len` shoulder (the tail to below the collar) | long (default: to the
shoulder blades) | waist; `tex` straight | wavy | curly (the tail's locks);
`on` -- wardrobe pieces the tail lies ON (head_plan.HAIR_ON);
`under: "hat"` -> cut at a brimmed hat's band."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit, lockkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "hair:queue"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}
TIE_H = 0.24           # where the hair is gathered and tied (h, the back midline; the cap ends at 0.13)
W0, D0 = 0.034, 0.020  # the tail's width and depth at the tie


def tail_end(head, kind):
    if kind == "shoulder":
        return head.y_shoulder - 0.09
    if kind == "waist":
        return head.y_hip + 0.10
    return head.y_shoulder - 0.40 * (head.y_shoulder - head.y_hip)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]), press=0.004)
    head = hk.Head(body)
    # the cap: plaitkit's line, drawn back unparted (grooves running back to the tie)
    capm = hm.hug_mass(body, line=hm.line_fn(plaitkit.CAP_LINE),
                       thick=lambda h, a: plaitkit.CAP_THICK + 0.004 * hk.smoothstep(0.5, 0.85, h),
                       n_locks=12, cpl=4, n_rows=11, groove=plaitkit.CAP_GROOVE, curl=(0.0045, 0.007),
                       start=0.02, ramp=0.05, locks=0.010,
                       locks_w=lambda deg: hk.smoothstep(95.0, 70.0, deg))
    path, out, y_scalp = plaitkit.back_path(head, 0.5 * D0, tail_end(head, params.get("len", "long")),
                                            h_start=TIE_H, on=params.get("on"))
    tex = params.get("tex", "straight")
    T = np.gradient(path, axis=0)
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    S = np.cross(T, out)
    S /= np.maximum(np.linalg.norm(S, axis=1, keepdims=True), 1e-9)
    u = hk.arc(path) / hk.arc(path)[-1]
    m = tailor.Mesh()
    # (offset across in tail widths, share of the length, width, depth, set back under the middle)
    for k, (off, share, w, d, back) in enumerate(((0.0, 1.0, 1.0, 1.0, 0.0), (0.30, 0.86, 0.70, 0.85, 0.25),
                                                  (-0.30, 0.80, 0.70, 0.85, 0.25))):
        n = max(8, int(round(share * len(path))))
        P = (path + S * (off * W0 * (0.6 + 0.7 * u))[:, None]
             - out * (back * 0.5 * D0 * hk.smoothstep(0.0, 0.2, u))[:, None])[:n]
        lockkit.lock(m, P, out[:n], W0 * w, D0 * d, Z_BACK, tex, phase=1.7 * k, n=max(16, n // 2))
    # the tie: a wrapped band across the tail just below where it is gathered
    i = int(np.argmin(np.abs(u - 0.06)))
    hm.half_ovoid(m, path[i], T[i] * 0.006, S[i] * 0.62 * W0, out[i] * 0.62 * D0, nu=8, nv=3, zone=Z_BACK)
    tail = m.arrays()
    # what lies on the cap is bound to the head (as a plait's root lobes)
    tail["zone"] = np.where(tail["V"][:, 1] > y_scalp, Z_SCALP, tail["zone"])
    return hm.merge(capm, tail)


fit_over = hm.refit


def weights(W, g, neutral):
    return plaitkit.root_weights(W, g, neutral, Z_BACK, iters=6)
