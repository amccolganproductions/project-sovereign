"""bascinet -- 14th-century close steel bascinet with a pointed ogival
egg-shaped skull, arched open face, and a mail aventail (camail) hanging from
vervelles along its lower border under the chin and over the neck and shoulders.

Two materials on one mesh:
  - `trim = 0.0`: the rigid steel skull (`Z_SCALP`), 18 mm clear of the skull
    (worn over a padded arming cap), weighted 100% to `head` and kept rigid by
    `post_fit` so `fit.tension` and facial bumps never distort the forged shell.
  - `trim = 1.0`: the mail aventail (`Z_FACE`, `Z_NAPE`, `Z_SHOULDER`) and its
    rolled edges (`extras.trim_hex`), locked to the steel border along its upper
    edge and draped over the neck, collarbones and shoulders like a hood cape.
"""
from __future__ import annotations

import numpy as np

from . import base, coverkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_FACE, Z_NAPE, Z_SHOULDER, HEAD, NECK, TORSO, ARMS

ID = "bascinet"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03
OPAQUE = True
WHO = "martial"
BIND = {
    Z_SCALP: ("surface", (HEAD,)),
    Z_FACE: ("surface", (HEAD, NECK)),
    Z_NAPE: ("surface", (NECK, TORSO, HEAD)),
    Z_SHOULDER: ("surface", (TORSO, ARMS, NECK)),
}

HALF_DEG = (0.0, 18.0, 34.0, 46.0, 56.0, 72.0, 90.0, 110.0, 130.0, 150.0, 166.0, 180.0)
SKULL_EASE = 0.018     # 18 mm clear of skull (over padded arming cap)

_NEUTRAL_BOX = {}


def params_for(layer):
    return {}


def _alphas():
    pos = list(HALF_DEG)
    neg = [-d for d in HALF_DEG[-2:0:-1]]
    return np.radians(np.array(pos + neg, float))


def _sym(vals):
    """Enforce exact left-right symmetry on a symmetric ring (index 0 = front)."""
    rev = np.r_[vals[0], vals[1:][::-1]]
    return 0.5 * (vals + rev)


def _head_box(body):
    ship = hk.ship_head()
    if ship is not None:
        idx, lm = ship
        V = body.V
        cap = V[idx]
        y_crown = float(cap[:, 1].max())
        z_front = float(V[lm["brow"], 2])
        z_back = float(cap[:, 2].min())
        zc = 0.5 * (z_front + z_back)
        y_chin = float(V[lm["chin"], 1]) + hk.SHIP_CHIN_LIFT * (y_crown - float(V[lm["chin"], 1]))
        s = y_crown - y_chin
        brow_y = float(V[lm["brow"], 1])
        band = np.abs(cap[:, 1] - brow_y) < 0.01
        half_w = float(np.abs(cap[band, 0]).max())
        ear_w = float(np.abs(cap[:, 0]).max())
    else:
        h = hk.Head(body)
        y_crown, y_chin, s = h.y_crown, h.y_chin, h.s
        z_front, z_back, zc = h.z_front, h.z_back, h.zc
        half_w = ear_w = h.half_w
    return dict(
        C=np.array([0.0, y_chin + 0.5 * s, zc]),
        s=max(s, 1e-4),
        half_w=max(half_w, 1e-4),
        ear_w=max(ear_w, 1e-4),
        depth=max(z_front - z_back, 1e-4),
    )


def _neutral_box(body):
    key = (str(base.OUT), getattr(body, "mesh", "ship"))
    if key not in _NEUTRAL_BOX:
        _NEUTRAL_BOX[key] = _head_box(base.load_bodies()["neutral"])
    return _NEUTRAL_BOX[key]


def _lip(m: tailor.Mesh, loop, e, n, zone, roll=0.005, depth=0.011, trim=0.0):
    """`tailor.lip` with explicit `trim` propagation onto both rolled edge rings."""
    P = m.V[loop]
    zl = m.zone[loop].copy()
    rr = np.asarray(roll, float).reshape(-1, 1) if np.ndim(roll) else float(roll)
    dd = np.asarray(depth, float).reshape(-1, 1) if np.ndim(depth) else float(depth)
    r1 = m.add(P + e * (rr * 1.1) - n * (rr * 0.3), 0, src=loop, trim=trim)
    r2 = m.add(P - e * dd - n * (rr * 1.4), 0, src=loop, trim=trim)
    for r in (r1, r2):
        m.zone[r] = zl if zone is None else zone
    m.faces(base.strip(loop, r1))
    m.faces(base.strip(r1, r2))
    return r2


