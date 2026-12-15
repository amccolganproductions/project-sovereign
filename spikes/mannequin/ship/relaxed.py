"""RELAXED STANDING as the rest (bind) pose of the ship bake.

    MANNEQUIN_REST=relaxed   (default)  bodies are baked arms hanging at the sides
    MANNEQUIN_REST=apose                the old bake: Anny's arms-out A-pose rest

Why. The game rig has ONE joint at the shoulder (`upperarm`) and the figures
stand arms-down nearly all the time; lowering an A-pose bind ~35 degrees with
linear-blend skinning on that one joint collapsed the deltoid and dragged the
shoulder line down, and every garment authored arms-out inherited it.

How (per body, the same rotations for every body):

1. TARGET. The arm's world orientation in (nearly) the game's `stand` pose,
   computed from the OLD tables exactly as the viewer does: poses.py's
   `arms_down` aim solve on the neutral's A-pose frames, then BIND_DELTA
   post-multiplied (mqPose.ts's `stand` deltas without its 10-degree draw-in
   of the upper arms; see BIND_DELTA). Upper arm, forearm and hand get a world
   rotation each (D).
2. POSE THE FULL MESH WITH ANNY'S OWN RIG (`full_rig`: the default rig, its
   face bones folded into `head`): every Anny bone takes the world rotation of
   the game joint it folds into, except that the shoulder girdle shares the
   upper arm's swing the way a real shoulder does -- `clavicle` a fraction
   SHARE["clavicle"] of it, `shoulder01` (Anny's acromion bone, weighted over
   the top of the deltoid and the trapezius) SHARE["shoulder01"], and
   `upperarm01`/`upperarm02` the whole. Skinned with Anny's artist weights
   over its 102 bones, dual-quaternion (SKINNING), so the deltoid keeps its
   volume where the weights blend three rotations.
3. The ship operator M is applied to the POSED full mesh (ship.ship_body), so
   the ship body is the relaxed body, and the 20 game joints sit at the posed
   Anny bone heads, each frame = (its world rotation) x (Anny's shared
   reference orientation). Rotations are the same for every body, so the rest
   LOCAL rotations stay identical on all bodies and one pose table still poses
   them all.
4. poses.py (via `rest_pose.json`, written by the bake) re-expresses
   `arms_down` and `seated` so every limb keeps its OLD world orientation;
   the clavicle keeps the bind's (lowered girdle). The viewer's deltas on top
   therefore give the same world poses as before, and `stand` is the bind
   with the upper arms drawn in 10 degrees. poses.json gains `a_pose` (the
   old rest, arms out): ambient occlusion is baked there (ao.ao_pose), so a
   hand hanging by a skirt is not darkened by it, nor the skirt by the hand.
5. Garments: authored on the relaxed neutral as before; two steps exist for
   the hanging arm -- fit.arm_wall (a torso garment's flank is held inside
   the hanging arm) and fit.hide_mask's `follow` (forearm and hand skin is
   hidden only by cloth that moves with it) -- both no-ops on an A-pose rest.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

import numpy as np
import torch

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))

import common  # noqa: E402
from common import C, JOINTS  # noqa: E402
import glb  # noqa: E402

ENV = "MANNEQUIN_REST"
GLB_JOINTS = ["root"] + [n for _, n in JOINTS]
GAME_OF_ANNY = dict(JOINTS)

# mqPose.ts POSES.stand, the arm deltas (left side; the right mirrors Y and Z),
# post-multiplied on the arms_down table in this order. A COPY: the viewer is
# not edited from here; if `stand` changes there, change it here.
STAND_DELTA = {"upperarm": [("z", -10.0), ("x", 3.0)],
               "forearm": [("x", 9.0), ("y", -35.0)],
               "hand": [("x", 4.0)]}
# THE BIND: `stand` without its last 10 degrees of drawing the upper arms in.
# Hanging straight down (stand itself) the forearms and hands of the heavy
# bodies, the child and even the neutral pass into the hips (measured by
# ship/shoulder_check.py: arm/torso crossings down to 34-42 cm below the
# shoulder); `arms_down` (9 degrees out) leaves only the armpit fold. So the
# bind keeps a hand's breadth between arm and flank and `stand` is a 10-degree
# draw-in from it. The forearm's turn (palms to the thighs) and the soft elbow
# are the bind's.
BIND_DELTA = {"upperarm": [("x", 3.0)],
              "forearm": [("x", 9.0), ("y", -35.0)],
              "hand": [("x", 4.0)]}
# how much of the upper arm's swing the shoulder girdle takes. Anny's
# `shoulder01` (the acromion bone: top of the deltoid, trapezius) taking a
# share rounds the cap; but it swings the upper-arm joint in and down, so more
# than this narrowed the shoulders (0.40 + clavicle 0.12 cost 3 cm between the
# joints, 7%; 0.15 cost 0.7-1.3 cm). The clavicle takes none, for the same reason.
SHARE = {"clavicle": 0.0, "shoulder01": 0.12}
SKINNING = "dqs"


def mode():
    m = os.environ.get(ENV, "relaxed").strip().lower() or "relaxed"
    if m not in ("relaxed", "apose"):
        raise SystemExit(f"{ENV}={m!r}: use 'relaxed' (default) or 'apose'")
    return m


# ---------------------------------------------------------------------------
def full_rig():
    """Anny's default rig (163 bones) on the full topology, the face bones and
    the breast bones folded into their parents (the cached orientation data
    does not cover them; nothing here moves them)."""
    import anny
    from anny.models.model_data import RigConfig
    import mapping
    rig = json.loads((pathlib.Path(anny.__file__).parent / "data/mpfb2/rigs/standard/rig.default.json").read_text())

    def under_head(b):
        b = rig[b].get("parent")
        while b:
            if b == "head":
                return True
            b = rig[b].get("parent")
        return False
    remove = frozenset(b for b in rig if under_head(b) or b.startswith("breast"))
    return anny.Anny(rig=RigConfig(base_rig="anny", bone_orientation="cached", root_identity_orientation=False,
                                   bones_to_remove=remove),
                     topology=common.REF_TOPOLOGY, phenotypes="all", extrapolate_phenotypes=True,
                     local_changes=mapping.LOCAL_LABELS).to(common.DEV)


def skin_from_worlds(worlds, parents):
    worlds = np.asarray(worlds, dtype=np.float64)
    local = []
    for i, p in enumerate(parents):
        L = worlds[i] if p < 0 else np.linalg.inv(worlds[p]) @ worlds[i]
        local.append((L[:3, 3].copy(), glb.mat_to_quat(L[:3, :3])))
    return {"names": list(GLB_JOINTS), "parents": list(parents), "local": local,
            "ibm": np.linalg.inv(worlds)}


def _axis(a):
    return {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}[a]


def old_tables(worlds_apose, parents):
    """The A-pose bake's own pose tables (poses.py's aim solve on these frames)."""
    import poses as P
    skin = skin_from_worlds(worlds_apose, parents)
    out = {"rest": {n: skin["local"][i][1] for i, n in enumerate(skin["names"])}}
    for name, goals in P.POSE_GOALS.items():
        out[name] = P.solve_pose(skin, goals)
    return skin, out


def stand_table(arms_down, delta=None):
    """arms_down with mqPose-style deltas (left side; the right mirrors Y, Z)
    post-multiplied: STAND_DELTA = the viewer's `stand`."""
    delta = STAND_DELTA if delta is None else delta
    t = {k: np.asarray(v, dtype=np.float64) for k, v in arms_down.items()}
    for side, sgn in ((".L", 1.0), (".R", -1.0)):
        for j, ds in delta.items():
            q = t[j + side]
            for a, deg in ds:
                d = deg * (1.0 if a == "x" else sgn)
                q = glb.quat_mul(q, glb.axis_angle_quat(np.array(_axis(a), float), d))
            t[j + side] = q
    return t


