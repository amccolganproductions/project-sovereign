"""mantle -- the half-circle cloak (catalogue: slot outer, all).

Hangs from a small standing collar round the base of the neck, crosses the
shoulders, and falls in a full cone to mid-calf (or the ankle, `len: ankle`),
open at the front. Worn THROWN BACK: the front edges start at the collarbones
and pass back over the shoulders to fall BEHIND the arms, so the arms are free
in every pose. (The first version wrapped the arms, as a closed half-circle
does when the arms hang; it looked right standing, but a seated figure's hands
came straight out through its sides -- the cloak's weights must stay on the
torso or it swings with the arm, and no single bind pose serves both. A wrap
that the arms can part needs two cloak-panel joints; left for later.)

Every free edge -- collar, front edges, hem -- is one continuous rolled edge;
soft folds deepen toward the hem. Each column's profile is the taut outer
hull, in that column's half-plane, of the neutral posed ARMS DOWN together
with the body-slot garments it goes over (kirtle, loose cote, wide sleeves),
corner-cut over the shoulder, flared well past the arms at the hem.
"""
import json

import numpy as np

from . import base, cut, tailor, tune
from .base import TORSO, NECK, LEG_L, LEG_R, Z_CAPE, Z_SKIRT, Z_HEM, Z_EDGE

ID = "mantle"
SLOT = "outer"
LAYER = 3
OPAQUE = True
WHO = "all"

BIND = {
    Z_CAPE: ("surface", (TORSO, NECK)),
    Z_EDGE: ("surface", (TORSO, NECK)),
    Z_SKIRT: ("hang2", (LEG_L, LEG_R, TORSO)),
    Z_HEM: ("hang2", (LEG_L, LEG_R, TORSO)),
}

OPEN_COLLAR = 32       # half-angle of the front opening at the collar (deg)
OPEN_LOW = 112         # ... and below the shoulders: the edges fall behind the arms
T_YOKE = 0.28          # fraction of the drop over which the edge swings back
N_COLS = 61            # odd: a column straight down the middle of the back (enough to carve the folds)
N_ROWS = 13
EASE = 0.02


def _arms_down_neutral(body):
    import glb
    js, parts, skin = glb.load_parts(base.OUT / "body_neutral.glb")
    poses = json.loads((base.OUT / "poses.json").read_text())
    W = glb.pose_worlds(skin, {k: np.array(v) for k, v in poses["arms_down"].items()})
    V, _ = glb.skin_part(parts[0], skin, W)
    return V


UNDER = [("kirtle", {"len": "floor", "sleeve": "tight"}),
         ("cote", {"len": "knee", "sleeve": "tight"}),
         ("cote", {"len": "ankle", "sleeve": "wide"})]


def _under_layer(body):
    """The body-slot garments a cloak goes over, on the neutral, posed ARMS
    DOWN with their own skin weights: the cloak must clear the loosest tunic's
    shoulders, the widest sleeves and the fullest skirt."""
    import glb
    from . import build
    js, parts, skin = glb.load_parts(base.OUT / "body_neutral.glb")
    poses = json.loads((base.OUT / "poses.json").read_text())
    W = glb.pose_worlds(skin, {k: np.array(v) for k, v in poses["arms_down"].items()})
    out = []
    for gid, prm in UNDER:
        z = build(gid, prm, body)
        part = {"positions": z["neutral_V"], "normals": base.vertex_normals(z["neutral_V"], z["faces"]),
                "joints": z["joints"].astype(np.int64), "weights": z["weights"]}
        V, _ = glb.skin_part(part, skin, W)
        out.append(V)
    return np.vstack(out)


