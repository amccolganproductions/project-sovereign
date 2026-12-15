"""cotehardie -- THE fourteenth-century silhouette (catalogue: slot body, all;
`len` hip / knee / floor, `sleeve` tight / wide).

The man's (len hip or knee): fitted close to the torso over a padded,
pigeon-breasted chest, nipped at the waist, buttoned down the front (the
buttons are too small to model: a slightly raised placket line down the
centre front), flaring from the hips into a short full skirt that stops above
the knee (knee) or just under the seat (hip). Tight sleeves to the wrist.

The lady's (len floor): fitted through the bodice and down to the hips with a
wide, low scooped neckline -- the kirtle's neckline shows inside it -- and a
full skirt to the floor, fuller behind than in front, deeper folds than the
kirtle's so it hangs clear of the kirtle under it. It is worn OVER the kirtle,
so its LAYER is 2 and its ease starts where the kirtle's ends.

Every free edge is rolled.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "cotehardie"
SLOT = "body"
LAYER = 2                      # over a kirtle (a lady's); a man's has only the hose under it
OPAQUE = True
COVERS_UNDER = True            # drops the kirtle faces it covers (garments/cover.py)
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
fit_over = cut.relayer          # layered from the binding, clear of the rim trap (cut.relayer)
cinch = cut.natural_waist       # fit.hang: fitted, nipped in at the waist


def params_for(layer):
    ln = layer.get("len") if layer.get("len") in ("hip", "knee", "floor") else "knee"
    sl = layer.get("sleeve") if layer.get("sleeve") in ("tight", "wide") else "tight"
    return {"len": ln, "sleeve": sl}


def _front(body, V):
    """0 behind the torso's mid-plane .. 1 on the front."""
    zc = body.joint("spine_mid")[2]
    return base.smoothstep(zc - 0.02, zc + 0.07, V[:, 2])


def author(body, params):
    length = params.get("len", "knee")
    sleeve = params.get("sleeve", "tight")
    lady = length == "floor"
    hips = body.joint("hips")
    hip_y = hips[1] + 0.01
    y_chest = body.joint("chest")[1] - 0.03
    y_waist = body.joint("spine_mid")[1] - 0.01
    wide = sleeve == "wide"
    # a wide sleeve falls (cut.falling_sleeve): fullness toward the wrist on
    # the side that hangs when the arm is lowered; a tight one stays tight
    fall = cut.falling_sleeve(body, lambda s, f: 0.06 * s ** 1.6 + 0.016 * f) if wide else None

    def ease(V, A):
        y = V[:, 1]
        front = _front(body, V)
        arm = A["arm"] > 0.5
        # the placket: a narrow raised line down the centre front
        placket = 0.0035 * np.exp(-(V[:, 0] / 0.014) ** 2) * front
        if lady:
            # outside the kirtle (9.5 mm; 7.5 on the arms) from the start
            torso = 0.0185 - 0.003 * np.exp(-((y - y_waist) / 0.06) ** 2) + placket
            sl = 0.0165
        else:
            # padded, pigeon-breasted chest; nipped waist; close hips
            pad = 0.013 * np.exp(-((y - y_chest) / 0.09) ** 2) * front
            torso = 0.0085 + pad - 0.0025 * np.exp(-((y - y_waist) / 0.05) ** 2) + placket
            sl = 0.0075
        if wide:
            sl = sl + fall(V, A)
        return np.where(arm, sl, torso)

    if lady:
        neck = cut.neck_field(body, cut=0.12, drop_front=0.055, drop_back=0.03, width=0.8)
    else:
        neck = cut.neck_field(body, cut=0.36)           # Lane T: was 0.25 (wide, low)
    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=neck, smooth_iters=10,
                              wrist_margin=0.02)
    F = lambda: np.array(m.F)
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.016 if lady else 0.013, proud=0.0035,
                     roll=0.004, depth=0.010)
    for side in ("L", "R"):
        loop = loops[f"arm_{side}"]
        if wide:
            loop = cut.sleeve_mouth(m, body, loop, side, length=0.07, flare=0.2)
        e, n = tailor.edge_directions(m.V, F(), loop)
        tailor.edge_band(m, loop, e, n, Z_CUFF, width=0.02, proud=0.004, roll=0.004, depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    band = 0.03 if lady else 0.024
    if lady:
        # fuller behind (theta = pi) than in front; a lady's gown: many deep,
        # sharp carved pleats
        flare = lambda th: 15.5 + 4.0 * (1 - np.cos(th)) / 2
        hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=0.018 + band, flare_deg=flare, n_rows=5,
                               ease=0.045, flute_amp=0.07,
                               obstacles=cut.skirt_obstacles(body, loop_y(m, loops["hip"])), cols=True,
                               pleats=dict(n=12, seed=cut.seed_of(ID, length), sharp=0.5))
    else:
        if length == "hip":
            hem_y, flare, n_rows = body.crotch_y - 0.035 + band, 17.0, 3
        else:
            hem_y, flare, n_rows = body.y_knee + 0.035 + band, 12.5, 4
        hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=flare, n_rows=n_rows,
                               ease=0.025, flute_amp=0.035, obstacles=body.V[lower], cols=True,
                               pleats=dict(n=10, seed=cut.seed_of(ID, length), sharp=0.6))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.0045, roll=0.005, depth=0.016)
    return m.arrays()


def loop_y(m, loop):
    return float(m.V[loop][:, 1].min())
