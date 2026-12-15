"""Retarget Universal Animation Library clips onto OUR 21-joint rig, offline:
one clip file then plays on every body with no run-time retargeting.

    python -I anim/retarget.py                 # every clip in CLIPS, both packs
    python -I anim/retarget.py --only Walk_Loop,Idle_Loop
    python -I anim/retarget.py --list          # what each pack holds

(run from spikes/mannequin with the out-of-repo Anny venv; `-I` because the
packs are downloaded data -- they are parsed, never executed).

METHOD (ANIM.md has the long version). For each of our joints j with source
bone b, every frame:

    W_ours_j(t) = W_src_b(t) . K_j        K_j = W_src_b(ref)^T . C_j . W_ours_j(rest)

W = WORLD rotation, ref = the source's `A_TPose` clip. C_j carries our rest
pose onto their reference pose: identity for the trunk, neck, head and
clavicles (both stand upright), and for the limbs the rotation that lines up
OUR anatomical frame at rest with THEIRS in the T-pose (bone direction +
elbow/knee hinge, palm normal, the foot's heading). Local rotations are then
parent^T . child on our own hierarchy. The pelvis track is the midpoint of
their hip sockets divided by their leg length.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import rig as rigmod  # noqa: E402
import ual  # noqa: E402

SRC_ROOT = pathlib.Path(os.environ.get("SOVEREIGN_ANIM_SRC", r"C:\Users\afoot\Documents\sovereign-envs\anim_src"))
PACKS = {
    "UAL1": SRC_ROOT / "x_Universal_Animation_Library[Standard]" / "Universal Animation Library[Standard]" / "Unreal-Godot",
    "UAL2": SRC_ROOT / "x_Universal_Animation_Library_2[Standard]" / "Universal Animation Library 2[Standard]" / "Unreal-Godot",
}

# clip -> (pack, loop, why it is here). Any other clip of either pack can be
# retargeted by naming it in --only (a name with "Loop" in it is taken as a loop);
# the ones listed here are the ones that were LOOKED AT on a contact sheet.
CLIPS = {
    # the brief's list (pack 1)
    "Walk_Loop": ("UAL1", True, "the walk"),
    "Walk_Formal_Loop": ("UAL1", True, "a slower, upright walk: court, procession"),
    "Idle_Loop": ("UAL1", True, "standing"),
    "Idle_Talking_Loop": ("UAL1", True, "standing, talking with the hands"),
    "Sitting_Enter": ("UAL1", False, "sitting down"),
    "Sitting_Idle_Loop": ("UAL1", True, "seated"),
    "Sitting_Talking_Loop": ("UAL1", True, "seated, talking"),
    "Sitting_Exit": ("UAL1", False, "standing up"),
    "Fixing_Kneeling": ("UAL1", False, "candidate kneel (down on a knee, working, up again)"),
    "Interact": ("UAL1", False, "reach out and handle something: a door, a hand-over"),
    # judged useful for a court or a town (pack 1)
    "PickUp_Table": ("UAL1", False, "take a cup or a letter from a table"),
    "Push_Loop": ("UAL1", True, "pushing a cart, a door, a plough"),
    "Death01": ("UAL1", False, "a death: the game kills people"),
    "Sword_Attack": ("UAL1", False, "a blow: duels, executions, the yard"),
    # pack 2 (the coordinator's second list)
    "Consume": ("UAL2", False, "eating and drinking"),
    "Yes": ("UAL2", False, "a nod"),
    "Idle_No_Loop": ("UAL2", True, "a shake of the head"),
    "Idle_FoldArms_Loop": ("UAL2", True, "standing with folded arms"),
    "Walk_Carry_Loop": ("UAL2", True, "walking with a load in both arms"),
    "LayToIdle": ("UAL2", False, "rising from a bed"),
    "Farm_Harvest": ("UAL2", False, "labour: harvesting"),
    "TreeChopping_Loop": ("UAL2", True, "labour: felling, chopping wood"),
    "Sword_Block": ("UAL2", False, "a parry"),
}

TRUNK = ["hips", "spine_lower", "spine_mid", "chest", "neck", "head", "clavicle.L", "clavicle.R"]
LIMBS = [f"{b}.{s}" for s in "LR" for b in ("upperarm", "forearm", "hand", "thigh", "shin", "foot")]


class Retargeter:
    """Everything that is the same for every clip of one pack."""

    def __init__(self, src: ual.Source, neutral: rigmod.Rig, a_pose):
        self.src, self.rig = src, neutral
        _, R, P, _ = src.world(ual.REF_CLIP)
        self.ref_R, self.ref_P = R[0], P[0]
        si = src.idx
        # their leg: thigh + shin + the ankle's height in the reference pose
        self.src_leg = float(np.mean([
            np.linalg.norm(src.rest_t[si[f"calf_{s}"]]) + np.linalg.norm(src.rest_t[si[f"foot_{s}"]])
            + self.ref_P[si[f"foot_{s}"]][1] for s in "lr"]))
        ours = neutral.anatomy(a_pose)
        theirs = self._their_anatomy()
        self.K = {}
        self.C = {}
        for j in rigmod.JOINTS:
            b = si[ual.MAP[j]]
            if j in LIMBS:
                C = rigmod.frame(*theirs[j]) @ rigmod.frame(*ours[j]).T
            else:
                C = np.eye(3)
            self.C[j] = C
            self.K[j] = self.ref_R[b].T @ C @ neutral.rest_R[neutral.idx[j]]

    def _their_anatomy(self):
        """Their anatomical directions in the T-pose. The elbow and knee
        hinges are each bone's local +X (the pack's rig convention; checked
        against the clips' own rotations by `hinge_check`)."""
        src, R, P = self.src, self.ref_R, self.ref_P
        i = src.idx
        out = {}
        x = np.array([1.0, 0.0, 0.0])
        for s in "lr":
            S = s.upper()
            elbow = R[i[f"lowerarm_{s}"]] @ x
            knee = R[i[f"calf_{s}"]] @ x
            hand = P[i[f"hand_{s}"]]
            fingers = rigmod.unit(P[i[f"middle_01_{s}"]] - hand)
            thumbside = P[i[f"index_01_{s}"]] - P[i[f"pinky_01_{s}"]]
            palm = rigmod.unit(np.cross(fingers, thumbside) if s == "l" else np.cross(thumbside, fingers))
            head = P[i[f"ball_{s}"]] - P[i[f"foot_{s}"]]
            head = rigmod.unit(np.array([head[0], 0.0, head[2]]))
            out[f"upperarm.{S}"] = (P[i[f"lowerarm_{s}"]] - P[i[f"upperarm_{s}"]], elbow)
            out[f"forearm.{S}"] = (P[i[f"hand_{s}"]] - P[i[f"lowerarm_{s}"]], palm)
            out[f"hand.{S}"] = (fingers, palm)
            out[f"thigh.{S}"] = (P[i[f"calf_{s}"]] - P[i[f"thigh_{s}"]], knee)
            out[f"shin.{S}"] = (P[i[f"foot_{s}"]] - P[i[f"calf_{s}"]], knee)
            out[f"foot.{S}"] = (head, np.array([0.0, 1.0, 0.0]))
        return out

    def hinge_check(self, clips):
        """Degrees between each hinge's local +X and the axis the clips
        actually turn that joint about, and that axis's share of the motion."""
        ref_q = np.empty((len(self.src.names), 4))
        for j in range(len(self.src.names)):
            p = self.src.parents[j]
            ref_q[j] = rigmod.mats_to_quats(self.ref_R[j] if p < 0 else self.ref_R[p].T @ self.ref_R[j])
        out = {}
        for b in ("lowerarm_l", "lowerarm_r", "calf_l", "calf_r"):
            ax, share = self.src.hinge_local(b, ref_q, clips)
            out[b] = (float(np.degrees(np.arccos(np.clip(ax[0], -1, 1)))), share)
        return out

    def run(self, clip, loop):
        """-> (rot (N, 21, 4), pelvis (N, 3), source world R, P)."""
        src, rig = self.src, self.rig
        _, R, P, _ = src.world(clip)
        n = R.shape[0]
        W = np.empty((n, len(rigmod.JOINTS), 3, 3))
        for jn in rigmod.JOINTS:
            W[:, rig.idx[jn]] = R[:, src.idx[ual.MAP[jn]]] @ self.K[jn]
        # the root stays where the game puts it: the figure's own rest frame
        W[:, rig.idx["root"]] = rig.rest_R[rig.idx["root"]]
        rot = rig.locals_from_world(W)
        sock = 0.5 * (P[:, src.idx["thigh_l"]] + P[:, src.idx["thigh_r"]]) - P[:, src.idx["root"]]
        pelvis = sock / self.src_leg
        if loop:
            # a loop's last key repeats its first: keep one of them
            close = np.degrees(2 * np.arccos(np.clip(np.abs(np.sum(rot[0] * rot[-1], axis=1)), 0, 1))).max()
            if close < 2.0:
                rot, pelvis, R, P = rot[:-1], pelvis[:-1], R[:-1], P[:-1]
        return rot, pelvis, R, P


