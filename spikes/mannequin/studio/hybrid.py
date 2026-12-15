"""The studio's mesh: the spike's LOD body with a denser head cut from Anny's full mesh.

Why a new head. The spike's LOD (`notoes_collapse10pc`, 1,229 v) spends its head
budget on the ears (64 v) and on the insides of the mouth and eye sockets
(88 v); the skull, the jaw, the chin and the cheeks together get about 66
vertices -- no chin survives that, which is why the spike dropped the head
for an egg. So:

  * the BODY is the spike's LOD exactly: every LOD vertex the spike kept
    (`faceless.CapTopology.keep_old`, 926 v), its faces, and its 18-vertex
    loop round the upper neck;
  * the HEAD is Anny's full mesh above that loop, outer skin only (the eye
    sockets, eyeballs, mouth cavity and tongue removed), the lid and lip
    openings closed by zipping their two edges together, then decimated by
    Blender's quadric collapse in four masked passes -- the features (eyes,
    brows, nose, lips) finest, the chin, jaw and cheeks next, the ears, then
    the skull coarsest -- and every surviving vertex projected back onto the
    full surface: each head vertex is a fixed barycentric blend of three
    full-mesh vertices, which is exactly how Anny builds its own LODs
    (`apply_retopology_from_mesh`). Every Anny blendshape therefore reaches
    the head unchanged in kind;
  * a band of triangles zips the head's lower edge to the LOD's neck loop.

Everything here is computed ONCE in Anny's template space; nothing depends
on a body. Cached in out/cache/hybrid_topology.npz.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
OUT = HERE / "out"
CACHE = OUT / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(SPIKE))

# env first; else the out-of-repo envs folder beside the repo (never one PC's own path)
os.environ.setdefault("ANNY_CACHE_DIR", str(
    pathlib.Path(__file__).resolve().parents[4] / "sovereign-envs" / "anny-cache"))

import torch  # noqa: E402

import common  # noqa: E402
import faceless  # noqa: E402

BLENDER = common.BLENDER

# the cavities and eyeballs: inside the head, never seen
CAVITY_LABELS = ["eye_cavity.L", "eye_cavity.R", "mouth_cavity", "eye_front.L", "eye_front.R",
                 "eye_back.L", "eye_back.R", "tongue"]

# decimation: target edge length (m) per class, and the order the passes run
# (coarsest first). Classes come from which of Anny's local targets move a
# full-mesh vertex (see `density_classes`).
CLASS_EDGE = {0: 0.016, 1: 0.013, 2: 0.0095, 3: 0.0072}
CLASS_NAME = {0: "skull", 1: "ears", 2: "chin, jaw, cheeks, eyes", 3: "brows, nose, lips"}
PASS_ORDER = [0, 1, 2, 3]

_models = {}


def load_models():
    """(ref, lod): Anny 0.6 on the full mesh and on the spike's LOD, with every
    phenotype and EVERY local control (256), the spike's 20-bone rig, on the CPU.
    The same blendshapes as the spike's models (they only declared a subset)."""
    if "ref" not in _models:
        import anny
        kw = dict(rig=common.rig_config(), phenotypes="all", extrapolate_phenotypes=True,
                  local_changes="all")
        _models["lod"] = anny.Anny(topology=common.LOD_TOPOLOGY, **kw)
        _models["ref"] = anny.Anny(topology=common.REF_TOPOLOGY, **kw)
    return _models["ref"], _models["lod"]


def edges_of(F):
    return np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])


def boundary_loops(F):
    """Directed boundary loops, each in the direction the faces traverse it."""
    e = edges_of(F)
    es = np.sort(e, axis=1)
    _, inv, c = np.unique(es, axis=0, return_inverse=True, return_counts=True)
    b = e[c[inv] == 1]
    nxt = {}
    for a, c_ in b:
        assert int(a) not in nxt, "boundary is not a set of simple loops"
        nxt[int(a)] = int(c_)
    seen, loops = set(), []
    for s in nxt:
        if s in seen:
            continue
        L = [s]
        seen.add(s)
        while nxt[L[-1]] != s:
            L.append(nxt[L[-1]])
            seen.add(L[-1])
        loops.append(np.array(L))
    loops.sort(key=len, reverse=True)
    return loops


