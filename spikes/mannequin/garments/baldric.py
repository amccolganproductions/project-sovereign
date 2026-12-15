"""baldric -- broad diagonal shoulder-to-hip strap (catalogue: slot belt, men).

A broad leather strap (5.2 cm wide, both edges rolled) worn diagonally from the
wearer's right shoulder (x < 0) across the chest and back to the left hip
(x > 0). Carries a heavy diagonal square buckle with pin on the lower left
chest and six carved gilt bosses spaced along the front and back runs (marked
TRIM: brass / gilt buttons).
"""
import numpy as np

from . import base, cut, tailor, wkit
from .base import TORSO, NECK, Z_BODICE

ID = "baldric"
SLOT = "belt"
LAYER = 2.5
OPAQUE = True
MERGE = True
HANG = False
TAILOR = False
SLEEVELESS = True               # ignore hanging sleeves at the left hip / right armpit
WHO = "men"

BIND = {
    Z_BODICE: ("surface", (TORSO, NECK)),
}

N_COLS = 28                     # closed loop: 0 = right shoulder, 14 = left hip
N_ROWS = 4                      # across the 5.2 cm strap width
STRAP_WIDTH = 0.052
BULGE = 0.0028
GAP = 0.009


def params_for(layer):
    return {}


def _orient_strap_faces(V, F, N_ref):
    F = np.asarray(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    n_tri = N_ref[F].mean(axis=1)
    if (fn * n_tri).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    return [tuple(map(int, f)) for f in F]


def _resample_closed(P, n):
    seg = np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1)
    s = np.r_[0.0, np.cumsum(seg)]
    tgt = np.linspace(0.0, s[-1], n, endpoint=False)
    P_ext = np.vstack([P, P[:1]])
    return np.column_stack([np.interp(tgt, s, P_ext[:, k]) for k in range(3)])


