"""headkit -- shared cutting for HEAD items: hair, beards, veils, coifs, hoods.

Not a garment itself (not in REGISTRY); the head modules are built from it.
Everything is authored ONCE on the neutral body in its rest pose and bound by
the framework's ordinary "surface" binding to the faceless egg cap (and, for
what hangs past it, to the neck and the torso), so each soul's own skull,
neck and shoulders shape it. Nothing here changes the framework.

The head's own frame (Head): the egg cap's crown, front, back and width, the
chin found on the front midline, a centre C inside the egg, and a vertical
AXIS through the egg's centre. Heights are given in head units
h = (y - chin) / (crown - chin): 0 at the chin, 1 at the crown -- so a
hairline or a beard line reads the same on any head.

Two profiles make every piece, one per COLUMN (a vertical half-plane round the
axis, azimuth alpha: 0 = the face, +90 = the figure's left):

  hug    the skull itself, ray-cast from C, offset along its normal by a
         thickness -- follows the nape in (shorn and cropped hair, the coif);
  fall   the taut outer chain, in that half-plane, over the body (and anything
         worn under) offset by a thickness -- hair and cloth hanging from the
         head (a bob, long hair, a veil, a hood, a beard below the chin). It
         is the mantle's hull drape, turned round the head.

A GRID of columns x rows, sampled along each profile between two arc lengths
per column (a hairline, a hem), with an optional POLE at the crown and an
optional HOLE between two rows (a hood's face opening). Free edges are rolled
(tailor.lip) or curled under (curl()).
"""
from __future__ import annotations

import numpy as np

from . import base, tailor

# zones for head items (base numbers its own 0..7)
Z_SCALP, Z_FALL, Z_NAPE, Z_FACE, Z_CHEST, Z_SHOULDER, Z_TAIL, Z_BACK = range(8, 16)
HEAD_ZONE_NAMES = {Z_SCALP: "scalp", Z_FALL: "fall", Z_NAPE: "nape", Z_FACE: "face",
                   Z_CHEST: "chest", Z_SHOULDER: "shoulder", Z_TAIL: "tail", Z_BACK: "back"}

HEAD = ("head",)
NECK = base.NECK
TORSO = base.TORSO
ARMS = base.ARMS

_CACHE = {}

# ship head: where h = 0 sits, as a fraction of menton -> crown above the
# menton (0 = the menton itself); set against the egg's chin, see _init_ship
SHIP_CHIN_LIFT = 0.0


def cap_start():
    if "cap_start" not in _CACHE:
        _CACHE["cap_start"] = int(np.load(base.OUT / "bodies_cache.npz")["cap_start"])
    return _CACHE["cap_start"]


def ship_head():
    """(head vertex ids, landmark vertex ids) when the bodies are the SHIP mesh
    (ship/bake_ship.py: a real head with jaw, chin and nose, no egg cap);
    None for the September bake's egg-capped bodies."""
    if "ship" not in _CACHE:
        import json
        z = np.load(base.OUT / "bodies_cache.npz")
        _CACHE["ship"] = ((z["head_idx"].astype(np.int64), json.loads(str(z["head_landmarks"])))
                          if "head_idx" in z.files else None)
    return _CACHE["ship"]


def rad(deg):
    return np.radians(deg)


def knots(alpha, pairs):
    """A smooth, even function of |alpha| (degrees) through (deg, value) knots
    (monotone cubic, flat at the ends)."""
    from scipy.interpolate import PchipInterpolator
    a = np.abs(np.degrees(np.angle(np.exp(1j * np.asarray(alpha, float)))))
    xs, vs = zip(*pairs)
    return PchipInterpolator(xs, vs, extrapolate=False)(np.clip(a, xs[0], xs[-1]))


def smoothstep(e0, e1, x):
    return base.smoothstep(e0, e1, x)


