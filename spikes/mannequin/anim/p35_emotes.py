"""P3.5 -- THE EMOTE TABLE: what a 3D person plays for each emote id the game knows.

    python -I anim/p35_emotes.py          # -> out/anim/emote_table.json  (after p35.py: it reads index.json)

The ids are read from the game's own source, never copied here:
`game/src/render/wisps.ts` EMOTE_SPECS (what the ghost can play) and
`backend/dialogue_actions.py` EXPRESSIONS (what the dialogue model may pick).
Every id is mapped to exactly ONE kind:

    beat          an additive clip (Add_*), laid over whatever the body is doing
    whole_body    a clip that takes the whole body, feet included
    face          NO animation (the user's decision: the twelve face expressions)
    paired_later  one body reaching another: waits for P6 (anchors + arm IK);
                  `interim` is the upper-body additive to play until then, or null

`held` (optional, on any kind with a clip) says what to play INSTEAD when the
body is in a hold that the clip cannot be laid over: keys `seat`, `kneel`,
`lie`, and `pair` -- already in a paired hold (its Pair_* layer on: an
embrace, a kiss, a lying embrace), whatever the posture; it is asked first.
A value is a clip name or null (play nothing). A missing key means the
entry's own clip serves that hold too (a paired entry's interim; with `pair`
missing a paired entry plays nothing in a paired hold: the hold says it).
`{profile}` in a clip name is the soul's carriage profile (ANIM.md "Carriage").

The script FAILS if an id of either source list is not mapped, if the table
names an id the game does not have, if the face set is not exactly the twelve,
or if a named clip is not in out/anim/index.json.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
WT = HERE.parents[2]
OUT = HERE.parent / "out" / "anim"
WISPS = WT / "game" / "src" / "render" / "wisps.ts"
ACTIONS = WT / "backend" / "dialogue_actions.py"
PROFILES = ["Martial", "NobleMan", "NobleWoman", "CommonMan", "CommonWoman", "Servant", "Clergy"]

# the user's decision (ANIM.md "The 36 emotes"): these get NO animation
FACE = ["smile", "grin", "frown", "scowl", "glare", "stare", "pout", "blush", "pale", "wink", "beam", "brighten"]

def no_feet(clip):
    """A whole-body clip's stand-in for every hold, a paired one too (bed-council BH: a soul held in an
    embrace who is struck flinches in it; the whole-body clip stepped back out of it under the hold's arms)."""
    return {"seat": clip, "kneel": clip, "lie": clip, "pair": clip}


NO_FEET = no_feet("Add_Incline")     # a bow made without the feet
NO_STEP = no_feet("Add_Flinch")      # a recoil with nowhere to step
# bed-council BH: a peck and a hug INSIDE a hold, seated or abed or already held (the upright
# Pair_Kiss / Pair_Embrace interim was laid over a lying body, and a held one's was swallowed)
IN_HOLD_PECK = {"lie": "Add_Peck", "pair": "Add_Peck"}
IN_HOLD_HUG = {"lie": "Add_Hug", "pair": "Add_Hug"}


def beat(clip, note=None, **held):
    e = {"kind": "beat", "clip": clip}
    if held:
        e["held"] = held
    if note:
        e["note"] = note
    return e


def whole(clip, held=None, note=None):
    e = {"kind": "whole_body", "clip": clip}
    if held is not None:
        e["held"] = held
    if note:
        e["note"] = note
    return e


def paired(interim=None, partner=None, note=None, held=None):
    e = {"kind": "paired_later", "interim": interim}
    if partner:
        e["interim_partner"] = partner
    if held is not None:
        e["held"] = held
    if note:
        e["note"] = note
    return e


