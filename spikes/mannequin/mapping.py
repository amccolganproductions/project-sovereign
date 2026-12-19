"""physique.py sheet  ->  Anny phenotype parameters + local shape controls.

Anny's 9 semantic dims (anny/models/phenotype.py):
    gender      0=male 1=female
    age         anchors linspace(-1/3, 1) over [newborn, baby, child, young, old]
    muscle      0=min 0.5=average 1=max
    weight      0=min 0.5=average 1=max
    height      0=min 1=max          (RELATIVE to age/gender -- we SOLVE this)
    proportions 0=ideal 1=uncommon
    cupsize     0=min 0.5=average 1=max   (needs all_phenotypes=True)
    firmness    0=min 0.5=average 1=max   (needs all_phenotypes=True)
    african/asian/caucasian  race mixture (needs all_phenotypes=True)

On top of those sit 254 LOCAL shape controls, and they are where the rest of the
sheet lives. They are SIGNED axes: the label ends `-incr` but a negative value
drives the paired `-decr` blendshape (phenotype.py:158-167 splits the value with
relu(v) / relu(-v)). So `measure-waist-circ-incr = -0.6` is a narrow waist.

The first pass of this spike ran with local_changes="none", which zeroed all of
them. That is what made Anny look like it could only span BMI 21-25 and could not
do obesity -- both wrong. With the fat controls on, BMI 52 is reachable.
"""
import hashlib
import math
import os

# Anny's age anchors, in real years. MakeHuman's slider runs newborn->old;
# these are the year values we treat each anchor as standing for.
AGE_ANCHOR_YEARS = [0.0, 1.0, 10.0, 25.0, 80.0]
AGE_ANCHOR_PARAM = [-1.0 / 3.0, 0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0]

ARMS = {"thin": 0.15, "average": 0.40, "sinewy": 0.62, "thick": 0.70, "brawny": 0.92}
CHEST = {"flat": 0.30, "average": 0.45, "deep": 0.62, "barrel": 0.80}
FAT = {"gaunt": 0.04, "lean": 0.26, "average": 0.50, "soft": 0.72, "stout-fat": 0.95}
BUST = {"flat": 0.02, "small": 0.28, "modest": 0.50, "full": 0.75, "ample": 0.97}
SHAPE_MUSCLE = {"slight": -0.10, "lean": -0.02, "average": 0.0,
                "stocky": 0.10, "stout": 0.02, "broad": 0.14}


# ---------------------------------------------------------------------------
# local shape controls
# ---------------------------------------------------------------------------

def _lr(*stems):
    """Expand symmetric stems into their l-/r- pair labels."""
    out = []
    for s in stems:
        out += [f"l-{s}", f"r-{s}"]
    return out


# Only the controls the sheet actually drives are declared. Anny keeps two
# blendshapes per declared control, so an explicit list instead of "default"
# (254 controls = 508 blendshapes) keeps the model small -- which is the whole
# point of the VRAM question.
LOCAL_LABELS = [
    # head / skull silhouette -- survives face-blanking, so still worth driving
    "head-scale-vert-incr", "head-scale-horiz-incr", "head-scale-depth-incr",
    "head-fat-incr", "head-age-incr",
    "chin-width-incr", "chin-bones-incr", "chin-prominent-incr", "chin-height-incr",
    "forehead-temple-incr", "forehead-scale-vert-incr",
    *_lr("cheek-volume-incr", "cheek-bones-incr", "cheek-inner-incr"),
    # the face's FORM (heads-shape, 11-15): exactly the controls NOSE_L / MOUTH_L / JAW_L / EYE_L /
    # FLAW_L / the sex brow / the micro jitter drive. POSITIVE labels only (full_model.py registers
    # `positive-*`); a negative direction is a negative value. Each was grepped in target.json.
    "chin-prognathism-incr", "chin-jaw-drop-incr", "chin-cleft-incr",
    "forehead-trans-forward", "forehead-nubian-incr",
    "eyebrows-trans-forward", "eyebrows-trans-up", "eyebrows-angle-up",
    *_lr("eye-push1-out", "eye-trans-out", "eye-height2-incr", "eye-scale-incr"),
    "nose-greek-incr", "nose-scale-horiz-incr", "nose-scale-vert-incr", "nose-volume-incr",
    "nose-point-width-incr", "nose-point-up", "nose-nostrils-angle-up", "nose-hump-incr",
    "nose-curve-convex", "nose-nostrils-width-incr", "nose-flaring-incr", "nose-width1-incr",
    "nose-width2-incr", "nose-trans-forward", "nose-trans-up", "nose-compression-uncompress",
    "nose-scale-depth-incr",
    "mouth-scale-horiz-incr", "mouth-scale-vert-incr", "mouth-upperlip-volume-incr",
    "mouth-lowerlip-volume-incr", "mouth-upperlip-height-incr", "mouth-lowerlip-height-incr",
    "mouth-cupidsbow-incr", "mouth-cupidsbow-width-incr", "mouth-angles-up",
    "mouth-lowerlip-middle-up", "mouth-trans-forward",
    # neck
    "neck-double-incr", "neck-scale-horiz-incr", "measure-neck-circ-incr",
    # torso
    "torso-scale-horiz-incr", "torso-scale-depth-incr", "torso-vshape-incr",
    "torso-muscle-pectoral-incr", "torso-muscle-dorsi-incr",
    "measure-frontchest-dist-incr", "measure-shoulder-dist-incr",
    "measure-bust-circ-incr", "measure-waist-circ-incr",
    "stomach-tone-incr", "stomach-pregnant-incr",
    # hips
    "measure-hips-circ-incr", "hip-scale-horiz-incr", "hip-scale-depth-incr",
    "buttocks-volume-incr",
    # arms
    *_lr("upperarm-muscle-incr", "lowerarm-muscle-incr",
         "upperarm-fat-incr", "lowerarm-fat-incr",
         "upperarm-shoulder-muscle-incr"),
    "measure-upperarm-circ-incr",
    # legs + feet
    "upperlegs-height-incr", "lowerlegs-height-incr",
    *_lr("upperleg-fat-incr", "lowerleg-fat-incr",
         "upperleg-muscle-incr", "lowerleg-muscle-incr",
         "foot-scale-incr"),
    "measure-thigh-circ-incr", "measure-calf-circ-incr",
]

