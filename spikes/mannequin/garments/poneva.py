"""poneva -- Slavic open-front wool wrap skirt (catalogue: slot over, women).

A pleated wool panel wrapped round the hips and back from waist to calf
(`len: calf`, default; or `ankle`), deliberately open down the centre front so
the long linen shirt underneath shows through, held by a continuous woven
waistband. A wide raised border along the lower hem carries TRIM (the
embroidered hem band).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT, Z_HEM

ID = "poneva"
SLOT = "over"
LAYER = 2
OPAQUE = True
HANG = False                    # waist-down wrap skirt: not a torso bodice
TAILOR = False                  # no shoulders or sleeves
SLEEVELESS = True               # cut.relayer: ignore sleeves of the shirt/gown under it
WHO = "women"

BIND = {
    Z_BODICE: ("surface", (TORSO,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

W_COLS = 36
W_ROWS = 4
W_HEIGHT = 0.026
P_COLS = 37                     # odd: a column straight down the centre back (theta = pi); 8.5 deg apart (was 19: a 3.6 mm chord sag at the hip)
OPEN_TOP = np.radians(24.0)     # half-angle of front opening at the waist (48 deg gap)
OPEN_HEM = np.radians(27.0)     # half-angle of front opening at the hem (54 deg gap)
BAND_WIDTH = 0.040              # height of the embroidered hem band (m)
BAND_PROUD = 0.0045             # outward carved relief of the hem band (m)
PANEL_ROW0 = 10
GAP = 0.009


def params_for(layer):
    return {"len": "ankle" if layer.get("len") == "ankle" else "calf"}


def waist_y(body):
    return body.joint("hips")[1] + 0.078


def _orient_faces(V, F, centre_fn):
    F = np.asarray(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    c = V[F].mean(axis=1)
    if ((c - centre_fn(c)) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    return [tuple(map(int, f)) for f in F]


def author(body, params):
    length = params.get("len", "calf")
    yw = waist_y(body)
    y_hem = (body.y_ankle + 0.050 if length == "ankle"
             else body.y_ankle + 0.38 * (body.y_knee - body.y_ankle))

    arm = body.region([wkit.ARM_JOINTS])
    w_band = (body.V[:, 1] >= yw - 0.025) & (body.V[:, 1] <= yw + 0.025) & ~arm
    Pw = body.V[w_band]
    axis_w = np.array([0.0, 0.5 * (Pw[:, 2].min() + Pw[:, 2].max())])
    th_w = 2 * np.pi * np.arange(W_COLS) / W_COLS
    r_w = cut.ring_radius(Pw, axis_w, th_w, yw - 0.025, yw + 0.025)
    r_w = base.lowpass_loop(r_w[:, None], keep=4)[:, 0] + 0.015

    m = wkit.WMesh()
    rc_map = {}

    # 1. Continuous woven waistband round the waist (trim = 0.0: self wool/cord)
    w_rings = cut.band(m, axis_w, th_w, r_w, yw + W_HEIGHT / 2, yw - W_HEIGHT / 2,
                       zone=Z_BODICE, bulge=0.0025, n_rows=W_ROWS)
    for rr, ids in enumerate(w_rings):
        for cc, vid in enumerate(ids):
            rc_map[int(vid)] = (rr, cc)
    w_loops = sorted(base.boundary_loops(np.array(m.F)), key=lambda l: m.V[l][:, 1].mean())
    for lp in (w_loops[-1], w_loops[0]):
        wkit.lip(m, lp, Z_BODICE, roll=0.003, depth=0.007)

    # 2. Open-front wrap panel: wraps from +OPEN (front-left) round hips & back to 2*pi - OPEN
    y_top = yw - 0.005
    y_band = y_hem + BAND_WIDTH
    # Rows: 0 (top under waistband), then body rows spaced ~7-8 cm (a wrap panel is straight between
    # its rows: with only two body rows the straight run cut inside a stout woman's hip bulge, which
    # stands out between them and showed the gown through the red; user 2026-11-14), then 3 (just
    # above the hem band), 4 (proud top step of the embroidered band), 5 (hem edge of band)
    n_body = max(int(round((y_top - y_band) / 0.075)), 4)
    body_t = np.linspace(0.0, 1.0, n_body, endpoint=False)
    row_ys = np.r_[y_top + body_t * (y_band - y_top), y_band + 0.003, y_band, y_hem]
    row_step = np.r_[np.zeros(n_body + 1), BAND_PROUD, BAND_PROUD]
    row_trim = np.r_[np.zeros(n_body + 1), 1.0, 1.0]
    n_prows = len(row_ys)

    axis_p = np.array([0.0, body.joint("hips")[2]])
    wb_bot = m.V[w_rings[-1]]
    wb_d = wb_bot[:, [0, 2]] - axis_p
    wb_th = np.mod(np.arctan2(wb_d[:, 0], wb_d[:, 1]), 2 * np.pi)
    wb_r = np.linalg.norm(wb_d, axis=1)
    order = np.argsort(wb_th)
    th_ext = np.r_[wb_th[order] - 2 * np.pi, wb_th[order], wb_th[order] + 2 * np.pi]
    r_ext = np.r_[wb_r[order], wb_r[order], wb_r[order]]

    u_col = np.linspace(0.0, 1.0, P_COLS)
    th_top = OPEN_TOP + (2 * np.pi - 2 * OPEN_TOP) * u_col
    th_bot = OPEN_HEM + (2 * np.pi - 2 * OPEN_HEM) * u_col
    r_top = np.interp(th_top, th_ext, r_ext) + 0.002

    lower_mask = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < y_top)
    obst = body.V[lower_mask]

    # Slightly fuller flare round the hips and back, straighter at the front opening edges
    edge_taper = np.sin(np.pi * u_col) ** 0.65
    flare_col = np.radians(9.5 + 3.5 * edge_taper)

    chains = []
    for i in range(P_COLS):
        th_m = 0.5 * (th_top[i] + th_bot[i])
        pts = tailor.column_points(obst, axis_p, th_m, np.radians(9))
        if len(pts):
            pts = pts.copy()
            pts[:, 0] += 0.036
        bot = np.array([r_top[i] + (y_top - y_hem) * np.tan(flare_col[i]), y_hem])
        chains.append(tailor._outer_chain(np.array([r_top[i], y_top]), bot, pts))

    pleat_wave = np.cos(7.0 * (th_bot - np.pi))

    p_grid = np.zeros((n_prows, P_COLS, 3))
    for rr in range(n_prows):
        y = row_ys[rr]
        t = (y_top - y) / max(y_top - y_hem, 1e-6)
        for i in range(P_COLS):
            th = th_top[i] + (th_bot[i] - th_top[i]) * t
            r = tailor.chain_r(chains[i], y)
            r += 0.012 * edge_taper[i] * (t ** 1.05) * pleat_wave[i]
            r += row_step[rr]
            p_grid[rr, i] = [axis_p[0] + r * np.sin(th), y, axis_p[1] + r * np.cos(th)]

    p_ids = np.zeros((n_prows, P_COLS), np.int64)
    for rr in range(n_prows):
        zn = Z_BODICE if rr == 0 else (Z_HEM if rr >= n_prows - 2 else Z_SKIRT)
        p_ids[rr] = m.add(p_grid[rr], zn, trim=float(row_trim[rr]))
        for cc, vid in enumerate(p_ids[rr]):
            rc_map[int(vid)] = (PANEL_ROW0 + rr, cc)

    f_pan = _orient_faces(
        m.V, base.grid_faces(p_ids),
        lambda c: np.c_[np.zeros(len(c)), c[:, 1], np.full(len(c), axis_p[1])],
    )
    f0 = len(m.F)
    m.faces(f_pan)
    # wkit.lip inherits trim per edge vertex: 1.0 along the raised hem band, 0.0 on front/top edges
    p_loop = base.boundary_loops(np.array(m.F[f0:]))[0]
    wkit.lip(m, p_loop, None, roll=0.0045, depth=0.011)

    out = m.arrays()
    rc = -np.ones((len(out["V"]), 2), np.int64)
    for vid, pair in rc_map.items():
        rc[vid] = pair
    out["grid_rc"] = rc
    return out


def weights(W_bound, g, neutral):
    """Waistband columns move rigidly with the waist/pelvis (no arm weights);
    the wrapped wool skirt and embroidered hem band take shared skirt weights
    so seated figures drape over the thighs together with the long shirt."""
    J = neutral.J
    W = W_bound.copy()
    for n in wkit.ARM_JOINTS:
        W[:, J[n]] = 0.0
    W[:, J["hips"]] += 1e-6
    W /= W.sum(1, keepdims=True)

    rc = g["grid_rc"]
    band = (rc[:, 0] >= 0) & (rc[:, 0] < PANEL_ROW0)
    if band.any():
        cols = rc[band, 1].max() + 1
        colW = np.zeros((cols, W.shape[1]))
        np.add.at(colW, rc[band, 1], W[band])
        colW /= np.maximum(colW.sum(1, keepdims=True), 1e-12)
        for _ in range(2):
            colW = 0.5 * colW + 0.25 * (np.roll(colW, 1, axis=0) + np.roll(colW, -1, axis=0))
        W[band] = colW[rc[band, 1]]

    rim = (g["rim_src"] >= 0) & ~np.isin(g["zone"], SKIRT_ZONES)
    W[rim] = W[g["rim_src"][rim]]

    sk = np.isin(g["zone"], SKIRT_ZONES)
    if sk.any():
        W2 = base.blend_skirt(W, g["V"], neutral, top=neutral.crotch_y + 0.05, depth=0.14)
        W2 = cut.side_droop(W2, g["V"], neutral, amount=0.35)
        W[sk] = W2[sk]
    return W / np.maximum(W.sum(1, keepdims=True), 1e-12)


def fit_over(P, b, body, lower):
    """Clear the long shirt underneath round the waist and down every wrapped
    skirt column while preserving the open front and the raised embroidered
    hem band."""
    P0 = cut.relayer(P, b, body, lower)
    out = P0.copy()
    rc = b["grid_rc"]
    rim = b["rim_src"] >= 0
    S = wkit.cloth_samples(lower, body)
    h_scale = body.height / float(b["meta"]["neutral_height"])

    # 1. Waistband clearance round the waist
    band = (rc[:, 0] >= 0) & (rc[:, 0] < PANEL_ROW0)
    if band.any() and len(S):
        idx = np.nonzero(band)[0]
        rows, cols = rc[band, 0].max() + 1, rc[band, 1].max() + 1
        grid = np.zeros((rows, cols), np.int64)
        grid[rc[idx, 0], rc[idx, 1]] = idx
        axis = out[grid.ravel()][:, [0, 2]].mean(0)
        d = out[grid][:, :, [0, 2]] - axis
        r = np.linalg.norm(d, axis=2)
        edge = 0.5 * (r[0] + r[-1])
        bul = np.clip(r - edge[None], 0.0, 0.01)
        need = r - bul
        th = np.arctan2(d.sum(0)[:, 0], d.sum(0)[:, 1])
        ys = out[grid][:, :, 1].mean(axis=1)
        for row in range(rows):
            ru = wkit.wedge_radius(S, axis, th, np.full(cols, ys[row]),
                                   half_w=np.radians(8), half_h=0.018, default=0.0)
            need[row] = np.maximum(need[row], ru + GAP)
        t = np.linspace(0.0, 1.0, rows)[:, None]
        line = need[0][None] + (need[-1] - need[0])[None] * t
        line = line + np.clip(need - line, 0.0, None).max(axis=0)[None]
        for row in range(rows):
            rs = base.lowpass_loop(line[row][:, None], keep=5)[:, 0]
            line[row] = np.maximum(rs, line[row])
            uu = d[row] / np.maximum(r[row], 1e-9)[:, None]
            out[grid[row], 0] = axis[0] + uu[:, 0] * (line[row] + bul[row])
            out[grid[row], 2] = axis[1] + uu[:, 1] * (line[row] + bul[row])

    # 2. Wrap skirt columns: clear the shirt skirt underneath, keep flare and raised hem band
    pan = rc[:, 0] >= PANEL_ROW0
    if pan.any():
        idx = np.nonzero(pan)[0]
        pr = rc[idx, 0] - PANEL_ROW0
        pc = rc[idx, 1]
        prows, pcols = pr.max() + 1, pc.max() + 1
        pgrid = np.zeros((prows, pcols), np.int64)
        pgrid[pr, pc] = idx
        axis_p = np.array([0.0, body.joint("hips")[2]])
        step = np.zeros(prows)
        step[-2:] = BAND_PROUD * h_scale

        for c_i in range(pcols):
            col = pgrid[:, c_i]
            d = out[col][:, [0, 2]] - axis_p
            r = np.linalg.norm(d, axis=1)
            r_base = np.maximum(r - step, 1e-4)
            th = np.arctan2(d[:, 0], d[:, 1])
            if len(S):
                ru = wkit.wedge_radius(S, axis_p, th, out[col, 1],
                                       half_w=np.radians(6), half_h=0.022, default=0.0)
                r_tgt = np.maximum(r_base, ru + GAP)
            else:
                r_tgt = r_base.copy()
            r_tgt[1:] = np.maximum.accumulate(r_tgt[1:])
            r_final = r_tgt + step
            scale = r_final / np.maximum(r, 1e-9)
            out[col, 0] = axis_p[0] + d[:, 0] * scale
            out[col, 2] = axis_p[1] + d[:, 1] * scale

    src = b["rim_src"][rim]
    out[rim] = P0[rim] + (out[src] - P0[src])
    out[:, 1] = np.maximum(out[:, 1], 0.0)
    return out
