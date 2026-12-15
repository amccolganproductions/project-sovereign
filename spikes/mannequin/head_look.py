"""Look sheets for the carved hair, beards and the painted-face option, on the
SHIP bake (out/ship_bake/). Run after ship/bake_ship.py.

    python head_look.py [catalogue] [beards] [souls] [paint] [small] [bare]
                        [bodies] [collars] [coif]
                        [--only style,style] [--rebuild]
                        (default: catalogue beards souls paint)

  look_hair_bodies_<view>.png   the long styles on the neutral, the child, the
                                thinnest and the heaviest soul
  look_hair_collars_<view>.png  long hair over the fur collar, fur mantle and
                                plate (the wardrobe's bindings must be built)
  look_hair_coif_<view>.png     what shows of each style under a coif

Writes out/ship_bake/preview/:
  look_hair_<view>.png          every hair style on the neutral head, three
                                hair colours (rows), front / threequarter /
                                profile / back
  look_beards_<view>.png        every beard on the neutral head (shorn hair),
                                three colours
  look_souls_<view>.png         the eight dressed souls' heads, close, as rolled
  look_souls_small.png          the same eight heads ~60 px tall, one strip
  look_paint_<view>.png         the painted-face marks beside the bare face, on
                                four different heads
  look_bare_<view>.png          the bare ship heads (reference)
Proof GLBs go to out/ship_bake/head_look/ (never the bake's top level).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
BAKE = HERE / "out" / "ship_bake"
os.environ.setdefault("MANNEQUIN_OUT", str(BAKE))
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import common  # noqa: E402
import glb  # noqa: E402
import preview  # noqa: E402
import dress  # noqa: E402
import head_plan  # noqa: E402
import outfit_values as ov  # noqa: E402
from garments import REGISTRY, build, base  # noqa: E402

OUT = common.OUT
PREVIEW = common.PREVIEW
LOOK = OUT / "head_look"
LOOK.mkdir(exist_ok=True)
POSES = json.loads((OUT / "poses.json").read_text())
VIEWS = {"front": [0, 0.05, 1], "threequarter": [0.72, 0.18, 0.66], "profile": [1, 0.04, 0],
         "back": [0, 0.12, -1], "top": [0.0001, 1, 0.25]}
COLOURS = ["black", "chestnut", "flaxen"]

# the hair catalogue: (label, gid, params)
HAIR = [
    ("shorn", "hair:shorn", {}),
    ("shorn balding", "hair:shorn", {"balding": True}),
    ("cropped", "hair:cropped", {}),
    ("cropped curly", "hair:cropped", {"tex": "curly"}),
    ("bowl", "hair:bowl", {}),
    ("tonsure", "hair:tonsure", {}),
    ("collar bob", "hair:rolled_bob", {}),
    ("collar wavy", "hair:rolled_bob", {"tex": "wavy"}),
    ("collar curly", "hair:rolled_bob", {"tex": "curly"}),
    ("shoulder", "hair:rolled_bob", {"len": "shoulder"}),
    ("long loose", "hair:long_loose", {}),
    ("long wavy", "hair:long_loose", {"tex": "wavy"}),
    ("long curly", "hair:long_loose", {"tex": "curly"}),
    ("waist", "hair:long_loose", {"len": "waist"}),
    ("one plait", "hair:plait", {}),
    ("two plaits", "hair:plaits", {}),
    ("coiled braids", "hair:braids_coiled", {}),
    ("crown braid", "hair:crown_braid", {}),
    ("ribbon plait", "hair:plait", {"ribbon": True}),
    ("ribbon crown", "hair:crown_braid", {"ribbon": True}),
]
BEARDS = [
    ("moustache", "beard:moustache", {}),
    ("short", "beard:short_beard", {}),
    ("full", "beard:full_beard", {}),
    ("long", "beard:long_beard", {}),
    ("pointed", "beard:pointed_beard", {}),
    ("forked", "beard:forked_beard", {}),
    ("braided", "beard:braided_beard", {}),
    ("full curly", "beard:full_beard", {"tex": "curly"}),
]


def souls():
    return [s for s in json.loads((OUT / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]


_BIND = {}


def bind(gid, params, rebuild=False):
    key = base.binding_key(gid, params)
    if key not in _BIND:
        neutral = base.load_bodies()["neutral"]
        force = rebuild and (gid.startswith(("hair:", "beard:", "face_paint")) or REGISTRY[gid].SLOT == "head")
        _BIND[key] = build(gid, params, neutral, force=force)
        m = _BIND[key]["meta"]
        print(f"  binding {key}: {m['vertices']} v / {m['triangles']} t", flush=True)
    return _BIND[key]


def head_extras(gid, params, colour="brown", dye=None):
    if gid.startswith(("hair:", "beard:")):
        ex = {"garment": gid, "slot": REGISTRY[gid].SLOT, "hex": head_plan.hair_hex(colour),
              "fabric": "hair", "pattern": "plain", "colour": colour, **params}
        if params.get("ribbon"):
            ex["trim_hex"] = head_plan.RIBBONS[0]
        return ex
    if gid == "face_paint":
        return {"garment": gid, "slot": "face", "part": "face_paint", "hex": REGISTRY[gid].HEX,
                "fabric": "paint", "pattern": "plain", **params}
    dye = dye or "bleached linen"
    return {"garment": gid, "slot": "head", "dye": dye, "hex": ov.DYES[dye]["hex"],
            "fabric": "linen" if "linen" in dye else "wool", "pattern": "plain", **params}


def neutral_torso():
    v = {"layers": []}
    return [("cote", {"len": "knee", "sleeve": "tight"},
             {"garment": "cote", "slot": "body", "dye": "undyed grey", "hex": "#8a8378",
              "fabric": "wool", "pattern": "plain"})]


def assemble(cid, items, name, rebuild=False):
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    its = [{"binding": bind(g, p, rebuild), "extras": e} for g, p, e in items]
    out = LOOK / f"{name}.glb"
    counts = dress.assemble(cid, bodies[cid], neutral, its, out)
    return out, counts


def posed(path, out, pose="arms_down", recolour=None, crop=None):
    """Skinned to the pose (from the file), optionally with every hair/beard
    part's hex replaced, and (crop, m) only the faces within `crop` of the
    top kept -- so rows of heads stacked on one sheet never overlap."""
    js, parts, skin = glb.load_parts(path)
    W = None
    if pose is not None and skin is not None:
        W = glb.pose_worlds(skin, {k: np.array(v) for k, v in POSES[pose].items()})
    sp = []
    for p in parts:
        V, N = glb.skin_part(p, skin, W) if W is not None else (p["positions"], p["normals"])
        q = dict(p, positions=V, normals=N)
        q.pop("attribute_names", None)
        if recolour and q["extras"].get("fabric") == "hair":
            q["extras"] = dict(q["extras"], hex=recolour)
        sp.append(q)
    y0 = min(p["positions"][:, 1].min() for p in sp)
    for p in sp:
        p["positions"] = p["positions"] - [0, y0, 0]
    if crop is not None:
        top = max(p["positions"][:, 1].max() for p in sp)
        for p in sp:
            F = p["indices"]
            if len(F):
                # (every corner inside the crop: a long cloth triangle half in
                # it hung down into the row below)
                p["indices"] = F[(p["positions"][F][:, :, 1].min(1) > top - crop)]
        sp = [p for p in sp if len(p["indices"])]
    glb.write_glb(out, sp, None, js.get("extras"), skinned=False)
    # blender_render reads the MATERIAL extras: write_glb mirrors them
    return out


def head_points(path, below):
    _, parts, _ = glb.load_parts(path)
    P = np.concatenate([q["positions"] for q in parts if len(q["indices"])])
    return P[P[:, 1] > P[:, 1].max() - below - 0.05]


# blender_render's key light (sun, Euler 50/0/30 deg) travels along this
# horizontal direction (glTF x, z) as it falls: shadows go that way
SHADOW_XZ = np.array([-0.385, -0.667])
ROW_STEP = 0.9


def render_grid(rows, tag, views, below=0.42, gap=0.10, row_gap=0.12, cell_px=300, max_w=4600,
                outdir=None, render=None):
    """rows: list of lists of posed GLB paths. Each row is laid out across the
    view, rows stacked downward; crowns of a row aligned. outdir / render: the
    folder and the Blender job runner (default: the bake's preview folder and
    preview.blender; the wardrobe passes its own, which paints trim and
    lining)."""
    outdir = PREVIEW if outdir is None else outdir
    render = preview.blender if render is None else render
    outs = []
    for v in views:
        d = np.array(VIEWS[v], float)
        hdir = np.array([d[0], d[2]])
        if np.linalg.norm(hdir) < 0.3:
            hdir = np.array([0.0, 1.0])
        hdir /= np.linalg.norm(hdir)
        perp = np.array([hdir[1], -hdir[0]])
        items = []
        ncol = max(len(r) for r in rows)
        widest = 0.0
        y_top = 0.0
        # Each row stands a step further along the view direction (the image
        # is orthographic, so it does not change), on the side AWAY from
        # where the key light's shadows fall: stacked in one plane, the row
        # above cast its shadow on the crowns below -- the "grey patch on
        # the veil's crown" (Svanhild, 2026-11-11) was the shadow of
        # Bethoc's shoulders, not the veil.
        dn = d / np.linalg.norm(d)
        sgn = 1.0 if hdir @ SHADOW_XZ < 0 else -1.0
        step = sgn * ROW_STEP * dn
        for k, row in enumerate(rows):
            pts = [head_points(p, below) for p in row]
            widths = [np.ptp(P[:, [0, 2]] @ perp) for P in pts]
            cw = max(max(widths), 0.26)
            total = cw * ncol + gap * (ncol - 1)
            widest = max(widest, total)
            c = -total / 2
            for p, P in zip(row, pts):
                mid = 0.5 * ((P[:, [0, 2]] @ perp).max() + (P[:, [0, 2]] @ perp).min())
                t = c + cw / 2 - mid
                items.append({"glb": str(p), "x": float(t * perp[0] + k * step[0]),
                              "z": float(t * perp[1] + k * step[2]),
                              "y": y_top - float(P[:, 1].max()) + k * float(step[1])})
                c += cw + gap
            y_top -= below + row_gap
        H = -y_top
        # (never a portrait image: blender_render's ortho_scale assumes the
        # width is the long side, and a sheet of few columns came out zoomed
        # in and cut off)
        aspect = max(widest / H, 1.0)
        hpx = int(min(cell_px * len(rows) * (below + row_gap) / below, max_w / aspect))
        wpx = int(min(max_w, hpx * aspect))
        outs += render({"items": items, "res": [wpx, hpx], "views": [
            {"out": str(outdir / f"{tag}_{v}.png"), "dir": VIEWS[v],
             "frame_above": y_top + row_gap * 0.5 + min(0.0, (len(rows) - 1) * float(step[1]))}]},
            f"{tag}_{v}")
    return outs


# ---------------------------------------------------------------------------
SHORT_HAIR = 9          # the first nine HAIR entries frame on the head; the rest are long


def run_catalogue(only=None, rebuild=False):
    sheets = {"short": ({c: [] for c in COLOURS}, 0.36), "long": ({c: [] for c in COLOURS}, 0.80)}
    for k, (label, gid, params) in enumerate(HAIR):
        if only and label.replace(" ", "_") not in only:
            continue
        sheet = "short" if k < SHORT_HAIR else "long"
        rows, below = sheets[sheet]
        tag = "hair_" + label.replace(" ", "_")
        path, counts = assemble("neutral", neutral_torso() + [(gid, params, head_extras(gid, params))],
                                tag, rebuild)
        tri = counts.get(f"garment:{gid}", {}).get("triangles")
        print(f"{label:16s} {tri} t", flush=True)
        for c in COLOURS:
            rows[c].append(posed(path, LOOK / f"posed_{tag}_{c}.glb", recolour=head_plan.hair_hex(c),
                                 crop=below + 0.05))
    for sheet, (rows, below) in sheets.items():
        if rows[COLOURS[0]]:
            render_grid([rows[c] for c in COLOURS], f"look_hair_{sheet}",
                        ["front", "threequarter", "profile", "back"], below=below,
                        cell_px=330 if sheet == "short" else 420)


def run_beards(only=None, rebuild=False):
    rows = {c: [] for c in COLOURS}
    for label, gid, params in BEARDS:
        if only and label.replace(" ", "_") not in only:
            continue
        tag = "beard_" + label.replace(" ", "_")
        items = neutral_torso() + [("hair:cropped", {}, head_extras("hair:cropped", {})),
                                   (gid, params, head_extras(gid, params))]
        path, counts = assemble("neutral", items, tag, rebuild)
        print(f"{label:16s} {counts.get(f'garment:{gid}', {}).get('triangles')} t", flush=True)
        for c in COLOURS:
            rows[c].append(posed(path, LOOK / f"posed_{tag}_{c}.glb", recolour=head_plan.hair_hex(c),
                                 crop=0.47))
    render_grid([rows[c] for c in COLOURS], "look_beards", ["front", "threequarter", "profile"],
                below=0.42, cell_px=330)


def run_bare():
    rows = [[posed(OUT / f"body_{s['cid']}.glb", LOOK / f"posed_bare_{s['cid']}.glb") for s in souls()]]
    render_grid(rows, "look_bare", ["front", "threequarter", "profile"], below=0.32, cell_px=420)


def run_souls():
    paths = [posed(OUT / f"dressed_{s['cid']}.glb", LOOK / f"posed_dressed_{s['cid']}.glb") for s in souls()]
    close = [posed(p, LOOK / f"close_{p.name}", pose=None, crop=0.50) for p in paths]
    render_grid([close[:4], close[4:]], "look_souls", ["front", "threequarter"], below=0.45,
                cell_px=560, row_gap=0.1)
    run_small(paths)


def run_small(paths=None):
    """The eight heads ~60 px tall (the player's usual view), on one strip; and
    the same strip at full figure (~80 px tall figures, the brief's hall view)."""
    if paths is None:
        paths = [LOOK / f"posed_dressed_{s['cid']}.glb" for s in souls()]
    # head and shoulders framed at ~60 px for the head region
    for v in ("front", "threequarter"):
        render_grid([paths], "look_souls_small", [v], below=0.30, cell_px=75, gap=0.16)
    # whole figures at about 80 px tall, the hall view
    items = preview.lineup(paths, 0.25, "x")
    preview.blender({"items": items, "res": [640, 110], "views": [
        {"out": str(PREVIEW / "look_souls_hall_front.png"), "dir": [0, 0.15, 1]}]}, "look_souls_hall")


# the bodies a hanging style must suit: the neutral, the child, the thinnest
# and the heaviest soul (Lleucu 8, Vali, Svanhild BMI 33)
CHECK_BODIES = ["neutral", "5ab027e4-b878-4a8d-a848-b4589f6df64c", "0258c2c6-0dd7-4962-9c0f-303286ccf585",
                "5311d672-37d7-4bb0-a703-c2061b09a2ff"]
LONG = ["long_loose", "long_wavy", "long_curly", "waist"]


def run_bodies(only=None, rebuild=False, colour="chestnut"):
    """look_hair_bodies_<view>.png: each long style (columns) on the four
    check bodies (rows), over the cote, arms down."""
    labels = only or LONG
    rows = []
    for cid in CHECK_BODIES:
        row = []
        for label, gid, params in HAIR:
            if label.replace(" ", "_") not in labels:
                continue
            tag = f"bodies_{label.replace(' ', '_')}_{cid[:8]}"
            path, counts = assemble(cid, neutral_torso() + [(gid, params, head_extras(gid, params, colour))],
                                    tag, rebuild)
            print(f"{label:16s} {cid[:12]:12s} {counts.get(f'garment:{gid}', {}).get('triangles')} t", flush=True)
            row.append(posed(path, LOOK / f"posed_{tag}.glb", crop=0.95))
        rows.append(row)
    render_grid(rows, "look_hair_bodies", ["front", "threequarter", "profile", "back"], below=0.90,
                cell_px=420)


def run_collars(only=None, colour="flaxen"):
    """look_hair_collars_<view>.png: long hair worn over the wardrobe's
    collars -- the fur collar, the fur mantle, plate's gorget -- on the
    neutral and the heaviest soul, cut by head_plan as the wardrobe wears it
    (params `on`)."""
    sys.path.insert(0, str(HERE / "ship"))
    import dress_wardrobe as dw
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    labels = only or ["long_loose", "long_wavy"]
    cote = dw.item("cotehardie", "azure", "wool", len="knee", slot="body")
    sets = {"fur_collar": [cote, dw.item("fur_collar", "sable", "fur")],
            "fur_mantle": [cote, dw.item("fur_mantle", "crimson", "fine wool", params={"len": "calf"},
                                         trim="ermine", lining="ermine")],
            "plate": [dw.item("hauberk", "undyed grey", "mail", sleeve="tight"),
                      dw.item("plate", "bright steel", "plate")]}
    rows = []
    for cid in ("neutral", "5311d672-37d7-4bb0-a703-c2061b09a2ff"):
        row = []
        for sname, spec in sets.items():
            for label, gid, params in HAIR:
                if label.replace(" ", "_") not in labels:
                    continue
                p = dict(params)
                on = head_plan.hair_on(gid, [g for g, _, _ in spec])
                if on:
                    p["on"] = on
                items = dw.make_items(spec, neutral) + [
                    {"binding": dw.binding(gid, p, neutral), "extras": head_extras(gid, p, colour)}]
                tag = f"collar_{sname}_{label.replace(' ', '_')}_{cid[:8]}"
                out = LOOK / f"{tag}.glb"
                counts = dw.assemble(cid, bodies[cid], neutral, items, out)
                print(f"{tag} {counts.get(f'garment:{gid}', {}).get('triangles')} t", flush=True)
                row.append(posed(out, LOOK / f"posed_{tag}.glb", crop=0.75))
        rows.append(row)
    render_grid(rows, "look_hair_collars", ["front", "threequarter", "profile", "back"], below=0.70,
                cell_px=420, render=dw.blender)


COIF_HAIR = [("cropped", "hair:cropped", {}), ("collar bob", "hair:rolled_bob", {}),
             ("shoulder", "hair:rolled_bob", {"len": "shoulder"}), ("long loose", "hair:long_loose", {})]


def run_coif(rebuild=False, colour="chestnut"):
    """look_hair_coif_<view>.png: what shows of each style under a coif (the
    brow fringe, the nape), on the neutral and Sir Baldwin's head."""
    rows = []
    for cid in ("neutral", "ch_719b2718915a"):
        row = []
        for label, gid, params in COIF_HAIR:
            p = dict(params, under="coif")
            items = neutral_torso() + [("coif", {}, head_extras("coif", {})),
                                       (gid, p, head_extras(gid, p, colour))]
            tag = f"coif_{label.replace(' ', '_')}_{cid[:8]}"
            path, counts = assemble(cid, items, tag, rebuild)
            print(f"{tag} {counts.get(f'garment:{gid}', {}).get('triangles')} t", flush=True)
            row.append(posed(path, LOOK / f"posed_{tag}.glb", crop=0.50))
        rows.append(row)
    render_grid(rows, "look_hair_coif", ["front", "threequarter", "profile", "back"], below=0.45,
                cell_px=400)


def run_paint(rebuild=False):
    """The painted marks beside the bare face, on four heads."""
    pick = ["Lleucu", "Sir Baldwin", "King Harald", "Vali"]
    ss = [next(s for s in souls() if s["name"].startswith(p)) for p in pick]
    designs = list(REGISTRY["face_paint"].DESIGNS)
    rows = []
    for s in ss:
        row = [posed(OUT / f"body_{s['cid']}.glb", LOOK / f"posed_bare_{s['cid']}.glb", crop=0.3)]
        for d in designs:
            path, counts = assemble(s["cid"], [("face_paint", {"design": d},
                                                head_extras("face_paint", {"design": d}))],
                                    f"paint_{d}_{s['cid']}", rebuild)
            print(f"paint {d:10s} {s['name'][:20]:20s} {counts['garment:face_paint']['triangles']} t", flush=True)
            row.append(posed(path, LOOK / f"posed_paint_{d}_{s['cid']}.glb", crop=0.3))
        rows.append(row)
    render_grid(rows, "look_paint", ["front", "threequarter"], below=0.26, cell_px=330, row_gap=0.06)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1].split(",")
        args = [a for a in args if a != sys.argv[sys.argv.index("--only") + 1]]
    rebuild = "--rebuild" in sys.argv
    kinds = args or ["catalogue", "beards", "souls", "paint"]
    if "bare" in kinds:
        run_bare()
    if "catalogue" in kinds:
        run_catalogue(only, rebuild)
    if "beards" in kinds:
        run_beards(only, rebuild)
    if "souls" in kinds:
        run_souls()
    if "small" in kinds:
        run_small()
    if "paint" in kinds:
        run_paint(rebuild)
    if "bodies" in kinds:
        run_bodies(only, rebuild)
    if "collars" in kinds:
        run_collars(only)
    if "coif" in kinds:
        run_coif(rebuild)
