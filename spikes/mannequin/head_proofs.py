"""Head items on EVERY body -- fitted, posed and rendered close -- plus the
beard sampler and the close-ups of the dressed souls' heads.

    python head_proofs.py items [--rebuild] [gid[@k=v,...] ...]
    python head_proofs.py beards [--rebuild]
    python head_proofs.py dressed

`items`: each head look (a head item, with the hair that would show with it)
on all eight bodies over that soul's own built torso garment, written as
out/proof_head_<look>_<cid>.glb and rendered standing (arms down) from the
front, side, back, three-quarter-high and top, and seated from the side and
three-quarter-high: out/preview/head_<look>_<pose>_<view>.png.
`beards`: the six beards (and clean-shaven) on one head, in a row.
`dressed`: the eight dressed_ souls' heads, close.
Everything is read back from the written GLBs (skinned by glb.skin_part).
"""
from __future__ import annotations

import json
import sys

import numpy as np

import common
import glb
import outfit_values as ov
import dress
import head_plan
import preview
from common import OUT, PREVIEW
from garments import REGISTRY, build, base

POSES = json.loads((OUT / "poses.json").read_text())

# a look = the item(s) on the head; hair that shows with a covering is the
# soul's own rolled style (as head_plan decides)
LOOKS = {
    "shorn": [("hair:shorn", {})],
    "shorn_balding": [("hair:shorn", {"balding": True})],
    "cropped": [("hair:cropped", {})],
    "cropped_balding": [("hair:cropped", {"balding": True})],
    "rolled_bob": [("hair:rolled_bob", {})],
    "tonsure": [("hair:tonsure", {})],
    "long_loose": [("hair:long_loose", {})],
    "braids_coiled": [("hair:braids_coiled", {})],
    "veil_wimple": [("veil_wimple", {})],
    "veil": [("veil", {})],
    "coif": [("coif", {}), ("hair:rolled_bob", {"under": "coif"})],
    "chaperon_up": [("chaperon", {"wear": "up"})],
    "chaperon_down": [("chaperon", {"wear": "down"}), ("hair:rolled_bob", {})],
    "cowl_down": [("cowl", {"wear": "down"}), ("hair:tonsure", {})],
    "cowl_up": [("cowl", {"wear": "up"})],
    "barbette_fillet": [("barbette_fillet", {}), ("hair:braids_coiled", {"coils_only": True})],
    # the variants head_plan builds for other combinations
    "coif_cropped": [("coif", {}), ("hair:cropped", {"under": "coif"})],
    "coif_long": [("coif", {}), ("hair:long_loose", {"under": "coif"})],
    "coif_beard": [("coif", {}), ("hair:rolled_bob", {"under": "coif"}), ("beard:long_beard", {"trim": "coif"})],
    "chaperon_down_beard": [("chaperon", {"wear": "down"}), ("hair:shorn", {}),
                            ("beard:long_beard", {"over": "chaperon"})],
    "chaperon_up_beard": [("chaperon", {"wear": "up"}), ("beard:forked_beard", {"trim": "hood"})],
    "cowl_down_beard": [("cowl", {"wear": "down"}), ("hair:tonsure", {}), ("beard:full_beard", {"over": "cowl"})],
}
# how far below the crown each look's close-up is framed (m)
TALL = {"long_loose": 0.75, "veil_wimple": 0.6, "veil": 0.6, "chaperon_up": 0.75,
        "chaperon_down": 0.75, "cowl_down": 0.6, "cowl_up": 0.6, "coif_long": 0.75, "coif_beard": 0.6,
        "chaperon_down_beard": 0.75, "chaperon_up_beard": 0.75, "cowl_down_beard": 0.6}
BEARDS = ["beard:moustache", "beard:short_beard", "beard:pointed_beard", "beard:forked_beard",
          "beard:full_beard", "beard:long_beard"]