def author(body, params):
    neck = body.joint("neck")
    sh_r = body.joint("upperarm.R")     # wearer's right shoulder: x < 0
    hips = body.joint("hips")
    th_l = body.joint("thigh.L")        # wearer's left hip/thigh: x > 0

    arm = body.region([wkit.ARM_JOINTS])
    keep = body.region([TORSO]) & ~arm & ~body.region([("head",), NECK])
    face_ok = keep[body.F].all(axis=1)

    # Top apex squarely on the right shoulder shelf (x < 0, clear of the neck)
    x_sh = 0.68 * sh_r[0]
    sh_pts = body.V[keep & (np.abs(body.V[:, 0] - x_sh) < 0.025) & (body.V[:, 1] > sh_r[1] - 0.01)]
    y_sh = (float(sh_pts[:, 1].max()) if len(sh_pts) else sh_r[1] + 0.035)
    z_sh = float(sh_pts[:, 2].mean()) if len(sh_pts) else 0.5 * (neck[2] + sh_r[2])
    p_top = np.array([x_sh, y_sh, z_sh])

    # Bottom apex outside the left hip (x > 0, at hip-belt / scabbard height)
    y_hip = hips[1] - 0.030
    hip_band = keep & (np.abs(body.V[:, 1] - y_hip) < 0.028) & (body.V[:, 0] > 0.0)
    x_hip = float(body.V[hip_band, 0].max()) if hip_band.any() else abs(th_l[0]) + 0.085
    z_hip = float(body.V[hip_band, 2].mean()) if hip_band.any() else hips[2]
    p_bot = np.array([x_hip, y_hip, z_hip])

    # Slice the trunk along the tilted plane from right shoulder (ph=0) to left hip (ph=pi)
    cen = 0.5 * (p_top + p_bot)
    e1 = p_top - p_bot
    e1 /= np.linalg.norm(e1)
    e2 = np.array([0.0, 0.0, 1.0])
    e2 = e2 - (e2 @ e1) * e1
    e2 /= np.linalg.norm(e2)
    n_plane = np.cross(e1, e2)

    Pk = body.V[keep]
    rel = Pk - cen
    in_slice = np.abs(rel @ n_plane) < 0.015
    u1 = rel[in_slice] @ e1
    u2 = rel[in_slice] @ e2
    ang_s = np.arctan2(u2, u1)
    rad_s = np.hypot(u1, u2)

    ph = 2 * np.pi * np.arange(N_COLS) / N_COLS
    r_loop = np.full(N_COLS, np.nan)
    hw_ang = np.radians(11.0)
    for i, a in enumerate(ph):
        da = np.abs(np.angle(np.exp(1j * (ang_s - a))))
        sel = da < hw_ang
        if sel.any():
            r_loop[i] = (rad_s[sel] * np.cos(da[sel])).max()
    good = ~np.isnan(r_loop)
    if not good.all():
        idx_g = np.flatnonzero(good)
        r_ext = np.r_[r_loop[good], r_loop[good], r_loop[good]]
        i_ext = np.r_[idx_g - N_COLS, idx_g, idx_g + N_COLS]
        r_loop[~good] = np.interp(np.flatnonzero(~good), i_ext, r_ext)
    r_loop = base.lowpass_loop(r_loop[:, None], keep=5)[:, 0] + 0.016

    P_plane = (cen
               + (r_loop * np.cos(ph))[:, None] * e1
               + (r_loop * np.sin(ph))[:, None] * e2)
    # Seat directly onto the trunk surface along the tilted plane track (single pass: no neck slide)
    f_s, bc_s, q_s, _ = base.closest_points(P_plane, body.V, body.F, face_ok)
    N_seat = (bc_s[:, :, None] * body.N[body.F[f_s]]).sum(1)
    N_seat /= np.maximum(np.linalg.norm(N_seat, axis=1, keepdims=True), 1e-12)
    P_mid = q_s + N_seat * 0.016
    P_mid = 0.65 * P_mid + 0.35 * base.lowpass_loop(P_mid, keep=5)
    P_mid = tailor.push_out(P_mid, body, 0.015, face_ok)
    P_mid = _resample_closed(P_mid, N_COLS)

    # Smooth untwisted ribbon frame (T_loop along strap, W_dir across width, N_out outward)
    f_i, bc, _, _ = base.closest_points(P_mid, body.V, body.F, face_ok)
    N_raw = (bc[:, :, None] * body.N[body.F[f_i]]).sum(1)
    for _ in range(3):
        N_raw = 0.5 * N_raw + 0.25 * (np.roll(N_raw, 1, axis=0) + np.roll(N_raw, -1, axis=0))
    T_loop = np.roll(P_mid, -1, axis=0) - np.roll(P_mid, 1, axis=0)
    T_loop /= np.maximum(np.linalg.norm(T_loop, axis=1, keepdims=True), 1e-12)
    N_out = N_raw - (N_raw * T_loop).sum(1, keepdims=True) * T_loop
    N_out /= np.maximum(np.linalg.norm(N_out, axis=1, keepdims=True), 1e-12)
    # Ensure N_out points away from torso interior everywhere
    out_ref = P_mid - cen
    flip = (N_out * out_ref).sum(1) < 0
    N_out[flip] *= -1.0
    W_dir = np.cross(T_loop, N_out)
    W_dir /= np.maximum(np.linalg.norm(W_dir, axis=1, keepdims=True), 1e-12)

    m = wkit.WMesh()
    rc_map = {}
    ring_ids = np.zeros((N_ROWS, N_COLS), np.int64)
    vs = np.linspace(-0.5, 0.5, N_ROWS)
    N_vert_ref = np.zeros((N_ROWS * N_COLS, 3))

    for rr, v in enumerate(vs):
        bul = BULGE * np.cos(np.pi * v)
        pts_r = P_mid + (v * STRAP_WIDTH) * W_dir + bul * N_out
        ring_ids[rr] = m.add(pts_r, Z_BODICE, trim=0.0)
        for cc, vid in enumerate(ring_ids[rr]):
            rc_map[int(vid)] = (rr, cc)
            N_vert_ref[int(vid)] = N_out[cc]

    f_raw = []
    for rr in range(N_ROWS - 1):
        a, b_r = ring_ids[rr], ring_ids[rr + 1]
        for cc in range(N_COLS):
            cc2 = (cc + 1) % N_COLS
            f_raw += [(a[cc], b_r[cc], a[cc2]), (a[cc2], b_r[cc], b_r[cc2])]
    m.faces(_orient_strap_faces(m.V, f_raw, N_vert_ref))

    # Roll both side edges of the broad strap
    for lp in base.boundary_loops(np.array(m.F)):
        wkit.lip(m, lp, Z_BODICE, roll=0.0038, depth=0.0085)

    # 1. Heavy square buckle + pin aligned diagonally on the lower front-left chest
    col_bk = 9
    bk_hook = int(ring_ids[1, col_bk])
    c_bk = P_mid[col_bk] + N_out[col_bk] * (BULGE + 0.0055)
    t_b, w_b, n_b = T_loop[col_bk], W_dir[col_bk], N_out[col_bk]

    ht, hw = 0.030, 0.033
    sq = np.array([[-ht, -hw], [ht, -hw], [ht, hw], [-ht, hw]])
    sq_pts = []
    for i in range(4):
        p0, p1 = sq[i], sq[(i + 1) % 4]
        for frac in (0.14, 0.86):
            u_t, u_w = p0 + (p1 - p0) * frac
            sq_pts.append(c_bk + u_t * t_b + u_w * w_b)
    Vb, Fb, _ = wkit.tube(np.array(sq_pts), n_b, w=0.0065, h=0.0060,
                          sides=4, closed=True, phase=np.pi / 4)
    m.add_piece(Vb, Fb, Z_BODICE, trim=1.0, hook=bk_hook)

    pin_pts = np.array([
        c_bk - ht * t_b + 0.002 * n_b,
        c_bk + 0.006 * t_b + 0.005 * n_b,
    ])
    Vp, Fp, _ = wkit.tube(pin_pts, n_b, w=0.0058, h=0.0058,
                          sides=4, closed=False, caps=True, phase=np.pi / 4)
    m.add_piece(Vp, Fp, Z_BODICE, trim=1.0, hook=bk_hook)

    # 2. Six carved gilt bosses/buttons spaced along the front and back diagonal runs
    for col_st in (3, 6, 12, 17, 21, 25):
        st_hook = int(ring_ids[1, col_st])
        c_st = P_mid[col_st] + N_out[col_st] * (BULGE + 0.0045)
        R_st = wkit.rot_cols(T_loop[col_st], W_dir[col_st], N_out[col_st])
        Vs, Fs = wkit.superq(c_st, R_st, (0.012, 0.012, 0.0060), e=0.45, nu=6, nv=3)
        m.add_piece(Vs, Fs, Z_BODICE, trim=1.0, hook=st_hook)

    out = m.arrays()
    rc = -np.ones((len(out["V"]), 2), np.int64)
    for vid, pair in rc_map.items():
        rc[vid] = pair
    out["grid_rc"] = rc
    return out