def manifold_report(F):
    e = edges_of(F)
    es = np.sort(e, axis=1)
    _, c = np.unique(es, axis=0, return_counts=True)
    dup = len(e) - len(np.unique(e, axis=0))
    return {"edge_use_hist": np.bincount(c).tolist(), "directed_duplicates": int(dup)}


def zip_hole(L, P):
    """Close a lid or lip opening: split its loop at the two x-extreme
    vertices (the corners) and stitch a strip between the two edges. The loop
    runs in the kept faces' direction; the strip is wound to match."""
    i0, i1 = int(np.argmin(P[:, 0])), int(np.argmax(P[:, 0]))
    n = len(L)

    def chain(a, b):
        out = [a]
        while out[-1] != b:
            out.append((out[-1] + 1) % n)
        return out

    A = chain(i0, i1)
    B = chain(i1, i0)[::-1]

    def arc(ch):
        Q = P[ch]
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(Q, axis=0), axis=1))]
        return s / s[-1]

    sa, sb = arc(A), arc(B)
    tris, i, j = [], 0, 0
    while i < len(A) - 1 or j < len(B) - 1:
        if j == len(B) - 1 or (i < len(A) - 1 and sa[i + 1] <= sb[j + 1]):
            tris.append((A[i], A[i + 1], B[j]))
            i += 1
        else:
            tris.append((A[i], B[j + 1], B[j]))
            j += 1
    tris = np.array([[L[a], L[b], L[c]] for a, b, c in tris if len({a, b, c}) == 3])
    directed = {(int(t[k]), int(t[(k + 1) % 3])) for t in tris for k in range(3)}
    if (int(L[0]), int(L[1])) in directed:      # must traverse the loop against the kept faces
        tris = tris[:, ::-1]
    return tris


def target_magnitudes(model, groups):
    """Per model vertex: the largest displacement any local target of each
    group can make (both signs). Groups are the label stems ('eye', 'nose'...)."""
    nm = model.stacked_phenotype_blend_shapes_mask.shape[0]
    bs = model.blendshapes.detach().cpu().numpy()
    out = {}
    for g in groups:
        idx = [i for i, l in enumerate(model.local_change_labels) if label_group(l) == g]
        rows = np.concatenate([[nm + 2 * i, nm + 2 * i + 1] for i in idx])
        out[g] = np.linalg.norm(bs[rows], axis=2).max(axis=0)
    return out


def label_group(label):
    s = label[2:] if label[:2] in ("l-", "r-") else label
    return s.split("-")[0]


def full_head_surface(ref, lod):
    """The full mesh's head skin above the LOD neck loop, cavities removed,
    lid and lip openings zipped shut. Returns (faces into ref vertices,
    neck loop (ref indices), topo, info)."""
    from anny.face_segmentation import get_face_segmentation_mask
    from anny.utils.warp_mesh_utils import point_to_mesh_distance_and_face_uvs
    RV = ref.template_vertices.detach().double().cpu().numpy()
    RF = ref.faces.cpu().numpy()
    LV = lod.template_vertices.detach().double().cpu().numpy()
    LF = lod.faces.cpu().numpy()
    hm = faceless.lod_head_vertex_mask(ref, lod)
    topo = faceless.CapTopology(LF, hm)
    drop = hm[LF].all(axis=1)
    # a full vertex is in the head when its closest LOD face is one the spike dropped
    _, fid, _ = point_to_mesh_distance_and_face_uvs(
        torch.tensor(RV, dtype=torch.float32), torch.tensor(LV, dtype=torch.float32),
        torch.tensor(LF, dtype=torch.int64), 1000.0)
    inhead = drop[fid.cpu().numpy()]
    # ... and clearly ABOVE the LOD's neck loop, so the band that joins the two
    # never folds (the full mesh is coarse at the back of the skull, and a
    # face straddling the loop there put the head's edge below it)
    inhead &= above_loop(RV, LV[topo.keep_old[topo.loop]], LOOP_MARGIN)
    cav = get_face_segmentation_mask(ref, CAVITY_LABELS).cpu().numpy()
    F = RF[inhead[RF].all(axis=1) & ~cav]
    comps = face_components(F)
    F = F[comps == np.bincount(comps).argmax()]
    loops = boundary_loops(F)
    neck, holes = loops[0], loops[1:]
    assert len(holes) == 3, [len(l) for l in loops]
    fills = [zip_hole(L, RV[L]) for L in holes]
    Fc = np.concatenate([F] + fills)
    rep = manifold_report(Fc)
    assert rep["edge_use_hist"][2:] and len(rep["edge_use_hist"]) == 3 and rep["directed_duplicates"] == 0, rep
    info = {"head_faces": int(len(F)), "neck_loop": int(len(neck)),
            "holes_zipped": [int(len(h)) for h in holes], "fill_faces": int(sum(len(f) for f in fills)),
            "landmarks": landmarks(RV, np.unique(F), holes),
            "mouth_seam": [[round(float(x), 6) for x in RV[i]]
                           for i in min(holes, key=lambda h: abs(RV[h].mean(axis=0)[0]))]}
    return Fc, neck, topo, info


