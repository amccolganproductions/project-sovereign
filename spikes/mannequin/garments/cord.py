"""cord -- the knotted cord of the religious (catalogue: slot belt, clergy):
a thin rope round the natural waist where the habit is gathered, and its end
hanging at the side-front with three knots toward the bottom. See belting.py.
"""
import numpy as np

from . import belting, habit

ID = "cord"
WHO = "clergy"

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
    y = habit.cinch_y(body)
    return belting.author_belt(body, y, 0.014, cols=20, ease=0.010, bulge=0.004,
                               lip_roll=0.003, lip_depth=0.005,
                               end={"theta": 0.42, "width": 0.014, "bottom_y": body.y_knee - 0.06,
                                    "segments": 8, "knots": (0.62, 0.78, 0.94), "knot": 0.005})
