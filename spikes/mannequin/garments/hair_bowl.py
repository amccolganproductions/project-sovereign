"""hair:bowl -- the Norman bowl crop of 1066: a thick carved cap cut level
all round, a straight blunt fringe on the brow, the line running over the
ears and round the back of the head, the nape shaved below it. The bluntest
silhouette in the set: one helmet of locks with a deep step at its edge.
Params: `tex` straight | wavy | curly."""
from . import hairmass as hm
from . import headkit as hk
from .headkit import Z_SCALP, HEAD

ID = "hair:bowl"
SLOT = "hair"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "men"
BIND = {Z_SCALP: ("surface", (HEAD,))}

LINE = [(0, 0.67), (40, 0.66), (70, 0.62), (100, 0.60), (140, 0.58), (180, 0.57)]


def thick(h, a):
    return 0.013 + 0.006 * hk.smoothstep(0.55, 0.9, h)


def author(body, params):
    tex = params.get("tex", "straight")
    kw = dict(knob=0.03, knob_depth=0.008) if tex == "curly" else {}
    return hm.hug_mass(body, line=hm.line_fn(LINE), thick=thick, n_locks=16, cpl=4,
                       n_rows=18 if tex == "curly" else 11, tex=tex, groove=0.008,
                       curl=(0.0085, 0.012), wave=(0.3, 0.06), **kw)


fit_over = hm.refit


def weights(W, g, neutral):
    return hk.head_weights(W, g, neutral)
