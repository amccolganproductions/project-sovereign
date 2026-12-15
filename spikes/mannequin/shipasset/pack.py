"""Ship asset packer (P1): merge a multi-primitive dressed figure GLB into a
single-primitive, single-material ('person') GLB with part indices in COLOR_0.a
and per-part metadata/extras moved into file-level extras.

    python shipasset/pack.py <in_dir> <out_dir> [--only <substring>]
"""
from __future__ import annotations

import argparse
import copy
import os
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import glb  # noqa: E402

PREFIX = "dressed_"
SUFFIX = ".glb"

EXPECTED_ATTRS = {
    "POSITION": (glb.FLOAT, "VEC3"),
    "NORMAL": (glb.FLOAT, "VEC3"),
    "JOINTS_0": (glb.UBYTE, "VEC4"),
    "WEIGHTS_0": (glb.FLOAT, "VEC4"),
    "COLOR_0": (glb.FLOAT, "VEC4"),
}


def _verified_file_extras(js: dict, src_name: str) -> dict:
    root_ex = js.get("extras")
    if not isinstance(root_ex, dict):
        raise ValueError(f"{src_name}: missing root extras dict")
    if "packed" in root_ex or "parts" in root_ex:
        raise ValueError(f"{src_name}: input is already packed")
    mesh_nodes = [n for n in js.get("nodes", []) if "mesh" in n]
    if len(mesh_nodes) != 1 or mesh_nodes[0].get("mesh") != 0:
        raise ValueError(f"{src_name}: expected exactly one mesh node referencing mesh 0")
    scene_idx = js.get("scene", 0)
    scenes = js.get("scenes", [])
    if not (0 <= scene_idx < len(scenes)):
        raise ValueError(f"{src_name}: invalid active scene index {scene_idx}")
    mirrors = {
        "asset": js.get("asset", {}).get("extras"),
        "scene": scenes[scene_idx].get("extras"),
        "mesh_node": mesh_nodes[0].get("extras"),
    }
    for place, ex in mirrors.items():
        if ex != root_ex:
            raise ValueError(f"{src_name}: file extras mismatch between root and {place}")
    return root_ex


