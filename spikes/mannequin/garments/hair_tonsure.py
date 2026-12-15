"""hair:tonsure -- the clerical crown: the top of the head shaven in a round,
leaving a thick carved ring of hair (the corona) above the ears, cut short at
the back to the nape and in a short fringe at the forehead; the locks run
down from the shaven edge. Params: `tex` straight | wavy | curly."""
from . import hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:tonsure"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "clergy"
BIND = {Z_SCALP: ("surface", (HEAD,))}

# the shaven round: a little higher at the front than the back
CROWN = [(0, 0.87), (90, 0.85), (180, 0.82)]
RING = [(0, 0.69), (24, 0.69), (40, 0.68), (56, 0.61), (68, 0.53), (76, 0.45), (82, 0.41),
        (90, 0.51), (98, 0.59), (110, 0.60), (120, 0.51), (130, 0.37), (148, 0.21),
        (165, 0.15), (180, 0.14)]


def author(body, params):
    tex = params.get("tex", "straight")
    kw = dict(knob=0.026, knob_depth=0.006) if tex == "curly" else {}
    return hm.hug_mass(body, line=hm.line_fn(RING), top=hm.line_fn(CROWN),
                       thick=lambda h, a: 0.010 + 0.002 * hk.smoothstep(0.4, 0.7, h),
                       n_locks=18, cpl=4, n_rows=12 if tex == "curly" else 7, tex=tex,
                       groove=0.006, curl=(0.0055, 0.008), start=0.0, ramp=0.015,
                       wave=(0.3, 0.05), **kw)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
