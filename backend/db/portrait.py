"""
Portraits — painting a soul from the body the dice already dealt it.

ONE module, two consumers: `portrait_engine.py` (which ships) and
`portrait_probe.py` (which tests). The probe imports what the engine imports, so
the probe is a regression test for the composer that actually runs, not for a
copy of it that drifted.

THE REUSE THAT MAKES THIS WORK
------------------------------
db/physique.py's describe_physique() was written as "the LLM's eyes and the
image-gen seed" and returns exactly three clauses:

    "average-built, 157 cm and 49 kg"                             <- build
    "sloped shoulders, sinewy arms, narrow waist, small bust"     <- torso
    "long brown hair, hooded green eyes, a weathered heart face"  <- head

Split on "; " and each clause routes to the field it was born for. No new
body-describer exists, and none should. And because roll_physique seeds on
random.Random(f"physique:{cid}"), a soul's body is fixed forever — so we seed the
portrait the same way, and a soul's FACE is fixed forever too.

WHAT NEVER REACHES THE CANVAS
-----------------------------
hidden_traits and secret. A portrait must not leak that a man is a murderer.
Only visible_traits + physical_traits are painted.

THE MODEL (bake-off 2026-07-14; Z-Image adopted 2026-07-15)
-----------------------------------------------------------
Z-Image-Turbo (Tongyi 6B DiT) is the shipping painter — 8 steps, ~6 s at
1024x1408, on INT8 weights (~6 GB) plus a Qwen-3-4B encoder (~4 GB). It replaced
ERNIE-Image-Turbo (Baidu 8B DiT), which was evaluated and then DROPPED: ERNIE ran
pinned at CFG 1 with guidance off, and its clothing suffered for it. ERNIE had
itself beaten Ideogram 4 (whose structured-JSON bbox proved DECORATIVE — asked
for a head filling 41% of frame height, got ~25% — and which smiles in every
image despite being told not to, at 4x the cost) and SDXL/RealVisXL (best skin,
but framing so inconsistent one soul came out cropped INSIDE the face). The ERNIE
and SDXL weights are deleted; this module speaks Z-Image only (see graph_zimage).
"""
import hashlib
import json
import os
import random
import re

from db import finance_model, outfit_store, religion_catalog, world_paths
from db.ages import INFANT_AGE, ROMANCE_MIN, is_infant
from db.gen_style import IMAGE_BAN
from db.physique import (describe_physique, describe_physique_parts, get_physique,
                         face_marks as physique_face_marks,
                         shown_age as _shown_age)

# ---------------------------------------------------------------------------
# canvas, framing, crop
# ---------------------------------------------------------------------------

# A waist-up composition puts the head at ~1/3 of frame height instead of ~1/2,
# so a SQUARE canvas would leave the face too few pixels to survive the avatar
# crop. Go taller rather than tighter: the face keeps ~470px of height, and the
# avatar crop DOWNsamples into 256 rather than upsampling out of ~300.
# (Both dims must be /16 for the flux2 latent.)
CANVAS_W, CANVAS_H = 1024, 1408
AVATAR_PX = 256          # stored size; the HUD's 34/46px slot downscales it

# [y_min, x_min, y_max, x_max], 0..1000 normalized.
# NOTE these are a REQUEST, not a promise — Z-Image reads prose, not boxes. They
# shape the prompt and serve as the fallback crop when no face can be found.
BBOX_HEAD = [60, 330, 400, 670]
BBOX_TORSO = [340, 100, 1000, 900]

YUNET = os.path.join(world_paths.BACKEND_DIR, "models", "face_detection_yunet.onnx")
_detector = None


def face_of(img):
    """Locate the sitter's face. Returns (head_cx, eye_cy, face_h, nose_x) or None.

    Two hard-won details:

    1. A skin-COLOUR heuristic was the obvious cheap answer and it failed — a
       sunlit window and a warm daub wall both read as flesh and dragged the crop
       off the head. Measure with a real detector.
    2. Use the eyes for the VERTICAL anchor only. In a three-quarter view the far
       eye foreshortens, so the eye midpoint sits well inside the turned side of
       the head (measured: face-box centre x=509 vs eye midpoint x=452) — centring
       on it biases every crop toward the way the sitter faces. The face BOX
       centre is the honest head centre.
    """
    global _detector
    if not os.path.exists(YUNET):
        return None
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    w, h = img.size
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(YUNET, "", (w, h), 0.6, 0.3, 5000)
    _detector.setInputSize((w, h))
    n, faces = _detector.detect(np.array(img)[:, :, ::-1].copy())   # RGB -> BGR
    if faces is None or not len(faces):
        return None
    # The sitter is the biggest face: a blurred face in the depth of a hall is
    # not the subject.
    f = max(faces, key=lambda r: r[2] * r[3])
    fx, fy, fw, fh = f[0], f[1], f[2], f[3]
    return float(fx + fw / 2), float((f[5] + f[7]) / 2), float(fh), float(f[8])


def avatar_box(img):
    """The square the avatar is cut from: measured off the real face when we can
    find one, the BBOX_HEAD prior when we cannot."""
    w, h = img.size
    found = face_of(img)
    if found:
        head_cx, eye_cy, face_h, nose_x = found
        # YuNet's box is brow-to-chin, NOT the whole head: 3.1x swallowed a
        # window and half a torso. ~1.8x = head, hair, and a collar of air.
        side = int(1.8 * face_h)
        cx = head_cx + 0.18 * (nose_x - head_cx)   # a little "looking room"
        cy = eye_cy + 0.16 * side                  # eyes on the upper third
    else:
        hy0, hx0, hy1, hx1 = [v * h // 1000 if i % 2 == 0 else v * w // 1000
                              for i, v in enumerate(BBOX_HEAD)]
        cx, cy = (hx0 + hx1) / 2, (hy0 + hy1) / 2
        side = int(1.45 * (hy1 - hy0))
    side = max(64, min(side, w, h))
    half = side // 2
    x0 = int(max(0, min(cx - half, w - side)))
    y0 = int(max(0, min(cy - half, h - side)))
    return (x0, y0, x0 + side, y0 + side)


def crop_avatar(img, px=AVATAR_PX):
    """The square avatar the HUD circle is cut from."""
    from PIL import Image
    return img.crop(avatar_box(img)).resize((px, px), Image.LANCZOS)


def skin_fraction(img, grid=64):
    """Loose HSV skin range. Not a face detector — a tripwire. Too little skin in
    the avatar crop means the framing was missed; too much means it cut inside
    the face."""
    hsv = img.convert("HSV").resize((grid, grid))
    px = list(hsv.getdata())
    hit = sum(1 for h, s, v in px
              if (h <= 30 or h >= 240) and 25 <= s <= 190 and v >= 60)
    return hit / len(px)


# ---------------------------------------------------------------------------
# the world's own words
# ---------------------------------------------------------------------------

# In-world backdrops. Shallow depth of field: the room is PRESENT but thrown out
# of focus, so it survives the crop to 34px without becoming noise.
STATION_BACKDROP = {
    "noble": "behind them a richly appointed chamber, a woven tapestry and "
             "carved dark wood, thrown far out of focus",
    "officer": "behind them the interior of a great hall, a trestle and a "
               "tally-stick against the wall, thrown far out of focus",
    "martial": "behind them the wall of a hall hung with a round shield and "
               "crossed spears, thrown far out of focus",
    "clergy": "behind them a bare stone cloister wall and a narrow window, "
              "thrown far out of focus",
    "merchant": "behind them the cluttered interior of a trading hall, thrown "
                "far out of focus",
    "servant": "behind them a smoky kitchen wall and hanging cloth, thrown far "
               "out of focus",
    "commoner": "behind them the mud-and-thatch wall of a cottage in flat "
                "overcast daylight, thrown far out of focus",
}
PLAIN_BACKDROP = "behind them a plain, near-black background, unlit and empty"

STATION_PALETTE = {
    "noble": ["madder red", "ermine white", "gold thread", "dark oak"],
    "officer": ["russet", "woad blue", "good grey wool", "brass"],
    "martial": ["riveted steel", "oiled leather", "dark wool", "iron grey"],
    "clergy": ["coarse brown", "unbleached linen", "grey stone"],
    "merchant": ["broadcloth blue", "road dust", "tan leather"],
    "servant": ["household drab", "grey wool", "soot"],
    "commoner": ["undyed cream wool", "mud brown", "moss green", "iron grey"],
}

# Only dresses the station PRESET — never authored clothing, which states its own
# quality and would end up "a coarse, stained kirtle, well made, sound cloth".
WEALTH_ADJ = {
    "princely": "richly made, the cloth costly",
    "heavy": "well made, sound cloth",
    "comfortable": "decent, plainly kept",
    "lean": "worn, much mended",
    "destitute": "threadbare and patched",
}

# Marks a portrait CAN show. Lisping/Stuttering/Clubfooted are invisible
# from the waist up.
#
# Dwarf and Giant used to be excluded here on the grounds that stature "lives in
# the height and means nothing in a half-length shot". That is true of height
# alone and false of everything else: both conditions are legible in PROPORTION
# — the head against the shoulders, the length of the arm — which is precisely
# what a half-length portrait frames. With them absent, nothing whatsoever about
# either trait reached the canvas, and the wizard now offers both.
VISIBLE_MARK = {
    "Albino": "white hair, chalk-pale skin, pale pink-grey eyes",
    "Hunchbacked": "one shoulder markedly higher, a curved upper back, "
                   "the neck carried forward of the spine",
    "Blind": "clouded, unfocused eyes",
    "Dwarf": "the build of dwarfism — a head large in proportion to the "
             "shoulders, short upper arms, a broad brow",
    "Giant": "a massive frame that fills the frame, heavy of jaw and brow, "
             "hands out of all proportion",
    "Scarred": "an old scar across the face",
    "Pockmarked": "skin pitted with old pox scars",
    "One-Eyed": "one eye lost, the socket scarred over",
}

# Marks that DICTATE colouring, and what they dictate. A trait is the authority
# here, not the rolled sheet: physique.py honours Albino when it rolls, but a
# sheet rolled BEFORE the trait was assigned (the wizard's picks land after
# generate_character has already frozen one) describes a different person
# entirely. Appending the mark to that sheet's own words produced the reported
# bug in a single clause — "long brown hair, ..., white hair, chalk-pale skin" —
# and then age_skin re-asserted the brown at the end of the prompt, emphatically,
# so brown won. Reconciled before any of it is written.
MARK_OVERRIDES = {
    "Albino": {"hair_colour": "white", "complexion": "pale",
               "eye_colour": "pale pink-grey"},
    # ONE comma-free colour: _face_clause splits the head on commas and keeps
    # only the pieces naming "eyes", so "clouded, unfocused" reached the
    # opening phrase as "unfocused eyes" alone and Alice of Briarcliff was
    # painted with plain grey ones (2026-09-29). The colour is only the
    # sheet's word; paintable_head says it to the painter as BLIND_EYES.
    "Blind": {"eye_colour": "milky-white clouded"},
}

