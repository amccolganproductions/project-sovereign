"""shoes -- low leather shoes to just above the ankle bone (catalogue: slot
feet, all). The foot's own surface, lifted, the sole flat on the floor, a
modest poulaine point; the opening sits over the hose's ankle edge."""
from . import base, footwear

ID = "shoes"
SLOT = "feet"
LAYER = 0                      # the hose's layer: see footwear.py for why
OPAQUE = True
COVERS_UNDER = ("hose",)      # drops the hose faces inside it (garments/cover.py)
WHO = "all"

BIND = footwear.BIND
SKIRT_ZONES = ()
post_fit = footwear.post_fit


def author(body, params):
    top = body.y_ankle + 0.022

    def ease(V, A):
        # over the ankle the shoe goes over the hose (4-6 mm): clear it
        return 0.005 + 0.005 * base.smoothstep(body.y_ankle - 0.03, body.y_ankle, V[:, 1])

    return footwear.author_foot(body, top, ease, lip_roll=0.003, lip_depth=0.008)
