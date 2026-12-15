"""The CLOTHES lane's proofs: every garment it adds, on ALL EIGHT bodies (the
202 cm giant, the BMI 32-33 bodies, the gaunt man and the child included),
whether or not that soul rolled it -- standing, arms down and seated.

    python dress_clothes.py                    # every proof set, render them
    python dress_clothes.py hose shoes         # only these sets
    python dress_clothes.py --rebuild hose     # re-author the bindings they use
    python dress_clothes.py --no-render ...
    python dress_clothes.py --close <cid-prefix>,<cid-prefix> ...   # close-ups too

Writes out/proof_<set>_<cid>.glb (same contract as the dressed files; every
garment's extras say `proof_only` unless the soul rolled it), merges the sets
into out/proof_sets.json (dress.py rewrites that file with its own three; run
this after it), and renders out/preview/proof_<set>_<pose>_<view>.png.
The soul's OWN rolled dye is used wherever it rolled the garment.
"""
from __future__ import annotations

import json
import sys

import numpy as np

import dress
import glb
import outfit_values as ov
import preview
from common import OUT, PREVIEW
from garments import REGISTRY, base, build

# default layers for a garment a soul did not roll (dye, fabric, cut)
DEFAULT = {
    "hose": {"g": "hose", "dye": "russet", "fabric": "wool"},
    "shoes": {"g": "shoes", "dye": "walnut brown", "fabric": "wool"},
    "boots": {"g": "boots", "dye": "tawny", "fabric": "wool"},
    "cote": {"g": "cote", "dye": "undyed fawn", "fabric": "wool", "len": "knee", "sleeve": "tight"},
    "kirtle": {"g": "kirtle", "dye": "madder red", "fabric": "wool", "len": "floor", "sleeve": "tight"},
    "cotehardie": {"g": "cotehardie", "dye": "azure", "fabric": "wool", "len": "knee", "sleeve": "tight"},
    "hauberk": {"g": "hauberk", "dye": "undyed grey", "fabric": "mail", "len": "knee", "sleeve": "tight"},
    "jupon": {"g": "jupon", "dye": "azure", "fabric": "wool", "len": "hip", "pattern": "mi_parti",
              "dye2": "weld yellow"},
    "habit": {"g": "habit", "dye": "russet", "fabric": "wool", "len": "floor", "sleeve": "wide"},
    "hip_belt": {"g": "hip_belt", "dye": "black", "fabric": "wool"},
    "waist_belt": {"g": "waist_belt", "dye": "tawny", "fabric": "wool"},
    "girdle": {"g": "girdle", "dye": "murrey", "fabric": "silk"},
    "cord": {"g": "cord", "dye": "undyed fawn", "fabric": "linen"},
    "surcoat_sideless": {"g": "surcoat_sideless", "dye": "azure", "fabric": "silk", "len": "floor",
                         "trim": "ermine"},
    "houppelande": {"g": "houppelande", "dye": "deep green", "fabric": "fine wool", "len": "floor",
                    "sleeve": "wide", "trim": "fur"},
}


def layer_of(values, gid):
    for l in values.get("layers", []):
        if l["g"] == gid:
            return dict(l), True
    for slot in ("head", "legs", "feet", "belt"):
        v = values.get(slot)
        if v and v.get("g") == gid:
            return dict(v), True
    return dict(DEFAULT.get(gid, {"g": gid, "dye": "undyed grey", "fabric": "wool"})), False


def item(values, gid, **over):
    l, rolled = layer_of(values, gid)
    l.update(over)
    params = dress.params_for(gid, l)
    return gid, params, dress.extras_for(gid, l, proof=not rolled, params=params, station=values.get("station"))