def direction_errors(rt: Retargeter, rig, rot, pelvis, srcR, srcP):
    """Degrees between each source bone's world direction and ours, per
    frame, after reading the tracks back through OUR forward kinematics."""
    R, P = clipio.pose_rig(rig, rot, pelvis)
    si = rt.src.idx
    out = {}
    for j, c in rigmod.CHILD.items():
        if j not in LIMBS:
            continue
        a = srcP[:, si[ual.MAP[c]]] - srcP[:, si[ual.MAP[j]]]
        b = P[:, rig.idx[c]] - P[:, rig.idx[j]]
        a /= np.linalg.norm(a, axis=1, keepdims=True)
        b /= np.linalg.norm(b, axis=1, keepdims=True)
        out[j] = np.degrees(np.arccos(np.clip(np.sum(a * b, axis=1), -1, 1)))
    # the trunk, neck, head and clavicles carry the source's ROTATION AWAY FROM
    # ITS REFERENCE POSE (their joints sit differently along the spine, so bone
    # directions are not comparable): the angle between the two turns
    for j in TRUNK:
        b = si[ual.MAP[j]]
        Ds = srcR[:, b] @ rt.ref_R[b].T
        Do = R[:, rig.idx[j]] @ rig.rest_R[rig.idx[j]].T
        tr = np.einsum("nij,nij->n", Ds, Do)
        out[j] = np.degrees(np.arccos(np.clip((tr - 1) / 2, -1, 1)))
    return out, R, P


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--out", default=str(rigmod.OUT))
    ap.add_argument("--bake", default=str(rigmod.BAKE))
    args = ap.parse_args()
    out = pathlib.Path(args.out)
    want = [c for c in args.only.split(",") if c] or list(CLIPS)
    table = dict(CLIPS)
    neutral = rigmod.neutral(args.bake)
    a_pose = rigmod.load_poses(args.bake)["a_pose"]
    people = rigmod.bodies(args.bake)
    report = {}
    first_rest = None
    for pack, folder in PACKS.items():
        glb_path = folder / f"{pack}_Standard.glb"
        if not glb_path.exists():
            mine = [c for c in want if table.get(c, (None,))[0] == pack]
            if mine:
                print(f"!! {pack}: {glb_path} not found; skipping {mine}")
            continue
        src = ual.Source(glb_path)
        for c in want:
            if c not in table and c in src.clips:
                table[c] = (pack, "Loop" in c, "")
        mine = [c for c in want if table.get(c, (None,))[0] == pack]
        if not mine and not args.list:
            continue
        if args.list:
            print(pack, sorted(src.clips))
            continue
        rm_path = folder / f"{pack}_Standard_RM.glb"
        rm = ual.Source(rm_path) if rm_path.exists() else None
        rt = Retargeter(src, neutral, a_pose)
        # the hinge check needs clips that work the elbows and knees as hinges (pack 1 has them)
        hc = rt.hinge_check([c for c in ("Walk_Loop", "Jog_Fwd_Loop", "Sitting_Enter") if c in src.clips])             if "Walk_Loop" in src.clips else {}
        if first_rest is None:
            first_rest = (src.names, src.rest_t, src.rest_q)
            same = ""
        else:
            ok = src.names == first_rest[0] and np.allclose(src.rest_t, first_rest[1], atol=1e-5)                 and np.allclose(src.rest_q, first_rest[2], atol=1e-5)
            same = "; skeleton IDENTICAL to the first pack" if ok else "; skeleton DIFFERS from the first pack"
        print(f"{pack}: {len(src.clips)} clips, leg {rt.src_leg:.4f} m (ours, neutral: {neutral.leg:.4f} m)" + same
              + ("; hinge +X vs measured axis: " + ", ".join(f"{b} {d:.1f} deg ({s:.0%})" for b, (d, s) in hc.items()) if hc else ""))
        for clip in mine:
            if clip not in src.clips:
                print(f"!! {clip}: not in {pack}")
                continue
            _, loop, why = table[clip]
            rot, pelvis, sR, sP = rt.run(clip, loop)
            extra = {"note": why} if why else {}
            if rm is not None and clip in rm.clips:
                _, _, rP, _ = rm.world(clip)
                d = (rP[-1, rm.idx["root"]] - rP[0, rm.idx["root"]]) / rt.src_leg
                if np.linalg.norm(d) > 1e-3:
                    # root motion over the whole clip, in leg lengths [x, z]
                    extra["travel"] = [round(float(d[0]), 4), round(float(d[2]), 4)]
            doc = clipio.write(out / f"{clip}.json", clip, rot, pelvis, ual.FPS, loop,
                               {"kind": "borrowed", "pack": pack, "clip": clip, "licence": "CC0 (Quaternius, Universal Animation Library)"},
                               extra)
            # verify from the FILE
            _, rot2, pel2 = clipio.read(out / f"{clip}.json")
            err, R, P = direction_errors(rt, neutral, rot2, pel2, sR, sP)
            limb = max(float(err[j].max()) for j in err if j in LIMBS)
            trunk = max(float(err[j].max()) for j in err if j not in LIMBS)
            low = neutral.lowest(R, P)
            rec = {"frames": doc["frames"], "loop": loop, "limb_dir_err_deg_max": round(limb, 3),
                   "trunk_turn_err_deg_max": round(trunk, 3),
                   "sole_lowest_cm_neutral": [round(float(low.min()) * 100, 1), round(float(low.max()) * 100, 1)],
                   "travel": extra.get("travel")}
            # the same file on every baked body
            worst = 0.0
            soles = {}
            for cid, (soul, body) in people.items():
                e, bR, bP = direction_errors(rt, body, rot2, pel2, sR, sP)
                worst = max(worst, max(float(e[j].max()) for j in e if j in LIMBS))
                lo = body.lowest(bR, bP)
                soles[soul["category"]] = [round(float(lo.min()) * 100, 1), round(float(lo.max()) * 100, 1)]
            rec["limb_dir_err_deg_max_all_bodies"] = round(worst, 2)
            rec["sole_lowest_cm_by_body"] = soles
            report[clip] = rec
            print(f"  {clip:22s} {doc['frames']:4d} f {'loop' if loop else 'once'}  limb dir err {limb:.3f} deg (bodies {worst:.1f}), "
                  f"trunk turn err {trunk:.3f}; lowest sole {rec['sole_lowest_cm_neutral']} cm; travel {extra.get('travel')}")
    if not args.list:
        prev = {}
        rp = out / "_retarget_report.json"
        if rp.exists():
            prev = json.loads(rp.read_text())
        prev.update(report)
        rp.write_text(json.dumps(prev, indent=1))
        clipio.write_index(out)


if __name__ == "__main__":
    main()
