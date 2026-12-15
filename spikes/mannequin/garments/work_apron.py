"""work_apron -- a heavy bib apron for smiths and butchers (slot over, LAYER 2).

Covers the chest and the front down to the knee (`len: knee`, default; or
`calf`), cut as one continuous front sheet with curved underarm sweeps from a
chest bib out to the waist, suspended by a neck strap looped behind the nape
and a waist tie knotted at the small of the back. The straps, back knot and
corner rivets carry TRIM (darker leather thong / hardware contrast).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, NECK, LEGS, LEG_L, LEG_R, PELVIS, Z_BODICE, Z_SKIRT, Z_HEM

ID = "work_apron"
SLOT = "over"
LAYER = 2
OPAQUE = True
HANG = False                    # front-only bib + apron: not a 360-deg bodice hull
TAILOR = False                  # no shoulders or sleeves
SLEEVELESS = True               # cut.relayer: ignore sleeves of the cote/shirt under it
WHO = "all"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
    Z_SKIRT: ("hang1", (LEG_L, LEG_R, PELVIS)),
    Z_HEM: ("hang1", (LEG_L, LEG_R, PELVIS)),
}
SKIRT_ZONES = (Z_SKIRT, Z_HEM)

A_COLS = 21                     # odd: centre column on the midline (x = 0)
B_ROWS = 14                     # bib rows from upper chest down to waist
S_ROWS = 8                      # skirt rows from waist down to knee / mid-shin
TH_WAIST = np.radians(68.0)     # half-span at the waist and down the front skirt
STRAP_TAG = 100                 # grid_rc[:, 0] marker for neck strap (100) and waist tie (101)
GAP = 0.009


def params_for(layer):
    return {"len": "calf" if layer.get("len") == "calf" else "knee"}


def _orient_faces(V, F, centre_fn):
    F = np.asarray(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    c = V[F].mean(axis=1)
    if ((c - centre_fn(c)) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    return [tuple(map(int, f)) for f in F]


def _upper_hull_z(x, z):
    o = np.argsort(x)
    h = []
    for p in zip(x[o], z[o]):
        while len(h) >= 2 and ((h[-1][0] - h[-2][0]) * (p[1] - h[-2][1])
                               - (h[-1][1] - h[-2][1]) * (p[0] - h[-2][0])) >= 0:
            h.pop()
        h.append(p)
    h = np.array(h)
    return np.interp(x, h[:, 0], h[:, 1])


def author(body, params):
    length = params.get("len", "knee")
    neck = body.joint("neck")
    hips = body.joint("hips")
    sh_y = 0.5 * (body.joint("upperarm.L")[1] + body.joint("upperarm.R")[1])

    yw = hips[1] + 0.075
    y_bib = min(neck[1] - 0.075, sh_y - 0.020)
    y_hem = (0.5 * (body.y_knee + body.y_ankle) if length == "calf"
             else body.y_knee - 0.025)

    arm = body.region([wkit.ARM_JOINTS])
    trunk_pts = body.V[~arm & body.region([TORSO, NECK])]
    axis_t = np.array([0.0, body.joint("spine_mid")[2]])
    axis_p = np.array([0.0, hips[2]])

    # 1. Unified front apron sheet: chest bib (rows 0..B_ROWS) + skirt (B_ROWS..B_ROWS+S_ROWS)
    tot_rows = B_ROWS + S_ROWS
    grid = np.zeros((tot_rows + 1, A_COLS, 3))

    # Measure chest radius at y_bib to convert ~9.5 cm chest half-width into azimuth
    r_ch = cut.ring_radius(trunk_pts, axis_t, np.array([0.0]), y_bib - 0.025, y_bib + 0.025)[0]
    th_top = float(np.clip(np.arcsin(np.clip(0.096 / max(r_ch + 0.020, 0.12), 0.2, 0.85)),
                           np.radians(28.0), np.radians(42.0)))

    for rr in range(B_ROWS + 1):
        sb = rr / B_ROWS
        y = y_bib + (yw - y_bib) * sb
        # Curved underarm sweep: narrow across upper chest, sweeping out to waist
        th_h = th_top + (TH_WAIST - th_top) * (sb ** 1.65)
        th_row = np.linspace(-th_h, th_h, A_COLS)
        axis_y = axis_t + (axis_p - axis_t) * sb
        r_row = cut.ring_radius(trunk_pts, axis_y, th_row, y - 0.025, y + 0.025,
                                half_width=np.radians(10))
        r_row = r_row + 0.020
        pts_r = np.c_[axis_y[0] + r_row * np.sin(th_row),
                      np.full(A_COLS, y),
                      axis_y[1] + r_row * np.cos(th_row)]
        # Bridge across chest hollows in plan so heavy hide lies taut across pectorals/bust
        front = np.abs(th_row) <= np.radians(46.0)
        if front.sum() >= 3:
            pts_r[front, 2] = np.maximum(pts_r[front, 2], _upper_hull_z(pts_r[front, 0], pts_r[front, 2]))
        grid[rr] = pts_r

    # Prevent under-bust tuck down the bib columns (taut heavy leather drop)
    for cc in range(A_COLS):
        for rr in range(1, B_ROWS + 1):
            dy = grid[rr - 1, cc, 1] - grid[rr, cc, 1]
            if abs(grid[rr, cc, 0]) < 0.12:
                grid[rr, cc, 2] = max(grid[rr, cc, 2], grid[rr - 1, cc, 2] - 0.22 * dy)

    # Skirt section from waist (row B_ROWS) down to y_hem
    lower_mask = body.region([TORSO, LEGS, ("foot.L", "foot.R")]) & (body.V[:, 1] < yw)
    obst = body.V[lower_mask]
    th_sk = np.linspace(-TH_WAIST, TH_WAIST, A_COLS)
    d_w = grid[B_ROWS][:, [0, 2]] - axis_p
    r_w0 = np.linalg.norm(d_w, axis=1)
    th_w0 = np.arctan2(d_w[:, 0], d_w[:, 1])

    chains = []
    tan_flare = np.tan(np.radians(8.0))
    for i in range(A_COLS):
        th = th_w0[i]
        pts = tailor.column_points(obst[obst[:, 1] < yw], axis_p, th, np.radians(9))
        if len(pts):
            pts = pts.copy()
            pts[:, 0] += 0.032
        bot = np.array([r_w0[i] + (yw - y_hem) * tan_flare, y_hem])
        chains.append(tailor._outer_chain(np.array([r_w0[i], yw]), bot, pts))

    u_col = np.linspace(0.0, 1.0, A_COLS)
    crease_taper = np.sin(np.pi * u_col) ** 0.8
    crease_wave = np.cos(3 * np.pi * (2 * u_col - 1.0))

    for sr in range(1, S_ROWS + 1):
        t = sr / S_ROWS
        y = yw + (y_hem - yw) * t
        for i in range(A_COLS):
            th = th_w0[i] + (th_sk[i] - th_w0[i]) * t
            r = tailor.chain_r(chains[i], y)
            r += 0.006 * crease_taper[i] * t * crease_wave[i]
            grid[B_ROWS + sr, i] = [axis_p[0] + r * np.sin(th), y, axis_p[1] + r * np.cos(th)]

    m = wkit.WMesh()
    rc_map = {}
    sheet_ids = np.zeros((tot_rows + 1, A_COLS), np.int64)
    for rr in range(tot_rows + 1):
        zn = Z_BODICE if rr <= B_ROWS else (Z_HEM if rr == tot_rows else Z_SKIRT)
        sheet_ids[rr] = m.add(grid[rr], zn, trim=0.0)
        for cc, vid in enumerate(sheet_ids[rr]):
            rc_map[int(vid)] = (rr, cc)

    f_sheet = _orient_faces(
        m.V, base.grid_faces(sheet_ids),
        lambda c: np.c_[np.zeros(len(c)), c[:, 1], np.full(len(c), axis_p[1])],
    )
    f0 = len(m.F)
    m.faces(f_sheet)
    lp_sheet = base.boundary_loops(np.array(m.F[f0:]))[0]
    wkit.lip(m, lp_sheet, None, roll=0.0055, depth=0.012)

    # Two chunky corner rivets on the upper bib corners where the neck strap attaches
    for col_idx in (0, A_COLS - 1):
        anc = int(sheet_ids[0, col_idx])
        p_anc = m.V[anc]
        th_c = np.arctan2(p_anc[0] - axis_t[0], p_anc[2] - axis_t[1])
        n_out = np.array([np.sin(th_c), 0.12, np.cos(th_c)])
        n_out /= np.linalg.norm(n_out)
        R_rv = wkit.rot_cols([np.cos(th_c), 0.0, -np.sin(th_c)], [0.0, 1.0, 0.0], n_out)
        Vr, Fr = wkit.superq(p_anc + np.array([0.0, -0.010, 0.0]) + n_out * 0.005,
                             R_rv, (0.0075, 0.0075, 0.0050), e=0.45, nu=6, nv=2)
        m.add_piece(Vr, Fr, Z_BODICE, trim=1.0, hook=anc)

    # 2. Neck strap (TRIM): horseshoe loop from left bib corner round nape to right bib corner
    keep_neck = ~body.region([("head",), wkit.ARM_JOINTS])
    face_ok_neck = keep_neck[body.F].all(axis=1)
    n_neck = 13
    s_n = np.linspace(0.0, 1.0, n_neck)
    # Left corner is col A_COLS-1 (+X), right corner is col 0 (-X)
    p_left = grid[0, -1] + np.array([-0.006, -0.008, -0.004])
    p_right = grid[0, 0] + np.array([0.006, -0.008, -0.004])
    th_n = np.linspace(np.radians(34.0), np.radians(326.0), n_neck)
    r_seed = 0.082 + 0.030 * np.sin(np.pi * s_n)
    y_seed = (y_bib + 0.015) + (neck[1] - 0.004 - (y_bib + 0.015)) * (np.sin(np.pi * s_n) ** 0.75)
    seed_pts = np.c_[neck[0] + r_seed * np.sin(th_n), y_seed, neck[2] + r_seed * np.cos(th_n)]
    fn_i, bc_n, q_n, _ = base.closest_points(seed_pts, body.V, body.F, face_ok_neck)
    N_n = (bc_n[:, :, None] * body.N[body.F[fn_i]]).sum(1)
    N_n /= np.maximum(np.linalg.norm(N_n, axis=1, keepdims=True), 1e-12)
    for _ in range(2):
        N_n[1:-1] = 0.5 * N_n[1:-1] + 0.25 * (N_n[:-2] + N_n[2:])
        N_n /= np.maximum(np.linalg.norm(N_n, axis=1, keepdims=True), 1e-12)
    proj_n = q_n + N_n * 0.021
    blend_end = np.sin(np.pi * s_n) ** 0.55
    lin_end = (1.0 - s_n)[:, None] * p_left + s_n[:, None] * p_right
    neck_path = (1.0 - blend_end)[:, None] * lin_end + blend_end[:, None] * proj_n
    Vn, Fn, _ = wkit.tube(neck_path, N_n, w=0.0125, h=0.0062, sides=4,
                          closed=False, caps=True, phase=np.pi / 4)
    n_ids = m.add_piece(Vn, Fn, Z_BODICE, trim=1.0)
    for vid in n_ids:
        rc_map[int(vid)] = (STRAP_TAG, 0)

    # 3. Waist tie strap + back knot (TRIM): from left waist corner round back to right waist corner
    n_tie = 15
    th_tie = np.linspace(TH_WAIST - np.radians(3.0), 2 * np.pi - TH_WAIST + np.radians(3.0), n_tie)
    w_band = (body.V[:, 1] >= yw - 0.025) & (body.V[:, 1] <= yw + 0.025) & ~arm
    Pw = body.V[w_band]
    r_tie = cut.ring_radius(Pw, axis_p, th_tie, yw - 0.025, yw + 0.025, half_width=np.radians(10))
    r_tie = r_tie + 0.018
    tie_path = np.c_[axis_p[0] + r_tie * np.sin(th_tie),
                     np.full(n_tie, yw),
                     axis_p[1] + r_tie * np.cos(th_tie)]
    # Tuck ends cleanly behind the waist corners of the apron
    tie_path[0] = grid[B_ROWS, -1] + np.array([-0.004, 0.0, -0.004])
    tie_path[-1] = grid[B_ROWS, 0] + np.array([0.004, 0.0, -0.004])
    for _ in range(2):
        tie_path[1:-1] = 0.5 * tie_path[1:-1] + 0.25 * (tie_path[:-2] + tie_path[2:])
    up_tie = np.c_[np.sin(th_tie), np.zeros(n_tie), np.cos(th_tie)]
    Vt, Ft, t_rings = wkit.tube(tie_path, up_tie, w=0.0135, h=0.0062, sides=4,
                                closed=False, caps=True, phase=np.pi / 4)
    t_ids = m.add_piece(Vt, Ft, Z_BODICE, trim=1.0)
    for vid in t_ids:
        rc_map[int(vid)] = (STRAP_TAG + 1, 0)

    # Carved knot at centre back of the waist tie
    mid_ring = t_rings[n_tie // 2]
    back_vid = int(t_ids[mid_ring[0]])
    back_centre = tie_path[n_tie // 2] + np.array([0.0, -0.002, -0.010])
    R_back = wkit.rot_cols([-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0])
    Vk, Fk = wkit.superq(back_centre, R_back, (0.018, 0.013, 0.009), e=0.45, nu=6, nv=3)
    m.add_piece(Vk, Fk, Z_BODICE, trim=1.0, hook=back_vid)

    out = m.arrays()
    rc = -np.ones((len(out["V"]), 2), np.int64)
    for vid, pair in rc_map.items():
        rc[vid] = pair
    out["grid_rc"] = rc
    return out


def weights(W_bound, g, neutral):
    """Zero arm weights so working arms never pull the bib or neck loop; the
    lower apron blends into shared skirt weights so seated or kneeling figures
    drape cleanly over the thighs."""
    J = neutral.J
    W = W_bound.copy()
    for n in wkit.ARM_JOINTS:
        W[:, J[n]] = 0.0
    W[:, J["chest"]] += 1e-6
    W /= W.sum(1, keepdims=True)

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
    """Clear the shirt/cote underneath: bridge the heavy bib tautly across the
    chest, keep every skirt column flaring cleanly over the lower garment, and
    lift the neck strap and back waist tie clear of the collar and waist."""
    P0 = cut.relayer(P, b, body, lower)
    out = wkit.bridge_front(P0, b, body, slope=0.16, xmax=0.17)
    rc = b["grid_rc"]
    rim = b["rim_src"] >= 0
    S = wkit.cloth_samples(lower, body)

    # Sheet grid (rows 0 .. B_ROWS + S_ROWS)
    sheet = (rc[:, 0] >= 0) & (rc[:, 0] < STRAP_TAG)
    if sheet.any():
        idx = np.nonzero(sheet)[0]
        srows, scols = rc[sheet, 0].max() + 1, rc[sheet, 1].max() + 1
        sgrid = np.zeros((srows, scols), np.int64)
        sgrid[rc[idx, 0], rc[idx, 1]] = idx
        axis_p = np.array([0.0, body.joint("hips")[2]])

        # Bib rows: bridge_front lifts the bib over the SKIN only, so over a bust (the kirtle's cloth
        # stands further out than the skin) the bib sat inside the gown and it showed through in
        # patches and holes (user, 2026-11-14; seen on the stout and the average woman). Clear it from
        # the layer under it, then spread the lift over the neighbouring grid points so it does not ripple.
        if len(lower):
            uV, uF = wkit.lower_surface(lower, body, with_body=True, rims=True)   # with the lower layer's rolled edges: a kirtle's placket lip hangs at the belly and stood through the bib
            Nu = base.vertex_normals(uV, uF)
            bib = sgrid[:B_ROWS + 1]
            ids = bib.ravel()
            for _ in range(3):
                Q = out[ids]
                f, bc, q, dd = base.closest_points(Q, uV, uF)
                nb = (bc[:, :, None] * Nu[uF[f]]).sum(1)
                nb /= np.maximum(np.linalg.norm(nb, axis=1, keepdims=True), 1e-12)
                sdb = ((Q - q) * nb).sum(1)
                mv = ((np.clip(GAP - sdb, 0.0, 0.06) * (dd < 0.08))[:, None] * nb).reshape(bib.shape + (3,))
                pad = np.pad(mv, ((1, 1), (1, 1), (0, 0)), mode="edge")
                avg = sum(pad[i:i + bib.shape[0], j:j + bib.shape[1]] for i in range(3) for j in range(3)) / 9.0
                mv = np.where((np.linalg.norm(avg, axis=2) > np.linalg.norm(mv, axis=2))[..., None], avg, mv)
                out[ids] = Q + mv.reshape(-1, 3)
            # ... and what stands in FRONT of a bib vertex (a belly's cloth, a fold hanging forward) is
            # found by looking straight forward: the nearest-surface push above can only see the layer's
            # nearest face, which there is the back of the fold
            Q = out[ids]
            A_, B_, C_ = uV[uF[:, 0]], uV[uF[:, 1]], uV[uF[:, 2]]
            e1, e2 = B_ - A_, C_ - A_
            dz = np.array([0.0, 0.0, 1.0])
            hh = np.cross(dz, e2)
            aa = (e1 * hh).sum(1)
            okf = np.abs(aa) > 1e-12
            ff = np.where(okf, 1.0 / np.where(okf, aa, 1.0), 0.0)
            z_hit = np.full(len(Q), -9.0)
            for k in range(len(Q)):
                ss = Q[k] - A_
                u_ = ff * (ss * hh).sum(1)
                qq = np.cross(ss, e1)
                v_ = ff * qq[:, 2]
                t_ = ff * (e2 * qq).sum(1)
                hit = okf & (u_ >= 0) & (v_ >= 0) & (u_ + v_ <= 1) & (t_ > 0.0) & (t_ < 0.07)
                if hit.any():
                    z_hit[k] = Q[k, 2] + t_[hit].max()
            fwd = np.clip(z_hit + GAP - Q[:, 2], 0.0, 0.08) * (z_hit > -8.0)
            out[ids, 2] = Q[:, 2] + fwd

        for c_i in range(scols):
            # Skirt rows (from waist row B_ROWS down to hem)
            col = sgrid[B_ROWS:, c_i]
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

    # Waist tie clearance round the flanks and back
    tie = rc[:, 0] == (STRAP_TAG + 1)
    if tie.any() and len(S):
        axis_p = np.array([0.0, body.joint("hips")[2]])
        Q = out[tie]
        d = Q[:, [0, 2]] - axis_p
        r = np.linalg.norm(d, axis=1)
        th = np.arctan2(d[:, 0], d[:, 1])
        ru = wkit.wedge_radius(S, axis_p, th, Q[:, 1],
                               half_w=np.radians(7), half_h=0.020, default=0.0)
        r_new = np.maximum(r, ru + 0.007)
        scale = r_new / np.maximum(r, 1e-9)
        out[tie, 0] = axis_p[0] + d[:, 0] * scale
        out[tie, 2] = axis_p[1] + d[:, 1] * scale

    # Neck strap clearance over the collar / shoulders of the garment underneath
    neck_s = rc[:, 0] == STRAP_TAG
    if neck_s.any() and len(lower):
        uV, uF = wkit.lower_surface(lower, body, with_body=True, rims=False)
        Nu = base.vertex_normals(uV, uF)
        Q = out[neck_s].copy()
        f, bc, q, d = base.closest_points(Q, uV, uF)
        n = (bc[:, :, None] * Nu[uF[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        sd = ((Q - q) * n).sum(1)
        move = np.clip(0.006 - sd, 0.0, 0.03) * (d < 0.06)
        out[neck_s] = Q + move[:, None] * n

    # Rolled lips follow their edge vertices; knot and rivets follow their hooks
    src = b["rim_src"][rim]
    out[rim] = P0[rim] + (out[src] - P0[src])
    out = wkit.apply_hooks(out, b, body)
    out[:, 1] = np.maximum(out[:, 1], 0.0)
    return out
