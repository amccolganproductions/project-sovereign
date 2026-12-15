"""P3.5 -- the round's checks, BY NUMBERS (the emote beats were not rendered
again: the user playtests them in the game).

    python -I anim/p35_check.py           # everything; exit 1 on a failure
    python -I anim/p35_check.py --fast    # the neutral body only for the hand / trunk test

What is checked, on the files p35.py and handmade.py wrote (out/anim/):

 1 COVERAGE  every mood profile of game/src/render/mood.ts MOTION has a
             Mood_<name> with its four numbers; every ListenStyle of
             game/src/render/performance.ts but `still` has a Listen_<Style>.
 2 ENDS      an additive one-shot begins and ends at NO CHANGE (every turned
             joint, the pelvis, the weight of every placed hand): it cannot
             leave a figure bent. An additive loop closes (its seam is no
             bigger a step than its own frames). A whole-body one-shot ends in
             the pose it began in; the lie-down / rise ends meet the lying loop.
 3 RANGES    the size of each additive turn per joint, the whole fold of the
             trunk-and-head chain forward and back, the biggest step from one
             frame to the next (a pop), and for PLACED arms the twist about
             the bone against what rounds one and two accepted (twist.py:
             upper arm to 131 degrees, forearm and hand to 100).
 4 HANDS     every additive layer laid over six holds (standing with free
             arms, standing with held hands, two seats, the prayer kneel,
             lying) exactly as mqClip.ts addLayer lays it, on every baked
             body: how deep any hand or forearm point of the BARE body goes
             into the bare trunk (hips to chest), over what the hold itself
             already does. Clothes are not in it.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import rig as rigmod  # noqa: E402
import twist  # noqa: E402

WT = HERE.parents[2]
OUT = rigmod.OUT
J = rigmod.JOINTS
ARM = [i for i, j in enumerate(J) if j.split(".")[0] in ("upperarm", "forearm", "hand")]
CHAIN = ["spine_lower", "spine_mid", "chest", "neck", "head"]

# degrees: the biggest single additive turn a joint may carry
LIMIT = {"hips": 0.01, "spine_lower": 10, "spine_mid": 10, "chest": 11, "neck": 12, "head": 25, "clavicle": 17,
         "upperarm": 15, "forearm": 65, "hand": 16, "thigh": 0.01, "shin": 0.01, "foot": 0.01, "root": 0.01}
FOLD_FWD, FOLD_BACK = 50.0, 30.0     # the chain's summed bend, degrees (a slump is 44, a stretch 29)
STEP = 10.0                          # degrees a frame: trunk, neck, head, shoulders (a pop of the head is what shows; the flinch is 9.5)
STEP_ARM = 22.0                      # the arm joints: a flinch throws the forearms up 42 degrees in a tenth of a second
TWIST = {"upperarm": 131.0, "forearm": 100.0, "hand": 100.0}
DEPTH = 3.0                          # cm a hand or forearm may go into the bare trunk beyond what the hold does (the trunk's
                                     # slices are taken convex, which fills the hollow between the breasts: it reads high there)
# KNOWN, and looser (6 cm): a layer that FOLDS the trunk forward carries it into hands the hold keeps before the
# belly or at the thighs (the lady's clasped hands, hanging arms); the hands sink into the gown's front. See ANIM.md.
FOLDS = {"Add_Sigh", "Add_Slump", "Add_Weep", "Add_Sob", "Mood_sad", "Mood_afraid", "Mood_flirty", "Mood_shy"}
DEPTH_FOLD = 6.0
# KNOWN (12 cm): a PLACED hand on its way (weight under 0.9) is blended joint by joint from where the hold has it,
# and from a hand lying on the bed that path crosses the chest for a few frames.
DEPTH_TRANSIT = 12.0
# KNOWN, one by one (cm): written down in ANIM.md "Flaws"
KNOWN = {
    ("Pair_Embrace", "*"): 6.0,          # arms closed round a partner who is not there close on a stout body's own bust
    ("Add_Talk", "Rest_Loop"): 7.5,      # the forearm lifted off the bed crosses the stout body's hip
    ("Listen_Clap", "CommonMan_Sit_Idle_Loop"): 4.0,   # seated, the stout body claps with her forearms on her own bust
}

HOLDS = ["CommonMan_Stand_Idle_Loop", "NobleWoman_Stand_Idle_Loop", "NobleWoman_Sit_Idle_Loop", "CommonMan_Sit_Idle_Loop",
         "Kneel_Prayer_Hold_Loop", "Rest_Loop"]


# -- quaternions, [x, y, z, w], vectorised over leading axes -------------------
def qmul(a, b):
    ax, ay, az, aw = np.moveaxis(a, -1, 0)
    bx, by, bz, bw = np.moveaxis(b, -1, 0)
    return np.stack([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz], axis=-1)


def qslerp(a, b, u):
    a, b = np.broadcast_arrays(np.asarray(a, dtype=float), np.asarray(b, dtype=float))
    d = np.sum(a * b, axis=-1, keepdims=True)
    b = np.where(d < 0, -b, b)
    d = np.clip(np.abs(d), 0, 1)
    th = np.arccos(d)
    s = np.sin(th)
    u = np.asarray(u, dtype=float)[..., None] if np.ndim(u) else u
    near = s < 1e-6
    s = np.where(near, 1.0, s)
    out = np.where(near, a + (b - a) * u, (np.sin((1 - u) * th) / s) * a + (np.sin(u * th) / s) * b)
    return out / np.linalg.norm(out, axis=-1, keepdims=True)


def qangle(q):
    return np.degrees(2 * np.arccos(np.clip(np.abs(q[..., 3]), 0, 1)))


def rotvec_x(q):
    """The signed turn about the joint's own x (forward bend +), degrees."""
    s = np.where(q[..., 3:4] < 0, -q, q)
    n = np.linalg.norm(s[..., :3], axis=-1)
    ang = 2 * np.arctan2(n, s[..., 3])
    return np.degrees(np.where(n > 1e-9, ang * s[..., 0] / np.maximum(n, 1e-9), 0.0))