# sheet vocabulary -> control value. Every table is keyed by a physique.py field.
SHOULDERS = {
    "measure-shoulder-dist-incr":    {"sloped": -0.25, "narrow": -0.55, "average": 0.0, "broad": 0.55, "massive": 0.90},
    "torso-vshape-incr":             {"sloped": -0.30, "narrow": -0.25, "average": 0.0, "broad": 0.45, "massive": 0.80},
    "upperarm-shoulder-muscle-incr": {"sloped": -0.35, "narrow": -0.30, "average": 0.0, "broad": 0.40, "massive": 0.85},
}
CHEST_L = {
    "torso-scale-depth-incr":       {"flat": -0.45, "average": 0.0, "deep": 0.45, "barrel": 0.80},
    "measure-frontchest-dist-incr": {"flat": -0.30, "average": 0.0, "deep": 0.30, "barrel": 0.55},
    "torso-muscle-pectoral-incr":   {"flat": -0.25, "average": 0.0, "deep": 0.35, "barrel": 0.50},
}
# For real men, deep/barrel chest is a broad, moderately deep ribcage — not bulging
# pec mounds or extreme forward depth (in Anny, torso-scale-depth-incr > ~0.45 cones
# the front chest out at nipple height, reading like breasts under tight garments).
CHEST_MALE = {
    "torso-scale-depth-incr":       {"flat": -0.45, "average": 0.0, "deep": 0.20, "barrel": 0.35},
    "torso-scale-horiz-incr":       {"flat": -0.15, "average": 0.0, "deep": 0.20, "barrel": 0.40},
    "measure-frontchest-dist-incr": {"flat": -0.30, "average": 0.0, "deep": 0.25, "barrel": 0.45},
    "torso-muscle-pectoral-incr":   {"flat": -0.25, "average": 0.0, "deep": 0.0,  "barrel": 0.0},
}
ARMS_L = {
    "upperarm-muscle-incr":       {"thin": -0.50, "average": 0.0, "sinewy": 0.45, "thick": 0.20, "brawny": 0.85},
    "lowerarm-muscle-incr":       {"thin": -0.45, "average": 0.0, "sinewy": 0.45, "thick": 0.18, "brawny": 0.80},
    "upperarm-fat-incr":          {"thin": -0.45, "average": 0.0, "sinewy": -0.30, "thick": 0.50, "brawny": 0.25},
    "lowerarm-fat-incr":          {"thin": -0.40, "average": 0.0, "sinewy": -0.28, "thick": 0.45, "brawny": 0.22},
}
# `measure-*` controls are whole-body, not L/R pairs -- kept apart so the
# symmetric expansion cannot invent an `l-measure-...` label that has no target.
ARMS_G = {
    "measure-upperarm-circ-incr": {"thin": -0.50, "average": 0.0, "sinewy": 0.15, "thick": 0.50, "brawny": 0.80},
}
WAIST_L = {
    "measure-waist-circ-incr": {"narrow": -0.60, "trim": -0.30, "average": 0.0, "thick": 0.45, "heavy": 0.85},
    "stomach-tone-incr":       {"narrow": 0.45, "trim": 0.30, "average": 0.0, "thick": -0.40, "heavy": -0.80},
}
HIPS_L = {
    "measure-hips-circ-incr": {"narrow": -0.50, "average": 0.0, "wide": 0.55},
    "hip-scale-horiz-incr":   {"narrow": -0.45, "average": 0.0, "wide": 0.50},
    "buttocks-volume-incr":   {"narrow": -0.30, "average": 0.0, "wide": 0.40},
}
LEGS_L = {
    "upperlegs-height-incr": {"short": -0.55, "proportionate": 0.0, "long": 0.55},
    "lowerlegs-height-incr": {"short": -0.50, "proportionate": 0.0, "long": 0.50},
}
FEET_L = {"foot-scale-incr": {"small": -0.45, "average": 0.0, "large": 0.50}}
BUST_L = {"measure-bust-circ-incr":
          {"flat": -0.45, "small": -0.20, "modest": 0.0, "full": 0.35, "ample": 0.70}}

