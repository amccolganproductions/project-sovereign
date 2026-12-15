"""short_cloak -- the round cloak to the hip, pinned on the RIGHT shoulder
(wardrobe variety lane P3; catalogue slot outer, any sex; OPEN_FRONT).

A round cloak, cut like the mantle (mantle.py: one taut hull-drape chain per
azimuth over the neutral posed arms down and the tunics it goes over, a small
standing collar, carved folds deepening to the hem, every free edge one rolled
band) but SHORT -- to the hip -- and turned: its opening is not at the front
but down the figure's RIGHT side. A ring brooch pins it on the right shoulder,
where the two edges meet; below it they part, one falling in front of the
right arm and one behind, so the sword arm is free. The front, the back and
the whole LEFT side are covered, the left arm under the cloth.

The covered left arm: the cloak's weights are the trunk's (mantle.weights), but
the cloth lying over the left arm takes that arm's upper-arm and forearm
weights by how near the arm it hangs (`arm_weights`), so when the arm swings
in a walk or comes forward to a lap or to prayer, the cloth over it is lifted
with it instead of the elbow going through. The right side has no arm weight
at all (the opening stays where the arm is not).

A cloak (garments/motion.py CLOAKS): what little of it hangs below the hips
rides the cloak helper joint, as the mantle's does.
"""
import numpy as np

from . import base, cut, mantle, tailor, tune, wkit
from .base import TORSO, NECK, LEG_L, LEG_R, Z_CAPE, Z_SKIRT, Z_HEM, Z_EDGE

ID = "short_cloak"
SLOT = "outer"
LAYER = 3
OPAQUE = True
WHO = "all"
BIND = mantle.BIND
HOOK_WEIGHTS = True             # the brooch takes its anchor's final weights

OPEN_AT = -np.pi / 2           # the opening's centre: the figure's right side (+X is its left)
OPEN_COLLAR = 9.0              # half-angle of the opening at the collar (deg): the pin closes it
OPEN_LOW = 46.0                # ... below the shoulder: edges in front of and behind the right arm
T_PIN = 0.13                   # ... held together this far down (the pin), then
T_YOKE = 0.42                  # parting over the drop to this fraction
N_COLS = 57
N_ROWS = 8
EASE = 0.016
FLARE = 0.05                   # the hem stands this far past the widest point under it (m)
FOLDS = 9                      # carved folds round the cloak
FOLD = 0.03                    # their depth at the hem (post_fit, neutral height)
FLARE_FROM_ROW = 3
BAND = 0.022


def params_for(layer):
    return {}


# what the cut clears on the neutral (mantle.UNDER without the wide-sleeved
# ankle cote: over the covered left arm its falling sleeve stood the cloak
# 18 cm off a tight sleeve; a wide sleeve actually worn is cleared per soul by
# the fit's layer push and its arms-down check)
UNDER = [("kirtle", {"len": "floor", "sleeve": "tight"}), ("cote", {"len": "knee", "sleeve": "tight"})]


def under_layer(body, under):
    """mantle._under_layer for a given list of (gid, params): those garments
    on the neutral, posed arms down with their own skin weights."""
    import json
    import glb
    from . import build
    js, parts, skin = glb.load_parts(base.OUT / "body_neutral.glb")
    poses = json.loads((base.OUT / "poses.json").read_text())
    W = glb.pose_worlds(skin, {k: np.array(v) for k, v in poses["arms_down"].items()})
    out = []
    for gid, prm in under:
        z = build(gid, prm, body)
        part = {"positions": z["neutral_V"], "normals": base.vertex_normals(z["neutral_V"], z["faces"]),
                "joints": z["joints"].astype(np.int64), "weights": z["weights"]}
        V, _ = glb.skin_part(part, skin, W)
        out.append(V)
    return np.vstack(out)


