"""robe_of_estate -- a peer's mantle of state (wardrobe variety lane P3; SHOP
ONLY; catalogue slot outer, any sex, adults; OPEN_FRONT).

The MANTLE of the robe: the framework's half-circle mantle (mantle.py, called
unchanged -- its cut thrown back over the arms, its post_fit flare and its
weights, as fur_mantle.py uses it) let down from the hips to the FLOOR, open
at the front, and TIED AT THE BREAST: two cords come out from under the cape's
front edges to a knot at the centre front, and from the knot two long cords
hang to the hips, each ending in a tassel. The mantle is the garment's dye
(velvet, samite, cloth-of-gold); its band and the cords are the trim (gold,
adapter PIECE_TRIM_FORCE); its inside the lining (the ermine or miniver the
catalogue rolls).

The deep shoulder cape of white ermine over it is its own piece,
`ermine_cape` (garment_map: the robe's `extra`), because its black tails are a
third colour: the cape is the white fur, its tails its trim.

The cords are rigid carved tubes on SPINE POINTS (wkit: vertices no face uses,
bound to the torso and pushed clear of what is under them per soul), each
ring of a cord riding on the spine point it was cut at, so a cord follows a
belly or a jack down instead of passing into it.
"""
import numpy as np

from . import base, mantle, short_cloak, wkit
from .base import Z_CAPE

ID = "robe_of_estate"
SLOT = "outer"
LAYER = 3
OPAQUE = True
WHO = "nobles"
BIND = mantle.BIND
post_fit = mantle.post_fit
weights = mantle.weights
HOOK_WEIGHTS = True             # the cords take their spine points' final weights

FLOOR = 0.012          # the hem's lowest edge above the floor (m, neutral)
CORD_R = 0.0048
KNOT_DROP = 0.04       # the knot under the chest joint
HANG = 0.30            # the hanging cords' length from the knot
CORD_X = 0.085         # where the cords come out from under the cape's front edges
EASE = 0.032           # the cords' spine points off the neutral's skin (over a tunic)


def params_for(layer):
    return {}


def _on_front(body, x, y, ease):
    """The point of the neutral's front at (x, y), lifted `ease` off it."""
    m = (np.abs(body.V[:, 0] - x) < 0.025) & (np.abs(body.V[:, 1] - y) < 0.025) & (body.V[:, 2] > 0)
    z = body.V[m, 2].max() if m.any() else 0.12
    return np.array([x, y, z + ease])


def _cord(path, n_per=1):
    """A cord along `path` (k, 3): wkit.tube, each ring riding on its path point."""
    V, F, rings = wkit.tube(path, np.array([0.0, 0.0, 1.0]), CORD_R, CORD_R, sides=6)
    owner = np.full(len(V), len(path) - 1)
    owner[rings.ravel()] = np.repeat(np.arange(len(path)), rings.shape[1])
    owner[len(rings.ravel())] = 0                      # the start cap's centre
    return V, F, owner


def author(body, params):
    g = wkit.channels(mantle.author(body, {"len": "ankle"}))
    V = g["V"].copy()
    # let it down to the floor: below the hips every point dropped in
    # proportion (the columns fall straighter, the flare is the mantle's)
    y_top = body.y_hip
    y_low = V[:, 1].min()
    k = (y_top - FLOOR) / (y_top - y_low)
    lo = V[:, 1] < y_top
    V[lo, 1] = y_top - (y_top - V[lo, 1]) * k
    g["V"] = V

    # --- the cords and tassels
    yk = body.joint("chest")[1] - KNOT_DROP
    knot = _on_front(body, 0.0, yk, EASE + 0.004)
    paths = []
    for sx in (1.0, -1.0):
        a = _on_front(body, sx * CORD_X, yk + 0.025, EASE)
        t = np.linspace(0, 1, 6)[:, None]
        p = a + t * (knot - a)
        p[:, 2] += 0.006 * np.sin(np.pi * t[:, 0])     # a little slack, standing off the chest
        paths.append(p)
    for sx in (1.0, -1.0):
        ys = yk - np.linspace(0.01, HANG, 9)
        p = np.array([_on_front(body, sx * (0.010 + 0.018 * (yk - y) / HANG), y, EASE + 0.006) for y in ys])
        paths.append(p)
    for p in paths:
        sp = wkit.append_piece(g, p, np.zeros((0, 3), np.int64), Z_CAPE)
        Vc, Fc, owner = _cord(p)
        ids = wkit.append_piece(g, Vc, Fc, Z_CAPE, trim=1.0)
        g["hook"][ids] = sp[owner]
    # the knot and the two tassels (a cap and a fringed body each)
    sp = wkit.append_piece(g, knot[None], np.zeros((0, 3), np.int64), Z_CAPE)
    R = np.eye(3)
    Vk, Fk = wkit.superq(knot + np.array([0, 0, 0.004]), R, (0.017, 0.014, 0.010), e=0.7, nu=8, nv=4)
    wkit.append_piece(g, Vk, Fk, Z_CAPE, trim=1.0, hook=sp[0])
    for p in paths[2:]:
        end = p[-1]
        sp = wkit.append_piece(g, end[None], np.zeros((0, 3), np.int64), Z_CAPE)
        Vt, Ft = wkit.superq(end - np.array([0, 0.012, 0]), R, (0.009, 0.010, 0.009), e=0.8, nu=8, nv=3)
        wkit.append_piece(g, Vt, Ft, Z_CAPE, trim=1.0, hook=sp[0])
        Vt, Ft = wkit.superq(end - np.array([0, 0.045, 0]), R, (0.014, 0.028, 0.012), e=0.55, nu=10, nv=4)
        wkit.append_piece(g, Vt, Ft, Z_CAPE, trim=1.0, hook=sp[0])
    return g


def fit_over(P, b, body, lower):
    """After post_fit and fit.cloak_rest (which lay the cords' cloth-less
    vertices about with the shoulders): the spine points placed clear of the
    layers under them, the cords and tassels put back rigidly on them."""
    return wkit.finish(short_cloak.clear_under(P, b, body, lower), b, body, lower, relayer=False)
