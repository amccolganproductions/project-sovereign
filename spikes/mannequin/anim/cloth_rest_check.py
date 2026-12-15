"""The rest shape did not move: two wardrobe bakes compared, file by file.

    python -I anim/cloth_rest_check.py [before_dir] [after_dir]

(defaults: out/ship_wardrobe_before, out/ship_wardrobe). For every
dressed_<cid>.glb in both: each primitive's POSITION, NORMAL, COLOR_0 and
indices must be the same to the last bit; JOINTS_0 / WEIGHTS_0 may differ only
on cloth handed to the helper joints (garments/motion.py), and there the
weights must be the old ones under a new joint index. Also skins each AFTER
file at its bind pose with the helpers left alone and reports how far any
vertex moved (it must be nothing). Exit 1 on any difference.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import glb  # noqa: E402

OUT = HERE.parent / "out"


def dense(j, w, n):
    W = np.zeros((len(j), n))
    np.add.at(W, (np.repeat(np.arange(len(j)), 4), j.ravel()), w.ravel())
    return W


def main():
    a_dir = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "ship_wardrobe_before"
    b_dir = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else OUT / "ship_wardrobe"
    bad = 0
    tot_v = tot_moved = 0
    for pa in sorted(a_dir.glob("dressed_*.glb")):
        pb = b_dir / pa.name
        if not pb.exists():
            print("MISSING", pb)
            bad += 1
            continue
        ja, A, sa = glb.load_parts(pa)
        jb, B, sb = glb.load_parts(pb)
        na, nb = len(sa["names"]), len(sb["names"])
        line = [f"{pa.stem[8:20]:12s} joints {na} -> {nb} {sb['names'][na:]}"]
        if sb["names"][:na] != sa["names"] or sb["parents"][:na] != sa["parents"]:
            print("BODY JOINTS CHANGED", pa.name)
            bad += 1
        if len(A) != len(B):
            print("PRIMITIVE COUNT", pa.name, len(A), len(B))
            bad += 1
            continue
        # helper -> the body joint it stands in for (its parent)
        back = {k: sb["parents"][k] for k in range(na, nb)}
        cloak = sb["names"].index("cloak") if "cloak" in sb["names"] else -1
        worlds = glb.pose_worlds(sb)
        for x, y in zip(A, B):
            same = x["name"] == y["name"]
            for key in ("positions", "normals", "colors", "indices"):
                same &= x[key].shape == y[key].shape and np.array_equal(x[key], y[key])
            if not same:
                print(f"  SHAPE CHANGED  {pa.name} / {x['name']}")
                bad += 1
                continue
            tot_v += len(x["positions"])
            if x["name"] == "body":
                if not (np.array_equal(x["joints"], y["joints"]) and np.array_equal(x["weights"], y["weights"])):
                    print(f"  BODY SKIN CHANGED  {pa.name}")
                    bad += 1
                continue
            Wa, Wb = dense(x["joints"], x["weights"], nb), dense(y["joints"], y["weights"], nb)
            moved = (np.abs(Wa - Wb).max(1) > 1e-6)
            if moved.any():
                # fold the helpers back onto their parents: must give the old weights,
                # except a cloak (it also takes the seat's share of the hips)
                Wf = Wb.copy()
                for h, p in back.items():
                    Wf[:, p] += Wf[:, h]
                    Wf[:, h] = 0
                if cloak >= 0 and Wb[:, cloak].any():
                    legs = [sb["names"].index(n) for n in ("thigh.L", "thigh.R", "shin.L", "shin.R")]
                    hips = sb["names"].index("hips")
                    err = np.abs((Wf[:, hips] - Wa[:, hips]) - Wa[:, legs].sum(1)).max()
                    note = f"cloak: legs+seat -> cloak (sum err {err:.1e})"
                else:
                    err = np.abs(Wf - Wa).max()
                    note = f"legs -> skirt helpers (max weight err {err:.1e})"
                if err > 2e-4:
                    print(f"  WEIGHTS NOT A RENAME  {pa.name} / {x['name']}: {err}")
                    bad += 1
                tot_moved += int(moved.sum())
                line.append(f"    {y['name']:34s} {int(moved.sum()):5d} of {len(moved):5d} vertices re-jointed; {note}")
            # the bind pose skinned through the AFTER skin: nothing may move
            P, _ = glb.skin_part(y, sb, worlds)
            d = np.abs(P - y["positions"]).max()
            if d > 1e-6:
                print(f"  BIND POSE MOVES  {pa.name} / {x['name']}: {d * 1000:.4f} mm")
                bad += 1
        cl = jb.get("extras", {}).get("cloth")
        line.append(f"    extras.cloth = {cl}")
        print("\n".join(line))
    print(f"{tot_v} vertices compared: positions, normals, colours and faces "
          + ("IDENTICAL" if not bad else f"-- {bad} DIFFERENCES") + f"; {tot_moved} vertices re-jointed")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
