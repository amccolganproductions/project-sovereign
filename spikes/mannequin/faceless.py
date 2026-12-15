"""The faceless head: DROP the head faces and stitch on a fitted ovoid cap.

The August spike (spikes/anny/blankface.py) melted the face onto an ellipsoid
and documented the limit it could not beat -- the lid and lip openings stay in
the topology, so a sliver along them always catches the light -- and recommended
this instead: use the segmentation mask to drop the head outright and stitch on
a purpose-built cap. That is what this module does.

Topology (computed ONCE, shared by every body, so a garment binding made on one
body applies to all):
  * head faces = LOD faces whose three vertices all carry a head/face/eye/mouth
    label (labels live on the full mesh; they reach the LOD by nearest neighbour
    in template space -- the spike's method, still needed in 0.6 because the LOD
    has no UVs).
  * Dropping them leaves ONE boundary loop round the upper neck (18 vertices).
  * The cap is rings of vertices from that loop up to a pole: two rings at the
    loop's own resolution, then every ring doubled (36 round) so the egg's
    silhouette from above is round, not faceted.

Geometry (per body): an egg fitted to that body's own head -- cranium width,
crown height, back of skull, brow, chin -- with the lower half narrowed toward
the chin. The first rings climb out of the neck and blend onto the egg, so the
neck runs into the head with no lip and nothing folded inward to catch light.
"""
from __future__ import annotations

import numpy as np
import torch

HEAD_LABELS = ["head", "eye_cavity.L", "eye_cavity.R", "mouth_cavity",
               "eye_front.L", "eye_front.R", "eye_back.L", "eye_back.R", "tongue"]

N_NECK_RINGS = 2      # rings at loop resolution (the neck climbing into the head)
N_EGG_RINGS = 9       # doubled-resolution rings over the egg (the pole is extra)


# ---------------------------------------------------------------------------
# topology
# ---------------------------------------------------------------------------
def lod_head_vertex_mask(ref_model, lod_model):
    from anny.face_segmentation import get_face_segmentation_mask
    fmask = get_face_segmentation_mask(ref_model, HEAD_LABELS).cpu().numpy()
    RF = ref_model.faces.cpu().numpy()
    head_ref = np.zeros(ref_model.template_vertices.shape[0], bool)
    head_ref[RF[fmask].ravel()] = True
    A = ref_model.template_vertices.detach().float()
    B = lod_model.template_vertices.detach().float().to(A.device)
    nn = torch.cdist(B, A).argmin(dim=1).cpu().numpy()
    return head_ref[nn]


def _boundary_loop(F):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    es = np.sort(e, axis=1)
    _, inv, cnt = np.unique(es, axis=0, return_inverse=True, return_counts=True)
    b = e[cnt[inv] == 1]          # directed as the KEPT faces traverse them
    nxt = {int(a): int(c) for a, c in b}
    assert len(nxt) == len(b), "boundary is not a simple loop"
    start = int(b[0, 0])
    loop = [start]
    while True:
        n = nxt[loop[-1]]
        if n == start:
            break
        loop.append(n)
    assert len(loop) == len(b), f"expected one loop, got a {len(loop)}-cycle of {len(b)} edges"
    return np.array(loop)


