"""A small, dependency-free glTF 2.0 binary writer for the mannequin contract,
plus a reader and a linear-blend skinner that work FROM THE FILE -- so every
preview is a check of what was actually written, not of the arrays in memory.

Conventions (see CONTRACT.md): Y-up, metres, +Z forward, one skin, one mesh with
one primitive per part, per-vertex POSITION NORMAL JOINTS_0 WEIGHTS_0 COLOR_0
and nothing else.
"""
from __future__ import annotations

import json
import struct

import numpy as np

FLOAT, UBYTE, USHORT, UINT = 5126, 5121, 5123, 5125
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963


# ---------------------------------------------------------------------------
# quaternion / matrix helpers (quaternions are glTF order: x, y, z, w)
# ---------------------------------------------------------------------------
def mat_to_quat(R):
    R = np.asarray(R, dtype=np.float64)
    t = np.trace(R)
    if t > 0:
        s = np.sqrt(t + 1.0) * 2
        w = 0.25 * s
        x = (R[2, 1] - R[1, 2]) / s
        y = (R[0, 2] - R[2, 0]) / s
        z = (R[1, 0] - R[0, 1]) / s
    elif R[0, 0] > R[1, 1] and R[0, 0] > R[2, 2]:
        s = np.sqrt(1.0 + R[0, 0] - R[1, 1] - R[2, 2]) * 2
        w = (R[2, 1] - R[1, 2]) / s
        x = 0.25 * s
        y = (R[0, 1] + R[1, 0]) / s
        z = (R[0, 2] + R[2, 0]) / s
    elif R[1, 1] > R[2, 2]:
        s = np.sqrt(1.0 + R[1, 1] - R[0, 0] - R[2, 2]) * 2
        w = (R[0, 2] - R[2, 0]) / s
        x = (R[0, 1] + R[1, 0]) / s
        y = 0.25 * s
        z = (R[1, 2] + R[2, 1]) / s
    else:
        s = np.sqrt(1.0 + R[2, 2] - R[0, 0] - R[1, 1]) * 2
        w = (R[1, 0] - R[0, 1]) / s
        x = (R[0, 2] + R[2, 0]) / s
        y = (R[1, 2] + R[2, 1]) / s
        z = 0.25 * s
    q = np.array([x, y, z, w])
    q /= np.linalg.norm(q)
    if q[3] < 0:
        q = -q
    return q


def quat_to_mat(q):
    x, y, z, w = np.asarray(q, dtype=np.float64) / np.linalg.norm(q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    ])


def axis_angle_quat(axis, deg):
    axis = np.asarray(axis, dtype=np.float64)
    axis = axis / np.linalg.norm(axis)
    h = np.radians(deg) / 2
    return np.array([*(axis * np.sin(h)), np.cos(h)])


def trs(t, q):
    M = np.eye(4)
    M[:3, :3] = quat_to_mat(q)
    M[:3, 3] = t
    return M


# ---------------------------------------------------------------------------
# writer
# ---------------------------------------------------------------------------
class _Buf:
    def __init__(self):
        self.data = bytearray()
        self.views = []
        self.accessors = []

    def add(self, arr, comp, typ, target=None, minmax=False, normalized=False):
        arr = np.ascontiguousarray(arr)
        while len(self.data) % 4:
            self.data += b"\0"
        off = len(self.data)
        raw = arr.tobytes()
        self.data += raw
        view = {"buffer": 0, "byteOffset": off, "byteLength": len(raw)}
        if target:
            view["target"] = target
        self.views.append(view)
        count = arr.shape[0] if typ != "SCALAR" else arr.size
        acc = {"bufferView": len(self.views) - 1, "componentType": comp,
               "count": int(count), "type": typ}
        if normalized:
            acc["normalized"] = True
        if minmax:
            a2 = arr.reshape(count, -1)
            acc["min"] = [float(v) for v in a2.min(axis=0)]
            acc["max"] = [float(v) for v in a2.max(axis=0)]
        self.accessors.append(acc)
        return len(self.accessors) - 1


