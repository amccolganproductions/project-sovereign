"""CARRIAGE: how a person of a given station and sex holds and moves the body.

    python -I anim/carriage.py                    # every profile -> out/anim/<Profile>_*.json
    python -I anim/carriage.py NobleWoman Clergy  # some of them

One table of numbers per profile (PROFILES) and three generators make, for each:

    <Profile>_Walk_Loop        the pack's ONE walk (Walk_Loop) re-solved: the
                               feet's path shortened (stride), flattened (lift,
                               roll) and narrowed (track), the pelvis carried
                               over the stance leg like an inverted pendulum
                               (rise) with less sway, the legs solved again from the pelvis
                               to the feet (handmade.py's two-bone solve), and
                               the upper body REPLACED by the profile's own
                               posture with only a share of the pack's motion
                               kept on it (trunk_amp, swing, head_amp). Tempo
                               is a resampling. `travel` is fitted afterwards
                               so the planted foot slides least on the nine bodies.
    <Profile>_Stand_Idle_Loop  hand-keyed: the posture, the stance, a weight shift
    <Profile>_Sit_Down / _Sit_Idle_Loop / _Sit_Rise
                               hand-keyed: ONE eased move from the standing
                               pose to the seat (the hips going back first, the
                               trunk folding and unfolding on the way), so the
                               idle before, the seat and the idle after join
                               without a stop in between

Hands that must be somewhere (clasped in front, in the lap, on the thighs) are
PLACED by arm IK on the neutral body (handmade.Author.place_hands), not keyed
as angles. Every clip says how free its arms are (`carriage.arms_free`: 1
hanging at rest, 0.4 swinging in a walk, 0 held): a mood's ARM posture is laid
over it by that much, its trunk, head and shoulders in full (mqFigure.ts).

Nothing here reads the downloaded packs: the base walk is our own retargeted
file in out/anim/.
"""
from __future__ import annotations

import json
import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import clipio  # noqa: E402
import handmade  # noqa: E402
import rig as rigmod  # noqa: E402
import verify  # noqa: E402

glb = rigmod.glb
FPS = handmade.FPS
UPPER = handmade.UPPER
TRUNK = ("spine_lower", "spine_mid", "chest", "clavicle.L", "clavicle.R")
HEAD = ("neck", "head")
SEAT_Y = 0.59          # the hip sockets on a seat, leg lengths (the borrowed seat: 0.597)
BASE_WALK = "Walk_Loop"


def mirror(v):
    return (-v[0], v[1], v[2])


def hand(at, palm, fingers=None, elbow=None, rel="pelvis"):
    d = {"at": at, "palm": palm, "rel": rel}
    if fingers is not None:
        d["fingers"] = fingers
    if elbow is not None:
        d["elbow"] = elbow
    return d


def pair(left, right=None):
    """A left-hand spec and its mirror image (or a right hand of its own)."""
    if right is None:
        right = {k: (mirror(v) if k != "rel" else v) for k, v in left.items()}
    return {"L": left, "R": right}


# -- where held hands go (metres on the neutral body, from the hip sockets' midpoint) --
# clasped LOW in front, the right hand over the left, palms to the body, fingers down and across
CLASP_LOW = pair(hand((0.075, 0.065, 0.170), (0, 0.15, -1), (-0.72, -0.68, 0.10), (1, 0.1, -0.6)),
                 hand((-0.075, 0.070, 0.198), (0, 0.15, -1), (0.72, -0.68, 0.10), (-1, 0.1, -0.6)))
# together at the WAIST: forearms nearer level (a servant waiting)
CLASP_WAIST = pair(hand((0.070, 0.165, 0.195), (0, 0.2, -1), (-0.95, -0.28, 0.10), (1, -0.2, -0.5)),
                   hand((-0.070, 0.170, 0.222), (0, 0.2, -1), (0.95, -0.28, 0.10), (-1, -0.2, -0.5)))
# folded before the body at the waist, clear of a full habit (clergy)
FOLDED = pair(hand((0.075, 0.150, 0.222), (0, 0.3, -1), (-1.0, -0.12, 0.12), (1, -0.3, -0.4)),
              hand((-0.075, 0.155, 0.249), (0, 0.3, -1), (1.0, -0.12, 0.12), (-1, -0.3, -0.4)))
