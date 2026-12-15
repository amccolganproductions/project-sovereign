"""overtunic -- the sleeveless overtunic / tabard of a working man (Lane B, the
wardrobe; LAYER 2), worn over the full-sleeved shirt (shirt.py), belted.

Wide armholes that leave the shirt's whole sleeve free, the shoulder carried a
little out over the top of the arm (a cap, as in the portraits); a round neck
cut lower than the shirt's so its pale collar shows; loose through the body,
gathered in where the belt sits with a blouse of cloth above it; a skirt to
just below the knee (`len: knee`) or to the upper thigh (`len: hip`, the
shirt's hem showing beneath). The armholes and the neck carry a carved raised
binding. Drops the shirt faces it covers.
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "overtunic"
SLOT = "over"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True
HANG = False                    # fit.shape_on_body: hung in fit_over instead (wkit.hang_torso)
SLEEVELESS = True               # cut.relayer: not layered against the shirt's sleeves
WHO = "men"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_CUFF: ("surface", (TORSO, ARMS)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)


def params_for(layer):
    return {"len": "hip" if layer.get("len") == "hip" else "knee"}


def belt_y(body):
    return body.joint("hips")[1] + 0.075


cinch = belt_y                   # fit.hang: held in where the belt sits
GATHERS = (10, 0.009)            # fit.hang: soft folds above and below the belt
HEM_BAND = 0.024


def armhole(body, side, cap=0.62, under=0.32):
    """Keep where the arm weight is under `cap` (the shoulder carried out over
    the top of the arm). With the arms HANGING in the rest pose (ship/relaxed.py)
    that line runs on down the inside of the upper arm through the closed
    armpit, leaving a band of tunic ON the arm that crossed the shirt's sleeve
    in teeth; so below the armpit the line comes in to `under`, the armhole's
    floor sitting on the flank."""
    sgn = 1 if side == "L" else -1
    S, E = body.joint(f"upperarm.{side}"), body.joint(f"forearm.{side}")
    a = (E - S) / np.linalg.norm(E - S)
    hanging = np.degrees(np.arccos(np.clip(-a[1], -1, 1))) <= 30.0

    def f(V, A):
        c = cap
        if hanging:
            c = cap - (cap - under) * base.smoothstep(S[1] - 0.03, S[1] - 0.08, V[:, 1])
        return np.where(np.sign(V[:, 0]) == sgn, c - A["arm"], 1.0)
    return f


def author(body, params):
    length = params.get("len", "knee")
    hip_y = body.joint("hips")[1] + 0.01
    yb = belt_y(body)

    def ease(V, A):
        y = V[:, 1]
        return 0.036 - 0.013 * np.exp(-((y - yb) / 0.035) ** 2) \
            + 0.008 * np.exp(-((y - (yb + 0.075)) / 0.05) ** 2)

    neck = cut.neck_field(body, cut=0.17, drop_front=0.02, drop_back=0.0, width=0.9)
    fields = [neck[0], armhole(body, "L"), armhole(body, "R"), lambda V, A: V[:, 1] - hip_y]
    m, loops, A = wkit.bodice(body, fields, ease, hip_y - 0.04, smooth_iters=14,
                              loop_keep={"hem": 4, "neck": 4, "arm_L": 3, "arm_R": 3},
                              attrs={"wneck": neck[1]})
    m.zone[m.zone == Z_SLEEVE] = Z_BODICE
    nb = len(m.V)
    # a carved binding round the armholes and the neck: a raised band
    F = np.array(m.F)
    edge = cut.loop_mask(nb, [loops["arm_L"], loops["arm_R"]])
    d = np.full(nb, np.inf)
    ev = m.V[edge]
    for k in range(0, nb, 2000):
        d[k:k + 2000] = np.min(np.linalg.norm(m.V[k:k + 2000, None] - ev[None], axis=2), axis=1)
    m.carve[:nb] = 0.004 * base.smoothstep(0.022, 0.014, d)
    for key, zone in (("arm_L", Z_CUFF), ("arm_R", Z_CUFF)):
        wkit.lip(m, loops[key], zone, roll=0.006, depth=0.014)
    # the neck: the framework's carved edge band (trim: a darker band of the cloth)
    e, n = tailor.edge_directions(m.V, np.array(m.F), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.016, proud=0.004, roll=0.004, depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    if length == "hip":
        hem_y, flare, n_rows, amp = body.crotch_y - 0.035, 13.0, 2, 0.026
    else:
        hem_y, flare, n_rows, amp = body.y_knee - 0.035, 9.5, 4, 0.036
    # the framework's carved pleats and a carved hem band
    hem, rows = cut.skirt2(m, body, loops["hem"], hem_y=hem_y + HEM_BAND, flare_deg=flare, n_rows=n_rows,
                           ease=0.045, flute_amp=amp, obstacles=body.V[lower], cols=True,
                           pleats=dict(n=8, seed=cut.seed_of(ID, length), sharp=0.65))
    e, n = tailor.edge_directions(m.V, np.array(m.F), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.0045, roll=0.005, depth=0.016)
    return m.arrays()


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
    return np.where(sk[:, None], W2, W_bound)


def fit_over(P, b, body, lower):
    return wkit.finish(P, b, body, lower, hang=True)