# The face is BLANKED, but the skull it sits on is not -- these still read.
FACE_L = {
    "oval":   {},
    "round":  {"head-scale-horiz-incr": 0.45, "cheek-volume-incr": 0.50,
               "chin-width-incr": 0.30, "chin-bones-incr": -0.25},
    # retuned (heads-shape): the old -0.35 / +0.50 / +0.35 made a brow only 0.50 of the head's
    # height (neutral 0.685) -- the "freaky narrow" heads. FACE_L_V1_LONG is that old row, kept only
    # so the look sheet can render BEFORE.
    "long":   {"head-scale-vert-incr": 0.30, "head-scale-horiz-incr": -0.15,
               "chin-height-incr": 0.30},
    "square": {"chin-width-incr": 0.55, "chin-bones-incr": 0.50,
               "cheek-bones-incr": 0.30, "head-scale-horiz-incr": 0.20},
    "heart":  {"forehead-temple-incr": 0.40, "forehead-scale-vert-incr": 0.25,
               "cheek-bones-incr": 0.45, "chin-width-incr": -0.45,
               "chin-prominent-incr": 0.20},
    "angular": {"cheek-bones-incr": 0.60, "cheek-volume-incr": -0.40,
                "chin-bones-incr": 0.45, "chin-prominent-incr": 0.30},
    "gaunt":  {"cheek-volume-incr": -0.80, "cheek-inner-incr": -0.70,
               "head-fat-incr": -0.50, "chin-bones-incr": 0.30},
}
# ---------------------------------------------------------------------------
# THE FACE'S FORM (heads-shape, 11-15). The figure is a wooden mannequin with no painted features, so
# the face reads by FORM alone: the sheet's nose / mouth / jaw / eye_shape carve it through Anny's own
# local controls. Values are DATA, starting points to tune on the look sheet (head_shape_sheet.py);
# a negative direction is a negative value on the POSITIVE label. Keys are the sheet's vocabulary
# (physique.py _NOSE/_MOUTH/_JAW_M/eye_shape). Sided stems ("cheek-", "eye-") are written bare and
# set on both sides, exactly like FACE_L's cheek entries.
# ---------------------------------------------------------------------------
NOSE_L = {
    "straight":       {"nose-greek-incr": 0.3},
    "small, neat":    {"nose-scale-horiz-incr": -0.3, "nose-scale-vert-incr": -0.25,
                       "nose-volume-incr": -0.3, "nose-point-width-incr": -0.2},
    "snub":           {"nose-point-up": 0.5, "nose-scale-vert-incr": -0.3, "nose-nostrils-angle-up": 0.3},
    "broad":          {"nose-scale-horiz-incr": 0.5, "nose-nostrils-width-incr": 0.4, "nose-flaring-incr": 0.3},
    "long, straight": {"nose-scale-vert-incr": 0.45, "nose-greek-incr": 0.3},
    "aquiline":       {"nose-hump-incr": 0.25, "nose-curve-convex": 0.2, "nose-point-up": -0.15},   # a refined curve; the beak is "hooked" (user 11-15: too extreme at 0.4/0.4/-0.3)
    "thick":          {"nose-volume-incr": 0.5, "nose-point-width-incr": 0.4, "nose-width2-incr": 0.3},
    "high-bridged":   {"nose-trans-forward": 0.35, "nose-width1-incr": -0.2, "nose-greek-incr": 0.4},
    "flat-bridged":   {"nose-trans-forward": -0.35, "nose-width1-incr": 0.3, "nose-compression-uncompress": -0.3},
    "hooked":         {"nose-hump-incr": 0.4, "nose-curve-convex": 0.35, "nose-point-up": -0.35,
                       "nose-scale-vert-incr": 0.15},   # x2 gain x1.2 strength stays inside +/-1 (at 0.7/0.6 the clamp flattened the range)
}
MOUTH_L = {      # shape only, the lips stay sealed
    "wide":        {"mouth-scale-horiz-incr": 0.45},
    "narrow":      {"mouth-scale-horiz-incr": -0.4},
    "full":        {"mouth-upperlip-volume-incr": 0.45, "mouth-lowerlip-volume-incr": 0.5},
    "thin":        {"mouth-upperlip-volume-incr": -0.5, "mouth-lowerlip-volume-incr": -0.5,
                    "mouth-upperlip-height-incr": -0.3, "mouth-lowerlip-height-incr": -0.3},
    "small":       {"mouth-scale-horiz-incr": -0.3, "mouth-scale-vert-incr": -0.2},
    "well-shaped": {"mouth-cupidsbow-incr": 0.35, "mouth-lowerlip-volume-incr": 0.15},
    "downturned":  {"mouth-angles-up": -0.5},
    "uneven":      {"mouth-cupidsbow-width-incr": -0.3, "mouth-lowerlip-middle-up": -0.3},   # the mouth is unsided
}
JAW_L = {        # the lower third; FACE_L's own chin entries are halved to make room
    # NO chin-jaw-drop anywhere: it lowers the jaw and so OPENS THE MOUTH (dressed check 11-15:
    # a "long" jaw read as parted lips). Length comes from chin-height instead.
    "square": {"chin-width-incr": 0.3, "chin-bones-incr": 0.4},   # 0.4 width pressed a high collar (Nichola)
    "strong": {"chin-prominent-incr": 0.4, "chin-bones-incr": 0.35, "chin-prognathism-incr": 0.2},
    "heavy":  {"chin-width-incr": 0.45, "chin-height-incr": 0.15, "head-fat-incr": 0.2,
               "chin-prognathism-incr": 0.25},
    "round":  {"chin-bones-incr": -0.3, "cheek-volume-incr": 0.2},
    "long":   {"chin-height-incr": 0.45},
    "narrow": {"chin-width-incr": -0.4},
    "soft":   {"chin-bones-incr": -0.35, "chin-prominent-incr": -0.2},
}
EYE_L = {        # the eye itself is a filled hole; only the socket and the brow above it read
    "deep-set": {"eye-push1-out": -0.4, "eyebrows-trans-forward": 0.35},
    "hooded":   {"eyebrows-trans-up": -0.3, "eyebrows-trans-forward": 0.1},   # eye-eyefold moves only the fill: dropped
    "wide-set": {"eye-trans-out": 0.35},
    "narrow":   {"eye-height2-incr": -0.3, "eyebrows-angle-up": -0.2},
    "round":    {"eye-scale-incr": 0.2},
    "almond":   {},
}
# Homely / Hideous souls: portrait.py deals them 2-3 CONCRETE flaws (seeded `ugly:{cid}`) and drops the
# sheet's nose/mouth/jaw from the prose, so the figure follows the DEALT flaws (body_bake.snapshot puts
# them in rec["face_flaws"]). Only flaws that are a face SHAPE appear; pox, warts, teeth, ears and
# eyelids are not shape and are ignored.
FLAW_L = {
    "a large, heavy nose":         {"nose-scale-vert-incr": 0.4, "nose-volume-incr": 0.4, "nose-scale-horiz-incr": 0.2},
    "a broad, lumpy nose":         {"nose-scale-horiz-incr": 0.5, "nose-volume-incr": 0.4, "nose-flaring-incr": 0.3,
                                    "nose-point-width-incr": 0.3},
    "a bulbous, pockmarked nose":  {"nose-volume-incr": 0.6, "nose-point-width-incr": 0.6, "nose-scale-depth-incr": 0.3},
    "a weak, receding chin":       {"chin-prominent-incr": -0.6, "chin-height-incr": -0.2},
    "a jutting, underslung jaw":   {"chin-prognathism-incr": 0.6, "chin-prominent-incr": 0.4},
    "small close-set eyes":        {"eye-trans-out": -0.3, "eye-scale-incr": -0.25},
    "a heavy overhanging brow":    {"eyebrows-trans-forward": 0.5},
    "a doughy, shapeless face":    {"head-fat-incr": 0.5, "cheek-volume-incr": 0.3, "chin-bones-incr": -0.3},
    "heavy jowls":                 {"chin-width-incr": 0.3, "head-fat-incr": 0.3, "neck-double-incr": 0.3},
    "sagging jowls":               {"chin-width-incr": 0.3, "head-fat-incr": 0.3, "neck-double-incr": 0.3},
    "thin, colourless lips":       {"mouth-upperlip-volume-incr": -0.5, "mouth-lowerlip-volume-incr": -0.5},
    "a lumpy, misshapen face":     {"forehead-nubian-incr": 0.12, "cheek-volume-incr": 0.2, "chin-bones-incr": -0.2},
    "a thick, bull neck":          {"neck-scale-horiz-incr": 0.5},   # not measure-neck-circ: fit2 solves that girth away (SOLVED_G)
}
SEX_BROW = {"M": {"eyebrows-trans-forward": 0.20}, "F": {"forehead-trans-forward": -0.10}}

