"""P3.5 -- THE MISSING CLIPS: what the game asks of a body that rounds one to
three had not made (ANIM.md "P3.5").

    python -I anim/p35.py                 # everything -> out/anim/<clip>.json
    python -I anim/p35.py moods beats     # some families: moods beats listen pairs oneshots solo rest binds
    python -I anim/p35.py --check         # the lying bodies' height over the bed, per body; mirror check

(`binds`, bed-council: Astride_Loop, Kneel_Forward_Loop, Lap_Side_Loop,
Lap_Face_Loop, Rest_Prone_Loop -- section F; their lying pair layers,
Pair_Lie_Embrace / Pair_Lie_Kiss / Pair_Spoon_Back _R/_L, are `pairs`.
What draws which shape: logs/arm-outdoors/CLIP_CONTRACT.md. The contact
beats, Add_Touch .. Add_Hug, are `beats` and Kick is `oneshots` -- section G.)

Five families, all hand-made on our own rig (nothing here reads the packs):

    MOODS     Mood_<name>: a ONE-FRAME additive posture and the numbers the
              player runs the idle by (rate, breath, breath_rate, tremble).
              Laid over any carriage clip; held hands keep their place.
    BEATS     Add_<Name>: short additive clips (turns about each joint's own
              axes, from "no change" to "no change"), written as FUNCTIONS of
              time, not keys -- a laugh is a bounce, a tremble a shake.
              `arms` says what the arm joints mean (mqClip.ts ClipFile.arms):
                free    read only on free arms: masked over held hands
                small   small turns, laid on in full over anything
                placed  the hand is PUT somewhere (to the eyes, the mouth,
                        overhead) by arm IK against the standing trunk; the
                        file holds those arm joints' ABSOLUTE rotations and a
                        weight track, and the player blends the figure's own
                        arm toward them. One clip for every held pose.
    LISTEN / PAIRS
              Listen_Sway, Listen_Clap, Pair_Embrace, Pair_Kiss,
              Pair_Handhold_L/_R, Pair_Dance(_Mirror): additive LOOPS (the
              player fades their weight in and out) with placed arms. No
              hand reaches a partner: nothing here knows where the partner is.
    ONE-SHOTS Recoil, Stomp: whole-body, keyed, the legs solved (handmade.Author).
    SOLO      Warm_Stand_Loop, Work_Stand_Loop, Gaze_Loop, Gaze_Sill_Loop,
              Aloof_Stand_Loop; Rest_Loop, Rest_Lie_Down, Rest_Rise (abed, on
              the back), Rest_Side_R_Loop / _L_Loop (on the side).

A lying clip is authored ON THE BED: the figure's root lies on the mattress
top under the hip sockets, the head toward the root's -z. See ANIM.md for
what the game must do with that.
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import carriage  # noqa: E402
import clipio  # noqa: E402
import handmade  # noqa: E402
import rig as rigmod  # noqa: E402

glb = rigmod.glb
FPS = handmade.FPS
UPPER = handmade.UPPER
IDENT = np.array([0.0, 0.0, 0.0, 1.0])
SRC = {"kind": "hand-made", "tool": "spikes/mannequin/anim/p35.py"}
J = rigmod.JOINTS
ARM3 = ("upperarm", "forearm", "hand")
TAU = 2.0 * np.pi


# ---------------------------------------------------------------------------
# small tools
# ---------------------------------------------------------------------------
def E(t, a, b, c, d):
    """An envelope: 0 until a, eased up to 1 at b, held to c, eased back to 0 at d."""
    if t <= a or t >= d:
        return 0.0
    if t < b:
        return handmade.smooth((t - a) / (b - a))
    if t <= c:
        return 1.0
    return handmade.smooth((d - t) / (d - c))


def S(hz, t, ph=0.0):
    return float(np.sin(TAU * hz * t + ph))


def up_of(**kw):
    """{'head': {'x': 3, 'y': -2}} -> the spec handmade.turn takes (x, then y, then z)."""
    return {j.replace("_L", ".L").replace("_R", ".R"): [(a, float(v)) for a, v in d.items() if abs(v) > 1e-9] for j, d in kw.items()}


def hand(at, palm, fingers, elbow, rel="chest"):
    return {"at": at, "palm": palm, "fingers": fingers, "elbow": elbow, "rel": rel}


def mir(h):
    """The right hand as the mirror image of a left-hand spec."""
    return {k: ((-v[0], v[1], v[2]) if k != "rel" else v) for k, v in h.items()}


def bake_layer(au, dur, fn, loop=False, sides=""):
    """fn(t) -> {"up": spec, "pelvis": (x, y, z) m, "hands": {side: spec}, "w": 0..1}.
    Turns from NO CHANGE for every joint; for the arm of each side in `sides`
    the ABSOLUTE local rotations that put the hand where `hands` says, solved
    against the standing trunk turned by this instant's own delta."""
    n = int(round(dur * FPS)) + (0 if loop else 1)
    rot = np.tile(IDENT, (n, len(J), 1))
    pel = np.zeros((n, 3))
    w = np.zeros(n)
    hips0 = au.rig.rest_q[au.rig.idx["hips"]]
    for f in range(n):
        o = fn(f / FPS)
        spec = handmade.both(o.get("up", {}))
        d = {j: handmade.turn(IDENT, spec.get(j)) for j in J}
        if sides:
            ref = {j: glb.quat_mul(au.stand[j], d[j]) for j in UPPER}
            au.place_hands(ref, hips0, np.zeros(3), {s: o["hands"][s] for s in sides})
            for s in sides:
                for b in ARM3:
                    d[f"{b}.{s}"] = ref[f"{b}.{s}"]
            w[f] = float(o.get("w", 1.0))
        for i, j in enumerate(J):
            rot[f, i] = d[j]
        pel[f] = np.asarray(o.get("pelvis", (0.0, 0.0, 0.0)), dtype=float) / au.rig.leg
    return rot, pel, w


def write_layer(name, rot, pel, loop, note, arms="free", w=None, sides="", extra=None):
    ex = {"note": note, "additive": True, "arms": arms}
    if sides:
        ex["placed"] = {"joints": [f"{b}.{s}" for s in sides for b in ARM3], "weight": [round(float(x), 4) for x in w]}
    ex.update(extra or {})
    clipio.write(rigmod.OUT / f"{name}.json", name, rot, pel, FPS, loop, SRC, ex)
    kind = "posture" if loop and rot.shape[0] <= 2 else ("loop" if loop else "beat")
    print(f"{name:22s} {rot.shape[0]:4d} f additive {kind:8s} arms={arms}{' placed ' + sides if sides else ''}")


def mirror_tracks(rot, pel):
    """The same motion with left and right exchanged (the rig's local frames
    are mirror images of each other: a turn (x, y, z, w) mirrors to (x, -y, -z, w))."""
    out = np.empty_like(rot)
    for i, j in enumerate(J):
        src = j[:-1] + ("R" if j.endswith("L") else "L") if j[-2:] in (".L", ".R") else j
        q = rot[:, J.index(src)].copy()
        q[:, 1] *= -1
        q[:, 2] *= -1
        out[:, i] = q
    p = np.array(pel, dtype=float)
    p[:, 0] *= -1
    return out, p


def mirror_sides(sides):
    return "".join("R" if s == "L" else "L" for s in sides)


# ---------------------------------------------------------------------------
# A. MOODS -- one-frame postures. Degrees about each joint's own axes:
# trunk / neck / head +x bends forward, y turns, z tilts; clavicle +z raises,
# +x brings the shoulder forward; upper arm +x forward, +z out; forearm +x
# bends the elbow. `rate` runs the clip underneath (the WALK too, so the
# ghost's 1.5 would be a trot: pulled toward 1); breath, breath_rate, tremble
# as Mood_sad / Mood_angry in handmade.py. Sad and angry stay there.
# ---------------------------------------------------------------------------
MOODS = {
    "happy": dict(
        note="buoyant: the chest open and lifted, the head up and a little tilted, the arms easy and a little off the body",
        up=up_of(spine_lower={"x": -1}, chest={"x": -4}, clavicle={"x": -3, "z": 1}, neck={"x": -1}, head={"x": -5, "z": 4},
                 upperarm={"z": 3, "x": -2}, forearm={"x": 3, "y": -7}),
        pelvis=(0, 0.004, 0.0), mood=dict(rate=1.2, breath=1.3, breath_rate=1.15, tremble=0.0)),
    "afraid": dict(
        note="small and drawn in: hunched, the shoulders up and forward, the head pulled down between them, the hands drawn up before the body; it shakes",
        up=up_of(spine_lower={"x": 4}, spine_mid={"x": 5}, chest={"x": 3}, clavicle={"z": 8, "x": 9}, neck={"x": 8}, head={"x": -3, "y": 6},
                 upperarm={"x": 7, "z": -5}, forearm={"x": 62}, hand={"x": -8}),
        pelvis=(0, -0.008, -0.012), mood=dict(rate=1.25, breath=1.6, breath_rate=1.6, tremble=0.022)),
    "proud": dict(
        note="still and tall: the chest out, the shoulders back and down, the chin up",
        up=up_of(spine_lower={"x": -2}, spine_mid={"x": -1}, chest={"x": -6}, clavicle={"x": -6, "z": -2}, neck={"x": -3}, head={"x": -7},
                 upperarm={"x": -4, "z": 3}),
        pelvis=(0, 0.008, 0.0), mood=dict(rate=0.8, breath=0.9, breath_rate=0.9, tremble=0.0)),
    "shy": dict(
        note="the head down and turned aside, the shoulders in, the trunk turned a little away",
        up=up_of(spine_mid={"x": 3}, chest={"x": 2, "y": -6}, clavicle={"x": 6, "z": 3}, neck={"x": 6, "y": 5}, head={"x": 11, "y": 14, "z": 5},
                 upperarm={"x": 4, "z": -4}, forearm={"x": 12}),
        pelvis=(0, -0.004, -0.004), mood=dict(rate=0.9, breath=1.05, breath_rate=1.05, tremble=0.005)),
    "flirty": dict(
        note="a curve through the body: the hip out, the trunk leaning back over it, a shoulder forward, the head tilted and the chin down",
        up=up_of(spine_lower={"z": 8}, spine_mid={"z": -2}, chest={"z": -7, "y": 8}, clavicle_L={"x": 8}, clavicle_R={"x": -4},
                 neck={"z": 3}, head={"z": 11, "y": -10, "x": 4}, upperarm={"z": 3}, forearm={"x": 8}),
        pelvis=(0.0, 0.0, 0.0), mood=dict(rate=1.05, breath=1.1, breath_rate=1.05, tremble=0.0)),
    "disgust": dict(
        note="drawn back and turned away: the trunk leaning back and twisted off, the head pulled back and aside, the shoulders up",
        up=up_of(spine_lower={"x": -5}, chest={"x": -2, "y": 8}, clavicle={"z": 5}, neck={"x": -6, "y": 6}, head={"x": 4, "y": 16, "z": -5},
                 upperarm={"x": -3, "z": 2}, forearm={"x": 16}),
        pelvis=(0, 0.0, -0.010), mood=dict(rate=0.95, breath=1.0, breath_rate=1.0, tremble=0.006)),
    "uneasy": dict(
        note="on edge: the shoulders raised, the head level and turned well to one side (a look over the shoulder), the trunk turned a little the other way, the hands toward each other",
        up=up_of(spine_lower={"z": -3}, spine_mid={"x": 2}, chest={"y": 5}, clavicle={"z": 6, "x": 3}, neck={"y": -6}, head={"y": -16},
                 upperarm={"x": 5, "z": -3}, forearm={"x": 20}),
        pelvis=(0.0, -0.003, 0.0), mood=dict(rate=1.2, breath=1.25, breath_rate=1.25, tremble=0.010)),
    # THE DEAD: nothing moves. A posture would lift a lying head off the bed, so there is none to speak of.
    "dead": dict(
        note="the dead: no tempo, no breath, no tremble; the head fallen a little to one side",
        up=up_of(head={"y": 12}),
        pelvis=(0, 0, 0), mood=dict(rate=0.0, breath=0.0, breath_rate=0.0, tremble=0.0)),
}


