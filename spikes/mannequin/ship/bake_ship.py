"""The September bake, on the SHIP mesh, into its own folder (out/ship_bake/).

    python ship/bake_ship.py                 # bodies, poses, dress, clothes proofs
    python ship/bake_ship.py bodies          # only the bodies (+ poses.json)
    python ship/bake_ship.py dress clothes   # only the dressing stages (bodies cached)
    python ship/bake_ship.py --resolve       # force the shape solve to re-run

Needs out/ship/ship_op.npz (ship/build_ship.py). Everything is written under
out/ship_bake/ -- the September files in out/ are never touched, so the two
bakes can be compared side by side (render_all.mjs --bake out/ship_bake).

BODIES. The same souls as bodies.py (picked_souls.json + the neutral adult),
solved by the same shape-v2 solve (bodies.solve -> shape2/fit2.py), evaluated
on Anny's FULL mesh and carried onto the ship topology by ship.apply
(ship_V = M @ full_V). Joints exactly as bodies.py builds them: a floor root,
then Anny's SHARED reference orientation at each body's own joint positions
(from the same full-mesh rest model the vertices come from). Skin weights are
the ship's own (M @ Anny's dense weights, relaxed, top 4). COLOR_0: R the leg
fade from this body's joints (bodies.leg_fade), G AO (ao.bake_ao), B 0, A 1.

REST POSE. Relaxed standing by default (ship/relaxed.py: the full mesh
posed by Anny's own rig before M is applied; joints at the posed heads; AO
baked arms out; rest_pose.json written here for poses.py).
MANNEQUIN_REST=apose bakes the old A-pose rest instead (and removes
rest_pose.json), for comparison.

DRESSING. dress.py and dress_clothes.py, unchanged, run with MANNEQUIN_OUT
pointing here: every garment is re-authored on the neutral SHIP body and bound
to it (garments/base.py reads bodies_cache.npz from this folder), so bindings,
hide masks and proofs are all on the new topology. The cache also carries
`head_idx` (the ship's head vertices) and `head_landmarks` (vertex indices of
chin, brow and the back of the skull), which garments/headkit.py uses instead
of the egg cap when present.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
BAKE = SPIKE / "out" / "ship_bake"
os.environ["MANNEQUIN_OUT"] = str(BAKE)
# the BVH ray caster (warp_rays.py): AO and the hide mask's sight lines on the
# 8.7k-triangle body took minutes per figure with the brute-force CPU caster
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
import torch  # noqa: E402

import common  # noqa: E402
from common import C, JOINTS  # noqa: E402
import glb  # noqa: E402
import bodies  # noqa: E402
from ao import bake_ao  # noqa: E402
import apply as ship  # noqa: E402
import relaxed  # noqa: E402

assert common.OUT == BAKE, common.OUT
PY = sys.executable


def head_landmarks(V, head):
    """Vertex indices on the neutral ship head (same topology on every body):
    chin = the menton (the lowest point of the chin on the front midline,
    where the jaw's underside turns back toward the neck); brow = the most
    forward midline point above the eyes (glabella); back = the most backward
    point of the skull; crown = the highest; ear_L / ear_R = the widest head
    points (the ears)."""
    P = V[head]
    idx = np.nonzero(head)[0]
    mid = np.abs(P[:, 0]) < 0.006
    front = P[:, 2] > np.median(P[:, 2])
    crown = idx[np.argmax(P[:, 1])]
    back = idx[np.argmin(np.where(mid, P[:, 2], np.inf))]
    # the nose tip: the most forward point of the head
    tip = idx[np.argmax(P[:, 2])]
    yt = V[tip, 1]
    # glabella: most forward midline point between the nose tip and the crown,
    # above the nose's root (search 2.5 .. 6 cm above the tip)
    sel = mid & (P[:, 1] > yt + 0.025) & (P[:, 1] < yt + 0.06)
    brow = idx[np.argmax(np.where(sel, P[:, 2], -np.inf))]
    # the chin: down the front midline below the mouth, the lowest vertex
    # still in front of the jaw's angle (z above the head's middle)
    zc = 0.5 * (V[brow, 2] + V[back, 2])
    sel = mid & front & (P[:, 1] < yt - 0.03) & (P[:, 2] > zc + 0.035)
    chin = idx[np.argmin(np.where(sel, P[:, 1], np.inf))]
    ear_L = idx[np.argmax(P[:, 0])]
    ear_R = idx[np.argmin(P[:, 0])]
    return {"crown": int(crown), "brow": int(brow), "back": int(back), "chin": int(chin),
            "nose_tip": int(tip), "ear_L": int(ear_L), "ear_R": int(ear_R)}


def bake_bodies(resolve=False, records=None, out_dir=None, solver=None):
    """records / out_dir / solver: optional, for a test bake of other bodies
    into another folder (ship/tailor_sheets.py: men differing only in their
    `shoulders`); records must end with bodies.NEUTRAL. Defaults: the eight
    sample souls into out/ship_bake/ with bodies.solve."""
    BAKE_ = BAKE if out_dir is None else pathlib.Path(out_dir)
    if records is None:
        souls = json.loads((SPIKE / "picked_souls.json").read_text(encoding="utf-8"))
        records = souls + [bodies.NEUTRAL]
    ref, lod, fit = (solver or bodies.solve)(records, resolve)
    rows = fit.report_rows()
    with torch.no_grad():
        rm = fit.rest_model(ref)
    RV = rm["rest_vertices"].cpu().numpy().astype(np.float64)
    HEADS = rm["rest_bone_heads"].cpu().numpy().astype(np.float64)
    RREF = ref.reference_bone_orientations.cpu().numpy().astype(np.float64)
    RREF_lod = lod.reference_bone_orientations.cpu().numpy().astype(np.float64)
    print(f"reference orientations full vs LOD: max |diff| {np.abs(RREF - RREF_lod).max():.2e}")
    labels, parents = ref.bone_labels, ref.bone_parents
    anny_idx = {l: i for i, l in enumerate(labels)}
    glb_parent = [-1]
    for a, _ in JOINTS:
        p = parents[anny_idx[a]]
        glb_parent.append(0 if p < 0 else 1 + [x for x, _ in JOINTS].index(labels[p]))
    GLB_JOINTS = bodies.GLB_JOINTS
    assert list(ship.JOINT_NAMES) == GLB_JOINTS, ship.JOINT_NAMES
    F = ship.FACES
    jidx, jw = ship.JIDX.astype(np.int64), ship.JW.astype(np.float64)
    assert (jw > 0).sum(1).max() <= 4 and np.allclose(jw.sum(1), 1)
    head = ship.REGION == ship.REGION_NAMES.index("head")

    # every body's floor offset, from its A-pose rest (the feet do not move)
    offs = []
    for b in range(len(records)):
        V0, _ = ship.ship_body(common.to_gltf(RV[b]))
        hips = common.to_gltf(HEADS[b])[anny_idx["root"]]
        offs.append(np.array([-hips[0], -V0[:, 1].min(), -hips[2]]))

    def apose_worlds(b):
        Hg = common.to_gltf(HEADS[b]) + offs[b]
        out = [np.eye(4)]
        for a, _ in JOINTS:
            W = np.eye(4)
            W[:3, :3] = C @ RREF[anny_idx[a]]
            W[:3, 3] = Hg[anny_idx[a]]
            out.append(W)
        return np.stack(out)

    nb = len(records) - 1
    assert records[nb]["cid"] == "neutral"
    W0n = apose_worlds(nb)
    REST = relaxed.mode()
    ROT = np.tile(np.eye(3), (len(labels), 1, 1))
    RV_apose = RV
    if REST == "relaxed":
        # relaxed standing (ship/relaxed.py): the full mesh posed by Anny's own
        # rig, joints at the posed heads, frames turned with their bones
        res = relaxed.pose_bodies(fit, ref, W0n, glb_parent)
        RV, HEADS, ROT = res["V"], res["HEADS"], res["ROT"]
        relaxed.write_rest_pose(BAKE_ / "rest_pose.json", W0n, glb_parent, res["D"])
        print("rest: relaxed standing (ship/relaxed.py; MANNEQUIN_REST=apose for the A-pose)")
    else:
        (BAKE_ / "rest_pose.json").unlink(missing_ok=True)
        print("rest: Anny's A-pose (MANNEQUIN_REST=apose)")

    out_bodies = {}
    for b, rec in enumerate(records):
        cid = rec["cid"]
        Vf = common.to_gltf(RV[b])
        Hg = common.to_gltf(HEADS[b])
        off = offs[b]
        V, N = ship.ship_body(Vf + off)          # rows of M sum to 1: a translation commutes
        Hg = Hg + off
        worlds = [np.eye(4)]
        for a, _ in JOINTS:
            W = np.eye(4)
            W[:3, :3] = C @ ROT[anny_idx[a]] @ RREF[anny_idx[a]]
            W[:3, 3] = Hg[anny_idx[a]]
            worlds.append(W)
        jpos = {GLB_JOINTS[k]: worlds[k][:3, 3] for k in range(len(worlds))}
        if REST == "relaxed":
            # the armpit fold no longer closes through the flank (Lane T)
            armw = ship.DENSE[:, [GLB_JOINTS.index(n) for n in ("upperarm.L", "upperarm.R", "forearm.L",
                                                                "forearm.R", "hand.L", "hand.R")]].sum(1)
            V2 = relaxed.open_armpits(V, F, armw, min(jpos["upperarm.L"][1], jpos["upperarm.R"][1]))
            ch = np.linalg.norm(V2 - V, axis=1) > 1e-6
            if ch.any():
                from garments import base as gbase
                E_ = gbase.mesh_edges(F)
                for _ in range(2):
                    g = ch.copy()
                    g[E_[ch[E_[:, 0]], 1]] = True
                    g[E_[ch[E_[:, 1]], 0]] = True
                    ch = g
                N = N.copy()
                N[ch] = gbase.smooth_vertex_normals(V2, F, iters=3)[ch]
            V = V2
        y_hip = 0.5 * (jpos["thigh.L"][1] + jpos["thigh.R"][1])
        y_knee = 0.5 * (jpos["shin.L"][1] + jpos["shin.R"][1])
        y_ankle = 0.5 * (jpos["foot.L"][1] + jpos["foot.R"][1])
        fade = bodies.leg_fade(V[:, 1], y_hip, y_knee, y_ankle)
        if REST == "relaxed":
            # AO baked arms out (as the dressed figures: ao.ao_pose): occlusion
            # between the hanging arm and the flank must not ride with the arm
            Va, Na = ship.ship_body(common.to_gltf(RV_apose[b]) + off)
            ao = bake_ao(Va, Na, F)
        else:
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
            "mesh": "ship",
            "rest": "relaxed_standing" if REST == "relaxed" else "a_pose",
        }
        part = {"name": "body", "positions": V, "normals": N, "colors": colors,
                "joints": jidx, "weights": jw, "indices": F,
                "extras": {"part": "body"}, "base_color": (0.78, 0.72, 0.66, 1.0)}
        jlist = [{"name": GLB_JOINTS[k], "parent": glb_parent[k], "world": worlds[k]}
                 for k in range(len(GLB_JOINTS))]
        size = glb.write_glb(BAKE_ / f"body_{cid}.glb", [part], jlist, extras)
        out_bodies[cid] = dict(V=V, N=N, worlds=np.stack(worlds), y_hip=y_hip, y_knee=y_knee, y_ankle=y_ankle)
        print(f"  {cid[:12]:12s} {rec['name'][:26]:26s} {len(V)} v {len(F)} t  "
              f"h {V[:, 1].max()*100:6.1f} cm (sheet {rec['physique']['height_cm']})  {size/1024:.0f} KB")

    # the neutral on Anny's toe-less LOD (the September topology), in this
    # bake's frame: footwear is cut from ITS foot (the ship's separate toes
    # made shoes with toes), then bound to the ship body as usual
    with torch.no_grad():
        lrm = fit.rest_model(lod)
    LV = common.to_gltf(lrm["rest_vertices"][nb].cpu().numpy().astype(np.float64)) + offs[nb]
    vbi = lod.vertex_bone_indices.cpu().numpy()
    vbw = lod.vertex_bone_weights.cpu().numpy().astype(np.float64)
    lod_idx = {l: i for i, l in enumerate(lod.bone_labels)}
    dense_anny = np.zeros((len(LV), len(lod_idx)))
    np.add.at(dense_anny, (np.repeat(np.arange(len(LV)), vbi.shape[1]), vbi.ravel()), vbw.ravel())
    ldense = np.zeros((len(LV), len(GLB_JOINTS)))
    for k, (a, _) in enumerate(JOINTS):
        ldense[:, k + 1] = dense_anny[:, lod_idx[a]]
    nbody = out_bodies["neutral"]
    if REST == "relaxed":
        # the LOD neutral into the same bind (only its feet are used: footwear),
        # by its own 20-bone skin, so its frame matches the ship neutral's
        T = nbody["worlds"] @ np.linalg.inv(W0n)
        LVh = np.c_[LV, np.ones(len(LV))]
        LV = np.einsum("vk,kij,vj->vi", ldense, T, LVh)[:, :3]
    np.savez_compressed(
        BAKE_ / "lod_neutral.npz", cids=np.array(["neutral"]), faces=lod.faces.cpu().numpy(),
        V=LV[None], dense=ldense, worlds=nbody["worlds"][None],
        y_hip=np.array([nbody["y_hip"]]), y_knee=np.array([nbody["y_knee"]]),
        y_ankle=np.array([nbody["y_ankle"]]), glb_parent=np.array(glb_parent),
        joint_names=np.array(GLB_JOINTS))

    lm = head_landmarks(out_bodies["neutral"]["V"], head)
    print("head landmarks (neutral):", {k: np.round(out_bodies["neutral"]["V"][v], 3).tolist() for k, v in lm.items()})
    np.savez_compressed(
        BAKE_ / "bodies_cache.npz",
        cids=np.array([r["cid"] for r in records]), faces=F,
        V=np.stack([out_bodies[r["cid"]]["V"] for r in records]),
        N=np.stack([out_bodies[r["cid"]]["N"] for r in records]),
        jidx=jidx, jw=jw, dense=ship.DENSE,
        worlds=np.stack([out_bodies[r["cid"]]["worlds"] for r in records]),
        y_hip=np.array([out_bodies[r["cid"]]["y_hip"] for r in records]),
        y_knee=np.array([out_bodies[r["cid"]]["y_knee"] for r in records]),
        y_ankle=np.array([out_bodies[r["cid"]]["y_ankle"] for r in records]),
        glb_parent=np.array(glb_parent), joint_names=np.array(GLB_JOINTS),
        # the ship head (no egg cap): headkit.Head reads these instead of cap_start
        head_idx=np.nonzero(head)[0], head_landmarks=json.dumps(lm),
        region=ship.REGION, region_names=np.array(ship.REGION_NAMES),
        mesh=np.array("ship"),
    )
    out = []
    for b, rec in enumerate(records):
        o = {k: v for k, v in rec.items() if k != "pheno_override"}
        o["fit"] = {k: rows[b][k] for k in ("target_cm", "got_cm", "d_cm", "target_kg",
                                            "got_kg", "d_kg", "bmi", "h_param", "w_param",
                                            "adiposity", "mass_note")}
        o["glb"] = f"out/ship_bake/body_{rec['cid']}.glb"
        o["mesh"] = "ship"
        o["parts"] = {"body": {"vertices": int(ship.N_VERTS), "triangles": int(ship.N_TRIS)}}
        out.append(o)
    (BAKE_ / "souls.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


def run(script, *args):
    t = time.perf_counter()
    env = dict(os.environ, MANNEQUIN_OUT=str(BAKE), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    r = subprocess.run([PY, str(SPIKE / script), *args], cwd=str(SPIKE), env=env, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise SystemExit(f"{script} {' '.join(args)} failed ({r.returncode})")
    print(f"{script} {' '.join(args)}: {time.perf_counter() - t:.0f}s", flush=True)


def main():
    stages = [a for a in sys.argv[1:] if not a.startswith("--")] or ["bodies", "dress", "clothes"]
    BAKE.mkdir(parents=True, exist_ok=True)
    if "bodies" in stages:
        t = time.perf_counter()
        bake_bodies("--resolve" in sys.argv)
        print(f"bodies: {time.perf_counter() - t:.0f}s", flush=True)
        run("poses.py")
    if "dress" in stages:
        # every binding is re-authored on the ship neutral: clear this folder's
        # bindings once, then both scripts build what they need (cached between them)
        for p in (BAKE / "garments").glob("*.npz"):
            p.unlink()
        run("dress.py")
    if "clothes" in stages:
        run("dress_clothes.py", "--no-render")


if __name__ == "__main__":
    main()