FACE_V2 = os.environ.get("SOVEREIGN_FACE_V1") != "1"     # the look sheet flips it for BEFORE
FACE_L_V1_LONG = {"head-scale-vert-incr": 0.50, "head-scale-horiz-incr": -0.35, "chin-height-incr": 0.35}
FACE_JITTER = 0.15          # multiplicative, on non-zero table values: never invents a feature
# P2 tuning (11-15 sheet): at the starting values ten noses read as one at game scale; each feature
# group is scaled as a whole so the tables keep their relative shapes. face_shape keeps its own scale.
FACE_GAIN = {"nose": 2.0, "mouth": 1.6, "jaw": 1.8, "eye": 1.5, "flaw": 1.5, "face": 1.0}
FACE_CLAMP = 1.0
# How marked each feature is, rolled per soul (user 11-15: "different extremities within nose types"):
# one roll per group, triangular on [lo, hi] (the mean of two uniforms), so most are middling and a few
# faint or bold. Same seed as the jitter, so identical twins share it.
FACE_STRENGTH = {"nose": (0.6, 1.2), "mouth": (0.6, 1.2), "jaw": (0.6, 1.2), "eye": (0.6, 1.2)}
FACE_MICRO = 0.06           # absolute: nose-trans-up, mouth-trans-forward, chin-height
CLEFT_P = 0.15              # of men
BREADTH_BASE = 0.12         # head-scale-horiz for every soul but the neutral (neutral brow/depth 0.755)
BREADTH_MIN = -0.22         # floor on (effective horiz - effective vert)
UPPERLIP_CAP = 0.30
LOWERLIP_CAP = 0.35         # full lips past this part the filled lip seam into a dark slit (dressed check 11-15, Matilda Marsh)
CHILD_PROJ_FLOOR = 0.25
# what PROJECTS from a child's face: only the positive deltas of these soften (a child has no boned nose)
PROJECTION = {"nose-scale-depth-incr", "nose-scale-vert-incr", "nose-hump-incr", "nose-curve-convex",
              "nose-greek-incr", "nose-trans-forward", "chin-prominent-incr", "chin-prognathism-incr",
              "eyebrows-trans-forward", "forehead-trans-forward",
              "mouth-upperlip-volume-incr", "mouth-lowerlip-volume-incr",
              "nose-volume-incr", "nose-point-width-incr", "nose-scale-horiz-incr",
              "nose-nostrils-width-incr", "nose-flaring-incr"}
