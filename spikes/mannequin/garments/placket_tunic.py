"""placket_tunic -- the commoner's henley tunic (Lane B, the wardrobe; LAYER 1).

Loose through the body and gathered in where the belt sits (a blouse of cloth
above it); a round neck with a short front PLACKET: a slit down from the neck
about a hand's length, its edges rolled, a raised carved band either side of
it and three buttons down the left band (rigid hooked pieces, painted
extras.trim_hex); FULL sleeves bagging over a narrow wrist band; a skirt to
just below the knee with soft folds.
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "placket_tunic"
SLOT = "body"
LAYER = 1
OPAQUE = True
COVERS_UNDER = ("hose",)
HANG = False                    # fit.shape_on_body: hung in fit_over instead (wkit.hang_torso)
WHO = "commoners"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

SLIT = 0.12            # placket length below the neckline (m, neutral)
HALF = 0.0075          # half width of the opening
BAND = 0.022           # each raised band's width
CUFF_LEN = 0.04
HEM_BAND = 0.022


def params_for(layer):
    return {"len": "knee"}


def cinch(body):
    """fit.hang: held in where the belt sits (buckle_belt `at: waist`)."""
    return body.joint("hips")[1] + 0.075


GATHERS = (10, 0.008)            # fit.hang: soft folds above and below the belt


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01
    yb = body.joint("hips")[1] + 0.075
    neck = body.joint("neck")
    nf, wneck = cut.neck_field(body, cut=0.35)          # Lane T: was 0.25 (wide, low)
    # the neckline's height at the centre front, on the neutral
    fr = (np.abs(body.V[:, 0]) < 0.01) & (body.V[:, 2] > neck[2])
    y_nl = float(body.V[fr & (wneck < 0.35) & (body.V[:, 1] > neck[1] - 0.15), 1].max())
    y_bot = y_nl - SLIT

    def slit(V, A):
        return np.maximum.reduce([np.abs(V[:, 0]) - HALF, y_bot - V[:, 1], neck[2] + 0.02 - V[:, 2]])

    def ease(V, A):
        y = V[:, 1]
        torso = 0.027 - 0.018 * np.exp(-((y - yb) / 0.03) ** 2) \
            + 0.008 * np.exp(-((y - (yb + 0.07)) / 0.05) ** 2)
        return np.where(A["arm"] > 0.5, wkit.full_sleeve(body, V, 0.012, 0.034, 0.0065), torso)

    fields = [lambda V, A: np.minimum(nf(V, A), slit(V, A)), cut.arm_field(body, "L", "wrist", 0.012),
              cut.arm_field(body, "R", "wrist", 0.012), cut.off_arms(lambda V, A: V[:, 1] - hip_y)]
    m, loops, A = wkit.bodice(body, fields, ease, hip_y - 0.04, smooth_iters=14,
                              loop_keep={"hem": 4, "arm_L": 2, "arm_R": 2})
    nb = len(m.V)
    V = m.V[:nb]
    front = V[:, 2] > neck[2] + 0.02
    ax = np.abs(V[:, 0])
    band = base.smoothstep(HALF + BAND + 0.006, HALF + BAND - 0.002, ax) \
        * base.smoothstep(y_bot - 0.03, y_bot - 0.018, V[:, 1]) * front
    wd = wkit.wrist_distance(body, V)
    cuff = base.smoothstep(CUFF_LEN + 0.006, CUFF_LEN - 0.002, wd) * (A["arm"] > 0.5)
    m.carve[:nb] = 0.0045 * band + 0.005 * cuff
    wkit.lip(m, loops["neck"], Z_NECK, roll=0.0045, depth=0.010)
    wkit.lip(m, loops["arm_L"], Z_CUFF, roll=0.005, depth=0.011)
    wkit.lip(m, loops["arm_R"], Z_CUFF, roll=0.005, depth=0.011)
    # three buttons down the wearer's left band (+x): rigid, hooked to the tunic
    bx = HALF + BAND * 0.5
    for k, y in enumerate(y_bot + np.array([0.025, 0.06, 0.095])):
        tgt = np.array([bx, y, 0.0])
        cand = np.nonzero(front & (np.abs(V[:, 0] - bx) < 0.01))[0]
        h = cand[np.argmin(np.abs(V[cand, 1] - y))]
        n = base.vertex_normals(m.V, np.array(m.F))[h]
        # (the hook's fitted position already carries the band's carve)
        c = V[h] + n * 0.0038
        R = wkit.rot_cols([1, 0, 0], [0, 1, 0], n)
        bv, bf = wkit.superq(c, R, (0.0065, 0.0065, 0.0045), e=0.8, nu=8, nv=4)
        m.add_piece(bv, bf, Z_BODICE, trim=1.0, hook=h)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    # the framework's carved pleats (cut.skirt2 pleats=), a carved hem band in
    # the cloth's own colour (the boxwood trim colour is the buttons')
    hem, rows = cut.skirt2(m, body, loops["hem"], hem_y=body.y_knee - 0.045 + HEM_BAND, flare_deg=9.5,
                           n_rows=4, ease=0.032, flute_amp=0.034, obstacles=body.V[lower], cols=True,
                           pleats=dict(n=9, seed=cut.seed_of(ID, "knee"), sharp=0.65))
    e, n = tailor.edge_directions(m.V, np.array(m.F), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.004, roll=0.005, depth=0.015, trim=False)
    return m.arrays()


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W2 = cut.side_droop(W2, g["V"], neutral, amount=0.3)
    return np.where(sk[:, None], W2, W_bound)


def fit_over(P, b, body, lower):
    return wkit.finish(P, b, body, lower, hang=True)
