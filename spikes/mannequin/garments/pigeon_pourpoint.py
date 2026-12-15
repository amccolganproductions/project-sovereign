"""pigeon_pourpoint -- the court pourpoint, Charles de Blois's of 1364 (wardrobe
variety lane P4, 2026-12-10; catalogue slot body, men; SHOP-ONLY, a
tailor's masterpiece). LAYER 1: the hose only under it.

Hip length and close fitted, the BREAST padded out full and round like a
pigeon's -- one swell standing forward from the collarbones to the waist,
highest under the chest, the sides and back close -- nipped in at the
natural waist, then a short skirt over the hips, just flared, in sharp
carved pleats. A high round neck with a carved band. A raised placket down
the centre front and on it a LONG CLOSE ROW OF BUTTONS from the throat to the
hem (buttoned_gown's carved knobs, seated per soul on the cloth); the
sleeves tight to the wrist, each with a row of small buttons from the wrist
to the elbow down the back of the forearm, over a carved seam ridge. The
buttons are TRIM vertices: extras.trim_hex (gilt when trimmed "gilt
buttons"). Every free edge carries a carved band.
"""
import numpy as np

from . import base, cut, tailor, wkit
from . import buttoned_gown as bg
from .base import (TORSO, ARMS, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM,
                   Z_NECK, Z_CUFF)

ID = "pigeon_pourpoint"
SLOT = "body"
LAYER = 1
OPAQUE = True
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
cinch = cut.natural_waist        # fit.hang: nipped in at the waist
HEM_BAND = 0.024


def params_for(layer):
    return {}


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01
    y_chest = body.joint("chest")[1] - 0.05
    y_waist = body.joint("spine_mid")[1] - 0.01
    zc = body.joint("spine_mid")[2]

    def ease(V, A):
        y = V[:, 1]
        front = base.smoothstep(zc - 0.01, zc + 0.08, V[:, 2])
        # the pigeon breast: ONE round swell, full in the middle of the chest,
        # dying out to the sides, up to the collarbones and down to the waist
        pad = 0.030 * np.exp(-((y - y_chest) / 0.11) ** 2) * np.exp(-(V[:, 0] / 0.15) ** 2) * front
        torso = 0.0085 + pad - 0.004 * np.exp(-((y - y_waist) / 0.045) ** 2)
        return np.where(A["arm"] > 0.5, 0.0065, torso)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="wrist", neck=bg.neckline(body, "high"),
                              smooth_iters=10, wrist_margin=0.02)
    F = lambda: np.array(m.F)
    nb = len(m.V)
    y_neck = bg.front_y(m.V, loops["neck"])
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.016, proud=0.004, roll=0.004, depth=0.010)
    for side in ("L", "R"):
        e, n = tailor.edge_directions(m.V, F(), loops[f"arm_{side}"])
        tailor.edge_band(m, loops[f"arm_{side}"], e, n, Z_CUFF, width=0.018, proud=0.004, roll=0.004,
                         depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=body.crotch_y - 0.045 + HEM_BAND, flare_deg=11.0,
                           n_rows=3, ease=0.02, flute_amp=0.028, obstacles=body.V[lower], cols=True,
                           pleats=dict(n=10, seed=cut.seed_of(ID), sharp=0.6))
    y_hem = bg.front_y(m.V, hem, top=False)
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=HEM_BAND, proud=0.0045, roll=0.005, depth=0.016)
    g = wkit.channels(m.arrays())
    V = g["V"]
    arm = A["arm"][:nb] > 0.5
    # carved relief: the placket, the waist seam's ridge, and down the back of
    # each forearm the buttoned seam
    g["carve"] += bg.placket(V, body, y_neck - 0.005, y_hem, height=0.004, half=0.014)
    tor = ~arm & (np.abs(V[:nb, 1] - y_waist) < 0.02)
    g["carve"][:nb] += 0.0028 * tor * base.smoothstep(0.02, 0.008, np.abs(V[:nb, 1] - y_waist))
    seam = np.zeros(nb)
    rays = []
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        el, wr = body.joint(f"forearm.{side}"), body.joint(f"hand.{side}")
        a = (wr - el) / np.linalg.norm(wr - el)
        out = _outside(a, sgn)
        # the seam: within ~1 cm of the line down the back of the forearm
        rel = V[:nb] - el
        s = rel @ a / np.linalg.norm(wr - el)
        perp = rel - np.outer(rel @ a, a)
        pn = perp / np.maximum(np.linalg.norm(perp, axis=1, keepdims=True), 1e-9)
        on = (np.sign(V[:nb, 0]) == sgn) & arm & (s > 0.0) & (s < 0.93)
        seam += on * 0.0022 * base.smoothstep(0.93, 0.985, pn @ out)
        for t in np.linspace(0.12, 0.86, 9):
            c = el + (wr - el) * (1.0 - t)
            rays.append((c + out * 0.2, -out))
    g["carve"][:nb] += seam
    o, d = bg.front_rays(y_neck - 0.02, y_hem + 0.022, 0.026)
    Fa = np.asarray(g["F"])
    ok_front = np.isin(g["zone"], (Z_BODICE, Z_SKIRT, Z_HEM))[Fa].all(axis=1)
    recs = bg.button_row(g, o, d, (0.0060, 0.0060, 0.0046), bg.BUTTON_ZONE, face_ok=ok_front)
    ok_arm = (g["zone"] == Z_SLEEVE)[np.asarray(g["F"])].all(axis=1)
    ro, rd = np.array([r[0] for r in rays]), np.array([r[1] for r in rays])
    recs += bg.button_row(g, ro, rd, (0.0042, 0.0042, 0.0036), Z_CUFF, face_ok=ok_arm)
    g.update(bg.button_channels(len(g["V"]), recs))
    bg.skirt_buttons(g, recs)
    return g


def _outside(a, sgn):
    """Square to the forearm a: the back and outer side of the arm (where a
    sleeve's buttoned seam runs)."""
    v = np.array([0.55 * sgn, 0.0, -0.85])
    v = v - (v @ a) * a
    return v / np.linalg.norm(v)


def weights(W_bound, g, neutral):
    sk = np.isin(g["zone"], SKIRT_ZONES)
    W2 = base.blend_skirt(W_bound, g["V"], neutral)
    W = np.where(sk[:, None], W2, W_bound)
    return bg.button_weights(W, g)


def fit_over(P, b, body, lower):
    P = wkit.finish(P, b, body, lower)
    P = bg.seat_buttons(P, b, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P