NO_BEARD = (None, "", "clean-shaven", "none")
# which sheet slot a dealt flaw speaks for (a flaw replaces only what it describes)
_FLAW_SLOT = (("nose", ("nose-",)), ("mouth", ("mouth-",)), ("jaw", ("chin-", "head-fat-")))
_HALVED = ("chin-width-incr", "chin-bones-incr", "chin-height-incr")


def _sided(label):
    return label.startswith(("cheek-", "eye-"))


def _face_tables_ok():
    tbls = [*NOSE_L.values(), *MOUTH_L.values(), *JAW_L.values(), *EYE_L.values(), *FLAW_L.values(),
            *SEX_BROW.values(), *FACE_L.values()]
    for d in tbls:
        for k in d:
            for lab in ((f"l-{k}", f"r-{k}") if _sided(k) else (k,)):
                assert lab in LOCAL_LABELS, f"face table label not in LOCAL_LABELS: {lab}"
    return True


def _merge_face(parts):
    """Same-sign contributions to one control combine as max + 0.35 * min (two tables saying 'strong
    chin' do not double); opposite signs just sum."""
    out = {}
    for d in parts:
        for k, v in d.items():
            a = out.get(k, 0.0)
            if a == 0.0 or v == 0.0 or (a > 0) != (v > 0):
                out[k] = a + v
            else:
                hi, lo = max(abs(a), abs(v)), min(abs(a), abs(v))
                out[k] = math.copysign(hi + 0.35 * lo, a)
    return out


def face_locals(rec):
    """The nose / mouth / jaw / eye / dealt-flaw / sex / seeded-variety controls of one soul, as
    {label: value} with sided stems already expanded to l-/r-. NOT called for the neutral record
    (bake_worker.py guards that the neutral moves < 0.1 mm: bindings are authored on it)."""
    p = rec["physique"]
    cid = rec["cid"]
    age = rec["age"] if rec["age"] is not None else 30
    traits = set(rec.get("physical_traits") or [])
    female = str(rec.get("gender") or "")[:1].lower() == "f"
    # identical twins copy the sheet, so they must copy the dice: seed from the anchor
    anchor = p.get("twin_anchor")
    seed = anchor if isinstance(anchor, str) and anchor else cid
    u = lambda salt: _seed01(seed, salt)                      # noqa: E731  uniform [0,1)
    # a Homely/Hideous soul's dealt flaws that are a face SHAPE (a Giant keeps his heavy jaw: no receding chin)
    flaws = [f for f in (rec.get("face_flaws") or []) if f in FLAW_L
             and not ("Giant" in traits and f == "a weak, receding chin")]
    jaw_key = "heavy" if "Giant" in traits else p.get("jaw")   # the prose says heavy of jaw
    face = {k: (0.5 * v if k in _HALVED else v) for k, v in FACE_L.get(p.get("face_shape"), {}).items()}
    sheet = {"nose": NOSE_L.get(p.get("nose"), {}), "mouth": MOUTH_L.get(p.get("mouth"), {}),
             "jaw": JAW_L.get(jaw_key, {})}
    # a dealt flaw replaces ONLY the feature it describes; a flaw that is no shape (pox, warts) replaces
    # nothing (review 11-15: 16% of Hideous souls had lost nose, mouth and jaw to no flaw at all)
    for slot, prefixes in _FLAW_SLOT:
        if slot == "jaw" and "Giant" in traits:
            continue
        if any(k.startswith(prefixes) for f in flaws for k in FLAW_L[f]):
            sheet[slot] = {}
    named = [("face", face), ("eye", EYE_L.get(p.get("eye_shape"), {})), *sheet.items(),
             *((f"flaw{i}", FLAW_L[f]) for i, f in enumerate(flaws))]
    forced = rec.get("face_strength")                         # the look sheet only: a fixed strength

    def strength(n):
        if n not in FACE_STRENGTH:
            return 1.0
        if forced is not None:
            return float(forced)
        lo, hi = FACE_STRENGTH[n]
        return lo + (hi - lo) * 0.5 * (u(f"fs:{n}:a") + u(f"fs:{n}:b"))

    gain = lambda n: FACE_GAIN.get(n.rstrip("0123456789"), 1.0) * strength(n)   # noqa: E731  ("flaw0" -> "flaw")
    parts = [{k: gain(n) * v * (1.0 + FACE_JITTER * (2.0 * u(f"fj:{n}:{k}") - 1.0)) for k, v in d.items()}
             for n, d in named]
    parts.append(SEX_BROW["F" if female else "M"])
    d = _merge_face(parts)
    for k in ("nose-trans-up", "mouth-trans-forward", "chin-height-incr"):
        d[k] = d.get(k, 0.0) + FACE_MICRO * (2.0 * u(f"fm:{k}") - 1.0)
    if not female and u("cleft") < CLEFT_P:
        d["chin-cleft-incr"] = 0.15 + 0.15 * u("cleft2")
    up = d.get("mouth-upperlip-volume-incr", 0.0)   # a lip under a moustache is not seen; EVERY beard style
    if up:                                          # carries one (beardkit.beard_with_moustache); boys wear none
        bearded = not female and age >= 18 and p.get("facial_hair") not in NO_BEARD
        d["mouth-upperlip-volume-incr"] = min(up, 0.0) if bearded else min(up, UPPERLIP_CAP)
    if d.get("mouth-lowerlip-volume-incr", 0.0) > LOWERLIP_CAP:
        d["mouth-lowerlip-volume-incr"] = LOWERLIP_CAP
    if age < 13:
        f = max(CHILD_PROJ_FLOOR, age / 13.0)
        for k in PROJECTION:
            if d.get(k, 0.0) > 0:
                d[k] *= f
    # Anny's targets are authored for -1..1: clamp BEFORE the breadth floor reads them; the floor's own
    # result is clamped by to_local_changes' clamp11 like every other control
    d = {k: max(-FACE_CLAMP, min(FACE_CLAMP, v)) for k, v in d.items()}
    d["head-scale-horiz-incr"] = d.get("head-scale-horiz-incr", 0.0) + BREADTH_BASE
    v_eff = d.get("head-scale-vert-incr", 0.0) + 0.55 * max(0.0, d.get("chin-height-incr", 0.0))
    h_eff = d["head-scale-horiz-incr"] + 0.25 * min(0.0, d.get("chin-width-incr", 0.0))
    if h_eff - v_eff < BREADTH_MIN:
        d["head-scale-horiz-incr"] += BREADTH_MIN - (h_eff - v_eff)
    out = {}
    for k, v in d.items():
        for lab in ((f"l-{k}", f"r-{k}") if _sided(k) else (k,)):
            out[lab] = v
    return out


