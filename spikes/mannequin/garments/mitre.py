"""mitre -- a bishop's (or mitred abbot's) mitre: two tall pointed shields
front and back (cornua) joined at the sides over the skull with a deep V-cleft
between them, a gilt/embroidered brow band (circulus) and vertical pillar band
up the middle of each face (titulus) marked TRIM, and two short fringed
lappets (infulae) hanging at the back of the neck."""
from __future__ import annotations

import numpy as np

from . import base, coverkit, hairkit, tailor
from . import headkit as hk
from .headkit import Z_SCALP, Z_NAPE, HEAD, NECK, TORSO

ID = "mitre"
SLOT = "head"
LAYER = 2.5
LAYER_REACH = 0.03     # pushed off a garment only where it lies on one (fit.py)
OPAQUE = True
WHO = "clergy"
BIND = {Z_SCALP: ("surface", (HEAD,)), Z_NAPE: ("surface", (HEAD, NECK, TORSO))}

BROW = [(0, 0.71), (55, 0.66), (105, 0.62), (180, 0.61)]
_NEUTRAL_CACHE = {}


def _neutral():
    if "n" not in _NEUTRAL_CACHE:
        _NEUTRAL_CACHE["n"] = base.load_bodies()["neutral"]
    return _NEUTRAL_CACHE["n"]


def _add_titulus(m: tailor.Mesh, shield_rows: np.ndarray, head: hk.Head, j_col: int, sc: float):
    """A crisp raised vertical TRIM band (titulus) up the midline of one shield
    face, from the top of the circulus brow band up into the pointed apex."""
    # shield_rows runs from outer crest (index 0) down to just above circulus (index -1)
    mid = shield_rows[::-1, j_col].copy()   # bottom (at circulus) -> top (at peak)
    n_s = 5
    u = np.linspace(0.02, 0.96, n_s)
    idx_src = np.linspace(0.0, 1.0, len(mid))
    C = np.stack([np.interp(u, idx_src, mid[:, k]) for k in range(3)], axis=-1)

    tang = np.gradient(C, axis=0)
    tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
    sgn_z = 1.0 if C[0, 2] >= head.zc else -1.0
    # side vector across the shield face, chosen so side x tang points outward
    side = np.array([sgn_z, 0.0, 0.0])
    nrm = np.cross(side[None], tang)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
    if (nrm[:, 2] * sgn_z).mean() < 0:
        side = -side
        nrm = -nrm

    # parallel 3.2 cm pillar, tapering neatly into the Gothic apex at the top
    w0 = 0.016 * sc
    w_half = w0 * np.minimum(1.0, (1.0 - u) * 3.4 + 0.22)
    proud = 0.0055 * sc
    tuck = -0.0035 * sc

    rings = []
    for i in range(n_s):
        wh = w_half[i]
        wb = wh + 0.0022 * sc
        pts = np.stack([
            C[i] - side * wb + nrm[i] * tuck,
            C[i] - side * wh + nrm[i] * proud,
            C[i] + side * wh + nrm[i] * proud,
            C[i] + side * wb + nrm[i] * tuck,
        ], axis=0)
        rings.append(m.add(pts, Z_SCALP, trim=1.0))

    F = []
    for i in range(n_s - 1):
        a, b = rings[i], rings[i + 1]
        for k in range(3):
            F += [(a[k], b[k], b[k + 1]), (a[k], b[k + 1], a[k + 1])]
    # close top and bottom bevel ends cleanly
    t = rings[-1]
    F += [(t[0], t[3], t[2]), (t[0], t[2], t[1])]
    b0 = rings[0]
    F += [(b0[0], b0[1], b0[2]), (b0[0], b0[2], b0[3])]
    F = np.asarray(F, np.int64)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    if ((fn[:, 2] * sgn_z) > 0).mean() < 0.5:
        F = F[:, [0, 2, 1]]
    m.faces(F)