# ---------------------------------------------------------------------------
# the head's frame
# ---------------------------------------------------------------------------
class Head:
    """Landmarks of one body's faceless head, measured off its egg cap."""

    def __init__(self, body):
        self.body = body
        if ship_head() is not None:
            self._init_ship(body)
            return
        cap = body.V[cap_start():]
        self.y_crown = float(cap[:, 1].max())
        self.z_front = float(cap[:, 2].max())
        self.z_back = float(cap[:, 2].min())
        self.half_w = float(np.abs(cap[:, 0]).max())
        self.zc = 0.5 * (self.z_front + self.z_back)
        self.axis = np.array([0.0, self.zc])
        # the chin: down the front midline from the face's most forward point,
        # where the egg has fallen back a quarter of its front half
        V = body.V
        yf = float(cap[np.argmax(cap[:, 2]), 1])
        mid = (np.abs(V[:, 0]) < 0.015) & (V[:, 2] > self.zc) & (V[:, 1] < yf) & (V[:, 1] > yf - 0.2)
        prof = V[mid][np.argsort(-V[mid][:, 1])]
        target = self.z_front - 0.25 * (self.z_front - self.zc)
        k = int(np.nonzero(prof[:, 2] < target)[0][0])
        a, b = prof[k - 1], prof[k]
        f = (a[2] - target) / (a[2] - b[2])
        self.y_chin = float(a[1] + f * (b[1] - a[1]))
        self.s = self.y_crown - self.y_chin
        self.C = np.array([0.0, self.y_chin + 0.5 * self.s, self.zc])
        # the body below the head
        self.y_shoulder = float(body.joint("upperarm.L")[1])
        self.y_neck = float(body.joint("neck")[1])
        self.y_chest = float(body.joint("chest")[1])
        self.y_hip = float(body.y_hip)
        # dense surface samples with normals (for the fall profiles)
        self.S, self.SN = dense_samples(body.V, body.N, body.F, k=4)

    def _init_ship(self, body):
        """The same frame on the ship mesh's real head, from landmark VERTICES
        (one topology on every body, so a landmark is a vertex id): the front
        is the brow (glabella), not the nose tip -- the egg's front was the
        face's plane, and every opening and edge below is in those units; the
        chin is the menton. The ears are excluded from the width."""
        idx, lm = ship_head()
        V = body.V
        cap = V[idx]
        self.y_crown = float(cap[:, 1].max())
        self.z_front = float(V[lm["brow"], 2])
        self.z_back = float(cap[:, 2].min())
        self.zc = 0.5 * (self.z_front + self.z_back)
        self.axis = np.array([0.0, self.zc])
        self.y_chin = float(V[lm["chin"], 1]) + SHIP_CHIN_LIFT * (self.y_crown - float(V[lm["chin"], 1]))
        self.s = self.y_crown - self.y_chin
        self.C = np.array([0.0, self.y_chin + 0.5 * self.s, self.zc])
        brow_y = float(V[lm["brow"], 1])
        band = np.abs(cap[:, 1] - brow_y) < 0.01
        self.half_w = float(np.abs(cap[band, 0]).max())
        self.y_shoulder = float(body.joint("upperarm.L")[1])
        self.y_neck = float(body.joint("neck")[1])
        self.y_chest = float(body.joint("chest")[1])
        self.y_hip = float(body.y_hip)
        self.S, self.SN = dense_samples(body.V, body.N, body.F, k=3)
        self.S_arm = arm_samples(body, k=3)

    def no_arms(self):
        """(S, SN) without the arms and hands: the rest pose holds the arms
        out (the A-pose), where hanging hair must never drape over them."""
        m = ~getattr(self, "S_arm", np.zeros(len(self.S), bool))
        return self.S[m], self.SN[m]

    def y(self, h):
        return self.y_chin + np.asarray(h, float) * self.s

    def h(self, y):
        return (np.asarray(y, float) - self.y_chin) / self.s

    def ray(self, alpha, psi):
        """Unit directions from C: azimuth alpha round the vertical (0 = the
        face, +pi/2 = the figure's left), polar angle psi from straight up."""
        alpha, psi = np.broadcast_arrays(np.asarray(alpha, float), np.asarray(psi, float))
        return np.stack([np.sin(psi) * np.sin(alpha), np.cos(psi), np.sin(psi) * np.cos(alpha)], -1)

    def raycast(self, dirs, origin=None):
        """First hit of each ray from C (or `origin`) on the body: (points, normals)."""
        from .fit import _ray_hits
        dirs = np.asarray(dirs, float).reshape(-1, 3)
        o = np.broadcast_to(self.C if origin is None else origin, dirs.shape).copy()
        t = _ray_hits(o, dirs, self.body.V, self.body.F, 1.5)
        t = np.where(np.isfinite(t), t, 0.0)
        P = o + dirs * t[:, None]
        f, bc, q, d = base.closest_points(P, self.body.V, self.body.F)
        n = (bc[:, :, None] * self.body.N[self.body.F[f]]).sum(1)
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        return P, n

    def to_ry(self, P, alpha):
        """3-D points -> (r, y) in the half-plane at azimuth alpha."""
        u = np.array([np.sin(alpha), 0.0, np.cos(alpha)])
        d = P - np.array([self.axis[0], 0.0, self.axis[1]])
        return np.c_[d @ u, P[:, 1]]

    def from_ry(self, ry, alpha):
        ry = np.atleast_2d(ry)
        return np.c_[self.axis[0] + ry[:, 0] * np.sin(alpha), ry[:, 1], self.axis[1] + ry[:, 0] * np.cos(alpha)]

    def wedge(self, P, alpha, half_deg=6.0):
        """(r, y) of the points P within +-half_deg of azimuth alpha."""
        return tailor.column_points(P, self.axis, alpha, np.radians(half_deg))