def make_moods(au):
    for name, m in MOODS.items():
        rot, pel, _ = bake_layer(au, 1.0, lambda t, m=m: {"up": m["up"], "pelvis": m["pelvis"]}, loop=True)
        write_layer(f"Mood_{name}", rot[:2], pel[:2], True, f"mood posture ({name}): {m['note']}", arms="free", extra={"mood": m["mood"]})


# ---------------------------------------------------------------------------
# B. BEATS -- additive one-shots. Each: (seconds, arms, placed sides, fn, note)
# ---------------------------------------------------------------------------
# hands PLACED against the head joint (the base of the skull: the eyes are 7 cm
# over it and 11 in front, the mouth level with it and 12 in front; metres on the neutral).
# The ELBOWS are pushed OUT to the side, not down: these rotations are solved on the neutral body and
# played on all of them, and with the elbow tucked the forearm ran up the chest -- 8 to 10 cm inside the
# bust of the stout bodies (p35_check.py, "HANDS"). Do not tuck them again without that check.
EYES_R = hand((-0.025, -0.075, 0.150), (0.1, 0, -1), (0.3, 1, -0.12), (-1, -0.55, 0.5), rel="head")
FACE_L = hand((0.055, -0.085, 0.148), (-0.15, 0, -1), (-0.2, 1, -0.1), (1, -0.55, 0.5), rel="head")
MOUTH_R = hand((-0.030, -0.135, 0.140), (0.15, 0, -1), (0.35, 1, -0.05), (-1, -0.55, 0.5), rel="head")
OVERHEAD_L = hand((0.40, 0.50, 0.04), (0, 0.2, 1), (0.4, 1, 0), (1, -0.2, -0.2), rel="chest")


def b_shake(t):
    k = E(t, 0.0, 0.12, 0.75, 1.1)
    s = S(2.3, t)
    return {"up": up_of(head={"y": 17 * s * k}, neck={"y": 5 * s * k}, chest={"y": -1.5 * s * k})}


def b_laugh(t):
    k = E(t, 0.0, 0.22, 1.2, 1.7)
    b = abs(S(2.6, t))
    return {"up": up_of(head={"x": (-9 + 3 * b) * k}, neck={"x": -3 * k}, chest={"x": (-5 + 2.5 * b) * k}, spine_mid={"x": (-2 + 1.5 * b) * k},
                        clavicle={"z": (4 + 5 * b) * k}, upperarm={"z": 3 * k}, forearm={"x": (6 + 4 * b) * k})}


def b_chuckle(t):
    k = E(t, 0.0, 0.18, 0.7, 1.1)
    b = abs(S(2.3, t))
    return {"up": up_of(head={"x": (5 - 2 * b) * k}, chest={"x": (2 + 1.5 * b) * k}, clavicle={"z": (2 + 3.5 * b) * k})}


def b_giggle(t):
    k = E(t, 0.0, 0.3, 0.85, 1.25)      # (0.3 s up: at 0.2 the placed hand moved a quarter of its way in one frame)
    b = abs(S(3.5, t))
    return {"up": up_of(head={"z": 8 * k, "x": 6 * k}, clavicle={"z": (4 + 2.5 * b) * k}, chest={"y": 4 * k, "x": (2 + b) * k}),
            "hands": {"R": MOUTH_R}, "w": 0.95 * k}


def b_flinch(t):
    k = E(t, 0.0, 0.1, 0.38, 0.85)
    return {"up": up_of(head={"y": 18 * k, "x": 8 * k}, neck={"x": 3 * k}, clavicle={"z": 12 * k, "x": 4 * k}, spine_lower={"x": -6 * k},
                        chest={"x": -3 * k, "y": 8 * k}, upperarm={"x": 12 * k, "z": 6 * k}, forearm={"x": 42 * k}),
            "pelvis": (0, 0, -0.008 * k)}


def b_wince(t):
    k = E(t, 0.0, 0.09, 0.3, 0.75)
    return {"up": up_of(head={"x": 10 * k, "z": 8 * k}, neck={"x": 4 * k}, clavicle_L={"z": 10 * k}, clavicle_R={"z": -5 * k},
                        spine_mid={"x": 4 * k}, chest={"x": 2 * k})}


def b_gasp(t):
    k = E(t, 0.0, 0.14, 0.45, 0.95)
    return {"up": up_of(chest={"x": -7 * k}, spine_mid={"x": -3 * k}, clavicle={"z": 9 * k}, head={"x": -7 * k}, neck={"x": -2 * k},
                        upperarm={"z": 5 * k}, forearm={"x": 18 * k}),
            "pelvis": (0, 0.004 * k, 0)}


def b_startle(t):
    k = E(t, 0.0, 0.07, 0.18, 0.85)
    return {"up": up_of(clavicle={"z": 13 * k}, head={"x": -6 * k}, neck={"x": -3 * k}, spine_lower={"x": -4 * k}, chest={"x": -3 * k},
                        upperarm={"z": 12 * k, "x": -4 * k}, forearm={"x": 30 * k}, hand={"x": -10 * k}),
            "pelvis": (0, 0.008 * k, 0)}


def b_tremble(t):
    k = E(t, 0.0, 0.25, 1.1, 1.5)
    return {"up": up_of(head={"y": 2.2 * S(9, t) * k, "x": 1.4 * S(11, t, 1.0) * k}, clavicle={"z": (3 + 1.6 * S(10, t)) * k},
                        chest={"y": 1.0 * S(8, t, 0.5) * k}, forearm={"x": 3 * S(10.5, t) * k}, hand={"x": 4 * S(12, t, 2.0) * k})}


def b_shiver(t):
    k = E(t, 0.0, 0.25, 1.05, 1.5)
    s = S(7.5, t)
    return {"up": up_of(clavicle={"z": (8 + 1.5 * s) * k, "x": 8 * k}, spine_mid={"x": 4 * k}, chest={"x": 2 * k, "y": 1.6 * s * k},
                        head={"x": 6 * k, "y": 1.5 * s * k}, neck={"x": 3 * k}, upperarm={"x": 6 * k, "z": -4 * k}, forearm={"x": (26 + 2 * s) * k})}


def b_sigh(t):
    a = E(t, 0.0, 0.5, 0.6, 1.0)        # the breath drawn
    b = E(t, 0.6, 1.05, 1.4, 1.9)       # and let go: the chest falls below where it was
    return {"up": up_of(chest={"x": -4 * a + 5 * b}, spine_mid={"x": -1.5 * a + 3 * b}, clavicle={"z": 5 * a - 4 * b},
                        head={"x": -2 * a + 7 * b}, neck={"x": 3 * b})}


def b_slump(t):
    k = E(t, 0.0, 0.6, 1.4, 2.1)
    return {"up": up_of(spine_lower={"x": 8 * k}, spine_mid={"x": 8 * k}, chest={"x": 6 * k}, neck={"x": 10 * k}, head={"x": 12 * k},
                        clavicle={"z": -6 * k, "x": 8 * k}, upperarm={"x": 5 * k}, forearm={"x": 4 * k}),
            "pelvis": (0, -0.010 * k, -0.008 * k)}


def b_weep(t):
    k = E(t, 0.0, 0.55, 2.1, 2.9)
    s = S(2.4, t)
    return {"up": up_of(neck={"x": 8 * k}, head={"x": 13 * k}, spine_mid={"x": 4 * k}, chest={"x": (4 + 1.2 * s) * k},
                        clavicle={"z": (2 + 2 * s) * k, "x": 4 * k}),
            "hands": {"R": EYES_R}, "w": E(t, 0.0, 0.5, 2.15, 2.9)}


def b_sob(t):
    k = E(t, 0.0, 0.6, 2.2, 3.0)
    j = abs(S(1.3, t))
    return {"up": up_of(spine_lower={"x": 7 * k}, spine_mid={"x": 8 * k}, chest={"x": (5 + 2.5 * j) * k}, neck={"x": 10 * k}, head={"x": 13 * k},
                        clavicle={"z": (2 + 6 * j) * k, "x": 6 * k}),
            "hands": {"L": FACE_L, "R": mir(FACE_L)}, "w": E(t, 0.0, 0.55, 2.25, 3.0)}


