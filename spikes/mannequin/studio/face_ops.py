"""The two faces, as fixed sparse LINEAR operators on the vertex positions.

    new = Op_mode . old          (Op_mode is identity except on head rows)

Linear, so it can be pre-applied to the template and to every blendshape delta
alike, or -- as the studio does -- applied once after the blendshapes are
summed (a small sparse multiply over the head); either way the face stays the
same under every slider, and the browser never solves anything.

  * 'blank'      : the eyes, the brows, the nose and the mouth are replaced by
                   a bi-harmonic fill (minimum curvature variation) over one
                   region, held by the two rings of skin round it -- forehead,
                   temples, cheeks, chin -- so it meets them with matching
                   slope. Skull, jaw, chin, cheeks untouched.
  * 'nose_mouth' : the same fill over the eyes alone (lids and sockets); the
                   brow ridge, the nose and the lips stay as Anny shapes them.
                   The lips are sealed by the topology itself (hybrid.py zips
                   the lip opening shut before the head is decimated).
  * both         : the ears become small smooth forms -- the ear region's own
                   bi-harmonic fill (the head as if earless) plus 0.6 of the
                   ear's displacement from it, smoothed.

The Laplacian's weights are cotangent weights measured once on the NEUTRAL
template after a first, uniform-weight fill (so the features being removed do
not bias the surface that replaces them), clamped positive. Row sums are 1, so
each operator commutes with translation and rotation.
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

import hybrid

EAR_KEEP = 0.6          # how much of the ear's shape survives ('fill' ears)
EAR_SMOOTH_ITERS = 6
EAR_MODE = "smooth"     # 'smooth': restricted Laplacian smoothing; 'fill': earless fill + kept displacement
EAR_SMOOTH_ONLY_ITERS = 12
EAR_THRESHOLD = 0.002   # a head vertex is ear if the ear targets move it > 2 mm
RELAX_ITERS = 4         # uniform smoothing of a filled region after the fill (evens the triangles)
LIP_SEAM_RADIUS = 0.005 # nose_mouth: vertices this close to the lip seam are smoothed ...
LIP_SEAM_ITERS = 3      # ... this many times, so the sealed lips meet in a soft line, not a fold


def edge_list(F):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    return np.unique(np.sort(e, axis=1), axis=0)


def uniform_weights(F, n):
    e = edge_list(F)
    W = sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n))
    return (W + W.T).tocsr()


def cotan_weights(V, F, floor=0.02):
    n = len(V)
    rows, cols, vals = [], [], []
    for k in range(3):
        i, j, o = F[:, k], F[:, (k + 1) % 3], F[:, (k + 2) % 3]
        a, b = V[i] - V[o], V[j] - V[o]
        cot = (a * b).sum(1) / np.maximum(np.linalg.norm(np.cross(a, b), axis=1), 1e-12)
        rows += [i, j]
        cols += [j, i]
        vals += [0.5 * cot, 0.5 * cot]
    W = sp.coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                      shape=(n, n)).tocsr()
    W.data = np.maximum(W.data, floor * np.median(np.abs(W.data)))
    return W


def mass(V, F):
    A = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    m = np.zeros(len(V))
    for k in range(3):
        np.add.at(m, F[:, k], A / 3)
    return m


def laplacian(W):
    return (W - sp.diags(np.asarray(W.sum(axis=1)).ravel())).tocsr()


MEMBRANE = 0.0   # weight of the membrane (area) term against bending in the fill energy


def fill_rows(W, m, region, membrane=None):
    """Bi-harmonic fill of `region` (bool mask) with everything else held:
    minimise bending (|Laplacian|^2) + `membrane` x area over the region.
    Returns a sparse (n, n) matrix G whose rows for region vertices are the
    fill and whose other rows are zero."""
    n = W.shape[0]
    L = laplacian(W)
    a = MEMBRANE if membrane is None else membrane
    Q = (L.T @ sp.diags(1.0 / m) @ L - a * L).tocsr()
    R = np.nonzero(region)[0]
    B = np.nonzero(~region)[0]
    QRR = Q[R][:, R].tocsc()
    QRB = Q[R][:, B]
    cols = np.unique(QRB.nonzero()[1])
    QRBc = QRB[:, cols].toarray()
    X = -spla.splu(QRR).solve(QRBc)                  # (|R|, |cols|)
    X[np.abs(X) < 1e-9] = 0.0
    G = sp.lil_matrix((n, n))
    rr, cc = np.nonzero(X)
    G = sp.coo_matrix((X[rr, cc], (R[rr], B[cols][cc])), shape=(n, n)).tocsr()
    return G


def smoothing(F, n, region, iters, lam=0.5):
    """`iters` passes of uniform Laplacian smoothing on `region` only (every
    other vertex held). Positive weights, rows sum to 1."""
    Wu = uniform_weights(F, n)
    avg = sp.diags(1.0 / np.maximum(np.asarray(Wu.sum(axis=1)).ravel(), 1)) @ Wu
    msk = sp.diags(region.astype(float))
    S = sp.identity(n, format="csr")
    step = (sp.identity(n) + lam * msk @ (avg - sp.identity(n))).tocsr()
    for _ in range(iters):
        S = (step @ S).tocsr()
    return S


def fill_operator(V, F, region, relax=None, membrane=None):
    """Identity off `region`; on it the two-pass (uniform, then cotangent on the
    uniformly filled neutral) bi-harmonic fill, then a few passes of uniform
    smoothing over the region to even out the triangles the decimation left
    long and thin along the features."""
    n = len(V)
    I_off = sp.diags((~region).astype(float))
    G0 = fill_rows(uniform_weights(F, n), np.ones(n), region)
    Op0 = (I_off + G0).tocsr()
    V1 = Op0 @ V
    G1 = fill_rows(cotan_weights(V1, F), mass(V1, F), region, membrane)
    Op = (I_off + G1).tocsr()
    it = RELAX_ITERS if relax is None else relax
    return (smoothing(F, n, region, it) @ Op).tocsr() if it else Op


def ear_operator(V, F, ear, mode=None):
    n = len(V)
    if (mode or EAR_MODE) == "smooth":
        return smoothing(F, n, ear, EAR_SMOOTH_ONLY_ITERS)
    Fe = fill_operator(V, F, ear)                    # the earless head
    D = sp.identity(n, format="csr") - Fe            # the ear's displacement (zero off the ear)
    Wu = uniform_weights(F, n)
    deg = np.asarray(Wu.sum(axis=1)).ravel()
    avg = sp.diags(1.0 / deg) @ Wu
    msk = sp.diags(ear.astype(float))
    S = sp.identity(n, format="csr")
    for _ in range(EAR_SMOOTH_ITERS):
        S = (S + 0.5 * msk @ (avg @ S - S)).tocsr()
    return (Fe + EAR_KEEP * (S @ D)).tocsr()


def close_region(F, region, allowed, iters=2):
    """Tidy a vertex region: absorb vertices most of whose neighbours are in
    it (a ragged edge makes a ragged fill), then any pocket of outside
    vertices it encloses."""
    import scipy.sparse.csgraph as cg
    n = len(region)
    W = uniform_weights(F, n)
    deg = np.asarray(W.sum(axis=1)).ravel()
    r = region.copy()
    for _ in range(iters):
        share = (W @ r.astype(float)) / np.maximum(deg, 1)
        r |= allowed & (share > 0.6)
    out = ~r
    sub = W[out][:, out]
    nc, lab = cg.connected_components(sub, directed=False)
    idx = np.nonzero(out)[0]
    big = np.bincount(lab).argmax()
    r[idx[lab != big]] = True
    return r & allowed


def build_ops(topo, head_mags):
    """topo: hybrid.build_topology(); head_mags: {group: per-head-vertex target
    magnitude}. Returns {'blank': Op, 'nose_mouth': Op, 'regions': {...}}."""
    V, F, nb = topo["template"], topo["faces"], topo["n_body"]
    n = len(V)
    N = hybrid.vertex_normals(V, F)
    lm = topo["report"]["full_head"]["landmarks"]
    head = np.zeros(n, bool)
    head[nb:] = True
    blank = close_region(F, head & (hybrid.face_region_values(V, N, lm, "blank") < 1), head)
    eyes = close_region(F, head & (hybrid.face_region_values(V, N, lm, "eyes") < 1), head)
    ear = np.zeros(n, bool)
    ear[nb:] = head_mags["ear"] > EAR_THRESHOLD
    ear &= ~blank
    seam = np.asarray(topo["report"]["full_head"]["mouth_seam"])
    d = np.min(np.linalg.norm(V[:, None, :] - seam[None], axis=2), axis=1)
    lips = head & (d < LIP_SEAM_RADIUS)
    E = ear_operator(V, F, ear)
    Lp = smoothing(F, n, lips, LIP_SEAM_ITERS)
    ops = {"blank": (fill_operator(V, F, blank) @ E).tocsr(),
           "nose_mouth": (Lp @ fill_operator(V, F, eyes) @ E).tocsr()}
    for k, Op in ops.items():
        Op.data[np.abs(Op.data) < 1e-9] = 0
        Op.eliminate_zeros()
        rs = np.asarray(Op.sum(axis=1)).ravel()
        assert np.abs(rs - 1).max() < 1e-6, (k, np.abs(rs - 1).max())
    return ops, {"blank": blank, "eyes": eyes, "ear": ear, "lips": lips}


def changed_rows(Op):
    """CSR of only the rows that differ from identity: (rows, indptr, cols, vals)."""
    n = Op.shape[0]
    D = (Op - sp.identity(n, format="csr")).tocsr()
    D.eliminate_zeros()
    rows = np.nonzero(np.diff(D.indptr))[0]
    sub = Op[rows].tocsr()
    return rows, sub.indptr, sub.indices, sub.data
