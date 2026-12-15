"""hair:norse_knot -- the knot of the Viking-age women's figures: the hair
drawn back smooth (the carved cap, plaitkit.cap) and tied at the back of the
head in a KNOT that stands out from it (two turns round a domed centre,
plaitkit.knot), the tail falling from under the knot down the middle of the
back as one broad carved lock (lockkit.lock), its end drawn to a blunt point.

Params: `len` shoulder | long (default) | waist -> the tail's length (and the
knot's size); `tex` straight | wavy | curly -> the tail's; `on` -- wardrobe
pieces the tail lies ON (head_plan.HAIR_ON); `under: "hat"` -> cut at a
brimmed hat's band."""
import numpy as np

from . import tailor, hairmass as hm, plaitkit, lockkit
from . import headkit as hk
from .headkit import Z_SCALP, Z_BACK, HEAD, NECK, TORSO

ID = "hair:norse_knot"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "women"
FAITHS = ("rel_norse",)
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_BACK: ("surface", (TORSO, NECK, HEAD))}

KNOT_H = 0.44           # the knot on the back of the head (h: chin 0, crown 1; below the occiput,
                        # clear under the rim of a fillet or a hat: at 0.47 its dome stood out under it)
# (knot ring radius, lobe radius, tail width) by length
SIZE = {"shoulder": (0.022, 0.0125, 0.060), "long": (0.024, 0.0130, 0.068),
        "waist": (0.026, 0.0135, 0.074)}
TAIL_DEPTH = 0.026
TAIL_H = 0.44           # where the tail leaves the cap, just under the knot (its path clears a hood thrown back)


def tail_end(head, kind):
    if kind == "shoulder":
        return head.y_shoulder - 0.10
    if kind == "waist":
        return head.y_hip + 0.10
    return head.y_shoulder - 0.42 * (head.y_shoulder - head.y_hip)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]))
    head = hk.Head(body)
    capm = plaitkit.cap(body)
    kind = params.get("len", "long")
    R1, r1, width = SIZE.get(kind, SIZE["long"])
    # the tail: from under the knot, down over the cap and the nape, down the back, lying on it
    r = 0.5 * TAIL_DEPTH
    path, out, y_scalp = plaitkit.back_path(head, r, tail_end(head, kind), h_start=TAIL_H,
                                            on=params.get("on"))
    t = tailor.Mesh()
    # (out straight back all the way: lockkit.lock resamples its out directions by their own arc)
    out = np.tile([0.0, 0.0, -1.0], (len(path), 1))
    lockkit.lock(t, path, out, width, TAIL_DEPTH, Z_BACK, tex=params.get("tex", "straight"),
                 tip=0.22, sides=9, wave=(0.008, 0.11))
    t.zone[t.V[:, 1] > y_scalp] = Z_SCALP
    # the knot, standing out from the back of the head over the tail's root
    p, nn = plaitkit.skull_point(head, np.pi, KNOT_H, plaitkit.CAP_THICK)
    near = head.S + head.SN * (plaitkit.CAP_THICK + 0.003)
    near = near[np.linalg.norm(near - p, axis=1) < 0.09]
    k = tailor.Mesh()
    plaitkit.knot(k, head, p, nn, R1, r1, lean=(0.0, 0.1, 0.0), near=near, dome_h=0.020,
                  second=0.55, n_lobes=7)
    return hm.merge(capm, t.arrays(), k.arrays())


fit_over = hm.refit


def weights(W, g, neutral):
    return plaitkit.root_weights(W, g, neutral, Z_BACK, iters=6)
