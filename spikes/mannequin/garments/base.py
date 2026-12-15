"""The garment framework: author once on the neutral body, bind, fit anywhere.

The method is MakeHuman's proxy binding (makehuman/shared/proxy.py getCoords,
MPFB2 mhclo.py): every garment vertex is tied to THREE body vertices by
barycentric weights plus an offset. Here the offset is expressed in a local
surface frame at the bound point -- the smoothed body normal N, a tangent T
(world up projected onto the tangent plane) and B = N x T -- and scaled by the
body's height ratio to the neutral ("normal-scaled"), so a child's skirt flares
less and a giant's more. Applying a binding to a body is therefore a sparse map
of that body's vertices (3 per garment vertex): the barycentric part is linear,
the frame part needs only the body's own vertex normals.

Two binding modes, chosen per authoring zone by the garment module:

  "surface"  the 3 vertices of the closest body TRIANGLE + barycentric weights,
             offset in the (T, B, N) frame there, scaled by height ratio. For
             cloth that lies on the body: bodices, sleeves, the cape's yoke.
  "hang"     MakeHuman's own mhclo scheme: the nearest body VERTEX in each of
             three regions (e.g. left leg, right leg, pelvis), inverse-square
             distance weights, and a WORLD-axis offset scaled by the body's
             height ratio (MakeHuman scales per axis by body proportions; here
             the anchors already carry the girth, so doing it again doubled
             it). For cloth that hangs clear of the body:
             skirts and hems. Binding a skirt vertex to ONE leg's surface put a
             fold down the front of the skirt wherever neighbouring vertices
             chose different legs; three regions share it between both legs.

A binding is plain data (out/garments/<key>.npz):
    tri     (G,3) int    body vertex indices
    bary    (G,3) float  barycentric / inverse-square weights (sum 1)
    offset  (G,3) float  surface: (T, B, N); hang: (x, y, z) -- metres, neutral
    mode    (G,)  int    0 surface, 1 hang (hips region), 2 hang (shoulders region)
    faces   (M,3) int    garment triangles
    joints  (G,4) uint8  skin joints   } computed ONCE on the neutral: the body's
    weights (G,4) float  skin weights  } weights are template data, identical
                                         on every body, so these are too
    zone    (G,)  int    authoring zone (bodice/sleeve/skirt/hem/...)
    layer, slot, id, params (json)

Fitting a soul (fit()) = apply the binding to that soul's rest vertices, then
push each layer a few mm outside the layers under it (the one per-soul
geometric step), then drop the body faces a garment fully covers (hide mask).

The body is the M1 faceless mesh (bodies_cache.npz): same topology for every
soul, so body vertex indices mean the same place on every body.
"""
from __future__ import annotations

import json
import os
import pathlib

import numpy as np
import torch

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
# the same switch as common.OUT (MANNEQUIN_OUT: the ship-mesh bake's folder)
OUT = pathlib.Path(os.environ["MANNEQUIN_OUT"]) if os.environ.get("MANNEQUIN_OUT") else ROOT / "out"
GOUT = OUT / "garments"
GOUT.mkdir(parents=True, exist_ok=True)
DEV = "cuda" if torch.cuda.is_available() else "cpu"

UP = np.array([0.0, 1.0, 0.0])

# zones -- which part of a garment a vertex belongs to; drives binding
# targets and weights
Z_BODICE, Z_SLEEVE, Z_SKIRT, Z_HEM, Z_NECK, Z_CUFF, Z_CAPE, Z_EDGE = range(8)
ZONE_NAMES = ["bodice", "sleeve", "skirt", "hem", "neck", "cuff", "cape", "edge"]

TORSO = ("hips", "spine_lower", "spine_mid", "chest", "clavicle.L", "clavicle.R")
ARMS = ("upperarm.L", "upperarm.R", "forearm.L", "forearm.R")
LEGS = ("thigh.L", "thigh.R", "shin.L", "shin.R")
NECK = ("neck",)
LEG_L = ("thigh.L", "shin.L")
LEG_R = ("thigh.R", "shin.R")
PELVIS = ("hips", "spine_lower")


