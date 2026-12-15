"""leg_wraps -- winingas: long woollen bands wound in a spiral from the ankle to
under the knee over a plain cloth leg (wardrobe variety 2026-12-10, lane P5;
slot legs, men). It takes the hose's place (the game's legs slot).

The plain leg is hose-close cloth (a little fuller over the seat and thigh,
like braies under the tunic). From the ankle to 3.5 cm under the knee the
shin is wound: the cloth stands a few millimetres prouder there and is carved
as one band spiralling up the leg, each turn's lower edge lying over the turn
below it -- a sawtooth relief whose edges are cut clean along the helix (the
mesh is split along it, loose_trousers.periodic) -- and tied off under the knee
by a dark garter (TRIM). Built and fitted exactly as loose_trousers is
(LAYER 0.5, COVERED_AS "hose", tucked into boots and shoes in fit_over): the
wound shin goes down into a boot top, the ankle into a shoe.
"""
import numpy as np

from . import base, loose_trousers as lt
from .base import Z_BODICE, Z_CUFF  # noqa: F401  (zones named in BIND)

ID = "leg_wraps"
SLOT = "legs"
LAYER = 0.5
OPAQUE = True
WHO = "men"
COVERED_AS = "hose"

BIND = lt.BIND
SKIRT_ZONES = ()

PITCH = 0.096                  # one turn of each of the two bands (m, neutral): 4.8 cm bands, two-start
EDGE = 0.10                    # the groove at each band edge, in band widths


def params_for(layer):
    return {}


def author(body, params):
    an, kn, cr = body.y_ankle, body.y_knee, body.crotch_y
    top = body.joint("hips")[1] + 0.045
    wt = kn - 0.035                                          # the wrapping's top
    g0, g1 = wt - 0.016, wt                                  # the garter tied round it
    V, F, A = lt.leg_surface(body)
    ph = lambda V: lt.helix(body, V, an, PITCH, +1.0)
    V, F, A = lt.split_lines(V, F, A, [lt.level(g0), lt.level(g1), lt.level(g0 - 0.005), lt.level(g1 + 0.005),
                                       lt.level(g1 + 0.012)]
                             + lt.periodic(ph, an + 0.004, g0))
    y = V[:, 1]
    ease = np.interp(y, [an - 0.01, an + 0.03, g0, g1, g1 + 0.012, kn + 0.05, cr, cr + 0.06, top],
                     [0.0065, 0.0075, 0.0085, 0.0095, 0.0060, 0.0065, 0.0090, 0.0080, 0.0060])
    u = np.mod(2 * ph(V), 1.0)                               # 0 .. 1 across one band, up the leg
    # each turn: deep at its lower edge (it lies over the turn below), easing
    # down toward the next turn's edge, a V groove between them
    saw = (0.35 + 0.65 * (1.0 - u)) * base.smoothstep(0.0, EDGE, u) * base.smoothstep(1.0, 1.0 - 0.5 * EDGE, u)
    wound = y < g0
    garter = (y >= g0 - 0.001) & (y <= g1 + 0.001)
    carve = np.where(wound, 0.0048 * saw, 0.0) + np.where(garter, 0.0032, 0.0)
    trim = garter.astype(float)
    pin = (y > g0 - 0.002) & (y < g1 + 0.002)
    ease = ease * np.where(y > kn, lt.inner_hold(body, V, A["N"]), 1.0)
    return lt.build(body, V, F, A, ease, carve, trim, pin=pin)


weights = lt.weights
fit_over = lt.fit_over
