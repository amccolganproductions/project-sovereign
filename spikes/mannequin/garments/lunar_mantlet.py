"""lunar_mantlet -- short crescent-hem shoulder cape (catalogue: slot outer, women).

Closed all the way round the throat with a short standing collar and a carved
crescent clasp at the front, draping over the shoulders down to the elbows at
the sides while dipping in a sweeping crescent curve down both the front and
the back (`len: waist`, default; or `hip`). The standing collar, front clasp
and raised crescent lower border carry TRIM.
"""
import numpy as np

from . import base, cut, tailor, tune, wkit
from .base import TORSO, NECK, ARMS, Z_CAPE, Z_SKIRT, Z_HEM, Z_EDGE

ID = "lunar_mantlet"
SLOT = "outer"
LAYER = 3
OPAQUE = True
HANG = False                    # cape silhouette shaped by column hull drape + post_fit
TAILOR = False                  # cape has no fitted armscye sleeves
WHO = "women"

BIND = {
    Z_EDGE: ("surface", (TORSO, NECK)),
    Z_CAPE: ("surface", (TORSO, NECK, ARMS)),
    Z_SKIRT: ("hang2", (("upperarm.L", "forearm.L"), ("upperarm.R", "forearm.R"), TORSO)),
    Z_HEM: ("hang2", (("upperarm.L", "forearm.L"), ("upperarm.R", "forearm.R"), TORSO)),
}

M_COLS = 28                     # periodic: col 0 front, col 7 left elbow, col 14 back, col 21 right elbow
BORDER_PROUD = 0.0045           # outward carved step of the crescent border (m)
FLARE_FROM_ROW = 3              # row index below which radius never narrows toward the hem
FOLD_AMP = 0.015


def params_for(layer):
    return {"len": "hip" if layer.get("len") == "hip" else "waist"}


def _orient_faces(V, F, centre_fn):
    F = np.asarray(F, np.int64)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    c = V[F].mean(axis=1)
    if ((c - centre_fn(c)) * fn).sum(1).mean() < 0:
        F = F[:, [0, 2, 1]]
    return [tuple(map(int, f)) for f in F]


def _hem_curve(body, length, th):
    """High arch at the elbows (th = +-pi/2), sweeping down in a crescent curve
    at both centre front (th = 0) and centre back (th = pi)."""
    y_elbow = 0.5 * (body.joint("forearm.L")[1] + body.joint("forearm.R")[1])
    if length == "hip":
        y_side = y_elbow + 0.005
        dip = 0.165
    else:
        y_side = y_elbow + 0.035
        dip = 0.120
    return y_side - dip * (np.abs(np.cos(th)) ** 1.35)


