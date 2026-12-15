"""OUR rig, read back from a baked GLB: the 21 joints, forward kinematics, and
the anatomical directions the retarget lines up (limb axes, hinge axes, palm
normal, the foot's heading). Nothing here writes into the bake.

Quaternions are glTF order [x, y, z, w]; matrices are column-vector (W @ v).
"""
from __future__ import annotations

import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
MANNEQUIN = HERE.parent
if str(MANNEQUIN) not in sys.path:
    sys.path.insert(0, str(MANNEQUIN))
import glb  # noqa: E402  (spikes/mannequin/glb.py: reader + helpers, numpy only)

BAKE = MANNEQUIN / "out" / "ship_wardrobe"
OUT = MANNEQUIN / "out" / "anim"

JOINTS = [
    "root", "hips", "spine_lower", "spine_mid", "chest", "neck", "head",
    "clavicle.L", "upperarm.L", "forearm.L", "hand.L",
    "clavicle.R", "upperarm.R", "forearm.R", "hand.R",
    "thigh.L", "shin.L", "foot.L", "thigh.R", "shin.R", "foot.R",
]
# the joint whose head ends each bone
CHILD = {
    "hips": "spine_lower", "spine_lower": "spine_mid", "spine_mid": "chest",
    "chest": "neck", "neck": "head",
    "clavicle.L": "upperarm.L", "upperarm.L": "forearm.L", "forearm.L": "hand.L",
    "clavicle.R": "upperarm.R", "upperarm.R": "forearm.R", "forearm.R": "hand.R",
    "thigh.L": "shin.L", "shin.L": "foot.L", "thigh.R": "shin.R", "shin.R": "foot.R",
}


def unit(v):
    v = np.asarray(v, dtype=np.float64)
    return v / max(np.linalg.norm(v), 1e-12)


def frame(primary, secondary):
    """Orthonormal frame (columns): the primary direction, the secondary made
    perpendicular to it, and their cross product."""
    p = unit(primary)
    s = np.asarray(secondary, dtype=np.float64)
    s = unit(s - p * float(np.dot(s, p)))
    return np.stack([p, s, np.cross(p, s)], axis=1)


def quats_to_mats(q):
    """(..., 4) [x, y, z, w] -> (..., 3, 3)."""
    q = np.asarray(q, dtype=np.float64)
    q = q / np.linalg.norm(q, axis=-1, keepdims=True)
    x, y, z, w = q[..., 0], q[..., 1], q[..., 2], q[..., 3]
    m = np.empty(q.shape[:-1] + (3, 3))
    m[..., 0, 0] = 1 - 2 * (y * y + z * z)
    m[..., 0, 1] = 2 * (x * y - z * w)
    m[..., 0, 2] = 2 * (x * z + y * w)
    m[..., 1, 0] = 2 * (x * y + z * w)
    m[..., 1, 1] = 1 - 2 * (x * x + z * z)
    m[..., 1, 2] = 2 * (y * z - x * w)
    m[..., 2, 0] = 2 * (x * z - y * w)
    m[..., 2, 1] = 2 * (y * z + x * w)
    m[..., 2, 2] = 1 - 2 * (x * x + y * y)
    return m


def mats_to_quats(m):
    m = np.asarray(m, dtype=np.float64)
    flat = m.reshape(-1, 3, 3)
    out = np.stack([glb.mat_to_quat(r) for r in flat])
    return out.reshape(m.shape[:-2] + (4,))


def continuous(q):
    """Flip signs along axis 0 so neighbouring frames lie in one hemisphere
    (a sampled track then interpolates the short way)."""
    q = np.array(q, dtype=np.float64)
    for i in range(1, len(q)):
        flip = np.sum(q[i] * q[i - 1], axis=-1) < 0
        q[i][flip] *= -1
    return q


