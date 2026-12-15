"""Shared by shoes.py and boots.py (not a garment itself, not registered).

A shoe or boot is the body's own foot (and shin, for a boot) clipped cleanly
at a height, lifted a few millimetres, the sole flattened onto the floor, and
the toe drawn out into a modest point (the poulaine was the fashion; kept
short so a foot still reads as a foot from above). The sole stays at y = 0:
the contract puts the feet on the floor in the rest pose, and a sole pushed
under it would sink every figure by its thickness.

LAYER: shoes and boots share the hose's LAYER 0 on purpose. fit.resolve_layers
pushes a garment out along the normal of the NEAREST point of the layer under
it, however far away; below the hose's open ankle that nearest point is the
inside of the hose's rolled edge, whose normal points in -- it drove every
shoe into the foot. So footwear does not layer against the hose; it clears
it by construction instead: its own ease over the ankle and shaft is wider
than the hose's (4 mm, pushed to >= 4 mm) by several millimetres.
"""
import numpy as np

from . import base, cut, tailor
from .base import LEGS, Z_BODICE, Z_CUFF

FEET = ("foot.L", "foot.R")
TOE_EXTRA = 0.026         # poulaine: how far the point runs past the toes (neutral, m)
TOE_FROM = 0.66           # fraction of the foot's length where the point begins


def _poulaine(P, body, extra=TOE_EXTRA):
    """Draw each toe out to a soft point, forward along that foot's own axis."""
    out = P.copy()
    for side, sgn in (("L", 1), ("R", -1)):
        fm = body.region([(f"foot.{side}",)])
        FV = body.V[fm]
        heel = FV[np.argmin(FV[:, 2])]
        toe = FV[np.argmax(FV[:, 2])]
        d = np.r_[toe[0] - heel[0], 0.0, toe[2] - heel[2]]
        L = np.linalg.norm(d)
        d /= L
        sel = np.sign(P[:, 0]) == sgn
        rel = P[sel] - heel
        u = (rel @ d) / L
        s = base.smoothstep(TOE_FROM, 1.02, u)
        lat = rel - np.outer(rel @ d, d)
        lat[:, 1] = 0.0
        q = P[sel] + np.outer(extra * s ** 1.6, d) - lat * (0.42 * s)[:, None]
        # the point settles a little above the floor
        q[:, 1] = q[:, 1] + (0.016 - q[:, 1]) * 0.45 * s
        out[sel] = q
    return out


def author_foot(body, top_y, ease_fn, lip_roll=0.004, lip_depth=0.010, smooth_iters=6):
    skin = body
    if getattr(body, "mesh", "lod") == "ship":
        # the ship mesh has separate toes, and a shoe cut from that surface
        # showed every one (smoothing them away crumpled the toe box): cut it
        # from the SAME neutral on Anny's toe-less LOD instead (ship/bake_ship.py
        # writes it; both sit on the one full surface), then bind to the ship
        body = base.load_lod_neutral()
    region = body.region([FEET, LEGS])
    V, N, F, A = cut.extract(body, region, fields=(lambda V, A: top_y - V[:, 1],))
    if skin is not body:
        # ... split once: the LOD's 7 cm shin chords sag a centimetre inside
        # the ship's rounder calf, and the hose came out through the shaft;
        # the push-out is against the SHIP body
        V, F, A = cut.subdivide(V, F, A)
        N = A["N"] / np.linalg.norm(A["N"], axis=1, keepdims=True)
    ease = ease_fn(V, A)
    P, loops = cut.shell(skin, V, N, F, ease, smooth_iters=smooth_iters, min_gap=0.004)
    P = _poulaine(P, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    m = tailor.Mesh()
    m.add(P, Z_BODICE)
    m.faces(F)
    cut.add_lips(m, loops, Z_CUFF, roll=lip_roll, depth=lip_depth)
    return m.arrays()


def post_fit(P, b, body):
    """Soles on the floor: the push off the skin sends them under it."""
    P = P.copy()
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P


BIND = {
    Z_BODICE: ("surface", (FEET, LEGS)),
    Z_CUFF: ("surface", (FEET, LEGS)),
}
