"""ermine_cape -- the deep shoulder cape of white ermine of the robe of estate
(wardrobe variety lane P3; drawn only as the robe's `extra` in garment_map;
slot outer, LAYER 3.3: over the robe's mantle, under a chain of office).

A round cape of fur from a small standing collar over the robe's own collar,
down over the shoulders and the upper arms to the ELBOWS all round, meeting
at the throat and parting below it in a narrow inverted V at the front (the
robe's cords and knot show in it). Cut as the short cloak is
(short_cloak.cloak_grid: a hull-drape chain per azimuth), over the neutral
posed arms down, the tunics and the robe's mantle as it is authored, so it
lies on the mantle's shoulders. Weighted like the lunar mantlet (its sides
follow the upper arms a little, never the forearms).

The pelt is the cape's own colour (adapter PIECE_FIXED: ermine white, fabric
fur), carved after the fit into soft regular lobes, thick at the collar; its
BLACK TAILS are its trim (adapter PIECE_TRIM_FORCE): single grid vertices in
staggered rows, each carved up a little as a tuft. The edge band is the white
fur, rolled thick.
"""
import numpy as np

from . import base, cut, lunar_mantlet, mantle, robe_of_estate, short_cloak, wkit
from .base import Z_CAPE, Z_EDGE, Z_HEM, Z_SKIRT

ID = "ermine_cape"
SLOT = "outer"
LAYER = 3.3
OPAQUE = True
WHO = "nobles"
BIND = lunar_mantlet.BIND
weights = lunar_mantlet.weights
HOOK_WEIGHTS = False

N_COLS = 61
N_ROWS = 8
OPEN_COLLAR = 3.0      # half-angle of the front opening at the throat (deg)
OPEN_LOW = 17.0        # ... at the hem (an inverted V)
FUR = 0.010            # carved thickness of the pelt (m)
LOBE = 0.005           # ... added on its soft lobes
TAIL = 0.004           # ... and on a tail
TAIL_ROWS = (2, 4, 6)
TAIL_EVERY = 5


def params_for(layer):
    return {}


def author(body, params):
    y_hem = 0.5 * (body.joint("forearm.L")[1] + body.joint("forearm.R")[1]) - 0.015
    Vpose = mantle._arms_down_neutral(body)
    head = body.region([("head",)])
    robe = robe_of_estate.author(body, {})
    used = np.zeros(len(robe["V"]), bool)
    used[np.asarray(robe["F"]).ravel()] = True
    rv = robe["V"][used & (robe["hook"] < 0)]
    obst = np.vstack([Vpose[~head], short_cloak.under_layer(body, short_cloak.UNDER), rv + 0.0])
    g, ids = short_cloak.cloak_grid(body, y_hem, 0.0, OPEN_COLLAR, OPEN_LOW, 1.0, N_COLS, N_ROWS, 0.012,
                                    0.03, 1, 0.0, 0, obst=obst, cape_rows=N_ROWS)
    # (one zone for the cape's grid rows above the hem row would bind it to
    # the trunk alone: the rows below the shoulders bind like the mantlet's)
    rc = g["grid_rc"]
    r_of = rc[:, 0]
    grid = r_of >= 0
    g["zone"][grid & (r_of >= 3)] = Z_SKIRT
    g["zone"][grid & (r_of == r_of.max())] = Z_HEM
    rim = g["rim_src"] >= 0
    g["zone"][rim] = g["zone"][g["rim_src"][rim]]
    n = len(g["V"])
    src = np.where(rim, g["rim_src"], np.arange(n))
    r_s, c_s = rc[src, 0], rc[src, 1]
    # the pelt: soft regular lobes, thick at the collar
    lobes = 0.5 + 0.5 * np.cos(2 * np.pi * c_s / 4.0 + np.pi * (r_s % 2))
    carve = FUR + LOBE * lobes + 0.006 * base.smoothstep(2.0, 0.0, r_s)
    # the black tails: staggered single vertices, raised a little
    tail = np.zeros(n, bool)
    for k, r in enumerate(TAIL_ROWS):
        tail |= grid & (r_of == r) & ((rc[:, 1] + 2 * k) % TAIL_EVERY == 2)
    carve[tail] += TAIL
    trim = np.zeros(n)
    trim[tail] = 1.0
    # the band's rings: the outer as thick as their edge, the turned-under one tucked back
    rid = np.nonzero(rim)[0]
    half = len(rid) // 2
    carve[rid[half:]] *= 0.35
    g["trim"], g["carve"] = trim, carve
    return g


def post_fit(P, b, body):
    """Every column keeps flaring to the hem (short_cloak.flare_columns, no folds: fur is stiff)."""
    return short_cloak.flare_columns(P, b, body, 2, 1, 0.0, 0, 0.0)


def fit_over(P, b, body, lower):
    """After post_fit and fit.cloak_rest: the pelt carved on along the fitted
    normals, the collar rows smoothed a little (fur_mantle.fit_over)."""
    P = wkit.finish(short_cloak.clear_under(P, b, body, lower), b, body, lower, relayer=False)
    rc = b["grid_rc"]
    sel = (rc[:, 0] >= 0) & (rc[:, 0] <= 1)
    return base.laplacian_smooth(P, b["faces"], sel, iters=3)