LOOP_MARGIN = 0.008      # the head's edge sits at least this far above the LOD neck loop


def above_loop(P, loopP, margin):
    """True where P lies more than `margin` above the closed loop `loopP`
    (measured along the loop plane's normal, pointing to the crown, against
    the loop's own height at the same azimuth)."""
    c = loopP.mean(axis=0)
    _, _, vt = np.linalg.svd(loopP - c)
    ax = vt[2] * np.sign(vt[2][2])            # Anny is Z-up: the crown side
    u = vt[0]
    v = np.cross(ax, u)
    az = lambda Q: np.arctan2((Q - c) @ v, (Q - c) @ u)
    la, lh = az(loopP), (loopP - c) @ ax
    o = np.argsort(la)
    la, lh = la[o], lh[o]
    la = np.r_[la[-1] - 2 * np.pi, la, la[0] + 2 * np.pi]
    lh = np.r_[lh[-1], lh, lh[0]]
    return (P - c) @ ax > np.interp(az(P), la, lh) + margin


def face_components(F):
    import scipy.sparse as sp
    import scipy.sparse.csgraph as cg
    e = edges_of(F)
    fidx = np.tile(np.arange(len(F)), 3)
    key = np.sort(e, axis=1)
    kk = key[:, 0] * 10_000_000 + key[:, 1]
    o = np.argsort(kk, kind="stable")
    same = np.nonzero(kk[o][1:] == kk[o][:-1])[0]
    A = sp.coo_matrix((np.ones(len(same)), (fidx[o][same], fidx[o][same + 1])), shape=(len(F), len(F)))
    return cg.connected_components(A, directed=False)[1]


def landmarks(RV, head_v, holes):
    """Face landmarks on the neutral template (Anny frame: x = the figure's
    left, -y = forward, z = up), from the zipped openings and the midline."""
    cen = [RV[h].mean(axis=0) for h in holes]
    mouth = min(cen, key=lambda c: abs(c[0]))
    eyes = [c for c in cen if c is not mouth]
    eye = np.mean([[abs(c[0]), c[1], c[2]] for c in eyes], axis=0)
    P = RV[head_v]
    front = P[:, 1] < -0.09
    mid = P[front & (np.abs(P[:, 0]) < 0.004)]
    seg = mid[(mid[:, 2] > mouth[2]) & (mid[:, 2] < eye[2])]
    tip = seg[np.argmin(seg[:, 1])]
    seg2 = mid[(mid[:, 2] > mouth[2] + 0.005) & (mid[:, 2] < tip[2])]
    sub = seg2[np.argmax(seg2[:, 1])]
    # the mentolabial sulcus: the deepest midline point just under the lower lip
    # (the neutral chin barely projects, so search only the lip's own depth)
    seg3 = mid[(mid[:, 2] < mouth[2] - 0.008) & (mid[:, 2] > mouth[2] - 0.025)]
    sulcus = seg3[np.argmax(seg3[:, 1])]
    r = lambda v: [round(float(x), 5) for x in v]
    return {"eye": r(eye), "mouth": r(mouth), "nose_tip": r(tip), "subnasale": r(sub),
            "sulcus": r(sulcus), "mouth_half_width": round(float(max(np.abs(RV[h][:, 0]).max()
                                                                         for h in holes if RV[h].mean(0)[0] == mouth[0])), 5)}


