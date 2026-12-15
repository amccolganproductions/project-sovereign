"""The WARDROBE (Lane B): the eight sample souls dressed by station in the new
pieces with the existing ones, on the ship-mesh bake, into out/ship_wardrobe/.

    python ship/dress_wardrobe.py                  # dress + catalogue + renders
    python ship/dress_wardrobe.py dress            # only the eight souls (+ souls.json)
    python ship/dress_wardrobe.py catalogue        # only the catalogue sheets
    python ship/dress_wardrobe.py render           # only the renders (GLBs already written)
    python ship/dress_wardrobe.py figures heads    # only the eight souls: full figures; heads and shoulders
    python ship/dress_wardrobe.py paint            # the painted-face sheet on the eight finished heads
    python ship/dress_wardrobe.py --rebuild        # re-author this lane's bindings
    python ship/dress_wardrobe.py catalogue --only gown_tight,plate_sword

Needs the ship bake (python ship/bake_ship.py): bodies, poses.json and the
existing garments' bindings are read from out/ship_bake/ (this lane's
bindings are written beside them, under out/ship_bake/garments/).

Writes out/ship_wardrobe/ in the same layout and contract as out/ship_bake/:
body_<cid>.glb (copied), poses.json (copied), dressed_<cid>.glb, souls.json
(each soul's outfit as built, per-part counts), catalogue_<piece>_<cid>.glb
and catalogue_sets.json, and preview/*.png:
  dressed_<a|b>_arms_down_<front|threequarter|back>.png   the eight souls
  catalogue_<piece>_arms_down_<view>.png    each new piece on the neutral, the
                                            heaviest (BMI), the giant, the
                                            thinnest and the child
  close_<what>_<view>.png                   the hardware, close

Contract additions used here (the viewer's material already reads them):
COLOR_0.B = 0.5 on TRIM vertices (painted extras.trim_hex), extras.lining_hex
(back faces). Small accessories of one colour signature (hex, trim_hex,
lining_hex, fabric) are merged into ONE primitive per figure (`merged` in its
extras lists the pieces): a belt and its pouch are one draw call.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
BAKE = SPIKE / "out" / "ship_bake"
OUTW = SPIKE / "out" / "ship_wardrobe"
PREV = OUTW / "preview"
os.environ["MANNEQUIN_OUT"] = str(BAKE)
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402

import common  # noqa: E402
import dress  # noqa: E402
import glb  # noqa: E402
import head_plan  # noqa: E402
import outfit_values as ov  # noqa: E402
import preview  # noqa: E402
from ao import bake_ao, bake_ao_parts, ao_pose  # noqa: E402,F401
from bodies import leg_fade  # noqa: E402
from garments import REGISTRY, base, build, wardrobe_registry, wkit  # noqa: E402
from garments import fit as gfit  # noqa: E402
from garments import cover as gcover  # noqa: E402
from garments import carve as gcarve  # noqa: E402
from garments import mitten as gmitten  # noqa: E402
from garments import motion as gmotion  # noqa: E402

assert common.OUT == BAKE, common.OUT
WARDROBE = wardrobe_registry.register()
OUTW.mkdir(parents=True, exist_ok=True)
PREV.mkdir(parents=True, exist_ok=True)

# colours this lane names beyond the dye catalogue (furs, metals, leather, stones)
HEX = {k: v["hex"] for k, v in ov.DYES.items()}
HEX.update({
    "sable": "#3b2a1f", "ermine": "#ece5d6", "brown fur": "#6a4a30", "vair": "#8b8f98",
    "gilt": "#caa23c", "brass": "#b48a3a", "steel": "#a6acb1", "bright steel": "#bfc6cc",
    "dark leather": "#3a2416", "leather": "#7a4a29", "garnet": "#8c1428", "sapphire": "#22418c",
    "boxwood": "#c6a064", "black cord": "#2a2320",
    # the crests of a sable collar's carved tufts (fur_collar paints them
    # trim): a sable pelt reads by its lighter tips, not as a black cape
    "sable tips": "#6a4b32",
})

VIEWS = {"front": [0, 0, 1], "back": [0, 0, -1], "side": [1, 0, 0],
         "threequarter": [0.72, 0.22, 0.66], "threequarter_r": [-0.72, 0.22, 0.66]}


# ---------------------------------------------------------------------------
# items
# ---------------------------------------------------------------------------
def item(gid, dye, fabric="wool", params=None, trim=None, lining=None, **layer):
    """(gid, params, extras). New pieces: params as given; existing garments:
    their params_for from the layer values (len, sleeve...), as dress.py does."""
    if gid not in REGISTRY:
        return gid, None, None
    if gid in WARDROBE:
        p = dict(params or {})
        ex = {"garment": gid, "slot": REGISTRY[gid].SLOT, "dye": dye, "hex": HEX[dye],
              "fabric": fabric, "pattern": "plain"}
        for k in ("len", "sleeve"):
            if p.get(k):
                ex[k] = p[k]
    else:
        lay = dict(layer, g=gid, dye=dye, fabric=fabric)
        p = dress.params_for(gid, lay) if params is None else params
        ex = dress.extras_for(gid, lay, params=p)
        ex["hex"] = HEX.get(dye, ex["hex"])
    if trim:
        ex["trim"] = trim
        ex["trim_hex"] = HEX[trim]
    if lining:
        ex["lining"] = lining
        ex["lining_hex"] = HEX[lining]
    if gid in ("shirt", "overtunic") and "trim_hex" not in ex:
        # a carved edge band with no trim named: the framework's default (a
        # darker band of the cloth, its inside darker), as dress.extras_for
        t, ln = dress.trim_colours(gid, {}, ex["hex"])
        ex["trim_hex"] = t
        ex.setdefault("lining_hex", ln)
    return gid, p, ex


_CACHE = {}


def binding(gid, params, neutral, rebuild=False):
    key = base.binding_key(gid, params)
    if key not in _CACHE:
        if gid in WARDROBE:
            _CACHE[key] = wkit.wbuild(gid, params, neutral, force=rebuild)
        else:
            _CACHE[key] = build(gid, params, neutral)
        _CACHE[key] = sleeves_to_arms(_CACHE[key], neutral)
        m = _CACHE[key]["meta"]
        print(f"  binding {key}: {m['vertices']} v / {m['triangles']} t", flush=True)
    return _CACHE[key]


def sleeves_to_arms(b, neutral):
    """A sleeve moves with the ARM. A garment vertex takes the skin weights
    of the body triangle it is bound to, and a wide sleeve's inner wall hangs
    beside the trunk, nearer the flank and the hip than the arm: bound there,
    it stayed on the trunk when the arm lifted, and the sleeve stretched in a
    fin from the forearm down to the waist (measured on the habit: sleeve
    vertices wholly on trunk bones down to hip height; on a tight sleeve none
    below the armpit. User, 2026-11-11: "the sleeves are also stretching to
    stay connected"). Below the armpit every sleeve and cuff vertex takes its
    weights from the nearest point of that side's ARM instead; at the armhole
    the bound blend with the trunk is kept, easing over 6 cm. In memory, on
    the loaded binding: the files on disk are as authored."""
    zone = np.asarray(b["zone"])
    V = np.asarray(b["neutral_V"], float)
    sl = np.isin(zone, (base.Z_SLEEVE, base.Z_CUFF))
    if not sl.any() or b["meta"].get("slot") not in ("body", "over", "outer"):
        return b
    n_j = len(neutral.names)
    W = np.zeros((len(zone), n_j))
    np.add.at(W, (np.repeat(np.arange(len(W)), b["joints"].shape[1]), np.asarray(b["joints"]).ravel()),
              np.asarray(b["weights"], float).ravel())
    out = W.copy()
    changed = False
    for side, sgn in (("L", 1.0), ("R", -1.0)):
        arm = [neutral.J[f"{n}.{side}"] for n in ("upperarm", "forearm", "hand")]
        y_sh = float(neutral.joint(f"upperarm.{side}")[1])
        f = base.smoothstep(y_sh - 0.10, y_sh - 0.16, V[:, 1])
        m = sl & (np.sign(V[:, 0]) == sgn) & (f > 0.01) & (W[:, arm].sum(1) < 0.999)
        if not m.any():
            continue
        aw = neutral.dense[:, arm].sum(1)
        Fa = neutral.F[(aw[neutral.F] > 0.5).all(axis=1)]
        fi, bc, _, _ = base.closest_points(V[m], neutral.V, Fa)
        Wa = np.zeros((int(m.sum()), n_j))
        Wa[:, arm] = (bc[:, :, None] * neutral.dense[Fa[fi]][:, :, arm]).sum(1)
        Wa /= np.maximum(Wa.sum(1, keepdims=True), 1e-9)
        out[m] = (1.0 - f[m])[:, None] * W[m] + f[m][:, None] * Wa
        changed = True
    if not changed:
        return b
    joints, weights = base.top4(out)
    return dict(b, joints=joints, weights=weights)


# ---------------------------------------------------------------------------
# assemble: dress.assemble with this lane's trim channel and primitive merging
# ---------------------------------------------------------------------------
def _sig(p):
    e = p["extras"]
    return (e.get("hex"), e.get("trim_hex"), e.get("lining_hex"), e.get("fabric"), e.get("dye2_hex"))


def merge_small(gparts):
    """One primitive per colour signature among the pieces whose module says
    MERGE (belts, pouches, girdles, pendants...): concatenated in place of
    the first of them."""
    out, groups = [], {}
    for p in gparts:
        mod = REGISTRY.get(p["name"].split(":", 1)[1])
        if getattr(mod, "MERGE", False):
            k = _sig(p)
            if k in groups:
                q = groups[k]
                off = len(q["positions"])
                q["positions"] = np.vstack([q["positions"], p["positions"]])
                q["normals"] = np.vstack([q["normals"], p["normals"]])
                q["joints"] = np.vstack([q["joints"], p["joints"]])
                q["weights"] = np.vstack([q["weights"], p["weights"]])
                q["indices"] = np.vstack([q["indices"], p["indices"] + off])
                q["trim"] = np.r_[q["trim"], p["trim"]]
                q["extras"]["merged"].append(p["extras"]["garment"])
                q["name"] += "+" + p["name"].split(":", 1)[1]
                continue
            p = dict(p, extras=dict(p["extras"], merged=[p["extras"]["garment"]]))
            groups[k] = p
        out.append(p)
    for p in out:
        if "merged" in p["extras"] and len(p["extras"]["merged"]) == 1:
            p["extras"] = {k: v for k, v in p["extras"].items() if k != "merged"}
    return out


HEAD_SLOTS = ("head", "hair", "beard", "face")


def is_head(it):
    m = it["binding"]["meta"]
    return m["slot"] in HEAD_SLOTS and m["layer"] < 3 and not it.get("body_pass")


def fit_heads(body, neutral, heads, lower, skin):
    """The HEAD PASS: hair, beard, head covering and face paint go on after
    every body garment -- the wardrobe's fur collar (LAYER 2.8), plate (2.7),
    fur-edged mantle (3) and chain of office (3.5) included -- so a beard lies
    OVER a gorget, a chain or a mantle's collar, long hair over a fur collar,
    and a hood worn down lies on a mantle's shoulders. (In one fit pass the
    head items, LAYER 2.5, came first and those pieces were pushed out over
    them; raising the head items to 3+ instead would send them through
    fit.fit's arms-down check, which holds every layer-3 vertex 2 cm off the
    body -- a beard 2 cm off the face.)

    Each item is fitted alone by the framework (skin, tension and its own
    post_fit / fit_over), then cleared of the fitted layers under it exactly
    as the carved hair's own fit_over does (hairmass.clear_again: the layer
    push limited to 3 cm, the lower layers without their rolled edges).
    Coverings go first; a beard also clears a hood worn DOWN (its cape lies
    under the beard); hair never clears a covering (hair under a coif is cut
    to sit inside it)."""
    from garments import hairmass as hm
    order = {"head": 0, "hair": 1, "beard": 2, "face": 3}
    out = []
    for it in sorted(heads, key=lambda i: order[i["binding"]["meta"]["slot"]]):
        b = it["binding"]
        p = gfit.fit(body, neutral, [it], skin=skin, check_poses=())[0]
        slot = b["meta"]["slot"]
        if slot != "face":
            under = list(lower)
            if slot == "beard" and it["extras"].get("over") in ("chaperon", "cowl"):
                under += [q for q in out if q["extras"].get("garment") == it["extras"]["over"]]
            if slot == "head" and it["extras"].get("garment") not in HEAD_UNDER_FIRST:
                # 2026-12-10 lane P2: a helm worn over a mail coif clears it (the coif is fitted first:
                # head_plan puts it before the helm) -- the bascinet's aventail lies on the coif's cape
                under += [q for q in out if q["extras"].get("garment") in HEAD_UNDER_FIRST]
            P = p["positions"].copy()
            thick = [q for q in lower if q["extras"].get("garment") in LIFT_OVER]
            if slot == "head" and thick:
                P = lift_over(P, b, thick)
            P = hm.clear_again(P, b, body, under)
            p = dict(p, positions=P, normals=base.vertex_normals(P, b["faces"]))
        out.append(p)
    return out


def assemble(cid, body, neutral, items, out_path, file_extras_add=None, bake_dir=None, parts_out=None):
    """bake_dir: the folder holding this body's body_<cid>.glb and poses.json
    (default out/ship_bake/; the Fit Studio's extra bodies live in
    out/studio_bake/). parts_out: a list that receives the fitted garment
    parts before they are merged (the studio measures them)."""
    bake = BAKE if bake_dir is None else pathlib.Path(bake_dir)
    js, bparts, skin = glb.load_parts(bake / f"body_{cid}.glb")
    bp = bparts[0]
    skin["body_part"] = {"positions": bp["positions"], "joints": bp["joints"],
                         "weights": bp["weights"], "indices": bp["indices"]}
    poses = json.loads((bake / "poses.json").read_text())
    heads = [i for i in items if is_head(i)]
    gparts = gfit.fit(body, neutral, [i for i in items if not is_head(i)], skin=skin,
                      check_poses=[{k: np.array(v) for k, v in poses["arms_down"].items()}])
    if heads:
        gparts += fit_heads(body, neutral, heads, gparts, skin)
    if parts_out is not None:
        parts_out.extend(gparts)
    for g in gparts:
        it = next(i for i in items if i["extras"] is g["extras"])
        t = it["binding"].get("trim")
        g["trim"] = np.zeros(len(g["positions"])) if t is None else np.asarray(t, float)
    hidden = gfit.hide_mask(bp["positions"], bp["indices"], bp["normals"], gparts,
                            **gfit.hide_kwargs(js.get("extras"), skin, bp))
    keepF = bp["indices"][~hidden[bp["indices"]].all(axis=1)]
    # the carver's finish on the hair and beard (garments/carve.py): gouge cuts and the wash.
    # AFTER the hide mask (the cuts only go in, a few mm: no dropped skin is uncovered) and
    # before the AO, which then sees the cuts; seeded per soul and part.
    if gcarve.strength() > 0:
        metas = [next(i for i in items if i["extras"] is g["extras"])["binding"]["meta"] for g in gparts]
        covers = [g["positions"] for g, m in zip(gparts, metas) if m.get("slot") == "head"]
        for k, (g, meta) in enumerate(zip(gparts, metas)):
            if meta.get("slot") in gcarve.SLOTS:
                gparts[k] = gcarve.carve_part(g, body, meta["id"], meta.get("params"), f"{cid}:{meta['id']}",
                                              covers=covers)
    gparts = gcover.drop_covered(gparts)
    gparts = merge_small(gparts)
    # the carved hand (garments/mitten.py): the fingered hand's faces are dropped and ONE mitten,
    # scaled to this body's own hand, is sewn to the wrist loop they leave. Part of the body
    # primitive (the skin's colour and shader); its cuts ride the wash like the hair's.
    mit, mit_info = gmitten.apply(body, neutral, bp, keepF, hidden)
    hand = mit or dict(positions=bp["positions"], normals=bp["normals"], joints=bp["joints"],
                       weights=bp["weights"], indices=keepF, wash=None)
    parts = [dict(name="body", positions=hand["positions"], normals=hand["normals"],
                  joints=hand["joints"], weights=hand["weights"], indices=hand["indices"],
                  extras=bp["extras"], base_color=(0.78, 0.72, 0.66, 1.0), trim=None, wash=hand["wash"])]
    for g in gparts:
        rgb = [int(g["extras"]["hex"][i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts.append(dict(name=g["name"], positions=g["positions"], normals=base.vertex_normals(
            g["positions"], g["indices"]) if len(g["indices"]) else g["normals"],
            joints=g["joints"], weights=g["weights"], indices=g["indices"],
            extras=g["extras"], base_color=(*rgb, 1.0), trim=g["trim"], wash=g.get("wash")))
    # AO over the whole figure; the relaxed rest bakes it arms out (ao.ao_pose)
    aos = bake_ao_parts(parts, skin, ao_pose(poses))
    for i, p in enumerate(parts):
        ao = aos[i]
        fade = leg_fade(p["positions"][:, 1], body.y_hip, body.y_knee, body.y_ankle)
        if i == 0:
            B = np.zeros(len(fade))
        else:
            B = np.where(p["trim"] > 0.5, 0.5, 1.0)
        if p.get("wash") is not None:
            ao = ao * p["wash"]              # paint pooled in the cuts: the wood shader's dark wash
        p["colors"] = np.c_[fade, ao, B, np.ones(len(fade))]
    for p in parts:
        p.pop("trim", None)
        p.pop("wash", None)
    # how the cloth MOVES (garments/motion.py), last of all: hanging cloth is
    # handed from the leg joints to garment-only helper joints. Nothing above
    # sees it -- positions, faces, AO and the body's skin are as they were.
    helpers, cloth = gmotion.apply(body, bp, parts[1:])
    W = glb.pose_worlds(skin)
    joints = gmotion.joints_for(skin["names"], skin["parents"], W, helpers)
    ex = dict(js.get("extras", {}))
    ex.update(file_extras_add or {})
    if cloth:
        ex["cloth"] = cloth
    if mit_info:
        ex["hands"] = {"mitten": 1, "grip": mit_info["grip"]}
    glb.write_glb(out_path, parts, joints, ex)
    counts = {p["name"]: {"vertices": int(len(p["positions"])), "triangles": int(len(p["indices"]))}
              for p in parts}
    counts["body"]["triangles_dropped_by_hide_mask"] = int(len(bp["indices"]) - len(keepF))
    if mit_info:
        counts["body"]["mitten"] = {k: mit_info[k] for k in ("triangles", "triangles_replaced", "scale")}
    counts["total_triangles"] = int(sum(len(p["indices"]) for p in parts))
    counts["primitives"] = len(parts)
    return counts


# ---------------------------------------------------------------------------
# the outfits
# ---------------------------------------------------------------------------
def outfit(cid):
    """Station-appropriate outfits for the eight sample souls."""
    O = {
        # King Harald (lord, 170 cm, 93 kg): fur and a chain of office
        "bf53633f-171a-48bf-963e-856dd23dcf43": [
            item("hose", "black"), item("boots", "walnut brown", len="calf"),
            item("cotehardie", "royal purple", "velvet", len="knee", slot="body"),
            item("hip_belt", "black"),
            item("fur_mantle", "crimson", "fine wool", params={"len": "calf"}, trim="ermine", lining="ermine"),
            item("chain_office", "gilt", "gilt", trim="garnet"),
        ],
        # Bethoc of Crowsnest (lady): the fitted gown, hanging sleeves, fur, jewelled girdle
        "31f098a4-269c-496b-8a90-ea18bff4f2a8": [
            item("shoes", "black"),
            item("gown", "murrey", "velvet", params={"sleeve": "hanging", "waist": "pointed"},
                 trim="bleached linen", lining="cloth-of-gold"),
            item("jewel_girdle", "gilt", "gilt", trim="garnet"),
            item("fur_collar", "sable", "fur", trim="sable tips"),
        ],
        # Sir Baldwin of Nessford (martial, 202 cm): plate over mail, a sword
        "ch_719b2718915a": [
            item("hose", "russet"), item("boots", "walnut brown", len="knee"),
            item("hauberk", "undyed grey", "mail", sleeve="tight"),
            item("jupon", "azure", "wool", pattern="mi_parti", dye2="weld yellow"),
            item("buckle_belt", "dark leather", "leather", params={"at": "hip"}, trim="brass"),
            item("sword", "dark leather", "leather", trim="bright steel"),
            item("plate", "bright steel", "plate"),
        ],
        # Thorstein Mason (officer): shirt and a knee-length overtunic, belt and pouch
        "b518042f-2cc0-479c-a071-71c32aadd365": [
            item("hose", "walnut brown"), item("shoes", "walnut brown"),
            item("shirt", "bleached linen", "linen"),
            item("overtunic", "woad blue", "wool", params={"len": "knee"}),
            item("buckle_belt", "leather", "leather", params={"at": "waist"}, trim="brass"),
            item("pouch", "leather", "leather", trim="brass"),
        ],
        # Odo Chandler (clergy): habit, cord, a cross on a cord
        "ch_4ae3ba0e1cd1": [
            item("shoes", "black"), item("habit", "russet", "wool"), item("cord", "undyed fawn", "linen"),
            item("cross_pendant", "black cord", "linen", trim="boxwood"),
        ],
        # Svanhild Baker (commoner woman, BMI 33): a plain fitted gown, belt and pouch
        "5311d672-37d7-4bb0-a703-c2061b09a2ff": [
            item("shoes", "walnut brown"),
            item("gown", "woad-and-weld green", "wool", params={"sleeve": "tight", "waist": "straight"},
                 trim="unbleached linen", lining="unbleached linen"),
            item("buckle_belt", "leather", "leather", params={"at": "waist"}, trim="brass"),
            item("pouch", "leather", "leather", trim="brass"),
        ],
        # Vali Weaver (thin man): the placket tunic, belt and pouch
        "0258c2c6-0dd7-4962-9c0f-303286ccf585": [
            item("hose", "russet"), item("shoes", "walnut brown"),
            item("placket_tunic", "undyed fawn", "wool", params={"len": "knee"}, trim="boxwood"),
            item("buckle_belt", "leather", "leather", params={"at": "waist"}, trim="brass"),
            item("pouch", "leather", "leather", trim="brass"),
        ],
        # Lleucu of Dorgard (a noble girl of 8): a little gown and a girdle
        "5ab027e4-b878-4a8d-a848-b4589f6df64c": [
            item("shoes", "black"),
            item("gown", "azure", "fine wool", params={"sleeve": "tight", "waist": "pointed"},
                 trim="bleached linen", lining="weld yellow"),
            item("jewel_girdle", "gilt", "gilt", trim="sapphire"),
        ],
    }
    return [x for x in O[cid] if x[0] in REGISTRY]


def head(s0, s, body_spec):
    """The head exactly as dress.py puts it on in out/ship_bake/: hair, beard,
    head covering and (when head_plan.FACE_PAINT / MANNEQUIN_FACE_PAINT is set)
    the painted face, as head_plan.py chooses them from the soul's rolled
    outfit (the bake's souls.json `outfit`; rolled again if absent -- the roll
    is the soul's own, so it is the same). The note goes to s["head_plan"].
    body_spec: this outfit -- a hood worn down over a fur mantle or collar is
    cut to lie on it (head_plan.HOOD_ON)."""
    values = s0.get("outfit") or ov.roll_outfit(dress.soul_for_outfit(s0))
    items, _ = head_plan.add_head(s, values, list(body_spec), [])
    out = [(g, p, e) for g, p, e in items[len(body_spec):] if g in REGISTRY]
    worn = {g for g, _, _ in body_spec}
    if worn & set(HOOD_OFF_WITH):
        # the neck, inside out: the tunic's collar, the mantle's fur lying flat
        # on the shoulders, the chain on the fur, the beard over all. A hood
        # worn down adds a third collar there (its cape over the fur, under the
        # chain) and the three fought in every view: it stays off.
        hood = [g for g, _, _ in out if g in ("chaperon", "cowl")]
        if hood:
            s.setdefault("head_plan", {})["hood_off"] = f"{hood[0]} not worn with {'+'.join(sorted(worn & set(HOOD_OFF_WITH)))}"
        out2 = []
        for g, p, e in out:
            if g in ("chaperon", "cowl"):
                continue
            if g.startswith("beard:") and (p or {}).get("over"):
                p = {k: v for k, v in p.items() if k not in ("over", "on")}
                e = {k: v for k, v in e.items() if k not in ("over", "on")}
            out2.append((g, p, e))
        out = out2
    return out


# 2026-12-10 lane P2: head coverings worn UNDER another and fitted before it (fit_heads): the mail coif
HEAD_UNDER_FIRST = ("mail_coif",)

# a hood worn down is left off over these (head(): the king's neck)
HOOD_OFF_WITH = ("fur_mantle",)
# head items that go into the BODY pass, at this layer, when the piece named
# is worn: a cowl worn down UNDER a cross pendant (the pendant lies on the
# cowl's cape -- in the head pass the cape buried it). (A veil-wimple under a
# fur collar was tried: the collar, lifted over the wimple's broad drape,
# swelled up to the chin. The veil lies OVER the fur instead: lift_over.)
UNDER = {"cowl": ("cross_pendant", 2.55)}
# head coverings lifted cleanly OVER these pieces in the head pass (lift_over)
LIFT_OVER = ("fur_collar",)
# 2026-12-10 lane P3: the robe of estate's ermine cape is as thick as a fur collar (a veil over it),
# and a hood worn down is left off over it as over the fur mantle (a third collar at the neck)
LIFT_OVER += ("ermine_cape",)
HOOD_OFF_WITH += ("robe_of_estate",)


def lift_over(P, b, under, gap=0.008, reach=0.09, rings=3, iters=8):
    """A head covering laid over a thick piece (a veil over a fur collar) as
    one piece: the layer push it needs there (fit.resolve_layers with a reach
    past the piece's thickness; the head pass's own clearance reaches 3 cm,
    and a fur collar is thicker -- the veil's hem came through it in pale
    shards), DILATED a few rings over the covering's own mesh and smoothed,
    so its hem rides over the fur instead of being pushed vertex by vertex."""
    F = b["faces"]
    uV = np.concatenate([p["positions"] for p in under])
    offs = np.cumsum([0] + [len(p["positions"]) for p in under])
    uF = np.concatenate([p["indices"] + o for p, o in zip(under, offs[:-1])])
    Q = gfit.resolve_layers(P, F, uV, uF, gap=gap, iters=3, reach=reach)
    N = base.vertex_normals(P, F)
    s = ((Q - P) * N).sum(1).clip(0, None)
    E = base.mesh_edges(F)
    for _ in range(rings):
        t = s.copy()
        np.maximum.at(t, E[:, 0], s[E[:, 1]])
        np.maximum.at(t, E[:, 1], s[E[:, 0]])
        s = t
    S = base.laplacian_smooth(np.c_[s, s, s], F, s > 0, iters=iters)[:, 0]
    s = np.maximum(s * 0.6, S).clip(0, None)
    rim = b["rim_src"] >= 0
    s[rim] = s[b["rim_src"][rim]]
    return P + s[:, None] * N


# A hood worn down ON a mantle goes into the body pass just above the mantle
# (LAYER 3) and under the chain of office (3.5): the chain lies on its cape,
# the beard (head pass) over both.
HOOD_ON_LAYER = 3.2


def make_items(spec, neutral, rebuild=False):
    items = []
    worn = {g for g, _, _ in spec}
    for g, p, e in spec:
        b = binding(g, p, neutral, rebuild)
        it = {"binding": b, "extras": e}
        if b["meta"]["slot"] == "head" and (p or {}).get("on"):
            it["binding"] = dict(b, meta=dict(b["meta"], layer=HOOD_ON_LAYER))
        elif g in UNDER and UNDER[g][0] in worn:
            it["binding"] = dict(b, meta=dict(b["meta"], layer=UNDER[g][1]))
            it["body_pass"] = True
        items.append(it)
    return items


# catalogue: each new piece on the neutral, the heaviest (BMI), the giant, the thinnest, the child
CATALOGUE_BODIES = ["neutral", "5311d672-37d7-4bb0-a703-c2061b09a2ff", "ch_719b2718915a",
                    "0258c2c6-0dd7-4962-9c0f-303286ccf585", "5ab027e4-b878-4a8d-a848-b4589f6df64c"]


def catalogue_sets():
    hose, shoes, boots = item("hose", "russet"), item("shoes", "walnut brown"), item("boots", "tawny", len="calf")
    belt = item("buckle_belt", "leather", "leather", params={"at": "waist"}, trim="brass")
    pouch_ = item("pouch", "leather", "leather", trim="brass")
    cote_h = item("cotehardie", "azure", "wool", len="knee", slot="body")
    S = {
        "gown_tight": [shoes, item("gown", "madder red", "wool", params={"sleeve": "tight", "waist": "pointed"},
                                   trim="bleached linen", lining="unbleached linen")],
        "gown_hanging": [shoes, item("gown", "murrey", "velvet", params={"sleeve": "hanging", "waist": "pointed"},
                                     trim="bleached linen", lining="cloth-of-gold")],
        "gown_straight": [shoes, item("gown", "slate blue", "wool", params={"sleeve": "tight", "waist": "straight"},
                                      trim="bleached linen", lining="unbleached linen")],
        "fur_collar": [hose, boots, cote_h, item("hip_belt", "black"),
                       item("fur_collar", "sable", "fur", trim="sable tips")],
        "fur_mantle": [hose, boots, cote_h, item("fur_mantle", "crimson", "fine wool", params={"len": "calf"},
                                                 trim="ermine", lining="ermine")],
        "overtunic_knee": [hose, shoes, item("shirt", "bleached linen", "linen"),
                           item("overtunic", "woad blue", "wool", params={"len": "knee"}), belt, pouch_],
        "overtunic_hip": [hose, shoes, item("shirt", "unbleached linen", "linen"),
                          item("overtunic", "madder red", "wool", params={"len": "hip"}), belt],
        "placket_tunic": [hose, shoes, item("placket_tunic", "undyed fawn", "wool", params={"len": "knee"}, trim="boxwood"),
                          belt, pouch_],
        "jewel_girdle": [shoes, item("gown", "deep green", "velvet", params={"sleeve": "tight", "waist": "pointed"},
                                     trim="bleached linen", lining="unbleached linen"),
                         item("jewel_girdle", "gilt", "gilt", trim="garnet")],
        "cross_pendant": [shoes, item("habit", "russet", "wool"), item("cord", "undyed fawn", "linen"),
                          item("cross_pendant", "black cord", "linen", trim="boxwood")],
        "chain_office": [hose, boots, cote_h, item("chain_office", "gilt", "gilt", trim="garnet")],
        "plate_sword": [hose, item("boots", "walnut brown", len="knee"), item("hauberk", "undyed grey", "mail", sleeve="tight"),
                        item("buckle_belt", "dark leather", "leather", params={"at": "hip"}, trim="brass"),
                        item("sword", "dark leather", "leather", trim="bright steel"),
                        item("plate", "bright steel", "plate")],
    }
    return {k: [x for x in v if x[0] in REGISTRY] for k, v in S.items()}


# ---------------------------------------------------------------------------
def load():
    bodies = base.load_bodies()
    souls = json.loads((BAKE / "souls.json").read_text(encoding="utf-8"))
    return bodies, souls


def copy_bake():
    for p in BAKE.glob("body_*.glb"):
        shutil.copy2(p, OUTW / p.name)
    shutil.copy2(BAKE / "poses.json", OUTW / "poses.json")


def run_dress(rebuild=False):
    bodies, souls = load()
    neutral = bodies["neutral"]
    copy_bake()
    out = []
    for s0 in souls:
        cid = s0["cid"]
        s = {k: v for k, v in s0.items() if k not in ("outfit", "outfit_sentence", "built", "not_built_yet",
                                                       "hidden_layers", "dressed_glb", "parts", "head_plan")}
        s["glb"] = f"out/ship_wardrobe/body_{cid}.glb"
        if cid == "neutral":
            out.append(s)
            continue
        spec = outfit(cid)
        spec = spec + head(s0, s, spec)
        items = make_items(spec, neutral, rebuild)
        t = time.perf_counter()
        counts = assemble(cid, bodies[cid], neutral, items, OUTW / f"dressed_{cid}.glb",
                          {"wardrobe": [g for g, _, _ in spec]})
        s["wardrobe"] = [{"garment": g, "params": p, **{k: e[k] for k in ("dye", "hex", "fabric", "trim",
                                                                         "trim_hex", "lining", "lining_hex")
                                                        if k in e}} for g, p, e in spec]
        s["dressed_glb"] = f"out/ship_wardrobe/dressed_{cid}.glb"
        s["parts"] = counts
        out.append(s)
        print(f"{s['name'][:26]:26s} {counts['total_triangles']:6d} t  {counts['primitives']} prims  "
              + "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items() if isinstance(v, dict))
              + f"  ({time.perf_counter() - t:.0f}s)", flush=True)
    (OUTW / "souls.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    write_poke("dressed_*.glb", "poke_dressed.json")


def write_poke(pattern, name):
    """render_ship.poke on every file: body vertices still outside a garment,
    away from its openings (poke-through)."""
    from render_ship import poke
    rep = {p.stem: poke(p) for p in sorted(OUTW.glob(pattern))}
    (PREV / name).write_text(json.dumps(rep, indent=1))
    bad = {k: v for k, v in rep.items() if v}
    print(f"poke-through ({name}): {len(bad)} of {len(rep)} files with any: "
          + json.dumps({k: {g: x["vertices"] for g, x in v.items()} for k, v in bad.items()}), flush=True)


def run_catalogue(only=None, rebuild=False):
    bodies, souls = load()
    neutral = bodies["neutral"]
    copy_bake()
    p = OUTW / "catalogue_sets.json"
    sets = json.loads(p.read_text()) if p.exists() else {}
    report = {}
    for name, spec in catalogue_sets().items():
        if only and name not in only:
            continue
        items = [{"binding": binding(g, pp, neutral, rebuild), "extras": e} for g, pp, e in spec]
        sets[name] = CATALOGUE_BODIES
        for cid in CATALOGUE_BODIES:
            counts = assemble(cid, bodies[cid], neutral, items, OUTW / f"catalogue_{name}_{cid}.glb")
            report[f"{name}/{cid}"] = counts
            print(f"  {name:16s} {cid[:12]:12s} {counts['total_triangles']:6d} t  "
                  + "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items() if isinstance(v, dict)),
                  flush=True)
    p.write_text(json.dumps(sets, indent=1))
    write_poke("catalogue_*.glb", "poke_catalogue.json")
    rp = PREV / "catalogue_counts.json"
    old = json.loads(rp.read_text()) if rp.exists() else {}
    old.update(report)
    rp.write_text(json.dumps(old, indent=1))


# ---------------------------------------------------------------------------
# renders
# ---------------------------------------------------------------------------
def posed(path, pose="arms_down"):
    poses = json.loads((BAKE / "poses.json").read_text())
    op = PREV / f"posed_{pose}_{path.stem}.glb"
    preview.posed_static(path, poses[pose], op)
    return op


def blender(job, tag):
    jp = PREV / f"job_{tag}.json"
    jp.write_text(json.dumps(job, indent=1))
    r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P",
                        str(SPIKE / "wardrobe" / "blender_wardrobe.py"), "--", str(jp)],
                       capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
    done = [l for l in r.stdout.splitlines() if l.startswith("RENDERED")]
    if len(done) != len(job["views"]):
        print(r.stdout[-3000:], r.stderr[-3000:])
        raise SystemExit(f"blender job {tag} failed")
    return [l.split(" ", 1)[1] for l in done]


def render_line(paths, tag, views=("front", "threequarter", "back"), res=(2400, 1300), gap=0.3):
    pp = [posed(p) for p in paths]
    job = {"items": preview.lineup(pp, gap, "x"), "res": list(res),
           "views": [{"out": str(PREV / f"{tag}_{v}.png"), "dir": VIEWS[v]} for v in views]}
    return blender(job, tag)


def render_close(path, tag, targets, res=(1400, 1400)):
    """targets: {name: ((x, y, z) in the posed figure, ortho_scale, [views])}"""
    pp = posed(path)
    out = []
    for name, (tgt, sc, views) in targets.items():
        job = {"items": [{"glb": str(pp), "x": 0.0}], "res": list(res),
               "views": [{"out": str(PREV / f"close_{tag}_{name}_{v}.png"), "dir": VIEWS[v],
                          "target": list(tgt), "ortho_scale": sc} for v in views]}
        out += blender(job, f"close_{tag}_{name}")
    return out


def run_render(kinds=("dressed", "catalogue", "close"), only=None):
    if "dressed" in kinds:
        souls = [s for s in json.loads((OUTW / "souls.json").read_text(encoding="utf-8"))
                 if s["cid"] != "neutral"]
        paths = [OUTW / f"dressed_{s['cid']}.glb" for s in souls]
        for half, sel in (("a", paths[:4]), ("b", paths[4:])):
            print("\n".join(render_line(sel, f"dressed_{half}_arms_down")), flush=True)
    if "catalogue" in kinds:
        sets = json.loads((OUTW / "catalogue_sets.json").read_text())
        for name, cids in sets.items():
            if only and name not in only:
                continue
            paths = [OUTW / f"catalogue_{name}_{c}.glb" for c in cids]
            print("\n".join(render_line(paths, f"catalogue_{name}_arms_down", res=(2600, 1300), gap=0.25)),
                  flush=True)
    if "close" in kinds:
        run_close()


def _y_of(path, frac):
    _, parts, _ = glb.load_parts(path)
    y = np.concatenate([p["positions"][:, 1] for p in parts])
    return float(y.max() * frac)


def run_close():
    """The hardware, close: belt, buckle and pouch; the sword; the girdle; the
    pendant; the chain of office; the plate; the fur; the gown's neckline,
    cuff and hanging sleeve."""
    souls = {s["cid"]: s for s in json.loads((OUTW / "souls.json").read_text(encoding="utf-8"))}
    D = lambda cid: OUTW / f"dressed_{cid}.glb"
    jobs = [
        ("thorstein", "b518042f-2cc0-479c-a071-71c32aadd365",
         {"belt_pouch": (0.58, 0.45, ["front", "threequarter"]), "neck": (0.83, 0.42, ["front"])}),
        ("vali", "0258c2c6-0dd7-4962-9c0f-303286ccf585",
         {"placket": (0.80, 0.45, ["front"]), "belt_pouch": (0.57, 0.45, ["threequarter_r"])}),
        ("baldwin", "ch_719b2718915a",
         {"plate": (0.80, 0.75, ["front", "threequarter"]), "sword": (0.50, 0.75, ["threequarter", "side"])}),
        ("bethoc", "31f098a4-269c-496b-8a90-ea18bff4f2a8",
         {"bodice": (0.78, 0.55, ["front", "threequarter"]), "girdle": (0.55, 0.55, ["front"]),
          "sleeve": (0.55, 0.9, ["side", "back"])}),
        ("odo", "ch_4ae3ba0e1cd1", {"pendant": (0.78, 0.45, ["front", "threequarter"])}),
        ("harald", "bf53633f-171a-48bf-963e-856dd23dcf43",
         {"chain": (0.80, 0.55, ["front", "threequarter"]), "mantle_edge": (0.45, 0.9, ["threequarter", "back"])}),
        ("svanhild", "5311d672-37d7-4bb0-a703-c2061b09a2ff", {"bodice": (0.75, 0.6, ["front", "threequarter"])}),
    ]
    out = []
    for tag, cid, spec in jobs:
        p = D(cid)
        if not p.exists():
            continue
        pp = posed(p)
        _, parts, _ = glb.load_parts(pp)
        allp = np.concatenate([q["positions"] for q in parts])
        H = float(allp[:, 1].max())
        targets = {k: ((0.0, H * f, 0.0), sc, v) for k, (f, sc, v) in spec.items()}
        out += render_close(p, tag, targets)
    print("\n".join(out), flush=True)


def _souls_dressed():
    return [s for s in json.loads((OUTW / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]


def run_heads():
    """Heads and shoulders of the eight dressed souls, front and three-quarter
    (preview/heads_<view>.png), two rows of four."""
    import head_look as hl
    close = [hl.posed(OUTW / f"dressed_{s['cid']}.glb", PREV / f"posedhead_{s['cid']}.glb", crop=0.50)
             for s in _souls_dressed()]
    print("\n".join(hl.render_grid([close[:4], close[4:]], "heads", ["front", "threequarter"], below=0.45,
                                   cell_px=560, row_gap=0.1, outdir=PREV, render=blender)), flush=True)


def run_paint():
    """The painted-face option on the finished heads: one row per soul, the
    bare face then each design (preview/heads_paint_<view>.png). The GLBs go
    to out/ship_wardrobe/paint/ (never the top level: the viewer reads that)."""
    import head_look as hl
    bodies, souls = load()
    neutral = bodies["neutral"]
    designs = list(REGISTRY["face_paint"].DESIGNS)
    pd = OUTW / "paint"
    pd.mkdir(exist_ok=True)
    rows = []
    for s0 in souls:
        cid = s0["cid"]
        if cid == "neutral":
            continue
        s = dict(s0)
        row = [hl.posed(OUTW / f"dressed_{cid}.glb", PREV / f"posedpaint_bare_{cid}.glb", crop=0.33)]
        for d in designs:
            spec = outfit(cid)
            spec = spec + [x for x in head(s0, s, spec) if x[0] != "face_paint"] + [(
                "face_paint", {"design": d},
                {"garment": "face_paint", "slot": "face", "part": "face_paint", "hex": REGISTRY["face_paint"].HEX,
                 "fabric": "paint", "pattern": "plain", "design": d})]
            items = make_items(spec, neutral)
            out = pd / f"paint_{d}_{cid}.glb"
            assemble(cid, bodies[cid], neutral, items, out)
            row.append(hl.posed(out, PREV / f"posedpaint_{d}_{cid}.glb", crop=0.33))
        rows.append(row)
        print(f"  paint: {s0['name']}", flush=True)
    print("\n".join(hl.render_grid(rows, "heads_paint", ["front", "threequarter"], below=0.30, cell_px=300,
                                   row_gap=0.05, gap=0.06, outdir=PREV, render=blender)), flush=True)


# ---------------------------------------------------------------------------
# before / after pairs (the same camera on two sets of GLBs)
# ---------------------------------------------------------------------------
HARALD, BETHOC, VALI = ("bf53633f-171a-48bf-963e-856dd23dcf43", "31f098a4-269c-496b-8a90-ea18bff4f2a8",
                        "0258c2c6-0dd7-4962-9c0f-303286ccf585")
THORSTEIN, SVANHILD, ODO = ("b518042f-2cc0-479c-a071-71c32aadd365", "5311d672-37d7-4bb0-a703-c2061b09a2ff",
                            "ch_4ae3ba0e1cd1")
LLEUCU = "5ab027e4-b878-4a8d-a848-b4589f6df64c"
# name: (file stem, fraction of the BODY's posed height for the target, ortho scale, views)
PAIRS = {
    "king_neck": (f"dressed_{HARALD}", 0.86, 0.42, ["front", "threequarter", "back"]),
    "lady_collar": (f"dressed_{BETHOC}", 0.86, 0.40, ["front", "threequarter"]),
    "placket_tunic": (f"dressed_{VALI}", 0.68, 0.62, ["front", "threequarter"]),
    "overtunic": (f"dressed_{THORSTEIN}", 0.68, 0.62, ["front", "threequarter"]),
    "gown_bodice_heaviest": (f"dressed_{SVANHILD}", 0.70, 0.62, ["front", "threequarter", "side"]),
    "friar_pendant": (f"dressed_{ODO}", 0.74, 0.50, ["front", "threequarter"]),
    "fur_collar_neutral": ("catalogue_fur_collar_neutral", 0.84, 0.48, ["front", "threequarter", "back"]),
    "fur_collar_heaviest": (f"catalogue_fur_collar_{SVANHILD}", 0.84, 0.50, ["front", "threequarter", "back"]),
    "fur_collar_child": (f"catalogue_fur_collar_{LLEUCU}", 0.84, 0.34, ["front", "threequarter", "back"]),
}


def run_pairs(src, tag, names=None):
    """Close shots of PAIRS from the GLBs in `src` -> preview/ab/<name>_<view>_<tag>.png.
    The target is placed on the BODY's posed height, so a before and an after
    of the same soul share the camera exactly."""
    src = pathlib.Path(src)
    od = PREV / "ab"
    od.mkdir(exist_ok=True)
    poses = json.loads((BAKE / "poses.json").read_text())
    out = []
    for name, (stem, frac, sc, views) in PAIRS.items():
        if names and name not in names:
            continue
        p = src / f"{stem}.glb"
        if not p.exists():
            print(f"  pairs: {p} missing")
            continue
        pp = od / f"posed_{tag}_{stem}.glb"
        preview.posed_static(p, poses["arms_down"], pp)
        _, parts, _ = glb.load_parts(pp)
        H = float(parts[0]["positions"][:, 1].max())
        job = {"items": [{"glb": str(pp), "x": 0.0}], "res": [1100, 1100],
               "views": [{"out": str(od / f"{name}_{v}_{tag}.png"), "dir": VIEWS[v],
                          "target": [0.0, H * frac, 0.0], "ortho_scale": sc} for v in views]}
        out += blender(job, f"ab_{tag}_{name}")
    print("\n".join(out), flush=True)


def compose_pairs():
    """preview/ab_<name>_<view>.png: BEFORE | AFTER side by side."""
    from PIL import Image, ImageDraw
    od = PREV / "ab"
    made = []
    for name, (_, _, _, views) in PAIRS.items():
        for v in views:
            a, b = od / f"{name}_{v}_before.png", od / f"{name}_{v}_after.png"
            if not (a.exists() and b.exists()):
                continue
            A, B = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
            C = Image.new("RGB", (A.width + B.width + 20, max(A.height, B.height) + 40), (20, 20, 20))
            C.paste(A, (0, 40))
            C.paste(B, (A.width + 20, 40))
            d = ImageDraw.Draw(C)
            d.text((10, 10), f"BEFORE  {name} {v}", fill=(230, 230, 230))
            d.text((A.width + 30, 10), "AFTER", fill=(230, 230, 230))
            o = PREV / f"ab_{name}_{v}.png"
            C.save(o)
            made.append(str(o))
    print("\n".join(made), flush=True)


def main():
    args = sys.argv[1:]
    if "pairs" in args:
        # python ship/dress_wardrobe.py pairs <src_dir> <before|after> [name,name]
        i = args.index("pairs")
        names = args[i + 3].split(",") if len(args) > i + 3 else None
        run_pairs(args[i + 1], args[i + 2], names)
        return
    if "compose" in args:
        compose_pairs()
        return
    rebuild = "--rebuild" in args
    only = None
    if "--only" in args:
        only = args[args.index("--only") + 1].split(",")
    stages = [a for a in args if a in ("dress", "catalogue", "render", "close", "heads", "paint", "figures")] \
        or ["dress", "catalogue", "render"]
    if rebuild:
        for p in (BAKE / "garments").glob("*.npz"):
            if p.name.split("__")[0].split(".")[0] in WARDROBE:
                p.unlink()
    if "dress" in stages:
        run_dress()
    if "catalogue" in stages:
        run_catalogue(only)
    if "render" in stages:
        kinds = ["catalogue"]
        if not only and (OUTW / "souls.json").exists():
            kinds += ["dressed", "close"]
        run_render(kinds, only=only)
        if "dressed" in kinds:
            run_heads()
    else:
        if "figures" in stages:
            run_render(["dressed"])
        if "close" in stages:
            run_close()
        if "heads" in stages:
            run_heads()
    if "paint" in stages:
        run_paint()


if __name__ == "__main__":
    main()