def arm_samples(body, k):
    """Mask over dense_samples(..., k) of the samples on arm or hand faces."""
    try:
        arm = body.region([base.ARMS, ("hand.L", "hand.R")])
    except Exception:
        arm = np.zeros(len(body.V), bool)
    fa = arm[body.F].any(axis=1)
    n = (k + 1) * (k + 2) // 2
    return np.repeat(fa, n)


def dense_samples(V, N, F, k=4):
    """Points on every triangle (a barycentric grid of order k) with
    interpolated normals: where one surface can poke through another, it does
    so between vertices."""
    bc = np.array([(i, j, k - i - j) for i in range(k + 1) for j in range(k + 1 - i)], float) / k
    P = np.einsum("sb,fbd->fsd", bc, V[F]).reshape(-1, 3)
    Nn = np.einsum("sb,fbd->fsd", bc, N[F]).reshape(-1, 3)
    Nn /= np.maximum(np.linalg.norm(Nn, axis=1, keepdims=True), 1e-12)
    return P, Nn


# ---------------------------------------------------------------------------
# profiles
# ---------------------------------------------------------------------------
def hug_path(head, alpha, psi, thick):
    """The skull along column alpha, polar angles psi (from up), lifted along
    its own normal by `thick` (scalar, array, or f(points, normals))."""
    P, n = head.raycast(head.ray(np.full(len(psi), alpha), psi))
    t = thick(P, n) if callable(thick) else np.broadcast_to(thick, (len(P),))
    return P + n * np.asarray(t)[:, None]


def fall_path(head, alpha, top, y_end, pts, flare=0.0, bottom_r=None):
    """Taut outer chain (r, y), top -> down to y_end, over the (r, y) points
    `pts` of this column. The bottom point sits under the widest point (hair
    and cloth fall straight from where they leave the body) plus `flare`."""
    pts = np.asarray(pts, float).reshape(-1, 2)
    sel = (pts[:, 1] <= top[1] + 1e-9) & (pts[:, 1] >= y_end)
    p = pts[sel]
    if bottom_r is None:
        bottom_r = max(p[:, 0].max() if len(p) else top[0], top[0]) + flare
    H = tailor._outer_chain(np.asarray(top, float), np.array([bottom_r, y_end]), p)
    return H