TABLE = {
    # -- speech beats
    "speak": beat("Add_Talk"),
    "talk": beat("Add_Talk"),
    "gesture": beat("Add_Talk"),
    # -- bashful / tender
    "shy": beat("Add_Duck", "old id, not model vocabulary; the MOOD layer Mood_shy carries a lasting shyness"),
    "coy": beat("Add_Duck"),
    "nervous": beat("Add_Fidget"),
    "fidget": beat("Add_Fidget"),
    # -- fear / grief
    "tremble": beat("Add_Tremble"),
    "shiver": beat("Add_Shiver"),
    "afraid": beat("Add_Shiver", "old id; the MOOD layer Mood_afraid carries a lasting fear"),
    "weep": beat("Add_Weep"),
    "sob": beat("Add_Sob"),
    "sniff": beat("Add_Sniff", "small without a face: two quick lifts of the head"),
    # -- mirth
    "laugh": beat("Add_Laugh"),
    "chuckle": beat("Add_Chuckle"),
    "giggle": beat("Add_Giggle"),
    # -- assent / dissent
    "nod": beat("Add_Nod"),
    "agree": beat("Add_Nod"),
    "shake": beat("Add_Shake"),
    "refuse": beat("Add_Shake"),
    "deny": beat("Add_Shake"),
    # -- displeasure
    "bristle": beat("Add_Bristle"),
    "stomp": whole("Stomp", no_feet("Add_Bristle"), "needs the feet: a seated, kneeling or lying body bristles instead"),
    "fume": beat("Add_Bristle"),
    # -- alarm
    "flinch": beat("Add_Flinch"),
    "recoil": whole("Recoil", NO_STEP, "a half step back: a seated, kneeling or lying body flinches instead"),
    "wince": beat("Add_Wince"),
    "gasp": beat("Add_Gasp"),
    "startle": beat("Add_Startle"),
    # -- pride / spirits
    "proud": beat("Add_Perk", "old id; the MOOD layer Mood_proud carries a lasting pride"),
    "perk": beat("Add_Perk"),
    "rise": whole(None, {"seat": "{profile}_Sit_Rise", "kneel": "Kneel_Prayer_Rise", "lie": "Rest_Rise"},
                  "a change of posture, not a beat: nothing when already standing; from the oath kneel play Kneel_Oath_Rise; Rest_Rise ends SITTING in the bed"),
    "stand": whole(None, {"seat": "{profile}_Sit_Rise", "kneel": "Kneel_Prayer_Rise", "lie": "Rest_Rise"}, "as `rise`"),
    # -- weariness / deference
    "sigh": beat("Add_Sigh"),
    "slump": beat("Add_Slump"),
    "wilt": beat("Add_Slump"),
    "weary": beat("Add_Sigh"),
    "shrug": beat("Add_Shrug"),
    "sit": whole("{profile}_Sit_Down", {"seat": None, "kneel": None, "lie": "Rest_Rise"},
                 "a change of posture: the tier must have a seat under the body; nothing when seated or kneeling"),
    "kneel": whole("Kneel_Prayer_Down", {"seat": None, "kneel": None, "lie": None},
                   "a change of posture, from standing only; the ceremonial one-knee kneel is Kneel_Oath_Down"),
    "bow": whole("Bow", NO_FEET, "seated, kneeling or abed the trunk and head incline (Add_Incline)"),
    "curtsey": whole("Curtsey", NO_FEET, "as `bow`"),
    "curtsy": whole("Curtsey", NO_FEET, "as `bow`"),
    "gaze": beat("Add_Look", "a held look: the game turns the head to what is looked at; the beat only stills and leans the body. (The POSE `gaze` is Gaze_Loop / Gaze_Sill_Loop.)"),
    "stretch": beat("Add_Stretch"),
    # -- one body reaching another (bed-council BH): the hand goes to a partner BEFORE the body
    # (p35.py section G); no anchor or arm IK finds the real one yet (P6)
    "touch": beat("Add_Touch"),
    "stroke": beat("Add_Stroke"),
    "caress": beat("Add_Caress", "the hand up to a cheek before the face: seated beside and turned in, or lying facing, it reaches them"),
    "punch": beat("Add_Punch"),
    "strain": beat("Add_Strain", "the arm-wrestle: each forearm up before the body at a table's height; the hands meet only at a table's width"),
    "slap": beat("Add_Slap"),
    "shove": beat("Add_Shove"),
    "push": beat("Add_Shove"),
    "kick": whole("Kick", no_feet("Add_Shove"), "needs the feet: a seated, kneeling, lying or held body shoves instead"),
    # -- the paired loops: P6 (anchor + arm IK). Until then the interim layer, or the plain idle.
    "kiss": paired("Pair_Kiss", "Pair_Kiss", held=IN_HOLD_PECK),
    "peck": paired("Pair_Kiss", "Pair_Kiss", "the kiss's lean, held shorter", held=IN_HOLD_PECK),
    "embrace": paired("Pair_Embrace", "Pair_Embrace", held=IN_HOLD_HUG),
    "hug": paired("Pair_Embrace", "Pair_Embrace", held=IN_HOLD_HUG),
    "dance": paired("Pair_Dance", "Pair_Dance_Mirror"),
    "arm": paired("Pair_Handhold_L", "Pair_Handhold_R", "the side the partner stands on picks _L or _R; the partner plays the other"),
    "hold_hands": paired("Pair_Handhold_L", "Pair_Handhold_R", "the side the partner stands on picks _L or _R; the partner plays the other"),
    "spin": paired("Pair_Dance", "Pair_Dance_Mirror", "the dance's turn is the tier's (a yaw of the root); no clip turns the body"),
    # -- being struck, and the fight (client-only ids)
    "struck": whole("Recoil", NO_STEP, "the receiver of a blow"),
    "strike": whole("Sword_Attack", no_feet("Add_Slap"), "borrowed clip (round one), a soldier's swing; held, the arm's swing across (Add_Slap)"),
    "guard": whole("Sword_Block", no_feet("Add_Guard"), "borrowed clip (round one); held, the forearms up before the face"),
    "stagger": whole("Recoil", NO_STEP, "no reel of its own yet: the recoil"),
}
for _f in FACE:
    TABLE[_f] = {"kind": "face"}