def weights(W_bound, g, neutral):
    """Zero arm and lower-leg weights so arm swings and steps never twist the
    diagonal strap; each 4-row column moves rigidly across its width and is
    smoothed round the loop."""
    J = neutral.J
    W = W_bound.copy()
    for n in (*wkit.ARM_JOINTS, "shin.L", "shin.R", "foot.L", "foot.R"):
        if n in J:
            W[:, J[n]] = 0.0
    W[:, J["chest"]] += 1e-6
    W /= W.sum(1, keepdims=True)

    rc = g["grid_rc"]
    band = rc[:, 0] >= 0
    if band.any():
        cols = rc[band, 1].max() + 1
        colW = np.zeros((cols, W.shape[1]))
        np.add.at(colW, rc[band, 1], W[band])
        colW /= np.maximum(colW.sum(1, keepdims=True), 1e-12)
        for _ in range(2):
            colW = 0.5 * colW + 0.25 * (np.roll(colW, 1, axis=0) + np.roll(colW, -1, axis=0))
        W[band] = colW[rc[band, 1]]

    rim = g["rim_src"] >= 0
    W[rim] = W[g["rim_src"][rim]]

    hk = g.get("hook")
    if hk is not None:
        has_hk = hk >= 0
        W[has_hk] = W[hk[has_hk]]
    return W / np.maximum(W.sum(1, keepdims=True), 1e-12)