IDENT = np.array([0.0, 0.0, 0.0, 1.0])


# -- 1 coverage ---------------------------------------------------------------
def coverage(index, fails):
    src = (WT / "game" / "src" / "render" / "mood.ts").read_text(encoding="utf-8")
    block = src.split("const MOTION:", 1)[1].split("\n};", 1)[0]
    moods = re.findall(r"^  (\w+):\s*\{", block, flags=re.M)
    for m in moods:
        c = index.get(f"Mood_{m}")
        if not c or not c.get("additive") or set(c.get("mood") or {}) != {"rate", "breath", "breath_rate", "tremble"}:
            fails.append(f"mood `{m}` has no Mood_{m} with its numbers")
    perf = (WT / "game" / "src" / "render" / "performance.ts").read_text(encoding="utf-8")
    styles = re.findall(r"'(\w+)'", re.search(r"export type ListenStyle = ([^;]+);", perf).group(1))
    for s in styles:
        if s != "still" and f"Listen_{s.capitalize()}" not in index:
            fails.append(f"listen style `{s}` has no Listen_{s.capitalize()}")
    print(f"1 COVERAGE  {len(moods)} mood profiles ({', '.join(moods)}); listen styles {', '.join(styles)}")


# -- 2, 3 ends and ranges -------------------------------------------------------
def ends_and_ranges(index, neutral, stand, fails):
    print("2 ENDS / 3 RANGES   clip: biggest turn (joint), chain fold fwd / back, biggest step a frame; placed twist")
    for name, c in index.items():
        doc, rot, pel = clipio.read(OUT / c["file"])
        if not doc.get("additive"):
            continue
        placed = [J.index(j) for j in (doc.get("placed") or {}).get("joints", [])]
        turned = [i for i in range(len(J)) if i not in placed]
        ang = qangle(rot[:, turned])                                   # (F, n)
        loop = doc["loop"]
        w = np.asarray((doc.get("placed") or {}).get("weight", []), dtype=float)
        if not loop:
            for f in (0, -1):
                if ang[f].max() > 0.02 or np.abs(pel[f]).max() > 1e-5 or (len(w) and w[f] > 1e-4):
                    fails.append(f"{name}: frame {f} is not NO CHANGE (turn {ang[f].max():.3f} deg, pelvis {np.abs(pel[f]).max():.5f}, weight {w[f] if len(w) else 0})")
        worst_j, worst = "", 0.0
        for k, i in enumerate(turned):
            a = float(ang[:, k].max())
            lim = LIMIT[J[i].split(".")[0]]
            if a > worst:
                worst_j, worst = J[i], a
            if a > lim + 0.05:
                fails.append(f"{name}: {J[i]} turns {a:.1f} deg (limit {lim})")
        fold = sum(rotvec_x(rot[:, J.index(j)]) for j in CHAIN)
        if fold.max() > FOLD_FWD or fold.min() < -FOLD_BACK:
            fails.append(f"{name}: the trunk-and-head chain folds {fold.min():+.0f}..{fold.max():+.0f} deg")
        nxt = np.roll(rot, -1, axis=0) if loop else rot[1:]
        cur = rot if loop else rot[:-1]
        inv = cur[:, turned] * np.array([-1, -1, -1, 1.0])
        step = qangle(qmul(inv, nxt[:, turned]))
        for k, i in enumerate(turned):
            lim = STEP_ARM if i in ARM else STEP
            if step[:, k].max() > lim:
                fails.append(f"{name}: {J[i]} steps {step[:, k].max():.1f} deg in one frame (limit {lim})")
        if loop and rot.shape[0] > 2:
            seam, inner = float(step[-1].max()), float(step[:-1].max())
            if seam > max(2 * inner, 0.5):
                fails.append(f"{name}: the loop does not close (seam {seam:.2f} deg, frames {inner:.2f})")
            if len(w) and abs(w[-1] - w[0]) > 0.1:
                fails.append(f"{name}: the placed weight jumps at the seam")
        if len(w) > 1 and np.abs(np.diff(w)).max() > 0.2:
            fails.append(f"{name}: the placed weight steps {np.abs(np.diff(w)).max():.2f} in one frame")
        tw = ""
        if placed:
            full = np.tile(stand, (rot.shape[0], 1, 1))
            full[:, turned] = qmul(full[:, turned], rot[:, turned])
            full[:, placed] = rot[:, placed]
            parts = []
            for i in placed:
                t = twist.twist_deg(neutral, full, J[i])
                t = np.abs((t + 180) % 360 - 180)
                on = t[w > 0.05] if len(w) == len(t) else t
                m = float(on.max()) if len(on) else 0.0
                parts.append(f"{J[i]} {m:.0f}")
                if m > TWIST[J[i].split('.')[0]]:
                    fails.append(f"{name}: {J[i]} twists {m:.0f} deg (accepted to {TWIST[J[i].split('.')[0]]:.0f})")
            tw = "  twist " + ", ".join(parts)
        print(f"   {name:18s} {worst:5.1f} ({worst_j:11s}) fold {fold.max():+5.1f} / {fold.min():+5.1f}  step {step.max():4.1f}{tw}")
    # whole-body one-shots: end where they began; the bed clips meet
    for name in ("Recoil", "Stomp", "Kick"):
        _, rot, pel = clipio.read(OUT / f"{name}.json")
        d = float(qangle(qmul(rot[0] * np.array([-1, -1, -1, 1.0]), rot[-1])).max())
        if d > 1.0 or np.abs(pel[0] - pel[-1]).max() > 1e-3:
            fails.append(f"{name}: does not end as it began ({d:.2f} deg)")
        print(f"   {name:18s} ends {d:.2f} deg from its first frame")
    r = {n: clipio.read(OUT / f"{n}.json") for n in ("Rest_Loop", "Rest_Lie_Down", "Rest_Rise")}
    for a, fa, b, fb in (("Rest_Lie_Down", -1, "Rest_Loop", 0), ("Rest_Loop", 0, "Rest_Rise", 0), ("Rest_Rise", -1, "Rest_Lie_Down", 0)):
        d = float(qangle(qmul(r[a][1][fa] * np.array([-1, -1, -1, 1.0]), r[b][1][fb])).max())
        dp = float(np.abs(r[a][2][fa] - r[b][2][fb]).max())
        if d > 1.0 or dp > 2e-3:
            fails.append(f"{a}[{fa}] does not meet {b}[{fb}] ({d:.2f} deg, pelvis {dp:.4f})")
        print(f"   {a}[{fa}] -> {b}[{fb}]: {d:.2f} deg, pelvis {dp:.4f} leg lengths")