# ---------------------------------------------------------------------------
# the bodies
# ---------------------------------------------------------------------------
class Body:
    """One soul's M1 body in the rest pose (glTF frame)."""

    def __init__(self, cache, i):
        self.cid = str(cache["cids"][i])
        self.V = cache["V"][i].astype(np.float64)
        self.F = cache["faces"].astype(np.int64)
        self.dense = cache["dense"].astype(np.float64)       # (V, J) template weights
        self.worlds = cache["worlds"][i].astype(np.float64)   # (J, 4, 4) rest joint frames
        self.names = [str(n) for n in cache["joint_names"]]
        self.parents = [int(p) for p in cache["glb_parent"]]
        self.J = {n: k for k, n in enumerate(self.names)}
        self.y_hip = float(cache["y_hip"][i])
        self.y_knee = float(cache["y_knee"][i])
        self.y_ankle = float(cache["y_ankle"][i])
        self.height = float(self.V[:, 1].max())
        self.dominant = np.argmax(self.dense, axis=1)
        self.N = smooth_vertex_normals(self.V, self.F, iters=4)
        self.edges = mesh_edges(self.F)
        # "ship": the ship mesh (ship/bake_ship.py: real head, separate toes);
        # "lod": the September egg-capped LOD body
        self.mesh = str(cache["mesh"]) if "mesh" in cache.files else "lod"
        # smoothing passes on a garment cut from this body's surface reach
        # ~ edge length x sqrt(passes); the counts were tuned on the LOD (median
        # torso edge 51.7 mm), so a finer mesh needs (51.7 / its edge)^2 times
        # as many to bridge the same navel, nipples and under-bust crease
        self.smooth_scale = 1.0
        if self.mesh != "lod":
            m = np.isin(self.dominant, [self.J[n] for n in TORSO])
            E = self.edges[m[self.edges].all(1)]
            e = float(np.median(np.linalg.norm(self.V[E[:, 0]] - self.V[E[:, 1]], axis=1)))
            self.smooth_scale = max(1.0, (0.0517 / e) ** 2)

    def iters(self, n):
        """A smoothing pass count tuned on the LOD, for this body's density."""
        return int(round(n * self.smooth_scale))

    def joint(self, name):
        return self.worlds[self.J[name]][:3, 3]

    def weight(self, *names):
        return sum(self.dense[:, self.J[n]] for n in names)

    def region(self, groups):
        """Vertex mask: dominant joint in any of the named groups."""
        ids = [self.J[n] for g in groups for n in (g if isinstance(g, (tuple, list)) else (g,))]
        return np.isin(self.dominant, ids)

    def scale_axes(self, ref):
        """Per-axis size of the hips (ref 1) or the shoulders (ref 2)."""
        if ref == 1:
            band = (self.V[:, 1] > self.crotch_y) & (self.V[:, 1] < self.y_hip + 0.06)
            m = band & self.region([TORSO, LEGS])
            return np.array([np.abs(self.V[m, 0]).max(), self.y_hip,
                             np.ptp(self.V[m, 2])])
        sh = self.joint("upperarm.L")
        m = (np.abs(self.V[:, 1] - sh[1]) < 0.05) & self.region([TORSO])
        return np.array([abs(sh[0]), sh[1], np.ptp(self.V[m, 2])])

    @property
    def crotch_y(self):
        # lowest body point on the midline between the thighs, above the knees
        m = (np.abs(self.V[:, 0]) < 0.02) & (self.V[:, 1] > self.y_knee) & (self.V[:, 1] < self.y_hip)
        return float(self.V[m, 1].min()) if m.any() else self.y_hip - 0.08


def load_bodies():
    cache = np.load(OUT / "bodies_cache.npz")
    bodies = {str(c): Body(cache, i) for i, c in enumerate(cache["cids"])}
    # each body's build (BMI), for the fit's build-scoped numbers (tune.py):
    # set HERE so every entry point that dresses -- dress.py, dress_clothes.py,
    # the wardrobe, the tailor's sheets -- resolves a saved tweak alike
    souls = OUT / "souls.json"
    if souls.exists():
        for s in json.loads(souls.read_text(encoding="utf-8")):
            bmi = (s.get("fit") or {}).get("bmi")
            if s.get("cid") in bodies and bmi:
                bodies[s["cid"]].bmi = float(bmi)
    return bodies