def write_glb(path, parts, joints, file_extras=None, skinned=True, animations=None):
    """
    parts : list of dict(name, positions (N,3), normals (N,3), colors (N,4),
            joints (N,4) int, weights (N,4), indices (M,3), extras dict,
            base_color (r,g,b,a) optional)
    joints: list of dict(name, parent (-1 for the root), world (4x4 rest
            transform in the glTF frame)); the inverse bind matrix of each is
            inv(world). Ignored when skinned=False.
    """
    buf = _Buf()
    gltf = {"asset": {"version": "2.0", "generator": "sovereign mannequin bake"},
            "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
            "materials": [], "accessors": buf.accessors, "bufferViews": buf.views,
            "buffers": [{"byteLength": 0}]}
    prims = []
    for p in parts:
        attrs = {
            "POSITION": buf.add(p["positions"].astype(np.float32), FLOAT, "VEC3", ARRAY_BUFFER, minmax=True),
            "NORMAL": buf.add(p["normals"].astype(np.float32), FLOAT, "VEC3", ARRAY_BUFFER),
        }
        if skinned:
            attrs["JOINTS_0"] = buf.add(p["joints"].astype(np.uint8), UBYTE, "VEC4", ARRAY_BUFFER)
            attrs["WEIGHTS_0"] = buf.add(p["weights"].astype(np.float32), FLOAT, "VEC4", ARRAY_BUFFER)
        attrs["COLOR_0"] = buf.add(p["colors"].astype(np.float32), FLOAT, "VEC4", ARRAY_BUFFER)
        idx = buf.add(p["indices"].astype(np.uint32).reshape(-1), UINT, "SCALAR", ELEMENT_ARRAY_BUFFER)
        mat = {
            "name": p["name"],
            "pbrMetallicRoughness": {"baseColorFactor": list(p.get("base_color", (0.8, 0.8, 0.8, 1.0))),
                                     "metallicFactor": 0.0, "roughnessFactor": 0.9},
        }
        if p.get("extras"):
            # mirrored from the primitive: Babylon's ExtrasAsMetadata surfaces
            # MATERIAL extras (material.metadata.gltf.extras) but not primitive ones
            mat["extras"] = p["extras"]
        gltf["materials"].append(mat)
        prim = {"attributes": attrs, "indices": idx, "mode": 4,
                "material": len(gltf["materials"]) - 1}
        if p.get("extras"):
            prim["extras"] = p["extras"]
        prims.append(prim)
    gltf["meshes"].append({"name": "mannequin", "primitives": prims})
    mesh_node = {"name": "mannequin", "mesh": 0}
    gltf["nodes"].append(mesh_node)
    gltf["scenes"][0]["nodes"].append(0)
    if skinned:
        base = len(gltf["nodes"])
        worlds = [np.asarray(j["world"], dtype=np.float64) for j in joints]
        for i, j in enumerate(joints):
            W = worlds[i]
            L = W if j["parent"] < 0 else np.linalg.inv(worlds[j["parent"]]) @ W
            node = {"name": j["name"],
                    "translation": [float(v) for v in L[:3, 3]],
                    "rotation": [float(v) for v in mat_to_quat(L[:3, :3])]}
            kids = [base + k for k, jj in enumerate(joints) if jj["parent"] == i]
            if kids:
                node["children"] = kids
            gltf["nodes"].append(node)
        ibm = np.stack([np.linalg.inv(W).T for W in worlds]).astype(np.float32)  # column-major
        ibm_acc = buf.add(ibm.reshape(len(joints), 16), FLOAT, "MAT4")
        roots = [base + i for i, j in enumerate(joints) if j["parent"] < 0]
        gltf["skins"] = [{"name": "mannequin", "inverseBindMatrices": ibm_acc,
                          "joints": [base + i for i in range(len(joints))], "skeleton": roots[0]}]
        mesh_node["skin"] = 0
        gltf["scenes"][0]["nodes"] += roots
    if skinned and animations:
        # PREVIEW USE ONLY (the contract GLBs carry no animation): each pose as a
        # one-key rotation track per joint, so an independent consumer (Blender)
        # can pose the skin itself and be compared with our own skinner.
        gltf["animations"] = []
        tin = buf.add(np.array([0.0], np.float32), FLOAT, "SCALAR", minmax=True)
        for anim in animations:
            samplers, channels = [], []
            for jn, q in anim["rotations"].items():
                k = [j["name"] for j in joints].index(jn)
                out_acc = buf.add(np.asarray([q], np.float32), FLOAT, "VEC4")
                samplers.append({"input": tin, "output": out_acc, "interpolation": "STEP"})
                channels.append({"sampler": len(samplers) - 1,
                                 "target": {"node": base + k, "path": "rotation"}})
            gltf["animations"].append({"name": anim["name"], "samplers": samplers,
                                       "channels": channels})
    if file_extras:
        # the contract's "file-level extras": on the glTF root, and mirrored on
        # the asset, the scene and the mesh node (Babylon's ExtrasAsMetadata
        # surfaces NODE extras as mesh.metadata.gltf.extras)
        gltf["extras"] = file_extras
        gltf["asset"]["extras"] = file_extras
        gltf["scenes"][0]["extras"] = file_extras
        mesh_node["extras"] = file_extras
    while len(buf.data) % 4:
        buf.data += b"\0"
    gltf["buffers"][0]["byteLength"] = len(buf.data)
    js = json.dumps(gltf, separators=(",", ":")).encode()
    while len(js) % 4:
        js += b" "
    total = 12 + 8 + len(js) + 8 + len(buf.data)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A))
        f.write(js)
        f.write(struct.pack("<II", len(buf.data), 0x004E4942))
        f.write(buf.data)
    return total