# -- 4 hands and the trunk ------------------------------------------------------
class Body:
    def __init__(self, label, rig):
        self.label, self.rig = label, rig
        body = next(p for p in rig.parts if p["name"] == "body")
        jn, w = body["joints"], body["weights"]

        def share(names):
            ids = [rig.idx[n] for n in names]
            return np.where(np.isin(jn, ids), w, 0.0).sum(axis=1)
        trunk = np.where(share(["hips", "spine_lower", "spine_mid", "chest"]) >= 0.6)[0]
        hands = np.where(share(["hand.L", "hand.R", "forearm.L", "forearm.R"]) >= 0.9)[0][::3]
        self.pick = np.concatenate([trunk, hands])
        self.nt = len(trunk)
        self.v, self.jn, self.w = body["positions"][self.pick], jn[self.pick], w[self.pick]

    def points(self, rot, pel):
        """World positions of the picked body points, one pose."""
        R, P = clipio.pose_rig(self.rig, rot[None], pel[None])
        R, P = R[0], P[0]
        M = np.einsum("jab,jcb->jac", R, self.rig.rest_R)
        t = P - np.einsum("jab,jb->ja", M, self.rig.rest_P)
        out = np.zeros_like(self.v)
        for k in range(self.jn.shape[1]):
            jk = self.jn[:, k]
            out += self.w[:, k][:, None] * (np.einsum("vab,vb->va", M[jk], self.v) + t[jk])
        return out[:self.nt], out[self.nt:], P

    def depth(self, rot, pel):
        """cm: how deep the deepest hand / forearm point sits inside the trunk
        (slices across the hips-to-neck line, each a convex outline)."""
        trunk, hands, P = self.points(rot, pel)
        a, b = P[self.rig.idx["hips"]], P[self.rig.idx["neck"]]
        ax = rigmod.unit(b - a)
        e1 = rigmod.unit(np.cross(ax, [0.3, 0.2, 0.9]))
        e2 = np.cross(ax, e1)
        st, sh = (trunk - a) @ ax, (hands - a) @ ax
        tu, hu = np.stack([(trunk - a) @ e1, (trunk - a) @ e2], 1), np.stack([(hands - a) @ e1, (hands - a) @ e2], 1)
        deep = 0.0
        bins = np.floor(sh / 0.025).astype(int)
        for k in np.unique(bins):
            pts = tu[np.abs(st - (k + 0.5) * 0.025) < 0.02]
            if len(pts) < 12:
                continue
            hull = _hull(pts)
            if len(hull) < 3:
                continue
            p = hu[bins == k]
            e = np.roll(hull, -1, axis=0) - hull
            n = np.linalg.norm(e, axis=1)
            d = (e[None, :, 0] * (p[:, None, 1] - hull[None, :, 1]) - e[None, :, 1] * (p[:, None, 0] - hull[None, :, 0])) / n[None]
            inside = d.min(axis=1)
            if inside.max() > deep:
                deep = float(inside.max())
        return 100 * deep