def b_bristle(t):
    k = E(t, 0.0, 0.2, 0.85, 1.3)
    v = S(15, t)
    return {"up": up_of(chest={"x": -6 * k}, spine_lower={"x": -2 * k}, clavicle={"z": 7 * k, "x": -4 * k}, neck={"x": 6 * k},
                        head={"x": (-2 + 0.6 * v) * k}, upperarm={"z": 7 * k}, forearm={"x": 14 * k}, hand={"x": 10 * k})}


def b_stretch(t):
    k = E(t, 0.0, 0.9, 1.8, 2.8)
    return {"up": up_of(chest={"x": -9 * k}, spine_mid={"x": -5 * k}, spine_lower={"x": -3 * k}, neck={"x": -4 * k}, head={"x": -8 * k},
                        clavicle={"z": 14 * k}),
            "hands": {"L": OVERHEAD_L, "R": mir(OVERHEAD_L)}, "w": k}


def b_fidget(t):
    k = E(t, 0.0, 0.3, 1.5, 1.9)
    a = S(2.1, t)
    b = S(1.3, t, 1.0)
    return {"up": up_of(forearm_L={"y": 10 * a * k}, forearm_R={"y": 10 * a * k}, hand_L={"x": 9 * a * k}, hand_R={"x": -9 * a * k},
                        upperarm_L={"x": 2 * b * k}, head={"y": 7 * b * k, "x": 3 * k}, chest={"y": 2 * b * k}, spine_lower={"z": 1.5 * b * k})}


def b_sniff(t):
    k = E(t, 0.0, 0.1, 0.65, 0.9)
    p = E(t, 0.09, 0.18, 0.2, 0.3) + E(t, 0.4, 0.5, 0.52, 0.62)
    return {"up": up_of(head={"x": 3 * k - 5 * p, "z": 3 * k}, clavicle={"z": 5 * p}, chest={"x": -2 * p})}


def b_incline(t):
    k = E(t, 0.0, 0.5, 1.0, 1.7)
    return {"up": up_of(spine_lower={"x": 8 * k}, spine_mid={"x": 4 * k}, neck={"x": 4 * k}, head={"x": 10 * k})}


def b_talk(t):
    k = E(t, 0.0, 0.3, 0.9, 1.3)
    a = S(1.6, t)
    return {"up": up_of(head={"x": 2 * a * k, "y": -3 * k}, upperarm_R={"x": 9 * k, "z": -3 * k}, forearm_R={"x": (38 + 6 * a) * k, "y": 28 * k},
                        hand_R={"x": -10 * k})}


def b_duck(t):
    k = E(t, 0.0, 0.3, 1.0, 1.5)
    return {"up": up_of(head={"x": 9 * k, "y": 10 * k, "z": 4 * k}, neck={"x": 4 * k}, clavicle={"x": 5 * k, "z": 3 * k},
                        chest={"x": 2 * k, "y": -4 * k}),
            "pelvis": (0, -0.004 * k, 0)}


def b_perk(t):
    k = E(t, 0.0, 0.2, 0.8, 1.3)
    return {"up": up_of(spine_lower={"x": -2 * k}, chest={"x": -5 * k}, clavicle={"x": -4 * k}, neck={"x": -2 * k}, head={"x": -5 * k}),
            "pelvis": (0, 0.006 * k, 0)}


def b_look(t):
    k = E(t, 0.0, 0.4, 1.5, 2.0)
    return {"up": up_of(spine_lower={"x": 2 * k}, chest={"x": 1 * k}, neck={"x": 1 * k}, head={"x": -2 * k})}


BEATS = {
    "Add_Shake": (1.1, "free", "", b_shake, "the head shaken: no"),
    "Add_Laugh": (1.7, "free", "", b_laugh, "a laugh: the head back, the chest lifted, the shoulders bouncing"),
    "Add_Chuckle": (1.1, "free", "", b_chuckle, "a chuckle: the head a little down, the shoulders bouncing small"),
    "Add_Giggle": (1.25, "placed", "R", b_giggle, "a giggle: the head tilted and ducked, the shoulders quick, the right hand to the mouth"),
    "Add_Flinch": (0.85, "free", "", b_flinch, "a flinch: the head turned off and down, the shoulders up, the trunk pulled back, the forearms coming up"),
    "Add_Wince": (0.75, "free", "", b_wince, "a wince: the head ducked and tilted, one shoulder up"),
    "Add_Gasp": (0.95, "free", "", b_gasp, "a gasp: the chest and shoulders lifted sharply, the head back"),
    "Add_Startle": (0.85, "free", "", b_startle, "a start: the shoulders and arms jump, the head snaps back"),
    "Add_Tremble": (1.5, "small", "", b_tremble, "trembling: a small fast shake of the head, shoulders and hands"),
    "Add_Shiver": (1.5, "free", "", b_shiver, "a shiver: drawn in, the shoulders up and forward, shaking"),
    "Add_Sigh": (1.9, "free", "", b_sigh, "a sigh: the breath drawn, then let go and the chest and head falling"),
    "Add_Slump": (2.1, "free", "", b_slump, "a slump: the whole trunk rounding and the head hanging"),
    "Add_Weep": (2.9, "placed", "R", b_weep, "weeping: the head bowed, the right hand over the eyes, the shoulders shaking a little"),
    "Add_Sob": (3.0, "placed", "LR", b_sob, "sobbing: the face in both hands, the trunk folded, the shoulders jolting"),
    "Add_Bristle": (1.3, "free", "", b_bristle, "bristling: drawn up, the shoulders raised and set back, the chin down, the arms off the body"),
    "Add_Stretch": (2.8, "placed", "LR", b_stretch, "a stretch: both arms up and out overhead, the back arched, the head back"),
    "Add_Fidget": (1.9, "small", "", b_fidget, "fidgeting: the hands worrying at each other, the head glancing aside, the weight shifting"),
    "Add_Sniff": (0.9, "free", "", b_sniff, "a sniff: two small quick lifts of the head and shoulders"),
    "Add_Incline": (1.7, "free", "", b_incline, "a bow or a curtsey made WITHOUT the feet (seated, kneeling, abed): the trunk and head inclined"),
    "Add_Talk": (1.3, "free", "", b_talk, "a speaking gesture: the right forearm lifted, the palm turning up"),
    # made for the emote table (p35_emotes.py) only; checked by numbers (p35_check.py), never rendered
    "Add_Duck": (1.5, "free", "", b_duck, "a shy duck: the head down and turned aside, the shoulders in"),
    "Add_Perk": (1.3, "free", "", b_perk, "drawing up: the chest and the head lifted, the shoulders back"),
    "Add_Look": (2.0, "free", "", b_look, "a held look: a small lean toward what is looked at, the head level and still (the game turns the head)"),
}


def make_beats(au):
    for name, (dur, arms, sides, fn, note) in BEATS.items():
        rot, pel, w = bake_layer(au, dur, fn, sides=sides)
        write_layer(name, rot, pel, False, f"additive beat: {note}", arms=arms, w=w, sides=sides)


# ---------------------------------------------------------------------------
# E. LISTEN styles and the PAIRED upper-body additives -- additive LOOPS
# ---------------------------------------------------------------------------
def l_sway(t):
    s = S(1 / 5.7, t)
    return {"up": up_of(spine_lower={"z": 1.6 * s}, chest={"z": 2.6 * s, "y": 2.2 * s}, neck={"z": -1.2 * s},
                        head={"z": -1.0 * s, "x": 1.2 * S(2 / 5.7, t)}),
            "pelvis": (0.005 * s, 0, 0)}


def l_clap(t):
    c = max(0.0, S(1 / 1.2, t)) ** 6           # the hands come together sharply, twice a loop
    s = S(1 / 2.4, t)
    gap = 0.022 + 0.105 * (1 - c)
    left = hand((gap, -0.04, 0.35), (-1, 0, 0), (0, 0.6, 0.8), (1, -0.6, 0.15))     # well before the chest, the elbows out (see EYES_R)
    return {"up": up_of(head={"x": 2 + 4 * c}, chest={"z": 1.5 * s, "y": 1.2 * s}, spine_lower={"z": 1.0 * s}),
            "hands": {"L": left, "R": mir(left)}, "w": 1.0}


def p_embrace(t):
    b = S(1 / 4.0, t)
    return {"up": up_of(spine_lower={"x": 4}, chest={"x": 3 + 0.5 * b}, neck={"x": 3}, head={"z": 10, "y": -8, "x": 4}),
            # 2026-11-15 (bug 20261115-001259, the user: "the arms don't hold
            # inward quite so tightly"): the hands no longer cross the midline
            # (they were at x -0.02 / +0.04, wrists over each other behind a
            # partner who is not there); they rest a hand's width either side
            # of it, the elbows a little wider. The game stands the pair closer
            # in the same change (InteriorTier heldGapFor).
            "hands": {"L": hand((0.12, -0.03, 0.39), (0, 0, -1), (-1, 0.1, 0.2), (1, -0.6, 0.1)),
                      "R": hand((-0.09, -0.10, 0.37), (0, 0, -1), (1, 0.1, 0.2), (-1, -0.6, 0.1))}, "w": 1.0}


def p_kneel_hands(t):
    """2026-11-15 (kneel_before_standing): kneeling close before a standing
    partner, the hands forward and low on the front of his hips/thighs -- not
    the embrace's chest-high hug, which is what the kneeler took before.
    Solved against the standing trunk like every placed layer; the kneel
    clip's trunk is upright, so the hands land at the kneeler's chest height
    a little below, ~0.34 m out: a standing man's upper thighs at kneel_up's
    0.5 m (InteriorTier shapeFor)."""
    b = S(1 / 4.5, t)
    left = hand((0.17, -0.12 + 0.004 * b, 0.33), (-0.2, 0, 1), (0.25, 0.95, 0.1), (1, -1, -0.3))
    return {"up": up_of(spine_lower={"x": 3}, chest={"x": 2 + 0.4 * b}, neck={"x": -6}, head={"x": -10}),
            "hands": {"L": left, "R": mir(left)}, "w": 1.0}