# ---------------------------------------------------------------------------
# face regions: unions of super-ellipses in the frontal chart (x, z) of the
# neutral template, on its front half (y < -0.09: in front of the ears; the
# nose's sides, the nostrils and the lip seam face sideways or down, so a
# test on the normal would leave them out -- the first try did, and kept a
# nose and a mouth in the "blank" face). Template metres, set from the
# landmarks above.
# ---------------------------------------------------------------------------
def _shape_value(P, cx, cz, a, b, p=2.0):
    return np.abs((P[:, 0] - cx) / a) ** p + np.abs((P[:, 2] - cz) / b) ** p


def region_shapes(lm, which):
    """(cx, cz, a, b, p) per shape. 'blank': both eye-and-brow ovals, the
    nose, and the muzzle (upper lip to the chin's crease, out past the mouth
    corners and over the folds beside them). 'eyes': the lids and sockets
    alone, under the brow ridge and beside the nose's bridge."""
    eye, sub, sul = (np.array(lm[k]) for k in ("eye", "subnasale", "sulcus"))
    ex, ez = eye[0], eye[2]
    if which == "eyes":
        return [(s * ex, ez - 0.001, 0.022, 0.0115, 2.0) for s in (1, -1)]
    shapes = [(s * ex, ez + 0.005, 0.027, 0.022, 2.0) for s in (1, -1)]
    nose_top, nose_bot = ez + 0.004, sub[2] - 0.003
    shapes.append((0.0, 0.5 * (nose_top + nose_bot), 0.021, 0.5 * (nose_top - nose_bot), 3.0))
    shapes.append((0.0, 0.5 * (sub[2] + sul[2]), lm["mouth_half_width"] + 0.014,
                   0.5 * (sub[2] - sul[2]) + 0.002, 3.0))
    return shapes


def face_region_values(P, N, lm, which, grow=1.0):
    """min over the region's shapes of the shape value (< 1 = inside), +inf
    off the front of the head. `N` is unused (kept for the call sites)."""
    val = np.min([_shape_value(P, cx, cz, a * grow, b * grow, pw)
                  for cx, cz, a, b, pw in region_shapes(lm, which)], axis=0)
    return np.where(P[:, 1] < -0.09, val, np.inf)


def density_classes(mags, used, P, N, lm):
    """3: brows, nose, lips (kept in the 'nose_mouth' face, so finest);
    2: chin, jaw, cheeks and the eyes (smoothed in both faces); 1: ears;
    0: skull."""
    g = lambda k, t: mags[k][used] > t
    feat = (face_region_values(P, N, lm, "blank", grow=1.25) < 1) & ~(face_region_values(P, N, lm, "eyes") < 1)
    face = g("chin", 0.003) | g("cheek", 0.001) | (face_region_values(P, N, lm, "eyes", grow=1.2) < 1)
    ear = g("ear", 0.002)
    return np.where(feat, 3, np.where(face, 2, np.where(ear, 1, 0)))


def vertex_normals(V, F):
    n = np.zeros_like(V)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def _blender_decimate(V, F, w, ratio, tag):
    src = CACHE / f"dec_in_{tag}.npz"
    dst = CACHE / f"dec_out_{tag}.npz"
    np.savez(src, V=V, F=F, w=w, ratio=ratio, factor=1.0, sym=1, invert=0)
    r = subprocess.run([BLENDER, "-b", "--factory-startup", "-P", str(HERE / "blender_decimate.py"),
                        "--", str(src), str(dst)], capture_output=True, text=True, timeout=600)
    if "DECIMATED" not in r.stdout:
        raise SystemExit(r.stdout[-2000:] + r.stderr[-2000:])
    o = np.load(dst)
    return o["V"].astype(np.float64), o["F"].astype(np.int64)


