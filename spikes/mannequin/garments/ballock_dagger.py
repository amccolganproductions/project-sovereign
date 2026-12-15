"""ballock_dagger -- a fourteenth-century ballock (kidney) dagger in its sheath,
hung at the right hip (Lane B, the wardrobe; slot belt, LAYER 2.6).

Bold carved silhouette: two plump round lobes flanking the base of the hilt
over a thin guard bolster, and a plain turned grip swelling steadily to a
broad flared top with no crossbar pommel (hilt, guard and top painted
extras.trim_hex), emerging from a tapering dyed leather sheath with throat
collar and belt loop.

Per soul (fit_over): hung on the fitted belt at the right hip (or at the
natural waist when no belt is worn), scaled by height, swung out to clear
skirts or mail underneath. Skin: the pelvis only -- rigid at the hip.
"""
import numpy as np

from . import tune, wkit
from .base import TORSO, Z_BODICE

ID = "ballock_dagger"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
WHO = "men"
BIND = {Z_BODICE: ("surface", (TORSO,))}
HOOK_WEIGHTS = False

THETA = -1.06         # azimuth: wearer's right hip, clear of front pouch (-0.62) and hanging hand
SHEATH_LEN = 0.225    # sheath length on the neutral (m); ~35 cm overall with hilt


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
    d = -yv * 0.89 + t * 0.45                                  # down the sheath: tip trails back
    d /= np.linalg.norm(d)
    side = np.cross(-d, u)                                     # across the flat of the blade
    side /= np.linalg.norm(side)
    R = wkit.rot_cols(side, -d, u)
    m = wkit.WMesh()
    a = m.add(A[None], Z_BODICE)[0]
    mouth = A + u * 0.015 + d * 0.010

    # sheath (dyed leather): tapering leather sheath + throat welt + belt loop
    s = np.linspace(0.0, 1.0, 7)
    path = mouth[None] + np.outer(s * SHEATH_LEN, d)
    w = 0.0195 - 0.0125 * s                                    # 3.9 cm wide tapering to 1.4 cm
    h = 0.0120 - 0.0065 * s                                    # 2.4 cm thick tapering to 1.1 cm
    V, F, _ = wkit.tube(path, u, w, h, sides=8)
    F = wkit.orient_out(V, F, 0.5 * (path[0] + path[-1]))
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    throat = mouth[None] + np.outer(np.array([0.0, 0.013, 0.028]), d)
    V, F, _ = wkit.tube(throat, u, np.array([0.0215, 0.0225, 0.0200]),
                        np.array([0.0135, 0.0140, 0.0125]), sides=8)
    F = wkit.orient_out(V, F, 0.5 * (throat[0] + throat[-1]))
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    R_loop = wkit.rot_cols(-t, yv, u)
    V, F = wkit.superq(A + u * 0.007 + d * 0.014, R_loop, (0.012, 0.023, 0.009), e=0.35, nu=6, nv=4)
    m.add_piece(V, F, Z_BODICE, trim=0.0, hook=a)

    # guard bolster plate under the two lobes (trim)
    V, F = wkit.superq(mouth - d * 0.004, R, (0.024, 0.005, 0.0115), e=0.45, nu=8, nv=3)
    m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    # guard: two bold round lobes flanking the base of the grip (trim)
    for sgn in (-1.0, 1.0):
        lobe_c = mouth - d * 0.014 + side * (0.0205 * sgn)
        V, F = wkit.superq(lobe_c, R, (0.0175, 0.0185, 0.0165), e=0.92, nu=10, nv=5)
        m.add_piece(V, F, Z_BODICE, trim=1.0, hook=a)

    # plain grip swelling smoothly to a broad flared top (trim)
    s_g = np.array([0.008, 0.030, 0.056, 0.084, 0.106, 0.119, 0.125])
    grip = mouth[None] - np.outer(s_g, d)
    w_g = np.array([0.0115, 0.0110, 0.0125, 0.0155, 0.0195, 0.0215, 0.0120])
    h_g = np.array([0.0105, 0.0100, 0.0115, 0.0135, 0.0165, 0.0180, 0.0100])
    V, F, _ = wkit.tube(grip, u, w_g, h_g, sides=10)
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
    piv = A + u * 0.015 * s
    used = np.zeros(len(Q), bool)
    used[b["faces"].ravel()] = True
    low = used & (Q[:, 1] < A[1] - 0.025 * s)
    high = used & (Q[:, 1] > A[1] + 0.020 * s)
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
            rc_h = wkit.wedge_radius(S, axis, th_h, Qr[high, 1], half_w=np.radians(5), half_h=0.018)
            push_h = max(0.0, float(np.nan_to_num(rc_h + 0.006 - r_h, nan=-1.0).max()))
            if push_h > 0.0:
                Qr = Qr + u * push_h
        best = Qr
        if not low.any():
            break
        dl = Qr[low][:, [0, 2]] - axis
        th_l = np.arctan2(dl[:, 0], dl[:, 1])
        r_l = np.linalg.norm(dl, axis=1)
        rc_l = wkit.wedge_radius(S, axis, th_l, Qr[low, 1], half_w=np.radians(5), half_h=0.02)
        if np.nan_to_num(rc_l + 0.008 - r_l, nan=-1.0).max() <= 0:
            break
    if low.any():
        dl = best[low][:, [0, 2]] - axis
        th_l = np.arctan2(dl[:, 0], dl[:, 1])
        r_l = np.linalg.norm(dl, axis=1)
        rc_l = wkit.wedge_radius(S, axis, th_l, best[low, 1], half_w=np.radians(5), half_h=0.02)
        extra = max(0.0, float(np.nan_to_num(rc_l + 0.007 - r_l, nan=-1.0).max()))
        if extra > 0.0:
            best = best + u * (extra + 0.001)
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best