assert _face_tables_ok()

# body_shape is skeletal breadth, distinct from body_fat's adiposity
BREADTH = {"slight": -0.20, "lean": -0.10, "average": 0.0,
           "stocky": 0.20, "stout": 0.15, "broad": 0.35}
# body_fat -> one signed adiposity scalar, smeared over every fat-bearing control
ADIPOSITY = {"gaunt": -0.90, "lean": -0.40, "average": 0.0,
             "soft": 0.50, "stout-fat": 0.95}


def _is_neutral(rec):
    return rec.get("cid") == "neutral" or rec.get("category") == "neutral"


def _seed01(cid, salt):
    h = hashlib.blake2b(f"{salt}:{cid}".encode(), digest_size=8).digest()
    return int.from_bytes(h, "big") / 2 ** 64


def age_param(years):
    """Real years -> Anny's age axis, piecewise-linear through the anchors."""
    ys, ps = AGE_ANCHOR_YEARS, AGE_ANCHOR_PARAM
    if years <= ys[0]:
        return ps[0]
    if years >= ys[-1]:
        return ps[-1]
    for i in range(len(ys) - 1):
        if ys[i] <= years <= ys[i + 1]:
            t = (years - ys[i]) / (ys[i + 1] - ys[i])
            return ps[i] + t * (ps[i + 1] - ps[i])
    return ps[-1]


def clamp01(v):
    return max(0.0, min(1.0, v))


def clamp11(v):
    return max(-1.0, min(1.0, v))


