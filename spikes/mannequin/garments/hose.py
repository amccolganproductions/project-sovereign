"""hose -- close-fitting joined hose (catalogue: slot legs, men).

A thin shell a few millimetres off the legs, from just under the waist to the
ankle: mostly hidden, but the calves and shins show below a knee-length
garment, which is the point. The body's own leg and seat surface, clipped
cleanly at the top and at both ankles (the LOD's leg edges run 7 cm, so a
whole-face cut would zig-zag round the ankle), lifted 4 mm and smoothed a
little. The top edge sits under any body garment; the ankles tuck into the
shoes or boots, which are a layer above.
"""
import numpy as np

import numpy as np

from . import base, boots, cut
from .base import LEGS, PELVIS, Z_BODICE, Z_CUFF

ID = "hose"
SLOT = "legs"
LAYER = 0                      # next to the skin: shoes, boots and every body garment go over
OPAQUE = True
WHO = "men"

BIND = {
    Z_BODICE: ("surface", (LEGS, PELVIS, ("foot.L", "foot.R"))),
    Z_CUFF: ("surface", (LEGS, PELVIS, ("foot.L", "foot.R"))),
}
SKIRT_ZONES = ()


def author(body, params):
    top_y = body.joint("hips")[1] + 0.045
    ank_y = body.y_ankle - 0.004
    # the feet too: foot-dominant skin reaches above the ankle at the instep,
    # and leaving it out made the cut follow that ragged region edge (a V
    # well above the shoe) instead of the clean plane below
    region = body.region([LEGS, PELVIS, ("foot.L", "foot.R")])
    V, N, F, A = cut.extract(body, region, fields=(
        lambda V, A: top_y - V[:, 1],
        lambda V, A: V[:, 1] - ank_y,
    ))
    # split (not cut) the mesh just under where each boot ends: the LOD's
    # shin faces are long enough to reach from inside a boot to above it, and
    # such a face is never dropped as covered (it touches the opening) while
    # its chord comes out through the boot's shaft
    for length in ("calf", "knee"):
        y_split = boots.top_y(body, length) - 0.045
        V, F, A = cut.split(V, F, A, V[:, 1] - y_split)
    N = A["N"] / np.linalg.norm(A["N"], axis=1, keepdims=True)
    # a little looser over the seat and the top of the thigh than on the shin
    ease = 0.004 + 0.002 * base.smoothstep(body.y_knee, body.y_hip, V[:, 1])
    P, loops = cut.shell(body, V, N, F, ease, smooth_iters=3, min_gap=0.0035)
    m = cut.tailor.Mesh()
    m.add(P, Z_BODICE)
    m.faces(F)
    cut.add_lips(m, loops, Z_CUFF, roll=0.0025, depth=0.006)
    return m.arrays()
