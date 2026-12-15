"""houppelande -- the voluminous gown of the late century (catalogue: slot
outer, noble; `len` knee or floor; wide sleeves).

Loose and full, gathered in at the natural waist (where it is belted) so the
cloth stands in deep organ-pipe folds below; a HIGH standing collar up the
neck; very wide funnel sleeves opening from the elbow to a broad mouth at the
wrist. Worn over a cote or kirtle. Its LAYER is 2, not a cloak's 3: fit's
arms-down check for LAYER >= 3 pushes a cloak clear of the hanging arms, which
would balloon a gown whose own sleeves hold those arms. Drops what it covers.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF, Z_EDGE

ID = "houppelande"
SLOT = "outer"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True
WHO = "noble"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_EDGE: ("surface", (NECK, TORSO)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
fit_over = cut.relayer          # layered from the binding, clear of the rim trap (cut.relayer)


def params_for(layer):
    return {"len": "knee" if layer.get("len") == "knee" else "floor", "sleeve": "wide"}


def waist_y(body):
    """Where it is gathered and belted: the waist_belt's own height."""
    return body.joint("hips")[1] + 0.075


cinch = waist_y                 # fit.hang: gathered in at the belt
GATHERS = (12, 0.012)           # ... in soft folds above and below it


def author(body, params, dag=None):
    # dag (2026-12-10, wardrobe variety lane P4): dagged_houppelande.py's own
    # edges -- {"sleeve": fn(m, body, cuff loop, side), "hem": fn(m, body, hem
    # loop), "hem_lift": m}. None (every caller but that one): this gown, as it was.
    length = params.get("len", "floor")
    hip_y = body.joint("hips")[1] + 0.01
    y_w = waist_y(body)
    # the funnel sleeve FALLS: from the elbow it opens on the side that hangs
    # when the arm is lowered, and its mouth hangs well past the hand
    fall = cut.falling_sleeve(body, lambda s, f: 0.12 * f ** 1.5 + 0.01 * s, under=0.3)

    def ease(V, A):
        y = V[:, 1]
        # loose above the belt, gathered at it, standing out below it
        torso = 0.034 - 0.022 * np.exp(-((y - y_w) / 0.03) ** 2) \
            + 0.012 * np.exp(-((y - (y_w + 0.08)) / 0.06) ** 2)
        sl = 0.016 + fall(V, A)
        return np.where(A["arm"] > 0.5, sl, torso)

    # a high neck: cut far up the neck's weight
    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=cut.neck_field(body, cut=0.62),
                              smooth_iters=14, tsnap=0.3, wrist_margin=0.02)
    F = lambda: np.array(m.F)
    # the standing collar: the neckline carried up the neck, a little clear of it
    neck = loops["neck"]
    P0 = m.V[neck]
    c = P0.mean(0)
    up = np.array([0.0, 1.0, 0.0])
    # a clean ring, an ellipse round the neck standing clear -- high behind,
    # dropping and opening out at the front: a level collar came up through
    # the chin (the dark notch and the poke at the collar's front)
    rxz = base.lowpass_loop((P0 - c)[:, [0, 2]], keep=2)
    th = np.arctan2(rxz[:, 0], rxz[:, 1])
    front = np.clip(np.cos(th), 0, 1) ** 1.2
    rxz = rxz * (1.1 + 0.28 * front)[:, None]
    ring = np.c_[c[0] + rxz[:, 0], P0[:, 1].max() + 0.035 - 0.065 * front, c[2] + rxz[:, 1]]
    top = m.add(ring, Z_EDGE)
    m.faces(base.strip(neck, top))
    # the collar's top: a thick band (the fur, when it is trimmed)
    e, n = tailor.edge_directions(m.V, F(), top)
    tailor.edge_band(m, top, e, n, Z_EDGE, width=0.012, proud=0.006, roll=0.006, depth=0.012)
    for side in ("L", "R"):
        if dag is not None:
            dag["sleeve"](m, body, loops[f"arm_{side}"], side)
            continue
        loop = cut.sleeve_mouth(m, body, loops[f"arm_{side}"], side, length=0.13, flare=0.15)
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.035, proud=0.007, roll=0.006, depth=0.014)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    band = 0.04
    if length == "knee":
        hem_y, rows = body.y_knee - 0.03 + band, 4
    else:
        hem_y, rows = 0.014 + band, 5
    if dag is not None:
        hem_y += dag["hem_lift"]
    # organ-pipe folds: many, deep, sharp
    hem, rows_ = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=19.0, n_rows=rows, ease=0.06,
                            flute_amp=0.08,
                            obstacles=cut.skirt_obstacles(body, hip_y) if length != "knee" else body.V[lower],
                            cols=True, pleats=dict(n=14, seed=cut.seed_of(ID, length), sharp=0.45))
    if dag is not None:
        dag["hem"](m, body, hem)
        return m.arrays()
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.008, roll=0.007, depth=0.02)
    return m.arrays()


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
    return np.where(sk[:, None], W2, W_bound)