def to_phenotype(rec):
    """rec = one entry of chars.json. Returns the phenotype dict Anny.forward wants."""
    p = rec["physique"]
    cid = rec["cid"]
    age = rec["age"] if rec["age"] is not None else 30
    traits = set(rec.get("physical_traits") or [])
    female = str(rec.get("gender") or "")[:1].lower() == "f"

    # --- muscle: arms + chest, nudged by build and the Strong/Frail trait
    muscle = 0.55 * ARMS.get(p.get("arms"), 0.4) + 0.45 * CHEST.get(p.get("chest"), 0.45)
    muscle += SHAPE_MUSCLE.get(p.get("body_shape"), 0.0)
    if "Strong" in traits:
        muscle += 0.18
    if "Frail" in traits:
        muscle -= 0.22
    # children carry little muscle definition whatever the sheet says
    if age < 13:
        muscle = 0.5 * muscle + 0.5 * 0.35

    # --- weight: body_fat is the driver; this is the seed the solver refines
    weight = FAT.get(p.get("body_fat"), 0.5)

    # --- proportions is Anny's "ideal -> uncommon" axis, NOT leg length. Leg
    #     length is now driven properly by the upperlegs/lowerlegs-height locals,
    #     so this is just a per-soul deterministic jitter off ideal.
    proportions = clamp01(0.12 + 0.45 * _seed01(cid, "prop"))

    # --- cupsize: bust (None for males / girls under 14)
    bust = p.get("bust")
    cupsize = BUST.get(bust, 0.5) if bust else (0.5 if female else 0.02)

    # --- firmness: youth is firm, age and fat soften
    firm = 1.0 - clamp01((age - 16) / 60.0)
    firm = clamp01(0.65 * firm + 0.35 * (1.0 - FAT.get(p.get("body_fat"), 0.5)))

    return {
        "gender": 1.0 if female else 0.0,
        "age": age_param(age),
        "muscle": clamp01(muscle),
        "weight": clamp01(weight),
        "height": 0.5,        # solved against physique['height_cm']
        "proportions": proportions,
        "cupsize": clamp01(cupsize),
        "firmness": firm,
        # No race field exists in physique.py; keep the mixture neutral so we are
        # not silently inventing one. Deliberate, not an oversight.
        "african": 1 / 3, "asian": 1 / 3, "caucasian": 1 / 3,
    }


def to_local_changes(rec):
    """The rest of the sheet -> Anny's signed local shape controls.

    Returns TWO dicts, `frame` and `fat`, both {label: value}:

      frame  skeletal and muscular shape -- fixed, never solved
      fat    the adiposity direction at nominal strength

    They are split because the solver needs a mass lever that does NOT change
    stature. With only `height` and `weight` to pull on, both of which lengthen
    the body, a 5-year-old who needs more mass gets it by growing 9 cm taller.
    Scaling `fat` instead adds kilos where kilos actually sit.
    """
    p = rec["physique"]
    age = rec["age"] if rec["age"] is not None else 30
    traits = set(rec.get("physical_traits") or [])
    frame, fat = {}, {}

    def _put(d, label, value):
        if abs(value) > 1e-6:
            d[label] = d.get(label, 0.0) + value

    def add(label, value):
        _put(frame, label, value)

    def add_lr(stem, value):
        add(f"l-{stem}", value)
        add(f"r-{stem}", value)

    def fadd(label, value):
        _put(fat, label, value)

    def fadd_lr(stem, value):
        fadd(f"l-{stem}", value)
        fadd(f"r-{stem}", value)

    def table(tbl, key, sym=False):
        for label, vocab in tbl.items():
            v = vocab.get(key)
            if v is None:
                continue
            (add_lr if sym else add)(label, v)

    table(SHOULDERS, p.get("shoulders"))
    # upperarm-shoulder-muscle is a paired control; SHOULDERS wrote the bare stem
    if "upperarm-shoulder-muscle-incr" in frame:
        v = frame.pop("upperarm-shoulder-muscle-incr")
        add_lr("upperarm-shoulder-muscle-incr", v)
    female = str(rec.get("gender") or "")[:1].lower() == "f"
    if not female and not _is_neutral(rec):
        table(CHEST_MALE, p.get("chest"))
    else:
        table(CHEST_L, p.get("chest"))
    table(ARMS_L, p.get("arms"), sym=True)
    table(ARMS_G, p.get("arms"))
    table(WAIST_L, p.get("waist"))
    table(HIPS_L, p.get("hips"))
    table(LEGS_L, p.get("legs"))
    table(FEET_L, p.get("feet"), sym=True)
    if p.get("bust"):
        table(BUST_L, p["bust"])
    if FACE_V2 and not _is_neutral(rec):
        for label, v in face_locals(rec).items():
            add(label, v)
    else:       # the neutral (guarded to move < 0.1 mm) and the look sheet's BEFORE
        row = FACE_L_V1_LONG if (not FACE_V2 and p.get("face_shape") == "long") else FACE_L.get(p.get("face_shape"), {})
        for label, v in row.items():
            (add_lr if label.startswith("cheek") else add)(label, v)

    # --- skeletal breadth from body_shape
    b = BREADTH.get(p.get("body_shape"), 0.0)
    add("measure-shoulder-dist-incr", b)
    add("torso-scale-horiz-incr", 0.6 * b)
    add("hip-scale-horiz-incr", 0.35 * b)

    # --- adiposity from body_fat, smeared everywhere fat actually sits.
    #     THIS is what the first pass was missing: it is the difference between
    #     a BMI ceiling of 25 and one of 52. Kept separate so the solver can
    #     scale it to hit mass without touching stature.
    g = ADIPOSITY.get(p.get("body_fat"), 0.0)
    fadd("head-fat-incr", 0.55 * g)
    fadd("neck-double-incr", max(0.0, g) * 0.90)
    fadd("measure-neck-circ-incr", 0.35 * g)
    fadd_lr("cheek-volume-incr", 0.50 * g)
    fadd_lr("cheek-inner-incr", 0.40 * g)
    fadd_lr("upperarm-fat-incr", 0.55 * g)
    fadd_lr("lowerarm-fat-incr", 0.45 * g)
    fadd_lr("upperleg-fat-incr", 0.60 * g)
    fadd_lr("lowerleg-fat-incr", 0.45 * g)
    fadd("torso-scale-horiz-incr", 0.40 * g)
    fadd("torso-scale-depth-incr", 0.30 * g)
    fadd("measure-waist-circ-incr", 0.50 * g)
    fadd("stomach-tone-incr", -0.50 * g)
    fadd("hip-scale-depth-incr", 0.30 * g)
    fadd("measure-thigh-circ-incr", 0.40 * g)
    fadd("measure-calf-circ-incr", 0.30 * g)
    fadd("buttocks-volume-incr", 0.25 * g)

    # nothing in physique.py rolls pregnancy, but the control exists and works --
    # a record may set `pregnant` to demonstrate it
    add("stomach-pregnant-incr", float(rec.get("pregnant") or 0.0))

    # --- muscle definition follows the arms roll down into the legs
    am = ARMS_L["upperarm-muscle-incr"].get(p.get("arms"), 0.0)
    add_lr("upperleg-muscle-incr", 0.5 * am)
    add_lr("lowerleg-muscle-incr", 0.5 * am)
    if "Strong" in traits:
        add("torso-muscle-dorsi-incr", 0.45)
        add_lr("upperarm-muscle-incr", 0.20)
    if "Frail" in traits:
        add("torso-muscle-dorsi-incr", -0.40)
        add_lr("upperarm-muscle-incr", -0.20)

    # --- facial ageing (mild: the face is blanked, only the skull shows)
    add("head-age-incr", clamp11((age - 35) / 45.0) * 0.5)

    # children are not small adults: soften every muscle control toward zero
    if age < 13:
        f = max(0.15, age / 13.0)
        for k in list(frame):
            if "muscle" in k or "vshape" in k or "bones" in k:
                frame[k] *= f

    for d in (frame, fat):
        unknown = [k for k in d if k not in LOCAL_LABELS]
        assert not unknown, f"local labels not declared in LOCAL_LABELS: {unknown}"
    return ({k: clamp11(v) for k, v in frame.items() if abs(v) > 1e-6},
            {k: v for k, v in fat.items() if abs(v) > 1e-6})