def bind_rotations(worlds_apose, parents):
    """World rotation (glTF frame) each game joint takes from the A-pose rest
    into the relaxed bind, {joint: 3x3}; joints absent stay put."""
    skin, tabs = old_tables(worlds_apose, parents)
    W0 = glb.pose_worlds(skin)
    Wb = glb.pose_worlds(skin, stand_table(tabs["arms_down"], BIND_DELTA))
    D = {}
    for i, n in enumerate(GLB_JOINTS):
        R = Wb[i][:3, :3] @ W0[i][:3, :3].T
        if np.abs(R - np.eye(3)).max() > 1e-9:
            D[n] = R
    return D


def _slerp_I(R, f):
    """Rotation by the fraction f of R's angle about R's axis."""
    import scipy.spatial.transform as st
    rv = st.Rotation.from_matrix(R).as_rotvec()
    return st.Rotation.from_rotvec(rv * f).as_matrix()


def anny_rotations(full, D):
    """Per Anny bone of `full`, its world rotation in the ANNY frame (nb,3,3)."""
    labels, parents = full.bone_labels, full.bone_parents
    kept = {a for a, _ in JOINTS}
    G = np.tile(np.eye(3), (len(labels), 1, 1))
    for i, l in enumerate(labels):
        b = i
        while labels[b] not in kept:
            b = parents[b]
        g = GAME_OF_ANNY[labels[b]]
        if g in D:
            G[i] = C.T @ D[g] @ C
    for side in (".L", ".R"):
        Dua = C.T @ D["upperarm" + side] @ C
        for bone, f in SHARE.items():
            G[labels.index(bone + side)] = _slerp_I(Dua, f)
    return G