def load_lod_neutral():
    """The ship bake's neutral on Anny's toe-less LOD (out/ship_bake/
    lod_neutral.npz, same frame and joints): footwear is cut from its feet."""
    return Body(np.load(OUT / "lod_neutral.npz"), 0)


# ---------------------------------------------------------------------------
# mesh helpers
# ---------------------------------------------------------------------------
def mesh_edges(F):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    return np.unique(np.sort(e, axis=1), axis=0)


def vertex_normals(V, F):
    n = np.zeros_like(V)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def smooth_vertex_normals(V, F, iters=4):
    N = vertex_normals(V, F)
    E = mesh_edges(F)
    deg = np.bincount(E.ravel(), minlength=len(V)).astype(float)
    deg[deg == 0] = 1
    for _ in range(iters):
        acc = np.zeros_like(N)
        np.add.at(acc, E[:, 0], N[E[:, 1]])
        np.add.at(acc, E[:, 1], N[E[:, 0]])
        N = 0.5 * N + 0.5 * acc / deg[:, None]
        N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    return N


def laplacian_smooth(V, F, sel, iters=5, lam=0.5, mu=-0.53):
    """Taubin smoothing of the selected vertices (the rest are pinned)."""
    E = mesh_edges(F)
    deg = np.bincount(E.ravel(), minlength=len(V)).astype(float)
    deg[deg == 0] = 1
    w = np.asarray(sel, float)[:, None]
    X = V.copy()
    for _ in range(iters):
        for k in (lam, mu):
            acc = np.zeros_like(X)
            np.add.at(acc, E[:, 0], X[E[:, 1]])
            np.add.at(acc, E[:, 1], X[E[:, 0]])
            X = X + k * (acc / deg[:, None] - X) * w
    return X