def arc(P):
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]


def at_arc(P, s):
    L = arc(P)
    s = np.clip(np.asarray(s, float), 0, L[-1])
    return np.stack([np.interp(s, L, P[:, k]) for k in range(P.shape[1])], -1)


def arc_at_y(P, y):
    """Arc length at which the (downward) path P first reaches height y."""
    L = arc(P)
    ys = P[:, 1]
    for i in range(1, len(P)):
        if ys[i] <= y:
            f = (ys[i - 1] - y) / max(ys[i - 1] - ys[i], 1e-12)
            return L[i - 1] + f * (L[i] - L[i - 1])
    return L[-1]


# ---------------------------------------------------------------------------
# grids
# ---------------------------------------------------------------------------
def sample_grid(paths, a, b, n_rows, bias=1.0):
    """Rows along each column's path between arc lengths a[j] and b[j]
    (row 0 at a, row n_rows at b). bias > 1 packs rows toward the top."""
    R = n_rows + 1
    G = np.zeros((R, len(paths), 3))
    u = np.linspace(0, 1, R) ** bias
    for j, P in enumerate(paths):
        G[:, j] = at_arc(P, a[j] + (b[j] - a[j]) * u)
    return G


def grid_mesh(m, G, zones, pole=False, cyclic=True, outward=None, hole=None):
    """Add grid G (rows, cols, 3) to Mesh m. zones: (rows, cols) ints.
    pole: row 0 collapses to one vertex (the crown). hole: (k1, k2, cols_mask)
    -- the faces between rows k1 and k2 in the masked columns are cut out, and
    in every OTHER column rows k1..k2 are one vertex (the sheet runs on
    unbroken there). outward(P, n) -> bool per face centroid/normal says which
    way is out; the grid is flipped once if most faces point in.
    Returns the (rows, cols) vertex id grid."""
    R, Cn = G.shape[:2]
    ids = np.zeros((R, Cn), np.int64)
    for r in range(R):
        if pole and r == 0:
            ids[0, :] = m.add(G[0].mean(0, keepdims=True), int(zones[0, 0]))[0]
            continue
        ids[r] = m.add(G[r], 0)
        m.zone[ids[r]] = zones[r]
    if hole is not None:
        k1, k2, inside = hole
        for j in np.nonzero(~inside)[0]:
            for r in range(k1 + 1, k2 + 1):
                ids[r, j] = ids[k1, j]
    idx = np.c_[ids, ids[:, :1]] if cyclic else ids
    F = []
    Rr, Cc = idx.shape
    for r in range(Rr - 1):
        for c in range(Cc - 1):
            if hole is not None:
                k1, k2, inside = hole
                cj, cj2 = c % Cn, (c + 1) % Cn
                if k1 <= r < k2 and (inside[cj] or inside[cj2]):
                    continue
            a_, b_, c2, d_ = idx[r, c], idx[r, c + 1], idx[r + 1, c], idx[r + 1, c + 1]
            for f in ((a_, c2, b_), (b_, c2, d_)):
                if len(set(f)) == 3:
                    F.append(f)
    F = np.array(F, np.int64)
    if outward is not None and len(F):
        V = m.V
        fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        cen = V[F].mean(1)
        ok = outward(cen, fn)
        if ok.mean() < 0.5:
            F = F[:, [0, 2, 1]]
    m.faces(F)
    return ids


def out_from(point):
    """outward() test: faces point away from `point`."""
    point = np.asarray(point, float)
    return lambda cen, fn: ((cen - point) * fn).sum(1) > 0


def out_from_axis(head):
    ax = np.array([head.axis[0], 0.0, head.axis[1]])

    def f(cen, fn):
        d = cen - ax
        d[:, 1] = 0.0
        return (d * fn).sum(1) > 0
    return f


