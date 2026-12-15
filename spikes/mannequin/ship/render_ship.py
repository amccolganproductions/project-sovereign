"""Look at the ship-mesh bake (out/ship_bake/), through the spike's Blender
renderer (preview.render_set / head_proofs.render_heads -> blender_render.py,
dyes from the GLB extras, AO multiplied in).

    python ship/render_ship.py [dressed] [heads] [neutral] [poke]    (default: all)

Writes out/ship_bake/preview/:
  dressed_<pose>_<view>.png     every dressed soul, arms down: front, three-quarter
  dressed_heads_<view>.png      their heads, close
  cover_<look>_<view>.png       each head covering on all eight souls (over their
                                own torso garments), close: front, three-quarter, side
  neutral_<sheet>_<view>.png    the neutral body in every garment set
  poke.json                     per GLB and garment: body vertices still showing
                                through the cloth (the faces the hide mask kept
                                whose vertices lie outside a garment's surface,
                                away from its openings)
Head-covering proof GLBs go to out/ship_bake/cover_proofs/ (not the bake's
top level, which render_all.mjs copies wholesale).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
BAKE = SPIKE / "out" / "ship_bake"
os.environ["MANNEQUIN_OUT"] = str(BAKE)
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))

import numpy as np  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402

import common  # noqa: E402
import glb  # noqa: E402
import preview  # noqa: E402
import dress  # noqa: E402
import dress_clothes  # noqa: E402
import head_proofs  # noqa: E402
from garments import REGISTRY, base, fit as gfit  # noqa: E402

assert common.OUT == BAKE
PREVIEW = common.PREVIEW
COVER_OUT = BAKE / "cover_proofs"
COVER_OUT.mkdir(exist_ok=True)
POSES = json.loads((BAKE / "poses.json").read_text())
preview.VIEWS["threequarter"] = [0.72, 0.22, 0.66]
preview.VIEWS["threequarter_r"] = [-0.72, 0.22, 0.66]

COVER_LOOKS = {
    "coif": [("coif", {})],
    "veil": [("veil", {})],
    "veil_wimple": [("veil_wimple", {})],
    "barbette_fillet": [("barbette_fillet", {})],
    "chaperon_up": [("chaperon", {"wear": "up"})],
    "chaperon_down": [("chaperon", {"wear": "down"})],
    "cowl_up": [("cowl", {"wear": "up"})],
    "cowl_down": [("cowl", {"wear": "down"})],
}


def souls():
    return [s for s in json.loads((BAKE / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]


def posed(path, pose="arms_down"):
    op = PREVIEW / f"posed_{pose}_{path.stem}.glb"
    preview.posed_static(path, POSES[pose], op)
    return op


# ---------------------------------------------------------------------------
# poke-through: kept body faces outside an opaque garment, away from openings
# ---------------------------------------------------------------------------
def poke(path):
    _, parts, _ = glb.load_parts(path)
    body = parts[0]
    Vb, Fb = body["positions"], body["indices"]
    kept = np.zeros(len(Vb), bool)
    kept[Fb.ravel()] = True
    out = {}
    for p in parts[1:]:
        P, F = p["positions"], p["indices"]
        if len(F) == 0:
            continue
        used = np.unique(Fb)
        f, bc, q, d = base.closest_points(Vb[used], P, F)
        # distance to the nearest open edge (base.boundary_loops would never
        # close a loop on a garment whose covered faces were dropped)
        e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1)
        ue, cnt = np.unique(e, axis=0, return_counts=True)
        bv = np.unique(ue[cnt == 1])
        bd = cKDTree(P[bv]).query(P)[0] if len(bv) else np.full(len(P), np.inf)
        bq = (bc * bd[F[f]]).sum(1)
        Ng = base.vertex_normals(P, F)
        ng = (bc[:, :, None] * Ng[F[f]]).sum(1)
        sd = ((Vb[used] - q) * ng).sum(1)
        # skin outside the cloth, near it, and well inside the piece (3 cm
        # from any open edge: a rolled edge's lip is ~2 cm, and the skin just
        # past an opening is not poke-through)
        bad = (sd > 0.001) & (d < 0.02) & (bq > 0.03)
        if bad.any():
            out[p["name"]] = {"vertices": int(bad.sum()), "worst_mm": round(float(sd[bad].max()) * 1000, 1),
                              "where_y": [round(float(x), 3) for x in np.percentile(Vb[used][bad, 1], [0, 50, 100])]}
    return out


# ---------------------------------------------------------------------------
def run_dressed():
    paths = [BAKE / f"dressed_{s['cid']}.glb" for s in souls()]
    pp = [posed(p) for p in paths]
    for half, sel in (("a", pp[:4]), ("b", pp[4:])):
        preview.render_set(sel, f"dressed_{half}_arms_down", ["front", "threequarter", "back"], res=(2400, 1300), gap=0.3)
    head_proofs.render_heads(pp, "dressed_heads", ["front", "threequarter", "side"], below=0.55, res_h=720)


def run_heads(looks=None):
    bind, neutral = head_proofs.binder(False)
    bodies = base.load_bodies()
    report = {}
    for look, spec in COVER_LOOKS.items():
        if looks and look not in looks:
            continue
        paths = []
        for s in souls():
            cid = s["cid"]
            items, _ = head_proofs.torso_items(s, bind)
            for gid, params in spec:
                items.append({"binding": bind(gid, params), "extras": head_proofs.item_extras(s, gid, params)})
            out = COVER_OUT / f"cover_{look}_{cid}.glb"
            dress.assemble(cid, bodies[cid], neutral, items, out)
            paths.append(out)
            pk = poke(out)
            key = f"{look}/{s['name']}"
            report[key] = {k: v for k, v in pk.items() if REGISTRY[k[8:]].SLOT == "head"}
            print(f"{look:16s} {s['name'][:24]:24s} {report[key]}", flush=True)
        pp = [posed(p) for p in paths]
        below = 0.5 if look in ("coif", "barbette_fillet") else 0.62
        head_proofs.render_heads(pp, f"cover_{look}", ["front", "threequarter", "side"], below=below, res_h=700)
    rp = PREVIEW / "poke_heads.json"
    old = json.loads(rp.read_text()) if rp.exists() else {}
    old.update(report)
    rp.write_text(json.dumps(old, indent=1, ensure_ascii=False))


NEUTRAL_SHEETS = {
    "a": ["kirtle", "cote_knee", "cote_ankle_wide", "mantle", "hose", "boots", "boots_knee",
          "cotehardie", "cotehardie_hip"],
    "b": ["cotehardie_lady", "hauberk", "hauberk_short", "jupon", "habit", "waist_belt", "kirtle_belt",
          "surcoat_sideless", "houppelande", "houppelande_knee"],
}


def neutral_sets():
    it = dress_clothes.item
    v = {"layers": []}
    sets = {
        "kirtle": [it(v, "shoes"), it(v, "kirtle")],
        "cote_knee": [it(v, "hose"), it(v, "shoes"), it(v, "cote", len="knee", sleeve="tight")],
        "cote_ankle_wide": [it(v, "hose"), it(v, "shoes"), it(v, "cote", len="ankle", sleeve="wide")],
        "mantle": [it(v, "hose"), it(v, "shoes"), it(v, "cote", len="knee", sleeve="tight"),
                   it(v, "mantle", len="calf", dye="deep green")],
    }
    for k, f in dress_clothes.SETS.items():
        sets[k] = f(v, "F" if k in ("cotehardie_lady", "kirtle_belt", "surcoat_sideless", "houppelande") else "M")
    return sets


def run_neutral():
    bind, neutral = head_proofs.binder(False)
    sets = neutral_sets()
    report = {}
    for sheet, names in NEUTRAL_SHEETS.items():
        paths = []
        for n in names:
            items = [{"binding": bind(g, p), "extras": e} for g, p, e in sets[n]]
            out = COVER_OUT / f"neutral_{n}.glb"
            counts = dress.assemble("neutral", neutral, neutral, items, out)
            paths.append(posed(out))
            report[n] = {"counts": counts, "poke": poke(out)}
            print(f"neutral {n:18s} " + "  ".join(f"{k} {v['triangles']}t" for k, v in counts.items())
                  + f"  poke {report[n]['poke']}", flush=True)
        preview.render_set(paths, f"neutral_{sheet}_arms_down", ["front", "threequarter", "back"],
                           res=(3000, 1100), gap=0.22)
    (PREVIEW / "poke_neutral.json").write_text(json.dumps(report, indent=1))


def run_poke():
    rep = {}
    for p in sorted(BAKE.glob("*.glb")):
        if p.stem.startswith("body_"):
            continue
        rep[p.stem] = poke(p)
        print(p.stem, rep[p.stem], flush=True)
    (PREVIEW / "poke.json").write_text(json.dumps(rep, indent=1))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    kinds = [a for a in args if a in ("dressed", "heads", "neutral", "poke")] or ["dressed", "heads", "neutral", "poke"]
    looks = [a for a in args if a in COVER_LOOKS]
    if "poke" in kinds:
        run_poke()
    if "dressed" in kinds:
        run_dressed()
    if "heads" in kinds:
        run_heads(looks)
    if "neutral" in kinds:
        run_neutral()