def boundary_loops(F):
    """All boundary loops of a triangle mesh, each ordered the way the faces
    traverse it (so a strip built with the reverse direction is consistent).

    The walk follows boundary EDGES, each used once, so it always ends. A
    vertex where two loops touch (a "bowtie": two faces meeting only at a
    corner, as dropping the faces under a coif can leave) has two boundary
    edges leaving it; a walk that kept one successor per vertex lost the
    other and, started on the loop it lost, never came back to its start --
    the list grew ~5 GB every 30 s until the PC ran out of memory (12-09,
    Dunstan's rolled bob under a linen coif). Such a pinch is split into
    simple loops, one per lobe (the cuts give such faces back first:
    hairmass.keep_no_bowties). Where every vertex has one boundary edge out
    (every manifold edge) the loops and their order are as before. A walk
    that runs dry before it closes (an open chain at a non-manifold edge) or
    a loop of fewer than 3 vertices raises ValueError, as the old walk's
    KeyError did: sewn as a closed strip it would be a phantom piece."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    es = np.sort(e, axis=1)
    _, inv, cnt = np.unique(es, axis=0, return_inverse=True, return_counts=True)
    b = e[cnt[inv] == 1]
    out = {}                               # vertex -> its boundary edges' far ends, unused
    for a, c in b:
        out.setdefault(int(a), []).append(int(c))
    loops = []

    def emit(lp):
        if len(lp) < 3:
            raise ValueError(f"boundary_loops: a {len(lp)}-vertex boundary loop at vertex {lp[0]} "
                             f"(a degenerate face pair): not a loop")
        loops.append(np.array(lp))

    for a in list(out):
        while out[a]:
            loop, at = [a], {a: 0}
            cur = a
            while True:
                if not out.get(cur):       # ran dry: an open chain (a non-manifold edge), not a loop
                    raise ValueError(f"boundary_loops: the boundary walk from vertex {a} stops at vertex "
                                     f"{cur} after {len(loop)} vertices without closing (a non-manifold "
                                     f"edge): no loop to sew")
                n = out[cur].pop()
                if n == a:
                    break
                if n in at:                # back at a pinch inside this walk: that lobe is a loop
                    i = at[n]
                    emit(loop[i:])
                    for v in loop[i + 1:]:
                        del at[v]
                    del loop[i + 1:]
                else:
                    at[n] = len(loop)
                    loop.append(n)
                cur = n
            emit(loop)
    return loops


def lowpass_loop(P, keep=4):
    Fq = np.fft.rfft(P, axis=0)
    Fq[keep + 1:] = 0
    return np.fft.irfft(Fq, n=len(P), axis=0)


def strip(lo, hi, closed=True):
    """Faces joining two index rings; `lo` runs in the direction its existing
    faces traverse it, so the strip turns the other way along it."""
    m, n = len(lo), len(hi)
    faces = []
    if m == n:
        rng = range(m) if closed else range(m - 1)
        for i in rng:
            a, b = lo[i], lo[(i + 1) % m]
            a2, b2 = hi[i], hi[(i + 1) % n]
            faces += [(b, a, a2), (b, a2, b2)]
    elif n == 2 * m:
        rng = range(m) if closed else range(m - 1)
        for i in rng:
            a, b = lo[i], lo[(i + 1) % m]
            h0, h1, h2 = hi[2 * i], hi[2 * i + 1], hi[(2 * i + 2) % n]
            faces += [(b, a, h0), (b, h0, h1), (b, h1, h2)]
    else:
        raise ValueError((m, n))
    return faces


def grid_faces(idx):
    """idx (rows, cols) vertex ids -> faces, rows running downward, columns
    running so that the surface faces outward (caller's responsibility)."""
    f = []
    R, Cn = idx.shape
    for r in range(R - 1):
        for c in range(Cn - 1):
            a, b, c2, d = idx[r, c], idx[r, c + 1], idx[r + 1, c], idx[r + 1, c + 1]
            f += [(a, c2, b), (b, c2, d)]
    return f


# ---------------------------------------------------------------------------
# closest point on triangles (Ericson, vectorised), GPU brute force
# ---------------------------------------------------------------------------
def _closest_on_tri(p, a, b, c):
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
    bp = p - b
    d3, d4 = (ab * bp).sum(-1), (ac * bp).sum(-1)
    cp = p - c
    d5, d6 = (ab * cp).sum(-1), (ac * cp).sum(-1)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    eps = 1e-12
    denom = (va + vb + vc)
    v = vb / (denom + eps)
    w = vc / (denom + eps)
    u = 1 - v - w
    # vertex / edge regions
    cond_a = (d1 <= 0) & (d2 <= 0)
    cond_b = (d3 >= 0) & (d4 <= d3)
    cond_c = (d6 >= 0) & (d5 <= d6)
    cond_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    cond_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    cond_bc = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    t_ab = d1 / (d1 - d3 + eps)
    t_ac = d2 / (d2 - d6 + eps)
    t_bc = (d4 - d3) / ((d4 - d3) + (d5 - d6) + eps)
    z, o = torch.zeros_like(u), torch.ones_like(u)
    U, Vv, W = u, v, w
    for cond, uu, vv, ww in (
            (cond_bc, z, 1 - t_bc, t_bc),
            (cond_ac, 1 - t_ac, z, t_ac),
            (cond_ab, 1 - t_ab, t_ab, z),
            (cond_c, z, z, o),
            (cond_b, z, o, z),
            (cond_a, o, z, z)):
        U = torch.where(cond, uu, U)
        Vv = torch.where(cond, vv, Vv)
        W = torch.where(cond, ww, W)
    q = U[..., None] * a + Vv[..., None] * b + W[..., None] * c
    return q, torch.stack([U, Vv, W], -1)


def closest_points(P, V, F, face_ok=None, chunk=512):
    """For points P (G,3): the closest point on the mesh (V,F) restricted to
    faces where face_ok. Returns (face index, barycentric (G,3), point, dist)."""
    fidx = np.arange(len(F)) if face_ok is None else np.nonzero(face_ok)[0]
    if os.environ.get("MANNEQUIN_RAYS") == "warp" and len(P) and len(fidx):
        # opt-in BVH version (warp_rays.py; the ship bake sets it): same answer
        import warp_rays
        f, bc, q, d = warp_rays.closest_points(P, V, F[fidx])
        return fidx[f], bc, q, d
    Ft = torch.tensor(F[fidx], device=DEV)
    Vt = torch.tensor(V, dtype=torch.float64, device=DEV)
    A, B, Cc = Vt[Ft[:, 0]], Vt[Ft[:, 1]], Vt[Ft[:, 2]]
    Pt = torch.tensor(P, dtype=torch.float64, device=DEV)
    out_f = np.zeros(len(P), np.int64)
    out_b = np.zeros((len(P), 3))
    out_q = np.zeros((len(P), 3))
    out_d = np.zeros(len(P))
    for s in range(0, len(P), chunk):
        p = Pt[s:s + chunk, None]
        q, bc = _closest_on_tri(p, A[None], B[None], Cc[None])
        d = torch.linalg.norm(q - p, dim=-1)
        k = d.argmin(dim=1)
        r = torch.arange(len(k), device=DEV)
        out_f[s:s + chunk] = fidx[k.cpu().numpy()]
        out_b[s:s + chunk] = bc[r, k].cpu().numpy()
        out_q[s:s + chunk] = q[r, k].cpu().numpy()
        out_d[s:s + chunk] = d[r, k].cpu().numpy()
    return out_f, out_b, out_q, out_d


# ---------------------------------------------------------------------------
# binding
# ---------------------------------------------------------------------------
def surface_frame(N_interp):
    """Frame (T, B, N) from interpolated normals: T = world up projected onto
    the tangent plane (falls back to world X where the surface is flat)."""
    N = N_interp / np.linalg.norm(N_interp, axis=1, keepdims=True)
    T = UP[None] - (N @ UP)[:, None] * N
    bad = np.linalg.norm(T, axis=1) < 1e-3
    X = np.array([1.0, 0.0, 0.0])
    T[bad] = X[None] - (N[bad] @ X)[:, None] * N[bad]
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    Bv = np.cross(N, T)
    return T, Bv, N


def bind(garment, body, zone_spec):
    """garment: dict(V, F, zone). zone_spec: {zone: ("surface", vmask) or
    ("hang1"|"hang2", [vmask, vmask, vmask])}. Returns tri, bary, offset, mode."""
    G = garment["V"]
    tri = np.zeros((len(G), 3), np.int64)
    bary = np.zeros((len(G), 3))
    off = np.zeros((len(G), 3))
    mode = np.zeros(len(G), np.int64)
    for z in np.unique(garment["zone"]):
        sel = garment["zone"] == z
        kind, target = zone_spec[int(z)]
        if kind == "surface":
            face_ok = target[body.F].all(axis=1)
            f, bc, q, _ = closest_points(G[sel], body.V, body.F, face_ok)
            t = body.F[f]
            n = (bc[:, :, None] * body.N[t]).sum(1)
            T, Bv, N = surface_frame(n)
            d = G[sel] - q
            tri[sel] = t
            bary[sel] = bc
            off[sel] = np.stack([(d * T).sum(1), (d * Bv).sum(1), (d * N).sum(1)], 1)
        else:
            idx, dist = [], []
            for vm in target:
                cand = np.nonzero(vm)[0]
                D = np.linalg.norm(G[sel][:, None] - body.V[cand][None], axis=2)
                k = D.argmin(axis=1)
                idx.append(cand[k])
                dist.append(D[np.arange(len(k)), k])
            idx = np.stack(idx, 1)
            w = 1.0 / (np.stack(dist, 1) + 0.02) ** 2
            w /= w.sum(1, keepdims=True)
            anchor = (w[:, :, None] * body.V[idx]).sum(1)
            tri[sel] = idx
            bary[sel] = w
            off[sel] = G[sel] - anchor
            mode[sel] = 1 if kind == "hang1" else 2
    return tri, bary, off, mode


def apply_binding(b, body, neutral):
    """Garment rest positions on `body` (a sparse map of its vertices)."""
    t, bc = b["tri"], b["bary"]
    mode = b["mode"] if "mode" in b else np.zeros(len(t), np.int64)
    q = (bc[:, :, None] * body.V[t]).sum(1)
    n = (bc[:, :, None] * body.N[t]).sum(1)
    T, Bv, N = surface_frame(n)
    o = b["offset"] * (body.height / neutral.height)
    P = q + o[:, :1] * T + o[:, 1:2] * Bv + o[:, 2:] * N
    for m in (1, 2):
        sel = mode == m
        if sel.any():
            # uniform, by height: the three anchors already carry the body's
            # girth (a stout body's anchors sit further out), so scaling the
            # offset by girth as well counted it twice -- over-wide skirts and
            # cloak hems that winged out on the stoutest bodies
            P[sel] = q[sel] + b["offset"][sel] * (body.height / neutral.height)
    # this body's cut: ease by region, skirt and cloak fullness (tune.py; a
    # no-op at the defaults)
    from . import tune
    return tune.recut(P, q, N, o, b, body, body.height / neutral.height) if "meta" in b else P


# ---------------------------------------------------------------------------
# skin weights
# ---------------------------------------------------------------------------
def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def bound_weights(b, body):
    return (b["bary"][:, :, None] * body.dense[b["tri"]]).sum(1)


def skirt_weights(P, body, hips_back=0.25, hips_front=0.06):
    """Target weights for cloth hanging below the crotch (skirts, tunic
    tails, a cloak's lower half). Pure thigh weights tear the cloth apart
    between the legs when the figure sits, so every such vertex is shared:
      * between the LEGS by how far across it sits (0.5/0.5 on the midline,
        all one leg outside that leg's centre),
      * between THIGH and SHIN by height (the lower skirt follows the shins,
        or a seated skirt would stick straight out from the knees like a plank),
      * with the HIPS by front/back (the back hangs from the seat, the front
        rides on the lap)."""
    J = body.J
    W = np.zeros((len(P), len(body.names)))
    xL = abs(body.joint("thigh.L")[0])
    lat = smoothstep(-xL, xL, P[:, 0])                     # 1 = left
    y = P[:, 1]
    to_shin = smoothstep(body.y_knee + 0.25 * (body.y_hip - body.y_knee),
                         body.y_knee - 0.35 * (body.y_knee - body.y_ankle), y)
    zc = body.joint("hips")[2]
    back = smoothstep(zc + 0.06, zc - 0.10, P[:, 2])        # 1 = behind the hips
    fall = smoothstep(body.crotch_y, body.y_knee, y)        # 0 at crotch .. 1 at knee
    hips = (hips_front + (hips_back - hips_front) * back) * (1 - 0.8 * fall)
    for side, f in (("L", lat), ("R", 1 - lat)):
        W[:, J[f"thigh.{side}"]] += (1 - hips) * f * (1 - to_shin)
        W[:, J[f"shin.{side}"]] += (1 - hips) * f * to_shin
    W[:, J["hips"]] += hips
    return W


def blend_skirt(W_bound, P, body, top=None, depth=0.12, **kw):
    """From the bound weights above `top` (default: the crotch) to the skirt
    weights `depth` metres below it, smoothly."""
    top = body.crotch_y + 0.04 if top is None else top
    a = smoothstep(top, top - depth, P[:, 1])[:, None]
    return (1 - a) * W_bound + a * skirt_weights(P, body, **kw)


def top4(W):
    order = np.argsort(-W, axis=1)[:, :4]
    w = np.take_along_axis(W, order, axis=1)
    w[w < 1e-4] = 0
    w /= w.sum(axis=1, keepdims=True)
    return np.where(w > 0, order, 0).astype(np.uint8), w


# ---------------------------------------------------------------------------
# saving / loading
# ---------------------------------------------------------------------------
def binding_key(gid, params):
    # ":" (the head items' ids, "hair:rolled_bob") is not a legal Windows file
    # name character -- NTFS would read it as an alternate data stream
    parts = [gid.replace(":", "_")] + [f"{k}-{params[k]}" for k in sorted(params) if params[k] is not None]
    return "__".join(parts)


def save_binding(key, data, meta):
    np.savez_compressed(GOUT / f"{key}.npz", **data, meta=json.dumps(meta))
    return GOUT / f"{key}.npz"


def load_binding(key):
    z = np.load(GOUT / f"{key}.npz")
    d = {k: z[k] for k in z.files if k != "meta"}
    d["meta"] = json.loads(str(z["meta"]))
    return d