# The adiposity direction at full strength -- what the solver scales to trade
# kilos for shape without touching stature. Same layout as the `fat` dict above.
FAT_DIRECTION = {
    "head-fat-incr": 0.55, "neck-double-incr": 0.90, "measure-neck-circ-incr": 0.35,
    "torso-scale-horiz-incr": 0.40, "torso-scale-depth-incr": 0.30,
    "measure-waist-circ-incr": 0.50, "stomach-tone-incr": -0.50,
    "hip-scale-depth-incr": 0.30, "measure-thigh-circ-incr": 0.40,
    "measure-calf-circ-incr": 0.30, "buttocks-volume-incr": 0.25,
    **{f"{s}-{k}": v for k, v in
       (("cheek-volume-incr", 0.50), ("cheek-inner-incr", 0.40),
        ("upperarm-fat-incr", 0.55), ("lowerarm-fat-incr", 0.45),
        ("upperleg-fat-incr", 0.60), ("lowerleg-fat-incr", 0.45))
       for s in ("l", "r")},
}
assert all(k in LOCAL_LABELS for k in FAT_DIRECTION)


# ---------------------------------------------------------------------------
# targets
# ---------------------------------------------------------------------------

# physique.py derives mass from an ADULT BMI table with a flat -4.0 for under-13s.
# That does not hold at the bottom of the growth curve: it rolled a newborn at
# 49 cm / 5.7 kg, i.e. BMI 23.7, where a real neonate is ~13. Solving against
# that target is what dragged the first pass's newborn up to 59 cm. Cap the
# target BMI on a real infant curve and record that we did.
_BMI_CAP = [(0, 14.5), (0.5, 18.0), (1.0, 19.0), (2.0, 18.5),
            (3.0, 18.0), (5.0, 17.5), (8.0, 18.0), (13.0, 19.5)]


def _bmi_cap(age):
    if age >= _BMI_CAP[-1][0]:
        return None
    for (a0, b0), (a1, b1) in zip(_BMI_CAP, _BMI_CAP[1:]):
        if age <= a1:
            t = (age - a0) / (a1 - a0)
            return b0 + t * (b1 - b0)
    return None


def targets(rec):
    """Height (m) and mass (kg) the solver must hit, plus why they may differ
    from the sheet."""
    p = rec["physique"]
    age = rec["age"] if rec["age"] is not None else 30
    h_m = p["height_cm"] / 100.0
    sheet_kg = float(p["weight_kg"])
    kg, note = sheet_kg, None
    cap = _bmi_cap(age)
    if cap is not None:
        sheet_bmi = sheet_kg / h_m ** 2
        if sheet_bmi > cap:
            kg = round(cap * h_m ** 2, 2)
            note = (f"sheet BMI {sheet_bmi:.1f} is non-physiological at age {age}; "
                    f"capped to {cap:.1f} ({sheet_kg} kg -> {kg} kg)")
    return {"height_m": h_m, "mass_kg": kg,
            "sheet_mass_kg": sheet_kg, "mass_note": note}


# Fields the solver drives.
SOLVED = ("height", "weight")