# hanging quietly at the sides: palms to the thighs, a soft elbow
HANG = handmade.STAND_HANDS
# the same carried a little off the body (a man used to a sword at his hip)
HANG_WIDE = pair(hand((0.292, -0.016, 0.035), (-1, 0, 0.1), (0.10, -1, 0.14), (0.5, 0, -1)))
# loose: the hands fall a little forward, the palms turning back
HANG_LOOSE = pair(hand((0.255, -0.022, 0.070), (-0.8, 0, -0.6), (0.02, -1, 0.22), (0.25, 0, -1)))
# seated: in the lap, one hand over the other
LAP = pair(hand((0.060, 0.130, 0.205), (0, -1, -0.15), (-0.75, -0.05, 0.65), (1, -0.2, -0.6)),
           hand((-0.060, 0.150, 0.225), (0, -1, -0.15), (0.75, -0.05, 0.65), (-1, -0.2, -0.6)))
# seated: a hand on each thigh
ON_THIGHS = pair(hand((0.150, 0.125, 0.235), (0, -1, 0), (-0.22, -0.12, 1.0), (1, -0.2, -0.7)))
# seated: a hand on each knee, elbows out
ON_KNEES = pair(hand((0.200, 0.115, 0.325), (0, -1, 0.1), (-0.35, -0.2, 1.0), (1, 0.1, -0.4)))
# seated: forearms lying along the thighs, hands loose toward the knees
LOOSE_LAP = pair(hand((0.125, 0.120, 0.275), (-0.3, -1, 0), (-0.5, -0.15, 0.85), (1, -0.1, -0.6)))

