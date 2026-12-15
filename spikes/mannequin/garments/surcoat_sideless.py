"""surcoat_sideless -- the noble lady's sideless surcoat (catalogue: slot over,
noble women; floor; often fur-edged).

Over the kirtle: a front panel (the plastron) and a back panel joined over
the shoulders by narrow straps, the sides cut away in huge openings from the
shoulder down to the hips -- the kirtle shows through them -- narrowest at the
waist; below the hips a full skirt to the floor, fuller behind. The openings
carry a thick rolled edge, the fur edging's volume (its colour would need a
trim part of its own; the rolled edge is the garment's dye). Scooped neck as
the lady's cotehardie. LAYER 2 over the kirtle; drops what it covers.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "surcoat_sideless"
SLOT = "over"
LAYER = 2
OPAQUE = True
COVERS_UNDER = True
WHO = "noble_women"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_NECK: ("surface", (TORSO, NECK)),
    Z_SLEEVE: ("surface", (TORSO, NECK)),
    Z_CUFF: ("surface", (TORSO, NECK)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)
fit_over = cut.relayer          # layered from the binding, clear of the rim trap (cut.relayer)
SLEEVELESS = True               # cut.relayer: not layered against the sleeves under it
cinch = cut.natural_waist       # fit.hang: the plastron is narrowest at the waist


def params_for(layer):
    return {"len": "floor"}


def author(body, params):
    hips = body.joint("hips")
    hip_y = hips[1] + 0.01
    y_arm = body.joint("upperarm.L")[1] - 0.045       # the openings start under the armpit
    # ... and close on the hips, a little above the (whole-face, ragged) hip
    # line so the opening never touches it
    y_close = hip_y + 0.055
    y_waist = body.joint("spine_mid")[1] - 0.01

    def w(y):
        """Half-width of the panels: the whole torso above the armpit and
        below the hips, the plastron between, narrowest at the waist."""
        pl = 0.083 + 0.05 * base.smoothstep(y_waist, y_arm, y)
        top = base.smoothstep(y_arm - 0.03, y_arm + 0.02, y)
        bot = base.smoothstep(y_close + 0.04, y_close, y)
        return pl + (1.0 - pl) * np.maximum(top, bot)

    def open_field(V, A):
        return w(V[:, 1]) - np.abs(V[:, 0])

    nf, wneck = cut.neck_field(body, cut=0.12, drop_front=0.055, drop_back=0.03, width=0.8)

    def neck_and_sides(V, A):
        return np.minimum(nf(V, A), open_field(V, A))

    def ease(V, A):
        return np.full(len(V), 0.0185)

    # the ship mesh's finer shoulder faces: snapping a quarter edge severed the
    # narrow straps (two openings instead of four); a smaller snap keeps them
    tsnap = 0.15 if getattr(body, "mesh", "lod") == "ship" else 0.25
    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="none", neck=(neck_and_sides, wneck),
                              smooth_iters=10, loop_keep={"arm_L": 4, "arm_R": 4, "neck": 4, "hip": 4},
                              tsnap=tsnap)
    m.zone[m.zone == Z_SLEEVE] = Z_BODICE
    F = lambda: np.array(m.F)
    e, n = tailor.edge_directions(m.V, F(), loops["neck"])
    tailor.edge_band(m, loops["neck"], e, n, Z_NECK, width=0.02, proud=0.006, roll=0.005, depth=0.012)
    for key in ("arm_L", "arm_R"):
        # the fur edging: a broad, thick band round each opening (trim colour)
        e, n = tailor.edge_directions(m.V, F(), loops[key])
        tailor.edge_band(m, loops[key], e, n, Z_CUFF, width=0.024, proud=0.008, roll=0.007, depth=0.014,
                         smooth=10)
    flare = lambda th: 17.0 + 5.0 * (1 - np.cos(th)) / 2
    band = 0.035
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=0.016 + band, flare_deg=flare, n_rows=5, ease=0.05,
                           flute_amp=0.07, obstacles=cut.skirt_obstacles(body, hip_y), cols=True,
                           pleats=dict(n=12, seed=cut.seed_of(ID), sharp=0.5))
    e, n = tailor.edge_directions(m.V, F(), hem)
    tailor.edge_band(m, hem, e, n, Z_HEM, width=band, proud=0.007, roll=0.006, depth=0.018)
    return m.arrays()