def pack_one(in_path: pathlib.Path, out_path: pathlib.Path) -> dict:
    bytes_in = in_path.stat().st_size
    js, acc = glb.read_glb(in_path)
    _, _, skin = glb.load_parts(in_path)

    if len(js.get("meshes", [])) != 1:
        raise ValueError(f"{in_path.name}: expected 1 mesh, got {len(js.get('meshes', []))}")
    prims = js["meshes"][0].get("primitives", [])
    if not prims:
        raise ValueError(f"{in_path.name}: mesh has 0 primitives")
    assert len(prims) <= 255, f"{in_path.name}: at most 255 parts allowed, got {len(prims)}"
    if skin is None or not skin["names"]:
        raise ValueError(f"{in_path.name}: missing skin/joints")

    root_ex = _verified_file_extras(js, in_path.name)
    accessors = js.get("accessors", [])
    materials = js.get("materials", [])

    pos_list, nrm_list, jnt_list, wgt_list, col_list, idx_list = [], [], [], [], [], []
    parts_meta = []
    verts_in = 0
    v_offset = 0

    for i, prim in enumerate(prims):
        if prim.get("mode", 4) != 4:
            raise ValueError(f"{in_path.name} part {i}: non-triangle primitive mode {prim.get('mode')}")
        if "material" not in prim:
            raise ValueError(f"{in_path.name} part {i}: primitive has no material")
        if "indices" not in prim:
            raise ValueError(f"{in_path.name} part {i}: primitive has no indices")

        attrs = prim.get("attributes", {})
        if set(attrs.keys()) != set(EXPECTED_ATTRS.keys()):
            raise ValueError(
                f"{in_path.name} part {i}: unexpected attributes {sorted(attrs.keys())}"
            )
        for attr_name, (exp_comp, exp_type) in EXPECTED_ATTRS.items():
            am = accessors[attrs[attr_name]]
            if am.get("componentType") != exp_comp or am.get("type") != exp_type:
                raise ValueError(
                    f"{in_path.name} part {i} {attr_name}: expected ({exp_comp}, {exp_type}), "
                    f"got ({am.get('componentType')}, {am.get('type')})"
                )
            if am.get("normalized", False):
                raise ValueError(f"{in_path.name} part {i} {attr_name}: unexpected normalized=True")

        raw_pos = acc(attrs["POSITION"])
        raw_nrm = acc(attrs["NORMAL"])
        raw_jnt = acc(attrs["JOINTS_0"])
        raw_wgt = acc(attrs["WEIGHTS_0"])
        raw_col = acc(attrs["COLOR_0"])
        n_v = int(raw_pos.shape[0])
        for name_arr, arr in (
            ("NORMAL", raw_nrm),
            ("JOINTS_0", raw_jnt),
            ("WEIGHTS_0", raw_wgt),
            ("COLOR_0", raw_col),
        ):
            if int(arr.shape[0]) != n_v:
                raise ValueError(
                    f"{in_path.name} part {i}: {name_arr} count {arr.shape[0]} != POSITION count {n_v}"
                )

        raw_idx = acc(prim["indices"])
        if raw_idx.ndim != 1 or raw_idx.size % 3 != 0:
            raise ValueError(f"{in_path.name} part {i}: invalid index count {raw_idx.size}")
        idx = raw_idx.reshape(-1, 3)
        if idx.size > 0:
            idx_min = int(idx.min())
            idx_max = int(idx.max())
            if idx_min < 0 or idx_max >= n_v:
                raise ValueError(
                    f"{in_path.name} part {i}: index range [{idx_min}, {idx_max}] outside [0, {n_v})"
                )

        used = np.zeros(n_v, dtype=bool)
        if idx.size > 0:
            used[idx.ravel()] = True
        keep = np.flatnonzero(used)
        remap = np.full(n_v, -1, dtype=np.int64)
        remap[keep] = np.arange(len(keep), dtype=np.int64)
        mapped_idx = (remap[idx] + v_offset).astype(np.uint32)

        col = raw_col[keep].copy()
        col[:, 3] = np.float32(i / 255.0)

        pos_list.append(raw_pos[keep])
        nrm_list.append(raw_nrm[keep])
        jnt_list.append(raw_jnt[keep])
        wgt_list.append(raw_wgt[keep])
        col_list.append(col)
        idx_list.append(mapped_idx)

        mat_idx = prim["material"]
        if not (0 <= mat_idx < len(materials)) or "name" not in materials[mat_idx]:
            raise ValueError(f"{in_path.name} part {i}: invalid material index {mat_idx}")
        mat_name = materials[mat_idx]["name"]
        prim_extras = copy.deepcopy(prim["extras"]) if "extras" in prim else {}

        parts_meta.append({
            "index": i,
            "name": mat_name,
            "extras": prim_extras,
            "vertices": int(len(keep)),
            "triangles": int(len(idx)),
        })
        verts_in += n_v
        v_offset += int(len(keep))

    if v_offset == 0:
        raise ValueError(f"{in_path.name}: 0 surviving vertices across all parts")

    all_pos = np.concatenate(pos_list, axis=0)
    all_nrm = np.concatenate(nrm_list, axis=0)
    all_jnt = np.concatenate(jnt_list, axis=0)
    all_wgt = np.concatenate(wgt_list, axis=0)
    all_col = np.concatenate(col_list, axis=0)
    all_idx = np.concatenate(idx_list, axis=0)

    worlds = glb.pose_worlds(skin)
    joints = [
        {"name": skin["names"][k], "parent": skin["parents"][k], "world": worlds[k]}
        for k in range(len(skin["names"]))
    ]

    out_extras = copy.deepcopy(root_ex)
    out_extras["packed"] = 1
    out_extras["parts"] = parts_meta

    packed_part = {
        "name": "person",
        "positions": all_pos,
        "normals": all_nrm,
        "joints": all_jnt,
        "weights": all_wgt,
        "colors": all_col,
        "indices": all_idx,
        "extras": {},
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.parent / f".{out_path.name}.tmp.{os.getpid()}"
    try:
        bytes_out = glb.write_glb(tmp_path, [packed_part], joints, file_extras=out_extras)
        os.replace(tmp_path, out_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    return {
        "soul_name": str(root_ex.get("name", "")),
        "parts": len(prims),
        "verts_in": verts_in,
        "verts_out": v_offset,
        "triangles": int(len(all_idx)),
        "joints": len(joints),
        "bytes_in": bytes_in,
        "bytes_out": bytes_out,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pack dressed_*.glb figures into single-primitive packed_*.glb assets.")
    ap.add_argument("in_dir", type=pathlib.Path, help="Input directory containing dressed_*.glb")
    ap.add_argument("out_dir", type=pathlib.Path, help="Output directory for packed_*.glb")
    ap.add_argument("--only", type=str, default=None, help="Only process files whose name contains this substring")
    args = ap.parse_args(argv)

    if not args.in_dir.is_dir():
        print(f"ERROR: input directory does not exist: {args.in_dir}", file=sys.stderr, flush=True)
        return 1

    inputs = sorted(args.in_dir.glob(f"{PREFIX}*{SUFFIX}"))
    if args.only is not None:
        inputs = [p for p in inputs if args.only in p.name]
    if not inputs:
        msg = f" matching {args.only!r}" if args.only is not None else ""
        print(f"ERROR: no {PREFIX}*{SUFFIX} files found in {args.in_dir}{msg}", file=sys.stderr, flush=True)
        return 1

    failed = 0
    for in_path in inputs:
        rest = in_path.name[len(PREFIX):]
        out_path = args.out_dir / f"packed_{rest}"
        try:
            st = pack_one(in_path, out_path)
            label = f"{out_path.name} ({st['soul_name']})" if st["soul_name"] else out_path.name
            print(
                f"{label} | parts={st['parts']} | verts={st['verts_in']}->{st['verts_out']} "
                f"| tris={st['triangles']} | joints={st['joints']} | bytes={st['bytes_in']}->{st['bytes_out']}",
                flush=True,
            )
        except Exception as exc:
            failed += 1
            print(f"FAIL {in_path.name}: {type(exc).__name__}: {exc}", flush=True)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