# ---------------------------------------------------------------------------
# THE PROFILES. Degrees are turns about the joint's own axes on the standing
# pose (handmade.py / mqPose.ts: +x bends forward; clavicle +x brings the
# shoulder forward, +z raises the left one). Metres are on the neutral body.
#
# walk:  stride   the step's length against the pack's (61 cm on the neutral)
#        tempo    cadence against the pack's (90 steps a minute)
#        rise     the pelvis rides the stance leg: 1 = straight-legged, 0 = level with the knees bending
#        crouch   metres the pelvis is carried lower than that
#        (Martial alone keeps the pack's own rise and fall: bob = its share, tall = how far it is raised)
#        sway     the pelvis's side to side that is kept
#        lift / roll  how far the foot leaves the floor / rolls heel-to-toe
#        track    the feet's distance from the midline
#        posture / arms   how far the pack's mean pose is replaced by the profile's (trunk, arms)
#        trunk_amp / swing / head_amp   how much of the pack's motion stays on trunk / arms / head
# ---------------------------------------------------------------------------
PROFILES = {
    "Martial": dict(
        who="soldiers, knights: the pack's own walk, tidied (less stoop, arms a little in, no toe under the floor)",
        up={"chest": [("x", -3)], "clavicle": [("x", -3)]},
        hands=HANG_WIDE, arms_free=1,
        stand=dict(rest=(0.0, -0.004, 0.0), feet={"L": {"dx": 0.02, "yaw": 10}, "R": {"dx": -0.02, "yaw": -10}}, sway=0.006, period=6.0),
        walk=dict(stride=1.0, tempo=1.0, bob=0.9, sway=1.0, lift=0.9, roll=1.0, track=1.1, tall=0.3,
                  posture=0.45, arms=0.4, swing=0.85, trunk_amp=1.0, head_amp=0.8,
                  up={"spine_mid": [("x", 2)], "chest": [("x", 2)]}),
        sit=dict(time=1.4, fold=18, hips=[("x", 2)], up={"spine_lower": [("x", 2)], "chest": [("x", -4)], "clavicle": [("x", -4)]},
                 hands=ON_KNEES, knee=(0.5, 0.3, 1.0)),
    ),
    "NobleMan": dict(
        who="lords, kings: upright, unhurried, chest open, head level, hands quiet",
        up={"spine_lower": [("x", -1)], "chest": [("x", -3)], "clavicle": [("x", -4), ("z", -2)], "neck": [("x", 1)], "head": [("x", 1)]},
        hands=HANG, arms_free=1,
        stand=dict(feet={"L": {"dx": -0.03, "yaw": 7}, "R": {"dx": 0.03, "yaw": -7}}, sway=0.008, period=7.0),
        walk=dict(stride=0.80, tempo=0.88, rise=0.85, sway=0.6, lift=0.45, roll=0.65, track=1.0,
                  posture=1.0, arms=1.0, swing=0.35, trunk_amp=0.5, head_amp=0.3),
        sit=dict(time=1.9, fold=15, hips=[("x", -3)], up={"spine_lower": [("x", 2)], "chest": [("x", -3)], "clavicle": [("x", -4), ("z", -2)]},
                 hands=ON_THIGHS, knee=(0.28, 0.3, 1.0)),
    ),
    "NobleWoman": dict(
        who="ladies, queens: upright, composed, short smooth steps, the hands joined low in front",
        up={"chest": [("x", -2)], "clavicle": [("x", -3), ("z", -3)], "neck": [("x", 1)], "head": [("x", 3)]},
        hands=CLASP_LOW,
        stand=dict(feet={"L": {"dx": -0.10, "yaw": 4}, "R": {"dx": 0.10, "yaw": -4}}, sway=0.006, period=8.0),
        walk=dict(stride=0.42, tempo=1.2, rise=0.75, sway=0.45, lift=0.25, roll=0.3, track=0.78,
                  posture=1.0, arms=1.0, swing=0.10, trunk_amp=0.35, head_amp=0.25),
        sit=dict(time=1.9, fold=13, hips=[("x", -2)], up={"spine_lower": [("x", 1)], "chest": [("x", -3)], "clavicle": [("x", -3), ("z", -3)], "head": [("x", 3)]},
                 hands=LAP, knee=(0.0, 0.3, 1.0)),
    ),
    "CommonMan": dict(
        who="townsmen, peasants: plain and relaxed, the weight on one leg, the arms loose",
        up={"spine_mid": [("x", 1)], "chest": [("x", 2)], "clavicle": [("x", 3)], "neck": [("x", 2)], "head": [("x", 3)]},
        hands=HANG_LOOSE, arms_free=1,
        stand=dict(rest=(0.032, -0.006, 0.0), hips=[("y", -3)],
                   up={"spine_lower": [("z", -2)], "chest": [("z", -1.5)]},
                   feet={"L": {"yaw": 5}, "R": {"dz": 0.05, "dx": -0.01, "yaw": -15, "knee": (-0.3, 0, 1.0)}}, sway=0.012, period=5.0),
        walk=dict(stride=0.90, tempo=1.0, rise=0.7, crouch=0.006, sway=0.9, lift=0.7, roll=0.85, track=1.0,
                  posture=1.0, arms=1.0, swing=0.6, trunk_amp=0.8, head_amp=0.6,
                  up={"spine_lower": [("x", 1)]}),
        sit=dict(time=1.5, fold=22, hips=[("x", -6)], up={"spine_lower": [("x", 8)], "chest": [("x", 5)], "clavicle": [("x", 4)], "neck": [("x", 3)], "head": [("x", 1)]},
                 hands=LOOSE_LAP, knee=(0.42, 0.3, 1.0)),
    ),
    "CommonWoman": dict(
        who="townswomen, peasant women: plain and relaxed, shorter-stepped than the man",
        up={"spine_mid": [("x", 1)], "chest": [("x", 2)], "clavicle": [("x", 2)], "neck": [("x", 2)], "head": [("x", 4)]},
        # (her hands hang a little wider and further forward: a full skirt swallows a hand at the hip)
        hands=pair(hand((0.278, -0.018, 0.080), (-0.8, 0, -0.6), (0.04, -1, 0.2), (0.3, 0, -1))), arms_free=1,
        stand=dict(rest=(0.016, -0.003, 0.0), hips=[("y", -1.5)], up={"spine_lower": [("z", -1)]},
                   feet={"L": {"dx": -0.06, "yaw": 4}, "R": {"dx": 0.06, "dz": 0.02, "yaw": -8}}, sway=0.011, period=5.5),
        walk=dict(stride=0.68, tempo=1.05, rise=0.7, crouch=0.004, sway=0.7, lift=0.5, roll=0.6, track=0.88,
                  posture=1.0, arms=1.0, swing=0.45, trunk_amp=0.6, head_amp=0.5),
        sit=dict(time=1.6, fold=19, hips=[("x", -4)], up={"spine_lower": [("x", 5)], "chest": [("x", 2)], "clavicle": [("x", 2)], "neck": [("x", 2)], "head": [("x", 3)]},
                 hands=pair(hand((0.105, 0.125, 0.295), (0, -1, -0.1), (-0.5, -0.1, 0.85), (1, -0.2, -0.6))), knee=(0.1, 0.3, 1.0)),
    ),
    "Servant": dict(
        who="household servants, attendants: the head a little bowed, the hands together at the waist, quick small steps",
        up={"spine_mid": [("x", 2)], "chest": [("x", 3)], "clavicle": [("x", 4), ("z", -2)], "neck": [("x", 6)], "head": [("x", 9)]},
        hands=CLASP_WAIST,
        stand=dict(feet={"L": {"dx": -0.05, "yaw": 4}, "R": {"dx": 0.05, "yaw": -4}}, sway=0.005, period=6.0),
        walk=dict(stride=0.62, tempo=1.15, rise=0.7, crouch=0.004, sway=0.6, lift=0.5, roll=0.6, track=0.9,
                  posture=1.0, arms=1.0, swing=0.08, trunk_amp=0.5, head_amp=0.3,
                  up={"spine_lower": [("x", 2)]}),
        sit=dict(time=1.5, fold=18, hips=[("x", 0)], up={"spine_lower": [("x", 2)], "chest": [("x", 2)], "clavicle": [("x", 4), ("z", -2)], "neck": [("x", 6)], "head": [("x", 9)]},
                 hands=LAP, knee=(0.05, 0.3, 1.0)),
    ),
    "Clergy": dict(
        who="priests, monks, nuns: slow, the hands folded at the waist, the head a little inclined",
        up={"chest": [("x", 1)], "clavicle": [("x", 1), ("z", -2)], "neck": [("x", 3)], "head": [("x", 5)]},
        hands=FOLDED,
        stand=dict(feet={"L": {"dx": -0.04, "yaw": 5}, "R": {"dx": 0.04, "yaw": -5}}, sway=0.007, period=8.0),
        walk=dict(stride=0.60, tempo=0.85, rise=0.75, sway=0.6, lift=0.45, roll=0.55, track=0.9,
                  posture=1.0, arms=1.0, swing=0.06, trunk_amp=0.4, head_amp=0.3),
        sit=dict(time=2.0, fold=15, hips=[("x", -2)], up={"spine_lower": [("x", 2)], "chest": [("x", 0)], "clavicle": [("x", 1), ("z", -2)], "neck": [("x", 3)], "head": [("x", 5)]},
                 hands=LAP, knee=(0.15, 0.3, 1.0)),
    ),
}