def pose_full(full, rm, G, skinning=None):
    """rm: full.get_rest_model output (batched, Anny frame); G (nb,3,3) world
    rotations. -> posed vertices (B,V,3), posed heads (B,nb,3), numpy, Anny frame."""
    skinning = skinning or SKINNING
    H = rm["rest_bone_heads"].detach().cpu().numpy().astype(np.float64)
    RV = rm["rest_vertices"].detach().cpu().numpy().astype(np.float64)
    parents = full.bone_parents
    nb = len(parents)
    order = sorted(range(nb), key=lambda i: _depth(parents, i))
    P = np.zeros_like(H)
    for i in order:
        p = parents[i]
        P[:, i] = H[:, i] if p < 0 else P[:, p] + (H[:, i] - H[:, p]) @ G[p].T
    T = np.tile(np.eye(4), (H.shape[0], nb, 1, 1))
    T[:, :, :3, :3] = G[None]
    T[:, :, :3, 3] = P - np.einsum("kij,bkj->bki", G, H)
    from anny.skinning import skinning as sk
    fn = sk.dual_quaternion_skinning if skinning == "dqs" else sk.linear_blend_skinning
    dt = torch.float64
    out = fn(torch.as_tensor(RV, dtype=dt),
             full.vertex_bone_weights.to("cpu", dt)[None],
             full.vertex_bone_indices.to("cpu")[None],
             torch.as_tensor(T, dtype=dt))
    return out.numpy(), P


def _depth(parents, i):
    d = 0
    while parents[i] >= 0:
        i = parents[i]
        d += 1
    return d


def pose_bodies(fit, ref, worlds_apose_neutral, glb_parent, skinning=None):
    """The relaxed bind of every solved body. -> dict(V (B,13718,3) posed full
    mesh, HEADS (B, len(ref.bone_labels), 3) posed heads of the reduced rig's
    bones, ROT (len(ref.bone_labels),3,3) their world rotations, Anny frame;
    D the game-joint rotations (glTF))."""
    D = bind_rotations(worlds_apose_neutral, glb_parent)
    full = full_rig()
    G = anny_rotations(full, D)
    rm = fit.rest_model(full)
    V, P = pose_full(full, rm, G, skinning)
    fi = {l: i for i, l in enumerate(full.bone_labels)}
    sel = [fi[l] for l in ref.bone_labels]
    return dict(V=V, HEADS=P[:, sel], ROT=G[sel], D=D, full=full, G=G, rm=rm)


AXILLA_GAP = 0.003        # the inner arm is held this far outside the flank (m)
AXILLA_REACH = 0.05       # ... where it lies within this of it (and below the shoulder joint)


