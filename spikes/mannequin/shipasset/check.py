"""Verification script for shipasset/pack.py: proves every packed_*.glb matches
its source dressed_*.glb bit-for-bit on geometry/skinning/RGB data, carries the
expected part index in COLOR_0.a, has no unreferenced vertices, and preserves
joints, inverse bind matrices, file extras, and per-part extras.

    python shipasset/check.py <in_dir> <out_dir>
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import glb  # noqa: E402

IN_PREFIX = "dressed_"
OUT_PREFIX = "packed_"
SUFFIX = ".glb"
ATTR_NAMES = ("POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0", "COLOR_0")


def _bits_equal(a: np.ndarray, b: np.ndarray) -> bool:
    if a.dtype != b.dtype or a.shape != b.shape:
        return False
    ac = np.ascontiguousarray(a)
    bc = np.ascontiguousarray(b)
    return bool(np.array_equal(ac.view(np.uint8), bc.view(np.uint8)))


def _strict_equal(a, b) -> bool:
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(_strict_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(_strict_equal(x, y) for x, y in zip(a, b))
    return a == b


def _extras_mirrors(js: dict) -> tuple[dict[str, object], list[str]]:
    errs: list[str] = []
    mesh_nodes = [n for n in js.get("nodes", []) if "mesh" in n]
    if len(mesh_nodes) != 1 or mesh_nodes[0].get("mesh") != 0:
        errs.append(f"expected 1 mesh node referencing mesh 0, got {len(mesh_nodes)}")
        mesh_ex = None
    else:
        mesh_ex = mesh_nodes[0].get("extras")
    scene_idx = js.get("scene", 0)
    scenes = js.get("scenes", [])
    scene_ex = scenes[scene_idx].get("extras") if 0 <= scene_idx < len(scenes) else None
    mirrors = {
        "root": js.get("extras"),
        "asset": js.get("asset", {}).get("extras"),
        "scene": scene_ex,
        "mesh_node": mesh_ex,
    }
    return mirrors, errs


def check_pair(in_path: pathlib.Path, out_path: pathlib.Path) -> tuple[list[str], str]:
    errors: list[str] = []
    if not out_path.is_file():
        return [f"missing output file {out_path.name}"], ""

    in_js, in_acc = glb.read_glb(in_path)
    _, _, in_skin = glb.load_parts(in_path)
    out_js, out_acc = glb.read_glb(out_path)
    _, _, out_skin = glb.load_parts(out_path)

    # 1. Mesh, single primitive, single 'person' material, 5 attributes only
    if len(out_js.get("meshes", [])) != 1:
        errors.append(f"expected 1 mesh, got {len(out_js.get('meshes', []))}")
        return errors, ""
    out_prims = out_js["meshes"][0].get("primitives", [])
    if len(out_prims) != 1:
        errors.append(f"expected 1 primitive, got {len(out_prims)}")
        return errors, ""
    out_mats = out_js.get("materials", [])
    if len(out_mats) != 1 or out_mats[0].get("name") != "person":
        errors.append(f"expected 1 material named 'person', got {[m.get('name') for m in out_mats]}")
    out_prim = out_prims[0]
    if out_prim.get("mode", 4) != 4:
        errors.append(f"output primitive mode {out_prim.get('mode')} != 4")
    if out_prim.get("material") != 0:
        errors.append(f"output primitive material {out_prim.get('material')} != 0")
    if "extras" in out_prim or (out_mats and "extras" in out_mats[0]):
        errors.append("output primitive/material should not carry per-part extras")

    out_attrs = out_prim.get("attributes", {})
    if set(out_attrs.keys()) != set(ATTR_NAMES):
        errors.append(f"output attributes {sorted(out_attrs.keys())} != {sorted(ATTR_NAMES)}")
        return errors, ""

    in_prims = in_js["meshes"][0]["primitives"]
    if len(in_prims) > 255:
        errors.append(f"input has {len(in_prims)} primitives (> 255)")

    for attr_name in ATTR_NAMES:
        oa = out_js["accessors"][out_attrs[attr_name]]
        for pi, ip in enumerate(in_prims):
            ia = in_js["accessors"][ip["attributes"][attr_name]]
            if (
                oa.get("componentType") != ia.get("componentType")
                or oa.get("type") != ia.get("type")
                or bool(oa.get("normalized", False)) != bool(ia.get("normalized", False))
            ):
                errors.append(f"accessor mismatch on {attr_name} vs input part {pi}")
                break

    out_pos = out_acc(out_attrs["POSITION"])
    out_nrm = out_acc(out_attrs["NORMAL"])
    out_jnt = out_acc(out_attrs["JOINTS_0"])
    out_wgt = out_acc(out_attrs["WEIGHTS_0"])
    out_col = out_acc(out_attrs["COLOR_0"])
    n_out_verts = int(out_pos.shape[0])
    for name_arr, arr in (
        ("NORMAL", out_nrm),
        ("JOINTS_0", out_jnt),
        ("WEIGHTS_0", out_wgt),
        ("COLOR_0", out_col),
    ):
        if int(arr.shape[0]) != n_out_verts:
            errors.append(f"output {name_arr} vertex count {arr.shape[0]} != {n_out_verts}")
            return errors, ""

    out_idx_raw = out_acc(out_prim["indices"])
    if out_idx_raw.ndim != 1 or out_idx_raw.size % 3 != 0:
        errors.append(f"output index buffer size {out_idx_raw.size} not divisible by 3")
        return errors, ""
    out_idx = out_idx_raw.reshape(-1, 3)

    # 2. Triangle count equals sum of input
    in_tris_list = [in_acc(p["indices"]).reshape(-1, 3) for p in in_prims]
    sum_in_tris = sum(int(len(t)) for t in in_tris_list)
    if int(len(out_idx)) != sum_in_tris:
        errors.append(f"triangle count {len(out_idx)} != input sum {sum_in_tris}")
        return errors, ""

    # 3. No unreferenced vertex remains
    if n_out_verts == 0:
        errors.append("output has 0 vertices")
        return errors, ""
    if out_idx.size > 0 and (int(out_idx.min()) < 0 or int(out_idx.max()) >= n_out_verts):
        errors.append(f"output indices out of bounds [0, {n_out_verts})")
        return errors, ""
    ref_mask = np.zeros(n_out_verts, dtype=bool)
    if out_idx.size > 0:
        ref_mask[out_idx.ravel()] = True
    unref_count = int((~ref_mask).sum())
    if unref_count != 0:
        errors.append(f"{unref_count} unreferenced vertices remain in output")

    # 4. File extras & mirrored places & parts metadata
    in_mirrors, in_m_errs = _extras_mirrors(in_js)
    out_mirrors, out_m_errs = _extras_mirrors(out_js)
    errors.extend(in_m_errs)
    errors.extend(out_m_errs)

    in_ex = in_mirrors["root"]
    out_ex = out_mirrors["root"]
    if not isinstance(in_ex, dict) or not isinstance(out_ex, dict):
        errors.append("missing root extras dict")
        return errors, ""
    for place in ("asset", "scene", "mesh_node"):
        if in_mirrors[place] is not None:
            if not _strict_equal(out_mirrors[place], out_ex):
                errors.append(f"output extras mirror mismatch at {place}")
        elif out_mirrors[place] is not None:
            errors.append(f"unexpected output extras mirror at {place}")

    if type(out_ex.get("packed")) is not int or out_ex.get("packed") != 1:
        errors.append(f"expected extras.packed == 1 (int), got {out_ex.get('packed')!r}")
    parts_meta = out_ex.get("parts")
    if not isinstance(parts_meta, list) or len(parts_meta) != len(in_prims):
        errors.append(
            f"expected extras.parts list of len {len(in_prims)}, got "
            f"{len(parts_meta) if isinstance(parts_meta, list) else type(parts_meta).__name__}"
        )
        parts_meta = None

    in_ex_base = {k: v for k, v in in_ex.items() if k not in ("packed", "parts")}
    out_ex_base = {k: v for k, v in out_ex.items() if k not in ("packed", "parts")}
    if not _strict_equal(in_ex_base, out_ex_base):
        errors.append("file extras (excluding 'packed' and 'parts') differ from input")

    # 5. Walk triangles in order per part: bit-identical corners, COLOR_0.a, relative vertex order, parts[i].extras
    t_cursor = 0
    v_cursor = 0
    in_mats = in_js.get("materials", [])
    for i, (in_prim, in_idx) in enumerate(zip(in_prims, in_tris_list)):
        ia = in_prim["attributes"]
        in_pos = in_acc(ia["POSITION"])
        in_nrm = in_acc(ia["NORMAL"])
        in_jnt = in_acc(ia["JOINTS_0"])
        in_wgt = in_acc(ia["WEIGHTS_0"])
        in_col = in_acc(ia["COLOR_0"])

        n_t = int(len(in_idx))
        out_sub_idx = out_idx[t_cursor : t_cursor + n_t]
        t_cursor += n_t

        # Bit-identical corner attributes walking triangles in order
        if not _bits_equal(in_pos[in_idx], out_pos[out_sub_idx]):
            errors.append(f"part {i}: POSITION corners not bit-identical")
        if not _bits_equal(in_nrm[in_idx], out_nrm[out_sub_idx]):
            errors.append(f"part {i}: NORMAL corners not bit-identical")
        if not _bits_equal(in_jnt[in_idx], out_jnt[out_sub_idx]):
            errors.append(f"part {i}: JOINTS_0 corners not bit-identical")
        if not _bits_equal(in_wgt[in_idx], out_wgt[out_sub_idx]):
            errors.append(f"part {i}: WEIGHTS_0 corners not bit-identical")
        if not _bits_equal(in_col[in_idx][..., :3], out_col[out_sub_idx][..., :3]):
            errors.append(f"part {i}: COLOR_0.rgb corners not bit-identical")

        # Surviving vertices, relative order, and COLOR_0.a * 255 rounding to part index
        used = np.zeros(len(in_pos), dtype=bool)
        if in_idx.size > 0:
            used[in_idx.ravel()] = True
        keep = np.flatnonzero(used)
        n_v_keep = int(len(keep))
        remap = np.full(len(in_pos), -1, dtype=np.int64)
        remap[keep] = np.arange(n_v_keep, dtype=np.int64)
        expected_sub_idx = (remap[in_idx] + v_cursor).astype(out_idx.dtype)
        if not np.array_equal(out_sub_idx, expected_sub_idx):
            errors.append(f"part {i}: surviving vertex order or index offset changed")

        part_alpha_slice = out_col[v_cursor : v_cursor + n_v_keep, 3].astype(np.float64)
        if n_v_keep > 0:
            rounded_slice = np.rint(part_alpha_slice * 255.0).astype(np.int64)
            if not bool(np.all(rounded_slice == i)):
                errors.append(f"part {i}: COLOR_0.a * 255 did not round to {i} on vertex slice")
        if n_t > 0:
            corner_alpha = out_col[out_sub_idx][..., 3].astype(np.float64)
            if not bool(np.all(np.rint(corner_alpha * 255.0).astype(np.int64) == i)):
                errors.append(f"part {i}: COLOR_0.a * 255 did not round to {i} on triangle corners")

        if parts_meta is not None:
            pm = parts_meta[i]
            expected_keys = {"index", "name", "extras", "vertices", "triangles"}
            if not isinstance(pm, dict) or set(pm.keys()) != expected_keys:
                errors.append(f"part {i}: parts[{i}] keys != {sorted(expected_keys)}")
            else:
                if type(pm["index"]) is not int or pm["index"] != i:
                    errors.append(f"part {i}: parts[{i}].index == {pm['index']!r} != {i}")
                exp_name = in_mats[in_prim["material"]]["name"]
                if pm["name"] != exp_name:
                    errors.append(f"part {i}: parts[{i}].name == {pm['name']!r} != {exp_name!r}")
                exp_extras = in_prim.get("extras", {})
                if not _strict_equal(pm["extras"], exp_extras):
                    errors.append(f"part {i}: parts[{i}].extras != input primitive extras")
                if type(pm["vertices"]) is not int or pm["vertices"] != n_v_keep:
                    errors.append(f"part {i}: parts[{i}].vertices == {pm['vertices']!r} != {n_v_keep}")
                if type(pm["triangles"]) is not int or pm["triangles"] != n_t:
                    errors.append(f"part {i}: parts[{i}].triangles == {pm['triangles']!r} != {n_t}")

        v_cursor += n_v_keep

    if v_cursor != n_out_verts:
        errors.append(f"sum of surviving part vertices {v_cursor} != output vertices {n_out_verts}")

    # 6. Skin, joints, node hierarchy, and inverse bind matrices
    if in_skin is None or out_skin is None:
        errors.append("missing skin on input or output")
    else:
        if in_skin["names"] != out_skin["names"]:
            errors.append("joint names/order differ")
        if in_skin["parents"] != out_skin["parents"]:
            errors.append("joint parent hierarchy differs")
        in_sk = in_js.get("skins", [])
        out_sk = out_js.get("skins", [])
        if len(in_sk) != 1 or len(out_sk) != 1:
            errors.append(f"expected 1 skin, got in={len(in_sk)} out={len(out_sk)}")
        else:
            for sk_key in ("name", "joints", "skeleton"):
                if in_sk[0].get(sk_key) != out_sk[0].get(sk_key):
                    errors.append(f"skin.{sk_key} differs")
        if in_js.get("scenes", [{}])[0].get("nodes") != out_js.get("scenes", [{}])[0].get("nodes"):
            errors.append("scene root nodes differ")
        in_nodes = in_js.get("nodes", [])
        out_nodes = out_js.get("nodes", [])
        if len(in_nodes) != len(out_nodes):
            errors.append(f"node count {len(out_nodes)} != {len(in_nodes)}")
        else:
            for ni, (na, nb) in enumerate(zip(in_nodes, out_nodes)):
                for nk in ("name", "children", "mesh", "skin"):
                    if na.get(nk) != nb.get(nk):
                        errors.append(f"node {ni} field {nk!r} differs")
                        break
        for ji, ((ta, qa), (tb, qb)) in enumerate(zip(in_skin["local"], out_skin["local"])):
            if not np.allclose(ta, tb, rtol=0.0, atol=1e-12):
                errors.append(f"joint {ji} ({in_skin['names'][ji]}) local translation differs")
                break
            q_diff = min(float(np.max(np.abs(qa - qb))), float(np.max(np.abs(qa + qb))))
            if q_diff > 1e-12:
                errors.append(f"joint {ji} ({in_skin['names'][ji]}) local rotation differs ({q_diff:.2e})")
                break
        if not np.allclose(glb.pose_worlds(in_skin), glb.pose_worlds(out_skin), rtol=0.0, atol=1e-12):
            errors.append("rest joint world matrices differ")
        if in_skin["ibm"].shape != out_skin["ibm"].shape or not np.allclose(
            in_skin["ibm"], out_skin["ibm"], rtol=0.0, atol=1e-6
        ):
            max_ibm_err = (
                float(np.max(np.abs(in_skin["ibm"] - out_skin["ibm"])))
                if in_skin["ibm"].shape == out_skin["ibm"].shape
                else float("inf")
            )
            errors.append(f"inverseBindMatrices differ (max err {max_ibm_err:.2e})")

    soul_name = str(in_ex.get("name", ""))
    n_joints = len(out_skin["names"]) if out_skin is not None else 0
    detail = (
        f"{out_path.name}"
        + (f" ({soul_name})" if soul_name else "")
        + f" [{len(in_prims)} parts, {n_out_verts} verts, {len(out_idx)} tris, {n_joints} joints]"
    )
    return errors, detail


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify packed_*.glb files against source dressed_*.glb files.")
    ap.add_argument("in_dir", type=pathlib.Path, help="Input directory containing dressed_*.glb")
    ap.add_argument("out_dir", type=pathlib.Path, help="Output directory containing packed_*.glb")
    ap.add_argument("--only", type=str, default=None, help="Only check files whose name contains this substring")
    args = ap.parse_args(argv)

    if not args.in_dir.is_dir():
        print(f"FAIL: input directory does not exist: {args.in_dir}", flush=True)
        return 1
    if not args.out_dir.is_dir():
        print(f"FAIL: output directory does not exist: {args.out_dir}", flush=True)
        return 1

    inputs = sorted(args.in_dir.glob(f"{IN_PREFIX}*{SUFFIX}"))
    if args.only is not None:
        inputs = [p for p in inputs if args.only in p.name]
    if not inputs:
        print(f"FAIL: no {IN_PREFIX}*{SUFFIX} files found in {args.in_dir}", flush=True)
        return 1

    passed = 0
    failed = 0
    for in_path in inputs:
        rest = in_path.name[len(IN_PREFIX):]
        out_path = args.out_dir / f"{OUT_PREFIX}{rest}"
        try:
            errs, detail = check_pair(in_path, out_path)
        except Exception as exc:
            errs = [f"{type(exc).__name__}: {exc}"]
            detail = out_path.name
        if errs:
            failed += 1
            print(f"FAIL  {detail or out_path.name} -- {'; '.join(errs)}", flush=True)
        else:
            passed += 1
            print(f"PASS  {detail}", flush=True)

    total = passed + failed
    print(f"TOTAL: {passed}/{total} passed, {failed} failed", flush=True)
    return 0 if (failed == 0 and total > 0) else 1


if __name__ == "__main__":
    sys.exit(main())