# ---------------------------------------------------------------------------
# reader + skinner (verification: everything is read back from the file)
# ---------------------------------------------------------------------------
_NP = {FLOAT: np.float32, UBYTE: np.uint8, USHORT: np.uint16, UINT: np.uint32}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    raw = open(path, "rb").read()
    magic, ver, total = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67 and ver == 2 and total == len(raw)
    jl, jt = struct.unpack_from("<II", raw, 12)
    js = json.loads(raw[20:20 + jl])
    bl, bt = struct.unpack_from("<II", raw, 20 + jl)
    bin_ = raw[28 + jl:28 + jl + bl]

    def acc(i):
        a = js["accessors"][i]
        v = js["bufferViews"][a["bufferView"]]
        n = _NC[a["type"]]
        arr = np.frombuffer(bin_, dtype=_NP[a["componentType"]], count=a["count"] * n,
                            offset=v.get("byteOffset", 0) + a.get("byteOffset", 0))
        return arr.reshape(a["count"], n) if n > 1 else arr

    return js, acc


def load_parts(path):
    """-> (json, parts[list of dict of arrays], joint info or None)."""
    js, acc = read_glb(path)
    parts = []
    for prim in js["meshes"][0]["primitives"]:
        a = prim["attributes"]
        parts.append({
            "name": js["materials"][prim["material"]]["name"],
            "extras": prim.get("extras", {}),
            "positions": acc(a["POSITION"]).astype(np.float64),
            "normals": acc(a["NORMAL"]).astype(np.float64),
            "colors": acc(a["COLOR_0"]).astype(np.float64),
            "joints": acc(a["JOINTS_0"]).astype(np.int64) if "JOINTS_0" in a else None,
            "weights": acc(a["WEIGHTS_0"]).astype(np.float64) if "WEIGHTS_0" in a else None,
            "indices": acc(prim["indices"]).reshape(-1, 3).astype(np.int64),
            "attribute_names": sorted(a.keys()),
        })
    skin = None
    if js.get("skins"):
        s = js["skins"][0]
        names = [js["nodes"][n]["name"] for n in s["joints"]]
        parent = {}
        for ni, node in enumerate(js["nodes"]):
            for c in node.get("children", []):
                parent[c] = ni
        jparents = [s["joints"].index(parent[n]) if n in parent and parent[n] in s["joints"] else -1
                    for n in s["joints"]]
        local = [(np.array(js["nodes"][n].get("translation", [0, 0, 0])),
                  np.array(js["nodes"][n].get("rotation", [0, 0, 0, 1]))) for n in s["joints"]]
        ibm = acc(s["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1).astype(np.float64)
        skin = {"names": names, "parents": jparents, "local": local, "ibm": ibm}
    return js, parts, skin


def pose_worlds(skin, pose=None):
    """World transforms of every joint with local rotations replaced by
    pose[name] (absolute LOCAL quaternion) where given, and the root translated
    by pose['__root_translation__'] if given."""
    pose = pose or {}
    W = [None] * len(skin["names"])
    order = sorted(range(len(W)), key=lambda i: _depth(skin["parents"], i))
    for i in order:
        t, q = skin["local"][i]
        name = skin["names"][i]
        if name in pose:
            q = pose[name]
        if skin["parents"][i] < 0 and "__root_translation__" in pose:
            t = t + np.asarray(pose["__root_translation__"])
        L = trs(t, q)
        W[i] = L if skin["parents"][i] < 0 else W[skin["parents"][i]] @ L
    return np.stack(W)


def _depth(parents, i):
    d = 0
    while parents[i] >= 0:
        i = parents[i]
        d += 1
    return d


def skin_part(part, skin, worlds):
    M = worlds @ skin["ibm"]                                  # joint matrices
    P = np.c_[part["positions"], np.ones(len(part["positions"]))]
    out = np.zeros((len(P), 3))
    nrm = np.zeros((len(P), 3))
    for k in range(4):
        Mk = M[part["joints"][:, k]]
        w = part["weights"][:, k:k + 1]
        out += w * np.einsum("nij,nj->ni", Mk, P)[:, :3]
        nrm += w * np.einsum("nij,nj->ni", Mk[:, :3, :3], part["normals"])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    return out, nrm