# ---------------------------------------------------------------------------
# quaternions [x, y, z, w]
# ---------------------------------------------------------------------------
IDENT = np.array([0.0, 0.0, 0.0, 1.0])
_slerp = handmade._slerp


def qconj(q):
    return np.asarray(q) * np.array([-1.0, -1.0, -1.0, 1.0])


def qpow(q, k):
    """The same turn, k times as far."""
    q = np.asarray(q, dtype=float)
    q = q / np.linalg.norm(q)
    if q[3] < 0:
        q = -q
    s = float(np.linalg.norm(q[:3]))
    if s < 1e-9:
        return IDENT.copy()
    a = 2.0 * np.arctan2(s, q[3]) * k
    return np.concatenate([q[:3] / s * np.sin(a / 2), [np.cos(a / 2)]])


def qmean(Q):
    Q = np.array(Q, dtype=float)
    Q[np.sum(Q * Q[0], axis=-1) < 0] *= -1
    m = Q.sum(axis=0)
    return m / np.linalg.norm(m)


def merge_up(*specs):
    """Upper-body specs laid one on another: degrees add up, an ("abs", ..)
    entry starts again from the arms-down table."""
    out = {}
    for sp in specs:
        for j, v in handmade.both(sp or {}).items():
            if isinstance(v, tuple) and v and v[0] == "abs":
                out[j] = ("abs", list(v[1]))
            elif isinstance(out.get(j), tuple):
                out[j] = ("abs", out[j][1] + list(v))
            else:
                out[j] = out.get(j, []) + list(v)
    return out


# ---------------------------------------------------------------------------
# standing
# ---------------------------------------------------------------------------
def stand_pose(prof):
    st = prof["stand"]
    return {"up": merge_up(prof["up"], st.get("up")), "hands": prof.get("hands"), "hips": list(st.get("hips", [])),
            "pelvis": tuple(st.get("rest", (0.0, 0.0, 0.0))), "feet": st.get("feet", {})}


def stand_keys(prof):
    """The profile's posture and stance, the weight drifting a little side to side."""
    st = prof["stand"]
    a, per = st["sway"], st["period"]
    base = stand_pose(prof)

    def key(t, sgn):
        x = sgn * a
        lean = 1.2 * x / 0.014
        tw = 0.8 * x / 0.014
        p = base["pelvis"]
        return {**base, "t": t, "pelvis": (p[0] + x, p[1] - 0.004 * a / 0.014, p[2]),
                "hips": base["hips"] + [("y", lean)],
                "up": merge_up(base["up"], {"spine_lower": [("z", -lean)], "chest": [("z", -0.6 * lean), ("y", tw)],
                                            "head": [("y", -1.5 * tw), ("z", 0.5 * lean)]})}
    return [key(0.0, 1), key(per / 2, -1), key(per, 1)], True