def open_armpits(V, F, armw, y_joint, gap=AXILLA_GAP, iters=4):
    """Lane T. In the relaxed bind the armpit fold closes THROUGH itself:
    under the armpit the inner arm's skin lies up to 1.2 cm inside the
    flank (62 crossing arm/torso triangle pairs on the neutral, 8-16 cm under
    the shoulder joints; still 24 with the arms held 7 degrees further out,
    ship/tailor_bind_test.py) -- the dual-quaternion skin of one shoulder
    joint folding the axilla. Every garment is cut from that skin, so its
    cloth carried the fold: the notch at the front of each armpit, cloth of
    the flank thrown onto the arm. Here, under the shoulder joints, the ship
    body's arm skin (arm weight > 0.5) that lies inside or within `gap` of
    the torso's skin, and the torso's that lies inside the arm's, are each
    moved out of the other along its normal, half the overlap each (within
    AXILLA_REACH), the move eased over three rings of neighbouring skin.
    A deeper reach (8-12 cm) also opened the heavy bodies but swelled the
    arm (bideltoid up to 5 cm wider); at 5 cm breadth is unchanged. V (n,3) ship rest vertices, F faces, armw (n,)
    arm+hand weight, y_joint: the upper-arm joints' height. Returns V'."""
    sys.path.insert(0, str(SPIKE))
    from garments import base
    arm = armw > 0.5
    below = V[:, 1] < y_joint - 0.02
    Ft = F[(~arm[F]).all(axis=1)]
    Fa = F[arm[F].all(axis=1)]
    E = base.mesh_edges(F)
    V = V.copy()
    for _ in range(iters):
        D = np.zeros_like(V)
        # each side out of the other, half the overlap each (the arm a little
        # flattened against a heavy flank, the flank a little in under the arm)
        for mine, Fo in ((arm, Ft), (~arm, Fa)):
            idx = np.nonzero(mine & below)[0]
            No = base.vertex_normals(V, Fo)
            f, bc, q, d = base.closest_points(V[idx], V, Fo)
            n = (bc[:, :, None] * No[Fo[f]]).sum(1)
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
            sd = ((V[idx] - q) * n).sum(1)
            need = np.clip(gap - sd, 0, None) * (d < AXILLA_REACH) * (np.abs(sd) < AXILLA_REACH)
            D[idx] = 0.5 * n * need[:, None] + (0.5 * gap * n * (need > 0)[:, None])
        if not (np.abs(D).sum(1) > 1e-5).any():
            break
        # ease the move over each side's skin round it
        moved = np.abs(D).sum(1) > 0
        reg = moved.copy()
        for _ in range(3):
            g = reg.copy()
            g[E[reg[E[:, 0]], 1]] = True
            g[E[reg[E[:, 1]], 0]] = True
            reg = g
        Ds = base.laplacian_smooth(D, F, (reg & ~moved).astype(float), iters=4)
        V = V + np.where(moved[:, None], D, Ds)
    return V


def write_rest_pose(path, worlds_apose_neutral, glb_parent, D):
    """What poses.py needs to re-express the tables on the new rest."""
    path.write_text(json.dumps({
        "_doc": "ship/relaxed.py: the bind is relaxed standing; poses.py keeps every limb's A-pose-bake "
                "world orientation in each pose table and the clavicle's bind rotation",
        "mode": "relaxed",
        "joints": GLB_JOINTS, "glb_parent": [int(p) for p in glb_parent],
        "apose_worlds_neutral": np.asarray(worlds_apose_neutral).tolist(),
        "bind_rotation": {k: np.asarray(v).tolist() for k, v in D.items()},
        "keep_bind": ["clavicle.L", "clavicle.R"],
        "bind_delta_on_arms_down": BIND_DELTA, "share": SHARE, "skinning": SKINNING,
    }, indent=1))


def relaxed_tables(rest_pose, new_skin):
    """poses.py on the relaxed rest: {pose: table} with the A-pose bake's world
    orientations for every joint the old table set, re-expressed on the new
    rest; the clavicles keep their bind rotation."""
    import poses as P
    parents = rest_pose["glb_parent"]
    old_skin, tabs = old_tables(np.array(rest_pose["apose_worlds_neutral"]), parents)
    names = old_skin["names"]
    Wnew_rest = glb.pose_worlds(new_skin)
    keep = set(rest_pose["keep_bind"])
    # `a_pose`: the OLD rest, arms out, re-expressed -- what AO is baked in
    # (ao.ao_pose) and a comparison pose
    tabs["a_pose"] = tabs["rest"]
    out = {}
    for name in list(P.POSE_GOALS) + ["a_pose"]:
        Wold = glb.pose_worlds(old_skin, tabs[name])
        R = {}
        for i, n in enumerate(names):
            R[n] = Wnew_rest[i][:3, :3] if n in keep else Wold[i][:3, :3]
        t = {}
        for i, n in enumerate(names):
            if n not in tabs[name]:
                continue
            p = parents[i]
            Rp = np.eye(3) if p < 0 else R[names[p]]
            t[n] = glb.mat_to_quat(Rp.T @ R[n])
        out[name] = t
    return out