def p_kneel_waist(t):
    """2026-11-15 (the `waist` variant): kneeling closer (0.3 m), the hands on
    the sides of his hips, a little wider and nearer than p_kneel_hands."""
    b = S(1 / 4.5, t)
    left = hand((0.20, -0.10 + 0.004 * b, 0.22), (-1, 0, 0.4), (0.1, 0.95, 0.2), (1, -1, -0.4))
    return {"up": up_of(spine_lower={"x": 4}, chest={"x": 3 + 0.4 * b}, neck={"x": -6}, head={"x": -12}),
            "hands": {"L": left, "R": mir(left)}, "w": 1.0}


def p_kiss(t):
    b = S(1 / 4.0, t)
    left = hand((0.20, -0.06, 0.36), (-1, 0, 0.2), (0, 0.1, 1), (0.6, -1, -0.1))
    return {"up": up_of(spine_lower={"x": 5}, chest={"x": 3 + 0.4 * b}, neck={"x": 6}, head={"x": -6, "z": 12}),
            "hands": {"L": left, "R": mir(left)}, "w": 1.0}


def p_handhold(t):
    b = S(1 / 5.0, t)
    return {"up": up_of(head={"y": 7, "z": 1.0 * b}),
            "hands": {"L": hand((0.40, -0.03 + 0.004 * b, 0.06), (-0.5, 0, -1), (0.75, -0.65, 0.1), (0.3, 0, -1), rel="pelvis")}, "w": 1.0}


def p_dance(t):
    s = S(1 / 3.0, t)
    s2 = S(1 / 6.0, t)
    return {"up": up_of(spine_lower={"z": -1.8 * s}, chest={"z": 2.5 * s, "y": 3 * s2}, head={"z": 3 * s, "x": -2}),
            "pelvis": (0.006 * s, 0, 0),
            "hands": {"L": hand((0.40, 0.02 + 0.02 * s, 0.22), (-0.35, 0, 1), (0.5, 0.85, 0.2), (1, -0.6, -0.2)),      # out to the side: the joined hands
                      "R": hand((-0.12, -0.20, 0.40), (0.2, 0, -1), (1, 0.1, 0.2), (-1, -0.5, 0.1))}, "w": 1.0}      # forward: the partner's waist


LOOPS = {
    # name: (seconds, sides, fn, mirrored copy's name or None, note)
    "Listen_Sway": (5.7, "", l_sway, None, "a listener keeping time: a slow sway of the chest and head (additive loop)"),
    "Listen_Clap": (2.4, "LR", l_clap, None, "a listener clapping in time: the hands before the chest, two claps a loop, a nod on each (additive loop, placed arms)"),
    "Pair_Embrace": (4.0, "LR", p_embrace, None, "paired, upper body only: both arms forward and round, the head to one side (no partner is reached)"),
    "Pair_Kiss": (4.0, "LR", p_kiss, None, "paired, upper body only: leaning in, the head tilted and lifted, the hands forward at a partner's arms"),
    "Pair_Handhold_L": (5.0, "L", p_handhold, "Pair_Handhold_R", "paired, upper body only: the LEFT hand out low to a partner at that side"),
    "Pair_Kneel_Hands": (4.5, "LR", p_kneel_hands, None, "paired, upper body only: kneeling before a standing partner, the hands low on the front of his hips (kneel_up)"),
    "Pair_Kneel_Waist": (4.5, "LR", p_kneel_waist, None, "paired, upper body only: kneeling close before a standing partner, the hands on the sides of his hips (kneel_waist)"),
    "Pair_Dance": (6.0, "LR", p_dance, "Pair_Dance_Mirror", "paired, upper body only: a slow sway, the left hand out and raised (the joined hands), the right forward at a partner's waist"),
}


def make_loops(au, want):
    for name, (dur, sides, fn, mirrored, note) in LOOPS.items():
        if not name.startswith(want):
            continue
        rot, pel, w = bake_layer(au, dur, fn, loop=True, sides=sides)
        arms = "placed" if sides else "free"
        write_layer(name, rot, pel, True, f"additive loop: {note}", arms=arms, w=w, sides=sides)
        if mirrored:
            r2, p2 = mirror_tracks(rot, pel)
            write_layer(mirrored, r2, p2, True, f"additive loop: {note} -- MIRRORED (left and right exchanged)", arms=arms, w=w, sides=mirror_sides(sides))


# ---------------------------------------------------------------------------
# C. WHOLE-BODY ONE-SHOTS (keyed; the legs solved from the pelvis to the feet)
# ---------------------------------------------------------------------------
def recoil(au):
    """A half step back and away: the right foot goes back, the weight after
    it, the trunk leans off, the hands come up open before the chest; held,
    then the foot comes home."""
    guard = hand((0.17, -0.03, 0.30), (0, 0.1, 1), (-0.15, 1, 0.15), (0.7, -1, -0.2))
    back = {"dz": -0.30, "dx": -0.02, "yaw": -10}
    away = {
        "up": up_of(spine_lower={"x": -6}, chest={"x": -4}, clavicle={"z": 8}, neck={"x": 2}, head={"x": 3}),
        "hands": {"L": guard, "R": mir(guard)},
        "hips": [("x", -5)],
        "pelvis": (-0.01, -0.02, -0.16),
        "feet": {"R": back, "L": {"knee": (0.1, 0, 1.0)}},
    }
    return [
        {"t": 0.0},
        {"t": 0.28, **away, "feet": {"R": {**back, "hop": 0.045}, "L": {"knee": (0.1, 0, 1.0)}}, "ease": "out"},
        {"t": 0.8, **away},
        {"t": 1.3, "feet": {"R": {"hop": 0.035}}},
        {"t": 1.45},
    ], False


def stomp(au):
    """The right foot lifted and driven down hard, the trunk thrown forward
    over it, the arms stiff at the sides; held a beat, and back."""
    up_ = {
        "up": up_of(spine_lower={"x": -3}, chest={"x": -3}, clavicle={"z": 6}, head={"x": -2}, upperarm={"x": -8, "z": 7}, forearm={"x": 28}),
        "pelvis": (0.035, 0.0, -0.01),
        "feet": {"R": {"dz": 0.05, "lift": 0.17, "pitch": 12, "knee": (-0.1, 0, 1.0)}},
    }
    down = {
        "up": up_of(spine_lower={"x": 7}, spine_mid={"x": 3}, chest={"x": 2}, clavicle={"z": 4, "x": 3}, neck={"x": 4}, head={"x": 6},
                    upperarm={"x": -6, "z": 11}, forearm={"x": 8}, hand={"x": 12}),
        "hips": [("x", 5)],
        "pelvis": (0.012, -0.035, 0.0),
        "feet": {"R": {"dz": 0.10, "knee": (-0.15, 0, 1.0)}, "L": {"knee": (0.15, 0, 1.0)}},
    }
    return [
        {"t": 0.0},
        {"t": 0.34, **up_},
        {"t": 0.48, **down, "ease": "in"},
        {"t": 0.85, **down},
        {"t": 1.3, "feet": {"R": {"hop": 0.03}}},
        {"t": 1.4},
    ], False


ONESHOTS = {
    "Recoil": (recoil, "a recoil: a half step back, the trunk leaning away, the hands up open; then home"),
    "Stomp": (stomp, "a stomp: the right foot lifted and driven down, the trunk thrown forward"),
}


# ---------------------------------------------------------------------------
# D / E. SOLO HELD POSES, standing (each a carriage-style idle: the posture,
# the stance, the weight drifting; hands PLACED and held)
# ---------------------------------------------------------------------------
def _hearth(v):
    left = hand((0.14, -0.13 + 0.012 * v, 0.36 + 0.015 * v), (0.0, -0.45, 1), (0.1, 0.85, 0.5), (0.6, -1, -0.2))
    right = mir(hand((0.14, -0.13 - 0.012 * v, 0.36 - 0.015 * v), (0.0, -0.45 - 0.25 * v, 1), (0.1, 0.85, 0.5), (0.6, -1, -0.2)))
    return {"L": left, "R": right}


def warm(au):
    """Hands held open to a fire: a small lean, the palms out and down toward
    the hearth, almost still (one hand turns a little, the weight drifts)."""
    def key(t, v):
        return {"t": t, "up": up_of(spine_lower={"x": 3}, chest={"x": 2, "y": 0.6 * v}, neck={"x": 3}, head={"x": 7, "y": -1.0 * v}),
                "hands": _hearth(v), "hips": [("x", 2), ("y", 0.8 * v)], "pelvis": (0.007 * v, -0.005, -0.02),
                "feet": {"L": {"dx": 0.02, "yaw": 6}, "R": {"dx": -0.02, "yaw": -6}}}
    return [key(0.0, 1), key(3.0, -1), key(6.0, 1)], True


def work(au):
    """Standing work at a bench: bent a little over it, the head down to the
    hands; the left hand steadies, the right works back and forth."""
    def key(t, r, v):
        return {"t": t, "up": up_of(spine_lower={"x": 6}, spine_mid={"x": 3}, chest={"x": 3, "y": 1.5 * v}, neck={"x": 6}, head={"x": 12, "y": -2 * v}),
                "hands": {"L": hand((0.13, 0.955, 0.30 + 0.01 * v), (0, -1, 0), (-0.2, -0.05, 1), (1, -0.3, -0.5), rel="floor"),
                          "R": hand((-0.13, 0.955 + 0.02 * r, 0.26 + 0.11 * r), (0, -1, 0), (0.2, -0.05, 1), (-1, -0.3, -0.5), rel="floor")},
                "hips": [("x", 6)], "pelvis": (0.004 * v, -0.008, -0.05),
                "feet": {"L": {"dx": 0.03, "yaw": 7}, "R": {"dx": -0.03, "yaw": -7}}}
    return [key(0.0, 0, 1), key(0.8, 1, 1), key(1.6, 0, -1), key(2.4, 1, -1), key(3.2, 0, 1)], True


