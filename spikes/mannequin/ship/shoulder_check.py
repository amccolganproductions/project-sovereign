"""Shoulder check: the relaxed-standing bind (ship/relaxed.py) against the old
A-pose bind, read back from the GLBs and poses.json the viewer reads.

    python ship/shoulder_check.py [--before out/before_ship_bake] [--render] [--wardrobe]

--before: a copy of an A-pose ship bake (MANNEQUIN_REST=apose python
ship/bake_ship.py, then the folder copied); default out/before_ship_bake and
out/before_ship_wardrobe.

1. POSES. Every viewer pose (POSES below = a copy of game/src/dev/mannequinview
   /mqPose.ts) is resolved on both bakes exactly as the viewer does
   (node.rotation = base[j] * delta) and the WORLD orientation of every limb
   compared: the largest angle per pose (the relaxed bake is meant to give
   the same world poses; only the clavicles differ, by the bind's girdle share).
2. SHOULDERS, per body, BEFORE (A-pose bind, skinned into `stand`) and AFTER
   (relaxed bind skinned into `stand`; and the bind itself):
     ua_dist     distance between the upper-arm joint heads (cm)
     bideltoid   widest horizontal span from the joint heads down 12 cm, hands
                 excluded (cm)
     delt_ratio  the deltoid's thickness: mean distance from the upper arm's
                 axis of the same lateral cap vertices (picked on the A-pose,
                 2-12 cm down the arm) over the same in the A-pose (1 = kept)
     axil_ratio  the same on the armpit side
     x_ings      crossing triangle pairs between arm and torso faces, and how
                 far below the shoulder joints they lie (cm): 6-16 is the
                 armpit fold closing; 20-40 is forearm or hand in the hip
   -> out/ship_bake/preview/shoulders.json
3. --render: BEFORE/AFTER pairs of the bare bodies in `stand`, torso framed,
   front / three-quarter / back -> out/ship_bake/preview/ba_bodies_<view>.png;
   --wardrobe: the same of four dressed souls -> out/ship_wardrobe/preview/
   ba_dressed_<view>.png, every dressed soul full figure in the new rest
   (relaxed_<a|b>_<view>.png), and `gesture` / `sit` on two souls
   (relaxed_poses_<view>.png).
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
BAKE = SPIKE / "out" / "ship_bake"
OUTW = SPIKE / "out" / "ship_wardrobe"
os.environ["MANNEQUIN_OUT"] = str(BAKE)
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import glb  # noqa: E402
import apply as ship  # noqa: E402
import relaxed  # noqa: E402

GJ = relaxed.GLB_JOINTS
REG = ship.REGION
RN = ship.REGION_NAMES


# ---------------------------------------------------------------------------
# the viewer's poses: a COPY of mqPose.ts POSES (base table + deltas in
# degrees about the joint's local axes, post-multiplied; .R mirrors Y and Z)
def _both(pairs, d=None):
    d = dict(d or {})
    for j, v in pairs:
        d[j + ".L"] = v
        d[j + ".R"] = [(a, x if a == "x" else -x) for a, x in v]
    return d


POSES = {
    "rest": ("rest", {}),
    "arms_down": ("arms_down", {}),
    "seated": ("seated", {}),
    "stand": ("arms_down", _both([("upperarm", [("z", -10), ("x", 3)]), ("forearm", [("x", 9), ("y", -35)]),
                                  ("hand", [("x", 4)])], {"head": [("x", -2)]})),
    "glide": ("arms_down", {**_both([("upperarm", [("x", -16), ("z", -3)]), ("forearm", [("x", 14)]),
                                     ("hand", [("x", -6)])],
                                    {"hips": [("x", 7)], "spine_lower": [("x", -1)], "chest": [("x", 1)],
                                     "neck": [("x", -3)], "head": [("x", -4)]}),
                            "thigh.L": [("x", 4)], "thigh.R": [("x", -6)], "shin.L": [("x", 16)],
                            "shin.R": [("x", 9)], "foot.L": [("x", 34)], "foot.R": [("x", 30)]}),
    "sit": ("seated", _both([("upperarm", [("x", -12), ("z", -9)]), ("forearm", [("x", 22), ("y", 24)]),
                             ("hand", [("x", -8)])],
                            {"spine_lower": [("x", 3)], "neck": [("x", 3)], "head": [("x", 2)]})),
    "kneel": ("arms_down", {"thigh.L": [("x", -72)], "shin.L": [("x", 74)], "foot.L": [("x", -2)],
                            "thigh.R": [("x", 14)], "shin.R": [("x", 100)], "foot.R": [("x", 48)],
                            "hips": [("x", -3)], "spine_lower": [("x", 4)], "chest": [("x", 4)],
                            "neck": [("x", 10)], "head": [("x", 18)],
                            "upperarm.L": [("x", 34), ("z", -2)], "forearm.L": [("x", 18), ("y", -30)],
                            "hand.L": [("x", 16)], "upperarm.R": [("x", -6), ("z", 18)],
                            "forearm.R": [("x", 128), ("y", -30)], "hand.R": [("x", -10)]}),
    "bow": ("arms_down", {"hips": [("x", 4)], "spine_lower": [("x", 18)], "spine_mid": [("x", 12)],
                          "chest": [("x", 8)], "neck": [("x", 6)], "head": [("x", 12)],
                          "upperarm.R": [("x", -4), ("z", 18)], "forearm.R": [("x", 128), ("y", -30)],
                          "hand.R": [("x", -10)], "upperarm.L": [("x", -42), ("z", 6)],
                          "forearm.L": [("x", 10)], "thigh.L": [("x", -2)], "thigh.R": [("x", 6)]}),
    "gesture": ("arms_down", {"chest": [("x", -2)], "head": [("y", 8), ("x", -3)],
                              "upperarm.R": [("x", 12), ("z", -16)], "forearm.R": [("x", 118), ("y", 40)],
                              "hand.R": [("x", -30)], "upperarm.L": [("x", 4), ("z", 3)],
                              "forearm.L": [("x", 84), ("y", 60)], "hand.L": [("x", -10)],
                              "thigh.R": [("x", -4)]}),
}


def resolve(tables, name):
    """mqPose.resolvePose: {joint: quaternion} for every joint of `rest`."""
    base_name, delta = POSES[name]
    rest, base = tables["rest"], tables.get(base_name, {})
    out = {}
    for j in rest:
        q = np.asarray(base.get(j, rest[j]), dtype=np.float64)
        for a, deg in delta.get(j, []):
            q = glb.quat_mul(q, glb.axis_angle_quat(np.array(relaxed._axis(a), float), deg))
        out[j] = q
    return out


def posed(path, tables, name):
    """(parts posed, worlds) of a GLB in a viewer pose."""
    js, parts, skin = glb.load_parts(path)
    W = glb.pose_worlds(skin, resolve(tables, name))
    out = []
    for p in parts:
        V, N = glb.skin_part(p, skin, W)
        out.append(dict(p, positions=V, normals=N))
    return js, out, W, skin


# ---------------------------------------------------------------------------
def seg_tri(P0, P1, T0, T1, T2, eps=1e-12):
    e1, e2 = T1 - T0, T2 - T0
    d = P1 - P0
    h = np.cross(d, e2)
    a = (e1 * h).sum(1)
    ok = np.abs(a) > eps
    f = np.where(ok, 1.0 / np.where(ok, a, 1), 0)
    s = P0 - T0
    u = f * (s * h).sum(1)
    q = np.cross(s, e1)
    v = f * (d * q).sum(1)
    t = f * (e2 * q).sum(1)
    return ok & (u > 1e-9) & (v > 1e-9) & (u + v < 1 - 1e-9) & (t > 1e-9) & (t < 1 - 1e-9)


def crossings(V, F, A, B):
    """Crossing triangle pairs between face sets A and B -> (count, hit face-centre y)."""
    import scipy.spatial as ssp
    Cn = V[F].mean(axis=1)
    R = np.linalg.norm(V[F] - Cn[:, None], axis=2).max(axis=1)
    pairs = ssp.cKDTree(Cn[A]).query_ball_tree(ssp.cKDTree(Cn[B]), 2 * R.max())
    I = np.array([A[i] for i, js in enumerate(pairs) for _ in js], dtype=np.int64)
    J = np.array([B[j] for js in pairs for j in js], dtype=np.int64)
    if not len(I):
        return 0, np.zeros(0)
    keep = np.linalg.norm(Cn[I] - Cn[J], axis=1) < R[I] + R[J]
    share = (F[I][:, :, None] == F[J][:, None, :]).any(axis=(1, 2))
    I, J = I[keep & ~share], J[keep & ~share]
    hit = np.zeros(len(I), bool)
    for X, Y in ((F[I], F[J]), (F[J], F[I])):
        for k in range(3):
            hit |= seg_tri(V[X[:, k]], V[X[:, (k + 1) % 3]], V[Y[:, 0]], V[Y[:, 1]], V[Y[:, 2]])
    return int(hit.sum()), Cn[I[hit], 1]


def _limb(W, side):
    j, e = GJ.index("upperarm" + side), GJ.index("forearm" + side)
    h, a = W[j][:3, 3], W[e][:3, 3] - W[j][:3, 3]
    return h, a / np.linalg.norm(a)


def cap_sets(V, W, side):
    """Lateral (deltoid) and medial (armpit) vertices of the upper arm's top,
    picked on the A-pose: 2-12 cm down the arm, within 9 cm of its axis."""
    h, a = _limb(W, side)
    sx = 1.0 if side == ".L" else -1.0
    u = np.array([sx, 0, 0]) - a * (a[0] * sx)
    u /= np.linalg.norm(u)
    d = V - h
    s = d @ a
    r = d - s[:, None] * a
    rl = np.linalg.norm(r, axis=1)
    band = (s > 0.02) & (s < 0.12) & (rl < 0.09) & np.isin(REG, [RN.index("arm"), RN.index("torso")])
    c = (r @ u) / np.maximum(rl, 1e-9)
    return np.nonzero(band & (c > 0.6))[0], np.nonzero(band & (c < -0.6))[0]


def mean_radius(V, W, side, idx):
    h, a = _limb(W, side)
    d = V[idx] - h
    r = d - (d @ a)[:, None] * a
    return float(np.linalg.norm(r, axis=1).mean())


def measure(V, W, V0, W0):
    yj = 0.5 * (W[GJ.index("upperarm.L")][1, 3] + W[GJ.index("upperarm.R")][1, 3])
    sel = (V[:, 1] < yj + 0.03) & (V[:, 1] > yj - 0.12) & (REG != RN.index("hand"))
    out = {"ua_dist": 100 * float(np.linalg.norm(W[GJ.index("upperarm.L")][:3, 3] - W[GJ.index("upperarm.R")][:3, 3])),
           "bideltoid": 100 * float(V[sel, 0].max() - V[sel, 0].min())}
    dr, ar = [], []
    for side in (".L", ".R"):
        lat, med = cap_sets(V0, W0, side)
        dr.append(mean_radius(V, W, side, lat) / mean_radius(V0, W0, side, lat))
        ar.append(mean_radius(V, W, side, med) / mean_radius(V0, W0, side, med))
    out["delt_ratio"], out["axil_ratio"] = float(np.mean(dr)), float(np.mean(ar))
    F = ship.FACES
    freg = REG[F]
    arm = np.nonzero((freg == RN.index("arm")).all(1))[0]
    torso = np.nonzero((freg == RN.index("torso")).all(1))[0]
    out["x_ings"], yh = crossings(V, F, arm, torso)
    out["x_cm_below"] = [round(100 * float(yj - yh.max()), 1), round(100 * float(yj - yh.min()), 1)] if len(yh) else []
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in out.items()}


def fmt(v):
    return (f"ua {v['ua_dist']:5.1f}  bideltoid {v['bideltoid']:5.1f}  delt {v['delt_ratio']:.3f}  "
            f"axil {v['axil_ratio']:.3f}  x-ings {v['x_ings']:3d} {v['x_cm_below']}")


def _ang(Ra, Rb):
    c = (np.trace(Ra.T @ Rb) - 1) / 2
    return float(np.degrees(np.arccos(np.clip(c, -1, 1))))


def check_poses(before_dir, after_dir):
    """World orientations of every joint, per viewer pose, before vs after (on
    the neutral)."""
    tb = json.loads((before_dir / "poses.json").read_text())
    ta = json.loads((after_dir / "poses.json").read_text())
    _, _, sb = glb.load_parts(before_dir / "body_neutral.glb")
    _, _, sa = glb.load_parts(after_dir / "body_neutral.glb")
    rep = {}
    for name in POSES:
        Wb = glb.pose_worlds(sb, resolve(tb, name))
        Wa = glb.pose_worlds(sa, resolve(ta, name))
        d = {GJ[i]: _ang(Wb[i][:3, :3], Wa[i][:3, :3]) for i in range(len(GJ))}
        clav = max(d["clavicle.L"], d["clavicle.R"])
        rest = {k: v for k, v in d.items() if not k.startswith("clavicle")}
        worst = max(rest, key=rest.get)
        rep[name] = {"max_deg_except_clavicles": round(rest[worst], 3), "at": worst, "clavicles_deg": round(clav, 2)}
    # how far `stand` is from the new bind, per arm joint (local, degrees)
    Wr = glb.pose_worlds(sa, resolve(ta, "rest"))
    Ws = glb.pose_worlds(sa, resolve(ta, "stand"))
    rep["stand_vs_new_bind_deg"] = {GJ[i]: round(_ang(Wr[i][:3, :3], Ws[i][:3, :3]), 1)
                                    for i in range(len(GJ)) if "arm" in GJ[i] or "hand" in GJ[i]}
    return rep


def body_V(parts):
    return next(p for p in parts if p["name"] == "body")


def main():
    args = sys.argv[1:]
    bb = pathlib.Path(args[args.index("--before") + 1]) if "--before" in args else SPIKE / "out" / "before_ship_bake"
    bw = bb.parent / bb.name.replace("ship_bake", "ship_wardrobe")
    rep = {"poses": check_poses(bb, BAKE)}
    print(json.dumps(rep["poses"], indent=1))
    tb = json.loads((bb / "poses.json").read_text())
    ta = json.loads((BAKE / "poses.json").read_text())
    cids = [str(c) for c in np.load(BAKE / "bodies_cache.npz")["cids"]]
    souls = {s["cid"]: s for s in json.loads((BAKE / "souls.json").read_text(encoding="utf-8"))}
    rep["bodies"] = {}
    PB = BAKE / "preview"
    PB.mkdir(exist_ok=True)
    for cid in cids:
        _, p0, _ = glb.load_parts(bb / f"body_{cid}.glb")
        _, _, W0, _ = posed(bb / f"body_{cid}.glb", tb, "rest")
        V0 = body_V(p0)["positions"]
        _, pbs, Wbs, _ = posed(bb / f"body_{cid}.glb", tb, "stand")
        _, pas, Was, _ = posed(BAKE / f"body_{cid}.glb", ta, "stand")
        _, par, War, _ = posed(BAKE / f"body_{cid}.glb", ta, "rest")
        row = {"name": souls[cid]["name"],
               "before_stand": measure(body_V(pbs)["positions"], Wbs, V0, W0),
               "after_stand": measure(body_V(pas)["positions"], Was, V0, W0),
               "after_bind": measure(body_V(par)["positions"], War, V0, W0)}
        rep["bodies"][cid] = row
        print(f"{row['name'][:28]}\n" + "\n".join(f"   {k:13s} {fmt(v)}" for k, v in row.items() if k != "name"),
              flush=True)
    (PB / "shoulders.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False))
    if "--render" in args:
        render_bodies(bb, tb, ta, cids)
    if "--wardrobe" in args:
        render_wardrobe(bw, tb, ta)


# ---------------------------------------------------------------------------
EXTREMES = [("thin", "0258c2c6-0dd7-4962-9c0f-303286ccf585"),          # Vali Weaver, gaunt
            ("heavy", "bf53633f-171a-48bf-963e-856dd23dcf43"),         # King Harald, stout-fat
            ("broad", "b518042f-2cc0-479c-a071-71c32aadd365"),         # Thorstein, massive shoulders
            ("narrow", "5311d672-37d7-4bb0-a703-c2061b09a2ff"),        # Svanhild, sloped shoulders
            ("child", "5ab027e4-b878-4a8d-a848-b4589f6df64c")]         # Lleucu, 8
DRESSED4 = [("king", "bf53633f-171a-48bf-963e-856dd23dcf43"),
            ("lady", "31f098a4-269c-496b-8a90-ea18bff4f2a8"),
            ("knight", "ch_719b2718915a"),
            ("commoner", "b518042f-2cc0-479c-a071-71c32aadd365")]       # Thorstein, the overtunic


def write_posed(src, tables, name, out):
    js, parts, _, _ = posed(src, tables, name)
    y0 = min(p["positions"][:, 1].min() for p in parts)
    for p in parts:
        p["positions"] = p["positions"] - [0, y0, 0]
        p.pop("attribute_names", None)
    glb.write_glb(out, parts, None, js.get("extras"), skinned=False)
    return out


VIEWS3 = ("front", "threequarter", "back")


def render_pairs_sheet(pairs, outdir, tag, band):
    """pairs: [(name, before_glb, after_glb)] -> one render per pair (the same
    camera on both: before LEFT, after RIGHT, framed on `band` of the body's
    height), stitched per view into <tag>_<view>.png."""
    import render_pairs as rp
    shots = {v: [] for v in VIEWS3}
    labels = []
    for name, pb, pa in pairs:
        # each figure alone (side by side, a three-quarter camera saw the second
        # one lower), at one scale: the wider of the two, the taller's height
        ex = [rp._extent(p) for p in (pb, pa)]
        w = 1.25 * max(max(hi[0] - lo[0], hi[2] - lo[2]) for lo, hi in ex)
        h = max(hi[1] for _, hi in ex)
        for which, p in (("before", pb), ("after", pa)):
            for q in rp.render_row([p], outdir / "pairs" / f"{tag}_{name}_{which}", VIEWS3, band=band,
                                   width=w, height=h, px_per_m=1600):
                shots[[v for v in VIEWS3 if q.endswith(f"_{v}.png")][0]].append(q)
            labels.append(f"{name}: {'before (A-pose bind)' if which == 'before' else 'after (relaxed bind)'}")
    return [rp.stitch(shots[v], outdir / f"{tag}_{v}.png", labels=labels, height=700) for v in VIEWS3]


def render_bodies(bb, tb, ta, cids):
    PB = BAKE / "preview"
    (PB / "pairs").mkdir(parents=True, exist_ok=True)
    pairs = [(tag, write_posed(bb / f"body_{cid}.glb", tb, "stand", PB / "pairs" / f"before_{tag}.glb"),
              write_posed(BAKE / f"body_{cid}.glb", ta, "stand", PB / "pairs" / f"after_{tag}.glb"))
             for tag, cid in EXTREMES]
    print("\n".join(render_pairs_sheet(pairs, PB, "ba_bodies", (0.58, 0.95))))


def render_wardrobe(bw, tb, ta):
    import render_pairs as rp
    PW = OUTW / "preview"
    (PW / "pairs").mkdir(parents=True, exist_ok=True)
    pairs = [(tag, write_posed(bw / f"dressed_{cid}.glb", tb, "stand", PW / "pairs" / f"before_{tag}.glb"),
              write_posed(OUTW / f"dressed_{cid}.glb", ta, "stand", PW / "pairs" / f"after_{tag}.glb"))
             for tag, cid in DRESSED4]
    print("\n".join(render_pairs_sheet(pairs, PW, "ba_dressed", (0.52, 1.0))))
    souls = [s for s in json.loads((OUTW / "souls.json").read_text(encoding="utf-8")) if s["cid"] != "neutral"]
    full = [write_posed(OUTW / f"dressed_{s['cid']}.glb", ta, "rest", PW / "pairs" / f"relaxed_rest_{s['cid']}.glb")
            for s in souls]
    for half, sel in (("a", full[:4]), ("b", full[4:])):
        print(rp.render_row(sel, PW / f"relaxed_{half}", ("front", "threequarter", "back"), band=None, gap=0.25,
                            px_per_m=2600))
    pp = []
    for tag, cid in (("lady", "31f098a4-269c-496b-8a90-ea18bff4f2a8"), ("king", "bf53633f-171a-48bf-963e-856dd23dcf43")):
        for pose in ("gesture", "sit"):
            pp.append(write_posed(OUTW / f"dressed_{cid}.glb", ta, pose, PW / "pairs" / f"relaxed_{pose}_{tag}.glb"))
    print(rp.render_row(pp, PW / "relaxed_poses", ("front", "threequarter", "threequarter_r"), band=None, gap=0.2,
                        px_per_m=2600))


if __name__ == "__main__":
    main()