def author(body, params):
    length = params.get("len", "waist")
    neck = body.joint("neck")
    axis = np.array([0.0, neck[2]])
    y_nb = neck[1] - 0.022

    th = 2 * np.pi * np.arange(M_COLS) / M_COLS
    yh_col = _hem_curve(body, length, th)

    # Neck ring radius round the closed base of the throat (clear below the chin)
    neck_band = (np.abs(body.V[:, 1] - y_nb) < 0.022) & body.region([NECK, TORSO]) & (np.abs(body.V[:, 0]) < 0.11)
    Pn = body.V[neck_band]
    r_neck = np.zeros(M_COLS)
    for i, a in enumerate(th):
        rn = tailor.column_points(Pn, axis, a, np.radians(22))
        r_neck[i] = (rn[:, 0].max() if len(rn) else 0.068) + 0.014
    r_neck = base.lowpass_loop(r_neck[:, None], keep=4)[:, 0]

    # Hull-drape chain per column over torso + upper arms/elbows, rounded over shoulders
    head = body.region([("head",)])
    obst = body.V[~head]
    chains = []
    for i, a in enumerate(th):
        yh = yh_col[i]
        sub = obst[(obst[:, 1] < y_nb - 0.006) & (obst[:, 1] > yh - 0.04)]
        pts = tailor.column_points(sub, axis, a, np.radians(12))
        if len(pts):
            pts = pts.copy()
            pts[:, 0] += 0.020
            r_max = float(pts[:, 0].max())
        else:
            r_max = 0.18
        r_bot = max(r_max + 0.026, r_neck[i] + 0.105)
        H = tailor._outer_chain(np.array([r_neck[i], y_nb]), np.array([r_bot, yh]), pts)
        # Corner-cut 3 passes so the cape drapes smoothly over the shoulder caps
        for _ in range(3):
            Q = [H[0]]
            for p0, p1 in zip(H[:-1], H[1:]):
                Q += [0.75 * p0 + 0.25 * p1, 0.25 * p0 + 0.75 * p1]
            Q.append(H[-1])
            H = np.array(Q)
        L = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(H, axis=0), axis=1))]
        chains.append((L, H))

    # Row 0: standing collar top; Rows 1..7: neckline down to stepped crescent border
    s_cape = np.array([0.0, 0.24, 0.50, 0.75, 0.885, 0.892, 1.00])
    step_cape = np.array([0.0, 0.0, 0.0, 0.0, 0.0, BORDER_PROUD, BORDER_PROUD])
    trim_cape = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0])
    zone_cape = [Z_CAPE, Z_CAPE, Z_CAPE, Z_SKIRT, Z_SKIRT, Z_HEM, Z_HEM]

    cape_grid = np.zeros((len(s_cape), M_COLS, 3))
    for rr, (s, st) in enumerate(zip(s_cape, step_cape)):
        for c_i, a in enumerate(th):
            L, H = chains[c_i]
            dist_s = s * L[-1]
            r = float(np.interp(dist_s, L, H[:, 0]))
            y = float(np.interp(dist_s, L, H[:, 1]))
            r += 0.008 * min(s * 4.0, 1.0)
            r += FOLD_AMP * (s ** 1.15) * np.cos(9.0 * a)
            r += st
            cape_grid[rr, c_i] = [axis[0] + r * np.sin(a), y, axis[1] + r * np.cos(a)]

    # Standing collar ring above row 1 (closed all round the throat, below the chin)
    collar = cape_grid[0] + np.array([0.0, 0.018, 0.0])
    collar[:, [0, 2]] = axis + (collar[:, [0, 2]] - axis) * 0.94

    all_rows = np.concatenate([collar[None], cape_grid], axis=0)
    all_zones = [Z_EDGE] + zone_cape
    all_trims = [1.0] + list(trim_cape)
    n_rings = len(all_rows)

    m = wkit.WMesh()
    rc_map = {}
    ring_ids = np.zeros((n_rings, M_COLS), np.int64)
    for rr in range(n_rings):
        ring_ids[rr] = m.add(all_rows[rr], all_zones[rr], trim=float(all_trims[rr]))
        for cc, vid in enumerate(ring_ids[rr]):
            rc_map[int(vid)] = (rr, cc)

    f_raw = []
    for rr in range(n_rings - 1):
        a, b_r = ring_ids[rr], ring_ids[rr + 1]
        for cc in range(M_COLS):
            cc2 = (cc + 1) % M_COLS
            f_raw += [(a[cc], b_r[cc], a[cc2]), (a[cc2], b_r[cc], b_r[cc2])]
    f_cape = _orient_faces(
        m.V, f_raw,
        lambda c: np.c_[np.zeros(len(c)), c[:, 1], np.full(len(c), axis[1])],
    )
    m.faces(f_cape)

    # Close both circular free edges (collar top and crescent hem); both inherit trim = 1.0
    loops = sorted(base.boundary_loops(np.array(m.F)), key=lambda l: m.V[l][:, 1].mean())
    wkit.lip(m, loops[-1], Z_EDGE, roll=0.0040, depth=0.009)
    wkit.lip(m, loops[0], Z_HEM, roll=0.0048, depth=0.011)

    # Chunky crescent brooch-clasp fastening the throat at centre front (col 0, row 1)
    front_vid = int(ring_ids[1, 0])
    p_front = m.V[front_vid]
    ang_c = np.linspace(-0.78 * np.pi, -0.22 * np.pi, 5)
    c_path = p_front + np.c_[
        0.017 * np.cos(ang_c),
        0.006 + 0.013 * np.sin(ang_c),
        0.009 + 0.002 * np.sin(-ang_c),
    ]
    up_front = np.array([0.0, 0.0, 1.0])
    Vc, Fc, _ = wkit.tube(c_path, up_front, w=0.0068, h=0.0062, sides=4,
                          closed=False, caps=True, phase=np.pi / 4)
    m.add_piece(Vc, Fc, Z_EDGE, trim=1.0, hook=front_vid)

    out = m.arrays()
    rc = -np.ones((len(out["V"]), 2), np.int64)
    for vid, pair in rc_map.items():
        rc[vid] = pair
    out["grid_rc"] = rc
    return out


