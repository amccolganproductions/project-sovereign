"""M1 -- rigged faceless bodies.

    python bodies.py            # solve (cached), bake, export, verify
    python bodies.py --resolve  # force the height/mass solve to re-run

For every soul in picked_souls.json plus one gender-neutral adult (the body
garments are authored on):

  sheet -> Anny phenotype + locals (mapping.py) -> height/mass solve on the full
  mesh (common.Fit) -> the same parameters on the ~2.4k-triangle LOD -> drop the
  head faces, stitch a fitted egg (faceless.py) -> 20-bone rig with Anny's
  shape-stable reference orientations, <= 4 influences -> COLOR_0 (leg fade, AO)
  -> out/body_<cid>.glb, out/body_neutral.glb

Writes the body half of out/souls.json (dress.py adds the outfits in M2) and
out/bodies_cache.npz, which the garment framework reads.
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

import numpy as np
import torch
from scipy.interpolate import PchipInterpolator

import common
from common import C, JOINTS, OUT
import faceless
import glb
from ao import bake_ao

NEUTRAL = {
    "cid": "neutral", "category": "neutral", "name": "Neutral adult",
    "why": "gender 0.5, average everything: the body every garment is authored on",
    "gender": "Neutral", "age": 28, "is_noble": False, "roles": [], "titles": [],
    "physical_traits": [], "pregnant": False, "clothing": "",
    "physique": {"height_cm": 166, "weight_kg": 62, "body_fat": "average",
                 "body_shape": "average", "shoulders": "average", "chest": "average",
                 "arms": "average", "waist": "average", "hips": "average",
                 "legs": "proportionate", "feet": "average", "bust": "modest",
                 "face_shape": "oval"},
    "pheno_override": {"gender": 0.5},
}

# joint table for the GLB: a floor-level `root` (for placing the figure; no
# skin weight) and then the 20 Anny bones under their contract names.
GLB_JOINTS = ["root"] + [name for _, name in JOINTS]


def leg_fade(y, y_hip, y_knee, y_ankle):
    """0 at and above mid-thigh, 1 at the sole, monotone and smooth (PCHIP
    through this body's own joints: mid-thigh 0, knee 0.5, ankle 0.9, sole 1)."""
    y_mid = 0.5 * (y_hip + y_knee)
    xs = [-0.05, 0.0, y_ankle, y_knee, y_mid, y_mid + 0.1]
    vs = [1.0, 1.0, 0.9, 0.5, 0.0, 0.0]
    f = PchipInterpolator(xs, vs, extrapolate=False)
    out = f(np.clip(y, -0.05, y_mid + 0.1))
    return np.clip(np.nan_to_num(out, nan=0.0), 0.0, 1.0)


def top4(dense):
    """(V, J) dense weights -> JOINTS_0/WEIGHTS_0 with at most 4 influences,
    renormalised. Returns (idx (V,4) int, w (V,4) float)."""
    order = np.argsort(-dense, axis=1)[:, :4]
    w = np.take_along_axis(dense, order, axis=1)
    w[w < 1e-4] = 0.0
    w /= w.sum(axis=1, keepdims=True)
    order = np.where(w > 0, order, 0)
    return order, w


# Anny's weights, folded onto 20 bones, change from one bone to the next over a
# single LOD edge ring at the shoulder, so lowering the arm out of the A-pose
# left a step at the deltoid. A few passes of neighbour-averaging widen every
# transition by a few centimetres; rigid regions (a whole hand on `hand`) are
# unchanged because their neighbours agree.
WEIGHT_RELAX_ITERS = 6


def relax_weights(dense, F, frozen=(), iters=6, keep=0.5):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    deg = np.bincount(e.ravel(), minlength=len(dense)).astype(float)
    deg[deg == 0] = 1
    W = dense.copy()
    fixed = W[frozen].copy()
    for _ in range(iters):
        acc = np.zeros_like(W)
        np.add.at(acc, e[:, 0], W[e[:, 1]])
        np.add.at(acc, e[:, 1], W[e[:, 0]])
        W = keep * W + (1 - keep) * acc / deg[:, None]
        W[frozen] = fixed
    return W / W.sum(axis=1, keepdims=True)


def smooth_normals(N, edges, iters=10):
    deg = np.bincount(edges.ravel(), minlength=len(N)).astype(float)
    deg[deg == 0] = 1
    for _ in range(iters):
        acc = np.zeros_like(N)
        np.add.at(acc, edges[:, 0], N[edges[:, 1]])
        np.add.at(acc, edges[:, 1], N[edges[:, 0]])
        N = 0.5 * N + 0.5 * acc / deg[:, None]
        N /= np.linalg.norm(N, axis=1, keepdims=True)
    return N


def solve(records, resolve=False):
    cache = OUT / "solve_cache.pt"
    # shape v2 (shape2/fit2.py): bodies solved to girths, not set from slider tables
    sys.path.insert(0, str(common.HERE / "shape2"))
    import fit2
    import hashlib
    import mapping
    # fit2 AND the tables (mapping) and model builder (common) it reads: a mapping edit must re-solve
    src = hashlib.sha1(b"".join(pathlib.Path(f).read_bytes() for f in (fit2.__file__, mapping.__file__, common.__file__))).hexdigest()
    key = json.dumps(["shape2", src, [[r["cid"], r["physique"], r.get("pheno_override")] for r in records]],
                     sort_keys=True)
    ref = common.build_model(common.REF_TOPOLOGY)
    lod = common.build_model(common.LOD_TOPOLOGY)
    if cache.exists() and not resolve:
        c = torch.load(cache, weights_only=False)
        if c["key"] == key:
            fit = fit2.Fit2.__new__(fit2.Fit2)
            fit.__dict__.update(c["state"])
            print("solve: cached")
            return ref, lod, fit
    t = time.perf_counter()
    fit = fit2.Fit2(ref, records)
    print(f"solve: {len(records)} bodies in {time.perf_counter() - t:.1f}s")
    torch.save({"key": key, "state": fit.__dict__}, cache)
    return ref, lod, fit


def main():
    resolve = "--resolve" in sys.argv
    souls = json.loads((common.HERE / "picked_souls.json").read_text(encoding="utf-8"))
    records = souls + [NEUTRAL]
    ref, lod, fit = solve(records, resolve)
    rows = fit.report_rows()

    with torch.no_grad():
        rm = fit.rest_model(lod)
    RV = rm["rest_vertices"].cpu().numpy().astype(np.float64)
    # smooth normals from the FULL mesh: the LOD sits exactly on the full
    # surface (retopology is barycentric), so the full mesh's normals are the
    # true surface normals at the LOD's vertices. Shading them hides most of the
    # decimation facets (belly, under the bust) without spending a triangle.
    with torch.no_grad():
        ref_rv = fit.rest(ref).cpu().numpy().astype(np.float64)
    RF = ref.faces.cpu().numpy()
    A = ref.template_vertices.detach().float()
    Bt = lod.template_vertices.detach().float().to(A.device)
    lod_to_ref = torch.cdist(Bt, A).argmin(dim=1).cpu().numpy()
    RF_edges = np.unique(np.sort(np.concatenate([RF[:, [0, 1]], RF[:, [1, 2]], RF[:, [2, 0]]]), axis=1), axis=0)
    HEADS = rm["rest_bone_heads"].cpu().numpy().astype(np.float64)
    RREF = lod.reference_bone_orientations.cpu().numpy().astype(np.float64)
    RREST = rm["rest_bone_poses"][..., :3, :3].cpu().numpy().astype(np.float64)
    labels, parents = lod.bone_labels, lod.bone_parents
    assert sorted(labels) == sorted(a for a, _ in JOINTS), labels
    anny_idx = {l: i for i, l in enumerate(labels)}
    # GLB joint k (k >= 1) is Anny bone JOINTS[k-1]
    order = [anny_idx[a] for a, _ in JOINTS]
    glb_parent = [-1]
    for a, _ in JOINTS:
        p = parents[anny_idx[a]]
        glb_parent.append(0 if p < 0 else 1 + [x for x, _ in JOINTS].index(labels[p]))

    # skin weights, Anny bone columns -> GLB joint columns
    vbi = lod.vertex_bone_indices.cpu().numpy()
    vbw = lod.vertex_bone_weights.cpu().numpy().astype(np.float64)
    nV = vbi.shape[0]
    dense_anny = np.zeros((nV, len(labels)))
    np.add.at(dense_anny, (np.repeat(np.arange(nV), vbi.shape[1]), vbi.ravel()), vbw.ravel())
    dense_lod = np.zeros((nV, len(GLB_JOINTS)))
    for k, ai in enumerate(order):
        dense_lod[:, k + 1] = dense_anny[:, ai]

    # the faceless head: topology once
    head_mask = faceless.lod_head_vertex_mask(ref, lod)
    topo = faceless.CapTopology(lod.faces.cpu().numpy(), head_mask)
    F = topo.faces
    print(f"head: dropped {topo.dropped_faces} faces, neck loop of {topo.n0} vertices, "
          f"cap {topo.n_cap_vertices} v / {len(topo.cap_faces)} t -> body {topo.n_vertices} v / {len(F)} t")

    # cap skin weights: ease from the loop's weights to pure head
    J_HEAD = GLB_JOINTS.index("head")
    dense = np.zeros((topo.n_vertices, len(GLB_JOINTS)))
    dense[:len(topo.keep_old)] = dense_lod[topo.keep_old]
    loop_w = dense[topo.loop]
    head_1 = np.zeros(len(GLB_JOINTS)); head_1[J_HEAD] = 1.0
    for r in range(1, len(topo.rings)):
        a = faceless.cap_weight_alpha(topo, r)
        w = faceless._ring_values(topo, loop_w, r)
        dense[topo.rings[r]] = (1 - a) * w + a * head_1
    dense[topo.pole] = head_1
    dense = relax_weights(dense, F, frozen=np.arange(len(topo.keep_old), topo.n_vertices),
                          iters=WEIGHT_RELAX_ITERS)
    jidx, jw = top4(dense)

    # orientation drift: how far each body's own rest frame sits from Anny's
    # shared reference frame (informational: the per-body frames absorb it)
    drift = np.degrees(np.arccos(np.clip(
        (np.einsum("bjik,jik->bj", RREST, RREF) - 1) / 2, -1, 1)))

    bodies = {}
    for b, rec in enumerate(records):
        cid = rec["cid"]
        Vg = common.to_gltf(RV[b])
        Hg = common.to_gltf(HEADS[b])
        hips = Hg[anny_idx["root"]]
        off = np.array([-hips[0], -Vg[:, 1].min(), -hips[2]])
        Vg += off
        Hg += off
        kept = Vg[topo.keep_old]
        V, egg = faceless.build_cap(topo, kept, Vg[head_mask])
        # a light Taubin pass over the cap and the neck ring it joins: evens
        # out the ring spacing without shrinking the egg
        sel = np.zeros(len(V), bool)
        sel[len(topo.keep_old):] = True
        sel[topo.pole] = False
        V = faceless.taubin(V, F, sel, iters=4)
        N = faceless.vertex_normals(V, F)
        # smoothed first: the full mesh also carries navel and nipple detail a
        # mannequin should not show
        n_ref = smooth_normals(faceless.vertex_normals(common.to_gltf(ref_rv[b]), RF), RF_edges,
                               iters=10)[lod_to_ref[topo.keep_old]]
        # body vertices take the full mesh's normal; the loop and the cap keep
        # their own (the face under them is gone), the loop half and half
        blend = np.ones(len(topo.keep_old))
        blend[topo.loop] = 0.5
        nk = N[:len(topo.keep_old)] * (1 - blend[:, None]) + n_ref * blend[:, None]
        N[:len(topo.keep_old)] = nk / np.linalg.norm(nk, axis=1, keepdims=True)
        capsel = np.zeros(len(V), bool)
        capsel[len(topo.keep_old):] = True
        capsel[topo.loop] = True
        folds = faceless.fold_report(V, F, capsel)
        assert folds["edges_not_2"] == 0 and folds["inconsistent_winding"] == 0, folds

        # joints: floor root (identity), then Anny's shared REFERENCE
        # orientation at this body's own joint positions. Measured, not assumed
        # (contract_axes.py): the limbs of all nine bodies lie within ~3 degrees
        # of each other at rest, but Anny's per-body cached frames wobble by up
        # to 18 degrees round them, so one absolute pose table on per-body frames
        # scattered the posed arms by 20 degrees. On the shared frames every
        # body's rest LOCAL rotations are identical (only bone lengths differ),
        # so one table -- absolute or as deltas -- poses every body alike.
        worlds = [np.eye(4)]
        for a, _ in JOINTS:
            W = np.eye(4)
            W[:3, :3] = C @ RREF[anny_idx[a]]
            W[:3, 3] = Hg[anny_idx[a]]
            worlds.append(W)
        jpos = {GLB_JOINTS[k]: worlds[k][:3, 3] for k in range(len(worlds))}
        y_hip = 0.5 * (jpos["thigh.L"][1] + jpos["thigh.R"][1])
        y_knee = 0.5 * (jpos["shin.L"][1] + jpos["shin.R"][1])
        y_ankle = 0.5 * (jpos["foot.L"][1] + jpos["foot.R"][1])
        fade = leg_fade(V[:, 1], y_hip, y_knee, y_ankle)
        ao = bake_ao(V, N, F)
        colors = np.c_[fade, ao, np.zeros(len(V)), np.ones(len(V))]

        r = rows[b]
        sex = "neutral" if cid == "neutral" else ("F" if str(rec["gender"]).lower().startswith("f") else "M")
        extras = {
            "cid": cid, "name": rec["name"], "age": rec["age"], "sex": sex,
            "height_cm": rec["physique"]["height_cm"], "weight_kg": rec["physique"]["weight_kg"],
            "height_cm_achieved": round(float(V[:, 1].max()) * 100, 2),
            "weight_kg_achieved": r["got_kg"],
            "joints": GLB_JOINTS,
            "contract": "spikes/mannequin/CONTRACT.md",
        }
        part = {"name": "body", "positions": V, "normals": N, "colors": colors,
                "joints": jidx, "weights": jw, "indices": F,
                "extras": {"part": "body"}, "base_color": (0.78, 0.72, 0.66, 1.0)}
        jlist = [{"name": GLB_JOINTS[k], "parent": glb_parent[k], "world": worlds[k]}
                 for k in range(len(GLB_JOINTS))]
        path = OUT / f"body_{cid}.glb"
        size = glb.write_glb(path, [part], jlist, extras)
        bodies[cid] = dict(V=V, N=N, colors=colors, jidx=jidx, jw=jw, worlds=np.stack(worlds),
                           y_hip=y_hip, y_knee=y_knee, y_ankle=y_ankle, egg=egg)
        print(f"  {cid[:12]:12s} {rec['name'][:26]:26s} {len(V)} v {len(F)} t  "
              f"h {V[:, 1].max()*100:6.1f} cm (sheet {rec['physique']['height_cm']})  "
              f"{size/1024:.0f} KB  drift {drift[b].max():.1f} deg  egg a{egg['a']*100:.1f} "
              f"b{egg['b']*100:.1f} d{egg['d']*100:.1f} res {egg['residual']*1000:.1f}mm  "
              f"max dihedral {folds['max_dihedral']:.0f} (p99 {folds['p99_dihedral']:.0f})")

    # cache for the garment framework (M2) and the previews
    np.savez_compressed(
        OUT / "bodies_cache.npz",
        cids=np.array([r["cid"] for r in records]), faces=F,
        V=np.stack([bodies[r["cid"]]["V"] for r in records]),
        N=np.stack([bodies[r["cid"]]["N"] for r in records]),
        jidx=jidx, jw=jw, dense=dense,
        worlds=np.stack([bodies[r["cid"]]["worlds"] for r in records]),
        y_hip=np.array([bodies[r["cid"]]["y_hip"] for r in records]),
        y_knee=np.array([bodies[r["cid"]]["y_knee"] for r in records]),
        y_ankle=np.array([bodies[r["cid"]]["y_ankle"] for r in records]),
        glb_parent=np.array(glb_parent), joint_names=np.array(GLB_JOINTS),
        n_body_kept=len(topo.keep_old), cap_start=len(topo.keep_old),
        head_vmask=np.r_[topo.head_vmask_new, np.ones(topo.n_cap_vertices, bool)],
    )

    # the body half of souls.json
    out = []
    for b, rec in enumerate(records):
        o = {k: v for k, v in rec.items() if k != "pheno_override"}
        o["fit"] = {k: rows[b][k] for k in ("target_cm", "got_cm", "d_cm", "target_kg",
                                            "got_kg", "d_kg", "bmi", "h_param", "w_param",
                                            "adiposity", "mass_note")}
        o["fit"]["frame_drift_deg_max"] = round(float(drift[b].max()), 2)
        o["glb"] = f"out/body_{rec['cid']}.glb"
        o["parts"] = {"body": {"vertices": int(topo.n_vertices), "triangles": int(len(F))}}
        out.append(o)
    (OUT / "souls.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    fit_summary = {
        "height_abs_mean_cm": float(np.mean([abs(r["d_cm"]) for r in rows])),
        "height_abs_max_cm": float(np.max([abs(r["d_cm"]) for r in rows])),
        "mass_abs_mean_kg": float(np.mean([abs(r["d_kg"]) for r in rows])),
        "mass_abs_max_kg": float(np.max([abs(r["d_kg"]) for r in rows])),
    }
    (OUT / "fit_report.json").write_text(json.dumps({"summary": fit_summary, "rows": rows,
                                                     "frame_drift_deg": {r["cid"]: dict(zip(GLB_JOINTS[1:], [round(float(x), 2) for x in drift[b][order]]))
                                                                         for b, r in enumerate(records)}},
                                                    indent=1, ensure_ascii=False), encoding="utf-8")
    print("fit:", json.dumps(fit_summary))


if __name__ == "__main__":
    main()