# THE BLIND EYE AS THE PAINTER OBEYS IT. "milky-white clouded eyes" alone
# painted clear eyes on 3 of 3 blind souls (Hawise of Greenhollow, 2026-09-30:
# "It's meant to have foggy eyes"). Measured on 8 blind souls at their own
# seeds: this wording clouded 6 and fogged the other 2. What was tried and
# failed, so nobody walks it again — "foggy"/"haze over each iris" (0-2 of 8);
# "no visible pupils" (3 of 8); "an opaque milky-white FILM" painted a white
# blindfold on a hooded-eyed man; a vacant-gaze mien undid the eyes entirely.
# Comma-free for _face_clause. Swapped in by paintable_head, so the opening
# phrase and head_desc both carry it.
BLIND_EYE_COLOUR = MARK_OVERRIDES["Blind"]["eye_colour"]
BLIND_EYES = ("blind eyes turned milky-white by thick cataracts with the "
              "pupils clouded over")

# THE ONE HIDDEN TRAIT THE CANVAS SHOWS (the user, 2026-09-29: "Can we make
# vampires have red eyes?"). A deliberate exception to "hidden traits never
# reach the canvas": the colour is the whole of it — load_soul reads only this
# flag, never the hidden list itself, so nothing else can ride it.
VAMPIRE_EYES = "blood-red"

# THE PAINTED FACE of a Lustful woman (the user, 2026-09-29: "thicker makeup
# on them lustful people"). Said in the OPENING phrase, after her own face,
# because only the opening binds (_face_clause). Nouns, not moods (TRAIT_MIEN's
# phrase law). A woman grown only — no painted child.
LUSTFUL_PAINT = ("eyes heavily lined with dark kohl, lips and cheeks thickly "
                 "rouged")
LUSTFUL_PAINT_MIN_AGE = ROMANCE_MIN   # a sexualised look: the romance floor (user, 2026-11-21)

# Marks that DICTATE a rolled FEATURE while keeping their VISIBLE_MARK line.
# Separate from MARK_OVERRIDES on purpose: `marks` below drops any trait that
# appears in MARK_OVERRIDES (its colouring is already folded into the head
# clause), and Giant must NOT be dropped — "a massive frame that fills the
# frame, hands out of all proportion" is most of what the trait looks like.
#
# THE CONTRADICTION THIS SETTLES: VISIBLE_MARK['Giant'] says "heavy of jaw and
# brow", and the jaw is now rolled — so a Giant could roll narrow (38% of men,
# 62% of women) and the one prompt would say "narrow-jawed" in the opening, "a
# narrow jaw" in the head clause and "heavy of jaw" in the marks. The trait
# outranks the sheet, the same law MARK_OVERRIDES keeps for colouring.
MARK_FEATURE_OVERRIDES = {
    "Giant": {"jaw": "heavy"},
}

# THE NATURE YOU CAN READ OFF A FACE. The user's whole ask: a proud soul should
# LOOK proud, a pious one devout, a lecher should have the glint. So the VISIBLE
# personality traits become expression and bearing. (hidden_traits and the secret
# NEVER reach the canvas — a portrait must not betray a murderer — and load_soul
# does not even fetch them, so this is safe by construction.) Each entry is
# (vividness, phrase): vividness picks which of a soul's 3 traits dominates the
# face, because painting all three at once is a muddle. Loud reads win.
# Phrase law, learned from the shipped worlds: at CFG 1.0 the model draws
# NOUNS — brows, lids, pupils, whites, jaw muscle, head angle — and shrugs
# off mood adjectives. Worse, a positive token inside a negation still fires
# ("grin showing teeth ... unsmiling" painted a friendly grinning man on a
# Lunatic), so a dark mien must never carry smile/grin words at all. The
# vividness-1 tier stays deliberately soft — those faces SHOULD be quiet.
TRAIT_MIEN = {
    "Arrogant": (3, "a proud, disdainful set to the mouth, the chin lifted, looking down at the viewer"),
    "Wrathful": (3, "brows driven down and together, the jaw clenched with "
                    "knotted muscle, colour risen high in the cheeks, the "
                    "stare fixed hard on the viewer"),
    "Lustful": (3, "heavy-lidded eyes fixed on the viewer, one brow a touch "
                   "raised, a knowing half-smile at one corner of the mouth"),
    "Zealous": (3, "eyes stretched wide and fixed past the viewer as on a "
                   "vision, brows raised, lips parted mid-prayer"),
    "Lunatic": (3, "eyes stretched far too wide, the whites showing all "
                   "round the irises, pinpoint pupils, brows arched high "
                   "and uneven, strands of hair astray, the head tipped a "
                   "few degrees off level — a wild, unhinged stare"),
    "Possessed": (3, "wide, staring, unblinking eyes, dark-ringed, the pupils "
                     "large and black — an empty, unsettling, creepy stare"),
    "Imbecile": (3, "a slack, vacant, uncomprehending stare, the mouth hanging "
                    "half-open"),
    "Callous": (2, "lids half-lowered over an unmoving stare, the mouth a "
                   "flat straight line, the face slack of feeling"),
    "Compassionate": (2, "the inner ends of the brows tilted upward, soft "
                         "creases at the eyes, a gentle unforced warmth"),
    "Cynical": (2, "a dry, sceptical arch of the brow, unimpressed"),
    "Craven": (2, "wide, fearful, darting eyes, the shoulders drawn in and "
                  "slightly cringing"),
    "Brave": (2, "the chin level, eyes wide open and steady on the viewer, "
                 "the brow smooth"),
    "Deceitful": (2, "the eyes cut sideways toward the viewer while the head "
                     "angles away, lids narrowed, lips pressed thin"),
    "Vengeful": (2, "the brow lowered, eyes narrowed and locked on the "
                    "viewer, nostrils flared, the jaw set forward"),
    "Greedy": (2, "eyes narrowed and fixed on the viewer as if pricing them, "
                  "lips slightly parted, the head craned a fraction forward"),
    "Paranoid": (2, "a wary, distrustful glance from the corner of the eye"),
    "Ambitious": (2, "the chin tipped up, eyes bright and fixed on a point "
                     "past the viewer's shoulder, the brows gathered"),
    "Gregarious": (2, "a bright, sociable warmth, on the verge of a smile"),
    "Shy": (2, "a bashful, downcast glance that avoids the eye"),
    "Drunkard": (2, "a florid face, the nose and cheeks red-veined, with "
                    "bloodshot, watery, heavy-lidded eyes"),
    "Stubborn": (2, "a set, immovable jaw"),
    "Eccentric": (2, "one brow riding higher than the other, the gaze "
                     "focused somewhere past the viewer's shoulder, collar "
                     "and hair slightly askew"),
    "Witty": (2, "a crooked half-smile and a glint in the eye, as if "
                 "a jest is on the tip of the tongue"),
    "Heretic": (2, "the lids lowered, the gaze slid aside and held there, "
                   "the mouth shut in a hard line"),
    "Humble": (1, "a modest, unassuming look"),
    "Calm": (1, "a still, unruffled calm"),
    "Chaste": (1, "a cool, guarded composure"),
    "Forgiving": (1, "a mild, easy, untroubled look"),
    "Generous": (1, "an open, genial warmth"),
    "Just": (1, "a grave, even, fair-minded look"),
    "Arbitrary": (1, "a capricious, mercurial glint"),
    "Honest": (1, "a frank, open, direct gaze"),
    "Temperate": (1, "a sober, measured composure"),
    "Patient": (1, "an unhurried, patient calm"),
    "Impatient": (1, "a restless, impatient tightness about the eyes"),
    "Trusting": (1, "an open, guileless expression"),
    "Content": (1, "a settled, easy contentment"),
    "Diligent": (1, "an alert, attentive steadiness"),
    "Lazy": (1, "a languid, half-interested ease"),
    "Loyal": (1, "a steadfast, dependable look"),
    "Fickle": (1, "a restless, changeable expression"),
    "Genius": (1, "a quick, brilliant, penetrating gaze"),
    "Intelligent": (1, "a sharp, quick-witted look"),
    "Unintelligent": (1, "a slow, incurious expression"),
}

# The physical traits you CAN see head-and-torso. Beautiful/Handsome is gendered
# in _looks_of; Strong/Frail describe the FRAME and join the opening adjectives.
# Homely/Hideous carry their own counterweight — Z-Image's beauty prior shrugs
# off a polite "plain", so the plain must be said like you mean it.
TRAIT_LOOK = {
    "Comely": "pleasant, attractive features",
    "Homely": "a plain, homely face, the features heavy and unlovely — not a "
              "pretty face",
    "Hideous": "coarse, misshapen, unfortunate features — an ugly face",
}

# CONCRETE flaws beat evaluative words: photo captions almost never say "ugly"
# (so the word is weakly grounded and the beauty prior rolls over it), but they
# DO name a bulbous nose or crooked teeth. Seeded per soul, so every Homely or
# Hideous face is unlovely its own way — and the same way on every repaint.
# Homely draws the mild pool; Hideous draws more, from the harsh one.
_HOMELY_FEATURES = [
    "a large, heavy nose", "a weak, receding chin", "small close-set eyes",
    "a heavy overhanging brow", "ears that stand out", "crooked teeth",
    "a doughy, shapeless face", "heavy jowls", "thin, colourless lips",
    "a broad, lumpy nose",
]
_HIDEOUS_FEATURES = [
    "a bulbous, pockmarked nose", "warts on the cheek and chin",
    "a lumpy, misshapen face", "crooked, discoloured teeth",
    "drooping, mismatched eyes", "sagging jowls",
    "a jutting, underslung jaw", "pitted, coarse skin",
    "one drooping eyelid", "sparse, patchy eyebrows",
    "gapped, leaning teeth", "a thick, bull neck",
]


def _ugly_features(cid, trait):
    pool, n = ((_HIDEOUS_FEATURES, 3) if trait == "Hideous"
               else (_HOMELY_FEATURES, 2))
    rng = random.Random(f"ugly:{cid}")
    return rng.sample(pool, n)


# THE SAME MEDICINE FOR THE BEAUTIFUL. The ugly branch has always dealt CONCRETE
# features and it works — a Homely soul comes out unmistakably themselves. The
# beautiful got "fine even features", which is not a description at all but an
# instruction to AVERAGE the face, and it is the single biggest reason a cast of
# handsome young nobles came out looking related: told to be beautiful and
# regular and nothing else, Z-Image paints its own mean youth every time.
#
# DISJOINT FROM THE SHEET BY CONSTRUCTION. physique.py now rolls the nose, the
# mouth and the jaw, so nothing here may name one — these are the graces the
# sheet does not model. (Nor the brow: TRAIT_MIEN owns that.)
_PRETTY_FEATURES = [
    "high, clear cheekbones",
    "large, clear eyes set well apart",
    "long dark lashes",
    "even white teeth",
    "a cleft in the chin",
    "smooth, unblemished skin",
    "a long, elegant neck",
    "a warm, even colour in the cheeks",
    "a dimple in one cheek",
    "a fine, straight hairline and a clear temple",
]


# A GRACE MUST NOT DENY A MARK THE SAME PROMPT INSISTS ON. Beauty and the
# visible afflictions are not exclusive — a Comely blind woman is perfectly
# ordinary — but "clouded, unfocused eyes" and "large, clear eyes set well
# apart" cannot both be true of one face, and the painter given both draws
# neither. Keyed on the mark; the values are substrings of the graces to drop.
_GRACE_CONFLICT = {
    "Blind": ("eyes", "lashes"),
    "One-Eyed": ("eyes", "lashes"),
    "Scarred": ("unblemished",),
    "Pockmarked": ("unblemished",),
    "Albino": ("lashes", "colour in the cheeks"),   # white lashes, bloodless skin
}
# Not a trait but a sheet value, so it is handled beside them in compose.
_BALDING_CONFLICT = ("hairline",)


