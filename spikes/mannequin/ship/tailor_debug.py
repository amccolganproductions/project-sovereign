"""Lane T diagnostic: which fitting step folds the cloth at the front armpit.

    python ship/tailor_debug.py <garment> [param=value ...] [--body cid]

Runs fit.fit's steps one by one on a garment alone (no lower layers) and
reports, after each, the faces turned more than 90 degrees from the authored
shape (flips) within 12 cm of either armpit, and how far the step moved them.
"""
from __future__ import annotations

import os
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
SPIKE = HERE.parent
os.environ.setdefault("MANNEQUIN_OUT", str(SPIKE / "out" / "ship_bake"))
os.environ.setdefault("MANNEQUIN_RAYS", "warp")
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import dress_wardrobe as dw  # noqa: E402
from garments import base, tailor  # noqa: E402
from garments import fit as gfit  # noqa: E402


def fn(V, F):
    n = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-15)


def report(tag, P, b, body, n0, near):
    F = b["faces"]
    c = (fn(P, F) * n0).sum(1)
    bad = (c < 0) & near
    worse = (c < 0.5) & near
    S = body.joint("upperarm.L")
    C = P[F[bad]].mean(1)
    C = C[C[:, 0] > 0] - S
    where = " ".join(f"({c[0]*100:.0f},{c[1]*100:.0f},{c[2]*100:.0f})" for c in C[:6])
    print(f"  {tag:14s} flips {bad.sum():4d}   >60deg {worse.sum():4d}   L at {where}", flush=True)
    return bad


def main():
    a = sys.argv[1:]
    gid = a[0]
    params = dict(x.split("=") for x in a[1:] if "=" in x)
    cid = a[a.index("--body") + 1] if "--body" in a else "neutral"
    bodies = base.load_bodies()
    neutral, body = bodies["neutral"], bodies[cid]
    b = dw.binding(gid, params, neutral)
    F = b["faces"]
    n0 = fn(b["neutral_V"], F)
    C = b["neutral_V"][F].mean(1)
    near = np.zeros(len(F), bool)
    for s in ("L", "R"):
        S = neutral.joint(f"upperarm.{s}")
        near |= np.linalg.norm(C - (S - [0, 0.07, 0]), axis=1) < 0.12
    P = base.apply_binding(b, body, neutral)
    report("binding", P, b, body, n0, near)
    P = gfit.post_smooth(P, b, body.smooth_scale)
    report("post_smooth", P, b, body, n0, near)
    P = gfit.tension(P, b, body=body)
    report("tension", P, b, body, n0, near)
    from garments import REGISTRY
    mod = REGISTRY[gid]
    if getattr(mod, "HANG", True):
        c = getattr(mod, "cinch", None)
        P = gfit.hang(P, b, body, c(body) if c else None, gathers=getattr(mod, "GATHERS", None))
        report("hang", P, b, body, n0, near)
    P = gfit.shoulder_rest(P, b, body)
    report("shoulder_rest", P, b, body, n0, near)
    P = gfit.sleeve_fall(P, b, body)
    report("sleeve_fall", P, b, body, n0, near)
    P = gfit.seam_groove(P, b, body)
    report("seam_groove", P, b, body, n0, near)
    surf = b["mode"] == 0
    P = gfit.skin_clear(P, b, body)
    report("skin_clear", P, b, body, n0, near)
    if not getattr(mod, "HANG", True):
        from garments import wkit
        # hang_torso's sub-steps
        F_ = b["faces"]
        arm_j = [body.J[n] for n in gfit.ARM_JOINTS]
        armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
        rim = b["rim_src"] >= 0
        pinned = rim.copy()
        pinned[b["rim_src"][rim]] = True
        for l in base.boundary_loops(F_):
            pinned[l] = True
        pinned |= np.asarray(b.get("trim", np.zeros(len(P))), float) > 0.5
        used = np.zeros(len(P), bool)
        used[F_.ravel()] = True
        torso = (b["zone"] == base.Z_BODICE) & (b["mode"] == 0) & used
        y_top = body.joint("upperarm.L")[1] - 0.02
        w = (1 - base.smoothstep(0.12, 0.3, armw)) * base.smoothstep(y_top + 0.05, y_top - 0.03, P[:, 1])
        w = np.where(torso & ~pinned, w, 0.0) * gfit.arm_fade(P, body)
        S_ = base.laplacian_smooth(P, F_, w, iters=body.iters(wkit.CALM_ITERS))
        report("  calm", S_, b, body, n0, near)
        c = getattr(mod, "cinch", None)
        Q_ = gfit.hang(S_, b, body, c(body) if c else None, gathers=getattr(mod, "GATHERS", None))
        report("  hang1", Q_, b, body, n0, near)
        report("  clear(P)", wkit.clear_under(P, b, body, []), b, body, n0, near)
        P = wkit.hang_torso(P, b, body, [])
        report("hang_torso", P, b, body, n0, near)
    P2 = gfit.arm_wall(P, b, body)
    bad = report("arm_wall", P2, b, body, n0, near)
    d = np.linalg.norm(P2 - P, axis=1)
    print(f"  arm_wall moved {(d > 1e-4).sum()} vertices, max {d.max()*100:.1f} cm")
    S = body.joint("upperarm.L")
    big = np.nonzero((d > 0.02) & (P[:, 0] > 0))[0]
    from garments import REGISTRY as R_
    arm_j = [body.J[n] for n in gfit.ARM_JOINTS]
    armw = (b["weights"] * np.isin(b["joints"], arm_j)).sum(1)
    for i in big[np.argsort(-d[big])][:12]:
        r = (P[i] - S) * 100
        m = (P2[i] - P[i]) * 100
        print(f"    v{i}: at ({r[0]:5.1f},{r[1]:5.1f},{r[2]:5.1f}) cm from L shoulder, armw {armw[i]:.2f}, "
              f"moved ({m[0]:5.1f},{m[1]:5.1f},{m[2]:5.1f})")
    # the moves by height band
    for y0 in np.arange(-0.04, -0.40, -0.04):
        k = (P[:, 0] > 0) & (P[:, 1] - S[1] < y0 + 0.04) & (P[:, 1] - S[1] >= y0) & (d > 1e-4)
        if k.any():
            print(f"    y {y0*100:5.0f}..{(y0+0.04)*100:4.0f}: n {k.sum():3d}  max {d[k].max()*100:4.1f}  mean {d[k].mean()*100:4.1f}")
    np.savez(SPIKE / "out" / "ship_tailor" / f"debug_{gid}.npz", P=P2, F=F, bad=bad)


if __name__ == "__main__":
    main()
