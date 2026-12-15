"""chatelaine_keys -- a forged iron ring with three large keys hanging from the
belt at the hip (Lane B, the wardrobe; slot belt, LAYER 2.6).

A leather belt strap loop and iron chatelaine hook at the left hip-front holding
a large forged iron ring (~6.2 cm across) from which three large medieval keys
(~13-16 cm long, ~1.5x real size) fan downward at -22, +1 and +22 degrees so
all three open bows, collared stems and pierced ward bits read distinctly in
silhouette from 8-12 m. The hook clasp, key ring and three keys are TRIM
(painted extras.trim_hex: forged iron, steel or brass); the belt loop takes the
piece's base colour (leather).
"""
from __future__ import annotations

import numpy as np

from . import base, wkit
from .base import TORSO, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT

ID = "chatelaine_keys"
SLOT = "belt"
LAYER = 2.6
OPAQUE = False
MERGE = True
WHO = "householders"
BIND = {Z_BODICE: ("surface", (TORSO,)), Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS))}
SKIRT_ZONES = (Z_SKIRT,)
HOOK_WEIGHTS = True

THETA = 0.58          # wearer's left hip-front: symmetric to pouch (-0.62), clear of sword (+0.92) and hanging left sleeve/hand


def params_for(layer):
    return {}


def anchor_y(body):
    return body.joint("hips")[1] + 0.075


def _frame(theta):
    u = np.array([np.sin(theta), 0.0, np.cos(theta)])
    t = np.array([np.cos(theta), 0.0, -np.sin(theta)])
    return u, t


def _belt_anchor(lower, body, theta, y_default):
    A, on_belt = wkit.belt_anchor(lower, body, theta, y_default)
    if on_belt:
        return A, True
    axis = np.array([0.0, body.joint("hips")[2]])
    for p in lower:
        if p["name"].endswith(("girdle", "cord")) and len(p["indices"]):
            V = p["positions"][np.unique(p["indices"])]
            d = V[:, [0, 2]] - axis
            th = np.arctan2(d[:, 0], d[:, 1])
            dt = np.abs(np.angle(np.exp(1j * (th - theta))))
            k = dt < np.radians(8)
            if k.sum() >= 4:
                Vw = V[k]
                band = Vw[:, 1] >= Vw[:, 1].max() - 0.05
                dw = d[k][band] if band.any() else d[k]
                dtw = dt[k][band] if band.any() else dt[k]
                if band.any():
                    Vw = Vw[band]
                r = (np.linalg.norm(dw, axis=1) * np.cos(dtw)).max()
                y = 0.5 * (Vw[:, 1].min() + Vw[:, 1].max())
                return np.array([axis[0] + r * np.sin(theta), y, axis[1] + r * np.cos(theta)]), True
    return A, False


def _add_key(m, p_hang, t, yv, u, alpha_deg, shaft_len, bit_sign, shingle_deg, hook_id):
    """Add one closed medieval key (open ring bow, collared stem, and pierced
    cleft ward bit) hanging from `p_hang` at fan angle `alpha_deg`."""
    a = np.radians(alpha_deg)
    d_ax = np.sin(a) * t - np.cos(a) * yv       # down the key shaft
    lat0 = np.cos(a) * t + np.sin(a) * yv       # across the key bow in the hip-tangent plane
    sh = np.radians(shingle_deg)
    lat = np.cos(sh) * lat0 + np.sin(sh) * u    # slight shingle tilt so adjacent bows never share a plane
    nrm = np.cross(lat, d_ax)
    nrm /= np.linalg.norm(nrm)

    # open forged key bow interlocking the key ring (8-station closed loop, >= 8.2 mm flat-to-flat)
    c_bow = p_hang + d_ax * 0.0155
    ph = 2 * np.pi * np.arange(8) / 8
    bow_path = (c_bow[None, :]
                + np.outer(0.0145 * np.cos(ph), lat)
                + np.outer(0.0155 * np.sin(ph), d_ax))
    Vb, Fb, _ = wkit.tube(bow_path, nrm, 0.0058, 0.0058, sides=4, closed=True, phase=np.pi / 4)
    m.add_piece(Vb, Fb, Z_SKIRT, trim=1.0, hook=hook_id)

    # collared cylindrical stem with flared neck collar and rounded pin tip (>= 10.4 mm shaft)
    stem_top = c_bow + d_ax * 0.016
    s_vals = np.array([0.0, 0.14, 0.86, 1.0]) * shaft_len
    stem_path = stem_top[None, :] + np.outer(s_vals, d_ax)
    r_stem = np.array([0.0072, 0.0054, 0.0054, 0.0058])
    Vs, Fs, _ = wkit.tube(stem_path, nrm, r_stem, r_stem, sides=5, closed=False, caps=True)
    Fs[-10:] = Fs[-10:, [0, 2, 1]]                      # wkit.tube orients open end-caps inward
    m.add_piece(Vs, Fs, Z_SKIRT, trim=1.0, hook=hook_id)

    # pierced medieval ward bit: two horizontal bit teeth + outer ward bar framing a real ward slot
    bit_dir = bit_sign * lat
    R_bit = wkit.rot_cols(bit_dir, -d_ax, nrm)
    bit_base = stem_top + d_ax * (shaft_len - 0.015)
    for dy_b in (0.0080, -0.0080):
        c_tooth = bit_base - d_ax * dy_b + bit_dir * 0.0145
        Vt, Ft = wkit.superq(c_tooth, R_bit, (0.0125, 0.0046, 0.0048), e=0.28, nu=6, nv=3)
        m.add_piece(Vt, Ft, Z_SKIRT, trim=1.0, hook=hook_id)
    c_outer = bit_base + bit_dir * 0.0245
    Vo, Fo = wkit.superq(c_outer, R_bit, (0.0046, 0.0126, 0.0050), e=0.28, nu=6, nv=3)
    m.add_piece(Vo, Fo, Z_SKIRT, trim=1.0, hook=hook_id)


