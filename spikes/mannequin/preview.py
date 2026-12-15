"""Verify the GLBs by reading them BACK, then render previews with Blender.

    python preview.py bodies            # M1: body_*.glb
    python preview.py dressed           # M2: dressed_*.glb

Verification (from the file, not from memory): pygltflib and trimesh both load
it; the attribute set is exactly the contract's; <= 40 joints; <= 4 influences
summing to 1; feet on y = 0; the figure faces +Z.

Posed previews are skinned by glb.skin_part FROM THE FILE with the tables in
out/poses.json -- authored once on the neutral and applied unchanged to every
soul. One extra check poses the neutral through Blender's own skinning (a
one-key glTF animation) beside ours, so the skin data is proven by an
independent consumer too.
"""
from __future__ import annotations

import json
import subprocess
import sys

import numpy as np

import common
import glb
from common import OUT, PREVIEW

CONTRACT_ATTRS = ["COLOR_0", "JOINTS_0", "NORMAL", "POSITION", "WEIGHTS_0"]


def verify(path):
    import pygltflib
    import trimesh
    g = pygltflib.GLTF2().load_binary(str(path))
    assert len(g.skins) == 1, "one skin"
    js, parts, skin = glb.load_parts(path)
    assert len(skin["names"]) <= 40
    tri = trimesh.load(str(path), force="scene")
    n_tm = sum(len(m.vertices) for m in tri.geometry.values())
    stats = {"joints": len(skin["names"]), "parts": {}}
    ymin = min(p["positions"][:, 1].min() for p in parts)
    for p in parts:
        assert p["attribute_names"] == CONTRACT_ATTRS, p["attribute_names"]
        w = p["weights"]
        assert np.allclose(w.sum(1), 1.0, atol=1e-5), "weights sum to 1"
        assert (p["joints"] < len(skin["names"])).all()
        stats["parts"][p["name"]] = {"vertices": len(p["positions"]), "triangles": len(p["indices"]),
                                     "max_influences": int((w > 0).sum(1).max())}
    body = [p for p in parts if p["name"] == "body"][0]
    # facing +Z: the toes are in front of the heels
    feet = body["positions"][body["positions"][:, 1] < 0.04]
    stats["feet_z_span"] = [round(float(feet[:, 2].min()), 3), round(float(feet[:, 2].max()), 3)]
    stats["y_min"] = round(float(ymin), 5)
    stats["trimesh_vertices"] = n_tm
    stats["extras"] = js.get("extras", {})
    assert abs(ymin) < 1e-4, f"feet not on y=0: {ymin}"
    assert abs(feet[:, 2].max()) > abs(feet[:, 2].min()) * 0.9 and feet[:, 2].max() > 0.05, "faces +Z"
    return stats


def posed_static(path, pose, out_path, drop_to_floor=True):
    js, parts, skin = glb.load_parts(path)
    table = {k: np.array(v) for k, v in pose.items()}
    W = glb.pose_worlds(skin, table)
    sparts = []
    for p in parts:
        V, N = glb.skin_part(p, skin, W)
        sparts.append(dict(p, positions=V, normals=N))
    if drop_to_floor:
        y0 = min(p["positions"][:, 1].min() for p in sparts)
        for p in sparts:
            p["positions"] = p["positions"] - [0, y0, 0]
    for p in sparts:
        p.pop("attribute_names", None)
    glb.write_glb(out_path, sparts, None, js.get("extras"), skinned=False)
    return W


def blender(job, tag):
    jp = PREVIEW / f"job_{tag}.json"
    jp.write_text(json.dumps(job, indent=1))
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P",
                        str(common.HERE / "blender_render.py"), "--", str(jp)],
                       capture_output=True, text=True, timeout=1800)
    done = [l for l in r.stdout.splitlines() if l.startswith("RENDERED")]
    if len(done) != len(job["views"]):
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit(f"blender job {tag} failed")
    return [l.split(" ", 1)[1] for l in done]


def lineup(paths, gap=0.25, axis="x"):
    """Figures side by side along x (for front/back/oblique views) or along z
    (for side views, which look along x)."""
    items, sizes = [], []
    k = 0 if axis == "x" else 2
    for p in paths:
        _, parts, _ = glb.load_parts(p)
        allp = np.concatenate([q["positions"] for q in parts])
        sizes.append(allp[:, k].max() - allp[:, k].min())
    total = sum(sizes) + gap * (len(paths) - 1)
    c = -total / 2
    for p, w in zip(paths, sizes):
        items.append({"glb": str(p), axis: c + w / 2})
        c += w + gap
    return items


