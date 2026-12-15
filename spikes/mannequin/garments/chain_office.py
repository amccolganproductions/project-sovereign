"""chain_office -- a lord's chain of office (Lane B, the wardrobe; slot jewel,
LAYER 3.5: over a cloak's shoulders).

A heavy collar of linked gilt plaques lying across the shoulders and hanging
in a deep U on the chest: flat carved plaques alternating with round links,
and at the centre front a large boss set with a stone (painted
extras.trim_hex). Every plaque is a rigid piece on a SPINE POINT that is bound
to the torso and layered clear of what is under it (cut.relayer), as
cross_pendant.py.
"""
import numpy as np

from . import wkit
from .base import TORSO, NECK, Z_BODICE

ID = "chain_office"
SLOT = "jewel"
LAYER = 3.5
OPAQUE = False
MERGE = True
WHO = "lords"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}

N = 40


def params_for(layer):
    return {}


def author(body, params):
    sp, Nn = wkit.necklace(body, N, 0.125, 0.115, 0.055, 0.15, 0.038)
    m = wkit.WMesh()
    spine = m.add(sp, Z_BODICE)
    for i in range(N):
        t = sp[(i + 1) % N] - sp[i - 1]
        R = wkit.rot_cols(t, np.cross(Nn[i], t), Nn[i])
        if i == 0:
            continue
        if i % 2:
            V, F = wkit.superq(sp[i], R, (0.020, 0.012, 0.0055), e=0.35, nu=8, nv=3)
        else:
            V, F = wkit.superq(sp[i], R, (0.011, 0.0085, 0.0065), e=0.8, nu=6, nv=3)
        m.add_piece(V, F, Z_BODICE, hook=spine[i])
    # the centre front: a big boss and its stone, hanging a little below
    up = np.array([0.0, 1.0, 0.0])
    n0 = Nn[0]
    R = wkit.rot_cols(np.cross(up, n0), up, n0)
    c = sp[0] - up * 0.03 + n0 * 0.004
    V, F = wkit.superq(c, R, (0.032, 0.036, 0.010), e=0.45, nu=10, nv=5)
    m.add_piece(V, F, Z_BODICE, hook=spine[0])
    V, F = wkit.superq(c + n0 * 0.010, R, (0.015, 0.018, 0.007), e=0.9, nu=8, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=spine[0])
    V, F = wkit.superq(sp[0] + n0 * 0.002, R, (0.009, 0.012, 0.006), e=0.6, nu=6, nv=4)
    m.add_piece(V, F, Z_BODICE, hook=spine[0])
    return m.arrays()


def fit_over(P, b, body, lower):
    # then lifted over the rolled edges too: across the back of a fur mantle
    # the chain sank into the pressed-down collar roll (wkit.lift_spine)
    P = wkit.finish(P, b, body, lower)
    return wkit.lift_spine(P, b, body, lower, gap=0.012)
