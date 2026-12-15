"""buckle_belt -- a broad leather belt with a SQUARE BUCKLE and a hanging
TONGUE (Lane B, the wardrobe; slot belt, LAYER 2.5).

The band, its fit over whatever it is buckled on and its weights are the
framework's belting.py, unchanged (author_belt / fit_over / weights). Added
here: the buckle at the centre front -- a heavy square frame with its pin,
a rigid carved piece hooked to the band (painted extras.trim_hex: brass) --
and the strap's end passing out of it and hanging a hand and a half down.

`at`: waist (where a tunic is cinched) or hip (a knight's sword belt, low and
tilting down at the front).
"""
import numpy as np

from . import base, belting, wkit
from .base import Z_BODICE

ID = "buckle_belt"
SLOT = "belt"
LAYER = 2.5
OPAQUE = True
MERGE = True                    # one primitive with the pouch (same leather)
WHO = "all"
BIND = belting.BIND
SKIRT_ZONES = belting.SKIRT_ZONES


def params_for(layer):
    return {"at": "hip" if layer.get("at") == "hip" else "waist"}


def belt_y(body, at):
    return body.joint("hips")[1] + (0.075 if at == "waist" else 0.0)


def author(body, params):
    at = params.get("at", "waist")
    y = belt_y(body, at)
    h = 0.036 if at == "waist" else 0.042
    tilt = 0.0 if at == "waist" else 0.03
    g = belting.author_belt(body, y, h, cols=28, ease=0.012 if at == "waist" else 0.016,
                            bulge=0.002, tilt_front=tilt, lip_roll=0.0035, lip_depth=0.008,
                            end={"theta": 0.13, "width": 0.032, "bottom_y": y - tilt - 0.21,
                                 "segments": 5})
    g = wkit.channels(g)
    rc = g["grid_rc"]
    # hook: the band's front column (theta 0 = column 0), its middle rings
    front = np.nonzero((rc[:, 1] == 0) & (rc[:, 0] == 1))[0][0]
    c = g["V"][front] + np.array([0.0, -0.5 * h / 3, 0.0])
    # the buckle: a square frame (a closed square tube, four sides) and its pin
    w, hh = 0.030, 0.030
    sq = np.array([[-w, -hh], [w, -hh], [w, hh], [-w, hh]])
    path = []
    for i in range(4):
        a, b_ = sq[i], sq[(i + 1) % 4]
        for t in (0.12, 0.88):
            path.append(a + (b_ - a) * t)
    path = np.array(path)
    out = np.array([0.0, 0.0, 1.0])
    P3 = c + np.c_[path[:, 0], path[:, 1], np.full(len(path), 0.010)]
    V, F, _ = wkit.tube(P3, out, 0.0055, 0.0045, sides=4, closed=True, phase=np.pi / 4)
    wkit.append_piece(g, V, F, Z_BODICE, trim=1.0, hook=front)
    pin = c + np.array([[-w, 0.0, 0.012], [0.004, 0.0, 0.016]])
    V, F, _ = wkit.tube(pin, out, 0.0028, 0.0028, sides=4)
    wkit.append_piece(g, V, F, Z_BODICE, trim=1.0, hook=front)
    return g


def fit_over(P, b, body, lower):
    P = belting.fit_over(P, b, body, lower)
    P = wkit.apply_hooks(P, b, body)
    P[:, 1] = np.maximum(P[:, 1], 0.0)
    return P


def weights(W_bound, g, neutral):
    return belting.weights(W_bound, g, neutral)