GAZE = dict(      # a carriage-style row (carriage.stand_keys): standing at a window, the hands joined behind the back
    up=up_of(chest={"x": -3}, clavicle={"x": -6}, neck={"x": -1}, head={"x": -3}),
    hands={"L": hand((0.035, 0.02, -0.155), (0, 0, -1), (-0.8, -0.6, 0), (1, 0.2, -0.6), rel="pelvis"),
           "R": hand((-0.035, 0.04, -0.185), (0, 0, -1), (0.8, -0.6, 0), (-1, 0.2, -0.6), rel="pelvis")},
    stand=dict(feet={"L": {"dx": 0.01, "yaw": 7}, "R": {"dx": -0.01, "yaw": -7}}, sway=0.010, period=10.0),
)
GAZE_SILL = dict(  # the hands resting on a sill (0.97 m on the neutral: 1.11 leg lengths), a small lean on them
    up=up_of(spine_lower={"x": 3}, chest={"x": -1}, neck={"x": -2}, head={"x": -4}),
    hands={"L": hand((0.20, 1.00, 0.30), (0, -1, 0), (-0.2, 0, 1), (1, -0.5, -0.4), rel="floor"),
           "R": hand((-0.20, 1.00, 0.30), (0, -1, 0), (0.2, 0, 1), (-1, -0.5, -0.4), rel="floor")},
    stand=dict(rest=(0.0, -0.004, -0.04), hips=[("x", 5)], feet={"L": {"dx": 0.01, "yaw": 6}, "R": {"dx": -0.01, "yaw": -6}}, sway=0.008, period=9.0),
)
ALOOF = dict(     # arms closed across the chest, the head turned off, the weight on one leg (the tier turns the BODY away)
    up=up_of(chest={"x": 1, "y": 5}, clavicle={"x": 3}, neck={"y": 6}, head={"x": 4, "y": 22}),
    hands={"R": hand((0.10, -0.13, 0.155), (0, 0, -1), (1, 0.15, -0.1), (-1, -0.6, 0.1)),
           "L": hand((-0.09, -0.17, 0.185), (0, 0, -1), (-1, 0.15, -0.1), (1, -0.6, 0.1))},
    stand=dict(rest=(0.030, -0.006, 0.0), hips=[("y", -3)], up=up_of(spine_lower={"z": -2}),
               feet={"L": {"yaw": 5}, "R": {"dz": 0.05, "dx": -0.01, "yaw": -15, "knee": (-0.3, 0, 1.0)}}, sway=0.008, period=7.0),
)

SOLO = {
    # name: (keys function, arms_free, note)
    "Warm_Stand_Loop": (warm, 0, "pose `warm`: standing at a hearth, the hands held open toward the fire"),
    "Work_Stand_Loop": (work, 0, "pose `work`: standing work, the hands busy at bench height (0.93 m on the neutral)"),
    "Gaze_Loop": (lambda au: carriage.stand_keys(GAZE), 0, "pose `gaze`: standing at a window or outlook, still, the hands joined behind the back"),
    "Gaze_Sill_Loop": (lambda au: carriage.stand_keys(GAZE_SILL), 0, "pose `gaze`: standing at a window, the hands resting on the sill (0.97 m on the neutral, 0.2-0.4 m before the root)"),
    "Aloof_Stand_Loop": (lambda au: carriage.stand_keys(ALOOF), 0, "pose `aloof`: standing, the arms closed across the chest, the head turned off (the tier turns the body away)"),
}


# ---------------------------------------------------------------------------
# D. REST -- lying abed. Authored ON the bed: the root lies on the mattress
# top under the hip sockets, the head toward the root's -z, the feet +z.
# ---------------------------------------------------------------------------
TRUNK_J = ("hips", "spine_lower", "spine_mid", "chest", "neck", "head", "clavicle.L", "clavicle.R", "upperarm.L", "upperarm.R", "thigh.L", "thigh.R")


def _on_bed(au, key, joints=TRUNK_J):
    """The key with its pelvis height solved so the body just rests on y = 0,
    the hip sockets over the root."""
    sr = au.rig.socket_rest
    key = {**key, "pelvis": (0.0, -0.7, -sr[2])}
    y = au.fit_pelvis_y(key, joints, lo=-0.86, hi=-0.3)
    key["pelvis"] = (0.0, y, -sr[2])
    return key


def _side_hand(x, z):
    """A hand lying on the bed beside the body (the bed is the `floor` here)."""
    return hand((x, 0.045, z), (0, -1, 0), (0.15 if x > 0 else -0.15, 0, 1), (1.0 if x > 0 else -1.0, 0.3, 0.0), rel="floor")


def _rest_lying(au):
    """On the back: the legs out with a soft knee, the toes up, the arms on
    the bed at the sides, the head on a pillow's worth of tilt."""
    return _on_bed(au, {
        "hips": [("x", -90)],
        "up": up_of(spine_lower={"x": 2}, neck={"x": 7}, head={"x": 7}),
        "hands": {"L": _side_hand(0.30, -0.02), "R": _side_hand(-0.30, -0.02)},
        "feet": {s: {"dz": 0.765, "dx": 0.02 if s == "L" else -0.02, "lift": 0.0, "pitch": -62, "knee": (0.0, 1.0, 0.1)} for s in "LR"},
    })


def _rest_sitting(au):
    """Sitting up in the bed: the legs out along it with the knees a little
    raised, the trunk upright, the hands on the bed beside the hips."""
    return _on_bed(au, {
        "hips": [("x", -10)],
        "up": up_of(spine_lower={"x": 8}, spine_mid={"x": 4}, head={"x": 2}),
        "hands": {"L": _side_hand(0.27, -0.14), "R": _side_hand(-0.27, -0.14)},
        "feet": {s: {"dz": 0.70, "dx": 0.02 if s == "L" else -0.02, "lift": 0.0, "pitch": -50, "knee": (0.0, 1.0, 0.0)} for s in "LR"},
    }, joints=("hips", "thigh.L", "thigh.R"))


def _rest_half(au, lying, sitting):
    """Half way down: the trunk at 50 degrees, the chin tucked, the hands taking the weight."""
    y = 0.5 * (lying["pelvis"][1] + sitting["pelvis"][1]) + 0.01
    return {
        "hips": [("x", -52)],
        "up": up_of(spine_lower={"x": 10}, spine_mid={"x": 4}, neck={"x": 10}, head={"x": 8}),
        "hands": {"L": _side_hand(0.30, -0.10), "R": _side_hand(-0.30, -0.10)},
        "pelvis": (0.0, y, lying["pelvis"][2]),
        "feet": {s: {"dz": 0.735, "dx": 0.02 if s == "L" else -0.02, "lift": 0.0, "pitch": -56, "knee": (0.0, 1.0, 0.05)} for s in "LR"},
    }


def rest_loop(au):
    k = _rest_lying(au)
    return [{"t": 0.0, **k}, {"t": 2.0, **k}], True


def rest_lie_down(au):
    lying, sitting = _rest_lying(au), _rest_sitting(au)
    return [{"t": 0.0, **sitting}, {"t": 0.9, **_rest_half(au, lying, sitting), "ease": "in"}, {"t": 1.8, **lying, "ease": "out"}, {"t": 2.0, **lying}], False


def rest_rise(au):
    lying, sitting = _rest_lying(au), _rest_sitting(au)
    return [{"t": 0.0, **lying}, {"t": 0.9, **_rest_half(au, lying, sitting), "ease": "in"}, {"t": 1.7, **sitting, "ease": "out"}, {"t": 1.8, **sitting}], False


REST = {
    "Rest_Loop": (rest_loop, "pose `rest`: lying abed on the back, the arms at the sides"),
    "Rest_Lie_Down": (rest_lie_down, "pose `rest`: from sitting up IN the bed, down onto the back"),
    "Rest_Rise": (rest_rise, "pose `rest`: from lying on the back, up to sitting in the bed"),
}


def rest_side(au, roll=82.0):
    """On the RIGHT side (side_r): the pose is made UPRIGHT -- a little curled,
    the knees drawn up, the under arm before the face, the upper arm down to
    the bed before the chest -- and then laid over whole (_laid)."""
    return _laid(au, au.expand({
        "up": up_of(spine_lower={"x": 8}, spine_mid={"x": 5}, neck={"x": 4, "z": 6}, head={"x": 4}),
        "hands": {"R": hand((-0.16, -0.01, 0.23), (1, 0, 0), (0, 1, 0.2), (0, -0.3, 1), rel="head"),
                  "L": hand((-0.15, -0.11, 0.31), (-1, 0, 0), (0, 0.5, 0.85), (0.3, -0.2, 1), rel="chest")},
        # the UPPER (left) leg comes forward and ACROSS the under one, its knee toward the bed: keyed at
        # hip width it stood in the air a hand over the under leg once the body was laid over
        "feet": {"L": {"dz": 0.24, "dx": -0.16, "lift": 0.20, "pitch": 30, "knee": (-0.6, 0, 1.0)}, "R": {"dz": 0.0, "lift": 0.12, "pitch": 30, "knee": (0, 0, 1.0)}},
    }), roll)


def rest_prone(au):
    """FACE DOWN (pose `prone`: on_top / underneath's upper body, bed-council
    B2.2), the head to the root's -z like Rest_Loop -- the same bed heading, so
    the game turns it no half round. Made upright -- the back a little arched
    (the chest raised off the one beneath), the head lifted and turned to one
    side, the forearms forward on his shoulders either side of his head, the
    legs long, the toes pointed -- and laid over face down (rolled 180)."""
    prop = hand((0.17, 0.26, 0.15), (0, 0, 1), (0, 1, 0.15), (1, -0.5, 0.4), rel="chest")
    return _laid(au, au.expand({
        "up": up_of(spine_lower={"x": -2}, spine_mid={"x": -4}, chest={"x": -4}, neck={"x": -8}, head={"x": -10, "y": 20}),
        "hands": {"L": prop, "R": mir(prop)},
        "feet": {s: {"dx": 0.02 if s == "L" else -0.02, "lift": -0.17, "pitch": 62} for s in "LR"},
    }), 180.0)