def fit_over(P, b, body, lower):
    """Lift each diagonal strap column as one rigid cross-section outside the
    tunic, mail, surcoat or waist belt underneath (ignoring hanging sleeves),
    smooth the lift round the loop so the strap stays taut, then re-seat the
    rolled edges, diagonal buckle and gilt bosses."""
    P0 = cut.relayer(P, b, body, lower)
    out = P0.copy()
    rc = b["grid_rc"]
    band = rc[:, 0] >= 0
    rim = b["rim_src"] >= 0

    if band.any():
        idx = np.nonzero(band)[0]
        rows, cols = rc[band, 0].max() + 1, rc[band, 1].max() + 1
        grid = np.zeros((rows, cols), np.int64)
        grid[rc[idx, 0], rc[idx, 1]] = idx

        # Build non-arm lower surface (body trunk + lower garments excluding sleeves & rims)
        arm_j = [body.J[n] for n in wkit.ARM_JOINTS]
        keep_b = ~body.region([wkit.ARM_JOINTS, ("head",)])
        Vs = [body.V]
        Fs = [body.F[keep_b[body.F].all(axis=1)]]
        off = len(body.V)
        from . import fit as gfit
        for p in lower:
            V, F = p["positions"], p["indices"]
            if len(F) == 0:
                continue
            ok = gfit._boundary_distance(V, F) > cut.RIM_CLEAR
            aw = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
            ok &= aw < 0.3
            Fk = F[ok[F].all(axis=1)]
            if len(Fk):
                Vs.append(V)
                Fs.append(Fk + off)
                off += len(V)
        uV, uF = np.vstack(Vs), np.vstack(Fs)
        Nu = base.vertex_normals(uV, uF)

        # Outward strap normal per column
        mid = out[grid].mean(axis=0)
        cen = mid.mean(axis=0)
        T_c = np.roll(mid, -1, axis=0) - np.roll(mid, 1, axis=0)
        T_c /= np.maximum(np.linalg.norm(T_c, axis=1, keepdims=True), 1e-12)
        W_c = out[grid[-1]] - out[grid[0]]
        W_c /= np.maximum(np.linalg.norm(W_c, axis=1, keepdims=True), 1e-12)
        N_c = np.cross(W_c, T_c)
        N_c /= np.maximum(np.linalg.norm(N_c, axis=1, keepdims=True), 1e-12)
        flip = (N_c * (mid - cen)).sum(1) < 0
        N_c[flip] *= -1.0
        for _ in range(2):
            N_c = 0.5 * N_c + 0.25 * (np.roll(N_c, 1, axis=0) + np.roll(N_c, -1, axis=0))
            N_c /= np.maximum(np.linalg.norm(N_c, axis=1, keepdims=True), 1e-12)

        # Measure needed outward lift across all 4 rows of each column
        Q = out[grid].reshape(-1, 3)
        f_i, bc, q, dist = base.closest_points(Q, uV, uF)
        n_u = (bc[:, :, None] * Nu[uF[f_i]]).sum(1)
        n_u /= np.maximum(np.linalg.norm(n_u, axis=1, keepdims=True), 1e-12)
        # Only push against outward-facing lower surfaces
        N_rep = np.tile(N_c, (rows, 1))
        ok_n = (n_u * N_rep).sum(1) > 0.15
        sd = ((Q - q) * N_rep).sum(1)
        need = np.where(ok_n & (dist < 0.09), np.clip(GAP - sd, 0.0, 0.06), 0.0)
        col_lift = need.reshape(rows, cols).max(axis=0)

        # Smooth round the loop without letting any column sink back inward
        for _ in range(2):
            sm = base.lowpass_loop(col_lift[:, None], keep=6)[:, 0]
            col_lift = np.maximum(col_lift, sm)

        for rr in range(rows):
            out[grid[rr]] = out[grid[rr]] + col_lift[:, None] * N_c

    src = b["rim_src"][rim]
    out[rim] = P0[rim] + (out[src] - P0[src])
    out = wkit.apply_hooks(out, b, body)
    out[:, 1] = np.maximum(out[:, 1], 0.0)
    return out
