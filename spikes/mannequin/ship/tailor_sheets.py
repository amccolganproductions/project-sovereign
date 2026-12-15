"""Lane T (tailoring the shoulders): the test sets and the BEFORE / AFTER sheets.

    python ship/tailor_sheets.py bodies              # bake the shoulder test men (once)
    python ship/tailor_sheets.py build <tag>         # GLBs of every set -> out/ship_tailor/<tag>/
    python ship/tailor_sheets.py render <before> <after> [group,group]
    python ship/tailor_sheets.py render <tag>        # one set alone (no pair)

Needs the ship bake and the wardrobe (ship/bake_ship.py, ship/dress_wardrobe.py
dress). `build` copies the eight dressed souls from out/ship_wardrobe/, fits
every garment family that has a shoulder on the NEUTRAL (with what it is worn
over), fits one tunic on the shoulder test men, and copies the bare bodies.
`render` poses each file in the viewer's `stand` (gesture / sit for the pose
group), renders BEFORE and AFTER of each with one camera (framed on the
body's own height: mid-chest to the top of the head, or the full figure), and
stitches them per view:

  out/ship_wardrobe/preview/tailor_souls_<view>.png       the eight dressed souls
  out/ship_wardrobe/preview/tailor_full_<view>.png        ... full figures
  out/ship_wardrobe/preview/tailor_poses_<view>.png       gesture and sit, two souls
  out/ship_bake/preview/tailor_neutral_<view>.png         the neutral in each family
  out/ship_bake/preview/tailor_shoulders_<view>.png       narrow .. massive, one tunic
  out/ship_bake/preview/tailor_bodies_<view>.png          bare neutral, broad, sloped

The shoulder test men (`bodies`): bodies.NEUTRAL-style records of one man
(176 cm, BMI 23, average everything) with only `shoulders` changed, solved by
the same shape solve (shape2/fit2.py) with their own cache and baked by
bake_ship.bake_bodies into out/ship_tailor/shoulder_bodies/ (relaxed rest).
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import dress_wardrobe as dw  # noqa: E402  (sets MANNEQUIN_OUT to the ship bake)
import numpy as np  # noqa: E402

import glb  # noqa: E402
from garments import base  # noqa: E402
import shoulder_check as sc  # noqa: E402

BAKE, OUTW = dw.BAKE, dw.OUTW
TAILOR = SPIKE / "out" / "ship_tailor"
SB = TAILOR / "shoulder_bodies"
WORDS = ["sloped", "narrow", "average", "broad", "massive"]

SOULS = [("Harald", dw.HARALD), ("Bethoc", dw.BETHOC), ("Baldwin", "ch_719b2718915a"),
         ("Thorstein", dw.THORSTEIN), ("Odo", dw.ODO), ("Svanhild", dw.SVANHILD), ("Vali", dw.VALI),
         ("Lleucu", dw.LLEUCU)]
I = dw.item


def families():
    """Every garment with a shoulder, on the neutral, over what it is worn over."""
    hose, shoes, boots = I("hose", "russet"), I("shoes", "walnut brown"), I("boots", "tawny", len="calf")
    cote = I("cote", "madder red", len="knee", sleeve="tight")
    coteh = I("cotehardie", "azure", "wool", len="knee", slot="body")
    mail = I("hauberk", "undyed grey", "mail", sleeve="tight")
    return {
        "kirtle": [shoes, I("kirtle", "slate blue")],
        "cote": [hose, shoes, cote],
        "cote_wide": [hose, shoes, I("cote", "deep green", len="ankle", sleeve="wide")],
        "cotehardie": [hose, boots, coteh],
        "cotehardie_lady": [shoes, I("kirtle", "bleached linen"),
                            I("cotehardie", "murrey", "velvet", len="floor", slot="over")],
        "habit": [shoes, I("habit", "russet", "wool")],
        "houppelande": [hose, shoes, I("houppelande", "crimson", "velvet", len="knee")],
        "hauberk": [hose, boots, mail],
        "jupon": [hose, boots, mail, I("jupon", "azure", "wool")],
        "plate": [hose, boots, mail, I("jupon", "azure", "wool"), I("plate", "bright steel", "plate")],
        "mantle": [hose, shoes, cote, I("mantle", "woad blue", len="calf")],
        "shirt": [hose, shoes, I("shirt", "bleached linen", "linen")],
        "overtunic": [hose, shoes, I("shirt", "bleached linen", "linen"),
                      I("overtunic", "woad blue", "wool", params={"len": "knee"})],
        "placket_tunic": [hose, shoes, I("placket_tunic", "undyed fawn", "wool", params={"len": "knee"},
                                         trim="boxwood")],
        "gown": [shoes, I("gown", "madder red", "wool", params={"sleeve": "tight", "waist": "pointed"},
                          trim="bleached linen", lining="unbleached linen")],
        "gown_hanging": [shoes, I("gown", "murrey", "velvet", params={"sleeve": "hanging", "waist": "pointed"},
                                  trim="bleached linen", lining="cloth-of-gold")],
        "fur_mantle": [hose, boots, coteh, I("fur_mantle", "crimson", "fine wool", params={"len": "calf"},
                                             trim="ermine", lining="ermine")],
        "fur_collar": [shoes, I("gown", "murrey", "velvet", params={"sleeve": "tight", "waist": "pointed"},
                                trim="bleached linen", lining="cloth-of-gold"),
                       I("fur_collar", "sable", "fur", trim="sable tips")],
    }


def shoulder_outfit():
    return [I("hose", "russet"), I("shoes", "walnut brown"), I("cote", "madder red", len="knee", sleeve="tight")]


# ---------------------------------------------------------------------------
# the shoulder test men
# ---------------------------------------------------------------------------
def shoulder_records():
    import bodies
    out = []
    for w in WORDS:
        out.append(dict(cid=f"shoulders_{w}", name=f"Test man, {w} shoulders", age=30, gender="Male",
                        physical_traits=[], pregnant=False, roles=[], titles=[], is_noble=False,
                        physique=dict(height_cm=176, weight_kg=71.0, body_fat="average", body_shape="average",
                                      shoulders=w, chest="average", arms="average", waist="average",
                                      hips="average", legs="proportionate", feet="average", bust=None,
                                      face_shape="oval")))
    return out + [bodies.NEUTRAL]


def solver(records, resolve=False):
    import hashlib
    import torch
    import common
    sys.path.insert(0, str(SPIKE / "shape2"))
    import fit2
    cache = SB / "solve_cache.pt"
    _sp = pathlib.Path(fit2.__file__).resolve().parent.parent   # the solve reads mapping.py + common.py too
    src = hashlib.sha1(b"".join((p).read_bytes() for p in (pathlib.Path(fit2.__file__), _sp / "mapping.py", _sp / "common.py"))).hexdigest()
    key = json.dumps(["shape2", src, [[r["cid"], r["physique"], r.get("pheno_override")] for r in records]],
                     sort_keys=True)
    ref = common.build_model(common.REF_TOPOLOGY)
    lod = common.build_model(common.LOD_TOPOLOGY)
    if cache.exists() and not resolve:
        c = torch.load(cache, weights_only=False)
        if c["key"] == key:
            fit = fit2.Fit2.__new__(fit2.Fit2)
            fit.__dict__.update(c["state"])
            return ref, lod, fit
    fit = fit2.Fit2(ref, records)
    torch.save({"key": key, "state": fit.__dict__}, cache)
    return ref, lod, fit


def bake_shoulder_bodies():
    SB.mkdir(parents=True, exist_ok=True)
    import bake_ship
    bake_ship.bake_bodies(records=shoulder_records(), out_dir=SB, solver=solver)
    shutil.copy2(BAKE / "poses.json", SB / "poses.json")


def shoulder_bodies():
    c = np.load(SB / "bodies_cache.npz")
    return {str(cid): base.Body(c, i) for i, cid in enumerate(c["cids"])}


# ---------------------------------------------------------------------------
def build(tag, only=None):
    """only: a list of neutral families (iterating: no souls, no test men)."""
    od = TAILOR / tag
    for sub in ("souls", "neutral", "shoulders", "bodies"):
        (od / sub).mkdir(parents=True, exist_ok=True)
    if not only:
        for _, cid in SOULS:
            shutil.copy2(OUTW / f"dressed_{cid}.glb", od / "souls" / f"{cid}.glb")
    for cid in ("neutral", dw.THORSTEIN, dw.SVANHILD, dw.VALI, "ch_719b2718915a"):
        shutil.copy2(BAKE / f"body_{cid}.glb", od / "bodies" / f"{cid}.glb")
    bodies = base.load_bodies()
    neutral = bodies["neutral"]
    report = {}
    for fam, spec in families().items():
        if only and fam not in only:
            continue
        items = dw.make_items(spec, neutral)
        c = dw.assemble("neutral", neutral, neutral, items, od / "neutral" / f"{fam}.glb")
        report[f"neutral/{fam}"] = {k: v["triangles"] for k, v in c.items() if isinstance(v, dict)}
        print(f"  neutral {fam:16s} {c['total_triangles']:6d} t", flush=True)
    if (SB / "bodies_cache.npz").exists() and (not only or "shoulders" in only):
        sbod = shoulder_bodies()
        items = dw.make_items(shoulder_outfit(), neutral)
        old = dw.BAKE
        dw.BAKE = SB
        try:
            for w in WORDS:
                c = dw.assemble(f"shoulders_{w}", sbod[f"shoulders_{w}"], neutral, items,
                                od / "shoulders" / f"{w}.glb")
                report[f"shoulders/{w}"] = {k: v["triangles"] for k, v in c.items() if isinstance(v, dict)}
                print(f"  shoulders {w:8s} {c['total_triangles']:6d} t", flush=True)
        finally:
            dw.BAKE = old
    (od / "counts.json").write_text(json.dumps(report, indent=1))


# ---------------------------------------------------------------------------
# rendering
# ---------------------------------------------------------------------------
VIEWS3 = ("front", "threequarter", "back")
PROBE = ("cote", "shirt", "gown", "overtunic", "placket_tunic", "cotehardie_lady", "habit", "jupon")


def groups():
    """name: (subdir, [(label, stem)], pose, band or None, preview dir)"""
    return {
        "souls": ("souls", [(n, c) for n, c in SOULS], "stand", "head", dw.PREV),
        "full": ("souls", [(n, c) for n, c in SOULS], "stand", None, dw.PREV),
        "poses": ("souls", [("Thorstein gesture", dw.THORSTEIN), ("Thorstein sit", dw.THORSTEIN),
                            ("Svanhild gesture", dw.SVANHILD), ("Svanhild sit", dw.SVANHILD)],
                  None, None, dw.PREV),
        "neutral": ("neutral", [(f, f) for f in families()], "stand", "head", BAKE / "preview"),
        # working views (not deliverables): a few families in the bind pose itself
        "probe": ("neutral", [(f, f) for f in PROBE], os.environ.get("TAILOR_POSE", "stand"), "head",
                  TAILOR / "probe"),
        "shoulders": ("shoulders", [(w, w) for w in WORDS], "stand", "head", BAKE / "preview"),
        "bodies": ("bodies", [("neutral", "neutral"), ("Thorstein (massive)", dw.THORSTEIN),
                              ("Vali (broad)", dw.VALI), ("Svanhild (sloped)", dw.SVANHILD),
                              ("Baldwin (202 cm)", "ch_719b2718915a")], "stand", "head", BAKE / "preview"),
    }


def _tables():
    return json.loads((BAKE / "poses.json").read_text())


def _posed(src, pose, out):
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        sc.write_posed(src, _tables(), pose, out)
    return out


def _frame(pp, band):
    """(target y, ortho scale, res) from the posed BODY (part 0): the same for a
    before and an after of the same soul."""
    _, parts, _ = glb.load_parts(pp)
    body = parts[0]["positions"]
    H = float(body[:, 1].max())
    if band == "head":
        y0, y1 = 0.665 * H, H + 0.06 * H
        res = (900, 720)
        scale = (y1 - y0) / (res[1] / res[0])
    else:
        y0, y1 = 0.0, H * 1.04
        res = (600, 1000)
        scale = (y1 - y0) * 1.04
    return 0.5 * (y0 + y1), scale, res


def render_group(name, tags):
    sub, entries, pose, band, prev = groups()[name]
    prev.mkdir(parents=True, exist_ok=True)
    pdir = TAILOR / "posed"
    pdir.mkdir(parents=True, exist_ok=True)
    shots = {v: [] for v in VIEWS3}
    labels = []
    for label, stem in entries:
        p = pose or ("gesture" if "gesture" in label else "sit")
        posed = {t: _posed(TAILOR / t / sub / f"{stem}.glb", p, pdir / f"{t}_{sub}_{stem}_{p}.glb") for t in tags}
        ty, scale, res = _frame(posed[tags[0]], band if band else None)
        for t in tags:
            od = TAILOR / "shots" / name
            od.mkdir(parents=True, exist_ok=True)
            key = f"{stem}_{p}_{t}".replace(" ", "_")
            job = {"items": [{"glb": str(posed[t]), "x": 0.0}], "res": list(res),
                   "views": [{"out": str(od / f"{key}_{v}.png"), "dir": dw.VIEWS[v],
                              "target": [0.0, ty, 0.0], "ortho_scale": scale} for v in VIEWS3]}
            jp = od / f"job_{key}.json"
            jp.write_text(json.dumps(job, indent=1))
            import subprocess
            import common
            r = subprocess.run([common.BLENDER, "-b", "--factory-startup", "-P",
                                str(SPIKE / "wardrobe" / "blender_wardrobe.py"), "--", str(jp)],
                               capture_output=True, text=True, timeout=1800, stdin=subprocess.DEVNULL)
            done = [l.split(" ", 1)[1] for l in r.stdout.splitlines() if l.startswith("RENDERED")]
            if len(done) != len(VIEWS3):
                print(r.stdout[-2000:], r.stderr[-2000:])
                raise SystemExit(f"blender {key} failed")
            for v in VIEWS3:
                shots[v].append(str(od / f"{key}_{v}.png"))
            labels.append(f"{label}  {t.upper() if len(tags) > 1 else ''}")
        print(f"  {name}: {label}", flush=True)
    import render_pairs as rp
    per_row = 4 if len(tags) == 2 else 4
    h = 520 if band else 900
    tagname = f"tailor_{name}" if len(tags) == 2 else f"tailor_{name}_{tags[0]}"
    out = [rp.stitch(shots[v], prev / f"{tagname}_{v}.png", height=h, labels=labels, per_row=per_row)
           for v in VIEWS3]
    print("\n".join(out), flush=True)
    return out


def main():
    a = sys.argv[1:]
    if a[0] == "bodies":
        bake_shoulder_bodies()
    elif a[0] == "build":
        build(a[1], a[2].split(",") if len(a) > 2 else None)
    elif a[0] == "render":
        tags = [x for x in a[1:3] if "," not in x and (TAILOR / x / "neutral").is_dir()]
        rest = [x for x in a[1:] if x not in tags]
        names = rest[0].split(",") if rest else list(groups())
        for n in names:
            render_group(n, tags)


if __name__ == "__main__":
    main()
