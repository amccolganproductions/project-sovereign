"""fur_mantle -- the half-circle mantle EDGED IN FUR (Lane B, the wardrobe;
slot outer, LAYER 3): the framework's mantle (mantle.py, called unchanged:
its cut, its post_fit flare and its weights) with a fur border all the way
round -- collar, both front edges and the hem.

The border is the mantle's edge row/column and its rolled edge, painted
extras.trim_hex (ermine, vair, sable...) and carved into a fat roll of
lumpy fur (wkit carve, after the fit). The inside of the mantle shows
extras.lining_hex where given (an ermine or silk lining).
"""
import numpy as np

from . import base, mantle, wkit

ID = "fur_mantle"
SLOT = "outer"
LAYER = 3
OPAQUE = True
WHO = "nobles"
BIND = mantle.BIND
post_fit = mantle.post_fit
weights = mantle.weights
HOOK_WEIGHTS = False

ROLL = 0.015          # the fur roll down the front edges and round the hem (m)
COLLAR_ROWS = 2       # grid rows (below the collar ring) the fur collar covers
COLLAR = (0.020, 0.022, 0.016)   # its carved thickness: the neck roll, then each row down
SQUASH = 0.3          # the mantle's standing collar and its band, folded down to this


def params_for(layer):
    return {"len": "ankle" if layer.get("len") in ("ankle", "floor") else "calf"}


def author(body, params):
    """The fur lies FLAT on the shoulders as one broad carved band: the
    mantle's small standing collar (and the carved band past it) is pressed
    down to a short roll at the neckline, and the first COLLAR_ROWS rows of
    the cloth -- over the shoulders, down the back and onto the chest -- are
    the fur (trim), carved thick and smooth with soft regular lobes. (The
    first version carved the standing collar's edge outward, every other
    vertex fatter: a ring of ragged white shards stood up round the neck,
    fighting the beard, the hood's cape and the chain.) The front edges and
    the hem keep the framework's carved band, as a fur roll."""
    g = wkit.channels(mantle.author(body, {"len": params.get("len", "calf")}))
    rc = g["grid_rc"]
    n = len(g["V"])
    rows, cols = rc[:, 0].max(), rc[:, 1].max()
    grid = rc[:, 0] >= 0
    rim = g["rim_src"] >= 0
    src = np.where(rim, g["rim_src"], np.arange(n))
    # the grid vertex each vertex belongs to (a band vertex: its edge vertex's)
    r_of, c_of = rc[src, 0], rc[src, 1]
    V = g["V"].copy()
    # fold the standing collar down: the collar ring and its band, pressed
    # toward the neckline vertex (row 1) under them
    idx = -np.ones((rows + 1, cols + 1), np.int64)
    idx[rc[grid, 0], rc[grid, 1]] = np.nonzero(grid)[0]
    col = r_of == 0
    base_v = V[idx[1, c_of[col]]]
    V[col] = base_v + SQUASH * (V[col] - base_v)
    g["V"] = V
    on = r_of >= 0
    front = on & ((c_of == 0) | (c_of == cols))
    fur_rows = on & (r_of <= COLLAR_ROWS)
    hem = on & (r_of == rows)
    trim = np.zeros(n)
    trim[fur_rows | front | hem] = 1.0
    # soft regular lobes along the band (period 5 columns), never vertex-to-
    # vertex alternation (that is what stood up as shards)
    lobes = 1.0 + 0.18 * np.cos(2 * np.pi * c_of / 5.0)
    carve = np.zeros(n)
    for r, c in enumerate(COLLAR):
        carve[(r_of == r) & grid] = c
    carve = carve * lobes
    edge_v = grid & (front | hem) & ~fur_rows
    lob2 = 1.0 + 0.18 * np.cos(2 * np.pi * (r_of + c_of) / 4.0)
    carve[edge_v] = ROLL * lob2[edge_v]
    # the band's rings: the outer half as thick as their edge vertex, the
    # inner half (turned under) tucked back
    rid = np.nonzero(rim)[0]
    half = len(rid) // 2
    carve[rid[:half]] = carve[src[rid[:half]]] * 1.0
    carve[rid[half:]] = carve[src[rid[half:]]] * 0.35
    g["trim"], g["carve"] = trim, carve
    # the pressed-down collar is a narrow crumpled strip whose own normals
    # point every way (carved along them it came out as torn flaps): it is
    # carved along the neckline row's normal under it
    nsrc = np.full(n, -1, np.int64)
    nsrc[col] = idx[1, c_of[col]]
    g["x_nsrc"] = nsrc
    g["x_furrow"] = np.where(on, r_of, -1).astype(np.int64)
    return g


def fit_over(P, b, body, lower):
    """wkit.finish, then the fur collar (the pressed-down collar and the rows
    it covers, with their band) smoothed a few passes: where the collar's
    band turns the corner into the front edges it came out in crumpled
    facets."""
    P = wkit.finish(P, b, body, lower, relayer=False)
    fr = b.get("x_furrow")
    if fr is not None:
        sel = (fr >= 0) & (fr <= COLLAR_ROWS)
        P = base.laplacian_smooth(P, b["faces"], sel, iters=4)
    return P
