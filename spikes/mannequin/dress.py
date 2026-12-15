"""M2 -- dress the souls with the garment framework.

    python dress.py            # build bindings (cached), fit, export, render
    python dress.py --rebuild  # re-author every garment binding first

For each soul: roll its outfit (outfit_values.roll_outfit -- the other agent's
module, consumed read-only), keep the layers a built garment can show, fit them
(garments/fit.py) and write out/dressed_<cid>.glb under the same contract as
the bodies. Garments not built yet are named in souls.json, never faked; a
built garment standing in for an unbuilt one of the same cut (a cote for a
cotehardie) says so in its extras (`stand_in_for`).

Also writes the PROOF set the brief asks for -- each of the three garments on
every body it suits, the child and the stoutest body included -- as
out/proof_<garment>_<cid>.glb, and renders everything to out/preview/.
"""
from __future__ import annotations

import hashlib
import json
import sys

import numpy as np

import common
import glb
import head_plan
import outfit_values as ov
from ao import bake_ao, bake_ao_parts, ao_pose  # noqa: F401
from bodies import leg_fade
from common import OUT, PREVIEW
from garments import REGISTRY, build, base
from garments import fit as gfit
from garments import cover as gcover

# a built garment may stand in for an unbuilt one of the same cut
STAND_IN = {
    "cotehardie": {"F": "kirtle", "M": "cote"},     # fitted gown / close tunic
    "habit": {"F": "kirtle", "M": "cote"},
    "hauberk": {"F": "cote", "M": "cote"},          # knee-length, under a jupon
    "jupon": {"F": "cote", "M": "cote"},
    "houppelande": {"F": "kirtle", "M": "cote"},
}
LEN_MAP = {"cote": {"hip": "knee", "knee": "knee", "calf": "ankle", "ankle": "ankle", "floor": "ankle"},
           "kirtle": {None: "floor"}, "mantle": {"calf": "calf", "ankle": "ankle", None: "calf"}}


def soul_for_outfit(s):
    d = dict(s)
    d["id"] = s["cid"]
    d["titles"] = [t["name"] if isinstance(t, dict) else t for t in s.get("titles", [])]
    return d


def sex_of(s):
    return "F" if str(s.get("gender", "")).lower().startswith("f") else "M"


def params_for(gid, layer):
    if gid == "kirtle":
        return {"len": "floor", "sleeve": "tight"}
    if gid == "cote":
        return {"len": LEN_MAP["cote"].get(layer.get("len"), "knee"),
                "sleeve": layer.get("sleeve") if layer.get("sleeve") in ("tight", "wide") else "tight"}
    if gid == "mantle":
        return {"len": LEN_MAP["mantle"].get(layer.get("len"), "calf")}
    # a garment module may say how a rolled layer maps onto its built cut
    if gid in REGISTRY and hasattr(REGISTRY[gid], "params_for"):
        return REGISTRY[gid].params_for(layer)
    return {}


# TRIM and LINING colours (COLOR_0.B = 0.5 bands, painted extras.trim_hex; a
# garment's inside, extras.lining_hex). The rolled trim names the band where
# it can; otherwise rank decides: a noble's garment a gilt band, a merchant's
# or officer's a contrasting dye, a commoner's a darker band of its own cloth.
TRIM_HEX = {"ermine": "#ece6da", "vair": "#a9b1bf", "fur": "#6b4a30", "gilt_buttons": "#c9a240"}
GOLD = "#c9a240"
HIGH = ("royal", "noble")
MIDDLE = ("officer", "merchant", "martial")
CONTRAST = ["#1c528a", "#9b382c", "#244b2f", "#c9a83e", "#1a1a1a", "#e2dac5", "#6b2d42"]


def _rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0


def _hex(c):
    return "#" + "".join(f"{int(round(x * 255)):02x}" for x in np.clip(c, 0, 1))


def _lum(h):
    return float(_rgb(h) @ [0.299, 0.587, 0.114])


def _shade(h, k):
    return _hex(_rgb(h) * k)