def _fair_features(cid, trait, avoid=()):
    """Concrete graces for Comely (one) and Beautiful/Handsome (two), seeded per
    soul — so every handsome face is handsome its own way, and the same way on
    every repaint.

    `avoid` drops the graces that would contradict a mark this soul actually
    carries (see _GRACE_CONFLICT). Sampling from the FILTERED pool, so a soul's
    graces stay stable for a given set of marks.
    """
    pool = [g for g in _PRETTY_FEATURES
            if not any(bad in g for bad in avoid)] or list(_PRETTY_FEATURES)
    rng = random.Random(f"fair:{cid}")
    want = 2 if trait == "Beautiful/Handsome" else 1
    return rng.sample(pool, min(want, len(pool)))
TRAIT_FRAME = {
    "Strong": "hard-muscled and powerful",
    "Frail": "thin and frail",
}

# The opening adjectives the loud looks contribute (see to_text: the front of
# the prompt is the only place the beauty prior can be beaten at CFG 1). At
# CFG 1 a single word ("ugly") loses to the model's aesthetic prior; the lead
# needs real weight up front, so both loud looks carry an emphatic two-word
# pair (the dealt concrete flaws ride in head_desc, where they now survive
# use_prose too — a noun phrase spliced into the adjective chain reads as
# gibberish, so the lead stays adjectives only). Comely
# stays out by design — it is the SOFT bias.
_LOOK_LEAD = {"Homely": "plain-faced, unlovely", "Hideous": "ugly, misshapen"}


# The two miens loud enough to earn a place in the OPENING adjectives, same
# reasoning as _LOOK_LEAD: the front of the prompt is where a prior is beaten,
# and "wild-eyed"/"hollow-eyed" are caption-native words the model has
# actually seen. Applied only when that trait WINS the mien, so the lead
# never promises an expression the face is not wearing.
_MIEN_LEAD = {"Lunatic": "wild-eyed", "Possessed": "hollow-eyed"}


# ONE ROLLED FACE WORD FOR THE OPENING. The subject phrase is the only slot CFG
# 1 reliably obeys, and it carried nothing whatsoever about the face — age, sex,
# beauty tier and build, all of which a hundred souls share. A nose or a jaw is
# the most legible thing that tells one young face from another, so one of them
# rides up front where it binds.
#
# ONLY THE DISTINCTIVE VALUES ARE HERE. "a straight nose" or "a round jaw" says
# nothing a painter can act on and would just crowd the phrase, so those map to
# nothing and roughly half the cast leads on the body alone, as before.
# Every value here must read as an ADJECTIVE standing alone in a chain of them
# ("a 53-year-old broad-nosed, stout woman"). "high-bridged" is deliberately
# absent: on its own it names no feature — it went out as "a 53-year-old
# high-bridged, broad-framed woman" — and it keeps its place in the marks
# clause, where it has its noun.
_NOSE_LEAD = {"aquiline": "aquiline-nosed", "snub": "snub-nosed",
              "broad": "broad-nosed", "hooked": "hook-nosed",
              "long, straight": "long-nosed", "flat-bridged": "flat-nosed",
              "thick": "thick-nosed"}
_JAW_LEAD = {"square": "square-jawed", "strong": "strong-jawed",
             "heavy": "heavy-jawed", "narrow": "narrow-jawed", "long": "long-jawed"}


def _face_lead(cid, fm, age=None):
    """The one face word that joins the opening adjectives, or "". Seeded per
    soul so a face leads on its nose or its jaw consistently, for life.

    It is said TWICE on purpose — here as an adjective and again as a noun in
    the face-marks clause. That is the hair pattern (head_desc names the colour,
    age_skin re-asserts it), and it is reinforcement of a NOUN the model draws,
    not the evaluative double that made every beauty the same face.
    """
    # NEVER FOR A CHILD. physique.py refuses to roll a child an adult's bones,
    # and the loud front-of-prompt slot must not undo that: a child's face is
    # round and soft and that is the whole of it. "A 3-year-old narrow-jawed
    # boy" is a description of nobody.
    from db.physique import CHILD_FACE_AGE
    if age is not None and age < CHILD_FACE_AGE:
        return ""
    picks = [w for w in (_NOSE_LEAD.get((fm or {}).get("nose") or ""),
                         _JAW_LEAD.get((fm or {}).get("jaw") or "")) if w]
    if not picks or not cid:
        return ""
    return random.Random(f"facelead:{cid}").choice(picks)


def _mien_winner(visible_traits):
    """The trait whose expression the face wears, or None. The MOST VIVID
    wins; ties break on the stored order, which is stable per soul."""
    picks = sorted(
        ((TRAIT_MIEN[t][0], t) for t in (visible_traits or []) if t in TRAIT_MIEN),
        key=lambda x: -x[0])
    return picks[0][1] if picks else None


def _mien_of(visible_traits):
    """The dominant expression a soul wears, from their VISIBLE traits. ONE, not
    a blend: two expressions on one face muddy each other (a lustful glint AND
    kind eyes read as neither), and the reference look is a single clear read —
    a proud face, a devout face. The other traits still live in the dossier
    text; the face wears the loudest one."""
    winner = _mien_winner(visible_traits)
    return TRAIT_MIEN[winner][1] if winner else "a level, composed expression"


def _looks_of(physical_traits, fem, cid=None, avoid=()):
    """Face-appearance phrases from physical traits (Strong/Frail handled apart).

    With a cid, every looks trait grows SEEDED CONCRETE FEATURES — flaws for
    Homely/Hideous, graces for Comely and Beautiful/Handsome. That concrete half
    is the part the painter actually obeys; the evaluative half lives in the
    subject phrase, said once.
    """
    out = []
    for t in (physical_traits or []):
        if t in ("Beautiful/Handsome", "Comely"):
            # NO EVALUATIVE WORD HERE. "strikingly handsome" already LEADS the
            # subject phrase (see compose) — saying it again bought nothing but
            # a second vote for the model's own idea of handsome, and the
            # "fine even features" it rode in with was an averaging instruction
            # that actively erased the soul. Concrete graces instead, exactly as
            # the ugly branch below deals concrete flaws.
            if cid:
                out.append(", ".join(_fair_features(cid, t, avoid)))
            elif t == "Comely":
                # Comely is deliberately absent from _LOOK_LEAD (it is the SOFT
                # bias), so with no cid to deal from it would vanish entirely.
                out.append(TRAIT_LOOK["Comely"])
        elif t in ("Homely", "Hideous"):
            base = TRAIT_LOOK[t]
            if cid:
                base += " — " + ", ".join(_ugly_features(cid, t))
            out.append(base)
    return out


# The body sheet as plain visual ADJECTIVES for the opening noun phrase.
# "stout-built, 153 cm and 56 kg" buried mid-prompt painted a SLIM woman: the
# numbers are noise to a diffusion model, and at CFG 1 (the chosen setting —
# the seed drives the face) only the FRONT of the prompt is reliably obeyed.
# "a 41-year-old short, stout, heavy-set woman" is what actually lands.
_SHAPE_WORD = {"slight": "slight", "lean": "lean", "stocky": "stocky",
               "broad": "broad-framed", "stout": "stout"}
_FAT_WORD = {"gaunt": "gaunt", "soft": "soft-bodied",
             "stout-fat": "heavy-set, fleshy"}
# The bust, as an opening adjective in caption vocabulary ("bust" alone reads
# as sculpture to a diffusion model). "modest" is the unremarkable middle and
# says nothing. ADULTS ONLY by design: the loud front-of-prompt slot is never
# used to emphasize a minor's figure — teens keep the mild mid-prompt torso
# mention and nothing more.
_BUST_WORD = {"flat": "flat-chested", "small": "small-breasted",
              "full": "full-breasted", "ample": "buxom"}


def _build_words(p, fem):
    if not p:
        return []
    words = []
    h = p.get("height_cm") or 0
    if h:
        short, tall = (150, 175) if fem else (160, 185)
        if h < short:
            words.append("short")
        elif h > tall:
            words.append("tall")
    w = _SHAPE_WORD.get(p.get("body_shape"))
    if w:
        words.append(w)
    w = _FAT_WORD.get(p.get("body_fat"))
    if w:
        words.append(w)
    return words

# One photographer shot this whole set. Vary the soul, never the camera.
# Was "soft, even overcast daylight" — which is FLAT: no modelling, no form. The
# reference look is soft DIRECTIONAL window light, one side lit and falling warm
# into shadow (Rembrandt-soft, not a hard raking light that would carve years
# into the skin — the age fix still holds).
LIGHTING = ("lit by soft directional daylight from a tall leaded window to one "
            "side, the light modelling the face in gentle gradations of light "
            "and shadow, a warm low-key falloff into the room behind, chiaroscuro")
LENS = ("85mm portrait lens, f/2.8, eye level, shallow depth of field, sharp "
        "focus on the eyes")

# A LICENSED bend of the one-photographer law above: the camera and the room
# never change, but the LIGHT is allowed to take the soul's side — a clause
# APPENDED to LIGHTING, keyed by the same mien winner that owns the face, so
# atmosphere and expression always tell one story. Kept to temperature and
# shadow depth only (no new sources, no new rooms) so the gallery still hangs
# together. VISIBLE traits only — a secret must never reach the canvas, and
# an atmosphere that correlated with hidden wickedness would be a lie
# detector hanging on the wall.
_LIGHT_MOOD = {
    "Compassionate": ", the light warm-toned and golden on the skin",
    "Generous": ", the light warm-toned and golden on the skin",
    "Gregarious": ", the light warm-toned and golden on the skin",
    "Trusting": ", the light warm-toned and golden on the skin",
    "Forgiving": ", the light warm-toned and golden on the skin",
    "Content": ", the light warm-toned and golden on the skin",
    "Callous": ", the light cool and grey, the shadow side deepened",
    "Vengeful": ", the light cool and grey, the shadow side deepened",
    "Deceitful": ", the light cool and grey, the shadow side deepened",
    "Greedy": ", the light cool and grey, the shadow side deepened",
    "Arbitrary": ", the light cool and grey, the shadow side deepened",
    "Wrathful": ", the shadow side deepened, a harder edge to the key light",
    "Lunatic": ", the falloff steep, the eyes catching the light bright "
               "out of deeper shadow",
    "Possessed": ", the falloff steep, the eyes catching the light bright "
                 "out of deeper shadow",
    "Zealous": ", a shaft of light catching the upturned face, the room "
               "dimmer behind",
    "Paranoid": ", the figure a little back from the window, more of the "
                "face in soft shadow",
    "Craven": ", the figure a little back from the window, more of the "
              "face in soft shadow",
    "Shy": ", the figure a little back from the window, more of the "
           "face in soft shadow",
}
# (There WAS a `_BEAUTY_LIGHT` clause and a `_storied_face` fold here — the
# flattering glow and "a fine/well-cut <shape> face" for the fair tiers. Both
# went 2026-09-08, measured on the live painter: every extra vote for the
# beauty tier is a vote for the model's ONE handsome youth, and three of them
# (the opening word, the face adjective, the glow) had every Beautiful soul
# painted as the same person. The tier is now said exactly once, at the END of
# the opening phrase, behind the soul's own nose and jaw — see _face_clause.)


