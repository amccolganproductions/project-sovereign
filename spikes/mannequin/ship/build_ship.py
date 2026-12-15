"""The ship mesh: ONE fixed topology of ~8,000 triangles and ONE sparse linear
operator M (rows sum to 1) with

    ship_vertices = M @ full_mesh_vertices          (Anny's full mesh, 13,718 v)

for ANY body Anny makes, so garments and blendshapes follow every body later.

How it is built (once, on Anny's neutral body: gender 0.5, average everything):

  1. SKIN. The full mesh is four pieces: the skin and, inside the head, two
     eyeballs and a tongue (connected components; no teeth, no lashes). The
     skin itself carries three pockets (the eye sockets and the mouth, Anny's
     segmentation labels); they are dropped and the three openings they leave
     are zipped shut (studio/hybrid.py::zip_hole). One closed surface.
  2. FACE OPERATOR (Op, skin -> skin, linear, rows sum to 1), on the FULL
     resolution skin so the decimation below sees the finished face:
       * ears: restricted Laplacian smoothing (simplified, kept);
       * eyes: studio/face_ops.py's 'nose_mouth' idea -- the lids and sockets
         replaced by a bi-harmonic fill held by the skin round them (brows,
         nose, cheeks untouched);
       * lips: the inner lip roll (found GEOMETRICALLY: the rings of the zipped
         mouth opening whose normals still face backwards) replaced by a
         bi-harmonic fill, so the lips meet in a soft sealed line and no
         folded-in rim survives to erupt on another body.
  3. DECIMATION. Blender's quadric collapse in masked passes, one density
     class per pass (coarsest first): face features finest; then the face,
     hands, neck, chest and bust, shoulders; shins, back and thighs coarsest.
  4. PROJECTION. Every decimated vertex is projected back onto the operated
     neutral skin: a fixed barycentric blend B of three skin vertices
     (the hybrid's method, which is how Anny builds its own LODs).
  5. M = B @ Op, lifted to full-mesh columns. Skin weights = M @ dense full
     weights, relaxed (bodies.relax_weights) and cut to 4 influences.

    python ship/build_ship.py            # build (cached) + verify on every solved body
    python ship/build_ship.py --force    # rebuild the topology
Writes out/ship/ship_op.npz and out/ship/report.json.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

import numpy as np
import scipy.sparse as sp

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(SPIKE / "studio"))
# env first; else the out-of-repo envs folder beside the repo (never one PC's own path)
os.environ.setdefault("ANNY_CACHE_DIR", str(
    pathlib.Path(__file__).resolve().parents[4] / "sovereign-envs" / "anny-cache"))

import torch  # noqa: E402

import common  # noqa: E402
import hybrid  # noqa: E402
import face_ops  # noqa: E402

OUT = SPIKE / "out" / "ship"
WORK = OUT / "work"
WORK.mkdir(parents=True, exist_ok=True)
OP_PATH = OUT / "ship_op.npz"
FIT_PATH = SPIKE / "out" / "shape2" / "fit.npz"

# GLB joint order, as bodies.py: a floor root (no weight) then the 20 Anny bones
GLB_JOINTS = ["root"] + [name for _, name in common.JOINTS]
REGION_NAMES = ["head", "neck", "torso", "arm", "hand", "leg", "foot"]
BONE_REGION = {"hips": "torso", "spine_lower": "torso", "spine_mid": "torso", "chest": "torso",
               "neck": "neck", "head": "head",
               "clavicle.L": "torso", "clavicle.R": "torso",
               "upperarm.L": "arm", "upperarm.R": "arm", "forearm.L": "arm", "forearm.R": "arm",
               "hand.L": "hand", "hand.R": "hand",
               "thigh.L": "leg", "thigh.R": "leg", "shin.L": "leg", "shin.R": "leg",
               "foot.L": "foot", "foot.R": "foot"}

# ---------------------------------------------------------------------------
# density classes: target edge length (m). Passes run coarsest first.
# ---------------------------------------------------------------------------
CLASSES = [  # (name, edge)
    ("shin", 0.040),
    ("back", 0.036),
    ("thigh", 0.034),
    ("forearm", 0.030),
    ("foot", 0.028),
    ("upperarm", 0.029),
    ("hips", 0.024),
    ("belly", 0.021),
    ("shoulder", 0.021),
    ("chest", 0.019),
    ("neck", 0.021),
    ("ears", 0.017),
    ("skull", 0.017),
    ("hand", 0.015),
    ("toes", 0.014),
    ("crotch", 0.014),
    ("face", 0.0095),
    ("features", 0.0072),
]
CLASS_IDX = {n: i for i, (n, _) in enumerate(CLASSES)}

EAR_THRESHOLD = 0.002     # a head vertex is ear if Anny's ear targets move it > 2 mm
EAR_ITERS = 14            # restricted smoothing passes over the ear (full resolution)
LIP_FORWARD = 0.5         # inner lip roll: rings of the mouth opening whose mean forward normal is below this
LIP_SOFTEN_ITERS = 2      # then a light smoothing over the sealed line and one ring round it
TOE_ITERS = 16            # Taubin passes over the toes (rounds them off; linear)
CROTCH_RADIUS = 0.06      # the 'crotch' density class: this far round the lowest midline trunk vertex
TOE_FROM = 0.62           # the toes: this fraction of the foot's length forward (heel = 0, toe tip = 1)
NRM_ITERS_HEAD, NRM_ITERS_BODY = 2, 3   # normal smoothing passes (apply.py), on the full skin
DILATE = 1               # each pass may also collapse this many rings into the neighbouring classes


# ---------------------------------------------------------------------------
# the model and the neutral body
# ---------------------------------------------------------------------------
def load_model():
    import anny
    return anny.Anny(rig=common.rig_config(), topology=common.REF_TOPOLOGY, phenotypes="all",
                     extrapolate_phenotypes=True, local_changes="all")


def neutral_body(model):
    """Anny's neutral adult at gender 0.5 (fit2.neutral_measures' third body), Anny frame."""
    one = torch.ones(1)
    kw = dict(gender=one * 0.5, age=one * 2 / 3, muscle=one * 0.5, weight=one * 0.5, height=one * 0.4,
              proportions=one * 0.3, cupsize=one * 0.5, firmness=one * 0.5,
              african=one / 3, asian=one / 3, caucasian=one / 3)
    with torch.no_grad():
        rm = model.get_rest_model(model.get_phenotype_blendshape_coefficients(**kw, local_changes={}))
    return rm["rest_vertices"][0].double().cpu().numpy()


def dense_weights(model):
    """(n_full, 21) skin weights in GLB joint order (column 0 = floor root, empty)."""
    vbi = model.vertex_bone_indices.cpu().numpy()
    vbw = model.vertex_bone_weights.cpu().numpy().astype(np.float64)
    labels = model.bone_labels
    n = vbi.shape[0]
    da = np.zeros((n, len(labels)))
    np.add.at(da, (np.repeat(np.arange(n), vbi.shape[1]), vbi.ravel()), vbw.ravel())
    out = np.zeros((n, len(GLB_JOINTS)))
    idx = {l: i for i, l in enumerate(labels)}
    for k, (a, _) in enumerate(common.JOINTS):
        out[:, k + 1] = da[:, idx[a]]
    return out


# ---------------------------------------------------------------------------
# 1. the skin
# ---------------------------------------------------------------------------
def skin_faces(model, V):
    from anny.face_segmentation import get_face_segmentation_mask
    F = model.faces.cpu().numpy().astype(np.int64)
    comps = hybrid.face_components(F)
    cnt = np.bincount(comps)
    main = comps == cnt.argmax()
    cav = get_face_segmentation_mask(model, hybrid.CAVITY_LABELS).cpu().numpy()
    S0 = F[main & ~cav]
    # the eye sockets and the mouth pocket hang off the skin: keep the biggest piece
    c2 = hybrid.face_components(S0)
    S0 = S0[c2 == np.bincount(c2).argmax()]
    holes = hybrid.boundary_loops(S0)
    assert len(holes) == 3, [len(h) for h in holes]
    zips = [hybrid.zip_hole(L, V[L]) for L in holes]
    S = np.concatenate([S0] + zips)
    rep = hybrid.manifold_report(S)
    assert len(rep["edge_use_hist"]) == 3 and rep["directed_duplicates"] == 0, rep
    info = {"components": sorted(cnt.tolist(), reverse=True),
            "dropped_pieces": "two eyeballs (140 t each) and the tongue (448 t); eye-socket and mouth "
                              "pockets (segmentation labels) cut off the skin",
            "skin_faces_before_zip": int(len(S0)), "holes_zipped": [int(len(h)) for h in holes]}
    return S, holes, info


def adjacency(F, n):
    e = hybrid.edges_of(F)
    A = sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n)).tocsr()
    return ((A + A.T) > 0).astype(np.float64).tocsr()


def rings_from(A, seed, k):
    """List of k vertex rings (bool masks) out from `seed` (bool mask, ring 0)."""
    out = [seed.copy()]
    seen = seed.copy()
    for _ in range(k - 1):
        nxt = (A @ out[-1].astype(float) > 0) & ~seen
        seen |= nxt
        out.append(nxt)
    return out


def dilate(A, m, k=1):
    m = m.copy()
    for _ in range(k):
        m |= (A @ m.astype(float)) > 0
    return m


# ---------------------------------------------------------------------------
# 2. the face operator (on the compact skin)
# ---------------------------------------------------------------------------
def taubin(F, n, region, iters, lam=0.5, mu=-0.53):
    """Taubin lambda/mu smoothing restricted to `region` (everything else held):
    removes small detail without shrinking the form. Linear, rows sum to 1."""
    Wu = face_ops.uniform_weights(F, n)
    avg = sp.diags(1.0 / np.maximum(np.asarray(Wu.sum(axis=1)).ravel(), 1)) @ Wu
    msk = sp.diags(region.astype(float))
    I = sp.identity(n, format="csr")
    step = ((I + mu * msk @ (avg - I)) @ (I + lam * msk @ (avg - I))).tocsr()
    S = I
    for _ in range(iters):
        S = (step @ S).tocsr()
    S.data[np.abs(S.data) < 1e-10] = 0
    S.eliminate_zeros()
    return S


def face_operator(Vc, Sc, holes_c, head, ear, A, toes=None):
    """Returns (Op, regions, landmarks)."""
    n = len(Vc)
    N = hybrid.vertex_normals(Vc, Sc)
    lm = hybrid.landmarks(Vc, np.nonzero(head)[0], holes_c)
    eyes = face_ops.close_region(Sc, head & (hybrid.face_region_values(Vc, N, lm, "eyes") < 1), head)
    # the lid rims and the zipped seam must be inside the fill (they fold inward)
    for h in holes_c:
        if abs(Vc[h][:, 0].mean()) > 0.01:
            assert eyes[h].all(), "an eye opening is not inside the eye fill"
    # inner lip roll: rings round the mouth opening that still face backwards
    mouth = min(holes_c, key=lambda h: abs(Vc[h][:, 0].mean()))
    seed = np.zeros(n, bool)
    seed[mouth] = True
    lips = np.zeros(n, bool)
    lip_rings = 0
    for r in rings_from(A, seed, 8):
        if (-N[r, 1]).mean() >= LIP_FORWARD:      # Anny faces -y
            break
        lips |= r
        lip_rings += 1
    ear = ear & ~eyes & ~lips
    E = face_ops.smoothing(Sc, n, ear, EAR_ITERS)
    Fe = face_ops.fill_operator(Vc, Sc, eyes)
    Fl = face_ops.fill_operator(Vc, Sc, lips)
    soft = dilate(A, lips, 1)
    Ls = face_ops.smoothing(Sc, n, soft, LIP_SOFTEN_ITERS)
    Op = (Ls @ Fl @ Fe @ E).tocsr()
    if toes is not None:
        # the toes: individual toes decimated to a few triangles were the only
        # flipped faces in the first build. Tried and dropped: 25 Taubin passes
        # (the gaps between toes stay open) and a convex-hull shrink-wrap fill
        # (it overshoots into a fin at the big toe). Kept: a light Taubin pass
        # to round the toes off, and a finer density class ('toes') so they
        # are modelled, not crushed.
        Op = (taubin(Sc, n, toes, TOE_ITERS) @ Op).tocsr()
        regions_extra = {"toe_smooth": int(toes.sum())}
    else:
        regions_extra = {}
    Op.data[np.abs(Op.data) < 1e-10] = 0
    Op.eliminate_zeros()
    rs = np.asarray(Op.sum(axis=1)).ravel()
    assert np.abs(rs - 1).max() < 1e-6, np.abs(rs - 1).max()
    return Op, {"eyes": eyes, "lips": lips, "ear": ear, "lip_rings": lip_rings, **regions_extra}, lm


# ---------------------------------------------------------------------------
# 3. density classes and the decimation
# ---------------------------------------------------------------------------
def density_classes(Vc, Sc, dom, mags_c, lm, A, toes):
    """Per compact skin vertex, an index into CLASSES."""
    N = hybrid.vertex_normals(Vc, Sc)
    name = np.array(GLB_JOINTS)[dom]
    stem = np.array([s.split(".")[0] for s in name])
    cls = np.full(len(Vc), -1)
    back = N[:, 1] > 0.35                          # Anny faces -y: +y normal = the back
    put = lambda m, c: np.copyto(cls, CLASS_IDX[c], where=m & (cls < 0))
    head = stem == "head"
    # the head: the hybrid's four classes (features / face / ears / skull)
    used = np.arange(len(Vc))
    hc = hybrid.density_classes(mags_c, used, Vc, N, lm)
    put(head & (hc == 3), "features")
    put(head & (hc == 2), "face")
    put(head & (hc == 1), "ears")
    put(head, "skull")
    put(stem == "neck", "neck")
    put(stem == "hand", "hand")
    put(toes, "toes")
    # the crotch: the tightest fold on the trunk; at 21-34 mm it crossed itself
    # on short and heavy bodies. The lowest midline trunk vertex is its centre.
    mid = (np.abs(Vc[:, 0]) < 0.003) & np.isin(stem, ["hips", "spine_lower", "thigh"])
    c = Vc[mid][np.argmin(Vc[mid, 2])]
    put(np.linalg.norm(Vc - c, axis=1) < CROTCH_RADIUS, "crotch")
    put(stem == "foot", "foot")
    put(stem == "shin", "shin")
    put(stem == "thigh", "thigh")
    put(stem == "forearm", "forearm")
    put(stem == "upperarm", "upperarm")
    put(stem == "clavicle", "shoulder")
    put(np.isin(stem, ["chest", "spine_mid", "spine_lower"]) & back, "back")
    put(np.isin(stem, ["chest", "spine_mid"]), "chest")
    put(stem == "spine_lower", "belly")
    put(stem == "hips", "hips")
    assert (cls >= 0).all(), np.unique(name[cls < 0])
    # a fine class wins its one-ring border (its own seam is then fine, not coarse)
    order = np.argsort([e for _, e in CLASSES])          # finest first
    out = cls.copy()
    for k in order[::-1]:                                 # coarsest first, finer overwrite
        m = dilate(A, cls == k, 1) & (np.array([CLASSES[c][1] for c in cls]) >= CLASSES[k][1])
        out[m] = k
    return out


def vertex_area(V, F):
    a = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    va = np.zeros(len(V))
    for k in range(3):
        np.add.at(va, F[:, k], a / 3)
    return va


def blender_decimate(V, F, w, ratio, tag):
    src = WORK / f"dec_in_{tag}.npz"
    dst = WORK / f"dec_out_{tag}.npz"
    np.savez(src, V=V, F=F, w=w, ratio=ratio, factor=1.0, sym=1, invert=0)
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P", str(SPIKE / "studio" / "blender_decimate.py"),
                        "--", str(src), str(dst)], capture_output=True, text=True, timeout=900)
    if "DECIMATED" not in r.stdout:
        raise SystemExit(r.stdout[-2000:] + r.stderr[-2000:])
    o = np.load(dst)
    return o["V"].astype(np.float64), o["F"].astype(np.int64)


def decimate(Vop, Sc, cls):
    import scipy.spatial as ssp
    tree = ssp.cKDTree(Vop)
    va = vertex_area(Vop, Sc)
    V, F, c = Vop.copy(), Sc.copy(), cls.copy()
    rep = []
    order = sorted(range(len(CLASSES)), key=lambda k: -CLASSES[k][1])
    for k in order:
        name, edge = CLASSES[k]
        area = va[cls == k].sum()
        want = int(round(area / (0.866 * edge ** 2)))
        have = int((c == k).sum())
        row = {"class": name, "edge_mm": edge * 1000, "area_cm2": round(area * 1e4, 1),
               "full_v": int((cls == k).sum()), "target_v": want}
        if have > want:
            Ad = adjacency(F, len(V))
            w = dilate(Ad, c == k, DILATE).astype(float)
            ratio = max(0.02, (len(F) - 2.0 * (have - want)) / len(F))
            V, F = blender_decimate(V, F, w, ratio, f"c{k}")
            c = cls[tree.query(V)[1]]
        row.update(got_v=int((c == k).sum()), total_v=int(len(V)), total_t=int(len(F)))
        rep.append(row)
        print(f"  pass {name:9s} edge {edge*1000:4.1f} mm  area {area*1e4:7.1f} cm2  "
              f"full {row['full_v']:5d} -> target {want:5d} got {row['got_v']:5d}   total {len(V)} v / {len(F)} t",
              flush=True)
    return V, F, c, rep


# ---------------------------------------------------------------------------
# 4. projection
# ---------------------------------------------------------------------------
def project(P, V, F, part_P, part_F):
    """Closest point of each P on (V, F), restricted to faces of the same part
    (left hand, right hand, the rest) so a finger never snaps to its neighbour's
    hand... and the hands never snap to the thigh."""
    tri = np.zeros((len(P), 3), np.int64)
    bary = np.zeros((len(P), 3))
    dist = np.zeros(len(P))
    for p in np.unique(part_P):
        mp = part_P == p
        sub = F[part_F == p]
        t, b, d = hybrid.project(P[mp], V, sub)
        tri[mp], bary[mp], dist[mp] = t, b, d
    return tri, bary, dist


def parts_of(name_per_vertex):
    """0 = body, 1 = left hand + forearm tip, 2 = right hand."""
    out = np.zeros(len(name_per_vertex), np.int64)
    out[name_per_vertex == "hand.L"] = 1
    out[name_per_vertex == "hand.R"] = 2
    return out


# ---------------------------------------------------------------------------
# 5. the whole build
# ---------------------------------------------------------------------------
def top4(dense):
    order = np.argsort(-dense, axis=1)[:, :4]
    w = np.take_along_axis(dense, order, axis=1)
    w[w < 1e-4] = 0.0
    w /= w.sum(axis=1, keepdims=True)
    order = np.where(w > 0, order, 0)
    return order, w


def build(force=False):
    if OP_PATH.exists() and not force:
        return
    t0 = time.perf_counter()
    import bodies  # relax_weights (same relaxation as the September bake)
    model = load_model()
    V = neutral_body(model)
    nfull = len(V)
    S, holes, skin_info = skin_faces(model, V)
    used = np.unique(S)
    remap = -np.ones(nfull, np.int64)
    remap[used] = np.arange(len(used))
    Sc = remap[S]
    Vc = V[used]
    holes_c = [remap[h] for h in holes]
    n = len(Vc)
    A = adjacency(Sc, n)
    Wfull = dense_weights(model)
    dom = Wfull[used].argmax(axis=1)
    names = np.array(GLB_JOINTS)[dom]
    head = names == "head"
    mags = hybrid.target_magnitudes(model, ["eye", "eyebrows", "nose", "mouth", "chin", "cheek", "ear"])
    mags_c = {k: v[used] for k, v in mags.items()}
    ear = head & (mags_c["ear"] > EAR_THRESHOLD)
    print(f"skin: {n} v / {len(Sc)} t (full mesh {nfull} v)", flush=True)

    toes = np.zeros(n, bool)
    for side in ("foot.L", "foot.R"):
        m = names == side
        y = Vc[m, 1]
        t = (y.max() - y) / (y.max() - y.min())      # Anny faces -y: 0 at the heel, 1 at the toe tip
        toes[np.nonzero(m)[0][t > TOE_FROM]] = True
    Op, regions, lm = face_operator(Vc, Sc, holes_c, head, ear, A, toes)
    Vop = Op @ Vc
    print(f"face operator: eyes {regions['eyes'].sum()} v, inner lips {regions['lips'].sum()} v "
          f"({regions['lip_rings']} rings), ears {regions['ear'].sum()} v; nnz {Op.nnz}", flush=True)

    cls = density_classes(Vop, Sc, dom, mags_c, lm, A, toes)
    Vd, Fd, cd, dec_rep = decimate(Vop, Sc, cls)
    rep_m = hybrid.manifold_report(Fd)
    assert len(rep_m["edge_use_hist"]) == 3 and rep_m["directed_duplicates"] == 0, rep_m
    assert len(hybrid.boundary_loops(Fd)) == 0
    assert np.unique(Fd).size == len(Vd), "decimation left loose vertices"

    # projection, restricted by part
    import scipy.spatial as ssp
    near = ssp.cKDTree(Vop).query(Vd)[1]
    part_d = parts_of(names[near])
    part_f = parts_of(names[Sc].T[0])            # a face's part = its first vertex's
    tri, bary, dist = project(Vd, Vop, Sc, part_d, part_f)
    ns = len(Vd)
    B = sp.coo_matrix((bary.ravel(), (np.repeat(np.arange(ns), 3), tri.ravel())), shape=(ns, n)).tocsr()
    Vs = B @ Vop
    M = (B @ Op).tocsr()
    M.data[np.abs(M.data) < 1e-10] = 0
    M.eliminate_zeros()
    rs = np.asarray(M.sum(axis=1)).ravel()
    assert np.abs(rs - 1).max() < 1e-6
    # lift columns to the full mesh
    Mf = M.tocoo()
    Mfull = sp.coo_matrix((Mf.data, (Mf.row, used[Mf.col])), shape=(ns, nfull)).tocsr()
    assert np.abs(Mfull @ V - Vs).max() < 1e-7, np.abs(Mfull @ V - Vs).max()

    # skin weights: M @ dense, relaxed (as bodies.py), top-4
    dense = Mfull @ Wfull
    dense = bodies.relax_weights(dense, Fd, iters=bodies.WEIGHT_RELAX_ITERS)
    jidx, jw = top4(dense)
    region_of_joint = np.array([REGION_NAMES.index(BONE_REGION[j]) if j in BONE_REGION else 2
                                for j in GLB_JOINTS])
    region = region_of_joint[(Mfull @ Wfull).argmax(axis=1)]

    # per-vertex smoothing iterations for the normals: few on the head (keeps the
    # nose and the brow crisp), more elsewhere (hides navel and nipple detail)
    nrm_iters = np.where(head, NRM_ITERS_HEAD, NRM_ITERS_BODY)

    counts = {}
    for r, nm in enumerate(REGION_NAMES):
        fv = (region[Fd] == r)
        counts[nm] = {"vertices": int((region == r).sum()), "triangles": int((fv.sum(axis=1) >= 2).sum())}
    report = {
        "vertices": int(ns), "triangles": int(len(Fd)), "per_region": counts,
        "skin": skin_info, "skin_compact": {"vertices": int(n), "triangles": int(len(Sc))},
        "face_operator": {"eyes_v": int(regions["eyes"].sum()), "inner_lip_v": int(regions["lips"].sum()),
                          "inner_lip_rings": int(regions["lip_rings"]), "ear_v": int(regions["ear"].sum()),
                          "toe_smooth_v": regions.get("toe_smooth"),
                          "nnz": int(Op.nnz)},
        "landmarks": lm, "decimation": dec_rep,
        "projection_mm": {"max": round(float(dist.max()) * 1000, 3), "p99": round(float(np.percentile(dist, 99)) * 1000, 3)},
        "M_nnz": int(Mfull.nnz), "M_row_nnz_max": int(np.diff(Mfull.indptr).max()),
        "M_has_negative": bool((Mfull.data < 0).any()), "M_min": float(Mfull.data.min()),
        "manifold": rep_m, "build_seconds": round(time.perf_counter() - t0, 1),
    }
    Bc, Oc = B.tocoo(), Op.tocoo()
    np.savez_compressed(
        OP_PATH, faces=Fd.astype(np.int32),
        M_row=Mfull.tocoo().row.astype(np.int32), M_col=Mfull.tocoo().col.astype(np.int32),
        M_val=Mfull.tocoo().data, M_shape=np.array([ns, nfull]),
        # M factored: ship = B @ (Op @ full[used]) -- apply.py uses it for the normals
        used=used.astype(np.int32), skin_faces=Sc.astype(np.int32),
        B_row=Bc.row.astype(np.int32), B_col=Bc.col.astype(np.int32), B_val=Bc.data,
        Op_row=Oc.row.astype(np.int32), Op_col=Oc.col.astype(np.int32), Op_val=Oc.data,
        nrm_iters=nrm_iters.astype(np.int32),
        dense=dense, jidx=jidx.astype(np.int32), jw=jw, joint_names=np.array(GLB_JOINTS),
        region=region.astype(np.int8), region_names=np.array(REGION_NAMES),
        density_class=cd.astype(np.int8), class_names=np.array([c for c, _ in CLASSES]),
        template=Vs, report=json.dumps(report))
    (OUT / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("vertices", "triangles", "per_region", "projection_mm",
                                               "M_nnz", "M_has_negative", "build_seconds")}, indent=1))


# ---------------------------------------------------------------------------
# verification on every solved body
# ---------------------------------------------------------------------------
def face_normals(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-15)


def edge_dihedrals(V, F):
    """Angle (deg) between the normals of the two faces of every interior edge."""
    fn = face_normals(V, F)
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    fid = np.tile(np.arange(len(F)), 3)
    key = np.sort(e, axis=1)
    kk = key[:, 0].astype(np.int64) * 10_000_000 + key[:, 1]
    o = np.argsort(kk, kind="stable")
    same = np.nonzero(kk[o][1:] == kk[o][:-1])[0]
    f1, f2 = fid[o][same], fid[o][same + 1]
    d = np.degrees(np.arccos(np.clip((fn[f1] * fn[f2]).sum(1), -1, 1)))
    return d, key[o][same]


def seg_tri(P0, P1, T0, T1, T2, eps=1e-12):
    """Segments P0-P1 vs triangles (T0,T1,T2), vectorised: True where they cross."""
    e1, e2 = T1 - T0, T2 - T0
    d = P1 - P0
    h = np.cross(d, e2)
    a = (e1 * h).sum(1)
    ok = np.abs(a) > eps
    f = np.where(ok, 1.0 / np.where(ok, a, 1), 0)
    s = P0 - T0
    u = f * (s * h).sum(1)
    q = np.cross(s, e1)
    v = f * (d * q).sum(1)
    t = f * (e2 * q).sum(1)
    return ok & (u > 1e-9) & (v > 1e-9) & (u + v < 1 - 1e-9) & (t > 1e-9) & (t < 1 - 1e-9)


def self_intersections(V, F, radius=None):
    """Pairs of triangles sharing no vertex whose surfaces cross. Returns (pairs (k,2))."""
    import scipy.spatial as ssp
    C = V[F].mean(axis=1)
    R = np.linalg.norm(V[F] - C[:, None], axis=2).max(axis=1)
    r = radius if radius is not None else 2 * R.max()
    pairs = ssp.cKDTree(C).query_pairs(r, output_type="ndarray")
    if not len(pairs):
        return pairs
    i, j = pairs[:, 0], pairs[:, 1]
    keep = np.linalg.norm(C[i] - C[j], axis=1) < R[i] + R[j]
    share = (F[i][:, :, None] == F[j][:, None, :]).any(axis=(1, 2))
    pairs = pairs[keep & ~share]
    hit = np.zeros(len(pairs), bool)
    for a_, b_ in ((0, 1), (1, 0)):
        X, Y = F[pairs[:, a_]], F[pairs[:, b_]]
        for k in range(3):
            p0, p1 = V[X[:, k]], V[X[:, (k + 1) % 3]]
            hit |= seg_tri(p0, p1, V[Y[:, 0]], V[Y[:, 1]], V[Y[:, 2]])
    return pairs[hit]


def verify():
    sys.path.insert(0, str(HERE))
    import apply as ship
    z = np.load(FIT_PATH)
    cids, VV, RF = z["cids"], z["V"].astype(np.float64), z["F"]
    F = ship.FACES
    rows = []
    # the neutral's own dihedrals: a fold is a dihedral that GROWS on a body
    d0, _ = edge_dihedrals(ship.TEMPLATE, F)
    for b, cid in enumerate(cids):
        Vf = VV[b]
        V, N = ship.ship_body(Vf)
        fn = face_normals(V, F)
        # the smooth (shipped) normal at each face vs the face's own: a flipped face disagrees
        nf = N[F].mean(axis=1)
        nf /= np.linalg.norm(nf, axis=1, keepdims=True)
        flip = (fn * nf).sum(1)
        d, _ = edge_dihedrals(V, F)
        grow = d - d0
        X = self_intersections(V, F)
        # the same test on the full skin near any ship crossing (is it the body's own?)
        own = 0
        if len(X):
            Vop = ship.operated_skin(Vf)
            SF = ship.SKIN_FACES
            C = V[F[X[:, 0]]].mean(axis=1)
            Cs = Vop[SF].mean(axis=1)
            import scipy.spatial as ssp
            near = np.unique(np.concatenate(ssp.cKDTree(Cs).query_ball_point(C, 0.03)))
            Xf = self_intersections(Vop, SF[near], radius=0.02)
            own = int(len(Xf))
        reg = ship.REGION[F[X[:, 0], 0]] if len(X) else np.array([], int)
        rows.append({"cid": str(cid), "flipped_faces": int((flip < 0).sum()), "min_face_vs_normal": round(float(flip.min()), 3),
                     "dihedral_max": round(float(d.max()), 1), "dihedral_grow_max": round(float(grow.max()), 1),
                     "edges_dihedral_gt_90": int((d > 90).sum()),
                     "self_intersections": int(len(X)), "full_skin_intersections_nearby": own,
                     "intersection_regions": sorted({ship.REGION_NAMES[r] for r in reg})})
        print(f"  {str(cid)[:34]:34s} flips {rows[-1]['flipped_faces']:3d} (min {flip.min():+.2f})  "
              f"dihedral max {d.max():5.1f} grow {grow.max():5.1f} >90:{(d > 90).sum():3d}  "
              f"x-ings {len(X):3d} (full skin nearby {own})  {rows[-1]['intersection_regions']}", flush=True)
    (OUT / "verify.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    build(force="--force" in sys.argv)
    if "--no-verify" not in sys.argv:
        verify()