class Rig:
    """One baked body: rest transforms and (for the neutral) the anatomical
    directions. `local_t` are the bone offsets, `rest_q` the rest LOCAL
    rotations (the same on every body, CONTRACT.md "Skeleton")."""

    def __init__(self, path):
        self.path = pathlib.Path(path)
        js, parts, skin = glb.load_parts(self.path)
        self.parts = parts
        self.names = list(skin["names"])
        assert self.names == JOINTS, self.names
        self.idx = {n: i for i, n in enumerate(self.names)}
        self.parents = list(skin["parents"])
        self.local_t = np.stack([t for t, _ in skin["local"]]).astype(np.float64)
        self.rest_q = np.stack([q for _, q in skin["local"]]).astype(np.float64)
        self.order = sorted(range(len(self.names)), key=lambda i: glb._depth(self.parents, i))
        self.rest_R, self.rest_P = self.fk(self.rest_q[None])
        self.rest_R, self.rest_P = self.rest_R[0], self.rest_P[0]
        i = self.idx
        # leg length: thigh + shin + the ankle's height over the floor (the hip
        # socket's height with the leg straight), mean of the two sides
        self.socket_rest = 0.5 * (self.rest_P[i["thigh.L"]] + self.rest_P[i["thigh.R"]])
        self.leg = float(np.mean([
            np.linalg.norm(self.local_t[i[f"shin.{s}"]]) + np.linalg.norm(self.local_t[i[f"foot.{s}"]])
            + self.rest_P[i[f"foot.{s}"]][1] for s in "LR"]))
        # the socket midpoint in the hips joint's own frame
        self.socket_local = self.rest_R[i["hips"]].T @ (self.socket_rest - self.rest_P[i["hips"]])

    # -- kinematics ---------------------------------------------------------
    def fk(self, local_q, hips_pos=None):
        """local_q (N, 21, 4) -> world rotations (N, 21, 3, 3), positions
        (N, 21, 3). hips_pos (N, 3) replaces the hips joint's translation."""
        local_q = np.asarray(local_q, dtype=np.float64)
        n = local_q.shape[0]
        L = quats_to_mats(local_q)
        R = np.empty((n, len(self.names), 3, 3))
        P = np.empty((n, len(self.names), 3))
        for j in self.order:
            p = self.parents[j]
            t = self.local_t[j]
            if hips_pos is not None and self.names[j] == "hips":
                t = np.asarray(hips_pos, dtype=np.float64)
            t = np.broadcast_to(t, (n, 3))
            if p < 0:
                R[:, j] = L[:, j]
                P[:, j] = t
            else:
                R[:, j] = R[:, p] @ L[:, j]
                P[:, j] = P[:, p] + np.einsum("nij,nj->ni", R[:, p], t)
        return R, P

    def locals_from_world(self, R):
        """World rotations (N, 21, 3, 3) -> local quaternions (N, 21, 4)."""
        n = R.shape[0]
        L = np.empty_like(R)
        for j in range(len(self.names)):
            p = self.parents[j]
            L[:, j] = R[:, j] if p < 0 else np.einsum("nji,njk->nik", R[:, p], R[:, j])
        return continuous(mats_to_quats(L).reshape(n, len(self.names), 4))

    def hips_from_pelvis(self, pelvis, hips_R):
        """The hips joint's position (N, 3) that puts the hip-socket midpoint
        at pelvis * leg from the root (the clip's `pelvis` track; ANIM.md)."""
        return np.asarray(pelvis) * self.leg - np.einsum("nij,j->ni", hips_R, self.socket_local)

    # -- surface points -----------------------------------------------------
    def bound_vertices(self, joint, min_w=0.6, body_only=True):
        """Rest positions of the vertices mostly carried by one joint."""
        j = self.idx[joint]
        out = []
        for p in self.parts:
            if body_only and p["name"] != "body":
                continue
            if p["joints"] is None:
                continue
            w = np.where(p["joints"] == j, p["weights"], 0.0).sum(axis=1)
            out.append(p["positions"][w >= min_w])
        return np.concatenate(out) if out else np.zeros((0, 3))

    def sole_local(self, side):
        """Foot vertices (bare body) in the foot joint's frame: they ride the
        foot rigidly, so their world height in a pose is the sole's."""
        j = self.idx[f"foot.{side}"]
        v = self.bound_vertices(f"foot.{side}", 0.9)
        return (v - self.rest_P[j]) @ self.rest_R[j]

    def skin_y(self, R, P):
        """World HEIGHT of every bare-body vertex in every frame (N, V):
        linear blend skinning with the file's own weights."""
        body = next(p for p in self.parts if p["name"] == "body")
        v, jn, w = body["positions"], body["joints"], body["weights"]
        M = np.einsum("njab,jcb->njac", R, self.rest_R)                 # R . rest_R^T
        t = P - np.einsum("njab,jb->nja", M, self.rest_P)
        y = np.zeros((R.shape[0], len(v)))
        for k in range(jn.shape[1]):
            jk = jn[:, k]
            y += w[:, k][None] * (np.einsum("nvc,vc->nv", M[:, jk, 1, :], v) + t[:, jk, 1])
        return y

    def lowest(self, R, P, joints=("foot.L", "foot.R")):
        """Per frame, the lowest world height of the body surface carried
        (half or more) by these joints -- the soles, or a whole leg, knee included."""
        body = next(p for p in self.parts if p["name"] == "body")
        ids = [self.idx[j] for j in joints]
        share = np.where(np.isin(body["joints"], ids), body["weights"], 0.0).sum(axis=1)
        return self.skin_y(R, P)[:, share >= 0.5].min(axis=1)

    # -- anatomy (meant for the neutral body) -------------------------------
    def anatomy(self, a_pose_q):
        """World-space anatomical directions AT REST for each limb joint:
        {joint: (primary, secondary)}.

        primary   the bone (joint head -> child head); the hand: wrist ->
                  fingertips; the foot: its heading along the floor.
        secondary upper arm / thigh / shin: the hinge of the elbow / knee, as
                  the A-pose bake's frames define it (the child's local +X,
                  CONTRACT.md axis table) carried on the parent bone;
                  forearm / hand: the palm normal; foot: straight up.
        """
        i = self.idx
        apose = quats_to_mats(np.stack([a_pose_q[n] for n in self.names]))
        out = {}

        def bone(j):
            return self.rest_P[i[CHILD[j]]] - self.rest_P[i[j]]

        for s, sx in (("L", 1.0), ("R", -1.0)):
            # hinge axes: the child's A-pose local +X, seen from the parent
            elbow = self.rest_R[i[f"upperarm.{s}"]] @ apose[i[f"forearm.{s}"]] @ np.array([1.0, 0, 0])
            knee = self.rest_R[i[f"thigh.{s}"]] @ apose[i[f"shin.{s}"]] @ np.array([1.0, 0, 0])
            # the hand: fingers and palm from the rigid hand's own vertices
            hv = self.bound_vertices(f"hand.{s}", 0.9)
            wrist = self.rest_P[i[f"hand.{s}"]]
            d = hv - wrist
            far = d[np.argsort(np.linalg.norm(d, axis=1))[-max(8, len(d) // 6):]]
            fingers = unit(far.mean(axis=0))
            c = hv - hv.mean(axis=0)
            _, _, vt = np.linalg.svd(c, full_matrices=False)
            palm = vt[2]
            # relaxed standing turns the palms to the thighs: the palm faces the midline
            if palm[0] * sx > 0:
                palm = -palm
            # the foot: heading = the long axis of the sole along the floor
            fv = self.bound_vertices(f"foot.{s}", 0.9)
            fc = (fv - fv.mean(axis=0))[:, [0, 2]]
            _, _, fvt = np.linalg.svd(fc, full_matrices=False)
            head = np.array([fvt[0][0], 0.0, fvt[0][1]])
            if head[2] < 0:
                head = -head
            out[f"upperarm.{s}"] = (bone(f"upperarm.{s}"), elbow)
            out[f"forearm.{s}"] = (bone(f"forearm.{s}"), palm)
            out[f"hand.{s}"] = (fingers, palm)
            out[f"thigh.{s}"] = (bone(f"thigh.{s}"), knee)
            out[f"shin.{s}"] = (bone(f"shin.{s}"), knee)
            out[f"foot.{s}"] = (head, np.array([0.0, 1.0, 0.0]))
        return out


def load_poses(bake=BAKE):
    return json.loads((pathlib.Path(bake) / "poses.json").read_text())


def neutral(bake=BAKE):
    return Rig(pathlib.Path(bake) / "body_neutral.glb")


def bodies(bake=BAKE):
    """Every baked soul's bare body, {cid: (soul record, Rig)}."""
    souls = json.loads((pathlib.Path(bake) / "souls.json").read_text())
    out = {}
    for s in souls:
        p = pathlib.Path(bake) / f"body_{s['cid']}.glb"
        if p.exists():
            out[s["cid"]] = (s, Rig(p))
    return out