def _laid(au, key, roll):
    """An UPRIGHT key laid over whole: every local rotation stays, only the
    hips' turns (root-relative) and the pelvis's place change. Lie back, then
    roll `roll` degrees about the body's long axis (82: on the right side;
    180: face down). The lowest body point rests on y = 0, the hip sockets
    over the root, the head toward -z."""
    r = au.rig
    W, sock, _ = au.solve(key["up"], key["hips"], key["pelvis"], key["feet"])
    cz, sz = np.cos(np.radians(roll)), np.sin(np.radians(roll))
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1.0]])           # roll about the body's long axis: the right side goes down
    G = Rz @ handmade.rot_x(-90)                                      # lie back, then roll
    W2 = np.einsum("ab,jbc->jac", G, W)
    W2[r.idx["root"]] = np.eye(3)
    rot = r.locals_from_world(W2[None])
    pel = (G @ sock)[None] / r.leg
    R, P = clipio.pose_rig(r, rot, pel)
    low = float(r.skin_y(R, P).min())
    pel = np.array([[0.0, pel[0][1] - low / r.leg, 0.0]])
    return np.repeat(rot, 2, axis=0), np.repeat(pel, 2, axis=0)


# ---------------------------------------------------------------------------
# F. THE BIND HOLDS (bed-council BB; the names, the contacts and which shape
# each draws: logs/arm-outdoors/CLIP_CONTRACT.md). One body's half of a
# two-body hold that no seat, kneel or lying clip could be bent into.
# ---------------------------------------------------------------------------
# The lying partner's hips, top to mattress: what InteriorTier.shapeFor sets an
# astride rider ON (depthOf(partner) * 0.9 = 0.17 * 1.7 m * 0.9).
ASTRIDE_DROP = 0.26


def _astride(au):
    """ASTRIDE a lying partner (pose `astride`, B2.3), facing their head: the
    root is the TOP of their hips, which the sit bones rest on; the knees go
    down either side of them onto the mattress ASTRIDE_DROP below, the shins
    back along it, the trunk leaning in, the hands on their chest."""
    sr = au.rig.socket_rest
    on_chest = hand((0.12, 0.03, 0.40), (0, -1, 0.1), (-0.1, -0.15, 1), (1, -0.1, -0.5), rel="floor")
    key = {
        "up": up_of(spine_lower={"x": 8}, spine_mid={"x": 4}, chest={"x": 2}, neck={"x": 6}, head={"x": 12}),
        "hips": [("x", 20)],
        "hands": {"L": on_chest, "R": mir(on_chest)},
        "pelvis": (0.0, -0.7, -sr[2]),
        "feet": {s: {"dx": 0.18 if s == "L" else -0.18, "dz": -0.26, "lift": -ASTRIDE_DROP + 0.028, "pitch": 160,
                     "knee": (0.7 if s == "L" else -0.7, -0.4, 0.6)} for s in "LR"},
    }
    key["pelvis"] = (0.0, au.fit_pelvis_y(key, ("hips",), lo=-0.95, hi=-0.4), -sr[2])
    return key


def _all_fours(au):
    """ON HANDS AND KNEES (pose `all_fours`, kneeling_forward's role 0, B5.3):
    the plain kneel's legs (the shins back along the floor), the knees a little
    apart under the hips, the trunk tipped forward near level, the hands flat
    on the floor under the shoulders, the head lifted to look ahead."""
    flat = hand((0.15, 0.02, 0.40), (0, -1, 0.05), (0.05, 0, 1), (0.2, 0.1, -1), rel="floor")
    key = {
        "up": up_of(spine_lower={"x": -3}, spine_mid={"x": -3}, chest={"x": 2}, neck={"x": -20}, head={"x": -18}),
        "hips": [("x", 80)],
        "hands": {"L": flat, "R": mir(flat)},
        "pelvis": (0.0, -0.4, -0.10),
        "feet": {s: {**handmade._SHIN_BACK, "dx": 0.05 if s == "L" else -0.05} for s in "LR"},
    }
    key["pelvis"] = (0.0, au.fit_pelvis_y(key, ("thigh.L", "shin.L", "thigh.R", "shin.R")), -0.10)
    return key


def _breathing(key, t_mid=1.4, t_end=3.0):
    """A held pose's loop: a breath drawn at t_mid (the chest lifted a little), out again."""
    breath = {**key, "up": carriage.merge_up(key["up"], up_of(chest={"x": -2.0}, neck={"x": 1.0}))}
    return [{"t": 0.0, **key}, {"t": t_mid, **breath}, {"t": t_end, **key}], True


# THE LAP RIDER (B1.6): the carriage seat (carriage.sit_pose, so the game's
# SEAT_BACK / SEAT_UP place it as every seat), bent to the lap. The host is the
# carriage seat under Pair_Embrace (lap_host).
LAP_SIDE = dict(       # across his lap, he at her RIGHT (shapeFor turns her 90 deg off him): the chest turned to him
    sit=dict(up=up_of(spine_lower={"y": -8}, spine_mid={"y": -10, "x": 2}, chest={"y": -12}, neck={"y": -6}, head={"y": -10, "x": 4, "z": -4}),
             # (chest-relative, in the TURNED chest's frame: he is ahead and to the right of it)
             hands={"R": hand((-0.23, 0.22, 0.28), (0.5, 0, -0.8), (0.6, 0.2, -0.3), (-1, 0.3, 0.2)),        # round behind his neck
                    "L": hand((0.03, 0.06, 0.21), (-0.3, 0, 1), (0, 1, 0.1), (1, -1, -0.2))},               # on his chest
             knee=(0.05, 0.3, 1.0)),
    stand=dict(feet={"L": {"dx": -0.04, "dz": 0.06}, "R": {"dx": 0.04, "dz": 0.06}}),
)
LAP_FACE = dict(       # facing him, astride his thighs: the knees wide about his hips, the arms about his neck
    sit=dict(up=up_of(spine_lower={"x": 4}, chest={"x": 3}, neck={"x": 2}, head={"x": -3, "z": 6}),
             hands={"L": hand((0.09, 0.15, 0.46), (-0.3, 0, -1), (-1, 0.15, 0.1), (1, -0.5, -0.2), rel="chest"),
                    "R": hand((-0.07, 0.17, 0.47), (0.3, 0, -1), (1, 0.15, 0.1), (-1, -0.5, -0.2), rel="chest")},
             knee=(0.8, 0.2, 1.0)),
    stand=dict(feet={"L": {"dx": 0.17, "dz": -0.02, "yaw": 20}, "R": {"dx": -0.17, "dz": -0.02, "yaw": -20}}),
)

BINDS = {
    # name: (keys function, arms_free, note)
    "Astride_Loop": (lambda au: _breathing(_astride(au)), 0,
                     "pose `astride`: sitting astride a lying partner, facing their head; the root is the TOP of their hips (the sit bones on it), "
                     f"the knees and shins on the mattress {ASTRIDE_DROP} m below, the hands on their chest"),
    "Kneel_Forward_Loop": (lambda au: _breathing(_all_fours(au)), 0,
                           "pose `all_fours`: on hands and knees, the trunk near level, the head lifted; the root where the knees rest"),
    "Lap_Side_Loop": (lambda au: carriage.sit_idle_keys(au, LAP_SIDE), 0,
                      "pose `lap_side`: sitting across a seated partner's lap (he at her right), the chest turned to him, the right arm round his shoulders, the left hand on his chest (the carriage seat's place)"),
    "Lap_Face_Loop": (lambda au: carriage.sit_idle_keys(au, LAP_FACE), 0,
                      "pose `lap_face`: on a seated partner's lap facing him, the knees wide about his hips, the arms about his neck (the carriage seat's place)"),
}


def p_lie_embrace(t):
    """Lying on the RIGHT side facing a partner (Rest_Side_R_Loop under it): the
    UPPER (left) arm over them, the hand on their back; the under arm keeps its
    place before the face. Forward is toward the partner, +x is up."""
    b = S(1 / 4.5, t)
    return {"up": up_of(chest={"x": 3 + 0.4 * b}, neck={"x": 3}, head={"x": 3, "z": -4}),
            "hands": {"L": hand((0.10, -0.06, 0.42), (-0.6, 0, -0.8), (-0.6, -0.1, 0.8), (1, -0.2, -0.2))}, "w": 1.0}


def p_lie_kiss(t):
    """Lying on the RIGHT side, the head in to a partner's face, the upper hand at their shoulder and cheek."""
    b = S(1 / 4.0, t)
    return {"up": up_of(spine_lower={"x": 3}, chest={"x": 3 + 0.4 * b}, neck={"x": 8}, head={"x": -2, "z": -10}),
            "hands": {"L": hand((0.05, 0.20, 0.32), (-0.4, 0, -0.9), (-0.2, 1, 0.2), (1, -0.6, 0.0))}, "w": 1.0}


def p_spoon_back(t):
    """The one BEHIND in a spoon, on the RIGHT side: the upper arm over the front one's waist, the hand on their belly, the head in to their nape."""
    b = S(1 / 5.0, t)
    return {"up": up_of(spine_mid={"x": 3}, chest={"x": 2 + 0.4 * b}, neck={"x": 4}, head={"x": 6}),
            "hands": {"L": hand((0.06, -0.24, 0.42), (-0.7, 0, -0.7), (-0.5, -0.3, 0.8), (1, 0.1, -0.3))}, "w": 1.0}


LOOPS.update({
    "Pair_Lie_Embrace_R": (4.5, "L", p_lie_embrace, "Pair_Lie_Embrace_L", "paired, lying on the RIGHT side (over Rest_Side_R_Loop): the upper arm over the partner"),
    "Pair_Lie_Kiss_R": (4.0, "L", p_lie_kiss, "Pair_Lie_Kiss_L", "paired, lying on the RIGHT side (over Rest_Side_R_Loop): the head in, the upper hand at the partner's shoulder"),
    "Pair_Spoon_Back_R": (5.0, "L", p_spoon_back, "Pair_Spoon_Back_L", "paired, lying on the RIGHT side behind a partner (over Rest_Side_R_Loop): the upper arm over their waist"),
})


