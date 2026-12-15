"""habit -- the religious habit (catalogue: slot body, clergy; floor, wide).

Floor-length and loose, heavy wool: the body hangs loose from the shoulders,
gathered in at the natural waist where the knotted cord (cord.py) ties it,
bloused a little above; wide monastic sleeves opening to a broad bell at the
wrist; a skirt of heavy folds to the floor. The neckline is a plain round
neck at the base of the neck, so a hood (the heads lane's `cowl`) can lie on
the shoulders over it.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "habit"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = True
WHO = "clergy"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
fit_over = cut.relayer          # layered from the binding, clear of the rim trap (cut.relayer)


def cinch_y(body):
    """Where the cord ties the habit in: the natural waist."""
    return body.joint("hips")[1] + 0.105


cinch = cinch_y                 # fit.hang: held in by the cord
GATHERS = (9, 0.010)            # ... and gathered above and below it


def params_for(layer):
    return {"len": "floor", "sleeve": "wide"}


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01
    y_c = cinch_y(body)
    # the wide monastic sleeve FALLS: a deep bag toward the wrist on the side
    # that hangs when the arm is lowered, and a mouth that hangs past the hand
    fall = cut.falling_sleeve(body, lambda s, f: 0.08 * s ** 2.2, under=0.25)

    def ease(V, A):
        y = V[:, 1]
        torso = 0.034 - 0.024 * np.exp(-((y - y_c) / 0.035) ** 2) \
            + 0.010 * np.exp(-((y - (y_c + 0.07)) / 0.05) ** 2)
        sl = 0.014 + fall(V, A)
        return np.where(A["arm"] > 0.5, sl, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=cut.neck_field(body, cut=0.3),
                              smooth_iters=14, tsnap=0.35, wrist_margin=0.02)
    F = lambda: np.array(m.F)
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.014, proud=0.004, roll=0.005, depth=0.012)
    for side in ("L", "R"):
        loop = cut.sleeve_mouth(m, body, loops[f"arm_{side}"], side, length=0.08, flare=0.18)
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.024, proud=0.005, roll=0.005, depth=0.012)
    band = 0.026
    # heavy wool: few, broad, deep folds
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=0.02 + band, flare_deg=9.0, n_rows=5, ease=0.04,
                           flute_amp=0.06, obstacles=cut.skirt_obstacles(body, hip_y), cols=True,
                           pleats=dict(n=8, seed=cut.seed_of(ID), sharp=0.6))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.005, roll=0.006, depth=0.018)
    return m.arrays()


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
    return np.where(sk[:, None], W2, W_bound)