def cloak_grid(body, y_hem, open_at, open_collar, open_low, t_yoke, n_cols, n_rows, ease, flare,
               folds, fold, seed, obst=None, collar=True, cape_rows=3, t_pin=0.0):
    """The mantle's cut (mantle.author), with its numbers as arguments: a grid
    of n_rows + 1 rows (0 = the neckline) x n_cols columns, each column the
    taut hull chain over `obst` (default: the neutral arms down and the
    tunics a cloak goes over) at its azimuth, the opening centred at azimuth
    `open_at` (0 = front, +pi/2 = the figure's left) with half-angle
    open_collar at the neck widening to open_low over the first t_yoke of the
    drop; a small standing collar; one carved band round every free edge.
    -> WMesh arrays with grid_rc (row, col) on the grid vertices."""
    neck = body.joint("neck")
    axis = np.array([0.0, neck[2]])
    under = under_layer(body, UNDER)
    if obst is None:
        Vpose = mantle._arms_down_neutral(body)
        head = body.region([("head",)])
        obst = np.vstack([Vpose[~head], under])
    y_nb = neck[1] + 0.012
    ring = np.vstack([body.V[(np.abs(body.V[:, 1] - y_nb) < 0.02) & body.region([NECK, TORSO])],
                      under[np.abs(under[:, 1] - y_nb) < 0.02]])
    table = np.radians(np.arange(0, 360, 2.0))
    chains = []
    for th in table:
        rn = tailor.column_points(ring, axis, th, np.radians(20))
        r_neck = (rn[:, 0].max() if len(rn) else 0.06) + 0.012
        pts = tailor.column_points(obst[obst[:, 1] < y_nb - 0.005], axis, th, np.radians(12))
        pts = pts[pts[:, 1] > y_hem - 0.05]
        r_max = pts[:, 0].max() if len(pts) else 0.25
        H = tailor._outer_chain(np.array([r_neck, y_nb]), np.array([r_max + flare, y_hem]), pts)
        for _ in range(3):                      # rounded over the shoulder (mantle.author)
            Q = [H[0]]
            for a, b in zip(H[:-1], H[1:]):
                Q += [0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b]
            Q.append(H[-1])
            H = np.array(Q)
        L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(H, axis=0), axis=1))]
        chains.append((L, H))

    def on_chain(th, t):
        L, H = chains[int(np.round((th % (2 * np.pi)) / np.radians(2.0))) % len(table)]
        s_ = t * L[-1]
        return np.interp(s_, L, H[:, 0]), np.interp(s_, L, H[:, 1])

    grid = np.zeros((n_rows + 1, n_cols, 3))
    for rr in range(n_rows + 1):
        t = rr / n_rows
        op = np.radians(open_collar + (open_low - open_collar) * base.smoothstep(t_pin, t_yoke, t))
        for c in range(n_cols):
            th = open_at + op + (2 * np.pi - 2 * op) * c / (n_cols - 1)
            r, y = on_chain(th, t)
            r = r + ease * min(t * 6, 1.0)
            r = r + fold * t ** 1.1 * cut.pleat_profile(np.array([th - open_at - np.pi]), folds, seed,
                                                        sharp=0.55)[0]
            grid[rr, c] = [axis[0] + r * np.sin(th), y, axis[1] + r * np.cos(th)]
    m = wkit.WMesh()
    rows = np.arange(n_rows + 1)
    zone_rows = np.where(rows <= cape_rows, Z_CAPE, np.where(rows == n_rows, Z_HEM, Z_SKIRT))
    ids = np.zeros((n_rows + 1, n_cols), np.int64)
    for rr in range(n_rows + 1):
        ids[rr] = m.add(grid[rr], int(zone_rows[rr]))
    allids = ids
    if collar:
        col = grid[0] + np.array([0.0, 0.02, 0.0])
        col[:, [0, 2]] = axis + (col[:, [0, 2]] - axis) * 0.93
        allids = np.vstack([m.add(col, Z_EDGE)[None], ids])
    m.faces(base.grid_faces(allids))
    rc = -np.ones((len(m.V), 2), np.int64)
    for rr in range(allids.shape[0]):
        rc[allids[rr], 0] = rr
        rc[allids[rr], 1] = np.arange(allids.shape[1])
    F = np.array(m.F)
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    mid = F[len(F) // 2]
    if fn[len(F) // 2] @ (V[mid].mean(0) - np.r_[0, V[mid].mean(0)[1], axis[1]]) < 0:
        m.F = [(a, c, b) for a, b, c in m.F]
    loop = base.boundary_loops(np.array(m.F))[0]
    e, n = tailor.edge_directions(m.V, np.array(m.F), loop)
    tailor.edge_band(m, loop, e, n, None, width=BAND, proud=0.005, roll=0.006, depth=0.014, smooth=0)
    out = m.arrays()
    out["grid_rc"] = np.vstack([rc, -np.ones((len(out["V"]) - len(rc), 2), np.int64)])
    return out, ids


def author(body, params):
    y_hem = body.y_hip - 0.05
    g, ids = cloak_grid(body, y_hem, OPEN_AT, OPEN_COLLAR, OPEN_LOW, T_YOKE, N_COLS, N_ROWS, EASE, FLARE,
                        FOLDS, 0.012, cut.seed_of(ID), cape_rows=2, t_pin=T_PIN)
    # the ring brooch on the right shoulder, over the front edge where the
    # two edges meet: a carved ring and its pin (trim: the band's colour)
    a = ids[1, 0]
    p = g["V"][a]
    up = np.array([0.0, 1.0, 0.0])
    nrm = p - np.array([0.0, p[1] - 0.06, body.joint("neck")[2]])
    nrm = nrm / np.linalg.norm(nrm)
    side = np.cross(up, nrm)
    side /= np.linalg.norm(side)
    up2 = np.cross(nrm, side)
    ph = 2 * np.pi * np.arange(14) / 14
    c = p + nrm * 0.008
    path = c + 0.017 * (np.cos(ph)[:, None] * side + np.sin(ph)[:, None] * up2)
    Vr, Fr, _ = wkit.tube(path, nrm, 0.0042, 0.0042, sides=5, closed=True)
    pin = np.array([c - side * 0.022 - up2 * 0.006, c + side * 0.022 + up2 * 0.006])
    Vp, Fp, _ = wkit.tube(pin, nrm, 0.0022, 0.0022, sides=4)
    for Vx, Fx in ((Vr, Fr), (Vp, Fp)):
        wkit.append_piece(g, Vx, Fx, Z_CAPE, trim=1.0, hook=a)
    return g


def arm_weights(W, g, neutral, side="L", reach=(0.075, 0.15), share=0.85):
    """The cloth over one arm moves with it: each vertex below the shoulder
    within `reach` of that arm's bones (upper arm, forearm, in the rest pose)
    hands up to `share` of its weight to the bone it is nearest, fading out
    with the distance and toward the shoulder (where cloak_rest lays the
    cloth on what it rests on)."""
    J = neutral.J
    V = g["V"]
    S, E, H = (neutral.joint(f"{b}.{side}") for b in ("upperarm", "forearm", "hand"))

    def seg(A, B):
        d = B - A
        t = np.clip(((V - A) @ d) / (d @ d), 0.0, 1.0)
        return np.linalg.norm(V - (A + t[:, None] * d), axis=1), t

    d1, t1 = seg(S, E)
    d2, t2 = seg(E, H)
    sgn = 1.0 if side == "L" else -1.0
    on = (np.sign(V[:, 0]) == sgn).astype(float)
    y_sh = S[1]
    k = share * base.smoothstep(reach[1], reach[0], np.minimum(d1, d2)) \
        * base.smoothstep(y_sh - 0.03, y_sh - 0.13, V[:, 1]) * on
    fore = np.where(d2 < d1, 1.0, base.smoothstep(0.7, 1.0, t1) * 0.5)
    Wa = np.zeros_like(W)
    Wa[:, J[f"upperarm.{side}"]] = 1.0 - fore
    Wa[:, J[f"forearm.{side}"]] = fore
    return (1.0 - k)[:, None] * W + k[:, None] * Wa


def weights(W_bound, g, neutral):
    W = mantle.weights(W_bound, g, neutral)
    W = arm_weights(W, g, neutral, "L")
    rim = g["rim_src"] >= 0
    W[rim] = W[g["rim_src"][rim]]
    return W / W.sum(1, keepdims=True)


def post_fit(P, b, body):
    """Per soul (mantle.post_fit's rule, this cloak's numbers): every column
    keeps flaring to the hem -- radius about the neck axis carried down as a
    running maximum from FLARE_FROM_ROW -- and the carved folds cut again
    (the clearance pushes smooth the authored ones away); rolled edges and
    the brooch follow."""
    return flare_columns(P, b, body, FLARE_FROM_ROW, FOLDS, FOLD, cut.seed_of(ID), OPEN_AT)


def flare_columns(P, b, body, from_row, folds, fold, seed, open_at):
    rc = b["grid_rc"]
    neck = body.joint("neck")
    axis = np.array([neck[0], neck[2]])
    out = P.copy()
    g = rc[:, 0] >= 0
    rows, cols = rc[g, 0].max() + 1, rc[g, 1].max() + 1
    idx = -np.ones((rows, cols), np.int64)
    idx[rc[g, 0], rc[g, 1]] = np.nonzero(g)[0]
    full = tune.v("full.cape", b, body)
    hr = body.height / b["meta"]["neutral_height"]
    for c in range(cols):
        col = idx[:, c]
        d = P[col][:, [0, 2]] - axis
        r = np.linalg.norm(d, axis=1)
        rm = r.copy()
        rm[from_row:] = np.maximum.accumulate(r[from_row:])
        if full != 1.0:
            tt = np.clip((np.arange(rows) - from_row) / max(rows - 1 - from_row, 1), 0, 1)
            rm = rm * (1 + (full - 1) * tt)
        th = np.arctan2(d[-1, 0], d[-1, 1])
        t = np.clip((np.arange(rows) - 1) / max(rows - 2, 1), 0, 1)
        f = cut.pleat_profile(np.array([th - open_at - np.pi]), folds, seed, sharp=0.55)[0]
        rm = rm + fold * t ** 1.1 * (f + 0.45) * hr
        s = rm / np.maximum(r, 1e-9)
        out[col, 0] = axis[0] + d[:, 0] * s
        out[col, 2] = axis[1] + d[:, 1] * s
    rim = b["rim_src"] >= 0
    src = b["rim_src"][rim]
    out[rim] = P[rim] + (out[src] - P[src])
    return wkit.apply_hooks(out, b, body)


def clear_under(P, b, body, lower, reach=0.06):
    """The cloak's upper part put back OUTSIDE the clothes under it. On the
    heaviest soul the kirtle came out through the short cloak in patches across
    the upper chest and back (where fit.cloak_rest lays it on what is under it,
    from the nearest point, which inside the kirtle was the kirtle's inner
    side). fit.resolve_layers against the lower clothes (body, over and outer
    slots, as cloak_rest takes them) WITHOUT their rolled edges, as
    cut.relayer hands them over, only within `reach` of them, above the hip."""
    from . import fit as gfit
    uV, uF, S, off = [], [], [], 0
    for p in lower:
        if not len(p["indices"]) or p["extras"].get("slot") not in tune.EASE_SLOTS:
            continue
        V, F = p["positions"], p["indices"]
        ok = gfit._boundary_distance(V, F) > cut.RIM_CLEAR
        Fk = F[ok[F].all(axis=1)]
        S.append(gfit.surface_samples(V, F))
        if len(Fk):
            uV.append(V)
            uF.append(Fk + off)
            off += len(V)
    if not uF:
        return P
    gap = tune.v("gap.layer", b, body)
    Q = gfit.resolve_layers(P, b["faces"], np.vstack(uV), np.vstack(uF), gap=gap, reach=reach)
    # ... and THEIR rolled edges too, by the cloth lifted over each sample that
    # comes through (fit.reverse_push): the kirtle's rolled neckline, round the
    # heaviest's upper chest and back, still came out through it in a row of holes
    S = np.vstack(S)
    S = S[S[:, 1] > body.y_hip]
    if len(S):
        Q = gfit.reverse_push(Q, b["faces"], S, gap, b["rim_src"], iters=4, max_out=0.03)
    up = base.smoothstep(body.y_hip - 0.05, body.y_hip + 0.05, P[:, 1])[:, None]
    out = P + up * (Q - P)
    rim = b["rim_src"] >= 0
    out[rim] = P[rim] + (out[b["rim_src"][rim]] - P[b["rim_src"][rim]])
    return out


def fit_over(P, b, body, lower):
    """After post_fit and fit.cloak_rest: clear of the clothes under it, the
    band's carve (none) and the brooch back on its hook."""
    return wkit.finish(clear_under(P, b, body, lower), b, body, lower, relayer=False)