# ---------------------------------------------------------------------------
# sitting
# ---------------------------------------------------------------------------
def sit_pose(au, prof):
    si, st = prof["sit"], prof["stand"]
    dy = SEAT_Y * au.rig.leg - au.rig.socket_rest[1]
    knee = si.get("knee", (0.2, 0.3, 1.0))
    feet = {s: {**st.get("feet", {}).get(s, {}), "knee": knee if s == "L" else mirror(knee)} for s in "LR"}
    return {"up": merge_up(si["up"]), "hands": si.get("hands"), "hips": list(si.get("hips", [])),
            "pelvis": (0.0, dy, -si.get("back", 0.36)), "feet": feet}


def blend_bake(au, a, z, T, fold, reverse=False, hold=0.2):
    """ONE eased move from key a to key z over T seconds (then held `hold`):
    the pelvis goes back before it goes down, the trunk folds forward at the
    hips and unfolds again on the way, the head staying nearly level, the arms
    following late. No stop on the way, so nothing lurches. reverse = z to a."""
    ea, ez = au.expand(a), au.expand(z)
    n = int(round((T + hold) * FPS)) + 1
    Ws, pel, warns = [], [], set()
    for f in range(n):
        lin = min(1.0, (f / FPS) / T)
        if reverse:
            lin = 1.0 - min(1.0, max(0.0, (f / FPS - hold) / T))
        u = handmade.smooth(lin)
        uz = 1 - (1 - u) ** 1.5             # back first
        uy = u ** 1.35                      # down after
        ua = handmade.smooth(min(1.0, max(0.0, (u - 0.15) / 0.85)))
        bump = np.sin(np.pi * u) ** 1.15
        up = {j: _slerp(ea["up"][j], ez["up"][j], ua if j not in TRUNK + HEAD else u) for j in UPPER}
        up["spine_lower"] = handmade.turn(up["spine_lower"], [("x", 0.35 * fold * bump)])
        up["neck"] = handmade.turn(up["neck"], [("x", -0.25 * fold * bump)])
        up["head"] = handmade.turn(up["head"], [("x", -0.35 * fold * bump)])
        hips = handmade.turn(_slerp(ea["hips"], ez["hips"], u), [("x", fold * bump)])
        pa, pz = ea["pelvis"], ez["pelvis"]
        pelvis = np.array([pa[0] + (pz[0] - pa[0]) * u, pa[1] + (pz[1] - pa[1]) * uy, pa[2] + (pz[2] - pa[2]) * uz])
        feet = {}
        for s in "LR":
            fa, fb = ea["feet"][s], ez["feet"][s]
            ft = {k: fa[k] + (fb[k] - fa[k]) * u for k in ("dx", "dz", "lift", "yaw", "pitch")}
            ft["knee"] = np.asarray(fa["knee"], dtype=float) + (np.asarray(fb["knee"], dtype=float) - np.asarray(fa["knee"], dtype=float)) * u
            feet[s] = ft
        W, sock, warn = au.solve(up, hips, pelvis, feet)
        if warn:
            warns.add(warn)
        Ws.append(W)
        pel.append(sock / au.rig.leg)
    return au.rig.locals_from_world(np.stack(Ws)), np.stack(pel), sorted(warns)


def sit_idle_keys(au, prof):
    z = sit_pose(au, prof)

    def key(t, sgn):
        return {**z, "t": t, "up": merge_up(z["up"], {"chest": [("z", 0.4 * sgn), ("y", 0.6 * sgn)], "head": [("y", -1.2 * sgn), ("x", 0.5 * sgn)]})}
    return [key(0.0, 1), key(3.5, -1), key(7.0, 1)], True


# ---------------------------------------------------------------------------
# walking: the pack's walk, re-solved
# ---------------------------------------------------------------------------
def _resample(rot, pel, n_out):
    n = rot.shape[0]
    R = np.empty((n_out,) + rot.shape[1:])
    P = np.empty((n_out, 3))
    for k in range(n_out):
        f = k * n / n_out
        i0 = int(np.floor(f)) % n
        i1 = (i0 + 1) % n
        u = f - np.floor(f)
        for j in range(rot.shape[1]):
            R[k, j] = _slerp(rot[i0, j], rot[i1, j], u)
        P[k] = pel[i0] + (pel[i1] - pel[i0]) * u
    return R, P