def post_fit(P, b, body):
    """Keep every column of the mantlet flaring smoothly from the shoulder caps
    down to the crescent hem (preserving the stepped crescent border and soft
    folds), with rolled lips following their edge vertices."""
    rc = b["grid_rc"]
    g = rc[:, 0] >= 0
    if not g.any():
        return P
    neck = body.joint("neck")
    axis = np.array([neck[0], neck[2]])
    h_scale = body.height / float(b["meta"]["neutral_height"])

    out = P.copy()
    rows, cols = rc[g, 0].max() + 1, rc[g, 1].max() + 1
    idx = np.zeros((rows, cols), np.int64)
    idx[rc[g, 0], rc[g, 1]] = np.nonzero(g)[0]
    full = tune.v("full.cape", b, body)

    step = np.zeros(rows)
    step[-2:] = BORDER_PROUD * h_scale

    for c_i in range(cols):
        col = idx[:, c_i]
        d = P[col][:, [0, 2]] - axis
        r = np.linalg.norm(d, axis=1)
        r_base = np.maximum(r - step, 1e-4)
        rm = r_base.copy()
        rm[FLARE_FROM_ROW:] = np.maximum.accumulate(r_base[FLARE_FROM_ROW:])
        if full != 1.0:
            tt = np.clip((np.arange(rows) - FLARE_FROM_ROW) / max(rows - 1 - FLARE_FROM_ROW, 1), 0.0, 1.0)
            rm = rm * (1.0 + (full - 1.0) * tt)
        th_c = np.arctan2(d[-1, 0], d[-1, 1])
        t = np.clip((np.arange(rows) - 1) / max(rows - 2, 1), 0.0, 1.0)
        rm = rm + 0.45 * FOLD_AMP * (t ** 1.15) * (1.0 + np.cos(9.0 * th_c)) * h_scale + step
        scale = rm / np.maximum(r, 1e-9)
        out[col, 0] = axis[0] + d[:, 0] * scale
        out[col, 2] = axis[1] + d[:, 1] * scale

    rim = b["rim_src"] >= 0
    src = b["rim_src"][rim]
    out[rim] = P[rim] + (out[src] - P[src])
    return out


def fit_over(P, b, body, lower):
    """Run after post_fit and fit.cloak_rest: re-seat the rigid crescent throat
    clasp onto its settled neckline hook without undoing shoulder rest."""
    return wkit.finish(P, b, body, lower, relayer=False)


def weights(W_bound, g, neutral):
    """Upper torso, neck and gentle upper-arm follow on the lateral elbow arches
    (zero forearm, hand and leg weight, so bent elbows emerge cleanly from under
    the cape without pulling the crescent hem)."""
    J = neutral.J
    W = W_bound.copy()
    for n in ("forearm.L", "forearm.R", "hand.L", "hand.R",
              "thigh.L", "thigh.R", "shin.L", "shin.R", "foot.L", "foot.R"):
        if n in J:
            W[:, J[n]] = 0.0
    # Soften upperarm share to 35%, transferring the rest to chest/clavicles so
    # arm swings clear the elbow wings without flapping the front/back crescent
    for side in ("L", "R"):
        ua = J[f"upperarm.{side}"]
        cl = J[f"clavicle.{side}"]
        excess = 0.65 * W[:, ua]
        W[:, ua] -= excess
        W[:, cl] += 0.5 * excess
        W[:, J["chest"]] += 0.5 * excess

    W[:, J["chest"]] += 1e-6
    W /= W.sum(1, keepdims=True)

    rim = g["rim_src"] >= 0
    W[rim] = W[g["rim_src"][rim]]

    hk = g.get("hook")
    if hk is not None:
        has_hk = hk >= 0
        W[has_hk] = W[hk[has_hk]]
    return W / np.maximum(W.sum(1, keepdims=True), 1e-12)