def _hull(p):
    """Convex outline, counter-clockwise (monotone chain)."""
    p = p[np.lexsort((p[:, 1], p[:, 0]))]

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out[:-1]
    return np.array(half(p) + half(p[::-1]))


def lay(base_rot, base_pel, doc, rot, pel, f, arms_free):
    """mqClip.ts addLayer at frame f, weight 1."""
    out = base_rot.copy()
    placed = [J.index(j) for j in (doc.get("placed") or {}).get("joints", [])]
    aw = 1.0 if doc.get("arms") == "small" else arms_free
    for i in range(len(J)):
        if i in placed:
            pw = float(np.clip(doc["placed"]["weight"][f], 0, 1))
            if pw > 0:
                out[i] = qslerp(out[i], rot[f, i], pw)
            continue
        w = aw if i in ARM else 1.0
        if w <= 0:
            continue
        out[i] = qmul(out[i], rot[f, i] if w >= 1 else qslerp(IDENT, rot[f, i], w))
    return out, base_pel + pel[f]


def hands(index, people, fails):
    print(f"4 HANDS     deepest hand / forearm point inside the bare trunk, cm OVER the hold's own: held (worst body) / a placed hand in transit; "
          f"limits {DEPTH} ({DEPTH_FOLD} for the folds; KNOWN cases apart), transit {DEPTH_TRANSIT}")
    bodies = [Body(lab, r) for lab, r in people]
    layers = [(n, *clipio.read(OUT / c["file"])) for n, c in index.items() if c.get("additive")]
    print("   " + " " * 18 + "  ".join(f"{h.replace('_Idle_Loop', '').replace('_Hold_Loop', '')[:14]:>14s}" for h in HOLDS))
    table = {}
    for h in HOLDS:
        hd, hrot, hpel = clipio.read(OUT / f"{h}.json")
        af = (hd.get("carriage") or {}).get("arms_free", hd.get("arms_free", 1))
        base = {b.label: b.depth(hrot[0], hpel[0]) for b in bodies}
        for name, doc, rot, pel in layers:
            n = rot.shape[0]
            frames = sorted(set(range(0, n, max(1, n // 8))))
            pw = (doc.get("placed") or {}).get("weight")
            worst, who, transit = 0.0, "", 0.0
            for b in bodies:
                for f in frames:
                    r2, p2 = lay(hrot[0], hpel[0], doc, rot, pel, f, af)
                    d = b.depth(r2, p2) - base[b.label]
                    if pw is not None and 0.0 < pw[f] < 0.9:
                        transit = max(transit, d)
                    elif d > worst:
                        worst, who = d, b.label
            table.setdefault(name, []).append((worst, who, transit))
            lim = KNOWN.get((name, h), KNOWN.get((name, "*"), DEPTH_FOLD if name in FOLDS else DEPTH))
            if worst > lim:
                fails.append(f"{name} over {h}: a hand {worst:.1f} cm into the trunk beyond the hold ({who}; limit {lim})")
            if transit > DEPTH_TRANSIT:
                fails.append(f"{name} over {h}: a placed hand passes {transit:.1f} cm into the trunk on its way")
    for name, row in table.items():
        print(f"   {name:18s}" + "  ".join(f"{d:4.1f} {w[:6]:6s}/{t:4.1f}" for d, w, t in row))


def main():
    fails = []
    index = {c["name"]: c for c in json.loads((OUT / "index.json").read_text())["clips"]}
    neutral = rigmod.neutral()
    people = [("neutral", neutral)]
    if "--fast" not in sys.argv:
        people += [(s["category"], b) for s, b in rigmod.bodies().values() if s["category"] != "neutral"]
    _, srot, _ = clipio.read(OUT / "Stand_Idle_Loop.json")
    coverage(index, fails)
    ends_and_ranges(index, neutral, srot[0], fails)
    hands(index, people, fails)
    print()
    if fails:
        print(f"{len(fails)} FAILURES")
        print("\n".join("  " + f for f in fails))
        return 1
    print("all clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
