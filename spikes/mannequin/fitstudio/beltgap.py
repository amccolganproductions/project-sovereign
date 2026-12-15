"""How far does the belt stand off the cloth, and the cloth off the body?

    python fitstudio/beltgap.py            # the studio's working set (out/studio_bake/working.json)
    python fitstudio/beltgap.py <cid|name-start> <outfit> [knob=value ...]

Round the belt's line, by azimuth (0 = front, 90 = the figure's left, 180 =
back): the trunk's radius, the outermost cloth under the belt, and the
belt's inner face, in mm about the trunk's axis; and the belt's height
against the natural waist.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ship"))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import server  # noqa: E402
import dress_wardrobe as dw  # noqa: E402
from garments import coverkit, tune  # noqa: E402
from garments import fit as gfit  # noqa: E402


STEP = 20


def main():
    st = server.Studio()
    if len(sys.argv) > 2:
        who, outfit = sys.argv[1], sys.argv[2]
        tweaks = {"*": {"*": {k: float(v) for k, v in (a.split("=") for a in sys.argv[3:])}}}
        p = next(x for x in st.people if x["cid"] == who or x["name"].lower().startswith(who.lower()))
        cid = p["cid"]
    else:
        w = json.loads((server.STUDIO_BAKE / (os.environ.get("FIT_WORKING") or "working.json")).read_text(encoding="utf-8"))
        cid, outfit, tweaks = w["cid"], w["outfit"], w.get("tweaks") or {}
        for a in sys.argv[1:]:                      # scope:build:knob=value laid over the working set
            sc, bd, kv = a.split(":")
            k, v = kv.split("=")
            tweaks.setdefault(sc, {}).setdefault(bd, {})[k] = float(v)
        print("working set:", w.get("name"), outfit, json.dumps(tweaks))
    body, bake = st.where[cid]
    tune.use(tweaks)
    coverkit._UNDER_CACHE.clear()
    spec = st.spec_for(cid, outfit, False)
    items = dw.make_items(spec, st.neutral)
    parts = []
    dw.assemble(cid, body, st.neutral, items, server.TMP / "bg.glb", bake_dir=bake, parts_out=parts)
    ys, thetas, R, axis, waist_y = tune.trunk_profile(body)
    belt = next((p for p in parts if p["extras"].get("garment") in gfit.BELTS), None)
    if belt is None:
        print("no belt worn")
        return
    it = next(i for i in items if i["extras"] is belt["extras"])
    rc = it["binding"].get("grid_rc")
    band = (rc[:, 0] >= 0) if rc is not None else np.ones(len(belt["positions"]), bool)
    B = belt["positions"][band]
    y_b = float(np.median(B[:, 1]))
    h = float(np.ptp(B[:, 1]))
    s = body.height / 1.661
    print(f"belt at y {y_b:.3f} (band {h * 1000:.0f} mm high), natural waist {waist_y:.3f}, hips joint "
          f"{body.joint('hips')[1]:.3f}; belt is {(y_b - waist_y) * 1000:+.0f} mm from the waist")
    cloth = [p for p in parts if p["extras"].get("slot") in tune.EASE_SLOTS]

    def ring(P, y0, y1, fn):
        m = (P[:, 1] >= y0) & (P[:, 1] <= y1)
        d = P[m][:, [0, 2]] - axis
        th = np.degrees(np.arctan2(d[:, 0], d[:, 1])) % 360
        r = np.linalg.norm(d, axis=1)
        out = []
        for a in range(0, 360, STEP):
            k = np.abs((th - a + 180) % 360 - 180) < STEP / 2
            out.append(fn(r[k]) * 1000 if k.any() else np.nan)
        return np.array(out)
    arm = body.weight(*server.ARMS) < 0.3
    y0, y1 = y_b - 0.5 * h, y_b + 0.5 * h
    rb = ring(body.V[arm], y0, y1, np.max)
    arm_j = [body.J[n] for n in server.ARMS]
    trunk_cloth = []
    for p in cloth:                                   # dense samples of the trunk's cloth, not its vertices alone
        aw = (p["weights"] * np.isin(p["joints"], arm_j)).sum(1)
        Fk = p["indices"][(aw < 0.3)[p["indices"]].all(axis=1)]
        if len(Fk):
            trunk_cloth.append(gfit.surface_samples(p["positions"], Fk))
    rcl = np.nanmax([ring(P, y0, y1, np.max) for P in trunk_cloth], axis=0) if cloth else rb
    sleeve = [p["positions"][(p["weights"] * np.isin(p["joints"], arm_j)).sum(1) >= 0.3] for p in cloth]
    rsl = np.nanmax([ring(P, y0, y1, np.max) for P in sleeve], axis=0) if cloth else rb
    rbelt = ring(B, y0 - 0.01, y1 + 0.01, np.min)
    print("azimuth      " + " ".join(f"{a:5d}" for a in range(0, 360, STEP)))
    print("trunk  r mm  " + " ".join(f"{v:5.0f}" for v in rb))
    print("cloth  r mm  " + " ".join(f"{v:5.0f}" for v in rcl))
    print("belt   r mm  " + " ".join(f"{v:5.0f}" for v in rbelt))
    print("cloth - trunk" + " ".join(f"{v:5.0f}" for v in rcl - rb))
    print("belt - cloth " + " ".join(f"{v:5.0f}" for v in rbelt - rcl))
    print("sleeve r mm  " + " ".join(f"{v:5.0f}" for v in rsl))
    # what the eye sees from above: the belt's top edge against the cloth just above it
    top = B[:, 1] > y1 - 0.012
    rtop = ring(B[top], y0, y1 + 0.02, np.min)
    bot = B[:, 1] < y0 + 0.012
    rbot = ring(B[bot], y0 - 0.02, y1, np.min)
    rin = np.nanmax([ring(P, y1 - 0.015, y1, np.max) for P in trunk_cloth], axis=0)
    rlo = np.nanmax([ring(P, y0, y0 + 0.015, np.max) for P in trunk_cloth], axis=0)
    print("top edge - cloth at its own height   " + " ".join(f"{v:5.0f}" for v in rtop - rin))
    print("bottom edge - cloth at its own height" + " ".join(f"{v:5.0f}" for v in rbot - rlo))
    print("cloth at top of band - trunk         " + " ".join(f"{v:5.0f}" for v in rin - ring(body.V[arm], y1 - 0.015, y1, np.max)))
    print("cloth at bottom of band - trunk      " + " ".join(f"{v:5.0f}" for v in rlo - ring(body.V[arm], y0, y0 + 0.015, np.max)))
    rabove = np.nanmax([ring(P, y1, y1 + 0.03, np.max) for P in trunk_cloth], axis=0)
    rbelow = np.nanmax([ring(P, y0 - 0.03, y0, np.max) for P in trunk_cloth], axis=0)
    print("TOP EDGE gap " + " ".join(f"{v:5.0f}" for v in rtop - rabove) + "   (belt's top edge - cloth in the 3 cm above it)")
    print("cloth below  " + " ".join(f"{v:5.0f}" for v in rbelow - rabove) + "   (cloth in the 3 cm below the belt - cloth above it)")
    print(f"belt's height round the ring: min {B[:, 1].min():.3f} max {B[:, 1].max():.3f}")


if __name__ == "__main__":
    main()
