"""eating_knife -- a small plain everyday knife in a leather sheath, hung at the
right hip (Lane B, the wardrobe; slot belt, LAYER 2.6).

Half the length of the daggers (~18 cm overall), kept chunky (>= 10 mm thick)
so it reads clearly at game distance: a compact tapering dyed leather sheath
with throat collar and belt loop, and a plain wooden/horn handle with a small
bolster collar and gently flaring rounded butt -- no cross-guard, discs or
lobes (handle and bolster painted extras.trim_hex).

Per soul (fit_over): hung on the fitted belt, girdle or cord at the right hip
(or at the natural waist when no belt is worn), scaled by height, swung out to
clear skirts underneath. Skin: the pelvis only -- rigid at the hip.
"""
import numpy as np

from . import tune, wkit
from .base import TORSO, Z_BODICE

ID = "eating_knife"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
WHO = "all"
BIND = {Z_BODICE: ("surface", (TORSO,))}
HOOK_WEIGHTS = False

THETA = -1.10         # azimuth: wearer's right hip, clear of front pouch (-0.62) and hanging hand
SHEATH_LEN = 0.112    # compact sheath on the neutral (m); ~18 cm overall with plain handle


def params_for(layer):
    return {}


def frame(theta):
    u = np.array([np.sin(theta), 0.0, np.cos(theta)])         # radially out
    t = np.array([-np.cos(theta), 0.0, np.sin(theta)])        # round the right hip, toward the back
    return u, t