def decimate_head(Vh, Fh, cls):
    """Four masked quadric-collapse passes (Blender's Decimate modifier: a
    vertex whose group weight is 0 is never collapsed, so each pass touches one
    class). Returns (V, F, class per new vertex, report)."""
    import scipy.spatial as ssp
    tree = ssp.cKDTree(Vh)
    A = 0.5 * np.linalg.norm(np.cross(Vh[Fh[:, 1]] - Vh[Fh[:, 0]], Vh[Fh[:, 2]] - Vh[Fh[:, 0]]), axis=1)
    va = np.zeros(len(Vh))
    for k in range(3):
        np.add.at(va, Fh[:, k], A / 3)
    V, F, c = Vh.copy(), Fh.copy(), cls.copy()
    report = []
    for k in PASS_ORDER:
        area = va[cls == k].sum()
        want = int(round(area / (0.866 * CLASS_EDGE[k] ** 2)))
        have = int((c == k).sum())
        if have <= want:
            continue
        ratio = max(0.02, (len(F) - 2.0 * (have - want)) / len(F))
        V, F = _blender_decimate(V, F, (c == k).astype(float), ratio, f"c{k}")
        c = cls[tree.query(V)[1]]
        report.append({"class": CLASS_NAME[k], "area_cm2": round(area * 1e4, 1), "target_v": want,
                       "got_v": int((c == k).sum()), "total_v": int(len(V))})
    return V, F, c, report


def project(points, V, F):
    """Closest point on (V, F) for each point -> (vertex triples, barycentric weights)."""
    from anny.utils.warp_mesh_utils import point_to_mesh_distance_and_face_uvs
    d, fid, uv = point_to_mesh_distance_and_face_uvs(
        torch.tensor(points, dtype=torch.float32), torch.tensor(V, dtype=torch.float32),
        torch.tensor(F, dtype=torch.int64), 1000.0)
    fid = fid.cpu().numpy()
    uv = uv.double().cpu().numpy()
    tri = F[fid]
    bary = np.c_[uv[:, 0], uv[:, 1], 1.0 - uv[:, 0] - uv[:, 1]]
    return tri, bary, d.cpu().numpy()


def zip_band(L_pts, L_idx, B_pts, B_idx):
    """Triangle band between two closed loops round the neck (both given in
    the SAME rotational sense). Zipped by normalised arc length from the pair
    of vertices closest in azimuth. Winding is fixed by the caller."""
    c = L_pts.mean(axis=0)
    # neck axis: the loop's plane normal
    _, _, vt = np.linalg.svd(L_pts - c)
    ax = vt[2]
    u = vt[0]
    v = np.cross(ax, u)

    def az(P):
        return np.arctan2((P - c) @ v, (P - c) @ u)

    def sense(P):
        x, y = (P - c) @ u, (P - c) @ v
        return np.sign(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))

    if sense(L_pts) != sense(B_pts):
        B_pts, B_idx = B_pts[::-1], B_idx[::-1]
    j0 =int(np.argmin(np.abs(np.angle(np.exp(1j * (az(B_pts) - az(L_pts[:1])))))))
    B_idx = np.roll(B_idx, -j0)
    B_pts = np.roll(B_pts, -j0, axis=0)

    # greedy shortest diagonal (the classic loft rule): advance along whichever
    # loop gives the shorter new edge -- it cannot twist the way an arc-length
    # zip can when one loop is jagged and the other smooth
    nL, nB = len(L_idx), len(B_idx)
    tris, i, j = [], 0, 0
    while i < nL or j < nB:
        adv_L = j == nB or (i < nL and np.linalg.norm(L_pts[(i + 1) % nL] - B_pts[j % nB])
                              <= np.linalg.norm(L_pts[i % nL] - B_pts[(j + 1) % nB]))
        if adv_L:
            tris.append((L_idx[i % nL], L_idx[(i + 1) % nL], B_idx[j % nB]))
            i += 1
        else:
            tris.append((L_idx[i % nL], B_idx[(j + 1) % nB], B_idx[j % nB]))
            j += 1
    return np.array(tris)