def _face_clause(head, face_marks_txt):
    """The soul's own face, as nouns, for the OPENING phrase: eyes, face shape,
    then the rolled nose/mouth/jaw. MEASURED 2026-09-08 (three reroll seeds,
    seven worlds' lords): on this painter the SEED owns the composition and
    the PROMPT owns the face, and only the opening phrase binds — so a face
    said only in head_desc was a face the painter felt free to average away.
    Said here as well, it lands. `head` is describe_physique's head segment
    ("collar-length wavy red hair, deep-set grey eyes, a freckled square
    face"); the hair is left to head_desc, where it already binds fine."""
    parts = [x.strip() for x in (head or "").split(",") if x.strip()]
    keep = [x for x in parts if re.search(r"\b(eyes|face)\b", x)]
    if face_marks_txt:
        keep += [x.strip() for x in face_marks_txt.split(",") if x.strip()]
    return ", ".join(keep)

# The framing clause, and it has to SHOUT. A portrait model's default shot is
# WIDER than you think: "portrait from the torso up" got a three-quarter BODY,
# and the crop inherited the error.
FRAMING = ("a half-length portrait: the figure seen from the crown of the head "
           "down to the waist, the head high in the upper third of the frame, "
           "both shoulders and the waist within the picture, the figure centred")
INFANT_FRAMING = ("a close portrait: the infant's face and swaddling bands "
                  "filling the frame, centred, close-up view")

# The pose is POSTURE ONLY now — the expression is owned by the trait mien
# (_mien_of), so gaze/attitude words were stripped from these to stop them
# fighting "a sly glint" or "a devout intensity". A SET, picked by the soul's own
# seed, so a stance is as fixed as the bones and varies across the cast. The one
# invariant is the FACE TOWARD THE VIEWER: the avatar crop needs YuNet to find
# it, and a full profile defeats the detector. FRAMING owns head PLACEMENT.
_POSE_SUFFIX = "the face turned clearly toward the viewer"

POSE_GENERAL = [
    "the body and shoulders turned three-quarters away, the head turned back",
    "facing nearly straight on, the chin a little lifted",
    "the head tilted a little, as if just looked up from something",
    "one shoulder dropped and forward, the head turned back over it",
    "half-turned toward the window's light",
    "seated in a carved chair, leaning a little to one side",
]

POSE_MARTIAL = [
    "squared to the viewer, one hand resting on the pommel of a sheathed sword",
    "half-turned, a hand hooked in the sword-belt",
    "arms folded across the chest",
]


def pick_pose(cid, martial=False):
    rng = random.Random(f"pose:{cid}")
    pool = POSE_MARTIAL if martial else POSE_GENERAL
    return f"{rng.choice(pool)}, {_POSE_SUFFIX}"


# --- garb the painter is AUTHORITATIVE over -------------------------------------
# For a noble, an officer and a fighting man, the DRESS is the identity — and the
# world's stored Character.clothing gets it wrong or dull for exactly these three:
# officers/martial did not exist as a station when the clothing was written (a
# steward came out in undyed grey), and the nobles are wool-plain where the look
# wanted is opulent. So the painter builds their dress itself, seeded per soul.
#
# NOBLES ARE DELIBERATELY OUT OF PERIOD. The user wants the grand look — silk,
# velvet, corsetry, the high-court finery of a later age — not 1066 wool. The
# world stays 1066 for everyone else; the nobility is dressed to impress.
# CLOTHING IS COMBINATORIAL, not four fixed strings. At CFG 1 (the chosen
# setting) the model leans on the seed for the FACE, so the dress is where the
# prompt earns its keep — and a cast where every noble wore one of four gowns
# looked cloned. Pick colour x fabric x cut x two accents, seeded per soul: a soul
# still has ONE fixed outfit forever, but the cast wears hundreds between them.
_RICH_COLOUR = ["deep crimson", "blood-red", "wine-red", "blue-black", "midnight blue",
                "royal purple", "deep violet", "emerald green", "forest green",
                "burgundy", "ink black", "dove grey", "cloth-of-gold", "russet and gold",
                "peacock blue", "oxblood", "sable brown", "old rose",
                "sea green", "teal", "amethyst", "garnet red", "saffron gold", "amber",
                "slate blue", "plum", "deep rose", "antique bronze", "charcoal",
                "ivory and gold", "claret", "sapphire blue", "moss and gold", "damson",
                "vermilion", "indigo", "wine and silver", "smoke grey"]
_RICH_FABRIC = ["silk", "velvet", "damask", "brocade", "figured satin", "shot taffeta",
                "cut velvet", "watered silk", "cloth-of-silver", "silk damask",
                "patterned velvet", "samite", "sarcenet", "figured brocade",
                "gold-shot silk", "sendal", "voided velvet", "diapered silk"]
_NOBLE_F_CUT = [
    "a fitted, tightly-laced boned bodice and a low square neckline",
    "a stiffened bodice sewn with small jewels and a high lace collar",
    "a tight-laced corseted bodice and a wide lace ruff",
    "a high-waisted gown and a jewelled stomacher",
    "a square neckline and long hanging oversleeves lined with cloth-of-gold",
    "a close bodice and full slashed sleeves puffed with contrasting silk",
    "a fur-collared overgown open over a rich kirtle",
    "a jewelled bodice and a trained overskirt caught up to show a rich underskirt",
    "a laced velvet bodice and full sleeves pinned at the elbow with jewelled points",
    "a heart-shaped headdress and a gown gathered high beneath the bust",
    "a deep neckline over an embroidered partlet and a girdle of goldsmith's work",
    "an ermine-lined surcoat open over a cloth-of-gold kirtle",
    "a close-fitted bodice, long hanging sleeves, and a wide jewelled collar",
    "a corseted gown laced with gold cord over a pleated chemise",
]
_NOBLE_F_ACCENT = [
    "a rope of pearls", "a jewelled girdle", "a fur-trimmed overgown",
    "a pearled and jewelled headdress", "teardrop pearl earrings", "a heavy gold chain",
    "rings on her fingers", "a gable hood edged with gold", "an enamelled pendant",
    "a fur stole", "gold-embroidered undersleeves", "a French hood set with pearls",
    "a girdle-book hung from the waist",
    "an ermine tippet", "a ring-brooch at the throat",
    "long jewelled cuffs", "a veil of fine silk gauze", "a chain of enamelled roses",
]

# Faith tokens — worn OPENLY, so they follow the PUBLIC faith and it alone. The
# crucifix used to sit in the generic accent pool above, faith-blind, and landed
# on a Slavic-pagan noblewoman whose SECRET was crypto-Christianity: the one
# soul it must never touch. Keyed on religion_catalog's canonical ids;
# secret_religion_id is NEVER consulted anywhere in this module, so a hidden
# faith cannot reach the canvas by construction.
FAITH_TOKEN = {
    "rel_catholic": "a jewelled crucifix on a chain",
    "rel_orthodox": "a jewelled crucifix on a chain",
    "rel_cathar": "a silver dove pendant",
    "rel_norse": "a silver hammer amulet on a chain",
    "rel_slavic": "a silver axe-amulet of the Thunderer",
    "rel_tengri": "a gilded sun-disc pendant",
    "rel_jewish": "a silver pendant worked with Hebrew letters",
    "rel_sunni": "a silver crescent pendant",
    "rel_matriarchal": "a crescent-moon pendant",
    # rel_atheism: no token — the faithless wear nothing of any god's.
}


def _faith_token(rec):
    """The soul's PUBLIC faith token, or None. Guarded on a truthy id because
    resolve_id defaults the unknown to Catholicism — an empty religion_id must
    not hand out crucifixes."""
    rid = rec.get("religion_id")
    return FAITH_TOKEN.get(religion_catalog.resolve_id(rid)) if rid else None
_NOBLE_M_GARMENT = ["a doublet", "a slashed doublet", "a jewel-buttoned doublet",
                    "a doublet under a sleeveless jerkin", "a close-bodied doublet",
                    "a velvet pourpoint", "a brocaded doublet under a fur-lined gown",
                    "a quilted doublet laced with gold points",
                    "a jerkin over a full-sleeved doublet", "a fur-collared houppelande"]
_NOBLE_M_DETAIL = ["a stiffened standing collar", "a fine linen ruff",
                   "a falling lace collar", "cloth-of-gold at the collar and cuffs",
                   "slashed sleeves puffed with silk", "gold-thread embroidery at the breast",
                   "jewelled buttons from throat to waist", "a fur-lined half-cape on one shoulder",
                   "an embroidered high collar", "puffed and paned upper sleeves",
                   "a pleated shirt-front showing at the breast", "braid of gold at every seam"]
_NOBLE_M_ACCENT = ["a heavy gold chain of office", "a fur-trimmed gown across the shoulders",
                   "a short fur-lined cloak", "a jewelled belt", "an ornate dagger at the hip",
                   "several rings", "a gold-hilted dagger", "a pendant jewel on a ribbon",
                   "a jewelled cap-badge", "a signet ring on the thumb",
                   "a livery collar of gold links", "a bejewelled sword at the hip",
                   "a feathered velvet cap", "an enamelled pendant of his house"]
_ROYAL_F_ACCENT = ["a gold crown set with gems"]
_ROYAL_M_ACCENT = ["a gold crown"]


def _noble_finery(fem, rng, faith_token=None, royal=False):
    colour, fabric = rng.choice(_RICH_COLOUR), rng.choice(_RICH_FABRIC)
    if fem:
        a, b = rng.sample(_NOBLE_F_ACCENT, 2)
        if royal:
            a = _ROYAL_F_ACCENT[0]   # no rng draw: the gown stays the gown
        # One accent slot may carry the soul's PUBLIC faith token (~1 in 3) —
        # same per-soul seed, so a devout look is as fixed as the gown.
        if faith_token and rng.random() < 0.34:
            b = faith_token
        cut = rng.choice(_NOBLE_F_CUT)
        # Every gown names its sleeves. The figure words pulled glamour-caption
        # SHOULDER STRAPS onto 1066 gowns whenever a cut left the shoulders
        # unspoken — and a negation ("no straps") would only summon them, so the
        # coverage is stated POSITIVELY instead.
        if "sleeve" not in cut and "partlet" not in cut:
            cut += ", and long fitted sleeves"
        cut += ", the shoulders covered by a linen chemise"
        return f"a gown of {colour} {fabric} with {cut}, {a}, and {b}"
    a, b = rng.sample(_NOBLE_M_ACCENT, 2)
    if royal:
        a = _ROYAL_M_ACCENT[0]
    if faith_token and rng.random() < 0.34:
        b = faith_token
    return (f"{rng.choice(_NOBLE_M_GARMENT)} of {colour} {fabric} with "
            f"{rng.choice(_NOBLE_M_DETAIL)}, {a}, and {b}")


_OFFICER_COLOUR = ["russet", "woad blue", "dark green", "deep grey", "tawny brown",
                   "murrey red", "slate blue", "moss green", "dark tan", "walnut brown",
                   "iron grey", "bottle green", "umber", "dusty blue", "oxblood", "sober black"]
_OFFICER_BADGE = ["a badge of office", "a chain of office", "an enamelled badge",
                  "a steward's chain", "a seal on a cord", "a silver badge at the breast",
                  "a ring of keys", "a white staff of office",
                  "a pewter badge of the household", "a wax seal-matrix on a cord"]
_OFFICER_CAP = ["a flat cloth cap", "a coif of white linen", "a soft brimmed hat",
                "a round wool cap"]


