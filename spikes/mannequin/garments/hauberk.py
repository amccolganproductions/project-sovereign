"""hauberk -- the mail shirt (catalogue: slot body, martial; `sleeve` tight =
to the wrist, short = to the elbow; `len` knee).

Mail reads by SHADING, not geometry (fabric "mail" in the extras is the
view lane's cue), so the mesh is kept simple: a loose torso -- mail hangs
over a padded aketon -- sleeves to the wrist or the elbow, and a skirt that
hangs nearly straight to the knee with a few heavy soft folds. The skirt is
SPLIT at the front and the back from the hem up to the fork, for riding: a
slit a hand wide, and each half of the skirt follows its own leg (the
lateral weight split is sharpened), so a seated knight's mail lies over each
thigh instead of stretching between them.
"""
import numpy as np

from . import base, cut, tailor
from .base import TORSO, ARMS, LEGS, NECK, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF

ID = "hauberk"
SLOT = "body"
LAYER = 1
OPAQUE = True
SEAM = False                    # fit.tailor_shoulders: mail has no sewn armscye
COVERS_UNDER = True            # drops the hose faces it covers (garments/cover.py)
WHO = "martial"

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
cinch = cut.natural_waist       # fit.hang: as the jupon over it, so the two agree

TORSO_EASE = 0.020             # the jupon (jupon.py) starts where this ends
SLEEVE_EASE = 0.012


def params_for(layer):
    return {"len": "knee", "sleeve": "short" if layer.get("sleeve") == "short" else "tight"}


def author(body, params):
    sleeve = params.get("sleeve", "tight")
    hip_y = body.joint("hips")[1] + 0.01

    def ease(V, A):
        return np.where(A["arm"] > 0.5, SLEEVE_EASE, TORSO_EASE)

    m, loops, A = cut.bodice2(body, hip_y, ease, sleeve="elbow" if sleeve == "short" else "wrist",
                              neck=cut.neck_field(body, cut=0.32), smooth_iters=12)
    F = lambda: np.array(m.F)
    # mail edges: thick, but no trim colour (the mail is one surface)
    for key, zone in (("neck", Z_NECK), ("arm_L", Z_CUFF), ("arm_R", Z_CUFF)):
        e, n = tailor.edge_directions(m.V, F(), loops[key])
        tailor.edge_band(m, loops[key], e, n, zone, width=0.01, proud=0.004, roll=0.004, depth=0.01,
                         trim=False)
    lower = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < hip_y)
    hem_y = body.y_knee - 0.01
    hem, rows = cut.skirt2(m, body, loops["hip"], hem_y=hem_y, flare_deg=9.0, n_rows=4, ease=0.03,
                           flutes=8, flute_amp=0.008, obstacles=body.V[lower], cols=40)
    # the riding slits: front (0) and back (pi), from the first ring under the
    # hip line down through the hem
    cut.cut_wedges(m, rows, (0.0, np.pi), from_row=2, n_cols=1)
    cut.compact(m)
    loops2 = base.boundary_loops(np.array(m.F))
    # the skirt's open edge (hem + both slits) is the lowest loop; roll it
    skirt_edge = min(loops2, key=lambda l: m.V[l][:, 1].mean())
    e, n = tailor.edge_directions(m.V, F(), skirt_edge)
    tailor.edge_band(m, skirt_edge, e, n, None, width=0.012, proud=0.004, roll=0.005, depth=0.012, smooth=1,
                     trim=False)
    return m.arrays()


def weights(W_bound, g, neutral):
    """Skirt weights with the split between the legs sharpened (each half of
    the slit skirt goes with its own leg), and the sides drooping over the
    thighs when seated instead of standing out level with them."""
    sk = np.isin(g["zone"], SKIRT_ZONES)
    P = g["V"].copy()
    P[:, 0] *= 4.0
    W2 = base.blend_skirt(W_bound, P, neutral)
    W2 = cut.side_droop(W2, g["V"], neutral)
    return np.where(sk[:, None], W2, W_bound)
