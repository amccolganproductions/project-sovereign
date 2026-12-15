"""kirtle -- the woman's close-fitting gown (catalogue: slot body, women).

A fitted bodice to the hips, tight sleeves to the wrist, a floor-length skirt
that flares from the hips in a dozen soft flutes. Every free edge -- neckline,
cuffs, hem -- is rolled over so it has thickness.
"""
from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "kirtle"
SLOT = "body"
LAYER = 1                      # 0 = skin; each layer sits outside the one below
OPAQUE = True
WHO = "women"

# zone -> body regions a vertex of that zone may bind to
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
    """fit.hang: laced close, so held in at the natural waist."""
    return body.joint("spine_mid")[1] - 0.01


def author(body, params):
    hip_y = body.joint("hips")[1] + 0.01
    arm = body.region([ARMS])

    def ease(Vb, idx):
        return 0.0095 - 0.002 * arm[idx]

    m, loops = tailor.bodice(body, hip_y, ease, smooth_iters=10)
    F = lambda: base.np.array(m.F)
    # carved edges: a raised band (the trim colour) at neck and cuffs
    for key, zone, w in (("neck", Z_NECK, 0.014), ("wrist_L", Z_CUFF, 0.018), ("wrist_R", Z_CUFF, 0.018)):
        e, n = tailor.edge_directions(m.V, F(), loops[key])
        tailor.edge_band(m, loops[key], e, n, zone, width=w, proud=0.0035, roll=0.004, depth=0.010)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    band = 0.026
    # a working gown: fewer, softer pleats than a lady's (cotehardie / surcoat)
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=0.012 + band, flare_deg=12.5, n_rows=6,
                           ease=0.03, flute_amp=0.05, obstacles=body.V[lower], cols=True,
                           pleats=dict(n=8, seed=cut.seed_of(ID, "skirt"), sharp=0.7))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.004, roll=0.005, depth=0.016)
    return m.arrays()