def _skull_envelope(head, alphas):
    """Per-column lifted skull profile (r, y) in head frame: 18 mm clear of the
    skull, extra ear room on the ship head, and an egg-shaped nape drop behind
    the ears instead of pinching into the neck hollow."""
    psi = np.radians(np.linspace(1.5, 168.0, 96))
    has_ears = hk.ship_head() is not None
    profiles = []
    for a in alphas:
        d = abs(float(np.degrees(np.angle(np.exp(1j * a)))))

        def lift(P, n, d=d):
            h = head.h(P[:, 1])
            t = np.full(len(P), SKULL_EASE)
            if has_ears:
                t = t + 0.010 * np.exp(-((d - 98.0) / 24.0) ** 2) * np.exp(-((h - 0.42) / 0.16) ** 2)
            return t

        P = hk.hug_path(head, a, psi, lift)
        ry = head.to_ry(P, a)
        # Behind the ears, keep an egg-shaped outer wall below the widest skull
        # level rather than curving inward into the soft nape crease.
        w_back = float(hk.smoothstep(92.0, 128.0, d))
        if w_back > 0.0:
            k_max = int(np.argmax(ry[:, 0]))
            r_occ, y_occ = float(ry[k_max, 0]), float(ry[k_max, 1])
            below = ry[:, 1] < y_occ
            egg_r = np.maximum(ry[below, 0], r_occ - 0.16 * (y_occ - ry[below, 1]))
            ry[below, 0] = (1.0 - w_back) * ry[below, 0] + w_back * egg_r
        profiles.append(ry)
    return profiles