class CapTopology:
    """Everything about the faceless head that does not depend on the body."""

    def __init__(self, lod_faces, head_vmask):
        F = np.asarray(lod_faces, dtype=np.int64)
        nv = int(F.max()) + 1
        drop = head_vmask[F].all(axis=1)
        keptF = F[~drop]
        # kept faces traverse the loop in their own winding; the cap must run the
        # other way along it, which is what orients every cap face outward.
        loop_old = _boundary_loop(keptF)
        used = np.zeros(nv, bool)
        used[keptF.ravel()] = True
        self.keep_old = np.nonzero(used)[0]            # old LOD index of every kept vertex
        remap = -np.ones(nv, np.int64)
        remap[self.keep_old] = np.arange(len(self.keep_old))
        self.body_faces = remap[keptF]
        self.loop = remap[loop_old]                    # new indices, ordered
        self.dropped_faces = int(drop.sum())
        self.head_vmask_new = head_vmask[self.keep_old]
        n = len(self.loop)
        self.n0 = n
        base = len(self.keep_old)
        rings = [self.loop]
        for _ in range(N_NECK_RINGS):
            rings.append(np.arange(base, base + n)); base += n
        for _ in range(N_EGG_RINGS):
            rings.append(np.arange(base, base + 2 * n)); base += 2 * n
        self.pole = base
        base += 1
        self.rings = rings
        self.n_vertices = base
        self.n_cap_vertices = base - len(self.keep_old)

        faces = []
        # the loop runs in the kept faces' direction; reversing each edge
        # (b, a) makes the cap consistent with the body. For ring r (inner)
        # to ring r+1 (outer/up) with the loop direction a->b, the outward
        # triangles are (b, a, a') and (b, a', b').
        for r in range(len(rings) - 1):
            lo, hi = rings[r], rings[r + 1]
            if len(lo) == len(hi):
                m = len(lo)
                for i in range(m):
                    a, b = lo[i], lo[(i + 1) % m]
                    a2, b2 = hi[i], hi[(i + 1) % m]
                    faces.append((b, a, a2))
                    faces.append((b, a2, b2))
            else:  # doubling strip: lo[i] -> hi[2i], mid hi[2i+1]
                m = len(lo)
                for i in range(m):
                    a, b = lo[i], lo[(i + 1) % m]
                    h0, h1, h2 = hi[2 * i], hi[2 * i + 1], hi[(2 * i + 2) % (2 * m)]
                    faces.append((b, a, h0))
                    faces.append((b, h0, h1))
                    faces.append((b, h1, h2))
        top = rings[-1]
        m = len(top)
        for i in range(m):
            faces.append((top[(i + 1) % m], top[i], self.pole))
        self.cap_faces = np.array(faces, dtype=np.int64)
        self.faces = np.concatenate([self.body_faces, self.cap_faces])


# ---------------------------------------------------------------------------
# geometry (glTF frame: +Y up, +Z forward, +X the figure's left)
# ---------------------------------------------------------------------------
# egg shape knobs (tuned by eye on the close-up previews)
EGG_TILT_DEG = 8.0       # long axis leans back: narrow end at the chin, forward
EGG_CHIN_TAPER = 0.34    # radius lost toward the chin end
EGG_TOP_BIAS = 0.0       # crown half of the long axis is this much longer
EGG_DOME = 0.82          # < 1 fills out the crown half (a dome, not a point)
EGG_MIN_BREADTH = 0.82   # breadth/depth floor (a real cephalic index is ~0.8)
EGG_MAX_LENGTH = 1.28    # long semi-axis / depth ceiling (jowls must not stretch it)


def egg_frame(tilt_deg=EGG_TILT_DEG):
    t = np.radians(tilt_deg)
    e_long = np.array([0.0, np.cos(t), -np.sin(t)])   # up, leaning back
    e_fwd = np.array([0.0, np.sin(t), np.cos(t)])     # forward, tipped up
    return e_long, e_fwd


def egg_point(E, theta, phi):
    """theta: azimuth round the long axis, 0 = forward, +pi/2 = the figure's
    left (+X); phi: polar angle from the crown end (0) to the chin end (pi)."""
    theta, phi = np.broadcast_arrays(np.asarray(theta, float), np.asarray(phi, float))
    u = np.cos(phi)
    below = np.clip(-u, 0.0, 1.0)
    above = np.clip(u, 0.0, 1.0)
    r = np.sin(phi) ** np.where(u >= 0, EGG_DOME, 1.0) * (1.0 - EGG_CHIN_TAPER * below ** 1.7)
    L = np.where(u >= 0, E["b"] * (1 + EGG_TOP_BIAS), E["b"] * (1 - EGG_TOP_BIAS)) * u
    e_long, e_fwd = egg_frame(E["tilt"])
    x = E["a"] * r * np.sin(theta)
    f = E["d"] * r * np.cos(theta)
    return (E["c"] + L[..., None] * e_long + f[..., None] * e_fwd
            + x[..., None] * np.array([1.0, 0, 0]))