# ---------------------------------------------------------------------------
# G. CONTACT BEATS (bed-council BH): one body reaching another -- a touch, a
# stroke, a caress, a slap, a punch, a shove, the arm-wrestle's strain, a guard
# -- and the peck and the hug a body plays INSIDE a hold (seated, abed, or
# already held by someone). Additive one-shots as section B. A placed hand
# reaches a partner IN FRONT (chest- or head-relative, so it turns with the
# trunk: seated and turned in, lying on the side facing them, it goes to them);
# nothing here knows where the partner really is. Kick needs the feet: a
# whole-body one-shot as Recoil / Stomp. What plays which: p35_emotes.py.
# ---------------------------------------------------------------------------
def _mix(a, b, u):
    """A hand spec part way from a to b (u 0..1; the same anchor)."""
    return {k: (a[k] if k == "rel" else tuple(float(x) + (float(y) - float(x)) * u for x, y in zip(a[k], b[k]))) for k in a}


def _swing(t, t0, dt):
    """0 before t0, eased to 1 over dt: a blow's travel."""
    return handmade.smooth(min(1.0, max(0.0, (t - t0) / dt)))


# (the palms face IN, toward the midline, more than forward: turned to face the partner square the forearm
# twisted past the 100 degrees p35_check accepts -- 103 to 179 on the first bake)
TOUCH_R = hand((-0.12, 0.03, 0.42), (0.9, 0, 0.45), (0.05, 0.95, 0.3), (-0.8, -1, -0.1))
SLAP_BACK = hand((-0.36, 0.22, 0.16), (0.6, 0, 0.8), (-0.1, 1, 0.1), (-1, -0.5, -0.3))
SLAP_HIT = hand((0.02, 0.24, 0.44), (1, 0, 0.3), (0.1, 1, 0.1), (-0.6, -1, -0.2))
PUNCH_BACK = hand((-0.20, -0.02, 0.24), (0.6, -0.6, 0.2), (0, 0.1, 1), (-0.7, -0.6, -0.6))
PUNCH_HIT = hand((-0.05, 0.12, 0.56), (0.5, -0.8, 0), (0, 0.05, 1), (-0.6, -0.6, -0.4))
SHOVE_BACK = hand((0.16, -0.04, 0.28), (-0.7, 0, 0.7), (-0.15, 1, 0.1), (0.8, -1, 0.2))
SHOVE_HIT = hand((0.17, 0.0, 0.52), (-0.7, 0, 0.7), (-0.15, 1, 0.1), (0.8, -1, 0.2))
GUARD_L = hand((0.09, 0.06, 0.20), (0, 0.1, 1), (-0.15, 1, 0.1), (0.8, -1, 0.2), rel="head")


def c_touch(t):
    k = E(t, 0.0, 0.45, 1.05, 1.6)
    return {"up": up_of(spine_lower={"x": 2 * k}, chest={"x": 3 * k, "y": 3 * k}, neck={"x": 2 * k}, head={"x": 4 * k}),
            "hands": {"R": TOUCH_R}, "w": k}


def c_stroke(t):
    k = E(t, 0.0, 0.5, 1.9, 2.4)
    s = S(0.8, t)
    return {"up": up_of(spine_lower={"x": 2 * k}, chest={"x": 3 * k, "y": 3 * k}, neck={"x": 2 * k}, head={"x": 5 * k, "z": 4 * k}),
            "hands": {"R": hand((-0.12, 0.02 + 0.06 * s, 0.42), (0.9, -0.15, 0.45), (0.05, 0.9, 0.35), (-0.8, -1, -0.1))}, "w": k}


def c_caress(t):
    k = E(t, 0.0, 0.6, 2.0, 2.6)
    s = S(0.9, t)       # the backs of the fingers down the cheek and up again
    cheek = hand((-0.05 + 0.015 * s, -0.01 - 0.03 * s, 0.36), (0.8, 0, 0.6), (0.1, 1, -0.15), (-0.7, -1, -0.2), rel="head")
    return {"up": up_of(spine_lower={"x": 2 * k}, chest={"x": 3 * k, "y": 4 * k}, neck={"x": 3 * k}, head={"x": 3 * k, "z": 7 * k}),
            "hands": {"R": cheek}, "w": k}


def c_slap(t):
    back, hit = E(t, 0.0, 0.3, 0.32, 0.44), E(t, 0.32, 0.44, 0.55, 1.0)
    return {"up": up_of(spine_lower={"y": -3 * back + 4 * hit}, chest={"y": -8 * back + 10 * hit, "x": 3 * hit},
                        clavicle_R={"z": 8 * back, "x": 6 * hit}, head={"y": 4 * back - 6 * hit, "x": 2 * hit}),
            "hands": {"R": _mix(SLAP_BACK, SLAP_HIT, _swing(t, 0.32, 0.12))}, "w": E(t, 0.0, 0.3, 0.55, 1.0)}


def c_punch(t):
    back, hit = E(t, 0.0, 0.28, 0.3, 0.4), E(t, 0.3, 0.4, 0.5, 0.9)
    return {"up": up_of(spine_lower={"y": -3 * back + 4 * hit, "x": 3 * hit}, chest={"y": -6 * back + 9 * hit, "x": 2 * hit},
                        clavicle_R={"x": -5 * back + 8 * hit}, head={"x": 2 * back + 3 * hit, "y": 3 * back - 5 * hit}),
            "hands": {"R": _mix(PUNCH_BACK, PUNCH_HIT, _swing(t, 0.3, 0.1))}, "w": E(t, 0.0, 0.28, 0.5, 0.9)}


def c_shove(t):
    back, hit = E(t, 0.0, 0.3, 0.32, 0.46), E(t, 0.32, 0.46, 0.6, 1.0)
    h = _mix(SHOVE_BACK, SHOVE_HIT, _swing(t, 0.32, 0.14))
    return {"up": up_of(spine_lower={"x": -3 * back + 6 * hit}, spine_mid={"x": 3 * hit}, chest={"x": -2 * back + 4 * hit},
                        clavicle={"x": 8 * hit, "z": 3 * back}, head={"x": 3 * hit}),
            "hands": {"L": h, "R": mir(h)}, "w": E(t, 0.0, 0.3, 0.6, 1.0)}


def c_guard(t):
    k = E(t, 0.0, 0.28, 0.75, 1.2)
    return {"up": up_of(spine_lower={"x": -3 * k}, spine_mid={"x": 4 * k}, chest={"x": 3 * k}, clavicle={"z": 8 * k, "x": 4 * k},
                        neck={"x": 4 * k}, head={"x": 6 * k}),
            "hands": {"L": GUARD_L, "R": mir(GUARD_L)}, "w": k}


def c_strain(t):
    k = E(t, 0.0, 0.4, 1.9, 2.4)
    j = S(9.0, t) * k   # the shake of the effort
    return {"up": up_of(spine_lower={"x": 5 * k}, spine_mid={"x": 3 * k}, chest={"x": 2 * k, "y": 4 * k}, clavicle_R={"x": 6 * k, "z": 3 * k},
                        head={"x": -4 * k, "y": 1.2 * j}),
            "hands": {"R": hand((-0.15 + 0.008 * j, -0.10, 0.38), (1, 0, 0.1), (0, 1, 0.15), (-0.6, -1, 0.3))}, "w": k}


def c_peck(t):
    k = E(t, 0.0, 0.4, 0.65, 1.2)
    return {"up": up_of(spine_lower={"x": 3 * k}, chest={"x": 3 * k}, neck={"x": 8 * k}, head={"x": -4 * k, "z": 10 * k})}


def c_hug(t):
    k = E(t, 0.0, 0.45, 1.2, 1.8)
    return {"up": up_of(chest={"x": 2 * k}, clavicle={"x": 7 * k, "z": -2 * k}, neck={"x": 4 * k},
                        head={"z": 6 * k, "x": 3 * k})}     # (no arm turns: drawn in they put a stout body's hands 4 cm into her belly)


BEATS.update({
    "Add_Touch": (1.6, "placed", "R", c_touch, "a touch: the right hand out to a partner before the body (an arm, a shoulder), and back"),
    "Add_Stroke": (2.4, "placed", "R", c_stroke, "a stroke: the right hand on a partner before the body, drawn down and up again"),
    "Add_Caress": (2.6, "placed", "R", c_caress, "a caress: the right hand up to a partner's cheek before the face, the head tilted"),
    "Add_Slap": (1.0, "placed", "R", c_slap, "a slap: the right hand drawn back high, swung across at a face's height, the trunk turning into it"),
    "Add_Punch": (0.9, "placed", "R", c_punch, "a punch: the right fist drawn back by the chest and driven straight out at a face's height"),
    "Add_Shove": (1.0, "placed", "LR", c_shove, "a shove: both hands drawn in and driven out at a chest's height, the trunk leaning into it"),
    "Add_Guard": (1.2, "placed", "LR", c_guard, "a guard: both forearms up before the face, the palms out, hunched behind them"),
    "Add_Strain": (2.4, "placed", "R", c_strain, "the arm-wrestle: the right forearm up before the body at a table's height, leaning in, shaking with the effort"),
    "Add_Peck": (1.2, "free", "", c_peck, "a peck laid over a hold (seated, abed, already held): the head in and tilted, and back"),
    "Add_Hug": (1.8, "free", "", c_hug, "a hug laid over a hold: the shoulders and arms drawn in, the cheek to the partner"),
})


def kick(au):
    """A kick: the weight onto the left leg, the right foot drawn back and swung
    forward at a shin's height, the trunk thrown back over it, the arms out;
    then the foot set down, home."""
    draw = {"up": up_of(spine_lower={"x": 4}, chest={"x": 2}, clavicle={"z": 4}, upperarm={"z": 8}, forearm={"x": 20}),
            "pelvis": (0.03, -0.015, 0.0),
            "feet": {"R": {"dz": -0.22, "lift": 0.12, "pitch": 30, "knee": (-0.1, 0, 1.0)}, "L": {"knee": (0.1, 0, 1.0)}}}
    out = {"up": up_of(spine_lower={"x": -8}, chest={"x": -4}, clavicle={"z": 6}, head={"x": 6}, upperarm={"x": -6, "z": 14}, forearm={"x": 24}),
           "hips": [("x", -6)],
           "pelvis": (0.035, -0.02, -0.03),
           "feet": {"R": {"dz": 0.42, "lift": 0.30, "pitch": -10, "knee": (-0.1, 0.2, 1.0)}, "L": {"knee": (0.1, 0, 1.0)}}}
    return [
        {"t": 0.0},
        {"t": 0.32, **draw},
        {"t": 0.5, **out, "ease": "in"},
        {"t": 0.72, **out},
        {"t": 1.05, "feet": {"R": {"hop": 0.03}}},
        {"t": 1.2},
    ], False