def author(body, params):
    head = hk.Head(body)
    m = tailor.Mesh()
    alphas = _alphas()
    n_cols = len(alphas)
    deg = np.abs(np.degrees(np.angle(np.exp(1j * alphas))))

    # ------------------------------------------------------------------
    # 1. Rigid pointed egg-shaped steel skull (Z_SCALP, trim = 0.0)
    # ------------------------------------------------------------------
    # Arched open face across the brow (0.65 > brow 0.574), sweeping steeply
    # down in front of the ears to frame the cheekbones and round the nape.
    h_rim = hk.knots(alphas, [
        (0, 0.65), (30, 0.63), (44, 0.43), (56, 0.15),
        (90, 0.13), (135, 0.10), (180, 0.08),
    ])
    y_rim = head.y(h_rim)

    profiles = _skull_envelope(head, alphas)
    r_rim = np.zeros(n_cols)
    for j, ry in enumerate(profiles):
        order = np.argsort(ry[:, 1])
        r_rim[j] = float(np.interp(y_rim[j], ry[order, 1], ry[order, 0]))
    r_rim = _sym(r_rim)

    # Tall pointed ogival apex set slightly toward the back of the crown.
    y_apex = head.y_crown + 0.044
    z_apex = head.zc - 0.024
    pole = m.add(np.array([[0.0, y_apex, z_apex]]), Z_SCALP, trim=0.0)[0]

    P_rim = np.c_[r_rim * np.sin(alphas), y_rim, head.zc + r_rim * np.cos(alphas)]
    comb = 0.0035 * (np.cos(alphas) ** 4)

    skull_rings = []
    for u in (0.24, 0.48, 0.74, 1.00):
        s_og = np.sin(0.5 * np.pi * u) ** 0.95
        y_u = y_apex - (y_apex - y_rim) * (u ** 0.95)
        x_u = P_rim[:, 0] * s_og
        z_u = z_apex + (P_rim[:, 2] - z_apex) * s_og + comb * np.sin(np.pi * u)
        # Enforce >= 17 mm clearance over the skull envelope on every row.
        r_cur = np.hypot(x_u, z_u - head.zc)
        r_floor = np.zeros(n_cols)
        for j, ry in enumerate(profiles):
            order = np.argsort(ry[:, 1])
            if y_u[j] <= head.y_crown + 0.016:
                r_floor[j] = float(np.interp(y_u[j], ry[order, 1], ry[order, 0])) - 0.001
        r_new = _sym(np.maximum(r_cur, r_floor))
        scale = r_new / np.maximum(r_cur, 1e-9)
        P_u = np.c_[x_u * scale, y_u, head.zc + (z_u - head.zc) * scale]
        skull_rings.append(m.add(P_u, Z_SCALP, trim=0.0))

    F_sk = [(int(pole), int(skull_rings[0][j]), int(skull_rings[0][(j + 1) % n_cols]))
            for j in range(n_cols)]
    for r0, r1 in zip(skull_rings[:-1], skull_rings[1:]):
        for j in range(n_cols):
            j2 = (j + 1) % n_cols
            F_sk.append((int(r0[j]), int(r1[j]), int(r1[j2])))
            F_sk.append((int(r0[j]), int(r1[j2]), int(r0[j2])))
    m.faces(F_sk)

    # Chunky rolled steel rim (~8.5 mm inward return, >= 8 mm hardware rule).
    F_arr = np.array(m.F, np.int64)
    sk_loop = base.boundary_loops(F_arr)[0]
    e_sk, n_sk = tailor.edge_directions(m.V, F_arr, sk_loop)
    _lip(m, sk_loop, e_sk, n_sk, Z_SCALP, roll=0.006, depth=0.012, trim=0.0)

    # ------------------------------------------------------------------
    # 2. Mail aventail / camail (Z_FACE, Z_NAPE, Z_SHOULDER, trim = 1.0)
    # ------------------------------------------------------------------
    # Tucked 5 mm up and inside the steel skull from the cheek corners round
    # the back (|deg| >= 56), and sweeping snugly under the chin across the
    # front (h = -0.06 at 0 deg -> 0.17 at 56 deg, matching hood chin clearance).
    S, SN = head.S, head.SN
    h_chin = hk.knots(alphas, [(0, -0.06), (22, -0.04), (38, 0.03), (48, 0.10), (56, 0.17)])
    y_av0 = np.where(deg >= 55.5, y_rim + 0.005, head.y(h_chin))

    jaw_pts = S + SN * 0.016
    r_av0 = np.zeros(n_cols)
    for j, a in enumerate(alphas):
        if deg[j] >= 55.5:
            r_av0[j] = r_rim[j] - 0.005
        else:
            w = head.wedge(jaw_pts, a, 7.0)
            band = w[(w[:, 1] >= y_av0[j] - 0.008) & (w[:, 1] <= y_av0[j] + 0.012)]
            r_jaw = float(band[:, 0].max()) if len(band) else 0.075
            # Smoothly meet the tucked cheek-corner radius at 56 deg.
            t_cheek = float(hk.smoothstep(24.0, 56.0, deg[j]))
            r_av0[j] = max(r_jaw, (1.0 - t_cheek) * r_jaw + t_cheek * (r_rim[j] - 0.005))
    r_av0 = _sym(r_av0)

    # Shoulder-cape hem: covers neck, clavicles, shoulder caps and upper back,
    # with a slight point front and back like a 14th-century camail.
    y_hem = hk.knots(alphas, [
        (0, head.y_shoulder - 0.068),
        (55, head.y_shoulder - 0.050),
        (95, head.y_shoulder - 0.036),
        (140, head.y_shoulder - 0.056),
        (180, head.y_shoulder - 0.074),
    ])

    low = S[:, 1] < y_av0.max() + 0.012
    obst = S[low] + SN[low] * 0.026
    av_paths = []
    for j, a in enumerate(alphas):
        pts = head.wedge(obst, a, 7.0)
        pts = pts[pts[:, 1] < y_av0[j] - 1e-4]
        top_ry = np.array([r_av0[j], y_av0[j]])
        H = hk.fall_path(head, a, top_ry, y_hem[j], pts, flare=0.010)
        av_paths.append(head.from_ry(H, a))

    n_av_rows = 4
    G = hk.sample_grid(
        av_paths,
        np.zeros(n_cols),
        np.array([hk.arc(P)[-1] for P in av_paths]),
        n_av_rows,
        bias=1.15,
    )
    # Gentle circumferential smoothing on the draped rows without pulling inside
    # the hull clearance.
    for r in range(1, n_av_rows + 1):
        rr = np.hypot(G[r, :, 0], G[r, :, 2] - head.zc)
        yy = _sym(G[r, :, 1])
        rr_sm = base.lowpass_loop(_sym(rr)[:, None], keep=4)[:, 0]
        rr_new = _sym(np.maximum(rr_sm, rr - 0.0015))
        G[r] = np.c_[rr_new * np.sin(alphas), yy, head.zc + rr_new * np.cos(alphas)]

    row_zones = [Z_FACE, Z_NAPE, Z_SHOULDER, Z_SHOULDER, Z_SHOULDER]
    av_ids = []
    for r in range(n_av_rows + 1):
        av_ids.append(m.add(G[r], row_zones[r], trim=1.0))

    n_f0 = len(m.F)
    F_av = []
    for r0, r1 in zip(av_ids[:-1], av_ids[1:]):
        for j in range(n_cols):
            j2 = (j + 1) % n_cols
            F_av.append((int(r0[j]), int(r1[j]), int(r1[j2])))
            F_av.append((int(r0[j]), int(r1[j2]), int(r0[j2])))
    m.faces(F_av)

    # Roll both boundary loops of the mail aventail with trim = 1.0.
    F_all = np.array(m.F, np.int64)
    av_loops = base.boundary_loops(F_all[n_f0:])
    for loop in av_loops:
        e_av, n_av = tailor.edge_directions(m.V, F_all, loop)
        is_top = float(m.V[loop, 1].mean()) > head.y_neck
        if is_top:
            # Chunky chin border in front; compact roll where tucked inside steel.
            ldeg = np.abs(np.degrees(np.arctan2(m.V[loop, 0], m.V[loop, 2] - head.zc)))
            roll_top = np.where(ldeg < 55.5, 0.0045, 0.0025)
            depth_top = np.where(ldeg < 55.5, 0.0085, 0.0050)
            _lip(m, loop, e_av, n_av, Z_FACE, roll=roll_top, depth=depth_top, trim=1.0)
        else:
            _lip(m, loop, e_av, n_av, Z_SHOULDER, roll=0.0055, depth=0.011, trim=1.0)

    return m.arrays()