def fit_egg(head_pts):
    """An egg matched to this body's own head: crown height, chin height and
    reach, back of the skull, brow, cranial width (ears excluded)."""
    from scipy.optimize import least_squares
    P = head_pts
    y_top = P[:, 1].max()
    y_min = P[:, 1].min()
    H = y_top - y_min
    band = P[(P[:, 1] > y_min + 0.62 * H) & (P[:, 1] < y_min + 0.88 * H)]
    # cranial breadth; never narrower than 0.8 of the depth fitted below (the
    # LOD's temples are thin, and a narrow egg reads as an almond from above)
    a_meas = np.percentile(np.abs(band[:, 0]), 95)
    brow = P[(P[:, 1] > y_min + 0.55 * H) & (P[:, 1] < y_min + 0.82 * H)]
    z_front = np.percentile(brow[:, 2], 96)
    z_back = np.percentile(P[:, 2], 1)
    chin_zone = P[P[:, 2] > z_front - 0.05]
    k = np.argmin(chin_zone[:, 1])
    y_chin, z_chin = chin_zone[k, 1], chin_zone[k, 2]
    th = np.linspace(-np.pi, np.pi, 48)
    ph = np.linspace(0, np.pi, 40)
    TH, PH = np.meshgrid(th, ph)

    def resid(x):
        a = max(a_meas, EGG_MIN_BREADTH * x[3])
        E = dict(c=np.array([0.0, x[0], x[1]]), b=x[2], d=x[3], a=a, tilt=EGG_TILT_DEG)
        S = egg_point(E, TH, PH).reshape(-1, 3)
        tip = egg_point(E, 0.0, np.pi)
        return [S[:, 1].max() - y_top, S[:, 2].min() - z_back, S[:, 2].max() - z_front,
                tip[1] - (y_chin + 0.004), 0.5 * (tip[2] - (z_chin - 0.012))]

    x0 = [0.5 * (y_top + y_chin), 0.5 * (z_back + z_front), 0.5 * (y_top - y_chin),
          0.5 * (z_front - z_back)]
    sol = least_squares(resid, x0, bounds=([-np.inf, -np.inf, 0.03, 0.03], [np.inf, np.inf, 0.3, 0.3]))
    if sol.x[2] > EGG_MAX_LENGTH * sol.x[3]:
        # a heavy jaw or double chin reads as a lower chin; keep the crown and
        # back of the skull, give up the chin
        def resid2(x):
            return resid([x[0], x[1], EGG_MAX_LENGTH * x[2], x[2]])[:3] + [0.3 * resid([x[0], x[1], EGG_MAX_LENGTH * x[2], x[2]])[4]]
        s2 = least_squares(resid2, [sol.x[0], sol.x[1], sol.x[3]])
        sol.x = np.array([s2.x[0], s2.x[1], EGG_MAX_LENGTH * s2.x[2], s2.x[2]])
        sol.fun = np.array(resid(sol.x))
    a = max(a_meas, EGG_MIN_BREADTH * sol.x[3])
    return dict(c=np.array([0.0, sol.x[0], sol.x[1]]), b=sol.x[2], d=sol.x[3], a=a,
                tilt=EGG_TILT_DEG, y_chin=y_chin, y_top=y_top, residual=float(np.abs(sol.fun).max()))


def _ring_values(topo, arr0, r):
    """Per-vertex values of ring r from the loop's values (doubling = midpoints)."""
    if len(topo.rings[r]) == topo.n0:
        return arr0
    out = np.empty((2 * topo.n0,) + arr0.shape[1:])
    out[0::2] = arr0
    out[1::2] = 0.5 * (arr0 + np.roll(arr0, -1, axis=0))
    return out


def _entry_phi(E, theta, y):
    """Polar angle at which the egg meridian `theta` reaches height y (from the
    chin end upward), clamped to the lower half."""
    ph = np.linspace(np.pi * 0.985, np.pi * 0.5, 200)
    out = np.empty(len(theta))
    for i, t in enumerate(theta):
        ys = egg_point(E, np.full_like(ph, t), ph)[:, 1]
        j = np.searchsorted(ys, y[i])            # ys rises as phi falls
        out[i] = ph[min(max(j, 0), len(ph) - 1)]
    return out


def _lowpass_loop(P, keep=3):
    """Fourier low-pass of a closed loop of points (by index)."""
    F = np.fft.rfft(P, axis=0)
    F[keep + 1:] = 0
    return np.fft.irfft(F, n=len(P), axis=0)


def loop_azimuths(loopP):
    """Monotonic azimuths for the loop vertices round the neck.

    The raw projected angles are NOT monotonic: the head segment's boundary is
    tilted steeply (nape high, throat low) and jagged, and at the sides of the
    jaw it doubles back in plan -- measuring it directly put a fold down the
    face. Arc length is monotonic by construction; it is then rotated to agree
    best with the raw angles, so the throat still lands at the front."""
    lc = loopP.mean(axis=0)
    raw = np.unwrap(np.arctan2(loopP[:, 0] - lc[0], loopP[:, 2] - lc[2]))
    sign = -1.0 if raw[-1] < raw[0] else 1.0
    seg = np.linalg.norm(np.roll(loopP, -1, axis=0) - loopP, axis=1)
    s = np.r_[0.0, np.cumsum(seg)[:-1]] / seg.sum()
    base = sign * 2 * np.pi * s
    off = np.angle(np.mean(np.exp(1j * (raw - base))))
    return base + off