def _add_lappets(m: tailor.Mesh, head: hk.Head, brow_pts: np.ndarray, alphas: np.ndarray, sc: float):
    """Two short chunky lappets (infulae) hanging from the back of the brow
    band over the nape to the collar line, with stepped TRIM fringe ends."""
    y_bot = head.y_neck - 0.022 * sc
    S_low = head.S[head.S[:, 1] > y_bot - 0.04]
    N_low = head.SN[head.S[:, 1] > y_bot - 0.04]
    obst = S_low + N_low * (0.010 * sc)
    under = coverkit.under_points(head.body, lift=0.009, y_min=head.y_neck - 0.06)
    if len(under):
        obst = np.vstack([obst, under])

    for side in (-1.0, 1.0):
        az = np.pi + side * np.radians(14.0)
        # interpolate starting point right under the back brow rim
        ang_diff = np.abs(np.angle(np.exp(1j * (alphas - az))))
        k0 = int(np.argmin(ang_diff))
        p_start = brow_pts[k0].copy()
        ry_start = head.to_ry(p_start[None], az)[0]
        top = np.array([ry_start[0] + 0.002 * sc, ry_start[1] + 0.003 * sc])
        pts = head.wedge(obst, az, half_deg=6.0)
        H = hk.fall_path(head, az, top, y_bot, pts, flare=0.003 * sc)
        P3 = head.from_ry(H, az)
        L = hk.arc(P3)[-1]
        # 6 stations: 0..3 main strap, 3..4 crisp step onto TRIM fringe band, 4..5 fringe end
        s_u = np.array([0.0, 0.28, 0.56, 0.77, 0.79, 1.0]) * L
        C = hk.at_arc(P3, s_u)
        # slight outward splay toward the bottom so the pair reads clearly from behind
        u_frac = s_u / max(L, 1e-6)
        C[:, 0] += side * (0.005 * sc) * u_frac

        tang = np.gradient(C, axis=0)
        tang /= np.maximum(np.linalg.norm(tang, axis=1, keepdims=True), 1e-9)
        # outward away from the neck/back (-Z at the back of the head)
        out_hint = np.c_[np.sin(az) * np.ones(len(C)), np.zeros(len(C)), np.cos(az) * np.ones(len(C))]
        nrm = out_hint - (out_hint * tang).sum(1, keepdims=True) * tang
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
        lat = np.cross(tang, nrm)
        lat /= np.maximum(np.linalg.norm(lat, axis=1, keepdims=True), 1e-9)

        thick = 0.0095 * sc
        rings = []
        for i in range(len(C)):
            is_trim = i >= 4
            wh = (0.0115 + 0.0030 * u_frac[i] + (0.0010 if is_trim else 0.0)) * sc
            pr = thick + (0.0018 * sc if is_trim else 0.0)
            # open-backed 4-point chunky bar cross-section (9.5 mm thick)
            pts_ring = np.stack([
                C[i] - lat[i] * wh,
                C[i] - lat[i] * (0.92 * wh) + nrm[i] * pr,
                C[i] + lat[i] * (0.92 * wh) + nrm[i] * pr,
                C[i] + lat[i] * wh,
            ], axis=0)
            rings.append(m.add(pts_ring, Z_NAPE, trim=1.0 if is_trim else 0.0))

        F = []
        for i in range(len(C) - 1):
            a, b = rings[i], rings[i + 1]
            for k in range(3):
                F += [(a[k], b[k], b[k + 1]), (a[k], b[k + 1], a[k + 1])]
        # close top and bottom ends of the solid strap
        r_top = rings[0]
        F += [(r_top[0], r_top[1], r_top[2]), (r_top[0], r_top[2], r_top[3])]
        r_bot = rings[-1]
        F += [(r_bot[0], r_bot[3], r_bot[2]), (r_bot[0], r_bot[2], r_bot[1])]
        F = np.asarray(F, np.int64)
        V = m.V
        fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        cen = V[F].mean(1)
        own = np.array([np.argmin(np.linalg.norm(C - c, axis=1)) for c in cen])
        if (((cen - (C[own] - nrm[own] * 0.01)) * fn).sum(1) > 0).mean() < 0.5:
            F = F[:, [0, 2, 1]]
        m.faces(F)