def weights(W_bound, g, neutral):
    """Rigid `head` weight on the steel skull (`Z_SCALP`) and upper aventail
    attachment (`Z_FACE`); smoothed neck/torso/shoulder drape on `Z_NAPE` and
    `Z_SHOULDER` so the camail follows neck and shoulders without tearing."""
    W_cov = coverkit.cover_weights(W_bound, g, neutral, arm_zones=(Z_SHOULDER,))
    W_head = np.zeros_like(W_bound)
    W_head[:, neutral.J["head"]] = 1.0

    zone = g["zone"]
    W = W_cov.copy()
    rigid = (zone == Z_SCALP) | (zone == Z_FACE)
    W[rigid] = W_head[rigid]

    nape = zone == Z_NAPE
    if nape.any():
        W[nape] = 0.55 * W_head[nape] + 0.45 * W_cov[nape]
        W[nape] /= np.maximum(W[nape].sum(1, keepdims=True), 1e-12)
    return W


def post_fit(P, b, body):
    """Keep the steel skull and vervelle/chin top edge crisp and rigid in the
    soul's head frame while preserving the fitted neck/shoulder drape below."""
    B0 = _neutral_box(body)
    B1 = _head_box(body)
    sx = max(B1["half_w"] / B0["half_w"], B1["ear_w"] / B0["ear_w"])
    sy = B1["s"] / B0["s"]
    sz = B1["depth"] / B0["depth"]
    P_rigid = B1["C"] + (b["neutral_V"] - B0["C"]) * np.array([sx, sy, sz])

    out = P.copy()
    zone = b["zone"]
    rigid = (zone == Z_SCALP) | (zone == Z_FACE)
    out[rigid] = P_rigid[rigid]

    nape = zone == Z_NAPE
    if nape.any():
        # Blend gently from the rigid skull border into the fitted shoulder cape,
        # without moving inward past any lower-garment collar clearance in `P`.
        blended = 0.50 * P_rigid[nape] + 0.50 * P[nape]
        zc = B1["C"][2]
        r_bl = np.hypot(blended[:, 0], blended[:, 2] - zc)
        r_p = np.hypot(P[nape, 0], P[nape, 2] - zc)
        scale = np.maximum(r_bl, r_p) / np.maximum(r_bl, 1e-9)
        blended[:, 0] *= scale
        blended[:, 2] = zc + (blended[:, 2] - zc) * scale
        out[nape] = blended

    drape = (zone == Z_NAPE) | (zone == Z_SHOULDER)
    if drape.any():
        out[drape] = tailor.push_out(out[drape], body, 0.006)
    return out
