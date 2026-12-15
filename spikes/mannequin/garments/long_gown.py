"""long_gown -- the older burgess's, lawyer's and councillor's gown (wardrobe
variety lane P3; catalogue slot body, men, adults; `sleeve` wide / tight,
`fitting` close / loose).

A man's sober gown, not the lady's fitted gown (gown.py: square neck, fitted
bodice) and not a monk's habit (habit.py: plain round neck, floor length): it
stands up round the neck in a low STANDING COLLAR, is closed down the centre
front by a buttoned placket (carved, a raised strip from the collar to the
hem), and falls full to the ANKLE in a few broad, sober folds (no organ pipes:
that is the houppelande's). Collar, cuffs and hem are bound in a broad band
(the trim colour: the budge, coney or vair the catalogue rolls, else a
darker band of the cloth). It is worn
  close   belted at the waist, gathered a little above and below the belt;
  loose   unbelted, hanging straight from the chest and full to the hem.
Sleeves: `wide` full, falling open to a broad mouth past the wrist (as the
cote's, fuller); `tight` close to the wrist with a deep turned-back cuff.

LAYER 1 (a body garment: the jack, a tabard or a cloak go over it).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import (TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM,
                   Z_NECK, Z_CUFF, Z_EDGE)

ID = "long_gown"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = True
WHO = "men"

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

HEM_BAND = 0.034
PLACKET = 0.0035         # the buttoned front's carved height (m)
PLACKET_W = 0.013        # ... half-width


def params_for(layer):
    return {"sleeve": "tight" if layer.get("sleeve") == "tight" else "wide",
            "fitting": "loose" if layer.get("fitting") == "loose" else "close"}


def belt_y(body):
    return body.joint("hips")[1] + 0.075


cinch = belt_y                   # fit.hang: held in where the belt sits (a loose gown's ease keeps it full there)
GATHERS = (8, 0.008)


def placket(body, V):
    """The buttoned front: a raised strip down the centre front."""
    zc = body.joint("spine_mid")[2]
    front = base.smoothstep(zc + 0.02, zc + 0.06, V[:, 2])
    return PLACKET * np.exp(-(V[:, 0] / PLACKET_W) ** 4) * front


def author(body, params):
    wide = params.get("sleeve", "wide") == "wide"
    loose = params.get("fitting", "close") == "loose"
    hip_y = body.joint("hips")[1] + 0.01
    yb = belt_y(body)
    y_chest = body.joint("chest")[1]
    fall = cut.falling_sleeve(body, lambda s, f: 0.085 * s ** 1.6 + 0.02 * f) if wide else None

    def ease(V, A):
        y = V[:, 1]
        if loose:
            # straight from the chest: fuller as it falls to the hips
            torso = 0.026 + 0.020 * base.smoothstep(y_chest, hip_y, y)
        else:
            torso = 0.028 - 0.017 * np.exp(-((y - yb) / 0.03) ** 2) \
                + 0.008 * np.exp(-((y - (yb + 0.07)) / 0.05) ** 2)
        sl = 0.012 + (fall(V, A) if wide else 0.0)
        return np.where(A["arm"] > 0.5, sl, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=cut.neck_field(body, cut=0.55),
                              smooth_iters=14, tsnap=0.3, wrist_margin=0.02)
    F = lambda: np.array(m.F)
    nb = len(m.V)
    # the standing collar: the neckline carried up the neck a little, clear of
    # it, lower at the front (houppelande.py's, a third as high)
    neck = loops["neck"]
    P0 = m.V[neck]
    c = P0.mean(0)
    rxz = base.lowpass_loop((P0 - c)[:, [0, 2]], keep=2)
    th = np.arctan2(rxz[:, 0], rxz[:, 1])
    front = np.clip(np.cos(th), 0, 1) ** 1.2
    rxz = rxz * (1.08 + 0.12 * front)[:, None]
    ring = np.c_[c[0] + rxz[:, 0], P0[:, 1].max() + 0.012 - 0.03 * front, c[2] + rxz[:, 1]]
    top = m.add(ring, Z_EDGE)
    m.faces(base.strip(neck, top))
    e, n = tailor.edge_directions(m.V, F(), top)
    tailor.edge_band(m, top, e, n, Z_EDGE, width=0.012, proud=0.006, roll=0.006, depth=0.012)
    for side in ("L", "R"):
        loop = loops[f"arm_{side}"]
        if wide:
            loop = cut.sleeve_mouth(m, body, loop, side, length=0.10, flare=0.22)
        e, n = tailor.edge_directions(m.V, F(), loop)
        # a deep turned-back cuff on a close sleeve; a broad bound mouth on a wide one
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.034 if not wide else 0.026, proud=0.006,
                         roll=0.006, depth=0.014)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    hem_y = body.y_ankle + 0.035 + HEM_BAND
    # a few broad sober folds; fuller behind than in front
    flare = (lambda t: 9.0 + 3.0 * (1 - np.cos(t)) / 2) if not loose else (lambda t: 11.0 + 3.0 * (1 - np.cos(t)) / 2)
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=flare, n_rows=6, ease=0.035,
                           flute_amp=0.05, obstacles=cut.skirt_obstacles(body, hip_y), cols=True,
                           pleats=dict(n=9, seed=cut.seed_of(ID, "loose" if loose else "close"), sharp=0.55))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.007, roll=0.007, depth=0.018)
    g = wkit.channels(m.arrays())
    V = g["V"]
    arm = np.zeros(len(V), bool)
    arm[:nb] = A["arm"][:nb] > 0.5
    rim = g["rim_src"] >= 0
    arm[rim] = arm[g["rim_src"][rim]]
    cv = np.where(arm | (g["zone"] == Z_EDGE), 0.0, placket(body, V))
    cv[rim] = 0.0
    g["carve"] = cv
    return g


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
    return np.where(sk[:, None], W2, W_bound)


def fit_over(P, b, body, lower):
    """cut.relayer (it hangs the torso), then the placket carved on."""
    return wkit.finish(P, b, body, lower)