def author(body, params):
    axis = np.array([0.0, body.joint("hips")[2]])
    y = anchor_y(body)
    r = wkit.wedge_radius(body.V[~body.region([wkit.ARM_JOINTS])], axis, np.array([THETA]),
                          np.array([y]))[0] + 0.025
    u, t = _frame(THETA)
    yv = np.array([0.0, 1.0, 0.0])
    A = np.array([axis[0], y, axis[1]]) + u * r
    R = wkit.rot_cols(t, yv, u)

    m = wkit.WMesh()
    s_belt = m.add(A[None], Z_BODICE)[0]

    c_ring = A + u * 0.018 - yv * 0.036
    s_ring = m.add(c_ring[None], Z_SKIRT)[0]

    # leather belt strap loop (base colour) + forged chatelaine hook clasp (trim)
    Vl, Fl = wkit.superq(A + u * 0.009 - yv * 0.004, R, (0.0100, 0.024, 0.0105),
                         e=0.35, nu=6, nv=4)
    m.add_piece(Vl, Fl, Z_BODICE, trim=0.0, hook=s_belt)
    Vh, Fh = wkit.superq(A + u * 0.016 - yv * 0.016, R, (0.0080, 0.0120, 0.0065),
                         e=0.45, nu=6, nv=3)
    m.add_piece(Vh, Fh, Z_BODICE, trim=1.0, hook=s_belt)

    # large forged iron key ring (~6.2 cm outer diameter, >= 8.2 mm flat-to-flat)
    r_ring = 0.0265
    ph = 2 * np.pi * np.arange(12) / 12
    ring_path = (c_ring[None, :]
                 + np.outer(r_ring * np.cos(ph), t)
                 + np.outer(r_ring * np.sin(ph), yv))
    Vr, Fr, _ = wkit.tube(ring_path, u, 0.0058, 0.0058, sides=4, closed=True, phase=np.pi / 4)
    m.add_piece(Vr, Fr, Z_SKIRT, trim=1.0, hook=s_ring)

    # three fanned keys: forward (-22 deg), long master (+1 deg), and rear (+22 deg)
    key_specs = (
        (-22.0, 0.104, -1.0, -14.0, -0.0040),
        (1.0,   0.124, -1.0,  12.0,  0.0040),
        (22.0,  0.096,  1.0, -12.0, -0.0010),
    )
    for alpha_deg, shaft_len, bit_sign, shingle_deg, du in key_specs:
        ah = np.radians(alpha_deg * 0.80)
        p_hang = c_ring + r_ring * (np.sin(ah) * t - np.cos(ah) * yv) + u * du
        c_key = p_hang + (np.sin(np.radians(alpha_deg)) * t
                          - np.cos(np.radians(alpha_deg)) * yv) * (0.025 + 0.5 * shaft_len)
        s_k = m.add(c_key[None], Z_SKIRT)[0]
        _add_key(m, p_hang, t, yv, u, alpha_deg, shaft_len, bit_sign, shingle_deg, s_k)

    out = m.arrays()
    out["x_anchor"] = np.tile(A, (len(out["V"]), 1))
    return out


def weights(W_bound, g, neutral):
    J = neutral.J
    W = np.zeros_like(W_bound)
    W[:, J["hips"]] = 0.75
    W[:, J["spine_lower"]] = 0.25
    top = anchor_y(neutral) - 0.02
    return base.blend_skirt(W, g["V"], neutral, top=top, depth=0.18)


def fit_over(P, b, body, lower):
    s = wkit.height_ratio(b, body)
    A0 = b["x_anchor"][0]
    A, _ = _belt_anchor(lower, body, THETA, body.joint("hips")[1] + 0.075 * s)
    V0 = b["neutral_V"]
    Q = A + s * (V0 - A0)
    S = wkit.cloth_samples(lower, body, skip=("belt", "girdle", "cord"))
    axis = np.array([0.0, body.joint("hips")[2]])
    u, t = _frame(THETA)
    piv = A + u * 0.010 * s
    rot_ax = -t / np.linalg.norm(t)
    best = Q
    for deg in np.arange(0.0, 42.0, 2.0):
        ang = np.radians(deg)
        X = Q - piv
        Xr = (X * np.cos(ang) + np.cross(rot_ax, X) * np.sin(ang)
              + np.outer(X @ rot_ax, rot_ax) * (1.0 - np.cos(ang)))
        Qr = Xr + piv
        low = Qr[:, 1] < A[1] - 0.022 * s
        d = Qr[low, :][:, [0, 2]] - axis
        th = np.arctan2(d[:, 0], d[:, 1])
        r = np.linalg.norm(d, axis=1)
        rc = wkit.wedge_radius(S, axis, th, Qr[low, 1], half_w=np.radians(5), half_h=0.02 * s)
        best = Qr
        if np.nan_to_num(rc + 0.006 - r, nan=-1.0).max() <= 0.0:
            break
    best = wkit.clear_rigid(best, S, axis, gap=0.005)
    best[:, 1] = np.maximum(best[:, 1], 0.0)
    return best