def _contrast(h, pool=CONTRAST):
    """The pool colour furthest from h (in RGB plus a luminance term)."""
    c = _rgb(h)
    return max(pool, key=lambda p: np.linalg.norm(_rgb(p) - c) + abs(_lum(p) - _lum(h)))


def trim_colours(gid, layer, hexv, station=None):
    """-> (trim_hex, lining_hex) for a body/over/outer garment."""
    trim = layer.get("trim")
    gold_ok = np.linalg.norm(_rgb(hexv) - _rgb(GOLD)) > 0.35
    if trim in TRIM_HEX:
        t = TRIM_HEX[trim]
        if trim == "gilt_buttons" and not gold_ok:
            t = "#7e1929"
    elif trim == "embroidered_hem":
        t = GOLD if gold_ok else "#7e1929"
    elif station in HIGH:
        t = GOLD if gold_ok else "#7e1929"
    elif station in MIDDLE:
        t = _contrast(hexv)
    else:
        t = _shade(hexv, 0.68)
    if trim in ("fur", "ermine", "vair"):
        lining = TRIM_HEX[trim]            # fur-lined
    elif station in HIGH:
        lining = _contrast(hexv, [h for h in (ov.DYES[d]["hex"] for d in ov.DYES if ov.DYES[d]["tier"] >= 2)])
    else:
        lining = _shade(hexv, 0.78)        # the cloth's own inside, darker
    return t, lining


def extras_for(gid, layer, stand_in=None, proof=False, params=None, station=None):
    dye = layer.get("dye", "undyed grey")
    ex = {"garment": gid, "slot": REGISTRY[gid].SLOT, "dye": dye,
          "hex": ov.DYES.get(dye, {"hex": "#888888"})["hex"],
          "fabric": layer.get("fabric", "wool"), "pattern": layer.get("pattern", "plain")}
    if layer.get("trim"):
        ex["trim"] = layer["trim"]
    if REGISTRY[gid].SLOT in ("body", "over", "outer"):
        ex["trim_hex"], ex["lining_hex"] = trim_colours(gid, layer, ex["hex"], station)
    if layer.get("pattern") == "mi_parti" and layer.get("dye2"):
        ex["dye2"] = layer["dye2"]
        ex["dye2_hex"] = ov.DYES.get(layer["dye2"], {"hex": "#888888"})["hex"]
    if stand_in:
        ex["stand_in_for"] = stand_in
    if proof:
        ex["proof_only"] = True
    # the cut actually built; the rolled value too where the stand-in differs
    params = params if params is not None else params_for(gid, layer)
    for k in ("len", "sleeve"):
        if params.get(k):
            ex[k] = params[k]
        if layer.get(k) and layer.get(k) != params.get(k):
            ex[f"rolled_{k}"] = layer[k]
    return ex


def plan_outfit(s, values):
    """Built garments for this soul's ROLLED outfit, plus what is not built."""
    sx = sex_of(s)
    st = values.get("station")
    torso = [l for l in values.get("layers", []) if l.get("slot") in ("body", "over")]
    outer = [l for l in values.get("layers", []) if l.get("slot") == "outer"]
    built, missing, hidden = [], [], []
    if torso:
        # an under-layer that is BUILT is worn too: a hauberk's skirt and
        # sleeves show under the jupon, a kirtle's neckline inside a lady's
        # cotehardie (an outer garment drops what it covers: garments/cover.py)
        for l in torso[:-1]:
            if l["g"] in REGISTRY:
                built.append((l["g"], params_for(l["g"], l), extras_for(l["g"], l, station=st)))
            else:
                hidden.append(l["g"])
        # the outermost torso layer is the one you SEE
        vis = torso[-1]
        g = vis["g"]
        if g in REGISTRY:
            built.append((g, params_for(g, vis), extras_for(g, vis, station=st)))
        elif g in STAND_IN:
            sg = STAND_IN[g][sx]
            built.append((sg, params_for(sg, vis), extras_for(sg, vis, stand_in=g, station=st)))
        else:
            missing.append(g)
    for l in outer:
        if l["g"] in REGISTRY:
            built.append((l["g"], params_for(l["g"], l), extras_for(l["g"], l, station=st)))
        else:
            missing.append(l["g"])
    # The HEAD slot is head_plan.add_head's alone (it decides what shows under
    # what). Once the head items were registered, planning it here too built
    # every hood, veil and coif twice, one coincident on the other.
    for slot in ("legs", "feet", "belt"):
        v = values.get(slot)
        if v and v.get("g") not in (None, "bare"):
            if v["g"] in REGISTRY:
                built.append((v["g"], params_for(v["g"], v), extras_for(v["g"], v)))
            else:
                missing.append(v["g"])
    return built, missing, hidden