def _belt_anchor(lower, body, b, theta):
    s = wkit.height_ratio(b, body)
    y_waist = tune.cinch_y(body.joint("hips")[1] + 0.075 * s, b, body)
    axis = np.array([0.0, body.joint("hips")[2]])
    belts = [p for p in lower
             if ((p["name"].endswith("belt") or p.get("extras", {}).get("slot") == "belt") and p.get("extras", {}).get("garment") != "baldric")
             and len(p["indices"])]
    for p in belts:
        V = p["positions"][np.unique(p["indices"])]
        d = V[:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        dt = np.abs(np.angle(np.exp(1j * (th - theta))))
        k = dt < np.radians(9)
        if k.sum() >= 4:
            vk = V[k]
            band = vk[:, 1] >= vk[:, 1].max() - 0.055 * s
            vb = vk[band] if band.sum() >= 2 else vk
            db = vb[:, [0, 2]] - axis
            dtb = np.abs(np.angle(np.exp(1j * (np.arctan2(db[:, 0], db[:, 1]) - theta))))
            r = (np.linalg.norm(db, axis=1) * np.cos(dtb)).max()
            y = 0.5 * (vb[:, 1].min() + vb[:, 1].max())
            return np.array([axis[0] + r * np.sin(theta), y, axis[1] + r * np.cos(theta)]), True
    return wkit.belt_anchor(lower, body, theta, y_waist)


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = body.joint("hips")[1] + 0.075
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.018
    u, t = frame(THETA)
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    d = -yv * 0.92 + t * 0.39                                  # gentle natural hang tilt (~23 deg)
    d /= np.linalg.norm(d)
    side = np.cross(-d, u)
    side /= np.linalg.norm(side)
    R = wkit.rot_cols(side, -d, u)
    m = wkit.WMesh()
    a = m.add(A[None], Z_BODICE)[0]
    mouth = A + u * 0.014 + d * 0.008

    # sheath (dyed leather): short chunky tapering sheath + throat welt + belt loop
    s = np.linspace(0.0, 1.0, 6)
    path = mouth[None] + np.outer(s * SHEATH_LEN, d)
    w = 0.0165 - 0.0095 * s                                    # 3.3 cm wide tapering to 1.4 cm
    h = 0.0105 - 0.0050 * s                                    # 2.1 cm thick tapering to 1.1 cm (>= 8 mm)
    V, F, _ = wkit.tube(path, u, w, h, sides=8)
    F = wkit.orient_out(V, F, 0.5 * (path[0] + path[-1]))
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    throat = mouth[None] + np.outer(np.array([0.0, 0.010, 0.022]), d)
    V, F, _ = wkit.tube(throat, u, np.array([0.0180, 0.0190, 0.0170]),
                        np.array([0.0120, 0.0125, 0.0110]), sides=8)
    F = wkit.orient_out(V, F, 0.5 * (throat[0] + throat[-1]))
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    R_loop = wkit.rot_cols(-t, yv, u)
    V, F = wkit.superq(A + u * 0.007 + d * 0.010, R_loop, (0.010, 0.020, 0.008), e=0.35, nu=6, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    # plain handle (trim): neat bolster nestled into sheath mouth + plain gently flaring grip + rounded butt
    V, F = wkit.superq(mouth - d * 0.004, R, (0.014, 0.005, 0.0095), e=0.45, nu=8, nv=3)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    s_g = np.array([0.006, 0.024, 0.044, 0.060, 0.068])
    grip = mouth[None] - np.outer(s_g, d)
    w_g = np.array([0.0120, 0.0125, 0.0138, 0.0150, 0.0095])
    h_g = np.array([0.0085, 0.0090, 0.0098, 0.0105, 0.0070])
    V, F, _ = wkit.tube(grip, u, w_g, h_g, sides=8)
    F = wkit.orient_out(V, F, 0.5 * (grip[0] + grip[-1]))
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
    A, _ = _belt_anchor(lower, body, b, THETA)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, _ = frame(THETA)
    yv = np.array([0.0, 1.0, 0.0])
    k = np.cross(u, yv)
    k /= np.linalg.norm(k)
    piv = A + u * 0.014 * s
    used = np.zeros(len(Q), bool)
    used[b["faces"].ravel()] = True
    low = used & (Q[:, 1] < A[1] - 0.020 * s)
    high = used & (Q[:, 1] > A[1] + 0.016 * s)
    best = Q
    for deg in np.arange(0.0, 28.0, 2.0):
        ang = np.radians(deg)
        X = Q - piv
        Xr = (X * np.cos(ang) + np.cross(k, X) * np.sin(ang)
              + np.outer(X @ k, k) * (1.0 - np.cos(ang)))
        Qr = Xr + piv
        if high.any():
            dh = Qr[high][:, [0, 2]] - axis
            th_h = np.arctan2(dh[:, 0], dh[:, 1])
            r_h = np.linalg.norm(dh, axis=1)
            rc_h = wkit.wedge_radius(S, axis, th_h, Qr[high, 1], half_w=np.radians(5), half_h=0.016)
            push_h = max(0.0, float(np.nan_to_num(rc_h + 0.006 - r_h, nan=-1.0).max()))
            if push_h > 0.0:
                Qr = Qr + u * push_h
        best = Qr
        if not low.any():
            break
        dl = Qr[low][:, [0, 2]] - axis
        th_l = np.arctan2(dl[:, 0], dl[:, 1])
        r_l = np.linalg.norm(dl, axis=1)
        rc_l = wkit.wedge_radius(S, axis, th_l, Qr[low, 1], half_w=np.radians(5), half_h=0.018)
        if np.nan_to_num(rc_l + 0.008 - r_l, nan=-1.0).max() <= 0:
            break
    if low.any():
        dl = best[low][:, [0, 2]] - axis
        th_l = np.arctan2(dl[:, 0], dl[:, 1])
        r_l = np.linalg.norm(dl, axis=1)
        rc_l = wkit.wedge_radius(S, axis, th_l, best[low, 1], half_w=np.radians(5), half_h=0.018)
        extra = max(0.0, float(np.nan_to_num(rc_l + 0.007 - r_l, nan=-1.0).max()))
        if extra > 0.0:
            best = best + u * (extra + 0.001)
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best
