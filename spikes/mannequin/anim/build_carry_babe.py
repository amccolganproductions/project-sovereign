"""Author `Carry_Babe_Loop.json` — additive placed-arm cradle loop (Babies Epic).

Run with the Anny Python environment (numpy only):
    C:\\Users\\afoot\\Documents\\sovereign-envs\\anny\\Scripts\\python.exe \\
        spikes/mannequin/anim/build_carry_babe.py

Produces `game/public/people/anim/Carry_Babe_Loop.json` in `sovereign-clip-1`
format (`additive: true`, `arms: "placed"`, both L & R arms solved via
`handmade.Author.place_hands` on `out/ship_bake/body_neutral.glb`). Layers
cleanly onto every carriage's standing, walking, and seated clips without
touching legs or root travel.
"""
from __future__ import annotations

import argparse
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
MANNEQUIN = HERE.parent
REPO = MANNEQUIN.parent.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import handmade  # noqa: E402
import p35  # noqa: E402
import rig as rigmod  # noqa: E402

CLIP_NAME = "Carry_Babe_Loop"
DURATION = 4.8
FPS = handmade.FPS
SRC = {"kind": "hand-made", "tool": "spikes/mannequin/anim/build_carry_babe.py"}
NOTE = (
    "additive loop: carrying a swaddled babe in arms across the chest — "
    "left forearm cradles the head/shoulders, right cups underneath, soft rocking sway"
)


def carry_babe_pose(t: float) -> dict:
    """Upper-body cradling pose + gentle soothing side-to-side sway at time `t`."""
    sway = p35.S(1.0 / DURATION, t)
    bob = p35.S(2.0 / DURATION, t, ph=0.4)
    dx = 0.016 * sway
    dy = 0.007 * bob
    # Neutral chest frame: +X = left, +Y = up, +Z = forward (m).
    left = p35.hand(at=(-0.055 + dx, -0.115 + dy, 0.250), palm=(0.12, 0.72, -0.68),
                    fingers=(-0.86, 0.16, -0.48), elbow=(0.90, -0.42, -0.12), rel="chest")
    right = p35.hand(at=(0.035 + dx, -0.165 + dy, 0.248), palm=(-0.10, 0.78, -0.62),
                     fingers=(0.86, 0.18, -0.46), elbow=(-0.88, -0.44, -0.15), rel="chest")
    return {
        "up": p35.up_of(
            spine_lower={"x": 1.0, "z": 1.2 * sway},
            chest={"x": 1.8, "y": 1.6 * sway, "z": 1.8 * sway},
            clavicle={"z": -3.0, "x": 3.5},
            neck={"x": 4.0, "y": 2.5 + 0.8 * sway},
            head={"x": 6.5, "y": 5.0 + 1.2 * sway, "z": 3.2 + 1.0 * sway},
        ),
        "pelvis": (0.003 * sway, 0.0, 0.0), "hands": {"L": left, "R": right}, "w": 1.0,
    }


def _check_clip(au: handmade.Author, rot: np.ndarray, pel: np.ndarray) -> None:
    """Verify loop closure and report neutral forearm/hand cradle midpoint relative to chest."""
    r = au.rig
    idx = r.idx
    # Build full neutral standing pose with this additive placed layer applied on frame 0
    full = np.array([au.stand[j] for j in r.names], dtype=np.float64)
    placed_set = {f"{b}.{s}" for s in "LR" for b in p35.ARM3}
    for k, j in enumerate(r.names):
        if j in placed_set:
            full[k] = rot[0, k]
        else:
            full[k] = rigmod.glb.quat_mul(full[k], rot[0, k])
    _, P = r.fk(full[None])
    P0 = P[0]
    chest = P0[idx["chest"]]
    l_el, l_wr = P0[idx["forearm.L"]], P0[idx["hand.L"]]
    r_el, r_wr = P0[idx["forearm.R"]], P0[idx["hand.R"]]
    mid = 0.5 * (0.5 * (l_el + l_wr) + 0.5 * (r_el + r_wr)) - chest
    # Loop seam delta (frame -1 -> frame 0)
    seam_deg = float(np.degrees(2.0 * np.arccos(np.clip(np.abs(np.sum(rot[0] * rot[-1], axis=-1)), 0.0, 1.0))).max())
    print(f"[carry-babe] neutral chest->cradle_mid={np.round(mid, 3).tolist()} | "
          f"L_wr={np.round(l_wr - chest, 3).tolist()} R_wr={np.round(r_wr - chest, 3).tolist()} | "
          f"seam_step={seam_deg:.2f} deg")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--bake", type=pathlib.Path, default=MANNEQUIN / "out" / "ship_bake",
                    help="Bake folder holding body_neutral.glb and poses.json")
    ap.add_argument("--out", type=pathlib.Path,
                    default=REPO / "game" / "public" / "people" / "anim" / f"{CLIP_NAME}.json")
    args = ap.parse_args()

    au = handmade.Author(bake=args.bake)
    rot, pel, w = p35.bake_layer(au, DURATION, carry_babe_pose, loop=True, sides="LR")
    extra = {
        "note": NOTE,
        "additive": True,
        "arms": "placed",
        "placed": {
            "joints": [f"{b}.{s}" for s in "LR" for b in p35.ARM3],
            "weight": [round(float(x), 4) for x in w],
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    clipio.write(args.out, CLIP_NAME, rot, pel, FPS, True, SRC, extra)
    print(f"[carry-babe] wrote {args.out} ({args.out.stat().st_size} bytes, {rot.shape[0]} frames)")
    _check_clip(au, rot, pel)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