def _ball_local(body, s):
    """The ball of the foot in the foot joint's frame (verify.py's own point)."""
    j = body.idx[f"foot.{s}"]
    loc = body.sole_local(s)
    rest = loc @ body.rest_R[j].T + body.rest_P[j]
    z0, z1 = rest[:, 2].min(), rest[:, 2].max()
    pick = (rest[:, 2] > z0 + 0.60 * (z1 - z0)) & (rest[:, 2] < z0 + 0.74 * (z1 - z0)) & (rest[:, 1] < rest[:, 1].min() + 0.012)
    return loc[pick].mean(axis=0)


def walk(au, prof, base=BASE_WALK):
    w = prof["walk"]
    r = au.rig
    i = r.idx
    doc, rot0, pel0 = clipio.read(rigmod.OUT / f"{base}.json")
    n = int(round(rot0.shape[0] / w["tempo"]))
    rot, pel = _resample(rot0, pel0, n)
    R, P = clipio.pose_rig(r, rot, pel)

    # -- the upper body: the profile's posture, a share of the pack's motion on it
    target = au.expand({"up": merge_up(prof["up"], w.get("up")), "hands": prof.get("hands")})["up"]
    new_up = {}
    for j in UPPER:
        q = rot[:, i[j]]
        M = qmean(q)
        if j in TRUNK:
            share, amp = w["posture"], w["trunk_amp"]
        elif j in HEAD:
            share, amp = w["posture"], w["head_amp"]
        else:
            share, amp = w["arms"], w["swing"]
        M2 = _slerp(M, target[j], share)
        Mi = qconj(M)
        new_up[j] = np.stack([glb.quat_mul(qpow(glb.quat_mul(q[f], Mi), amp), M2) for f in range(n)])
    qh = rot[:, i["hips"]]
    Mh = qmean(qh)
    Mh2 = _slerp(Mh, r.rest_q[i["hips"]], w["posture"])
    hips = np.stack([glb.quat_mul(qpow(glb.quat_mul(qh[f], qconj(Mh)), min(1.0, w["stride"] + 0.15)), Mh2) for f in range(n)])
    Rh = np.stack([glb.quat_to_mat(h) for h in hips])

    # -- the feet: the BALL's path shortened about its own middle, the foot's roll scaled,
    #    the sole's clearance scaled (and never under the floor)
    feet = {}
    for s in "LR":
        j = i[f"foot.{s}"]
        ball = _ball_local(r, s)
        sole = au.sole[s]
        Wf0 = R[:, j]
        b = np.einsum("nab,b->na", Wf0, ball) + P[:, j]
        clear = np.array([(sole @ Wf0[f].T)[:, 1].min() + P[f, j, 1] for f in range(n)])
        zm = b[:, 2].mean()
        A, Wf, hint = np.empty((n, 3)), np.empty((n, 3, 3)), np.empty((n, 3))
        for f in range(n):
            D = Wf0[f] @ au.foot0[s].T
            Wf[f] = glb.quat_to_mat(qpow(glb.mat_to_quat(D), w["roll"])) @ au.foot0[s]
            off = Wf[f] @ ball
            A[f, 0] = w["track"] * b[f, 0] - off[0]
            A[f, 2] = zm + w["stride"] * (b[f, 2] - zm) - off[2]
            # (the first 1.2 cm off the floor are the pack's own: the foot leaves and meets the floor as it did)
            c = max(clear[f], 0.0)
            A[f, 1] = min(c, 0.012) + w["lift"] * max(c - 0.012, 0.0) - float((sole @ Wf[f].T)[:, 1].min())
            # the knee keeps the side it bent to in the pack's frame (forward when the leg is straight)
            H0, K0, A0 = P[f, i[f"thigh.{s}"]], P[f, i[f"shin.{s}"]], P[f, j]
            u0 = rigmod.unit(A0 - H0)
            d = (K0 - H0) - u0 * float(np.dot(K0 - H0, u0))
            hint[f] = d + np.array([0.0, 0.0, 0.03])
        feet[s] = (A, Wf, hint)

    # -- the pelvis
    sock = pel * r.leg
    m = sock.mean(axis=0)
    xs = w["sway"] * (sock[:, 0] - m[0])
    if "rise" in w:
        # It rides the STANCE leg like an inverted pendulum: per frame the height at which the
        # straighter leg is all but straight, smoothed round the loop. `rise` keeps that share of
        # its rise and fall above its lowest point (1 = straight-legged; 0 = level, knees bending),
        # `crouch` lowers the lot. A short step makes its own small bob: nothing is flattened by hand.
        pend = np.empty(n)
        for f in range(n):
            best = np.inf
            for s_ in "LR":
                o = Rh[f] @ (r.local_t[i[f"thigh.{s_}"]] - r.socket_local)
                A = feet[s_][0][f]
                L = 0.992 * (au.l1[s_] + au.l2[s_])
                dx, dz = xs[f] + o[0] - A[0], sock[f, 2] + o[2] - A[2]
                best = min(best, A[1] - o[1] + np.sqrt(max(L * L - dx * dx - dz * dz, 1e-6)))
            pend[f] = best
        k = np.array([1.0, 2.0, 3.0, 2.0, 1.0]) / 9.0
        ys = sum(k[a_] * np.roll(pend, a_ - 2) for a_ in range(5))
        ys = ys - max(0.0, float((ys - pend).max()))
        ys = ys.min() + w["rise"] * (ys - ys.min()) - w.get("crouch", 0.0)
    else:
        # the pack's own rise and fall, scaled about its mean and raised by `tall` toward straight legs
        ys0 = m[1] + w["bob"] * (sock[:, 1] - m[1])

        def reach(dy):
            worst = 0.0
            for f in range(n):
                hp = np.array([xs[f], ys0[f] + dy, sock[f, 2]]) - Rh[f] @ r.socket_local
                for s_ in "LR":
                    H = hp + Rh[f] @ r.local_t[i[f"thigh.{s_}"]]
                    worst = max(worst, float(np.linalg.norm(feet[s_][0][f] - H)) / (au.l1[s_] + au.l2[s_]))
            return worst
        lo, hi = -0.06, 0.10
        for _ in range(30):
            mid = 0.5 * (lo + hi)
            if reach(mid) > 0.992:
                hi = mid
            else:
                lo = mid
        ys = ys0 + (w["tall"] * lo if lo > 0 else lo)          # never leave a leg out of reach
    out_sock = np.stack([xs, ys, sock[:, 2]], axis=1)
    Ws, warns = [], set()
    for f in range(n):
        W, warn = au.solve_abs({j: new_up[j][f] for j in UPPER}, hips[f], out_sock[f],
                               {s_: (feet[s_][0][f], feet[s_][1][f], feet[s_][2][f]) for s_ in "LR"})
        if warn:
            warns.add(warn)
        Ws.append(W)
    out_rot = r.locals_from_world(np.stack(Ws))
    return out_rot, out_sock / r.leg, doc, dict(raised_cm=round(100 * float(ys.mean() - m[1]), 1),
                                                bob_cm=round(100 * float(np.ptp(ys)), 1), warns=sorted(warns))