def _officer_livery(fem, rng):
    garment = "kirtle" if fem else "tunic"
    cap = rng.choice(["", "", f", {rng.choice(_OFFICER_CAP)}"])
    return (f"the livery of a great household: a well-cut {garment} of good "
            f"{rng.choice(_OFFICER_COLOUR)} wool over a clean linen shirt, a leather "
            f"belt bearing {rng.choice(_OFFICER_BADGE)}, a mantle at the shoulder{cap}")


# THE HARNESS IS COMBINATORIAL, for the same reason the noble finery is. Every
# fighting soul in the realm used to wear one fixed sentence — "a knee-length
# hauberk of riveted mail over a padded gambeson, a long sword belted at the
# hip, bareheaded" — with a single rotating accessory on the end. Against the
# same martial backdrop and the same three poses, that is a uniform, and a
# uniform is most of what "they all look the same" actually means: the eye reads
# the silhouette before it reads the face. Body x arm x head x accent instead.
#
# BAREHEADED IS LOAD-BEARING, not a style choice: every _MARTIAL_HEAD entry
# leads with it because the avatar crop needs YuNet to find a face, and a helm
# with a nasal or an aventail across it defeats the detector. Helms are HELD,
# carried, or pushed back — never worn.
_MARTIAL_M_BODY = [
    "a knee-length hauberk of riveted mail over a padded gambeson",
    "a thigh-length byrnie of riveted mail over a quilted gambeson",
    "a mail hauberk with the sleeves cut to the elbow over a padded jack",
    "a lamellar corselet of iron plates laced over a mail shirt",
    "a scale-sewn leather cuirass over a short mail shirt",
    "a heavy quilted gambeson faced with boiled leather, mail at the throat and forearms",
    "a mail hauberk split for the saddle over a long padded coat",
    "a brigandine of plates riveted between canvas over a mail shirt",
]
# The women's harness is CUT DIFFERENTLY, not merely worn by a woman. With one
# shared list the female marshals came out as the same armoured column as the
# men and the silhouette carried none of them apart.
_MARTIAL_F_BODY = [
    "a mail hauberk taken in close at the waist over a padded gambeson, the skirt falling to the knee",
    "a thigh-length byrnie of riveted mail cinched twice at the waist over a quilted gambeson",
    "a fitted lamellar corselet of iron plates laced at the side over a long mail shirt",
    "a mail shirt to the hip over a padded gambeson skirted to the calf",
    "a scale-sewn leather cuirass shaped to the figure over a short mail shirt",
    "a quilted gambeson faced with boiled leather and fitted to the waist, mail at the throat and forearms",
    "a brigandine of plates riveted between canvas, close-laced at the side, over a mail shirt",
]
# EVERY ENTRY NAMES A SWORD, and that is load-bearing rather than dull:
# POSE_MARTIAL can roll "one hand resting on the pommel of a sheathed sword",
# and it is picked from a different seed, so an arm line that gave the soul only
# an axe or a spear posed them on a weapon they were not carrying. A marshal
# wears a sword; the axe, hammer and spear are what they carry BESIDES it.
_MARTIAL_ARM = [
    "a long sword belted at the hip",
    "a long sword and a seax on a broad belt",
    "a long sword at the hip and a bearded axe thrust through the belt",
    "a sword at the hip and a war-hammer hung beside it",
    "a sword slung on a baldric across the chest",
    "a sword at the hip, a short spear held upright at the side",
    "a long sword and a hand-axe at the belt",
]
_MARTIAL_HEAD = [
    "bareheaded",
    "bareheaded, a mail coif pushed back onto the shoulders",
    "bareheaded, a conical nasal helm held in the crook of one arm",
    "bareheaded, a spangenhelm carried under one arm",
    "bareheaded, the hair bound back for the helm",
]
# The accent may not name a BELT or a GAMBESON: the arm line already belts them
# (twice over, once) and two of the body lines are gambesons, so those two
# entries dressed souls in a second belt and a second padded coat.
_MARTIAL_EXTRA = ["a plain wool cloak pinned at the shoulder",
                  "a round shield slung at the back",
                  "a bronze arm-ring above the elbow",
                  "a hunting horn slung on a cord",
                  "a fur-lined cloak thrown back off the shoulders",
                  "a painted kite shield leaning at the side",
                  "a campaign-stained cloak of undyed wool",
                  "an enamelled cloak-brooch at the shoulder",
                  "vambraces of boiled leather on the forearms"]
_MARTIAL_SURCOAT = ["crimson", "blue", "green", "black-and-gold", "murrey",
                    "gold-and-white", "scarlet", "azure and silver",
                    "red-and-white", "gold-and-black", "sable and argent",
                    "green-and-gold", "purple and gold", "vermilion"]


def _martial_harness(fem, is_noble, rng):
    body = rng.choice(_MARTIAL_F_BODY if fem else _MARTIAL_M_BODY)
    base = f"{body}, {rng.choice(_MARTIAL_ARM)}, {rng.choice(_MARTIAL_HEAD)}"
    if is_noble:
        return (f"{base}, a {rng.choice(_MARTIAL_SURCOAT)} surcoat of silk over the "
                f"mail, gilded fittings on the sword-belt")
    return f"{base}, {rng.choice(_MARTIAL_EXTRA)}"


# CLOTHES ARE VALUES (clothes-values epic, 2026-09-28). The curated prose
# generators above are retired as a source: a soul's dress is its rolled
# values (db/outfit_values.py), Character.clothing is the sentence DERIVED
# from them by outfit_store.wear() (the one writer), and the painter reads
# that same Character.clothing — so text and canvas still cannot disagree.
# CURATED_STATIONS stays only as a name old readers import.
CURATED_STATIONS = ("noble", "officer", "martial")


def _values_sentence(rec):
    """The attire sentence from the soul's VALUES: its stored worn set when
    the record carries one (`outfit`, JSON or dict), else the same
    deterministic roll wear() would have stored for this record."""
    from db import outfit_values as _ov
    worn = None
    raw = rec.get("outfit")
    if raw:
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(parsed, dict) and isinstance(parsed.get("worn"), dict):
                worn = parsed["worn"]
        except (TypeError, ValueError):
            worn = None
    if worn is None:
        age = rec.get("age")
        if age is None and rec.get("dob") and rec.get("current_date"):
            age = age_of(rec.get("dob"), rec.get("current_date"))
        soul = {"id": rec.get("id"), "gender": rec.get("gender"), "age": age,
                "roles": list(rec.get("roles") or []),
                "is_noble": bool(rec.get("is_noble") or rec.get("titles")),
                "title_tiers": list(rec.get("title_tiers") or []),
                "royal": bool(rec.get("royal_by_kin")),
                "religion_id": rec.get("religion_id"),
                "visible_traits": list(rec.get("visible_traits") or [])}
        worn = _ov.roll_worn(soul)
    return _ov.describe_outfit(worn)


def curated_garb(rec):
    """The attire fragment the painter wears when a soul's Character.clothing
    is empty — read from the soul's values (never a station preset)."""
    s = _values_sentence(rec).rstrip(". ")
    return (s[0].lower() + s[1:]) if s else None


def outfit_sentence(rec):
    """The attire as a readable dossier sentence, from the soul's values —
    the same sentence wear() stores in Character.clothing."""
    return _values_sentence(rec)


def ensure_outfits(conn):
    """RETIRED AS A WRITER of Character.clothing (clothes-values epic). It
    used to stamp the curated prose over the LLM's for noble/officer/martial
    souls; now every soul's clothing is derived from its values by the one
    writer, outfit_store.wear(). Kept as the name the forge, the revision-1
    doctor, level_up and the lifecycle's batch re-dress call: it dresses
    every living soul who has no values yet (through wear()), and nothing
    else. Idempotent. Returns how many souls it dressed."""
    from db import outfit_store as _os
    return _os.dress_all_undressed(conn)


# The skin clause is banded BY AGE, saying outright what the years have and
# have not done — born in the ERNIE days (a blanket "visible skin texture and
# pores" read as WRINKLES, and "weathered" complexion read as decades), and kept
# for Z-Image with the middle band softened: a 45-year-old is weathered by sun
# and labour, not by decades, but she is also not airbrushed.
_AGE_SKIN = [
    (12, "the smooth, unlined skin of a child"),
    (24, "young unlined skin, clear and firm"),
    (39, "clear skin, firm, with only the faintest lines at the eyes"),
    # De-ERNIE'd: the old "NOT an old face: no deep wrinkles, no hollow cheeks,
    # no sagging jaw" hammer was armor against ERNIE's ageing prior — on Z-Image
    # (near-honest about age) it actively DE-aged the middle years.
    (54, "lines at the eyes and mouth, the face of middle age, the skin still "
         "firm"),
    (69, "a lined face, the skin beginning to loosen at the jaw"),
    (200, "deeply lined, the skin thin and slack, plainly old"),
]

# The hair colour is CANON (physique.py rolls grey in only after 40, and by
# weight). The painter was greying a 45-year-old whose sheet says chestnut —
# ageing her a decade on its own initiative. Forbid it outright.
_GREYING = ("grey", "white", "balding")


def age_skin(age, hair_colour=None):
    """The skin of the age, plus a POSITIVE re-assertion of the hair colour.

    This clause used to read "The hair is auburn — NO GREY in it", which is
    precisely the mistake to_text documents itself for having made with the old
    ban-list: at CFG 1 the model cannot parse a negation, so "NO GREY" simply
    planted the word GREY at the very end of the prompt, on every soul under 60.
    The intent — stop the painter ageing a chestnut 45-year-old a decade on its
    own initiative — is better served by saying the colour again and saying it
    whole.
    """
    phrase = next(p for ceiling, p in _AGE_SKIN if age <= ceiling)
    if age < 60 and hair_colour and str(hair_colour).lower() not in _GREYING:
        phrase += (f". The hair is {hair_colour} from root to tip, "
                   f"its full natural colour")
    return phrase


def paintable_garb(garb):
    """THE PAINTER'S WORD FOR A CLOSE FIT (the user, 2026-09-29: "it wasn't
    coming across as close fitted in the painter"). "close-fitted" is the
    attire sentence's word and stays there — the dossier keeps it; the painter
    read it as tailoring and painted a loose gown. Said here the way
    paintable_head says hair: in caption-native, period words, and only here."""
    return re.sub(r"\bclose-fitted\b", "tight-laced, clinging", garb or "")


