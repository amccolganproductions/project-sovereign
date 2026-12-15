"""The SOURCE clips: a parser for the Universal Animation Library GLBs
(Quaternius, CC0; 65 bones, Blender-style frames with Y along the bone).

The file is downloaded data. It is only PARSED here (json + numpy over the
binary chunk); nothing in it is executed, and every script that reads it is
run with `python -I`.
"""
from __future__ import annotations

import json
import struct

import numpy as np

from rig import continuous, quats_to_mats, unit

_NP = {5126: np.float32, 5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5120: np.int8, 5122: np.int16}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}

# our joint -> their bone
MAP = {
    "root": "root", "hips": "pelvis", "spine_lower": "spine_01", "spine_mid": "spine_02",
    "chest": "spine_03", "neck": "neck_01", "head": "Head",
    "clavicle.L": "clavicle_l", "upperarm.L": "upperarm_l", "forearm.L": "lowerarm_l", "hand.L": "hand_l",
    "clavicle.R": "clavicle_r", "upperarm.R": "upperarm_r", "forearm.R": "lowerarm_r", "hand.R": "hand_r",
    "thigh.L": "thigh_l", "shin.L": "calf_l", "foot.L": "foot_l",
    "thigh.R": "thigh_r", "shin.R": "calf_r", "foot.R": "foot_r",
}
REF_CLIP = "A_TPose"
FPS = 30.0


