"""The look sheet of the head's FORM (heads-shape): BEFORE (mapping.FACE_V2 off = the old tables) vs AFTER.

    cd spikes/mannequin
    C:/Users/afoot/Documents/sovereign-envs/anny/Scripts/python.exe head_shape_sheet.py [--no-render] [--resolve]

Bare ship heads (no clothes, no hair), front / three-quarter / profile, at a fixed pitch so each head
gets its caption. Souls: the 8 of picked_souls.json + Morag. Variety grid: one adult man and one adult
woman with the face fields swapped (each nose, jaw, mouth, eye_shape, face_shape; two seeds of identical
values; the Homely/Hideous dealt flaws). Writes PNGs, measurements.json and index.html into
game/test/out/heads-shape-ab/. Reuses: bodies/fit2 (the solve), ship/apply (the ship head),
preview.blender (the renderer). Prints per soul brow width / jaw width / depth / height and the ratios.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
OUTD = REPO / "game" / "test" / "out" / "heads-shape-ab"
os.environ["MANNEQUIN_OUT"] = str(HERE / "out" / "ship_bake")       # garments/preview read the ship bake
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
for p in (HERE / "ship", HERE / "shape2", HERE):
    sys.path.insert(0, str(p))

import numpy as np  # noqa: E402
import torch  # noqa: E402

import common  # noqa: E402
import glb  # noqa: E402
import mapping  # noqa: E402
import preview  # noqa: E402
import bodies  # noqa: E402
import fit2  # noqa: E402
import apply as ship  # noqa: E402

VIEWS = {"front": [0, 0, 1], "threequarter": [0.72, 0.22, 0.66], "side": [1, 0, 0]}
PITCH, BELOW, PPM = 0.30, 0.30, 2300          # head spacing (m), framed depth below the crown, px per metre
NOSES, JAWS = list(mapping.NOSE_L), list(mapping.JAW_L)
MOUTHS, EYES = list(mapping.MOUTH_L), list(mapping.EYE_L)
FACES = list(mapping.FACE_L)
BASE_FACE = dict(face_shape="oval", eye_shape="almond", nose="straight", mouth="well-shaped", jaw="round")


# ---------------------------------------------------------------- records
def souls():
    recs = json.loads((HERE / "picked_souls.json").read_text(encoding="utf-8"))
    for p in json.loads((HERE / "shape2" / "people_raw.json").read_text(encoding="utf-8")):
        if p["name"].startswith("Morag"):
            recs.append(fit2.person_record(p))
    return recs


def grid_base(sex):
    name, h, kg = ("Thorstein Shepherd", 175, 70) if sex == "M" else ("Eadgyth Turner", 163, 56)
    people = json.loads((HERE / "shape2" / "people_raw.json").read_text(encoding="utf-8"))
    p = next(x for x in people if x["name"] == name)
    r = fit2.person_record(p)
    r["physical_traits"], r["age"] = [], 32
    r["physique"] = {**r["physique"], **BASE_FACE, "height_cm": h, "weight_kg": kg}
    for k in ("twin_anchor", "facial_hair"):
        r["physique"].pop(k, None)
    r["category"] = "grid"
    return r


def variant(base, tag, caption, flaws=None, **face):
    r = json.loads(json.dumps(base))
    r["cid"], r["name"] = f"gv_{base['gender'][0]}_{tag}", caption
    r["physique"].update(face)
    if flaws:
        r["face_flaws"], r["physical_traits"] = list(flaws), ["Homely"]
    return r


def grid(sex):
    b = grid_base(sex)
    groups = {"nose": [variant(b, f"n_{v}", v, nose=v) for v in NOSES],
              "jaw": [variant(b, f"j_{v}", v, jaw=v) for v in JAWS],
              "mouth": [variant(b, f"m_{v}", v, mouth=v) for v in MOUTHS],
              "eye_shape": [variant(b, f"e_{v}", v, eye_shape=v) for v in EYES],
              "face_shape": [variant(b, f"f_{v}", v, face_shape=v) for v in FACES],
              "seeds (identical values)": [variant(b, "seedA", "seed A"), variant(b, "seedB", "seed B"),
                                           variant(b, "seedC", "seed C")]}
    for v in ("aquiline", "hooked", "broad"):                     # the range within one type
        rows = []
        for s in (0.6, 0.9, 1.2):
            r = variant(b, f"s_{v}_{s}", f"{v} x{s}", nose=v)
            r["face_strength"] = s
            rows.append(r)
        groups[f"strength_{v.replace(' ', '')} nose (faint / middle / bold)"] = rows
    if sex == "M":
        groups["dealt flaws (Homely/Hideous)"] = [variant(b, f"x{i}", f, flaws=[f])
                                                  for i, f in enumerate(mapping.FLAW_L)]
    return b, groups


# ---------------------------------------------------------------- solve + ship heads
def solve(recs, v2, resolve=False):
    """{cid: ship vertices (4346,3)} for the records, with the new face work on (v2) or off (BEFORE)."""
    key = hashlib.sha1(json.dumps([v2, recs, (HERE / "mapping.py").read_bytes().hex()], sort_keys=True,
                                  default=str).encode()).hexdigest()[:16]
    cache = HERE / "out" / "heads_shape" / f"{key}.npz"
    if cache.exists() and not resolve:
        z = np.load(cache)
        return dict(zip([str(c) for c in z["cids"]], z["V"]))
    mapping.FACE_V2 = v2
    ref = common.build_model(common.REF_TOPOLOGY)
    out = {}
    for i in range(0, len(recs), 24):
        chunk = recs[i:i + 24]
        fit = fit2.Fit2(ref, chunk, verbose=False)
        with torch.no_grad():
            RV = fit.rest_model(ref)["rest_vertices"].cpu().numpy().astype(np.float64)
        for r, v in zip(chunk, RV):
            out[r["cid"]] = ship.ship_body(common.to_gltf(v))[0]
        print(f"  solved {min(i + 24, len(recs))}/{len(recs)} (face v2 {v2})", flush=True)
    cache.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(cache, cids=np.array(list(out)), V=np.stack(list(out.values())))
    return out


# ---------------------------------------------------------------- measurements
_Z = np.load(HERE / "out" / "ship_bake" / "bodies_cache.npz", allow_pickle=True)
LM = json.loads(str(_Z["head_landmarks"]))
HEAD = ship.REGION == ship.REGION_NAMES.index("head")
HF = ship.FACES[HEAD[ship.FACES].all(1)]


def measure(V):
    P = V[HEAD]
    y = lambda k: V[LM[k], 1]                                                  # noqa: E731
    height, depth = y("crown") - y("chin"), V[LM["brow"], 2] - V[LM["back"], 2]
    band = lambda y0: P[np.abs(P[:, 1] - y0) < 0.012][:, 0]                    # noqa: E731
    bw = np.ptp(band(y("brow") - 0.01))                                        # 1 cm below the glabella (neutral 0.76 = the plan's 0.755)
    jw = np.ptp(band(y("chin") + 0.30 * height))
    return {"brow_w_cm": round(bw * 100, 2), "jaw_w_cm": round(jw * 100, 2), "depth_cm": round(depth * 100, 2),
            "height_cm": round(height * 100, 2), "brow/depth": round(bw / depth, 3),
            "brow/height": round(bw / height, 3)}


def flips(V):
    """Head faces whose own normal disagrees with the vertex-averaged normal of their corners (the idea of
    ship/build_ship.py verify(); that one needs the full skin's normals, which this sheet does not keep).
    The neutral's count is the baseline: a count above it is a fold."""
    n = np.cross(V[HF[:, 1]] - V[HF[:, 0]], V[HF[:, 2]] - V[HF[:, 0]])
    vn = np.zeros_like(V)
    for k in range(3):
        np.add.at(vn, HF[:, k], n)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    nf = vn[HF].mean(1)
    fn = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    return int((np.einsum("ij,ij->i", fn, nf) < 0).sum())


# ---------------------------------------------------------------- render
def head_glb(V, path):
    idx = np.nonzero(HEAD)[0]
    remap = -np.ones(len(V), int)
    remap[idx] = np.arange(len(idx))
    P = V[idx]
    n = np.zeros_like(P)
    f = remap[HF]
    fn = np.cross(P[f[:, 1]] - P[f[:, 0]], P[f[:, 2]] - P[f[:, 0]])
    for k in range(3):
        np.add.at(n, f[:, k], fn)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    part = {"name": "head", "positions": P, "normals": n, "colors": np.c_[np.ones((len(P), 3)), np.ones(len(P))],
            "indices": f, "extras": {"part": "head"}, "base_color": (0.78, 0.72, 0.66, 1.0)}
    glb.write_glb(path, [part], [], skinned=False)


def render(tag, items):
    """items = [(V, caption lines)]. One PNG per view: the heads at a fixed pitch, crowns on y = 0."""
    from PIL import Image, ImageDraw
    (OUTD / "glb").mkdir(parents=True, exist_ok=True)
    paths = []
    for i, (V, _) in enumerate(items):
        p = OUTD / "glb" / f"{tag}_{i}.glb"
        head_glb(V, p)
        paths.append(p)
    n, outs = len(items), []
    ortho = n * PITCH + 0.04
    res = [int(ortho * PPM), int(ortho * PPM * (BELOW + 0.04) / ortho)]
    for vn, d in VIEWS.items():
        d3 = np.array(d, float)
        h = np.array([d3[0], d3[2]])
        h = h / np.linalg.norm(h)
        perp = np.array([h[1], -h[0]])                                       # screen-right in (x, z)
        jobs = []
        for k, (V, _) in enumerate(items):
            t = (k - (n - 1) / 2) * PITCH
            P = V[HEAD]
            mid = 0.5 * ((P[:, [0, 2]] @ perp).max() + (P[:, [0, 2]] @ perp).min())
            jobs.append({"glb": str(paths[k]), "x": float((t - mid) * perp[0]), "z": float((t - mid) * perp[1]),
                         "y": -float(P[:, 1].max())})
        png = preview.blender({"items": jobs, "res": res, "views": [
            {"out": str(preview.PREVIEW / f"hs_{tag}_{vn}.png"), "dir": d, "target": [0.0, -0.5 * BELOW, 0.0],
             "ortho_scale": float(max(ortho, ortho * res[1] / res[0]))}]}, f"hs_{tag}_{vn}")[0]
        im = Image.open(png).convert("RGB")
        cap = Image.new("RGB", (im.width, 74 + 0), (235, 235, 235))
        dr = ImageDraw.Draw(cap)
        for k, (_, lines) in enumerate(items):
            cx = (k + 0.5) / n * im.width
            for j, ln in enumerate(lines[:4]):
                dr.text((cx - 3.2 * len(ln[:26]), 2 + 12 * j), ln[:26], fill=(20, 20, 20))
        sheet = Image.new("RGB", (im.width, im.height + cap.height))
        sheet.paste(im, (0, 0))
        sheet.paste(cap, (0, im.height))
        out = OUTD / f"{tag}_{vn}.png"
        sheet.save(out)
        outs.append(out.name)
    return outs


# ---------------------------------------------------------------- main
def vals(r):
    p = r["physique"]
    g = lambda k: p.get(k, "(old sheet: derived in game)")                     # noqa: E731
    return [r["name"][:26], f"{p['face_shape']} / {p['eye_shape']}", f"nose {g('nose')}", f"{g('mouth')} / {g('jaw')}"]


def main():
    render_on = "--no-render" not in sys.argv
    resolve = "--resolve" in sys.argv
    OUTD.mkdir(parents=True, exist_ok=True)
    S = souls()
    gm, gmg = grid("M")
    gf, gfg = grid("F")
    grids = {("man", k): v for k, v in gmg.items()} | {("woman", k): v for k, v in gfg.items()}
    allg = [r for v in grids.values() for r in v]
    recs = S + allg + [bodies.NEUTRAL]
    after = solve(recs, True, resolve)
    old = S + [r for k, v in grids.items() if k[1] == "face_shape" for r in v] + [bodies.NEUTRAL]
    before = solve(old, False, resolve)
    # the neutral must not move: bindings are authored on it (bake_worker.py's guard is 0.1 mm)
    dn = float(np.abs(after["neutral"] - before["neutral"]).max()) * 1000
    print(f"neutral moved {dn:.4f} mm between BEFORE and AFTER (guard: 0.1)")
    rows = []
    print(f"{'soul':28s} {'':6s} " + " ".join(f"{k:>11s}" for k in ("brow_w_cm", "jaw_w_cm", "depth_cm", "height_cm", "brow/depth", "brow/height")) + "  flips")
    for tag, V in (("neutral", after["neutral"]),):
        m = measure(V)
        print(f"{'neutral':28s} {'':6s} " + " ".join(f"{m[k]:11.3f}" for k in m) + f"  {flips(V)}")
    for r in S:
        for lab, src in (("before", before), ("after", after)):
            m = measure(src[r["cid"]])
            m.update(soul=r["name"], variant=lab, flips=flips(src[r["cid"]]))
            rows.append(m)
            print(f"{r['name'][:28]:28s} {lab:6s} " + " ".join(f"{m[k]:11.3f}" for k in ("brow_w_cm", "jaw_w_cm", "depth_cm", "height_cm", "brow/depth", "brow/height")) + f"  {m['flips']}")
    (OUTD / "measurements.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if not render_on:
        return
    secs = []
    for i, r in enumerate(S):                                     # souls: BEFORE | AFTER pairs
        tag = f"soul{i}"
        files = render(tag, [(before[r["cid"]], ["BEFORE"] + vals(r)[:3]), (after[r["cid"]], ["AFTER"] + vals(r)[:3])])
        secs.append((r["name"], " | ".join(vals(r)) + f" | traits {r.get('physical_traits')}", files))
    for (sex, field), rs in grids.items():
        tag = f"grid_{sex}_{field.split(' ')[0]}"
        its = [(after[r["cid"]], [f"{sex} {field.split(' ')[0]}", r["name"]]) for r in rs]
        secs.append((f"{sex}: {field} (AFTER)", "face fields swapped on one adult; all else equal", render(tag, its)))
        if field == "face_shape":
            its = [(before[r["cid"]], [f"{sex} OLD", r["name"]]) for r in rs]
            secs.append((f"{sex}: {field} (BEFORE: old tables)", "same people, mapping.FACE_V2 off", render(tag + "_old", its)))
    body = "".join(f"<h2>{html.escape(t)}</h2><p>{html.escape(c)}</p>" + "".join(f'<img src="{f}" style="max-width:100%"><br>' for f in fs)
                   for t, c, fs in secs)
    (OUTD / "index.html").write_text(f"<html><body style='font-family:sans-serif;background:#ddd'><h1>heads shape: before / after</h1>{body}</body></html>", encoding="utf-8")
    print("contact sheet:", OUTD / "index.html")


if __name__ == "__main__":
    main()
