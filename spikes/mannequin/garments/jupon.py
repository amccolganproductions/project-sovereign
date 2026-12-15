"""jupon -- the fitted, padded surcoat of the 1360s-80s (catalogue: slot over,
martial; `len` hip; heraldic dye, often mi-parti).

Worn over the hauberk: close over a padded, rounded chest, sleeveless so the
mail sleeves come out of the armholes, ending on the upper thigh so the mail
skirt shows beneath it to the knee. The quilting is suggested by shallow
vertical channels -- round the short skirt, where the columns are regular;
the torso's LOD vertices are too few and too irregular to carry channels
without lumps. It starts where the hauberk's ease ends, is LAYER 2, and
drops the hauberk faces it covers (COVERS_UNDER). Its skirt uses the
hauberk's sharpened leg split so the two move together when seated.
"""
import numpy as np

from . import base, cut, hauberk, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "jupon"
SLOT = "over"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True
WHO = "martial"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (ARMS, TORSO)),
    Z_CUFF: ("surface", (ARMS, TORSO)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
fit_over = cut.relayer          # layered from the binding, clear of the rim trap (cut.relayer)
SLEEVELESS = True               # cut.relayer: not layered against the sleeves under it
cinch = cut.natural_waist       # fit.hang: fitted to the waist (the mail under it too)


def params_for(layer):
    return {"len": "hip"}


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01
    y_chest = body.joint("chest")[1] - 0.03
    zc = body.joint("spine_mid")[2]

    def ease(V, A):
        front = base.smoothstep(zc - 0.02, zc + 0.07, V[:, 2])
        pad = 0.010 * np.exp(-((V[:, 1] - y_chest) / 0.10) ** 2) * front
        return hauberk.TORSO_EASE + 0.013 + pad

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="none",
                              neck=cut.neck_field(body, cut=0.2), smooth_iters=12,
                              loop_keep={"arm_L": 3, "arm_R": 3, "neck": 4, "hip": 4})
    # armholes are cut on the torso: bind them there
    m.zone[np.isin(m.zone, [Z_SLEEVE])] = Z_BODICE
    F = lambda: np.array(m.F)
    # padded edges: a thick bound band at neck and armholes
    for key, zone, w in (("neck", Z_NECK, 0.014), ("arm_L", Z_CUFF, 0.016), ("arm_R", Z_CUFF, 0.016)):
        e, n = tailor.edge_directions(m.V, F(), loops[key])
        tailor.edge_band(m, loops[key], e, n, zone, width=w, proud=0.005, roll=0.005, depth=0.012)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    band = 0.022
    hem_y = body.crotch_y - 0.035 + band
    # quilting channels: many shallow flutes on the regular skirt columns
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=8.0, n_rows=2,
                           ease=0.05, flutes=18, flute_amp=0.006, obstacles=body.V[lower],
                           cols=54)
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.005, roll=0.006, depth=0.016)
    return m.arrays()


weights = hauberk.weights
