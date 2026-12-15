"""sword -- a sword in its scabbard, hung from the belt on the left hip (Lane
B, the wardrobe; slot belt, LAYER 2.6).

Bold carved forms: a scabbard (a flattened tube tapering to a steel chape,
with a steel locket at its mouth), and the hilt standing up out of it -- a
long cross-guard, a leather grip and a heavy round pommel (the steel parts
painted extras.trim_hex). Worn as a knight wears it: the hilt forward of the
hip, the scabbard sloping back so the tip trails behind the leg.

Per soul (fit_over): hung on the fitted belt (wkit.belt_anchor at its
azimuth), carried there rigidly (scaled by height: a child's would be a
short sword), then swung out about the locket, a few degrees at a time,
until the whole scabbard clears the skirt or mail under it. Skin: the pelvis
only -- it is rigid, and seated it stays at the hip.
"""
import numpy as np

from . import wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE

ID = "sword"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
WHO = "martial"
BIND = {Z_BODICE: ("surface", (TORSO,))}
HOOK_WEIGHTS = False

THETA = 0.92          # azimuth: the wearer's left, well forward of the side (clear of the hanging hand)
BLADE = 0.80          # scabbard length on the neutral (m)


def params_for(layer):
    return {}


def frame(theta):
    u = np.array([np.sin(theta), 0.0, np.cos(theta)])        # out
    t = np.array([np.cos(theta), 0.0, -np.sin(theta)])       # round the body, toward the back
    return u, t


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = body.joint("hips")[1] - 0.005
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.04
    u, t = frame(THETA)
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    d = -yv * 0.90 + t * 0.44                                  # down the blade: tip trails back
    d /= np.linalg.norm(d)
    side = np.cross(d, u)                                       # across the flat of the blade
    side /= np.linalg.norm(side)
    m = wkit.WMesh()
    a = m.add(A[None], Z_BODICE)[0]
    mouth = A + u * 0.016 - d * 0.0
    # scabbard: flat tube, tapering
    k = 12
    s = np.linspace(0, 1, k)
    path = mouth[None] + np.outer(s * BLADE, d)
    w = 0.026 - 0.012 * s
    h = 0.011 - 0.004 * s
    V, F, _ = wkit.tube(path, u, w, h, sides=6)
    m.add_piece(V, F, Z_BODICE, hook=a)
    # locket and chape (steel)
    for s0, s1, ww in ((0.0, 0.07, 0.03), (0.90, 1.0, 0.019)):
        p = mouth[None] + np.outer(np.linspace(s0, s1, 3) * BLADE, d)
        V, F, _ = wkit.tube(p, u, ww + 0.003, 0.014 if s0 == 0 else 0.009, sides=6)
        m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)
    # cross-guard: a long bar across the flat, just above the mouth
    cg = mouth - d * 0.012
    R = wkit.rot_cols(side, -d, u)
    V, F = wkit.superq(cg, R, (0.095, 0.009, 0.011), e=0.35, nu=8, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)
    # grip (leather) and pommel (steel)
    grip = cg[None] - np.outer(np.linspace(0.01, 0.11, 4), d)
    V, F, _ = wkit.tube(grip, u, 0.0135, 0.0125, sides=6)
    m.add_piece(V, F, Z_BODICE, hook=a)
    pm = cg - d * 0.135
    V, F = wkit.superq(pm, R, (0.026, 0.024, 0.016), e=0.75, nu=10, nv=5)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)
    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    W = np.zeros_like(W_bound)
    W[:, neutral.J["hips"]] = 1.0
    return W


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = wkit.belt_anchor(lower, body, THETA, body.joint("hips")[1])
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt",))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, t = frame(THETA)
    piv = A + u * 0.016 * s
    best = Q
    for deg in np.arange(0, 36, 2.0):
        # swing out about the tangent axis through the mouth
        ang = np.radians(deg)
        k = t / np.linalg.norm(t)
        X = Q - piv
        Xr = (X * np.cos(ang) + np.cross(k, X) * np.sin(ang) * -1
              + np.outer(X @ k, k) * (1 - np.cos(ang)))
        Qr = Xr + piv
        d = Qr[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        low = Qr[:, 1] < A[1] - 0.03
        rc = wkit.wedge_radius(S, axis, th[low], Qr[low, 1], half_w=np.radians(5), half_h=0.02)
        best = Qr
        if np.nan_to_num(rc + 0.008 - r[low], nan=-1).max() <= 0:
            break
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best