def proof_dye(cid, station):
    lo, hi = {"royal": (2, 3), "noble": (2, 3), "officer": (1, 2), "martial": (1, 2),
              "clergy": (0, 1)}.get(station, (0, 1))
    names = [n for n, d in ov.DYES.items() if lo <= d["tier"] <= hi]
    h = int(hashlib.blake2b(f"proofmantle:{cid}".encode(), digest_size=4).hexdigest(), 16)
    return names[h % len(names)]


def assemble(cid, body, neutral, items, out_path, file_extras_add=None):
    """Fit `items` on `body`, drop the covered body, bake colours, write GLB."""
    js, bparts, skin = glb.load_parts(OUT / f"body_{cid}.glb")
    bp = bparts[0]
    skin["body_part"] = {"positions": bp["positions"], "joints": bp["joints"],
                         "weights": bp["weights"], "indices": bp["indices"]}
    poses = json.loads((OUT / "poses.json").read_text())
    gparts = gfit.fit(body, neutral, items, skin=skin,
                      check_poses=[{k: np.array(v) for k, v in poses["arms_down"].items()}])
    hidden = gfit.hide_mask(bp["positions"], bp["indices"], bp["normals"], gparts,
                            **gfit.hide_kwargs(js.get("extras"), skin, bp))
    keepF = bp["indices"][~hidden[bp["indices"]].all(axis=1)]
    # a garment that says COVERS_UNDER drops the under-layer faces it covers
    # (garments/cover.py; opt-in, after the body's mask)
    gparts = gcover.drop_covered(gparts)
    parts = [dict(name="body", positions=bp["positions"], normals=bp["normals"],
                  joints=bp["joints"], weights=bp["weights"], indices=keepF,
                  extras=bp["extras"], base_color=(0.78, 0.72, 0.66, 1.0))]
    for g in gparts:
        rgb = [int(g["extras"]["hex"][i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts.append(dict(name=g["name"], positions=g["positions"], normals=g["normals"],
                          joints=g["joints"], weights=g["weights"], indices=g["indices"],
                          extras=g["extras"], base_color=(*rgb, 1.0), trim=g.get("trim")))
    # colours: fade from this body's joints, AO over the whole figure (the
    # ship bake's relaxed rest bakes it arms out: poses.json "a_pose")
    aos = bake_ao_parts(parts, skin, ao_pose(poses))
    for i, p in enumerate(parts):
        ao = aos[i]
        fade = leg_fade(p["positions"][:, 1], body.y_hip, body.y_knee, body.y_ankle)
        # B: 0 body, 1 cloth, 0.5 a TRIM band (painted extras.trim_hex)
        blue = np.full(len(fade), 0.0 if i == 0 else 1.0)
        if i > 0 and p.get("trim") is not None and "trim_hex" in p["extras"]:
            blue = np.where(np.asarray(p["trim"]) > 0.5, 0.5, blue)
        p["colors"] = np.c_[fade, ao, blue, np.ones(len(fade))]
    W = glb.pose_worlds(skin)
    joints = [{"name": n, "parent": skin["parents"][k], "world": W[k]} for k, n in enumerate(skin["names"])]
    ex = dict(js.get("extras", {}))
    ex.update(file_extras_add or {})
    glb.write_glb(out_path, parts, joints, ex)
    counts = {p["name"]: {"vertices": int(len(p["positions"])), "triangles": int(len(p["indices"]))}
              for p in parts}
    counts["body"]["triangles_dropped_by_hide_mask"] = int(len(bp["indices"]) - len(keepF))
    return counts


def main():
    rebuild = "--rebuild" in sys.argv
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    souls = json.loads((OUT / "souls.json").read_text(encoding="utf-8"))
    cache = {}

    def binding(gid, params):
        key = base.binding_key(gid, params)
        if key not in cache:
            cache[key] = build(gid, params, neutral, force=rebuild)
            m = cache[key]["meta"]
            print(f"  binding {key}: {m['vertices']} v / {m['triangles']} t")
        return cache[key]

    proof_sets = {"kirtle": [], "cote": [], "mantle": []}
    for s in souls:
        cid = s["cid"]
        if cid == "neutral":
            continue
        values = ov.roll_outfit(soul_for_outfit(s))
        sentence = ov.describe_outfit(values)
        built, missing, hidden = plan_outfit(s, values)
        # hair, beard and head covering (head_plan.py: what shows under what)
        built, missing = head_plan.add_head(s, values, built, missing)
        items = [{"binding": binding(g, p), "extras": e} for g, p, e in built]
        body = bodies[cid]
        counts = assemble(cid, body, neutral, items, OUT / f"dressed_{cid}.glb",
                          {"outfit_sentence": sentence})
        s["outfit"] = values
        s["outfit_sentence"] = sentence
        s["built"] = [{"garment": g, "params": p, **{k: e[k] for k in ("dye", "hex", "fabric") if k in e},
                       **({"stand_in_for": e["stand_in_for"]} if "stand_in_for" in e else {})}
                      for g, p, e in built]
        s["not_built_yet"] = missing
        s["hidden_layers"] = hidden          # rolled, but under the visible torso layer
        s["dressed_glb"] = f"out/dressed_{cid}.glb"
        s["parts"] = counts
        print(f"{s['name'][:26]:26s} {[b[0] for b in built]} missing {missing}  "
              + "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items()))

        # ---- proofs: each garment on every body it suits
        sx = sex_of(s)
        torso_built = [b for b in built if REGISTRY[b[0]].SLOT == "body"]
        # the body garment for the proof: kirtle for women and girls, cote for men
        if sx == "F":
            # her rolled kirtle if she has one, else her visible torso layer's cloth
            kl = next((l for l in values["layers"] if l["g"] == "kirtle"), None)
            src = kl or [l for l in values["layers"] if l.get("slot") in ("body", "over")][-1]
            proof_sets["kirtle"].append((cid, [("kirtle", params_for("kirtle", {}),
                                                 extras_for("kirtle", src, proof=kl is None, station=values["station"]))]))
        if sx == "M" or s["category"] == "child":
            cl = next((l for l in values["layers"] if l["g"] == "cote"), None)
            if cl is None:
                vis = [l for l in values["layers"] if l.get("slot") in ("body", "over")][-1]
                cl = dict(vis, len="knee" if s["category"] != "child" else "ankle")
            proof_sets["cote"].append((cid, [("cote", params_for("cote", cl), extras_for("cote", cl, station=values["station"]))]))
        # mantle over the soul's own body garment
        ml = {"g": "mantle", "len": "calf", "dye": proof_dye(cid, values["station"]),
              "fabric": "wool" if values["station"] in ("commoner", "clergy") else "fine wool"}
        under = torso_built[:1]
        proof_sets["mantle"].append((cid, under + [("mantle", params_for("mantle", ml),
                                                    extras_for("mantle", ml, proof=True, station=values["station"]))]))

    for gid, lst in proof_sets.items():
        for cid, spec in lst:
            items = [{"binding": binding(g, p), "extras": e} for g, p, e in spec]
            counts = assemble(cid, bodies[cid], neutral, items, OUT / f"proof_{gid}_{cid}.glb")
            print(f"  proof {gid:6s} on {cid[:10]}: " + "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items()))

    (OUT / "souls.json").write_text(json.dumps(souls, indent=1, ensure_ascii=False), encoding="utf-8")
    json.dump({gid: [c for c, _ in lst] for gid, lst in proof_sets.items()},
              open(OUT / "proof_sets.json", "w"), indent=1)


if __name__ == "__main__":
    main()