COVER_DYE = {"veil_wimple": "bleached linen", "veil": "bleached linen", "coif": "bleached linen",
             "barbette_fillet": "bleached linen", "chaperon": "madder red", "cowl": "russet"}


def souls():
    return [s for s in json.loads((OUT / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]


def torso_items(s, bind):
    values = ov.roll_outfit(dress.soul_for_outfit(s))
    built, _, _ = dress.plan_outfit(s, values)
    return [{"binding": bind(g, p), "extras": e} for g, p, e in built], values


def item_extras(s, gid, params):
    colour = (head_plan.OVERRIDES.get(s["cid"], {}).get("hair_colour")
              or (s.get("physique") or {}).get("hair_colour") or "brown")
    if gid.startswith(("hair:", "beard:")):
        return {"garment": gid, "slot": REGISTRY[gid].SLOT, "hex": head_plan.hair_hex(colour),
                "fabric": "hair", "pattern": "plain", "colour": colour, **params}
    dye = COVER_DYE.get(gid, "bleached linen")
    return {"garment": gid, "slot": "head", "dye": dye, "hex": ov.DYES[dye]["hex"],
            "fabric": "linen" if "linen" in dye else "wool", "pattern": "plain", **params}


def binder(rebuild_heads=False):
    neutral = base.load_bodies()["neutral"]
    cache = {}

    def bind(gid, params):
        key = base.binding_key(gid, params)
        if key not in cache:
            force = rebuild_heads and (gid.startswith(("hair:", "beard:")) or REGISTRY[gid].SLOT == "head")
            cache[key] = build(gid, params, neutral, force=force)
            m = cache[key]["meta"]
            print(f"  binding {key}: {m['vertices']} v / {m['triangles']} t")
        return cache[key]
    return bind, neutral


def posed(path, pose, tag):
    op = PREVIEW / f"posed_{pose}_{tag}.glb"
    preview.posed_static(path, POSES[pose], op)
    return op


def render_heads(paths, tag, views, below=0.62, gap=0.12, res_h=620):
    """Crowns aligned at y = 0, framed on the top `below` metres; for each
    view the figures stand side by side ACROSS that view (a three-quarter
    view of a row along x is a diagonal of tiny figures)."""
    out = []
    pts = []
    for p in paths:
        _, parts, _ = glb.load_parts(p)
        P = np.concatenate([q["positions"] for q in parts])
        pts.append(P[P[:, 1] > P[:, 1].max() - below - 0.05])
    for v in views:
        d = np.array(preview.VIEWS[v], float)
        hdir = np.array([d[0], d[2]])
        if np.linalg.norm(hdir) < 0.3:
            hdir = np.array([0.0, 1.0])
        hdir /= np.linalg.norm(hdir)
        perp = np.array([hdir[1], -hdir[0]])            # screen-right, in (x, z)
        widths = [np.ptp(P[:, [0, 2]] @ perp) for P in pts]
        total = sum(widths) + gap * (len(pts) - 1)
        c = -total / 2
        items = []
        for p, P, w in zip(paths, pts, widths):
            mid = 0.5 * ((P[:, [0, 2]] @ perp).max() + (P[:, [0, 2]] @ perp).min())
            t = c + w / 2 - mid
            items.append({"glb": str(p), "x": float(t * perp[0]), "z": float(t * perp[1]),
                          "y": -float(P[:, 1].max())})
            c += w + gap
        out += preview.blender({"items": items, "res": [min(4200, 520 * len(paths)), res_h], "views": [
            {"out": str(PREVIEW / f"{tag}_{v}.png"), "dir": preview.VIEWS[v], "frame_above": -below}]},
            f"{tag}_{v}")
    return out


def penetration(P, F, body_V, body_F, body_N):
    """Fraction of an item's vertices inside the body, and the deepest (mm)."""
    f, bc, q, d = base.closest_points(P, body_V, body_F)
    n = (bc[:, :, None] * body_N[body_F[f]]).sum(1)
    sd = ((P - q) * n).sum(1)
    inside = sd < -0.001
    return float(inside.mean()), float(-sd.min() * 1000 if inside.any() else 0.0)


def run_items(ids, rebuild):
    bind, neutral = binder(rebuild)
    bodies = base.load_bodies()
    report = {}
    looks = {k: v for k, v in LOOKS.items() if not ids or k in ids}
    for look, spec in looks.items():
        paths = []
        report[look] = {}
        for s in souls():
            cid = s["cid"]
            items, _ = torso_items(s, bind)
            for gid, params in spec:
                items.append({"binding": bind(gid, params), "extras": item_extras(s, gid, params)})
            out = OUT / f"proof_head_{look}_{cid}.glb"
            counts = dress.assemble(cid, bodies[cid], neutral, items, out)
            _, parts, skin = glb.load_parts(out)
            body = parts[0]
            rec = {}
            for p in parts[1:]:
                if not (p["name"].startswith("garment:hair") or p["name"].startswith("garment:beard")
                        or REGISTRY[p["name"][8:]].SLOT == "head"):
                    continue
                frac, deep = penetration(p["positions"], p["indices"], bodies[cid].V, bodies[cid].F,
                                         bodies[cid].N)
                rec[p["name"]] = {"triangles": int(len(p["indices"])), "inside_body": round(frac, 4),
                                  "deepest_mm": round(deep, 1)}
            rec["body_triangles_kept"] = counts["body"]["triangles"]
            report[look][cid] = rec
            paths.append(out)
            print(f"{look:16s} {s['name'][:24]:24s} {rec}")
        for pose, views in (("arms_down", ["front", "side", "back", "threequarter_high", "top"]),
                            ("seated", ["side", "threequarter_high"])):
            pp = [posed(p, pose, p.stem) for p in paths]
            render_heads(pp, f"head_{look}_{pose}", views, below=TALL.get(look, 0.42) + (0.1 if pose == "seated" else 0.0))
    old = {}
    rp = PREVIEW / "head_proofs.json"
    if rp.exists():
        old = json.loads(rp.read_text())
    old.update(report)
    rp.write_text(json.dumps(old, indent=1))


def run_beards(rebuild):
    """The six beards (and clean-shaven) on one head: Thorstein's (a real
    soul's, shorn, greying fair)."""
    bind, neutral = binder(rebuild)
    bodies = base.load_bodies()
    s = [x for x in souls() if x["name"].startswith("Thorstein")][0]
    cid = s["cid"]
    paths = []
    for bid in [None] + BEARDS:
        items, _ = torso_items(s, bind)
        items.append({"binding": bind("hair:shorn", {}), "extras": item_extras(s, "hair:shorn", {})})
        if bid:
            items.append({"binding": bind(bid, {}), "extras": item_extras(s, bid, {})})
        tag = (bid or "clean").replace(":", "_")
        out = OUT / f"proof_beard_{tag}.glb"
        dress.assemble(cid, bodies[cid], neutral, items, out)
        paths.append(posed(out, "arms_down", out.stem))
    render_heads(paths, "beards_on_one_head", ["front", "side", "threequarter_high"], below=0.5, gap=0.1)


def run_dressed():
    paths = [OUT / f"dressed_{s['cid']}.glb" for s in souls()]
    for pose, views in (("arms_down", ["front", "side", "back", "threequarter_high", "top"]),
                        ("seated", ["side", "threequarter_high"])):
        pp = [posed(p, pose, p.stem) for p in paths]
        render_heads(pp, f"dressed_heads_{pose}", views, below=0.8)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rebuild = "--rebuild" in sys.argv
    kind = args[0] if args else "items"
    if kind == "items":
        run_items(args[1:], rebuild)
    elif kind == "beards":
        run_beards(rebuild)
    elif kind == "dressed":
        run_dressed()