def paintable_head(head, age):
    """Translates the sheet's head clause to caption-native vocabulary for the
    image model. At CFG 1.0 (no negative guidance), the painter loses sheet-level
    words to strong training priors:
      - 'waist-length X hair' on men paints as collar-length unless grounded as
        'very long X hair falling to the waist'.
      - 'chestnut' reads near-black without the warm modifier; 'warm chestnut-brown'
        anchors the intended hue.
      - 'greying {c}' on middle-aged souls is said as '{c} hair streaked with grey'
        so the base colour shows through rather than painting a full-grey elder.
      - 'weathered' means decades of age to a painter; below 55 it is translated
        to 'sun-browned, wind-roughened' (what outdoor work actually looks like).
    """
    if not head:
        return ""
    # Waist-length hair: caption-grounded phrasing so length beats the male-short prior.
    head = re.sub(r"\bwaist-length (?:(.+?) )?hair\b",
                  lambda m: f"very long {m.group(1)} hair falling to the waist"
                  if m.group(1) else "very long hair falling to the waist", head)
    # Shorn hair: the painter's prior paints women's hair long (or hides it under
    # a cap) when told only "shorn" — twice for the same user (2026-10-19 and
    # 10-20). Said in caption words: a shaved head, the scalp showing, and
    # bareheaded so the attire's cap does not cover it.
    head = re.sub(r"\bshorn (?:(.+?) )?hair\b",
                  lambda m: (f"a close-shaved head, the scalp showing through short "
                             f"{m.group(1)} stubble, bareheaded" if m.group(1)
                             else "a close-shaved head, the scalp showing, bareheaded"),
                  head)
    # Greying hair: base colour showing through with streaks of grey.
    head = re.sub(r"\bgreying ([\w-]+) hair\b", r"\1 hair streaked with grey", head)
    # Chestnut: anchor warm brown tones so CFG 1 doesn't render it near-black.
    head = re.sub(r"\bchestnut(?!\-brown)\b", "warm chestnut-brown", head)
    # Complexion: outdoor work below 55 shouldn't age the face by 15 years.
    if age < 55:
        head = head.replace("weathered", "sun-browned, wind-roughened")
    # Blind: the sheet's "milky-white clouded eyes" paints clear eyes (BLIND_EYES).
    head = head.replace(f"{BLIND_EYE_COLOUR} eyes", BLIND_EYES)
    return head


# AGE IS CALIBRATED PER MODEL, and this table is Z-IMAGE's. ERNIE aged everyone
# up by +10-15 years and needed a heavy input correction; Z-Image is NEARLY
# honest — the ERNIE numbers, left in place, made the late-forties paint as
# late-thirties (told "34", it rendered ~37: the model drifts about +3 on
# adults). So: true age for the young, a gentle -3 through the middle years,
# -2 for elders. Gamma correction, not a lie: the world's age is untouched —
# the dossier, the ledger and every prompt but this one still say 47.
#
# KNOBS for the next bake report: if teens still paint young, a NEGATIVE bias
# (add years) for the 13-19 band is the lever; if the middle years drift old,
# raise the 3.
_AGE_BIAS = [(29, 0), (59, 3), (200, 2)]


def painted_age(age):
    """The age to TELL the painter, so the face comes out the age it truly is."""
    for ceiling, bias in _AGE_BIAS:
        if age <= ceiling:
            return max(4, age - bias)
    return age


def _sexnoun(age, sex):
    """The bare life-stage noun the opening's SUBJECT phrase ends on. The number
    rides in front of it ("a 15-year-old young woman"). Even with the number
    stated, "girl" pulled Z-Image toward a CHILD's face — a 15-year-old painted
    as eleven — so teens are "young woman"/"young man" and only true children
    keep "girl"/"boy". (Next knob if teens still paint young: a negative 13-19
    bias in _AGE_BIAS, telling the painter 17 for a 15.)"""
    fem = str(sex or "").lower().startswith("f")
    if age <= 12:
        return "girl" if fem else "boy"
    if age <= 29:
        return "young woman" if fem else "young man"
    return "woman" if fem else "man"


def first_sentence(text, cap=180):
    t = (text or "").strip()
    if not t:
        return ""
    for stop in (". ", "; "):
        if stop in t[:cap]:
            t = t.split(stop, 1)[0]
            break
    return t[:cap].rstrip(" .,;")


def _garb_text(clothing, cap=260):
    """The authored attire trimmed for the painter's 'wearing {garb}' clause —
    the WHOLE description (a mantle and brooch often ride in a second sentence,
    which first_sentence would drop), minus any leading 'He wears'/'Wearing' that
    would double the prompt's own 'wearing'."""
    t = (clothing or "").strip()
    if not t:
        return ""
    low = t.lower()
    for lead in ("he wears ", "she wears ", "they wear ", "wearing "):
        if low.startswith(lead):
            t = t[len(lead):]
            break
    t = t[:cap].rstrip(" .,;")
    return (t[0].lower() + t[1:]) if t else ""


class PromptSpec:
    """One soul, decomposed."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def to_text(self):
        if getattr(self, "is_infant", False):
            pose_part = f"{self.pose.capitalize()}. " if getattr(self, "pose", None) else ""
            head_part = f"{self.head_desc.capitalize()}. " if getattr(self, "head_desc", None) else ""
            skin_part = f"{self.skin.capitalize()}. " if getattr(self, "skin", None) else ""
            framing = getattr(self, "framing", INFANT_FRAMING).capitalize()
            return (
                f"{self.medium} of {self.subject}, {self.setting}. "
                f"{pose_part}"
                f"{head_part}"
                f"{skin_part}"
                f"{self.backdrop}. {LIGHTING}. "
                f"{LENS}. {framing}. "
                f"A real face, the skin natural and unretouched."
            )
        return (
            # THE SUBJECT LEADS — the prompt's one number and the body in plain
            # words, up front where CFG 1 actually obeys ("a 41-year-old short,
            # stout woman"). The old layout said the age twice ("of a woman ...
            # is about 61, not older") and buried "stout-built, 153 cm and 56 kg"
            # mid-prompt, where the numbers were noise and the build was ignored.
            # No framing word here either: FRAMING owns the framing, stated once.
            f"{self.medium} of {self.subject}, {self.station_phrase}, {self.setting}. "
            f"{self.head_desc}. "                       # hair, eyes, face, looks, marks
            f"{self.torso_desc}. "                      # torso detail and the CLOTHES
            f"{self.pose}; {self.mien}. "               # posture, then the nature you can READ
            f"{self.skin}. "
            f"{self.backdrop}. {LIGHTING}{getattr(self, 'light_mood', '')}. "
            f"{LENS}. {FRAMING.capitalize()}. "
            # A real face, not airbrushed — but NOT 'ordinary/plain', which fights a
            # Beautiful trait and reads as haggard.
            #
            # NO BAN-LIST HERE. IMAGE_BAN ("no wristwatch, no buttons...") used to
            # ride the positive, on the theory that a zeroed negative left nowhere
            # else. At CFG 1 that BACKFIRES: the model cannot parse the "no", so
            # "no wristwatch" just plants the word WRISTWATCH — the user was seeing
            # watches. A negation you can't enforce is worse than silence. Period is
            # carried by the setting and the dress; anachronisms are rare without it.
            f"A real, lived-in face, the skin natural and unretouched."
        )

    def to_text_fitted(self, limit=1200):
        """to_text() fitted to a painter with a prompt cap (NanoGPT's z-image-turbo:
        1200 characters). The ComfyUI path never calls this - its prompt is unchanged.
        The cap is met by shedding the MIDDLE detail clauses, last clause first, in
        a fixed order (skin, light mood, backdrop, torso/clothes, mien, head); the
        subject opening and the tail - lens, framing, the real-face line - are never
        touched, because the framing is what keeps the shot a half-length portrait."""
        text = self.to_text()
        if len(text) <= limit:
            return text
        import copy
        s = copy.copy(self)
        # (field, clauses it may never fall below)
        for field, keep in (("skin", 0), ("light_mood", 0), ("backdrop", 0),
                            ("torso_desc", 2), ("mien", 1), ("head_desc", 3)):
            parts = (getattr(s, field, "") or "").split(", ")
            while len(parts) > keep and len(s.to_text()) > limit:
                parts.pop()
                setattr(s, field, ", ".join(parts).rstrip(" ,;"))
            if len(s.to_text()) <= limit:
                return s.to_text()
        text = s.to_text()
        i = text.find(LENS)
        tail = text[i:] if i > 0 else ""
        return text[:max(0, limit - len(tail) - 2)].rstrip(" ,;.") + ". " + tail

    def negative(self):
        """The negative prompt. LIVE since 2026-09-08: portrait_engine._render
        paints at CFG 2.5, where guidance is on and this binds. It is written
        out rather than derived from gen_style.IMAGE_BAN because that list
        says "no buttons" — right for the text lanes, wrong here, where a
        noble's jewel-buttoned doublet is period and a negated "buttons" would
        strip it. The tail is the usual anti-render, anti-wide-shot set."""
        return ("eyeglasses, zips, wristwatch, printed text, watermark, modern "
                "haircut, cosmetics, whitened teeth, studio backdrop, tattoos, "
                "plastic, costume, re-enactor, blurry, deformed, cartoon, "
                "illustration, 3d render, cgi, airbrushed, smooth plastic skin, "
                "beauty filter, full body, three-quarter body shot, wide shot, "
                "distant subject, small head")

    def digest(self):
        return hashlib.sha1(self.to_text().encode("utf-8")).hexdigest()[:8]


def portrait_seed(cid, variant=0):
    """Same idiom as roll_physique's random.Random(f'physique:{cid}') —
    one soul, one face, forever."""
    key = f"portrait:{cid}" if not variant else f"portrait:{cid}:{variant}"
    return random.Random(key).randrange(2 ** 31)


def _parents_of(conn, cid):
    try:
        from db import paternity
        return sorted(paternity.bio_parents_of(conn, cid))
    except Exception:
        pass
    parents = []
    try:
        res = conn.execute(
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $i}) "
            "RETURN p.id ORDER BY p.id", {"i": cid})
        while res.has_next():
            parents.append(res.get_next()[0])
    except Exception:
        pass
    return parents


def _twin_anchor(conn, cid):
    """The identical twin's anchor id (physique.twin_anchor_db), else None."""
    try:
        from db.physique import twin_anchor_db
        return twin_anchor_db(conn, cid)
    except Exception:
        return None


# A child who favours neither parent — a fresh face in the line. Low, so the
# dynasty face is the RULE and a sport the exception.
_FACE_MUTATION_P = 0.10


def dynasty_seed(conn, cid, _depth=0, _seen=None):
    """THE DYNASTY FACE. A child inherits a PARENT'S face-seed, recursively, so a
    family's look propagates DOWN the generations: a son with his father's face,
    the same brow surfacing three generations on. At CFG 1 the seed drives the
    face GEOMETRY, so the inherited seed carries the bone structure; colouring is
    still rolled per soul, the individual variation on the family frame.

    How it descends:
      - A soul with no parents in the graph is a FOUNDER — a fresh dynastic face
        (their own portrait_seed), the root a whole line inherits.
      - Otherwise the child takes ONE parent's dynasty_seed. WHICH parent is
        decided once per PARENT-PAIR (seeded on the couple), so all full siblings
        favour the SAME parent — they resemble EACH OTHER as well as that parent —
        and the choice recurses, so the seed came from a grandparent, a founder.
      - A per-child MUTATION (~10%) is a 'sport': favours neither, a fresh face,
        the root of a new line.

    Deterministic and stable per soul (seeded on fixed graph facts). Guarded
    against depth and cycles in the parentage (data bugs) by _depth/_seen.
    """
    _seen = _seen if _seen is not None else set()
    if _depth > 24 or cid in _seen:
        return portrait_seed(cid)
    _seen.add(cid)
    # AN IDENTICAL TWIN (wg-tweaks T4) has its anchor's face, whatever the
    # anchor's is — a founder's own seed or the dynasty's — and never rolls a
    # sport of its own (the flag is `twin_anchor` in its physique sheet).
    anchor = _twin_anchor(conn, cid)
    if anchor and anchor not in _seen:
        return dynasty_seed(conn, anchor, _depth + 1, _seen)
    parents = _parents_of(conn, cid)
    if not parents:
        return portrait_seed(cid)                         # founder — a new face
    if random.Random(f"face-sport:{cid}").random() < _FACE_MUTATION_P:
        return portrait_seed(cid)                         # a sport — a new face
    # The parent this couple's children take after (same for all their kids).
    idx = random.Random("face-parent:" + "|".join(parents)).randrange(len(parents))
    return dynasty_seed(conn, parents[idx], _depth + 1, _seen)