def author(neutral, params):
    head = hk.Head(neutral)
    sc = head.s / 0.225
    m = tailor.Mesh()

    n_cols = 24
    alphas = hairkit.column_alphas(n_cols, dense=((0, 20, 0.7), (180, 20, 0.7)))
    hb = hk.knots(alphas, BROW)
    B = np.array([coverkit.surface_point(head, a, head.y(h), 0.010 * sc)[0]
                  for a, h in zip(alphas, hb)])

    ctr = np.array([head.axis[0], 0.0, head.axis[1]])
    d_b = B - ctr
    d_b[:, 1] = 0.0
    rad_dir = d_b / np.maximum(np.linalg.norm(d_b, axis=1, keepdims=True), 1e-9)

    y_f0 = float(head.y(0.71))
    h_mitre = 1.05 * head.s          # ~1.05 head heights above the brow band
    y_peak = y_f0 + h_mitre
    y_join = y_f0 + 0.37 * h_mitre   # side join (~2.3 cm above the crown)
    y_cleft = head.y_crown + 0.022 * sc
    y_band = B[:, 1] + 0.16 * head.s

    # Gothic pointed-arch crest front and back, meeting at the side shoulders
    u = np.abs(np.sin(alphas))
    arch = (1.0 - u) * (1.0 + 0.32 * u)
    y_crest = y_join + (y_peak - y_join) * arch

    w_join = head.half_w + 0.022 * sc
    j_back = n_cols // 2
    d_front = 0.72 * (B[0, 2] - head.zc)
    d_back = 0.72 * (head.zc - B[j_back, 2])
    depth_z = np.where(np.cos(alphas) >= 0.0, d_front, d_back)

    P_crest_out = np.c_[
        w_join * np.sin(alphas),
        y_crest,
        head.zc + depth_z * np.cos(alphas),
    ]
    # chunky 15 mm bevelled horn ridge before plunging into the central V-cleft
    in_vec = P_crest_out - np.c_[np.zeros(n_cols), y_crest, np.full(n_cols, head.zc)]
    in_dir = in_vec / np.maximum(np.linalg.norm(in_vec, axis=1, keepdims=True), 1e-9)
    P_crest_in = P_crest_out - in_dir * (0.015 * sc)
    P_crest_in[:, 1] -= 0.002 * sc * arch

    pole_pt = np.array([0.0, y_cleft, head.zc])
    P_cleft_mid = np.c_[
        0.48 * P_crest_in[:, 0],
        0.44 * P_crest_in[:, 1] + 0.56 * y_cleft,
        head.zc + 0.40 * (P_crest_in[:, 2] - head.zc),
    ]

    # outer shield curve from band top up to outer crest
    P_band_base = np.c_[
        B[:, 0] + rad_dir[:, 0] * (0.003 * sc),
        y_band + 0.0025 * sc,
        B[:, 2] + rad_dir[:, 2] * (0.003 * sc),
    ]
    P_join_ring = np.c_[
        w_join * np.sin(alphas),
        np.full(n_cols, y_join),
        head.zc + (depth_z + 0.014 * sc) * np.cos(alphas),
    ]

    def _shield_row(frac):
        # smooth convex barrel/shield interpolation from band base -> join -> crest
        P_lin = (1.0 - frac) * P_band_base + frac * P_crest_out
        swell = 4.0 * frac * (1.0 - frac)
        P_mid = 0.5 * (P_band_base + P_crest_out)
        belly = (0.006 * sc) * swell * rad_dir + 0.22 * swell * (P_join_ring - P_mid)
        out = P_lin + belly
        out[:, 1] = (1.0 - frac) * P_band_base[:, 1] + frac * P_crest_out[:, 1]
        return out

    P_shield_hi = _shield_row(0.67)
    P_shield_lo = _shield_row(0.34)

    # stepped proud circulus (brow TRIM band)
    band_proud = 0.0048 * sc
    P_band_top = np.c_[
        B[:, 0] + rad_dir[:, 0] * (0.003 * sc + band_proud),
        y_band,
        B[:, 2] + rad_dir[:, 2] * (0.003 * sc + band_proud),
    ]
    P_band_bot = np.c_[
        B[:, 0] + rad_dir[:, 0] * band_proud,
        B[:, 1],
        B[:, 2] + rad_dir[:, 2] * band_proud,
    ]

    G = np.stack([
        np.repeat(pole_pt[None], n_cols, axis=0),
        P_cleft_mid,
        P_crest_in,
        P_crest_out,
        P_shield_hi,
        P_shield_lo,
        P_band_base,
        P_band_top,
        P_band_bot,
    ], axis=0)

    ids = hk.grid_mesh(m, G, np.full(G.shape[:2], Z_SCALP), pole=True, outward=None)
    # check winding on the outer shield rows (rows 4..6) and flip if needed
    F_arr = np.asarray(m.F, np.int64)
    V = m.V
    fn = np.cross(V[F_arr[:, 1]] - V[F_arr[:, 0]], V[F_arr[:, 2]] - V[F_arr[:, 0]])
    cen = V[F_arr].mean(1)
    sh_mask = np.isin(F_arr, ids[4:7]).all(axis=1)
    d_out = cen[sh_mask] - np.c_[np.zeros(sh_mask.sum()), cen[sh_mask, 1], np.full(sh_mask.sum(), head.zc)]
    if ((d_out * fn[sh_mask]).sum(1) > 0).mean() < 0.5:
        m.F = [tuple(x) for x in F_arr[:, [0, 2, 1]]]

    # mark circulus brow band rows as TRIM
    m.trim[ids[7]] = 1.0
    m.trim[ids[8]] = 1.0

    # roll the bottom brow rim inward and carry TRIM onto the lip rings
    F_now = np.asarray(m.F, np.int64)
    loop = base.boundary_loops(F_now)[0]
    e, n = tailor.edge_directions(m.V, F_now, loop)
    n0 = len(m.V)
    tailor.lip(m, loop, e, n, None, roll=0.0045 * sc, depth=0.0095 * sc)
    rim_ids = np.arange(n0, len(m.V))
    m.trim[rim_ids] = m.trim[m.rim_src[rim_ids]]

    # vertical TRIM bands (titulus) up front (col 0) and back (col n_cols // 2) shields
    shield_rows = G[3:7]
    _add_titulus(m, shield_rows, head, 0, sc)
    _add_titulus(m, shield_rows, head, j_back, sc)

    # two short lappets at the back
    _add_lappets(m, head, B, alphas, sc)
    return m.arrays()


def fit_over(P, b, body, lower):
    """Preserve the deep V-cleft and stepped orphrey bands against fit.tension."""
    from . import fit as gfit, hairmass as hm, tune
    if getattr(body, "mesh", "lod") != "lod" and hasattr(gfit, "tension"):
        try:
            neutral = _neutral()
            P0 = base.apply_binding(b, body, neutral)
            P0 = gfit.post_smooth(P0, b, getattr(body, "smooth_scale", 1.0))
            T = gfit.tension(P0, b, body=body, max_out=tune.v("hang.bridge", b, body))
            P = P - (T - P0)
        except Exception:
            pass
    return hm.clear_again(P, b, body, lower)


def weights(W, g, neutral):
    return coverkit.cover_weights(W, g, neutral)