def build_cap(topo: CapTopology, body_V, head_pts):
    """body_V: kept-vertex positions (glTF frame) for ONE body. Returns the full
    vertex array (kept + cap) with the cap on an egg fitted to this head.
    The loop vertices themselves are eased onto a smooth curve (they are the
    jagged edge of the segmentation, not anatomy)."""
    out = np.zeros((topo.n_vertices, 3))
    out[:len(body_V)] = body_V
    raw_loop = body_V[topo.loop]
    loopP = raw_loop + 0.8 * (_lowpass_loop(raw_loop) - raw_loop)
    out[topo.loop] = loopP
    E = fit_egg(head_pts)
    th = loop_azimuths(loopP)
    closing = th[0] + (2 * np.pi if th[-1] > th[0] else -2 * np.pi)
    thm = 0.5 * (th + np.append(th[1:], closing))
    th2 = np.empty(2 * topo.n0)
    th2[0::2], th2[1::2] = th, thm
    phi_in = _entry_phi(E, th, loopP[:, 1] + 0.006)
    # the entry line round the egg, smoothed the same way
    phi_in = phi_in + 0.8 * (_lowpass_loop(phi_in[:, None])[:, 0] - phi_in)
    R = len(topo.rings) - 1
    for r in range(1, R + 1):
        t = r / (R + 1.0)
        thr = th if len(topo.rings[r]) == topo.n0 else th2
        phi0 = _ring_values(topo, phi_in, r)
        base = _ring_values(topo, loopP, r)
        egg = egg_point(E, thr, phi0 * (1.0 - t) ** 1.08)
        # the first rings leave the neck and ease onto the egg
        b = np.clip(r / (N_NECK_RINGS + 0.6), 0.0, 1.0)
        b = b * b * (3 - 2 * b)
        climb = base + np.array([0.0, 0.008 * r, 0.0])
        out[topo.rings[r]] = climb * (1 - b) + egg * b
    out[topo.pole] = egg_point(E, 0.0, 0.0)
    return out, E


def fold_report(V, F, vsel=None):
    """Largest dihedral angle (deg) over interior edges (touching `vsel` when
    given) + manifold/winding check over the whole mesh."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    fid = np.concatenate([np.arange(len(F))] * 3)
    key = np.sort(e, axis=1)
    order = np.lexsort((key[:, 1], key[:, 0]))
    key, e, fid = key[order], e[order], fid[order]
    same = (key[1:] == key[:-1]).all(1)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    i = np.nonzero(same)[0]
    allopp = (e[i] == e[i + 1][:, ::-1]).all(1)
    if vsel is not None:
        i = i[vsel[key[i]].any(1)]
    opposite = (e[i] == e[i + 1][:, ::-1]).all(1)
    ang = np.degrees(np.arccos(np.clip((fn[fid[i]] * fn[fid[i + 1]]).sum(1), -1, 1)))
    _, cnt = np.unique(key, axis=0, return_counts=True)
    return dict(edges_not_2=int((cnt != 2).sum()), inconsistent_winding=int((~allopp).sum()),
                max_dihedral=float(ang.max()), p99_dihedral=float(np.percentile(ang, 99)),
                worst_edges=[tuple(map(int, key[i[k]])) for k in np.argsort(-ang)[:5]])


def cap_weight_alpha(topo, r):
    """How far ring r's skin weight has moved from the loop's toward pure head."""
    return (0.0, 0.5, 0.85)[r] if r < 3 else 1.0


def vertex_normals(V, F):
    n = np.zeros_like(V)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def taubin(V, F, sel, iters=6, lam=0.5, mu=-0.53):
    """Taubin-smooth only the selected vertices (no shrinkage)."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    deg = np.bincount(e.ravel(), minlength=len(V)).astype(float)
    deg[deg == 0] = 1
    w = sel.astype(float)[:, None]
    X = V.copy()
    for _ in range(iters):
        for k in (lam, mu):
            acc = np.zeros_like(X)
            np.add.at(acc, e[:, 0], X[e[:, 1]])
            np.add.at(acc, e[:, 1], X[e[:, 0]])
            X = X + k * (acc / deg[:, None] - X) * w
    return X