def curl(m, loop, radius, depth, zone=None, segs=3, F=None, inset=None):
    """Roll a free edge UNDER: round (radius, per vertex or scalar) past the
    edge and inward, then back up inside by `depth` -- a bob's rolled ends, a
    hood's turned-back face edge. Returns the innermost ring.
    inset (per vertex or scalar, m): how far in from the outer surface the
    inner ring lies (default 2 x radius). A skull-hugging mass passes its own
    lift off the skin, so the edge meets the head and no gap shows under it
    (user 11-15: "some of the hair floats above the head")."""
    F = np.array(m.F) if F is None else F
    e, n = tailor.edge_directions(m.V, F, loop)
    P = m.V[loop]
    zl = m.zone[loop].copy()
    rr = np.broadcast_to(np.asarray(radius, float), (len(loop),))[:, None]
    dd = np.broadcast_to(np.asarray(depth, float), (len(loop),))[:, None]
    prev = loop
    for k in range(1, segs + 1):
        t = np.pi * k / segs
        Q = P + e * rr * np.sin(t) - n * rr * (1 - np.cos(t))
        ids = m.add(Q, 0, src=loop)
        m.zone[ids] = zl if zone is None else zone
        m.faces(base.strip(prev, ids))
        prev = ids
    ii = (rr * 2.0 if inset is None else
          np.broadcast_to(np.asarray(inset, float), (len(loop),))[:, None])
    Q = P - e * dd - n * ii
    ids = m.add(Q, 0, src=loop)
    m.zone[ids] = zl if zone is None else zone
    m.faces(base.strip(prev, ids))
    return ids


def roll_all(m, roll=0.004, depth=0.008, zone=None, which=None):
    """tailor.lip on every boundary loop of the mesh (or the loops `which`
    selects: f(loop_vertex_positions) -> bool)."""
    F = np.array(m.F)
    loops = base.boundary_loops(F)
    for loop in loops:
        if which is not None and not which(m.V[loop]):
            continue
        e, n = tailor.edge_directions(m.V, F, loop)
        tailor.lip(m, loop, e, n, zone, roll=roll, depth=depth)
    return loops


# ---------------------------------------------------------------------------
# skin weights
# ---------------------------------------------------------------------------
def smooth_weights(W, F, iters=8, keep=0.5, zero=()):
    """Neighbour-average the bound weights over the item's own mesh (so a
    sheet bound partly to the head and partly to the neck or back bends
    smoothly instead of tearing), drop the joints in `zero`, renormalise."""
    E = base.mesh_edges(F)
    deg = np.bincount(E.ravel(), minlength=len(W)).astype(float)
    deg[deg == 0] = 1
    W = W.copy()
    for _ in range(iters):
        acc = np.zeros_like(W)
        np.add.at(acc, E[:, 0], W[E[:, 1]])
        np.add.at(acc, E[:, 1], W[E[:, 0]])
        W = keep * W + (1 - keep) * acc / deg[:, None]
    for j in zero:
        W[:, j] = 0.0
    s = W.sum(1, keepdims=True)
    return W / np.maximum(s, 1e-12)


ARM_JOINTS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R", "hand.L", "hand.R")


def head_weights(W_bound, g, neutral, iters=8, no_arms=True):
    zero = [neutral.J[n] for n in ARM_JOINTS] if no_arms else []
    W = smooth_weights(W_bound, g["F"], iters=iters, zero=zero)
    bad = W.sum(1) < 1e-9
    W[bad, neutral.J["head"]] = 1.0
    return W / W.sum(1, keepdims=True)


# ---------------------------------------------------------------------------
# under-layers an item must clear when it is AUTHORED (the fit then pushes it
# outside each soul's own garments)
# ---------------------------------------------------------------------------
def neutral_item_positions(gid, params, neutral):
    """Neutral rest positions of another garment (built/cached binding)."""
    from . import build
    z = build(gid, params, neutral)
    return z["neutral_V"], z["faces"]
