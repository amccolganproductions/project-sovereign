"""girdle -- a woman's narrow girdle at the natural waist (catalogue: slot
belt, women) with a long end hanging down the front of the skirt nearly to
the knee. See belting.py."""
import numpy as np

from . import belting

ID = "girdle"
WHO = "women"

SLOT = "belt"
LAYER = 2.5                    # over every body/over garment (<= 2), under a cloak (3);
                               # below 3 so fit's cloak-only arms-down check never moves it
OPAQUE = True
BIND = belting.BIND
SKIRT_ZONES = belting.SKIRT_ZONES
fit_over = belting.fit_over
weights = belting.weights


def params_for(layer):
    return {}


def author(body, params):
    y = body.joint("hips")[1] + 0.13
    return belting.author_belt(body, y, 0.022, cols=20, ease=0.012, bulge=0.002,
                               end={"theta": 0.16, "width": 0.028, "bottom_y": body.y_knee + 0.03,
                                    "segments": 7})