def render_set(paths, tag, views, res=(2400, 1000), gap=0.25, mode="shade"):
    """Front-ish views on an x lineup, side views on a z lineup."""
    out = []
    xv = [v for v in views if v != "side"]
    if xv:
        out += blender({"items": lineup(paths, gap, "x"), "res": list(res), "mode": mode, "views": [
            {"out": str(PREVIEW / f"{tag}_{v}.png"), "dir": VIEWS[v]} for v in xv]}, tag)
    if "side" in views:
        out += blender({"items": lineup(paths, gap, "z"), "res": list(res), "mode": mode, "views": [
            {"out": str(PREVIEW / f"{tag}_side.png"), "dir": VIEWS["side"]}]}, tag + "_side")
    return out


VIEWS = {
    "front": [0, 0, 1], "back": [0, 0, -1], "side": [1, 0, 0],
    "threequarter_high": [0.55, 0.9, 0.75], "top": [0.0001, 1, 0.12],
}


def main(kind="bodies"):
    souls = json.loads((OUT / "souls.json").read_text(encoding="utf-8"))
    cids = [s["cid"] for s in souls]
    if kind.startswith("proof_"):
        sets = json.loads((OUT / "proof_sets.json").read_text())
        cids = sets[kind[len("proof_"):]]
        prefix = kind
    else:
        prefix = "body" if kind == "bodies" else "dressed"
    paths = [OUT / f"{prefix}_{c}.glb" for c in cids if (OUT / f"{prefix}_{c}.glb").exists()]
    report = {}
    for p in paths:
        report[p.name] = verify(p)
        print(f"verified {p.name}: {report[p.name]['parts']} joints={report[p.name]['joints']} "
              f"feet z {report[p.name]['feet_z_span']}")
    (PREVIEW / f"verify_{kind}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))

    poses = json.loads((OUT / "poses.json").read_text())
    rendered = []
    res = [2400, 1000]
    # rest pose, straight from the skinned GLBs (Blender's importer does the skin)
    rendered += render_set(paths, f"{kind}_rest", ["front", "side", "back", "threequarter_high"]
                           if kind == "bodies" else ["front", "threequarter_high"])
    # posed, skinned by OUR skinner from the file
    for pose in ("arms_down", "seated"):
        ppaths = []
        for p in paths:
            op = PREVIEW / f"posed_{pose}_{p.stem}.glb"
            posed_static(p, poses[pose], op)
            ppaths.append(op)
        rendered += render_set(ppaths, f"{kind}_{pose}", ["front", "side", "threequarter_high"]
                               + (["back"] if pose == "arms_down" and kind != "bodies" else []))
    if kind == "bodies":
        # heads, close: every body's head from the front, side and above
        heads = []
        for p in paths:
            op = PREVIEW / f"posed_arms_down_{p.stem}.glb"
            heads.append(op)
        # heads, close: crowns aligned at y = 0, framed on the top 40 cm
        for axis, views in (("x", ["front", "threequarter_high", "top"]), ("z", ["side"])):
            items = lineup(heads, 0.08, axis)
            for it, p in zip(items, heads):
                _, parts, _ = glb.load_parts(p)
                it["y"] = -max(q["positions"][:, 1].max() for q in parts)
            rendered += blender({"items": items, "res": [2400, 600], "views": [
                {"out": str(PREVIEW / f"heads_{v}.png"), "dir": VIEWS[v], "frame_above": -0.40}
                for v in views]}, f"heads_{axis}")
        # masks
        rendered += render_set(paths, "bodies_mask_fade", ["side", "front"], mode="mask_fade")
        rendered += render_set(paths, "bodies_mask_ao", ["front", "back"], mode="mask_ao")
        # independent skinning check: Blender poses the neutral from a one-key
        # animation; ours sits beside it
        js, parts, skin = glb.load_parts(OUT / "body_neutral.glb")
        W0 = glb.pose_worlds(skin)
        jl = [{"name": n, "parent": skin["parents"][i], "world": W0[i]} for i, n in enumerate(skin["names"])]
        for p in parts:
            p.pop("attribute_names", None)
        anim_path = PREVIEW / "neutral_seated_anim.glb"
        glb.write_glb(anim_path, parts, jl, js.get("extras"),
                      animations=[{"name": "seated", "rotations": poses["seated"]}])
        ours = PREVIEW / "posed_seated_body_neutral_nodrop.glb"
        posed_static(OUT / "body_neutral.glb", poses["seated"], ours, drop_to_floor=False)
        rendered += blender({"items": [{"glb": str(anim_path), "x": -0.45, "z": -0.6}, {"glb": str(ours), "x": 0.45, "z": 0.6}],
                             "res": [1400, 900], "frame": 0, "views": [
            {"out": str(PREVIEW / "skin_check_blender_vs_ours_side.png"), "dir": VIEWS["side"]},
            {"out": str(PREVIEW / "skin_check_blender_vs_ours_front.png"), "dir": VIEWS["front"]}]},
                             "skin_check")
    print("\n".join(rendered))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "bodies")