def build_topology(force=False):
    """The hybrid mesh, in Anny's template space. Returns a dict:
      faces       (M,3) int   triangles of the hybrid
      n_body      int         vertices 0..n_body-1 are LOD vertices lod_index[i]
      lod_index   (n_body,)   their LOD vertex indices
      head_tri    (n_head,3)  full-mesh vertex indices of each head vertex's triangle
      head_bary   (n_head,3)  barycentric weights
      head_class  (n_head,)   density class (0 skull, 1 ears, 2 chin/jaw/cheeks, 3 features)
      template    (N,3)       the hybrid's template vertices (Anny frame)
      report      dict
    """
    path = CACHE / "hybrid_topology.npz"
    if path.exists() and not force:
        z = np.load(path, allow_pickle=False)
        d = {k: z[k] for k in z.files if k != "report"}
        d["report"] = json.loads(str(z["report"]))
        d["n_body"] = int(d["n_body"])
        return d
    ref, lod = load_models()
    RV = ref.template_vertices.detach().double().cpu().numpy()
    LV = lod.template_vertices.detach().double().cpu().numpy()
    Fc, neck, topo, info = full_head_surface(ref, lod)
    used = np.unique(Fc)
    remap = -np.ones(len(RV), np.int64)
    remap[used] = np.arange(len(used))
    Vh, Fh = RV[used], remap[Fc]
    mags = target_magnitudes(ref, ["eye", "eyebrows", "nose", "mouth", "chin", "cheek", "ear"])
    lm = info["landmarks"]
    cls = density_classes(mags, used, Vh, vertex_normals(Vh, Fh), lm)
    Vd, Fd, cd, dec_report = decimate_head(Vh, Fh, cls)
    tri, bary, dist = project(Vd, Vh, Fh)
    head_tri = used[tri]
    head_P = (bary[:, :, None] * RV[head_tri]).sum(axis=1)

    # assemble: LOD body vertices first (spike order), then the head
    nb = len(topo.keep_old)
    body_V = LV[topo.keep_old]
    faces_body = topo.body_faces
    faces_head = Fd + nb
    loops = boundary_loops(Fd)
    assert len(loops) == 1, [len(l) for l in loops]
    B = loops[0] + nb                     # head edge, in the head faces' direction
    L = topo.loop                         # LOD neck loop, in the body faces' direction
    V = np.vstack([body_V, head_P])
    # both loops are traversed against their own faces by the band; the body
    # and the head sit on opposite sides of the band, so reversing one of them
    # puts the two in the same rotational sense.
    Lr = L[::-1]
    band = zip_band(V[Lr], Lr, V[B], B)
    F = np.vstack([faces_body, faces_head, band])
    rep = manifold_report(F)
    if rep["directed_duplicates"]:
        band = band[:, ::-1]
        F = np.vstack([faces_body, faces_head, band])
        rep = manifold_report(F)
    assert rep["edge_use_hist"] == [0, 0, rep["edge_use_hist"][2]] and rep["directed_duplicates"] == 0, rep
    report = {"full_head": info, "decimation": dec_report,
              "projection_max_mm": round(float(dist.max()) * 1000, 3),
              "n_body": int(nb), "n_head": int(len(Vd)), "band_triangles": int(len(band)),
              "head_edge_loop": int(len(B)), "lod_neck_loop": int(len(L)),
              "vertices": int(len(V)), "triangles": int(len(F)), "manifold": rep}
    np.savez(path, faces=F, n_body=nb, lod_index=topo.keep_old, head_tri=head_tri, head_bary=bary,
             head_class=cd, template=V, report=json.dumps(report))
    return build_topology()


if __name__ == "__main__":
    d = build_topology(force="--force" in sys.argv)
    print(json.dumps(d["report"], indent=1))