# proof set -> (values, sex) -> [(gid, params, extras)], bottom layer first
SETS = {
    "hose": lambda v, sx: [item(v, "hose"), item(v, "shoes")],
    "boots": lambda v, sx: [item(v, "hose"), item(v, "boots", len="calf")],
    "boots_knee": lambda v, sx: [item(v, "hose"), item(v, "boots", len="knee")],
    "cotehardie": lambda v, sx: [item(v, "hose"), item(v, "boots"),
                                 item(v, "cotehardie", len="knee", slot="body"), item(v, "hip_belt")],
    "cotehardie_hip": lambda v, sx: [item(v, "hose"), item(v, "shoes"),
                                     item(v, "cotehardie", len="hip", slot="body"), item(v, "hip_belt")],
    "cotehardie_lady": lambda v, sx: [item(v, "kirtle"), item(v, "shoes"),
                                      item(v, "cotehardie", len="floor", slot="over"), item(v, "girdle")],
    "hauberk": lambda v, sx: [item(v, "hose"), item(v, "boots"), item(v, "hauberk", sleeve="tight")],
    "hauberk_short": lambda v, sx: [item(v, "hose"), item(v, "shoes"), item(v, "hauberk", sleeve="short")],
    "jupon": lambda v, sx: [item(v, "hose"), item(v, "boots"), item(v, "hauberk"), item(v, "jupon"),
                            item(v, "hip_belt")],
    "habit": lambda v, sx: [item(v, "shoes"), item(v, "habit"), item(v, "cord")],
    "waist_belt": lambda v, sx: [item(v, "hose"), item(v, "shoes"), item(v, "cote", len="knee"),
                                 item(v, "waist_belt")],
    "kirtle_belt": lambda v, sx: [item(v, "shoes"), item(v, "kirtle"), item(v, "waist_belt")],
    "surcoat_sideless": lambda v, sx: [item(v, "shoes"), item(v, "kirtle"), item(v, "surcoat_sideless")],
    "houppelande": lambda v, sx: [item(v, "shoes"),
                                  item(v, "kirtle") if sx == "F" else item(v, "cote", len="knee"),
                                  item(v, "houppelande", len="floor"), item(v, "waist_belt")],
    "houppelande_knee": lambda v, sx: [item(v, "hose"), item(v, "shoes"), item(v, "cote", len="knee"),
                                       item(v, "houppelande", len="knee"), item(v, "waist_belt")],
}


def bodies_and_souls():
    bodies = base.load_bodies()
    souls = [s for s in json.loads((OUT / "souls.json").read_text(encoding="utf-8"))
             if s["cid"] != "neutral"]
    return bodies, souls


def make(sets, rebuild=()):
    bodies, souls = bodies_and_souls()
    neutral = bodies["neutral"]
    cache = {}

    def binding(gid, params):
        key = base.binding_key(gid, params)
        if key not in cache:
            cache[key] = build(gid, params, neutral, force=gid in rebuild)
            m = cache[key]["meta"]
            print(f"  binding {key}: {m['vertices']} v / {m['triangles']} t")
        return cache[key]

    written = {}
    for name in sets:
        written[name] = []
        for s in souls:
            values = ov.roll_outfit(dress.soul_for_outfit(s))
            spec = SETS[name](values, dress.sex_of(s))
            items = [{"binding": binding(g, p), "extras": e} for g, p, e in spec]
            out = OUT / f"proof_{name}_{s['cid']}.glb"
            counts = dress.assemble(s["cid"], bodies[s["cid"]], neutral, items, out)
            written[name].append(s["cid"])
            print(f"  proof {name:12s} {s['name'][:22]:22s} " +
                  "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items()))
    p = OUT / "proof_sets.json"
    allsets = json.loads(p.read_text()) if p.exists() else {}
    allsets.update(written)
    p.write_text(json.dumps(allsets, indent=1))
    return written


POSE_VIEWS = {
    "rest": ["front"],
    "arms_down": ["front", "back", "threequarter_high"],
    "seated": ["side", "threequarter_high"],
}


def render(prefix, cids, tag, pose_views=None, res=(2400, 1000), gap=0.25):
    poses = json.loads((OUT / "poses.json").read_text())
    paths = [OUT / f"{prefix}_{c}.glb" for c in cids]
    out = []
    for pose, views in (pose_views or POSE_VIEWS).items():
        if pose == "rest":
            out += preview.render_set(paths, f"{tag}_rest", views, res=res, gap=gap)
            continue
        pp = []
        for p in paths:
            op = PREVIEW / f"posed_{pose}_{p.stem}.glb"
            preview.posed_static(p, poses[pose], op)
            pp.append(op)
        out += preview.render_set(pp, f"{tag}_{pose}", views, res=res, gap=gap)
    return out


def main():
    args = [a for a in sys.argv[1:]]
    rebuild = "--rebuild" in args
    no_render = "--no-render" in args
    close = None
    if "--close" in args:
        close = args[args.index("--close") + 1].split(",")
        args.remove("--close")
        args.remove(",".join(close))
    names = [a for a in args if not a.startswith("--")] or list(SETS)
    gids = set()
    if rebuild:
        # only this lane's garments: the framework's three stay as committed
        for n in names:
            for sx in ("M", "F"):
                gids |= {g for g, _, _ in SETS[n]({"layers": []}, sx)}
        gids -= {"kirtle", "cote", "mantle"}
    written = make(names, rebuild=gids)
    if no_render:
        return
    for n in names:
        print("\n".join(render(f"proof_{n}", written[n], f"proof_{n}")))
        if close:
            cids = [c for c in written[n] if any(c.startswith(k) for k in close)]
            print("\n".join(render(f"proof_{n}", cids, f"proof_{n}_close",
                                   {"arms_down": ["front", "threequarter_high"],
                                    "seated": ["side", "threequarter_high"]},
                                   res=(1800, 1200), gap=0.15)))


if __name__ == "__main__":
    main()
