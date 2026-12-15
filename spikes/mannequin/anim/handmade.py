"""Hand-made clips for what the borrowed packs lack: a BOW, a CURTSEY, the two
KNEELS (the PRAYER kneel on both knees, the everyday one; the OATH kneel on
one knee, for ceremony), a quiet standing idle, and (if asked) mood idles.

    python anim/handmade.py                 # writes every clip in CLIPS to out/anim/
    python anim/handmade.py Bow Curtsey     # some of them

Authored as KEYED POSES on our own rig, eased between keys. A key says:

    up      upper-body joints as degrees about the joint's own axes, exactly
            like game/src/dev/mannequinview/mqPose.ts (the axis table is in
            CONTRACT.md): on the standing pose by default, or on the bake's
            `arms_down` table with ("abs", [...]) -- which is how mqPose's bow
            and kneel are written, so their numbers carry straight over
    hips    the same for the hips joint (the whole figure tips)
    pelvis  where the hip sockets' midpoint goes, metres from standing
            (x left, y up, z forward) on the neutral body
    feet    per foot: dx/dz of the ankle from standing, lift of the sole off
            the floor, yaw, pitch (toes down), and a knee hint
    hands   per hand: where the WRIST goes and how the palm faces -- the arm
            is then solved (Author.place_hands), for hands that must BE
            somewhere (together before the chest, on the heart, at the skirt)

The legs are NOT keyed as angles: every frame the thigh and shin are solved
(two-bone IK) from the pelvis to where the foot is, so a planted foot stays
planted while the body moves over it. The solve is on the neutral body; other
bodies get the same rotations (their feet land within a centimetre or two --
`check` prints it).
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import rig as rigmod  # noqa: E402

glb = rigmod.glb
FPS = 30.0
AX = {"x": (1.0, 0, 0), "y": (0, 1.0, 0), "z": (0, 0, 1.0)}
UPPER = ["spine_lower", "spine_mid", "chest", "neck", "head",
         "clavicle.L", "upperarm.L", "forearm.L", "hand.L",
         "clavicle.R", "upperarm.R", "forearm.R", "hand.R"]


def turn(q, deltas):
    for a, deg in deltas or []:
        q = glb.quat_mul(q, glb.axis_angle_quat(AX[a], deg))
    return q


def both(d):
    """{'upperarm': [...]} -> the .L entry as given and the .R entry mirrored
    (X is the same motion on both sides; Y and Z are mirrored). mqPose.both."""
    out = {}
    for j, v in d.items():
        if j.endswith(".L") or j.endswith(".R") or j in UPPER:
            out[j] = v
            continue
        tag, lst = (v[0], v[1]) if isinstance(v, tuple) and v and v[0] == "abs" else (None, v)
        mir = [(a, x if a == "x" else -x) for a, x in lst]
        out[f"{j}.L"] = ("abs", lst) if tag else lst
        out[f"{j}.R"] = ("abs", mir) if tag else mir
    return out


def rot_x(deg):
    c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_y(deg):
    c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def smooth(u):
    return u * u * (3 - 2 * u)


EASE = {
    "smooth": smooth,
    "linear": lambda u: u,
    "in": lambda u: u * u,                       # starts slowly (a fall, a sink)
    "out": lambda u: 1 - (1 - u) * (1 - u),      # arrives gently
}

# The arms of the standing pose: hanging quietly at the sides, the palms to
# the thighs, a soft elbow (wrist from the hip sockets' midpoint, metres on the
# neutral). Round one stood with the forearms turned palm-forward and the hands
# held off the body: "ready", not at rest.
STAND_HANDS = {
    "L": {"at": (0.262, -0.026, 0.030), "rel": "pelvis", "palm": (-1, 0, 0.12), "fingers": (0.04, -1, 0.14), "elbow": (0.25, 0, -1)},
    "R": {"at": (-0.262, -0.026, 0.030), "rel": "pelvis", "palm": (1, 0, 0.12), "fingers": (-0.04, -1, 0.14), "elbow": (-0.25, 0, -1)},
}

FOOT0 = dict(dx=0.0, dz=0.0, lift=0.0, yaw=0.0, pitch=0.0, knee=(0.0, 0.0, 1.0), hop=0.0)


class Author:
    def __init__(self, bake=rigmod.BAKE):
        self.rig = r = rigmod.neutral(bake)
        self.tables = rigmod.load_poses(bake)
        self.anat = r.anatomy(self.tables["a_pose"])
        i = r.idx
        rest = {n: r.rest_q[i[n]] for n in r.names}
        arms_down = {**rest, **{k: np.array(v) for k, v in self.tables["arms_down"].items()}}
        self.arms_down = arms_down
        # the standing pose: mqPose.ts `stand` (arms relaxed a little closer in)
        stand = dict(arms_down)
        for j, d in both({"head": [("x", -2)], "upperarm": [("z", -10), ("x", 3)],
                          "forearm": [("x", 9), ("y", -35)], "hand": [("x", 4)]}).items():
            stand[j] = turn(arms_down[j], d)
        self.stand = stand
        self.sole = {s: r.sole_local(s) for s in "LR"}
        self.ankle0 = {s: r.rest_P[i[f"foot.{s}"]].copy() for s in "LR"}
        self.foot0 = {s: r.rest_R[i[f"foot.{s}"]].copy() for s in "LR"}
        self.l1 = {s: float(np.linalg.norm(r.local_t[i[f"shin.{s}"]])) for s in "LR"}
        self.l2 = {s: float(np.linalg.norm(r.local_t[i[f"foot.{s}"]])) for s in "LR"}
        self.frame0 = {j: rigmod.frame(*self.anat[j]) for j in self.anat}
        self.place_hands(self.stand, r.rest_q[i["hips"]], np.zeros(3), STAND_HANDS)

    # -- one key -> the numbers that are interpolated --------------------------
    def expand(self, key):
        up = {}
        spec = both(key.get("up", {}))
        for j in UPPER:
            v = spec.get(j)
            if isinstance(v, tuple) and v and v[0] == "abs":
                up[j] = turn(self.arms_down[j], v[1])
            else:
                up[j] = turn(self.stand[j], v)
        hips = turn(self.rig.rest_q[self.rig.idx["hips"]], key.get("hips"))
        feet = {s: {**FOOT0, **key.get("feet", {}).get(s, {})} for s in "LR"}
        pelvis = np.array(key.get("pelvis", (0, 0, 0)), dtype=float)
        if key.get("hands"):
            self.place_hands(up, hips, pelvis, key["hands"])
        return dict(t=key.get("t", 0.0), up=up, hips=hips, pelvis=pelvis,
                    feet=feet, ease=key.get("ease", "smooth"))

    # -- one frame --------------------------------------------------------------
    def _trunk(self, up, hips_q, sock_mid):
        """World rotations of the hips and the upper body, and where the hips joint is."""
        r = self.rig
        i = r.idx
        W = np.empty((len(r.names), 3, 3))
        W[i["root"]] = np.eye(3)
        Rh = glb.quat_to_mat(hips_q)
        W[i["hips"]] = Rh
        for j in UPPER:
            W[i[j]] = W[r.parents[i[j]]] @ glb.quat_to_mat(up[j])
        return W, sock_mid - Rh @ r.socket_local

    def _leg(self, W, s, H, A, Wf, knee):
        """Two-bone solve of one leg: hip socket H, ankle A, the foot's world
        rotation Wf, the knee pushed toward `knee`. Fills W; returns a warning."""
        r = self.rig
        i = r.idx
        warn = None
        l1, l2 = self.l1[s], self.l2[s]
        v = A - H
        D = float(np.linalg.norm(v))
        reach = l1 + l2 - 1e-4
        if D > reach:
            warn = f"foot.{s} out of reach by {100 * (D - reach):.1f} cm"
            A = H + v * (reach / D)
            v = A - H
            D = reach
        u = v / D
        n = rigmod.unit(np.cross(np.asarray(knee, dtype=float), u))
        w = np.cross(u, n)
        along = (l1 * l1 - l2 * l2 + D * D) / (2 * D)
        h = np.sqrt(max(l1 * l1 - along * along, 0.0))
        K = H + along * u + h * w
        W[i[f"thigh.{s}"]] = rigmod.frame(K - H, n) @ self.frame0[f"thigh.{s}"].T @ r.rest_R[i[f"thigh.{s}"]]
        W[i[f"shin.{s}"]] = rigmod.frame(A - K, n) @ self.frame0[f"shin.{s}"].T @ r.rest_R[i[f"shin.{s}"]]
        W[i[f"foot.{s}"]] = Wf
        return warn

    def solve(self, up, hips_q, pelvis, feet):
        r = self.rig
        i = r.idx
        sock_mid = r.socket_rest + pelvis
        W, hips_pos = self._trunk(up, hips_q, sock_mid)
        Rh = W[i["hips"]]
        warn = None
        for s in "LR":
            f = feet[s]
            H = hips_pos + Rh @ r.local_t[i[f"thigh.{s}"]]
            Wf = rot_y(f["yaw"]) @ rot_x(f["pitch"]) @ self.foot0[s]
            low = float((self.sole[s] @ Wf.T)[:, 1].min())
            A = np.array([self.ankle0[s][0] + f["dx"], f["lift"] - low, self.ankle0[s][2] + f["dz"]])
            warn = self._leg(W, s, H, A, Wf, f["knee"]) or warn
        return W, sock_mid, warn

    def solve_abs(self, up, hips_q, sock_mid, feet):
        """As solve(), with the feet given outright: {side: (ankle position,
        foot world rotation, knee hint)} and the socket midpoint in metres
        (carriage.py: a borrowed walk re-solved with another stride)."""
        r = self.rig
        i = r.idx
        W, hips_pos = self._trunk(up, hips_q, np.asarray(sock_mid, dtype=float))
        warn = None
        for s in "LR":
            A, Wf, knee = feet[s]
            H = hips_pos + W[i["hips"]] @ r.local_t[i[f"thigh.{s}"]]
            warn = self._leg(W, s, H, np.asarray(A, dtype=float), Wf, knee) or warn
        return W, warn

    # -- hands PLACED, not keyed as angles ---------------------------------------
    def place_hands(self, up, hips_q, pelvis, hands):
        """Arm IK for a key: {side: {at, rel, palm, fingers, elbow}} -> the
        upper arm's, forearm's and hand's local quaternions, written into `up`.

        at       where the WRIST goes, metres (x left, y up, z forward) from
                 the anchor `rel`: "pelvis" (the hip sockets' midpoint, turning
                 with the hips), "chest" / "head" (that joint, turning with it)
                 or "floor" (the figure's root)
        palm     the way the palm faces;  fingers  the way they point (default:
                 on along the forearm);  elbow  the side the elbow is pushed to
        All in the figure's frame at rest, carried by the anchor's turn."""
        r = self.rig
        i = r.idx
        W, hips_pos = self._trunk(up, hips_q, r.socket_rest + pelvis)
        P = {"hips": hips_pos}
        for j in UPPER:
            pj = r.names[r.parents[i[j]]]
            if pj in P:
                P[j] = P[pj] + W[i[pj]] @ r.local_t[i[j]]
        for s, spec in hands.items():
            rel = spec.get("rel", "pelvis")
            if rel == "floor":
                base, turn_ = np.zeros(3), np.eye(3)
            elif rel == "pelvis":
                base, turn_ = r.socket_rest + pelvis, W[i["hips"]] @ r.rest_R[i["hips"]].T
            else:
                base, turn_ = P[rel], W[i[rel]] @ r.rest_R[i[rel]].T
            T = base + turn_ @ np.asarray(spec["at"], dtype=float)
            palm = turn_ @ rigmod.unit(spec["palm"])
            hint = turn_ @ rigmod.unit(spec.get("elbow", (1.0 if s == "L" else -1.0, -0.4, -0.6)))
            ua, fa, ha = f"upperarm.{s}", f"forearm.{s}", f"hand.{s}"
            S = P[ua]
            la = float(np.linalg.norm(r.local_t[i[fa]]))
            lb = float(np.linalg.norm(r.local_t[i[ha]]))
            v = T - S
            D = float(np.clip(np.linalg.norm(v), abs(la - lb) + 1e-3, la + lb - 1e-3))
            u = rigmod.unit(v)
            n = rigmod.unit(np.cross(hint, u))
            w = np.cross(u, n)
            along = (la * la - lb * lb + D * D) / (2 * D)
            h = np.sqrt(max(la * la - along * along, 0.0))
            E = S + along * u + h * w
            Wr = S + D * u
            fingers = turn_ @ rigmod.unit(spec["fingers"]) if "fingers" in spec else Wr - E
            Wu = rigmod.frame(E - S, n) @ self.frame0[ua].T @ r.rest_R[i[ua]]
            Wf = rigmod.frame(Wr - E, palm) @ self.frame0[fa].T @ r.rest_R[i[fa]]
            Wh = rigmod.frame(fingers, palm) @ self.frame0[ha].T @ r.rest_R[i[ha]]
            up[ua] = glb.mat_to_quat(W[i[f"clavicle.{s}"]].T @ Wu)
            up[fa] = glb.mat_to_quat(Wu.T @ Wf)
            up[ha] = glb.mat_to_quat(Wf.T @ Wh)
        return up

    # -- keys -> tracks ---------------------------------------------------------
    def bake(self, keys, loop=False):
        ks = [self.expand(k) for k in keys]
        dur = ks[-1]["t"]
        n = int(round(dur * FPS)) + (0 if loop else 1)
        Ws, pel = [], []
        warns = set()
        for f in range(n):
            t = f / FPS
            b = max(k for k in range(len(ks)) if ks[k]["t"] <= t + 1e-9)
            a, b2 = ks[b], ks[min(b + 1, len(ks) - 1)]
            span = b2["t"] - a["t"]
            lin = 0.0 if span <= 0 else (t - a["t"]) / span
            u = EASE[b2["ease"]](lin)
            up = {j: _slerp(a["up"][j], b2["up"][j], u) for j in UPPER}
            hips = _slerp(a["hips"], b2["hips"], u)
            pelvis = a["pelvis"] + (b2["pelvis"] - a["pelvis"]) * u
            feet = {}
            for s in "LR":
                fa, fb = a["feet"][s], b2["feet"][s]
                ft = {k: fa[k] + (fb[k] - fa[k]) * u for k in ("dx", "dz", "lift", "yaw", "pitch")}
                ft["knee"] = np.asarray(fa["knee"], dtype=float) + (np.asarray(fb["knee"], dtype=float) - np.asarray(fa["knee"], dtype=float)) * u
                # a stepping foot clears the floor on the way (the key it is going TO says how high)
                ft["lift"] += fb["hop"] * np.sin(np.pi * lin)
                feet[s] = ft
            W, sock, warn = self.solve(up, hips, pelvis, feet)
            if warn:
                warns.add(warn)
            Ws.append(W)
            pel.append(sock / self.rig.leg)
        rot = self.rig.locals_from_world(np.stack(Ws))
        return rot, np.stack(pel), sorted(warns)

    def fit_pelvis_y(self, key, joints, lo=-0.7, hi=0.0, target=0.0):
        """The pelvis height (key['pelvis'][1]) at which the lowest point of
        these joints' vertices just touches the floor (a knee on the ground)."""
        def lowest(y):
            k = dict(key)
            p = list(key.get("pelvis", (0, 0, 0)))
            p[1] = y
            k["pelvis"] = tuple(p)
            e = self.expand(k)
            W, sock, _ = self.solve(e["up"], e["hips"], e["pelvis"], e["feet"])
            rot = self.rig.locals_from_world(W[None])
            R, P = clipio.pose_rig(self.rig, rot, (sock / self.rig.leg)[None])
            return float(self.rig.lowest(R, P, joints)[0])
        for _ in range(40):
            mid = 0.5 * (lo + hi)
            if lowest(mid) > target:
                hi = mid
            else:
                lo = mid
        return 0.5 * (lo + hi)


def _slerp(a, b, u):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    d = float(np.dot(a, b))
    if d < 0:
        b, d = -b, -d
    if d > 0.9995:
        q = a + (b - a) * u
    else:
        th = np.arccos(d)
        q = (np.sin((1 - u) * th) * a + np.sin(u * th) * b) / np.sin(th)
    return q / np.linalg.norm(q)


# ---------------------------------------------------------------------------
# the clips
# ---------------------------------------------------------------------------
# The right hand laid on the breast, over the heart: PLACED (the wrist from the
# chest joint -- which sits at the base of the ribs, so the breast is BELOW
# it -- the palm to the body, the fingers up and across). Keyed as angles in
# round one, it hung a hand's breadth in front of a deep chest.
HAND_ON_HEART = {"R": {"at": (-0.030, -0.065, 0.212), "rel": "chest", "palm": (0.1, -0.1, -1), "fingers": (0.93, 0.36, -0.05),
                       "elbow": (-0.6, -1, -0.2)}}


def bow(au):
    """A courtly bow: the body inclines from the HIPS with the back kept long
    (not curled over), the hips going back as the trunk comes forward, the
    right hand on the breast, the left arm hanging plumb, the eyes lowered;
    held, then up."""
    down = {
        "hands": HAND_ON_HEART,
        "up": {"spine_lower": [("x", 7)], "spine_mid": [("x", 3)], "chest": [("x", 0)], "neck": [("x", 2)], "head": [("x", 7)],
               # the left arm HANGS as the trunk tips (swung forward on the trunk, so it stays near plumb)
               "upperarm.L": ("abs", [("x", 28), ("z", 4)]), "forearm.L": ("abs", [("x", 8)])},
        "hips": [("x", 21)],
        "pelvis": (0, -0.012, -0.105),
    }
    half = {
        "hands": HAND_ON_HEART,
        "up": {"spine_lower": [("x", 2)], "head": [("x", 2)],
               "upperarm.L": ("abs", [("x", 9), ("z", 3)]), "forearm.L": ("abs", [("x", 8)])},
        "hips": [("x", 6)],
        "pelvis": (0, -0.004, -0.03),
    }
    return [
        {"t": 0.0},
        {"t": 0.5, **half, "ease": "in"},
        {"t": 1.05, **down, "ease": "out"},
        {"t": 1.6, **down, "up": {**down["up"], "head": [("x", 9)]}},
        {"t": 2.15, **half, "ease": "in"},
        {"t": 2.6, "ease": "out"},
    ], False


def curtsey(au):
    """A curtsey: the right foot drawn back behind the left on its toes, both
    knees bending outward, the body sinking STRAIGHT down with the back
    upright, the head inclined, the hands lightly at the skirt; held a moment,
    then up and the foot brought home."""
    skirt = {s_: {"at": (sx * 0.315, 0.0, 0.05), "rel": "pelvis", "palm": (-sx, 0, -0.2), "fingers": (sx * 0.25, -1, 0.1), "elbow": (sx * 0.4, 0, -1)}
             for s_, sx in (("L", 1.0), ("R", -1.0))}
    back = {"dx": 0.11, "dz": -0.25, "pitch": 30, "yaw": -14, "knee": (-0.45, 0, 1.0)}
    step = {
        "up": {"head": [("x", 3)]}, "hands": skirt,
        "pelvis": (0.015, -0.015, -0.015),
        "feet": {"R": {**back, "hop": 0.035}, "L": {"knee": (0.25, 0, 1.0)}},
    }
    dip = {
        "up": {"chest": [("x", -1)], "neck": [("x", 4)], "head": [("x", 10)]}, "hands": skirt,
        "pelvis": (0.02, -0.11, -0.03),
        "feet": {"R": back, "L": {"knee": (0.45, 0, 1.0)}},
    }
    return [
        {"t": 0.0},
        {"t": 0.55, **step},
        {"t": 1.15, **dip},
        {"t": 1.6, **dip},
        {"t": 2.15, **step, "feet": {"R": back, "L": {"knee": (0.25, 0, 1.0)}}},
        {"t": 2.7, "feet": {"R": {"hop": 0.035}}},
    ], False


def _kneel_pose(au):
    """THE OATH KNEEL (ceremony: an oath, a knighting, homage). On the right
    knee: the left foot planted, the right shin along the floor behind, the
    trunk ERECT and the chest open, the head only a little inclined (a nod laid
    over it bows it), the left forearm on the raised knee, the right hand on
    the heart -- that arm touches nothing else, so it is free to be raised
    (Kneel_Oath_Swear). The pelvis height is solved so the knee just rests on
    the floor."""
    key = {
        "up": {"spine_lower": [("x", 1)], "chest": [("x", -3)], "clavicle": [("x", -3)], "neck": [("x", 3)], "head": [("x", 5)],
               "upperarm.L": ("abs", [("x", 27), ("z", -3)]), "forearm.L": ("abs", [("x", 10), ("y", -55)]),
               "hand.L": ("abs", [("x", 22)])},
        "hands": HAND_ON_HEART,
        "hips": [("x", 0)],
        "pelvis": (0.0, -0.4, -0.20),
        "feet": {"L": {"dz": 0.06, "knee": (0.12, 0, 1.0)},
                 "R": {"dx": 0.05, "dz": -0.66, "pitch": 150, "knee": (0.0, -0.75, 0.66)}},
    }
    y = au.fit_pelvis_y(key, ("thigh.R", "shin.R"))
    key["pelvis"] = (0.0, y, -0.20)
    return key


def _kneel_mid(au, kneel):
    """Half way: the right foot back on its toes, the weight going down."""
    return {
        "up": {"spine_lower": [("x", 10)], "chest": [("x", 4)], "head": [("x", 6)],
               "upperarm.L": ("abs", [("x", 14), ("z", -2)]), "forearm.L": ("abs", [("x", 22), ("y", -30)]),
               "upperarm.R": ("abs", [("x", -4), ("z", 8)]), "forearm.R": ("abs", [("x", 60), ("y", -30)])},
        "hips": [("x", 4)],
        "pelvis": (0.0, 0.42 * kneel["pelvis"][1], -0.13),
        "feet": {"L": {"dz": 0.06, "knee": (0.12, 0, 1.0)},
                 "R": {"dx": 0.05, "dz": -0.56, "pitch": 62, "knee": (0.0, -0.4, 0.9)}},
    }


def kneel_down(au):
    k = _kneel_pose(au)
    mid = _kneel_mid(au, k)
    step = {"up": {"spine_lower": [("x", 4)]}, "pelvis": (0.02, -0.03, -0.03),
            "feet": {"L": {"dz": 0.06, "hop": 0.03}, "R": {}}}
    return [
        {"t": 0.0},
        {"t": 0.4, **step},
        {"t": 0.95, **mid, "feet": {**mid["feet"], "R": {**mid["feet"]["R"], "hop": 0.05}}},
        {"t": 1.55, **k, "ease": "out"},
        {"t": 1.7, **k},
    ], False


def kneel_hold(au):
    k = _kneel_pose(au)
    return [{"t": 0.0, **k}, {"t": 2.0, **k}], True


def kneel_swear(au):
    """On the knee, the right hand leaves the heart and is RAISED, palm
    forward, held, and laid back on the heart (an oath spoken)."""
    k = _kneel_pose(au)
    raised = {**k, "up": {**k["up"], "neck": [("x", 0)], "head": [("x", -2)]},
              "hands": {"R": {"at": (-0.215, 0.215, 0.25), "rel": "chest", "palm": (0.1, 0.1, 1), "fingers": (0.05, 1, 0.12), "elbow": (-0.5, -1, -0.1)}}}
    return [{"t": 0.0, **k}, {"t": 0.6, **raised}, {"t": 2.2, **raised}, {"t": 2.8, **k}], False


# ---------------------------------------------------------------------------
# THE PRAYER KNEEL (the everyday kneel): both knees down, the legs the same,
# the trunk upright, the hands together before the chest.
# ---------------------------------------------------------------------------
PRAYER_HANDS = {
    "L": {"at": (0.022, -0.045, 0.25), "rel": "chest", "palm": (-1, 0, 0), "fingers": (0, 0.95, 0.3), "elbow": (0.7, -1, -0.1)},
    "R": {"at": (-0.022, -0.045, 0.25), "rel": "chest", "palm": (1, 0, 0), "fingers": (0, 0.95, 0.3), "elbow": (-0.7, -1, -0.1)},
}
_SHIN_BACK = {"dz": -0.50, "pitch": 152, "knee": (0.0, -0.75, 0.66)}


def _prayer_pose(au):
    key = {
        "up": {"spine_lower": [("x", 1)], "chest": [("x", -2)], "neck": [("x", 4)], "head": [("x", 8)]},
        "hands": PRAYER_HANDS,
        "pelvis": (0.0, -0.4, -0.10),
        "feet": {"L": {**_SHIN_BACK, "dx": -0.03}, "R": {**_SHIN_BACK, "dx": 0.03}},
    }
    y = au.fit_pelvis_y(key, ("thigh.L", "shin.L", "thigh.R", "shin.R"))
    key["pelvis"] = (0.0, y, -0.10)
    return key


def _prayer_one_knee(au, hands=True):
    """The way down and up: the right knee on the floor, the left foot still planted."""
    key = {
        "up": {"spine_lower": [("x", 5)], "chest": [("x", -1)], "neck": [("x", 2)], "head": [("x", 5)]},
        "hips": [("x", 3)],
        "pelvis": (0.0, -0.4, -0.10),
        "feet": {"L": {"knee": (0.1, 0, 1.0)}, "R": {**_SHIN_BACK, "dx": 0.03}},
    }
    if hands:
        key["hands"] = PRAYER_HANDS
    y = au.fit_pelvis_y(key, ("thigh.R", "shin.R"))
    key["pelvis"] = (0.0, y, -0.10)
    return key


def _prayer_step(au):
    """The right foot back on its toes, the weight starting down."""
    return {"up": {"spine_lower": [("x", 5)], "head": [("x", 2)]}, "hips": [("x", 2)], "pelvis": (0.015, -0.07, -0.04),
            "feet": {"L": {"knee": (0.1, 0, 1.0)}, "R": {"dx": 0.03, "dz": -0.42, "pitch": 58, "knee": (0.0, -0.3, 0.95)}}}


def prayer_down(au, pose=None):
    k = (pose or _prayer_pose)(au)
    one = _prayer_one_knee(au, hands=pose is None)
    if pose is not None:
        one["hands"] = KNEE_HAND    # the plain kneel: a hand on the raised knee
    step = _prayer_step(au)
    return [
        {"t": 0.0},
        {"t": 0.5, **step, "feet": {**step["feet"], "R": {**step["feet"]["R"], "hop": 0.04}}},
        {"t": 1.1, **one, "ease": "out"},
        {"t": 1.8, **k, "feet": {**k["feet"], "L": {**k["feet"]["L"], "hop": 0.05}}},
        {"t": 2.0, **k},
    ], False


def prayer_hold(au):
    k = _prayer_pose(au)
    return [{"t": 0.0, **k}, {"t": 2.0, **k}], True


def prayer_rise(au, pose=None):
    k = (pose or _prayer_pose)(au)
    one = _prayer_one_knee(au, hands=False)
    if pose is not None:
        one["hands"] = KNEE_HAND    # the plain kneel rises with a hand on the knee
    step = _prayer_step(au)
    return [
        {"t": 0.0, **k},
        {"t": 0.7, **one, "feet": {**one["feet"], "L": {**one["feet"]["L"], "hop": 0.05}}},
        {"t": 1.3, **step, "ease": "in"},
        {"t": 1.8, "feet": {"R": {"hop": 0.035}}, "ease": "out"},
        {"t": 1.9},
    ], False


# ---------------------------------------------------------------------------
# THE PLAIN KNEEL (user 11-24: Kneel, Pray and Homage are three kneels): the
# prayer kneel's legs and pelvis exactly, the hands resting on the tops of the
# thighs (the arms too short, kneeling upright, to reach further down), the
# fingers down the front of the thigh. Its loop breathes a little.
# ---------------------------------------------------------------------------
LAP_HANDS = {
    "L": {"at": (0.105, 0.035, 0.126), "rel": "pelvis", "palm": (-0.15, 0.1, -1), "fingers": (0.05, -1, 0.2), "elbow": (0.7, 0, -1)},
    "R": {"at": (-0.105, 0.035, 0.126), "rel": "pelvis", "palm": (0.15, 0.1, -1), "fingers": (-0.05, -1, 0.2), "elbow": (-0.7, 0, -1)},
}
# On the way down and up (the left foot planted, its knee raised): the left hand
# on that knee, so the thigh never swings up through a hanging hand.
KNEE_HAND = {"L": {"at": (0.15, 0.075, 0.30), "rel": "pelvis", "palm": (-0.1, -1, 0.1), "fingers": (0.05, -0.3, 1), "elbow": (0.7, 0, -1)}}


def _lap_pose(au):
    return {**_prayer_pose(au), "hands": LAP_HANDS}


def lap_hold(au):
    k = _lap_pose(au)
    breath = {**k, "up": {**k["up"], "chest": [("x", -3.5)], "clavicle": [("x", -1.5)], "neck": [("x", 5)]}}
    return [{"t": 0.0, **k}, {"t": 1.3, **breath}, {"t": 3.0, **k}], True


def kneel_rise(au):
    k = _kneel_pose(au)
    mid = _kneel_mid(au, k)
    step = {"up": {"spine_lower": [("x", 6)]}, "pelvis": (0.02, -0.04, -0.04),
            "feet": {"L": {"dz": 0.06}, "R": {"hop": 0.05}}}
    return [
        {"t": 0.0, **k},
        {"t": 0.55, **mid, "ease": "in"},
        {"t": 1.1, **step},
        {"t": 1.5, "feet": {"L": {"hop": 0.03}}},
        {"t": 1.6},
    ], False


def stand_idle(au):
    """Quiet standing for a court: the weight drifting from one foot to the
    other and back (the viewer lays breathing on top). 6 s loop."""
    def sway(x, tw, lean):
        return {"pelvis": (x, -0.004 * abs(x) / 0.014, 0.0), "hips": [("y", 1.2 * x / 0.014)],
                "up": {"spine_lower": [("z", -lean)], "chest": [("z", -0.6 * lean), ("y", tw)], "head": [("y", -tw * 1.5), ("z", lean * 0.5)]}}
    return [
        {"t": 0.0, **sway(0.014, 0.8, 1.2)},
        {"t": 3.0, **sway(-0.014, -0.8, -1.2)},
        {"t": 6.0, **sway(0.014, 0.8, 1.2)},
    ], True


def drink(au):
    """Raising a cup to the mouth with the right hand and back down (no cup:
    the hand is rigid and open)."""
    up = {"upperarm.R": ("abs", [("x", 34), ("z", -6)]), "forearm.R": ("abs", [("x", 132), ("y", 10)]),
          "hand.R": ("abs", [("x", -6)])}
    half = {"upperarm.R": ("abs", [("x", 14), ("z", -8)]), "forearm.R": ("abs", [("x", 84), ("y", 20)])}
    return [
        {"t": 0.0},
        {"t": 0.45, "up": half},
        {"t": 0.95, "up": {**up, "head": [("x", -3)]}},
        {"t": 1.5, "up": {**up, "head": [("x", -12)], "neck": [("x", -4)], "chest": [("x", -2)]}},
        {"t": 1.9, "up": {**up, "head": [("x", -3)]}},
        {"t": 2.4, "up": half},
        {"t": 2.9},
    ], False


# ---------------------------------------------------------------------------
# ADDITIVE clips: turns laid OVER whatever the figure is doing (pose * delta,
# about each joint's own axes), so one shrug serves standing, seated and
# kneeling figures alike. A beat starts and ends at "no change".
# ---------------------------------------------------------------------------
def add_shrug():
    up = {"clavicle": [("z", 15), ("x", 4)], "upperarm": [("z", 7)], "forearm": [("x", 14), ("y", 32)],
          "hand": [("x", -14)], "head": [("z", 7), ("x", 3)], "chest": [("x", 2)]}
    return [{"t": 0.0}, {"t": 0.3, "up": up, "ease": "out"}, {"t": 0.62, "up": up}, {"t": 1.05}], False, None, (0, 0, 0)


def add_nod():
    return [
        {"t": 0.0},
        {"t": 0.2, "up": {"head": [("x", 13)], "neck": [("x", 5)]}},
        {"t": 0.42, "up": {"head": [("x", -2)]}},
        {"t": 0.62, "up": {"head": [("x", 8)], "neck": [("x", 3)]}},
        {"t": 0.9},
    ], False, None, (0, 0, 0)


def mood_sad():
    """Heavy and slow, and it sinks: the trunk rounded, the head hung, the
    shoulders dropped and brought forward, the arms hanging a little ahead."""
    up = {"spine_lower": [("x", 6)], "spine_mid": [("x", 6)], "chest": [("x", 5)], "neck": [("x", 11)], "head": [("x", 12)],
          "clavicle": [("z", -5), ("x", 7)], "upperarm": [("x", 5), ("z", -3)], "forearm": [("x", 4)]}
    return [{"t": 0.0, "up": up}, {"t": 1.0, "up": up}], True, dict(rate=0.6, breath=0.7, breath_rate=0.7, tremble=0.0), (0, -0.012, -0.012)


def mood_angry():
    """Tight and quick: the chest lifted, the shoulders raised and set, the
    chin drawn down, the arms held off the body with the elbows bent."""
    # (the arm part was keyed on round one's palm-forward stand; on arms that hang palm-in the old
    #  forearm twist, 10 degrees of abduction and 30 of elbow threw the hands out in front: less of each)
    up = {"spine_lower": [("x", -2)], "chest": [("x", -5)], "neck": [("x", 9)], "head": [("x", 3)],
          "clavicle": [("z", 6), ("x", 3)], "upperarm": [("z", 2), ("x", -3)], "forearm": [("x", 10)],
          "hand": [("x", 12)]}
    return [{"t": 0.0, "up": up}, {"t": 1.0, "up": up}], True, dict(rate=1.35, breath=1.5, breath_rate=1.4, tremble=0.012), (0, 0.004, 0.006)


ADDITIVE = {
    "Add_Shrug": (add_shrug, "additive beat: a shrug (shoulders up, palms turning out, head tilted)"),
    "Add_Nod": (add_nod, "additive beat: a nod, twice"),
    "Mood_sad": (mood_sad, "additive posture + tempo for a LOW mood, laid over an idle"),
    "Mood_angry": (mood_angry, "additive posture + tempo for a TENSE mood, laid over an idle"),
}
IDENT = np.array([0.0, 0.0, 0.0, 1.0])


def bake_additive(keys, loop, pelvis):
    """Keys of {"up": {...}} as turns from NO CHANGE -> delta tracks for all 21 joints."""
    ks = []
    for k in keys:
        spec = both(k.get("up", {}))
        ks.append((k["t"], {j: turn(IDENT, spec.get(j)) for j in rigmod.JOINTS}, k.get("ease", "smooth")))
    dur = ks[-1][0]
    n = int(round(dur * FPS)) + (0 if loop else 1)
    rot = np.empty((n, len(rigmod.JOINTS), 4))
    for f in range(n):
        t = f / FPS
        b = max(i for i in range(len(ks)) if ks[i][0] <= t + 1e-9)
        a, c = ks[b], ks[min(b + 1, len(ks) - 1)]
        span = c[0] - a[0]
        u = EASE[c[2]](0.0 if span <= 0 else (t - a[0]) / span)
        for i, j in enumerate(rigmod.JOINTS):
            rot[f, i] = _slerp(a[1][j], c[1][j], u)
    return rot, np.tile(np.asarray(pelvis, dtype=float), (n, 1))


CLIPS = {
    "Drink": (drink, "raising a cup to the mouth (right hand)"),
    "Bow": (bow, "a courtly bow from the waist, hand to the breast"),
    "Curtsey": (curtsey, "a curtsey: one foot drawn back, both knees bend, head inclined"),
    "Kneel_Prayer_Down": (prayer_down, "THE everyday kneel: from standing down onto both knees, hands coming together"),
    "Kneel_Prayer_Hold_Loop": (prayer_hold, "held on both knees, trunk upright, hands together before the chest"),
    "Kneel_Prayer_Rise": (prayer_rise, "rising from both knees"),
    "Kneel_Down": (lambda au: prayer_down(au, _lap_pose), "the plain kneel: from standing down onto both knees, the hands to the thighs"),
    "Kneel_Hold_Loop": (lap_hold, "held on both knees, trunk upright, the hands resting on the thighs, breathing"),
    "Kneel_Rise": (lambda au: prayer_rise(au, _lap_pose), "rising from the plain kneel"),
    "Kneel_Oath_Down": (kneel_down, "ceremony (oath, knighting, homage): from standing down onto the right knee"),
    "Kneel_Oath_Hold_Loop": (kneel_hold, "ceremony: held on one knee, trunk erect, hand on the heart"),
    "Kneel_Oath_Swear": (kneel_swear, "ceremony: on the knee, the right hand raised, held, and laid back on the heart"),
    "Kneel_Oath_Rise": (kneel_rise, "ceremony: rising from the knee"),
    "Stand_Idle_Loop": (stand_idle, "quiet standing: the weight drifting side to side"),
}


def check(au, name, rot, pelvis, people):
    """Floor contact of the lowest point of each leg, on every body (cm)."""
    out = {}
    for label, body in [("neutral", au.rig)] + [(s["category"], b) for s, b in people.values() if s["category"] != "neutral"]:
        R, P = clipio.pose_rig(body, rot, pelvis)
        lo = body.lowest(R, P, ("foot.L", "foot.R", "shin.L", "shin.R", "thigh.L", "thigh.R"))
        out[label] = (round(float(lo.min()) * 100, 1), round(float(lo.max()) * 100, 1))
    return out


def main():
    want = sys.argv[1:] or list(CLIPS) + list(ADDITIVE)
    au = Author()
    people = rigmod.bodies()
    for name in want:
        if name in ADDITIVE:
            fn, note = ADDITIVE[name]
            keys, loop, mood, pelvis = fn()
            rot, pel = bake_additive(keys, loop, np.asarray(pelvis) / au.rig.leg)
            extra = {"note": note, "additive": True}
            if mood:
                extra["mood"] = mood
            clipio.write(rigmod.OUT / f"{name}.json", name, rot, pel, FPS, loop,
                         {"kind": "hand-made", "tool": "spikes/mannequin/anim/handmade.py"}, extra)
            print(f"{name:18s} {rot.shape[0]:4d} f additive {'posture' if loop else 'beat'}")
            continue
        fn, note = CLIPS[name]
        keys, loop = fn(au)
        rot, pelvis, warns = au.bake(keys, loop)
        extra = {"note": note}
        if name.startswith("Kneel_"):
            # the hands are held (together before the chest, on the heart): a mood's or a `free`
            # beat's ARM part stays off them, like a carriage clip with arms_free 0 (mqClip.ts)
            extra["arms_free"] = 0
        clipio.write(rigmod.OUT / f"{name}.json", name, rot, pelvis, FPS, loop,
                     {"kind": "hand-made", "tool": "spikes/mannequin/anim/handmade.py"}, extra)
        _, rot2, pel2 = clipio.read(rigmod.OUT / f"{name}.json")
        low = check(au, name, rot2, pel2, people)
        print(f"{name:18s} {rot.shape[0]:4d} f {'loop' if loop else 'once'}  lowest leg point, cm (min, max over the clip): "
              + ", ".join(f"{k} {v[0]:+.1f}..{v[1]:+.1f}" for k, v in low.items()))
        for w in warns:
            print("   !!", w)
    clipio.write_index(rigmod.OUT)


if __name__ == "__main__":
    main()
