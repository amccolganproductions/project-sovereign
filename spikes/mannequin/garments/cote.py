"""cote -- the loose, belted tunic (catalogue: slot body, all; the brief's
proof garment for men). Loose through the chest and cinched where a belt
sits low on the waist, sleeves to the wrist (tight, or widening to a bell for
`sleeve: wide`), a skirt from the hips to the knee (or the ankle for
`len: ankle`) with a mild flare and a few soft flutes; rolled edges.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "cote"
SLOT = "body"
LAYER = 1
OPAQUE = True
WHO = "all"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)


def cinch(body):
    """fit.hang: held in where the belt sits, low on the waist."""
    return body.joint("hips")[1] + 0.07


GATHERS = (10, 0.008)            # fit.hang: soft folds above and below the belt
# the neckline: where the neck's skin weight falls to this (Lane T: 0.3 sat
# wide and low, the shoulder slope starting at mid-trapezius; higher = closer
# round the base of the neck)
NECK_CUT = 0.42


def author(body, params):
    length = params.get("len", "knee")
    sleeve = params.get("sleeve", "tight")
    hips = body.joint("hips")
    hip_y = hips[1] + 0.01
    y_belt = hips[1] + 0.07
    wide = sleeve == "wide"
    # a wide sleeve FALLS: its fullness grows to the wrist on the side that
    # hangs down when the arm is lowered (cut.falling_sleeve)
    fall = cut.falling_sleeve(body, lambda s, f: 0.06 * s ** 1.6 + 0.016 * f) if wide else None

    def ease(V, A):
        y = V[:, 1]
        torso = 0.026 - 0.019 * np.exp(-((y - y_belt) / 0.03) ** 2) \
            + 0.008 * np.exp(-((y - (y_belt + 0.07)) / 0.05) ** 2)
        sl = 0.011 + (fall(V, A) if wide else 0.0)
        return np.where(A["arm"] > 0.5, sl, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=cut.neck_field(body, cut=NECK_CUT),
                              smooth_iters=14, tsnap=0.3, wrist_margin=0.02)
    F = lambda: np.array(m.F)
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.014, proud=0.0035, roll=0.004, depth=0.010)
    for side in ("L", "R"):
        loop = loops[f"arm_{side}"]
        if wide:
            loop = cut.sleeve_mouth(m, body, loop, side, length=0.065, flare=0.2)
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.02, proud=0.004, roll=0.004, depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    band = 0.024
    if length == "ankle":
        hem_y, flare, rows, n_pl, amp = body.y_ankle + 0.035 + band, 6.5, 6, 9, 0.045
    else:
        hem_y, flare, rows, n_pl, amp = body.y_knee - 0.05 + band, 8.0, 4, 7, 0.036
    hem, rows_ = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=flare, n_rows=rows,
                            ease=0.03, flute_amp=amp, obstacles=body.V[lower], cols=True,
                            pleats=dict(n=n_pl, seed=cut.seed_of(ID, length), sharp=0.7))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.004, roll=0.005, depth=0.016)
    return m.arrays()