def fit_travel(rot, pelvis, guess, people):
    """The root motion (leg lengths a loop) at which the ball slides least
    while it is ON the floor (within 0.5 cm), averaged over the bodies --
    searched round the scaled guess."""
    best = None
    for k in np.linspace(0.80, 1.20, 41):
        doc = {"fps": FPS, "travel": [0.0, guess * k]}
        s = float(np.mean([verify.slide(b, doc, rot, pelvis, tol=0.005)["slide_cm"] for _, b in people]))
        if best is None or s < best[0]:
            best = (s, guess * k)
    return best[1]


# ---------------------------------------------------------------------------
def main():
    want = [a for a in sys.argv[1:] if not a.startswith("-")] or list(PROFILES)
    au = handmade.Author()
    souls = rigmod.bodies()
    people = [("neutral", au.rig)] + [(s["category"], b) for s, b in souls.values() if s["category"] != "neutral"]
    src = {"kind": "hand-made", "tool": "spikes/mannequin/anim/carriage.py"}
    report = {}
    for name in want:
        prof = PROFILES[name]
        held = prof.get("arms_free", 0 if prof.get("hands") else 1)
        rep = report.setdefault(name, {"who": prof["who"]})

        # the walk
        rot, pel, doc, info = walk(au, prof)
        w = prof["walk"]
        travel = fit_travel(rot, pel, doc["travel"][1] * w["stride"], people)
        clipio.write(rigmod.OUT / f"{name}_Walk_Loop.json", f"{name}_Walk_Loop", rot, pel, FPS, True,
                     {"kind": "derived", "tool": "spikes/mannequin/anim/carriage.py", "base": BASE_WALK, **{k: v for k, v in doc["source"].items() if k != "kind"}},
                     {"travel": [0.0, round(float(travel), 4)], "note": f"carriage walk: {prof['who']}",
                      # swinging arms take less than half of a mood's arm posture: laid on in full it
                      # throws an angry man's forearms out in front of him as he walks
                      "carriage": {"profile": name, "arms_free": 0.4 * held}})
        d2, r2, p2 = clipio.read(rigmod.OUT / f"{name}_Walk_Loop.json")
        sl = {label: verify.slide(b, d2, r2, p2) for label, b in people}
        fl = {label: verify.slide(b, d2, r2, p2, tol=0.005)["slide_cm"] for label, b in people}
        low = handmade.check(au, name, r2, p2, souls)
        rep["walk"] = {"frames": int(rot.shape[0]), "travel": d2["travel"], "raised_cm": info["raised_cm"], "bob_cm": info["bob_cm"],
                       "neutral": {k: round(float(v), 4) for k, v in sl["neutral"].items()},
                       "slide_cm": {k: round(v["slide_cm"], 1) for k, v in sl.items()},
                       "slide_on_floor_cm": {k: round(v, 1) for k, v in fl.items()},
                       "step_cm": {k: round(100 * v["step"], 0) for k, v in sl.items()}}
        nz = sl["neutral"]
        print(f"{name}_Walk_Loop      {rot.shape[0]:3d} f  step {100 * nz['step']:.0f} cm  {nz['speed']:.2f} m/s  {120 * FPS / rot.shape[0]:.0f} steps/min"
              f"  pelvis {info['raised_cm']:+.1f} cm against the pack, bob {info['bob_cm']:.1f} cm  travel {d2['travel'][1]:.4f} (scaled guess {doc['travel'][1] * w['stride']:.4f})")
        print("    slide cm/step (ball under 1.5 cm | on the floor): " + ", ".join(f"{k} {v['slide_cm']:.1f}|{fl[k]:.1f}" for k, v in sl.items()))
        print("    lowest leg point cm: " + ", ".join(f"{k} {v[0]:+.1f}" for k, v in low.items()))
        for x in info["warns"]:
            print("   !!", x)

        # standing
        keys, loop = stand_keys(prof)
        rot, pel, warns = au.bake(keys, loop)
        clipio.write(rigmod.OUT / f"{name}_Stand_Idle_Loop.json", f"{name}_Stand_Idle_Loop", rot, pel, FPS, True, src,
                     {"note": f"carriage standing idle: {prof['who']}", "carriage": {"profile": name, "arms_free": held}})
        for x in warns:
            print("   !! stand", x)

        # sitting: down, the seat, rising
        a, z = stand_pose(prof), sit_pose(au, prof)
        si = prof["sit"]
        seat_held = {"profile": name, "arms_free": 0}
        for clip, rev in ((f"{name}_Sit_Down", False), (f"{name}_Sit_Rise", True)):
            rot, pel, warns = blend_bake(au, a, z, si["time"], si["fold"], reverse=rev)
            clipio.write(rigmod.OUT / f"{clip}.json", clip, rot, pel, FPS, False, src,
                         {"note": f"carriage: {'rising from' if rev else 'sitting down onto'} the seat", "carriage": seat_held})
            for x in warns:
                print(f"   !! {clip}", x)
        keys, loop = sit_idle_keys(au, prof)
        rot, pel, warns = au.bake(keys, loop)
        clipio.write(rigmod.OUT / f"{name}_Sit_Idle_Loop.json", f"{name}_Sit_Idle_Loop", rot, pel, FPS, True, src,
                     {"note": f"carriage seated idle: {prof['who']}", "carriage": seat_held})
        _, r2, p2 = clipio.read(rigmod.OUT / f"{name}_Sit_Idle_Loop.json")
        low = handmade.check(au, name, r2, p2, souls)
        rep["seat"] = {"sockets_leg_lengths": [round(float(p2[0][2]), 3), round(float(p2[0][1]), 3)]}
        print(f"{name}_Sit_*  seat: hip sockets {p2[0][1]:.3f} leg lengths up, {-p2[0][2]:.3f} behind the root; lowest leg point cm: "
              + ", ".join(f"{k} {v[0]:+.1f}" for k, v in low.items()))
    clipio.write_index(rigmod.OUT)
    old = {}
    path = rigmod.OUT / "_carriage_report.json"
    if path.exists():
        old = json.loads(path.read_text())
    old.update(report)
    path.write_text(json.dumps(old, indent=1))


if __name__ == "__main__":
    main()