class Source:
    def __init__(self, path):
        raw = open(path, "rb").read()
        magic, ver, total = struct.unpack_from("<III", raw, 0)
        if magic != 0x46546C67 or ver != 2:
            raise ValueError(f"{path}: not a glTF 2 binary")
        jl, _ = struct.unpack_from("<II", raw, 12)
        self.js = js = json.loads(raw[20:20 + jl])
        bl, _ = struct.unpack_from("<II", raw, 20 + jl)
        self._bin = raw[28 + jl:28 + jl + bl]
        skin = js["skins"][0]
        self.nodes = list(skin["joints"])
        self.names = [js["nodes"][n]["name"] for n in self.nodes]
        self.idx = {n: i for i, n in enumerate(self.names)}
        node_parent = {}
        for ni, nd in enumerate(js["nodes"]):
            for c in nd.get("children", []):
                node_parent[c] = ni
        self.parents = [self.nodes.index(node_parent[n]) if node_parent.get(n) in self.nodes else -1
                        for n in self.nodes]
        # an ancestor that is not a joint must not move the skeleton
        for n in self.nodes:
            p = node_parent.get(n)
            while p is not None:
                if p not in self.nodes:
                    nd = js["nodes"][p]
                    if any(k in nd for k in ("translation", "rotation", "scale", "matrix")):
                        raise ValueError(f"{path}: non-joint ancestor {nd.get('name')} carries a transform")
                p = node_parent.get(p)
        self.rest_t = np.array([js["nodes"][n].get("translation", [0, 0, 0]) for n in self.nodes], dtype=np.float64)
        self.rest_q = np.array([js["nodes"][n].get("rotation", [0, 0, 0, 1]) for n in self.nodes], dtype=np.float64)
        self.order = sorted(range(len(self.nodes)), key=self._depth)
        self.clips = {a["name"]: a for a in js["animations"]}

    def _depth(self, i):
        d = 0
        while self.parents[i] >= 0:
            i = self.parents[i]
            d += 1
        return d

    def _acc(self, i):
        a = self.js["accessors"][i]
        v = self.js["bufferViews"][a["bufferView"]]
        if "sparse" in a or v.get("byteStride") not in (None, 0, _NC[a["type"]] * np.dtype(_NP[a["componentType"]]).itemsize):
            raise ValueError("sparse or interleaved accessor: not handled")
        n = _NC[a["type"]]
        arr = np.frombuffer(self._bin, dtype=_NP[a["componentType"]], count=a["count"] * n,
                            offset=v.get("byteOffset", 0) + a.get("byteOffset", 0))
        return arr.reshape(a["count"], n) if n > 1 else arr

    def sample(self, clip, fps=FPS):
        """-> (times (N,), local translations (N, J, 3), local quaternions
        (N, J, 4)) on a uniform grid; bones a clip does not key keep rest."""
        a = self.clips[clip]
        dur = 0.0
        for s in a["samplers"]:
            dur = max(dur, float(self.js["accessors"][s["input"]]["max"][0]))
        n = int(round(dur * fps)) + 1
        times = np.arange(n) / fps
        T = np.broadcast_to(self.rest_t, (n,) + self.rest_t.shape).copy()
        Q = np.broadcast_to(self.rest_q, (n,) + self.rest_q.shape).copy()
        node_idx = {nd: i for i, nd in enumerate(self.nodes)}
        for ch in a["channels"]:
            j = node_idx.get(ch["target"].get("node"))
            path = ch["target"]["path"]
            if j is None or path not in ("translation", "rotation"):
                continue
            s = a["samplers"][ch["sampler"]]
            if s.get("interpolation", "LINEAR") not in ("LINEAR", "STEP"):
                raise ValueError(f"{clip}: {s['interpolation']} sampler not handled")
            tin = np.asarray(self._acc(s["input"]), dtype=np.float64)
            val = np.asarray(self._acc(s["output"]), dtype=np.float64)
            if path == "translation":
                T[:, j] = np.stack([np.interp(times, tin, val[:, k]) for k in range(3)], axis=1)
            else:
                val = continuous(val[:, None, :])[:, 0, :]
                q = np.stack([np.interp(times, tin, val[:, k]) for k in range(4)], axis=1)
                Q[:, j] = q / np.linalg.norm(q, axis=1, keepdims=True)
        return times, T, Q

    def fk(self, T, Q):
        """Local tracks -> world rotations (N, J, 3, 3) and positions (N, J, 3)."""
        L = quats_to_mats(Q)
        R = np.empty_like(L)
        P = np.empty_like(T)
        for j in self.order:
            p = self.parents[j]
            if p < 0:
                R[:, j] = L[:, j]
                P[:, j] = T[:, j]
            else:
                R[:, j] = R[:, p] @ L[:, j]
                P[:, j] = P[:, p] + np.einsum("nij,nj->ni", R[:, p], T[:, j])
        return R, P

    def world(self, clip):
        times, T, Q = self.sample(clip)
        R, P = self.fk(T, Q)
        return times, R, P, Q

    # -- anatomy ------------------------------------------------------------
    def hinge_local(self, bone, ref_q, clips):
        """The axis (in the bone's own frame) this hinge joint turns about,
        MEASURED from the clips: the dominant axis of its local rotations
        away from the reference pose, signed so flexion is positive (a knee
        or an elbow only bends one way)."""
        j = self.idx[bone]
        ref = quats_to_mats(ref_q[j])
        vecs = []
        for c in clips:
            _, _, Q = self.sample(c)
            rel = np.einsum("ji,njk->nik", ref, quats_to_mats(Q[:, j]))
            # rotation vectors
            ang = np.arccos(np.clip((np.trace(rel, axis1=1, axis2=2) - 1) / 2, -1, 1))
            ax = np.stack([rel[:, 2, 1] - rel[:, 1, 2], rel[:, 0, 2] - rel[:, 2, 0], rel[:, 1, 0] - rel[:, 0, 1]], axis=1)
            nrm = np.linalg.norm(ax, axis=1)
            ok = nrm > 1e-6
            vecs.append(ax[ok] / nrm[ok, None] * ang[ok, None])
        v = np.concatenate(vecs)
        _, sv, vt = np.linalg.svd(v, full_matrices=False)
        axis = vt[0]
        if np.sum(v @ axis) < 0:
            axis = -axis
        share = float(sv[0] ** 2 / np.sum(sv ** 2))
        return axis, share