def compose(rec, age, titles, backdrop="world", use_prose=False):
    """The body sheet + what the world knows -> one prompt."""
    p = get_physique(rec.get("physique"))
    # AGELESS (vampires epic, R4): a vampire's body stopped the day it turned.
    # From here on `age` is the age the body SHOWS — the greying, the
    # weathering, the painted age and the "N-year-old" subject all read it —
    # while `true_age` rides out on the spec (the manifest and anything
    # reporting on this soul). A mortal sheet has no turned_age: one number.
    true_age = age
    age = _shown_age(p, age)
    # THE TRAIT OUTRANKS THE SHEET. Reconcile before describe_physique reads it,
    # so the head clause, the marks and age_skin's hair line all say one thing.
    _marks_now = list(rec.get("physical_traits") or []) + list(rec.get("visible_traits") or [])
    if p:
        for _t in _marks_now:
            for _k, _v in MARK_OVERRIDES.get(_t, {}).items():
                p[_k] = _v
            for _k, _v in MARK_FEATURE_OVERRIDES.get(_t, {}).items():
                p[_k] = _v
        if rec.get("vampire"):
            p["eye_colour"] = VAMPIRE_EYES
    # The segments BY NAME (appearance epic, review decision 2): build; torso;
    # head; face marks. The face marks are the rolled nose/mouth/jaw, kept apart
    # so they can be placed deliberately in head_desc — and describe_physique
    # withholds them entirely from a Homely or Hideous soul, whose dealt flaws
    # own the face instead. The LOWER BODY (hips, seat, legs) is the prose's
    # and never the painter's: the portrait frames crown to waist, and a
    # segment sliced by position would have landed in the head clause.
    _parts = describe_physique_parts(p, rec.get("gender"), age, cid=rec.get("id"),
                                     physical_traits=rec.get("physical_traits"))
    build, torso, head, face_marks_txt = (_parts["build"], _parts["torso"],
                                          _parts["head"], _parts["face_marks"])
    # Guarded on `p`: a soul with no sheet at all gets no marks clause from
    # describe_physique, so it must not get a face word in the opening either —
    # "square-jawed" out front with nothing behind it is a face half-said.
    fm = physique_face_marks(p, rec.get("id"), rec.get("gender"), age) if p else {}

    if is_infant(age):
        if age <= 0:
            subject = "a newborn babe a few months old"
        else:
            subject = "an infant of one year"

        is_noble = bool(rec.get("is_noble") or titles)
        station = outfit_store.station_of(is_noble, rec.get("roles"))
        from db.masked_presence import station_role
        role = station_role(rec.get("roles"), fallback=None)
        fem = str(rec.get("gender") or "").lower().startswith("f")
        setting = "in a great house of old England" if station == "noble" else "England, 1066"

        features = []
        if p:
            hair_col = p.get("hair_colour")
            eye_col = p.get("eye_colour")
            if hair_col == "chestnut":
                hair_col = "warm chestnut-brown"
            if hair_col and hair_col != "balding":
                features.append(f"fine {hair_col} hair")
            if eye_col:
                features.append(f"{eye_col} eyes")
        head_desc = ", ".join(features)

        return PromptSpec(
            cid=rec["id"], name=rec["name"], age=true_age, paint_age=age, station=station,
            fem=fem, subject=subject,
            is_infant=True,
            skin="the soft, smooth skin of an infant",
            torso_desc="",
            head_desc=head_desc,
            mien="",
            light_mood="",
            pose="wrapped in undyed linen swaddling bands, held up toward the light in a nurse's arms so that only the small face and one hand show",
            station_phrase="",
            setting=setting,
            framing=INFANT_FRAMING,
            backdrop=(STATION_BACKDROP[station] if backdrop == "world" else PLAIN_BACKDROP),
            palette=STATION_PALETTE[station],
            medium="colour photograph",
            role=role, backdrop_kind=backdrop,
        )

    # The torso clause, in caption vocabulary: to an image model "bust" is
    # MUSEUM vocabulary — a marble head on a plinth — which is a big part of why
    # "an ample bust" painted nothing. The dossier and the LLM keep
    # describe_physique's wording ("bust" reads correctly in prose); only the
    # painter's copy is reworded.
    #
    # PLACEMENT (tuned by bake): for adult women the figure word LEADS the torso
    # clause — one notch back from the opening, where it lived briefly and
    # dragged in glamour-caption wardrobe (SHOULDER STRAPS on 1066 gowns; the
    # figure word landed before the period dress could claim the shoulders).
    # Teens and the modest keep the mild mid-clause mention.
    _fem_early = str(rec.get("gender") or "").lower().startswith("f")
    _loud_bust = (_BUST_WORD.get((p or {}).get("bust") or "", "")
                  if _fem_early and age >= 18 else "")
    if _loud_bust:
        # One mention only: strip the sheet's phrase, lead the clause instead.
        torso = ", ".join(seg for seg in torso.split(", ") if "bust" not in seg)
        torso = f"{_loud_bust}, {torso}" if torso else _loud_bust
    else:
        for _from, _to in (("flat bust", "a flat chest"),
                           ("small bust", "small breasts"),
                           ("modest bust", "a modest chest"),
                           ("full bust", "full breasts"),
                           ("ample bust", "an ample, heavy bosom")):
            torso = torso.replace(_from, _to)

    fem = str(rec.get("gender") or "").lower().startswith("f")
    is_noble = bool(rec.get("is_noble") or titles)

    # ONE station resolver, shared with the enrichment prompt that WRITES the
    # clothing (gen_style.DRESS_BY_STATION) — the painter and the writer cannot
    # disagree about whether this soul is a lord.
    station = outfit_store.station_of(is_noble, rec.get("roles"))

    # GARB — read Character.clothing for EVERYONE. For noble/officer/martial,
    # ensure_outfits() has stamped it from the curated generator, so this is the
    # exact same string the dossier's ATTIRE line shows: the LLM no longer dresses
    # a lord, the one curated source does, and text and canvas cannot disagree.
    # For the rest it is the authored prose (a child's berry-stained smock, a
    # widow's blacks). Fall back to a fresh curated garb (a new-station soul, or a
    # world forged before ensure_outfits) so a noble is never left in a preset.
    #
    # NO TRAIT ACCENT (trait-dress, 2026-09-28): the painter used to append a
    # prose clause from the loudest visible trait ("the neckline cut low") that
    # no other reader saw. Traits now weight the VALUES themselves
    # (outfit_catalogue.TRAIT_DRESS), so the derived sentence already carries
    # them and the canvas paints exactly what the text says.
    authored = _garb_text(rec.get("clothing"), 260)
    if authored:
        garb = authored
    else:
        # No derived clothing yet (a soul the doctors have not reached): the
        # garb from its VALUES, the same roll wear() will store.
        garb = _garb_text(curated_garb(rec) or "", 260)

    # EVERY outfit names its sleeves, not just the noblewoman's cut (the guard
    # inside _noble_finery): whenever the garb leaves the shoulders unspoken,
    # z-image pulls glamour-caption SHOULDER STRAPS onto 1066 dress — men and
    # women alike, the Beautiful worst of all. A negation ("no straps") would
    # only summon them, so the coverage is stated POSITIVELY, on every station
    # and every authored garb.
    # A LOW NECK IS NOT COVERED BACK UP. The chemise clause rode every garb,
    # the Lustful woman's "low-necked" one included, and on Ragna of
    # Briarcliff it painted a high round neck (2026-09-29). The sleeves are
    # still said — the straps it guards against come from unspoken shoulders —
    # and the neck is said as what it is.
    garb = paintable_garb(garb)
    if garb and "sleeve" not in garb.lower() and "partlet" not in garb.lower():
        if "low-necked" in garb.lower():
            garb += (", long sleeves, the low neckline baring the "
                     "collarbones and the top of the bosom")
        else:
            garb += ", long sleeves, the shoulders covered by a linen chemise"

    phys_traits = list(rec.get("physical_traits") or [])
    vis_traits = list(rec.get("visible_traits") or [])

    # Marks whose colouring was folded into the head clause above are NOT said
    # twice — repeating "white hair" after describe_physique has already said it
    # is how the contradictory double-clause got there in the first place.
    marks = [VISIBLE_MARK[t] for t in (phys_traits + vis_traits)
             if t in VISIBLE_MARK and t not in MARK_OVERRIDES]
    # Physical looks (Beautiful/Comely/Homely/Hideous) ride with the face — with
    # the graces that would deny this soul's own marks held back.
    _grace_bans = set()
    for _t in (phys_traits + vis_traits):
        _grace_bans.update(_GRACE_CONFLICT.get(_t, ()))
    if (p or {}).get("hair_colour") == "balding":
        _grace_bans.update(_BALDING_CONFLICT)
    looks = _looks_of(phys_traits, fem, cid=rec.get("id"), avoid=_grace_bans)

    # The head clause: hair, eyes, face shape, THE ROLLED FACE (nose, mouth,
    # jaw), physical looks, then visible marks. The rolled face comes before the
    # trait looks because it is the base every soul has and the looks are the
    # commentary on it — and because the dealt flaws/graces read as a list once
    # a face is already standing there.
    head_desc = ", ".join(
        [x for x in ([paintable_head(head, painted_age(age)), face_marks_txt]
                     + looks + marks) if x])
    if use_prose and rec.get("physical_description"):
        # THE PROSE OVERWRITE TRAP: authored prose describes build and colouring
        # ("A weathered huntsman with grey-streaked hair...") but lacks the
        # trait-mandated concrete flaws. For untraited or Beautiful souls the prose
        # is enough; for Homely/Hideous, the prose must NOT replace the flaw
        # content — compose instead by appending the trait's flaw clauses so they
        # survive in head_desc.
        prose_head = first_sentence(rec["physical_description"], 240)
        ugly_looks = _looks_of([t for t in phys_traits if t in ("Homely", "Hideous")],
                               fem, cid=rec.get("id"))
        if ugly_looks:
            head_desc = f"{prose_head}, {', '.join(ugly_looks)}" if prose_head else ", ".join(ugly_looks)
        else:
            head_desc = prose_head

    # THE NATURE, WORN ON THE FACE — the dominant visible trait as expression.
    mien = _mien_of(vis_traits)

    # NOT roles[0] — that is the container role ("Resident"), and a household
    # knight was being painted as "the resident".
    from db.masked_presence import station_role
    role = station_role(rec.get("roles"), fallback=None)
    station_phrase = (f"the {titles[0]}" if titles
                      else str(role).lower() if role else f"a {station}")

    # A noble is dressed to a later, grander age; anchoring them to "England 1066"
    # fights the silk. Everyone else stays firmly in period.
    setting = "in a great house of old England" if station == "noble" else "England, 1066"

    # The age the PAINTER is told (bias-corrected per MODEL — see _AGE_BIAS).
    # `age` stays the true one, for the manifest and anything reporting on this soul.
    pa = painted_age(age)

    # THE SUBJECT — the opening noun phrase, the only slot the painter reliably
    # obeys. It carries the prompt's ONE number and the body in plain words,
    # ordered by WHICH WAY EACH WORD PUSHES against the model's own prior,
    # because only the front of this phrase is binding:
    #
    #   1. the ugly looks, which fight the beauty prior and lose from anywhere else
    #   2. a loud mien, same reasoning
    #   3. THE FRAME — a Strong soul's build, which fights the prior too
    #   4. ONE rolled face word — the nose or the jaw, which individuates
    #   5. the sheet's rolled build
    #   6. the sex noun, then "with <eyes, face shape, nose, mouth, jaw>"
    #   7. LAST, the beauty tier as "a strikingly handsome face" — if dealt
    #
    # THE BEAUTY WORD USED TO LEAD (slot 4), on the reasoning that a word
    # pushing WITH the prior wins from any slot. It does — too well. MEASURED
    # 2026-09-08 on the live painter, three reroll seeds each, seven worlds'
    # lords: "strikingly handsome" out front had a stocky, heavy-jawed lord and
    # a lean, gaunt one painted as the same slim youth, and three reroll seeds
    # painted him in three different spots of the same room. The seed owns the
    # COMPOSITION; the prompt owns the FACE; and a beauty word at the front
    # owns the prompt. Behind the soul's own nose and jaw, said once, it still
    # flatters (measured: the face keeps its bones and gains a little grace) —
    # and at CFG 2.5 (portrait_engine._render) the bones are actually drawn.
    lead = []
    for t in phys_traits:
        if t in _LOOK_LEAD:
            lead.append(_LOOK_LEAD[t])
    # A Lunatic or Possessed face announces itself from the first tokens,
    # exactly like the loud looks do — but only when that trait actually
    # wins the mien below, so lead and expression always tell one story.
    _mw = _mien_winner(vis_traits)
    if _mw in _MIEN_LEAD:
        lead.append(_MIEN_LEAD[_mw])
    lead += [TRAIT_FRAME[t] for t in phys_traits if t in TRAIT_FRAME]
    # 4. THE FACE ITSELF — one rolled nose-or-jaw word (see _face_lead). It
    #    neither fights nor rides the prior; it INDIVIDUATES. Ahead of the build words
    #    because a face outranks a torso in a half-length portrait.
    #    Withheld from Homely/Hideous for the same reason describe_physique
    #    withholds the marks clause from them: their dealt flaws already name a
    #    nose and a jaw, their lead already carries "plain-faced, unlovely", and
    #    a rolled "broad-nosed" out front can only agree by luck or contradict.
    if not {"Homely", "Hideous"} & set(phys_traits):
        _fl = _face_lead(rec.get("id"), fm, age)
        if _fl:
            lead.append(_fl)
    # The light takes the soul's side (see _LIGHT_MOOD): the mien winner
    # picks the clause. (The beauty tier's glow is gone — see _face_clause.)
    light_mood = _LIGHT_MOOD.get(_mw, "")
    body_words = _build_words(p, fem)
    # A frame TRAIT outranks the rolled sheet where they contradict: "hard-muscled
    # and powerful, slight" (a Strong soul on a stale slight sheet) reads as
    # neither. Fresh worlds re-roll the sheet with the trait; this guards old data.
    if "Strong" in phys_traits:
        body_words = [w for w in body_words if w not in ("slight", "lean", "gaunt")]
    if "Frail" in phys_traits:
        body_words = [w for w in body_words
                      if w not in ("stout", "stocky", "broad-framed", "heavy-set, fleshy")]
    lead += body_words
    # (The bust word deliberately does NOT join the opening — tried, and it
    # imported glamour-caption wardrobe. It leads the torso clause instead.)
    adj = ", ".join(dict.fromkeys(lead))            # dedup, keep order
    subject = f"a {pa}-year-old {adj + ' ' if adj else ''}{_sexnoun(pa, rec.get('gender'))}"
    # 6. the soul's own face as nouns, 7. the beauty tier last — see _face_clause
    #    and the note above. Guarded on `p` like the face word: no sheet, no face.
    #    The head goes through paintable_head FIRST, as head_desc's does: the
    #    raw segment put "a weathered heart-shaped face" in the opening, the one
    #    slot the painter obeys, and every mother of 35+ who rolled weathered
    #    painted as fifty (2026-09-28).
    _fc = _face_clause(paintable_head(head, pa), face_marks_txt) if p else ""
    if _fc:
        subject += f" with {_fc}"
    if fem and "Lustful" in vis_traits and pa >= LUSTFUL_PAINT_MIN_AGE:
        subject += f", {LUSTFUL_PAINT}"
    if "Beautiful/Handsome" in phys_traits:
        subject += ", a strikingly beautiful face" if fem else ", a strikingly handsome face"

    return PromptSpec(
        cid=rec["id"], name=rec["name"], age=true_age, paint_age=pa, station=station,
        fem=fem, subject=subject,
        skin=age_skin(pa, (p or {}).get("hair_colour")),
        torso_desc=f"{torso}, wearing {garb}" if torso else f"wearing {garb}",
        head_desc=head_desc, mien=mien, light_mood=light_mood,
        pose=pick_pose(rec["id"], martial=(station == "martial")),
        station_phrase=station_phrase, setting=setting,
        backdrop=(STATION_BACKDROP[station] if backdrop == "world" else PLAIN_BACKDROP),
        palette=STATION_PALETTE[station],
        medium="colour photograph",
        role=role, backdrop_kind=backdrop,
    )