def author(body, params):
    length = params.get("len", "calf")
    y_hem = (body.y_ankle + 0.5 * (body.y_knee - body.y_ankle) if length == "calf"
             else body.y_ankle + 0.07)
    neck = body.joint("neck")
    axis = np.array([0.0, neck[2]])
    Vpose = _arms_down_neutral(body)
    head = body.region([("head",)])
    under = _under_layer(body)
    obst = np.vstack([Vpose[~head], under])
    y_nb = neck[1] + 0.012
    # neck radius round the axis, per column, just above the collar line --
    # the body's neck or an under-garment's neckline, whichever is wider
    ring = np.vstack([body.V[(np.abs(body.V[:, 1] - y_nb) < 0.02) & body.region([NECK, TORSO])],
                      under[np.abs(under[:, 1] - y_nb) < 0.02]])
    # one hull-drape chain per azimuth, on a fine table
    table = np.radians(np.arange(0, 360, 2.0))
    chains = []
    for th in table:
        rn = tailor.column_points(ring, axis, th, np.radians(20))
        r_neck = (rn[:, 0].max() if len(rn) else 0.06) + 0.012
        pts = tailor.column_points(obst[obst[:, 1] < y_nb - 0.005], axis, th, np.radians(12))
        pts = pts[pts[:, 1] > y_hem - 0.05]
        r_max = pts[:, 0].max() if len(pts) else 0.25
        # a half-circle is FULL at the hem: the cone widens well past the arms
        bottom = np.array([r_max + 0.12, y_hem])
        H = tailor._outer_chain(np.array([r_neck, y_nb]), bottom, pts)
        # round the shoulder: the taut hull turns a hard corner over the
        # shoulder tip and reads as a box; corner cutting drapes it over (the
        # fit's push-out keeps the clearance the rounding gives back)
        for _ in range(3):
            Q = [H[0]]
            for a, b in zip(H[:-1], H[1:]):
                Q += [0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b]
            Q.append(H[-1])
            H = np.array(Q)
        L = np.r_[0, np.cumsum(np.linalg.norm(np.diff(H, axis=0), axis=1))]
        chains.append((L, H))

    def on_chain(th, t):
        k = int(np.round((th % (2 * np.pi)) / np.radians(2.0))) % len(table)
        L, H = chains[k]
        s_ = t * L[-1]
        return np.interp(s_, L, H[:, 0]), np.interp(s_, L, H[:, 1])

    grid = np.zeros((N_ROWS + 1, N_COLS, 3))
    for rr in range(N_ROWS + 1):
        t = rr / N_ROWS
        op = np.radians(OPEN_COLLAR + (OPEN_LOW - OPEN_COLLAR) * base.smoothstep(0, T_YOKE, t))
        for c in range(N_COLS):
            th = op + (2 * np.pi - 2 * op) * c / (N_COLS - 1)
            r, y = on_chain(th, t)
            r = r + EASE * min(t * 6, 1.0)
            # carved folds (cut.pleat_profile), deepening toward the hem
            r = r + 0.08 * t ** 1.1 * cut.pleat_profile(np.array([th - np.pi]), 11,
                                                          cut.seed_of(ID, length), sharp=0.55)[0]
            grid[rr, c] = [axis[0] + r * np.sin(th), y, axis[1] + r * np.cos(th)]
    m = tailor.Mesh()
    zone_rows = np.where(np.arange(N_ROWS + 1) <= 3, Z_CAPE,
                         np.where(np.arange(N_ROWS + 1) == N_ROWS, Z_HEM, Z_SKIRT))
    ids = np.zeros((N_ROWS + 1, N_COLS), np.int64)
    for rr in range(N_ROWS + 1):
        ids[rr] = m.add(grid[rr], int(zone_rows[rr]))
    # a small standing collar above the neckline
    collar = grid[0] + np.array([0.0, 0.02, 0.0])
    dxz = collar[:, [0, 2]] - axis
    collar[:, [0, 2]] = axis + dxz * 0.93
    cid = m.add(collar, Z_EDGE)
    allids = np.vstack([cid[None], ids])
    m.faces(base.grid_faces(allids))
    grid_rc = -np.ones((len(m.V), 2), np.int64)
    for rr in range(allids.shape[0]):
        grid_rc[allids[rr], 0] = rr
        grid_rc[allids[rr], 1] = np.arange(allids.shape[1])
    F = np.array(m.F)
    # orient outward: the middle of the back must face -Z
    V = m.V
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    mid = F[len(F) // 2]
    if fn[len(F) // 2] @ (V[mid].mean(0) - np.r_[0, V[mid].mean(0)[1], axis[1]]) < 0:
        m.F = [(a, c, b) for a, b, c in m.F]
    # one carved band all the way round: collar, front edges, hem (the trim
    # colour: fur, ermine, an embroidered border, or a darker self band)
    loop = base.boundary_loops(np.array(m.F))[0]
    e, n = tailor.edge_directions(m.V, np.array(m.F), loop)
    # (no smoothing along the loop: it turns four sharp corners, collar to
    # front edges to hem, and an averaged direction pinched the band there)
    tailor.edge_band(m, loop, e, n, None, width=0.03, proud=0.006, roll=0.006, depth=0.016, smooth=0)
    out = m.arrays()
    out["grid_rc"] = np.vstack([grid_rc, -np.ones((len(m.V) - len(grid_rc), 2), np.int64)])
    return out


FLARE_FROM_ROW = 4     # grid row (0 = collar) below which a column never narrows
FOLD = 0.06            # depth of the carved folds post_fit cuts (m, neutral height)


def post_fit(P, b, body):
    """Per soul, after the layers are resolved: every column of the cloak
    keeps flaring down to the hem. The arms-down push that clears a broader
    body's hanging arms is local, and on its own it left the cloak widest at
    the elbows and tucked in at the hem -- a sack, not a cloak. Radius about
    the neck axis is carried down each column as a running maximum (so the
    cloth falls from the widest point, as cloth does); rolled edges follow."""
    rc = b["grid_rc"]
    neck = body.joint("neck")
    axis = np.array([neck[0], neck[2]])
    out = P.copy()
    rows = rc[:, 0].max() + 1
    cols = rc[:, 1].max() + 1
    idx = -np.ones((rows, cols), np.int64)
    g = rc[:, 0] >= 0
    idx[rc[g, 0], rc[g, 1]] = np.nonzero(g)[0]
    seed = cut.seed_of(ID, b["meta"]["params"].get("len", "calf"))
    for c in range(cols):
        col = idx[:, c]
        d = P[col][:, [0, 2]] - axis
        r = np.linalg.norm(d, axis=1)
        rm = r.copy()
        rm[FLARE_FROM_ROW:] = np.maximum.accumulate(r[FLARE_FROM_ROW:])
        # the cloak's fullness (tune 'full.cape'): the flare below the
        # shoulders spread or drawn in, growing to the hem (1 = as cut)
        full = tune.v("full.cape", b, body)
        if full != 1.0:
            tt = np.clip((np.arange(rows) - FLARE_FROM_ROW) / max(rows - 1 - FLARE_FROM_ROW, 1), 0, 1)
            rm = rm * (1 + (full - 1) * tt)
        # the carved folds, cut again here: the arms-down clearance push and
        # this running maximum smooth away the authored ones (the cloak came
        # out a plain cone). Outward ridges between V grooves, deepening to
        # the hem, the same profile and seed as authored.
        th = np.arctan2(d[-1, 0], d[-1, 1])
        t = np.clip((np.arange(rows) - 1) / max(rows - 2, 1), 0, 1)
        fold = cut.pleat_profile(np.array([th - np.pi]), 11, seed, sharp=0.55)[0]
        rm = rm + FOLD * t ** 1.1 * (fold + 0.45) * (body.height / b["meta"]["neutral_height"])
        scale = rm / np.maximum(r, 1e-9)
        out[col, 0] = axis[0] + d[:, 0] * scale
        out[col, 2] = axis[1] + d[:, 1] * scale
    rim = b["rim_src"] >= 0
    src = b["rim_src"][rim]
    out[rim] = P[rim] + (out[src] - P[src])
    return out


def weights(W_bound, g, neutral):
    """The cloak hangs from the shoulders: its body follows the upper torso,
    and below the crotch it takes the shared skirt weights (more seat than a
    skirt: a sitter sits on the back of his cloak)."""
    V = g["V"]
    W = W_bound.copy()
    J = neutral.J
    hang = np.isin(g["zone"], (Z_SKIRT, Z_HEM))
    # from the shoulders down to the hips, lean toward chest/spine
    torso = np.zeros_like(W)
    torso[:, J["chest"]] = 0.5
    torso[:, J["spine_mid"]] = 0.3
    torso[:, J["spine_lower"]] = 0.2
    a = base.smoothstep(neutral.joint("chest")[1] + 0.1, neutral.y_hip, V[:, 1])[:, None]
    W = np.where(hang[:, None], (1 - 0.6 * a) * W + 0.6 * a * torso, W)
    W2 = base.blend_skirt(W, V, neutral, hips_back=0.35, hips_front=0.12)
    W = np.where(hang[:, None], W2, W)
    # no arm weight anywhere: the relaxed body weights put a little upper-arm
    # on the torso's shoulder vertices, and a cloak that followed it swung into
    # the arm when the arm came down
    for n in ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R"):
        W[:, J[n]] = 0.0
    W[:, J["chest"]] += 1e-6
    return W / W.sum(1, keepdims=True)
