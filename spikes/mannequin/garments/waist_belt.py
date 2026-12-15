"""waist_belt -- a plain leather belt at the waist (catalogue: slot belt,
all), where a cote is cinched, with a short tongue hanging from the buckle.
See belting.py."""
import numpy as np

from . import belting

ID = "waist_belt"
WHO = "all"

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
    y = body.joint("hips")[1] + 0.075
    return belting.author_belt(body, y, 0.028, cols=24, ease=0.012, bulge=0.002,
                               end={"theta": -0.28, "width": 0.024, "bottom_y": y - 0.19,
                                    "segments": 4})