# ---------------------------------------------------------------------------
# the soul, out of the graph
# ---------------------------------------------------------------------------

# Deliberately NOT db.char_query's CHAR_RETURN: that pulls the soul-epic tail
# (values/soul/outlook), and a world forged before that epic has no such columns
# — it binds nowhere. A portrait needs twelve fields, so ask for twelve. (The
# PUBLIC faith rides separately: it is a FOLLOWS_RELIGION edge, not a column —
# see _public_faith_of. The secret faith, SECRETLY_FOLLOWS, is never read here.)
PORTRAIT_FIELDS = [
    "id", "name", "dob", "gender", "roles", "visible_traits",
    "physical_traits", "physique", "clothing", "physical_description",
    "gold", "is_noble",
]
PORTRAIT_RETURN = ", ".join(
    "coalesce(c.physique, '')" if f == "physique" else f"c.{f}"
    for f in PORTRAIT_FIELDS)


def _public_faith_of(conn, cid):
    """The soul's OPEN faith id (a FOLLOWS_RELIGION edge), or None. Guarded:
    worlds forged before the religion epic have no such table — no faith, no
    token. SECRETLY_FOLLOWS is deliberately never queried in this module."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $i})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
            "RETURN r.id LIMIT 1", {"i": cid})
        if res.has_next():
            return res.get_next()[0]
    except Exception:
        pass
    return None


def _is_vampire(conn, cid):
    """True when the soul's hidden traits hold Vampire (VAMPIRE_EYES). Only
    the flag leaves this function — the hidden list itself never reaches
    compose(), so no other secret can reach the canvas through it."""
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $i}) RETURN c.hidden_traits", {"i": cid})
        if res.has_next():
            return "Vampire" in (res.get_next()[0] or [])
    except Exception:
        pass
    return False


def age_of(dob, today):
    if not dob or not today:
        return 30
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def load_soul(conn, cid):
    """(rec, age, titles) for one soul, or None. What compose() needs, nothing more."""
    res = conn.execute(
        f"MATCH (c:Character) WHERE c.id = $i RETURN {PORTRAIT_RETURN}", {"i": cid})
    if not res.has_next():
        return None
    rec = dict(zip(PORTRAIT_FIELDS, res.get_next()))
    rec["religion_id"] = _public_faith_of(conn, cid)   # the OPEN faith, for tokens
    rec["vampire"] = _is_vampire(conn, cid)
    res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    today = res.get_next()[0] if res.has_next() else None
    res = conn.execute(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE c.id = $i RETURN t.name, t.tier", {"i": cid})
    titles = []
    title_tiers = []
    while res.has_next():
        row = res.get_next()
        titles.append(row[0])
        if row[1]:
            title_tiers.append(row[1])
    rec["titles"] = titles
    rec["title_tiers"] = title_tiers
    royal_by_kin = False
    try:
        kr = conn.execute(
            "MATCH (c:Character {id: $i})-[:MARRIED_TO]-(s:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
            "WHERE t.tier = 'King' RETURN t.id LIMIT 1", {"i": cid})
        if kr.has_next():
            royal_by_kin = True
    except Exception:
        pass
    if not royal_by_kin:
        try:
            kr = conn.execute(
                "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $i}), (p)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE t.tier = 'King' RETURN t.id LIMIT 1", {"i": cid})
            if kr.has_next():
                royal_by_kin = True
        except Exception:
            pass
    rec["royal_by_kin"] = royal_by_kin
    return rec, age_of(rec.get("dob"), today), titles


# ---------------------------------------------------------------------------
# the ComfyUI graph — transcribed from ComfyUI's own z-image-turbo template
# ---------------------------------------------------------------------------
# (The earlier graph_ernie() is gone: ERNIE-Image-Turbo was evaluated and
# discarded in favour of Z-Image; graph_zimage below is the only painter.)


# The shipping model: Z-Image-Turbo, INT8 (z_image_turbo_int8_convrot, ~6.2 GB)
# with the FP8 Qwen encoder (~5.6 GB). This is the low-VRAM set — it fits a 12 GB
# card, and int8 is near-lossless vs bf16, so the same weights serve every machine
# (no doubling up on a big and a small copy). ComfyUI's int8 template is byte-for-
# byte the bf16 one but for these filenames — `default` dtype auto-detects int8.
ZIMAGE_TURBO = "z_image_turbo_int8_convrot.safetensors"
ZIMAGE_ENCODER = "qwen_3_4b_fp8_mixed.safetensors"


def graph_zimage(spec, seed, steps=8, cfg=1.5, negative="", width=CANVAS_W,
                 height=CANVAS_H, unet=ZIMAGE_TURBO,
                 filename_prefix="sovereign/portrait_z"):
    """Z-Image-Turbo (Tongyi 6B DiT), ComfyUI-native since 0.27. Transcribed from
    ComfyUI's own `image_z_image_turbo_int8` template: the Qwen-3-4B encoder loaded
    with CLIPLoader type **`lumina2`** (not a name you would guess), the model
    patched by **ModelSamplingAuraFlow** (shift 3) before sampling, and KSampler on
    **res_multistep / simple**. Takes a real negative prompt; inert at cfg==1.

    We chose Z-Image over ERNIE (discarded): ERNIE was pinned at CFG 1, where
    guidance — the dial that makes a model FOLLOW the words — is off, and its
    clothing suffered for it.
    """
    pos = spec.to_text() if hasattr(spec, "to_text") else str(spec)
    return {
        "1": {"class_type": "UNETLoader",
              "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": ZIMAGE_ENCODER,
                         "type": "lumina2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": pos}},
        "5": {"class_type": "CLIPTextEncode",
              "inputs": {"clip": ["2", 0], "text": negative or ""}},
        "10": {"class_type": "ModelSamplingAuraFlow",
               "inputs": {"model": ["1", 0], "shift": 3.0}},
        "6": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "KSampler",
              "inputs": {"model": ["10", 0], "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["6", 0], "seed": seed, "steps": steps,
                         "cfg": cfg, "sampler_name": "res_multistep",
                         "scheduler": "simple", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode",
              "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "SaveImage",
              "inputs": {"images": ["8", 0], "filename_prefix": filename_prefix}},
    }, "9"
