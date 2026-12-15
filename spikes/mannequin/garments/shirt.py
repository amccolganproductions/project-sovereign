"""shirt -- the full-sleeved linen shirt (Lane B, the wardrobe; LAYER 1), worn
under the sleeveless overtunic so its sleeves and its neck show, pale.

Loose through the body, a round neck at the base of the neck (rolled), and
FULL sleeves: close at the shoulder, widening down the arm into a bag that
blouses over a narrow WRIST BAND (a carved raised cuff) -- the sleeve "falls"
toward the wrist as cloth does on a hanging arm. Its skirt reaches the upper
thigh: under a knee-length overtunic it is hidden (and dropped), under a
hip-length one its hem shows a hand's breadth below.
"""
import numpy as np

from . import base, cut, wkit
from .base import TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "shirt"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = ("hose",)
HANG = False                    # fit.shape_on_body: hung in fit_over instead (wkit.hang_torso)
WHO = "men"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

TORSO_EASE = 0.013
CUFF_LEN = 0.035


def params_for(layer):
    return {}


def cinch(body):
    """fit.hang: the belt over the overtunic holds the shirt in at the same line."""
    return body.joint("hips")[1] + 0.075


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01

    def ease(V, A):
        return np.where(A["arm"] > 0.5, wkit.full_sleeve(body, V, 0.011, 0.030, 0.006), TORSO_EASE)

    fields = [cut.neck_field(body, cut=0.37)[0], cut.arm_field(body, "L", "wrist", 0.012),
              cut.arm_field(body, "R", "wrist", 0.012), cut.off_arms(lambda V, A: V[:, 1] - hip_y)]
    m, loops, A = wkit.bodice(body, fields, ease, hip_y - 0.04, smooth_iters=12,
                              loop_keep={"hem": 4, "neck": 4, "arm_L": 2, "arm_R": 2})
    nb = len(m.V)
    wd = wkit.wrist_distance(body, m.V[:nb])
    m.carve[:nb] = 0.0045 * base.smoothstep(CUFF_LEN + 0.006, CUFF_LEN - 0.002, wd) * (A["arm"] > 0.5)
    wkit.lip(m, loops["neck"], Z_NECK, roll=0.004, depth=0.009)
    wkit.lip(m, loops["arm_L"], Z_CUFF, roll=0.005, depth=0.010)
    wkit.lip(m, loops["arm_R"], Z_CUFF, roll=0.005, depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    hem, rows = cut.skirt2(m, body, loops["hem"], hem_y=body.crotch_y - 0.08, flare_deg=8.0, n_rows=3,
                           ease=0.022, flutes=10, flute_amp=0.009, obstacles=body.V[lower], cols=44)
    wkit.lip(m, hem, Z_HEM, roll=0.005, depth=0.014)
    return m.arrays()


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.3)
    return np.where(sk[:, None], W2, W_bound)


def fit_over(P, b, body, lower):
    return wkit.finish(P, b, body, lower, hang=True)
