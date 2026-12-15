"""cross_pendant -- a cross on a cord, for clergy (Lane B, the wardrobe; slot
jewel, LAYER 2.6).

A dark cord round the neck, lying over the shoulders and hanging on the
breastbone, and a bold carved cross (a hand's width tall, painted
extras.trim_hex: boxwood, or gilt for a prelate) hanging from it.

Built on SPINE POINTS (vertices no face uses), bound to the torso like any
cloth and pushed clear of the habit or tunic under them by the framework's
own layering (cut.relayer); each ring of the cord, and the cross, then follow
their spine point rigidly (wkit hooks), so the cross stays a rigid form.
"""
import numpy as np

from . import wkit
from .base import TORSO, NECK, Z_BODICE

ID = "cross_pendant"
SLOT = "jewel"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "clergy"
BIND = {Z_BODICE: ("surface", (TORSO, NECK))}

N = 36


def params_for(layer):
    return {}


def author(body, params):
    sp, Nn = wkit.necklace(body, N, 0.078, 0.082, 0.035, 0.17, 0.028)
    m = wkit.WMesh()
    spine = m.add(sp, Z_BODICE)
    V, F, rings = wkit.tube(sp, np.array([0.0, 1.0, 0.0]), 0.0035, 0.0035, sides=4, closed=True)
    ids = m.add_piece(V, F, Z_BODICE)
    for i in range(N):
        m.hook[ids[rings[i]]] = spine[i]
    # the cross, hanging from the lowest point: the flat facing out
    n0 = Nn[0]
    up = np.array([0.0, 1.0, 0.0])
    x = np.cross(up, n0)
    R = wkit.rot_cols(x, up, n0)
    top = sp[0] + n0 * 0.004
    for c, h in ((top - up * 0.010, (0.006, 0.008, 0.004)),           # the bail
                 (top - up * 0.058, (0.0095, 0.046, 0.0065)),         # the upright
                 (top - up * 0.040, (0.030, 0.0095, 0.0065))):        # the arms
        V, F = wkit.superq(c, R, h, e=0.3 if h[1] > 0.009 else 0.8, nu=8, nv=4)
        m.add_piece(V, F, Z_BODICE, trim=1.0, hook=spine[0])
    return m.arrays()


def fit_over(P, b, body, lower):
    """wkit.finish, then the front of the cord and the cross cleared OUTWARD of
    everything under them, rolled edges included: finish places the spine
    points against the lower layers WITHOUT their rolled edges (the rim
    trap), so where the cord crosses a cowl's or a cape's hem the point was
    held only off the habit beneath -- and the cross, hanging from it, came
    out under the cape, buried (seen on the friar). Here each front spine
    point is moved straight out (about the neck's vertical axis) until it
    clears every cloth sample in its wedge, the cord's rings follow, and the
    cross is translated clear as one rigid piece."""
    P = wkit.finish(P, b, body, lower)
    S = wkit.cloth_samples(lower, body)
    axis = np.array([0.0, body.joint("neck")[2]])
    sp = np.arange(N)
    ph = 2 * np.pi * sp / N
    front = (np.cos(ph) > 0.2) & (P[sp, 1] < body.joint("neck")[1] - 0.06)
    if front.any():
        Q = P[sp[front]]
        d = Q[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Q[:, 1], half_w=np.radians(4), half_h=0.02)
        need = np.nan_to_num(rc + 0.008 - r, nan=0.0).clip(0, 0.08)
        # a smooth lift along the cord (no kinks where one sample sticks out)
        full = np.zeros(N)
        full[sp[front]] = need
        for _ in range(3):
            full = np.maximum(full, 0.5 * (np.roll(full, 1) + np.roll(full, -1)) * front)
        u = np.c_[np.sin(th), np.cos(th)]
        P = P.copy()
        P[sp[front], 0] += u[:, 0] * full[sp[front]]
        P[sp[front], 2] += u[:, 1] * full[sp[front]]
    P = wkit.apply_hooks(P, b, body)
    cross = (b["trim"] > 0.5) & (b["hook"] == sp[0])
    if cross.any():
        P[cross] = wkit.clear_rigid(P[cross], S, axis, gap=0.006)
    return P
