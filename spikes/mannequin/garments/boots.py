"""boots -- soft leather boots (catalogue: slot feet, all; `len` calf or knee).

The foot and shin clipped at mid-calf (or just under the knee), lifted a
little more than a shoe, the top opening a touch wider so it stands off the
calf like leather, with a heavier rolled top edge; the same flat sole and
modest poulaine point as the shoes."""
import numpy as np

from . import base, footwear

ID = "boots"
SLOT = "feet"
LAYER = 0                      # the hose's layer: see footwear.py for why
OPAQUE = True
COVERS_UNDER = ("hose",)      # drops the hose faces inside it (garments/cover.py)
WHO = "all"

BIND = footwear.BIND
SKIRT_ZONES = ()
post_fit = footwear.post_fit


def params_for(layer):
    return {"len": layer.get("len") if layer.get("len") in ("calf", "knee") else "calf"}


def top_y(body, length):
    """Height of the boot's top edge (hose.py splits its mesh just under it)."""
    if length == "knee":
        return body.y_knee - 0.045
    return body.y_ankle + 0.52 * (body.y_knee - body.y_ankle)


def author(body, params):
    length = params.get("len", "calf")
    top = top_y(body, length)

    def ease(V, A):
        y = V[:, 1]
        # the shaft goes over the hose (4-6 mm): 1 cm clears it; the top
        # stands off the calf a little more, like leather
        return 0.0065 + 0.0035 * base.smoothstep(body.y_ankle - 0.03, body.y_ankle, y)             + 0.006 * base.smoothstep(top - 0.10, top, y)

    return footwear.author_foot(body, top, ease, lip_roll=0.005, lip_depth=0.016, smooth_iters=6)