ONESHOTS["Kick"] = (kick, "a kick: the right foot drawn back and swung forward at a shin's height, the trunk thrown back; then home")


# ---------------------------------------------------------------------------
# H. HORSEBACK RIDING (Epic 2.5 B1): straddled astride a saddle (pose `ride`).
# The root sits at y = 0 with the saddle seat top at RIDE_UP * leg (0.65,
# matching person.ts `RIDE_UP` with `tz = 0`), hip sockets centred on z = 0,
# thighs abducted cleanly outward to clear the horse barrel (~0.29 m half-width
# plus 0.025 m cloth), knees flexed into stirrups above clip y = 0, hands on
# the reins ahead of the pommel, and a subtle two-beat trot bob.
# ---------------------------------------------------------------------------
RIDE_UP = 0.65


def _ride_hands(dy=0.0, dz=0.0):
    """Both hands holding the reins just above and forward of the saddle pommel."""
    left = hand((0.11, 0.21 + dy, 0.34 + dz), (-0.85, -0.35, -0.2), (-0.25, -0.2, 0.95), (0.55, -0.8, -0.55), rel="pelvis")
    return {"L": left, "R": mir(left)}


def _ride_pose(au):
    """Base straddled saddle seat: sit bones fitted onto y = RIDE_UP * leg."""
    sr = au.rig.socket_rest
    seat_y = RIDE_UP * au.rig.leg
    stirrup_y = seat_y - 0.555
    knee_l = (0.30, 0.18, 0.94)
    key = {
        "up": up_of(spine_lower={"x": 2}, spine_mid={"x": -1}, chest={"x": -3},
                    clavicle={"x": -3, "z": -1}, neck={"x": 1}, head={"x": 2}),
        "hips": [("x", 4)],
        "hands": _ride_hands(),
        "pelvis": (0.0, seat_y - sr[1] + 0.06, -sr[2]),
        "feet": {
            "L": {"dx": 0.20, "dz": 0.035, "lift": stirrup_y, "yaw": 14, "pitch": -10, "knee": knee_l},
            "R": {"dx": -0.20, "dz": 0.035, "lift": stirrup_y, "yaw": -14, "pitch": -10, "knee": (-knee_l[0], knee_l[1], knee_l[2])},
        },
    }
    y = au.fit_pelvis_y(key, ("hips",), lo=seat_y - sr[1] - 0.15, hi=seat_y - sr[1] + 0.25, target=seat_y)
    key["pelvis"] = (0.0, y, -sr[2])
    return key


def ride_loop(au):
    """2.4 s straddled horseback loop: two gentle stride beats with subtle
    vertical pelvis bob, spine absorption keeping the head level, and steady
    independent reins hands."""
    base = _ride_pose(au)
    bx, by, bz = base["pelvis"]

    def beat(t, lift_m, sway_sgn):
        # Independent hands counter-compensate half the pelvis rise; ankles flex subtly in the stirrups.
        up = carriage.merge_up(base["up"], up_of(
            spine_lower={"x": -1.2 * (lift_m / 0.008), "z": -0.6 * sway_sgn},
            chest={"x": -1.0 * (lift_m / 0.008), "z": 0.8 * sway_sgn, "y": 0.6 * sway_sgn},
            neck={"x": 0.6 * (lift_m / 0.008)},
            head={"x": 0.6 * (lift_m / 0.008), "y": -0.8 * sway_sgn},
        ))
        feet = {
            s: {**base["feet"][s], "pitch": base["feet"][s]["pitch"] - 1.5 * (lift_m / 0.008)}
            for s in "LR"
        }
        return {
            **base,
            "t": t,
            "up": up,
            "hips": [("x", 4.0 + 1.4 * (lift_m / 0.008)), ("y", 0.9 * sway_sgn)],
            "pelvis": (bx + 0.003 * sway_sgn, by + lift_m, bz + 0.003 * (lift_m / 0.008)),
            "hands": _ride_hands(dy=-0.5 * lift_m, dz=0.004 * (lift_m / 0.008)),
            "feet": feet,
        }

    return [
        beat(0.0, -0.008, 1.0),
        beat(0.6, 0.008, 0.0),
        beat(1.2, -0.008, -1.0),
        beat(1.8, 0.008, 0.0),
        beat(2.4, -0.008, 1.0),
    ], True


RIDE = {
    "Ride_Loop": (ride_loop, 0.2,
                  "pose `ride`: straddled horseback seat (hips centred on saddle top at 0.65 leg lengths, "
                  "thighs clear of the barrel, knees flexed into stirrups, reins posture, gentle trot bob)"),
}


def lying_report(au, names):
    """How far each body's lowest point is from the bed (y = 0 of the root) in a lying clip, cm."""
    souls = rigmod.bodies()
    people = [("neutral", au.rig)] + [(s["category"], b) for s, b in souls.values() if s["category"] != "neutral"]
    out = {}
    for name in names:
        _, rot, pel = clipio.read(rigmod.OUT / f"{name}.json")
        row = {}
        for label, body in people:
            R, P = clipio.pose_rig(body, rot, pel)
            y = body.skin_y(R, P)
            row[label] = round(100 * float(y.min()), 1)
        out[name] = row
        print(f"   {name:18s} lowest body point over the bed, cm: " + ", ".join(f"{k} {v:+.1f}" for k, v in row.items()))
    return out


def mirror_check(au):
    """The rig's rest is mirror-symmetric (so one clip mirrored is the other side's clip)."""
    r = au.rig
    worst = 0.0
    for i, j in enumerate(J):
        if j.endswith(".L"):
            q = r.rest_q[J.index(j[:-1] + "R")].copy()
            q[1:3] *= -1
            a = r.rest_q[i]
            worst = max(worst, float(min(np.abs(a - q).max(), np.abs(a + q).max())))
    print(f"   rest local rotations, left against the mirrored right: worst component difference {worst:.5f}")
    return worst


# ---------------------------------------------------------------------------
def make_keyed(au, table, souls, arms_free=None):
    for name, row in table.items():
        fn, note = row[0], row[-1]
        keys, loop = fn(au)
        rot, pelvis, warns = au.bake(keys, loop)
        extra = {"note": note}
        if len(row) == 3:
            extra["arms_free"] = row[1]
        clipio.write(rigmod.OUT / f"{name}.json", name, rot, pelvis, FPS, loop, SRC, extra)
        _, rot2, pel2 = clipio.read(rigmod.OUT / f"{name}.json")
        low = handmade.check(au, name, rot2, pel2, souls)
        print(f"{name:22s} {rot.shape[0]:4d} f {'loop' if loop else 'once'}  lowest leg point, cm: "
              + ", ".join(f"{k} {v[0]:+.1f}..{v[1]:+.1f}" for k, v in low.items()))
        for w in warns:
            print("   !!", w)


def _flag_value(flag):
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def main():
    bake_arg = _flag_value("--bake")
    out_arg = _flag_value("--out")
    skip_vals = {v for v in (bake_arg, out_arg) if v is not None}
    args = [a for a in sys.argv[1:] if not a.startswith("-") and a not in skip_vals]
    want = args or ["moods", "beats", "listen", "pairs", "oneshots", "solo", "rest", "binds", "ride"]
    bake = pathlib.Path(bake_arg) if bake_arg else rigmod.BAKE
    if out_arg:
        rigmod.OUT = pathlib.Path(out_arg)
    au = handmade.Author(bake)
    souls = rigmod.bodies(bake)
    if "--check" in sys.argv:
        mirror_check(au)
        lying_report(au, ["Rest_Loop", "Rest_Side_R_Loop", "Rest_Side_L_Loop", "Rest_Prone_Loop"])
        return
    if "moods" in want:
        make_moods(au)
    if "beats" in want:
        make_beats(au)
    if "listen" in want:
        make_loops(au, "Listen")
    if "pairs" in want:
        make_loops(au, "Pair")
    if "oneshots" in want:
        make_keyed(au, ONESHOTS, souls)
    if "solo" in want:
        make_keyed(au, SOLO, souls)
    if "rest" in want:
        make_keyed(au, {k: (v[0], 0.5, v[1]) for k, v in REST.items()}, souls)
        rot, pel = rest_side(au)
        note = "pose `side_r`: lying abed on the RIGHT side, the knees drawn up, the upper arm down before the chest"
        clipio.write(rigmod.OUT / "Rest_Side_R_Loop.json", "Rest_Side_R_Loop", rot, pel, FPS, True, SRC, {"note": note, "arms_free": 0})
        r2, p2 = mirror_tracks(rot, pel)
        clipio.write(rigmod.OUT / "Rest_Side_L_Loop.json", "Rest_Side_L_Loop", r2, p2, FPS, True, SRC,
                     {"note": note.replace("side_r", "side_l").replace("RIGHT", "LEFT") + " (Rest_Side_R_Loop mirrored)", "arms_free": 0})
        print("Rest_Side_R_Loop / Rest_Side_L_Loop  static loops")
        mirror_check(au)
        lying_report(au, ["Rest_Loop", "Rest_Side_R_Loop", "Rest_Side_L_Loop"])
    if "binds" in want:
        make_keyed(au, BINDS, souls)
        rot, pel = rest_prone(au)
        clipio.write(rigmod.OUT / "Rest_Prone_Loop.json", "Rest_Prone_Loop", rot, pel, FPS, True, SRC,
                     {"note": "pose `prone`: lying FACE DOWN on a partner (on_top), the head to -z as Rest_Loop, the chest raised, "
                              "the forearms on their shoulders", "arms_free": 0})
        print("Rest_Prone_Loop        static loop")
        lying_report(au, ["Rest_Prone_Loop"])
    if "ride" in want:
        make_keyed(au, RIDE, souls)
    clipio.write_index(rigmod.OUT)


if __name__ == "__main__":
    main()