def game_ids():
    src = WISPS.read_text(encoding="utf-8")
    block = src.split("const EMOTE_SPECS", 1)[1].split("\n};", 1)[0]
    return re.findall(r"^  (\w+):\s*\{", block, flags=re.M)


def model_ids():
    src = ACTIONS.read_text(encoding="utf-8")
    block = src.split("\nEXPRESSIONS = (", 1)[1].split(")", 1)[0]
    return re.findall(r'"(\w+)"', block)


def clip_names(entry):
    names = [entry.get("clip"), entry.get("interim"), entry.get("interim_partner")] + list((entry.get("held") or {}).values())
    out = []
    for n in names:
        if n:
            out += [n.replace("{profile}", p) for p in PROFILES] if "{profile}" in n else [n]
    return out


def main():
    ids = game_ids()
    model = model_ids()
    index = {c["name"]: c for c in json.loads((OUT / "index.json").read_text())["clips"]}
    errors = []
    if len(ids) != len(set(ids)):
        errors.append("an id is listed twice in EMOTE_SPECS")
    for i in ids:
        if i not in TABLE:
            errors.append(f"EMOTE_SPECS id not mapped: {i}")
    for i in TABLE:
        if i not in ids:
            errors.append(f"the table maps an id the game does not have: {i}")
    for i in model:
        if i not in TABLE:
            errors.append(f"EXPRESSIONS id not mapped: {i}")
    faces = sorted(i for i, e in TABLE.items() if e["kind"] == "face")
    if faces != sorted(FACE) or len(FACE) != 12:
        errors.append(f"the face set is not the twelve: {faces}")
    for i, e in TABLE.items():
        if e["kind"] not in ("beat", "whole_body", "face", "paired_later"):
            errors.append(f"{i}: unknown kind {e['kind']}")
        if e["kind"] in ("beat", "whole_body") and not clip_names(e):
            errors.append(f"{i}: names no clip")
        for n in clip_names(e):
            c = index.get(n)
            if c is None:
                errors.append(f"{i}: clip {n} is not in index.json")
            elif e["kind"] == "beat" and n == e.get("clip") and not c.get("additive"):
                errors.append(f"{i}: beat {n} is not an additive clip")
            elif e["kind"] == "whole_body" and n == e.get("clip") and c.get("additive"):
                errors.append(f"{i}: whole-body clip {n} is additive")
    if errors:
        print("\n".join(errors))
        return 1
    counts = {}
    for e in TABLE.values():
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    doc = {
        "format": "sovereign-emotes-1",
        "generated_by": "spikes/mannequin/anim/p35_emotes.py",
        "kinds": {
            "beat": "additive clip `clip`, laid over the current pose (see the clip's `arms`)",
            "whole_body": "clip `clip` takes the whole body from standing (null: nothing to play standing)",
            "face": "no animation",
            "paired_later": "waits for P6; play `interim` (this body) and `interim_partner` (the other) as additive loops meanwhile, or nothing when null; `held` as any kind",
        },
        "held": "what to play instead in a hold: pair (already in a paired hold, asked first) / seat / kneel / lie -> clip or null; a missing key = the entry's own clip (paired_later: its interim; in a paired hold, nothing)",
        "profiles": PROFILES,
        "model_vocabulary": model,
        "counts": counts,
        "emotes": {i: TABLE[i] for i in ids},
    }
    (OUT / "emote_table.json").write_text(json.dumps(doc, indent=1), encoding="utf-8", newline="\n")
    print(f"emote_table.json: {len(ids)} ids ({len(model)} of them model vocabulary) -> " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
