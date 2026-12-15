"""linen_apron -- a plain linen waist apron (catalogue: slot over, women).

A gathered rectangular linen panel hanging across the front only, from the
waist to mid-shin (`len: calf`, default; or `ankle`), held by a neat linen
waistband tied at the small of the back with a carved knot and two short
hanging tie ends. Worn over a kirtle, gown or cote (LAYER 2); all self-cloth
linen (no secondary trim material), every free edge rolled over.
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT, Z_HEM

ID = "linen_apron"
SLOT = "over"
LAYER = 2
OPAQUE = True
HANG = False                    # waist-down apron: not a full torso bodice (fit.shape_on_body)
TAILOR = False                  # no shoulders or sleeves (fit.tailor_shoulders)
SLEEVELESS = True               # cut.relayer: ignore sleeves of the gown underneath
WHO = "women"

BIND = {
    Z_BODICE: ("surface", (TORSO,)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

W_COLS = 18
W_ROWS = 4
W_HEIGHT = 0.026
P_COLS = 21                     # (was 11 x 5: straight runs 17 cm apart cut inside the hip bulge)
P_ROWS = 10
TH_HALF = np.radians(64.0)      # front apron span: 128 deg across the lap
PANEL_ROW0 = 10                 # offset in grid_rc[:, 0] distinguishing panel from waistband
GAP = 0.009


def params_for(layer):
    return {"len": "ankle" if layer.get("len") == "ankle" else "calf"}


def waist_y(body):
    return body.joint("hips")[1] + 0.080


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
    y_hem = (body.y_ankle + 0.055 if length == "ankle"
             else 0.5 * (body.y_knee + body.y_ankle))

    arm = body.region([wkit.ARM_JOINTS])
    w_band = (body.V[:, 1] >= yw - 0.025) & (body.V[:, 1] <= yw + 0.025) & ~arm
    Pw = body.V[w_band]
    axis_w = np.array([0.0, 0.5 * (Pw[:, 2].min() + Pw[:, 2].max())])
    th_w = 2 * np.pi * np.arange(W_COLS) / W_COLS
    r_w = cut.ring_radius(Pw, axis_w, th_w, yw - 0.025, yw + 0.025)
    r_w = base.lowpass_loop(r_w[:, None], keep=4)[:, 0] + 0.015

    m = wkit.WMesh()
    rc_list = {}

    # 1. Waistband all the way round the waist
    w_rings = cut.band(m, axis_w, th_w, r_w, yw + W_HEIGHT / 2, yw - W_HEIGHT / 2,
                       zone=Z_BODICE, bulge=0.0025, n_rows=W_ROWS)
    for rr, ids in enumerate(w_rings):
        for cc, vid in enumerate(ids):
            rc_list[int(vid)] = (rr, cc)
    w_loops = sorted(base.boundary_loops(np.array(m.F)), key=lambda l: m.V[l][:, 1].mean())
    for lp in (w_loops[-1], w_loops[0]):
        wkit.lip(m, lp, Z_BODICE, roll=0.003, depth=0.007)

    # 2. Tied behind: carved linen knot + two short tie tails at centre back (theta = pi)
    col_back = W_COLS // 2
    back_vid = int(w_rings[1][col_back])
    back_pt = m.V[back_vid]
    R_back = wkit.rot_cols([-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0])
    Vk, Fk = wkit.superq(back_pt + np.array([0.0, -0.002, -0.010]), R_back,
                         (0.017, 0.012, 0.0085), e=0.45, nu=6, nv=3)
    m.add_piece(Vk, Fk, Z_BODICE, trim=0.0, hook=back_vid)

    lower_mask = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < yw)
    obst = body.V[lower_mask]
    axis_p = np.array([0.0, body.joint("hips")[2]])

    for sgn in (-1.0, 1.0):
        n_seg = 2
        tau = np.linspace(0.0, 1.0, n_seg + 1)
        ys_t = (yw - 0.008) + (-0.155) * tau
        th_t = np.pi - sgn * (0.07 + 0.11 * tau)
        grid_t = np.zeros((n_seg + 1, 2, 3))
        for i, (yt, tht) in enumerate(zip(ys_t, th_t)):
            pts = tailor.column_points(obst, axis_p, tht, np.radians(10))
            rt = (pts[:, 0].max() if len(pts) else r_w[col_back]) + 0.024 + 0.006 * tau[i]
            rt = max(rt, np.linalg.norm(back_pt[[0, 2]] - axis_p) + 0.005)
            cen = np.array([axis_p[0] + rt * np.sin(tht), yt, axis_p[1] + rt * np.cos(tht)])
            tang = np.array([np.cos(tht), 0.0, -np.sin(tht)])
            hw = 0.0105
            grid_t[i, 0] = cen - tang * hw
            grid_t[i, 1] = cen + tang * hw
        t_ids = np.zeros((n_seg + 1, 2), np.int64)
        for i in range(n_seg + 1):
            zn = Z_BODICE if i == 0 else (Z_HEM if i == n_seg else Z_SKIRT)
            t_ids[i] = m.add(grid_t[i], zn, trim=0.0)
        f_tail = _orient_faces(m.V, base.grid_faces(t_ids),
                               lambda c: np.c_[np.zeros(len(c)), c[:, 1], np.full(len(c), axis_p[1])])
        f0 = len(m.F)
        m.faces(f_tail)
        lp_tail = base.boundary_loops(np.array(m.F[f0:]))[0]
        wkit.lip(m, lp_tail, None, roll=0.003, depth=0.0065)

    # 3. Front rectangular gathered apron panel (waist to mid-shin / ankle, front only)
    th_p = np.linspace(-TH_HALF, TH_HALF, P_COLS)
    y_top = yw - 0.005
    # match waistband radius along the front arc so the panel tucks cleanly under it
    wb_bot = m.V[w_rings[-1]]
    wb_d = wb_bot[:, [0, 2]] - axis_p
    wb_th = np.arctan2(wb_d[:, 0], wb_d[:, 1])
    wb_r = np.linalg.norm(wb_d, axis=1)
    order = np.argsort(wb_th)
    th_ext = np.r_[wb_th[order] - 2 * np.pi, wb_th[order], wb_th[order] + 2 * np.pi]
    r_ext = np.r_[wb_r[order], wb_r[order], wb_r[order]]
    r_top = np.interp(th_p, th_ext, r_ext) + 0.002

    chains = []
    tan_flare = np.tan(np.radians(10.5))
    for i, th in enumerate(th_p):
        pts = tailor.column_points(obst[obst[:, 1] < y_top], axis_p, th, np.radians(9))
        if len(pts):
            pts = pts.copy()
            pts[:, 0] += 0.028
        bot = np.array([r_top[i] + (y_top - y_hem) * tan_flare, y_hem])
        chains.append(tailor._outer_chain(np.array([r_top[i], y_top]), bot, pts))

    u = np.linspace(0.0, 1.0, P_COLS)
    taper = np.sin(np.pi * u) ** 0.75
    flute_wave = np.cos(5 * np.pi * (2 * u - 1.0))

    p_grid = np.zeros((P_ROWS + 1, P_COLS, 3))
    for rr in range(P_ROWS + 1):
        t = rr / P_ROWS
        y = y_top + (y_hem - y_top) * t
        for c_i, th in enumerate(th_p):
            r = tailor.chain_r(chains[c_i], y)
            r += 0.011 * taper[c_i] * (t ** 0.95) * flute_wave[c_i]
            p_grid[rr, c_i] = [axis_p[0] + r * np.sin(th), y, axis_p[1] + r * np.cos(th)]

    p_ids = np.zeros((P_ROWS + 1, P_COLS), np.int64)
    for rr in range(P_ROWS + 1):
        zn = Z_BODICE if rr == 0 else (Z_HEM if rr == P_ROWS else Z_SKIRT)
        p_ids[rr] = m.add(p_grid[rr], zn, trim=0.0)
        for cc, vid in enumerate(p_ids[rr]):
            rc_list[int(vid)] = (PANEL_ROW0 + rr, cc)

    f_pan = _orient_faces(m.V, base.grid_faces(p_ids),
                          lambda c: np.c_[np.zeros(len(c)), c[:, 1], np.full(len(c), axis_p[1])])
    f0 = len(m.F)
    m.faces(f_pan)
    p_loop = base.boundary_loops(np.array(m.F[f0:]))[0]
    wkit.lip(m, p_loop, None, roll=0.0045, depth=0.011)

    out = m.arrays()
    rc = -np.ones((len(out["V"]), 2), np.int64)
    for vid, (rr, cc) in rc_list.items():
        rc[vid] = (rr, cc)
    out["grid_rc"] = rc
    return out


def weights(W_bound, g, neutral):
    """Waistband moves rigidly down each column with the waist/pelvis (zero arm
    weight); the front apron panel and back tie ends blend smoothly into the
    shared skirt weights so seated figures drape over the lap."""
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
        W2 = cut.side_droop(W2, g["V"], neutral, amount=0.25)
        W[sk] = W2[sk]

    hk = g.get("hook")
    if hk is not None:
        has_hk = hk >= 0
        W[has_hk] = W[hk[has_hk]]
    return W / np.maximum(W.sum(1, keepdims=True), 1e-12)


def fit_over(P, b, body, lower):
    """Clear the fitted kirtle/gown underneath: the waistband sits cleanly
    outside the bodice at waist height, the back knot follows its waistband
    anchor, and every column of the front apron panel clears the skirt below
    while keeping its downward flare."""
    P0 = cut.relayer(P, b, body, lower)
    out = P0.copy()
    rc = b["grid_rc"]
    rim = b["rim_src"] >= 0
    S = wkit.cloth_samples(lower, body)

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

    # 2. Front apron panel: clear the fitted skirt and maintain flare down each column
    pan = rc[:, 0] >= PANEL_ROW0
    if pan.any():
        idx = np.nonzero(pan)[0]
        pr = rc[idx, 0] - PANEL_ROW0
        pc = rc[idx, 1]
        prows, pcols = pr.max() + 1, pc.max() + 1
        pgrid = np.zeros((prows, pcols), np.int64)
        pgrid[pr, pc] = idx
        axis_p = np.array([0.0, body.joint("hips")[2]])
        for c_i in range(pcols):
            col = pgrid[:, c_i]
            d = out[col][:, [0, 2]] - axis_p
            r = np.linalg.norm(d, axis=1)
            th = np.arctan2(d[:, 0], d[:, 1])
            if len(S):
                ru = wkit.wedge_radius(S, axis_p, th, out[col, 1],
                                       half_w=np.radians(6), half_h=0.022, default=0.0)
                r_tgt = np.maximum(r, ru + GAP)
            else:
                r_tgt = r.copy()
            r_tgt[1:] = np.maximum.accumulate(r_tgt[1:])
            scale = r_tgt / np.maximum(r, 1e-9)
            out[col, 0] = axis_p[0] + d[:, 0] * scale
            out[col, 2] = axis_p[1] + d[:, 1] * scale

    # 3. Back tie tails: clear the skirt at the seat
    hk = b.get("hook")
    not_hk = np.ones(len(P), bool) if hk is None else (hk < 0)
    ties = ~band & ~pan & ~rim & not_hk
    if ties.any() and len(S):
        axis_p = np.array([0.0, body.joint("hips")[2]])
        Q = out[ties]
        d = Q[:, [0, 2]] - axis_p
        r = np.linalg.norm(d, axis=1)
        th = np.arctan2(d[:, 0], d[:, 1])
        ru = wkit.wedge_radius(S, axis_p, th, Q[:, 1], half_w=np.radians(6), half_h=0.02, default=0.0)
        r_new = np.maximum(r, ru + GAP)
        scale = (r_new / np.maximum(r, 1e-9))[:, None]
        out[ties, 0] = axis_p[0] + d[:, 0] * scale[:, 0]
        out[ties, 2] = axis_p[1] + d[:, 1] * scale[:, 0]

    # Rolled lips follow their edge vertices; back knot follows its waistband hook
    src = b["rim_src"][rim]
    out[rim] = P0[rim] + (out[src] - P0[src])
    out = wkit.apply_hooks(out, b, body)
    out[:, 1] = np.maximum(out[:, 1], 0.0)
    return out
