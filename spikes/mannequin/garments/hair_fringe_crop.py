"""hair:fringe_crop -- a short crop with a THICK FRINGE combed forward over the
brow: the mass fullest at the front of the crown and carried forward to end
low on the forehead in a few heavy blunt lobes, short over the ears and at the
nape (to the collar at `len: collar`). Not the Norman bowl, whose edge is one
hard level line all round: here the line falls from the nape up over the ears
and forward to the brow, and only the fringe is cut in locks.
Params: `len` cropped (default) | collar; `tex` straight | wavy | curly;
`under: "hat"` -> cut at a brimmed hat's band; `under: "coif"` -> the cropped
fringe below a coif's edge (hair_cropped's)."""
from . import hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:fringe_crop"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "all"
BIND = {Z_SCALP: ("surface", (HEAD,)), hk.Z_FALL: ("surface", (HEAD,)),
        hk.Z_BACK: ("surface", (HEAD, hk.NECK))}

# h by |azimuth|: the fringe low on the brow (the bowl's is 0.67, cropped's 0.71), up the temple,
# over the ear, down to the nape
LINE = [(0, 0.635), (18, 0.64), (32, 0.66), (46, 0.64), (58, 0.57), (70, 0.49), (80, 0.42),
        (90, 0.50), (100, 0.58), (112, 0.58), (124, 0.47), (136, 0.33), (152, 0.19),
        (166, 0.13), (180, 0.12)]
# ... and to the collar: the sides over the ear, the back to the nape's foot
COLLAR = [(0, 0.635), (18, 0.64), (32, 0.66), (46, 0.62), (58, 0.52), (70, 0.42), (84, 0.34),
          (100, 0.36), (116, 0.30), (132, 0.16), (150, 0.04), (166, -0.02), (180, -0.03)]


def thick(h, a):
    """Full over the front of the head, the fringe standing off the brow (not on the very
    crown, where the columns meet and a kippah sits)."""
    import numpy as np
    front = hk.smoothstep(0.35, 0.95, np.cos(a))
    return (0.009 + 0.006 * hk.smoothstep(0.5, 0.9, h)
            + 0.008 * front * hk.smoothstep(0.62, 0.76, h) * hk.smoothstep(0.98, 0.86, h))


def lobes(deg):
    """The lobes are the fringe's: full on the brow, a little at the sides, none behind."""
    return 0.25 + 0.75 * hk.smoothstep(60.0, 30.0, deg)


def author(body, params):
    if params.get("under") == "hat":
        # under a brimmed hat: the style's own mass, cut at the hat's band (as hair_plait)
        own = {k: v for k, v in params.items() if k not in ("under", "edge")}
        return hm.cut_under_hat(author(body, own), body, hm.hat_band(params["edge"]), press=0.004)
    if params.get("under") == "coif":
        # what shows below a coif's edge is the cropped fringe (its own cut)
        from . import hair_cropped
        return hair_cropped.author(body, {"under": "coif"})
    line = COLLAR if params.get("len") == "collar" else LINE
    tex = params.get("tex", "straight")
    kw = dict(knob=0.034, knob_depth=0.010) if tex == "curly" else {}
    return hm.hug_mass(body, line=hm.line_fn(line), thick=thick, n_locks=14, cpl=4,
                       n_rows=22 if tex == "curly" else 13, tex=tex, groove=0.007,
                       curl=(0.0065, 0.009), wave=(0.22, 0.08), start=0.0, ramp=0.03,
                       locks=0.022, lock_widths=(0.03, 0.05), locks_w=lobes, **kw)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
