"""Probe: the written physical_description answers to the physique sheet.

THE INCIDENT (hartsvale-41f890, 2026-09-29)
-------------------------------------------
Count Aethelstan picked his whole body in the wizard: waist narrow, hips
average. The enrichment model was handed describe_physique's line as canon —
"...average arms, narrow waist; ...; average hips, proportionate legs" — and
wrote "He is lean-built, standing 169 cm with narrow hips and proportionate
legs." It moved "narrow" from the waist onto the hips, and the dossier showed
the player a body he did not pick. His triplet sister Gerd, average hips on
her sheet, was written "Her hips are narrow".

A prose ban does not hold on this model class (AGENTS.md, LLM prompt law 3),
so physique.reconcile_prose_to_sheet corrects the text mechanically after
generation: a body-scale word attached to a body-part noun (shoulders, chest,
arms, waist, hips, legs, feet) that differs from the sheet becomes the
sheet's word. The two real sentences are pinned below verbatim.

THE SECOND FINDING (an adversarial review of that guard, same day)
------------------------------------------------------------------
The guard ran on EVERY enriched soul and its output is saved for good, and it
corrupted CORRECT prose: "her hips and legs are average" (hips average, legs
short) became "her hips and legs are short"; "his neck thick, broad shoulders"
became "his neck average shoulders"; "her hips wide, thick thighs" became "her
hips narrow thighs"; "three feet long" became "three feet average"; "long
arms" became "sinewy arms". A wrong correction is worse than a miss (a miss is
what happens with no guard at all), so the guard is now CONSERVATIVE: a list
of nouns is corrected only when they share one sheet word and the adjective is
none of it; a chain runs only over what the noun owns; a scale word that the
part's own scale does not hold is left alone unless the sheet gives it to a
neighbouring part (a MOVED word); units, chests of drawers and hair are not
bodies. This probe pins every corrupted case as a no-op (or a correct fix),
runs the guard over real recorded model descriptions, and sweeps it over
every sheet against sentences that say the sheet's own words.

Asserts: the two incident sentences are corrected; matching prose, synonyms
the model invents, a field the sheet does not carry, the bust and the seat,
and hyphen compounds are left alone; articles agree; a chain that holds the
sheet's word keeps its texture; two nouns' words are never crossed; the pass
is idempotent and never raises; the reviewer's corruptions are gone; sixteen
real model sentences come out exactly as judged by hand; the recorded corpus
(when present) has ZERO corrupting rewrites; a TRUE sentence is never touched
on any sheet; and world-gen's _apply_enrichment runs it on every soul.

Pure and offline — no world, no model, no server:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe prose_sheet_probe
"""
import ast
import contextlib
import glob
import io
import itertools
import json
import os
import random
import re
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import physique as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


# Aethelstan's sheet as the dossier read it (the fields the guard weighs).
LORD = {"body_shape": "lean", "body_fat": "lean", "shoulders": "average", "chest": "average",
        "arms": "average", "waist": "narrow", "hips": "average", "legs": "proportionate",
        "feet": "average", "bust": None, "buttocks": "average", "height_cm": 169,
        "weight_kg": 65}
GERD = dict(LORD, bust="small", buttocks="slight")

AETHELSTAN = "He is lean-built, standing 169 cm with narrow hips and proportionate legs."
GERD_LINE = "Her hips are narrow and her legs are proportionate to her small frame."

# A sheet with a distinct word on every guarded part: the reviewer's synthetic cases ride on it.
BASE = {"body_shape": "lean", "body_fat": "lean", "shoulders": "average", "chest": "average",
        "arms": "sinewy", "waist": "trim", "hips": "average", "legs": "proportionate",
        "feet": "average", "hair_length": "waist"}

GUARDED = ("shoulders", "chest", "arms", "waist", "hips", "legs", "feet")


def fix(text, sheet):
    return ph.reconcile_prose_to_sheet(text, sheet)


def check_incident():
    out, fixes = fix(AETHELSTAN, LORD)
    check("the lord's 'narrow hips' is set back to his sheet's average hips",
          out == "He is lean-built, standing 169 cm with average hips and proportionate legs."
          and fixes == [("hips", "narrow", "average")], repr((out, fixes)))
    out, fixes = fix(GERD_LINE, GERD)
    check("Gerd's 'Her hips are narrow' is set back to her sheet's average hips",
          out == "Her hips are average and her legs are proportionate to her small frame."
          and fixes == [("hips", "narrow", "average")], repr((out, fixes)))
    out, fixes = fix(AETHELSTAN, json.dumps(LORD))
    check("the stored JSON sheet is read the same as the dict",
          fixes == [("hips", "narrow", "average")], repr(fixes))


def check_noops():
    same = [
        ("prose that matches the sheet", "A narrow waist, average hips and proportionate legs.", LORD),
        ("a synonym no scale holds", "He has slender hips and a slim waist.", LORD),
        ("a noun with no scale word on it", "His hips move easily; his legs carry him far.", LORD),
        ("the bust is never touched", "She has a full bust and ample breasts.", GERD),
        ("the seat is never touched", "Her buttocks are round; a full seat.", GERD),
        ("hyphen compounds are not body parts",
         "Long waist-length hair, a broad-shouldered stance, shoulder-length curls.", LORD),
        ("a height in feet is not the feet", "He stands six feet tall.", LORD),
        ("a chain that holds the sheet's word keeps its texture",
         "He has long, lean legs.", dict(LORD, legs="long")),
        ("an empty text", "", LORD),
    ]
    for name, text, sheet in same:
        out, fixes = fix(text, sheet)
        check(f"no-op: {name}", out == text and fixes == [], repr((out, fixes)))
    out, fixes = fix("She has narrow hips.", {k: v for k, v in GERD.items() if k != "hips"})
    check("no-op: a field missing from the sheet", fixes == [] and out == "She has narrow hips.",
          repr((out, fixes)))
    out, fixes = fix("She has narrow hips.", dict(GERD, hips=None))
    check("no-op: a field that is None on the sheet", fixes == [], repr(fixes))
    check("no-op: no sheet at all", fix("narrow hips", None) == ("narrow hips", []))
    check("no-op: an unreadable sheet", fix("narrow hips", "not json") == ("narrow hips", []))
    check("no-op: a non-string description passes through",
          fix(["narrow hips"], LORD) == (["narrow hips"], []))
    for bad in ("", "[]", "3", 0, [], {"hips": 3}, {"hips": ["narrow"]}, {"hips": {"a": 1}}):
        try:
            out, fixes = fix("narrow hips, long legs", bad)
            ok = (out, fixes) == ("narrow hips, long legs", [])
        except Exception as exc:  # noqa: BLE001 - the point is that nothing escapes
            ok, out = False, repr(exc)
        check(f"no-op and no raise: the junk sheet {bad!r}", ok, repr(out))


def check_shapes():
    out, _ = fix("She has a trim waist.", dict(GERD, waist="average"))
    check("the article agrees: 'a trim waist' -> 'an average waist'",
          out == "She has an average waist.", repr(out))
    out, _ = fix("A flat chest.", dict(LORD, chest="average"))
    check("the article agrees and keeps its capital: 'A flat chest' -> 'An average chest'",
          out == "An average chest.", repr(out))
    out, fixes = fix("An ample chest.", dict(LORD, chest="deep"))
    check("a bust word on the chest stands (it may not be a chest word at all)",
          out == "An ample chest." and fixes == [], repr((out, fixes)))
    out, _ = fix("Narrow hips and average shoulders.", dict(LORD, shoulders="broad"))
    check("a capital at the sentence start is kept",
          out == "Average hips and broad shoulders.", repr(out))
    out, fixes = fix("Narrow hips and wide shoulders.", dict(LORD, shoulders="broad"))
    check("a synonym on the shoulders ('wide' for broad) stands: it is the hips' word, not a shoulders'",
          out == "Average hips and wide shoulders." and fixes == [("hips", "narrow", "average")],
          repr((out, fixes)))
    out, fixes = fix("He has long, lean legs.", LORD)
    check("a chain without the sheet's word becomes the sheet's word alone",
          out == "He has proportionate legs." and fixes == [("legs", "long, lean", "proportionate")],
          repr((out, fixes)))
    out, _ = fix("His shoulders broad, narrow hips, and his arms are thin.",
                 dict(LORD, shoulders="broad"))
    check("two nouns' words are never crossed (verbless 'shoulders broad' then 'narrow hips')",
          out == "His shoulders broad, average hips, and his arms are average.", repr(out))
    out, fixes = fix("He is broad in the shoulder with a deep chest and heavy arms.",
                     dict(LORD, chest="deep", waist="heavy"))
    check("a waist word MOVED onto the arms is caught (the sheet gives 'heavy' to the waist)",
          out == "He is broad in the shoulder with a deep chest and average arms."
          and fixes == [("arms", "heavy", "average")], repr((out, fixes)))
    out, fixes = fix("He is broad in the shoulder with a deep chest and heavy arms.",
                     dict(LORD, chest="deep"))
    check("...but 'heavy arms' stands where no other part carries 'heavy' (weapons, not a scale word)",
          fixes == [], repr((out, fixes)))
    once, _ = fix("A trim waist, broad shoulders, long, lean legs and large feet.", LORD)
    twice, again = fix(once, LORD)
    check("the pass is idempotent", twice == once and again == [], repr((once, twice)))


# THE REVIEWER'S CORRUPTIONS (every one verified against the old guard): each is now a no-op,
# or a correct fix that leaves the innocent neighbour words exactly as they were.
def check_reviewer_cases():
    def sheet(**kw):
        return dict(BASE, **kw)

    same = [
        # 1. coordinated subjects: a shared word is never picked onto one noun
        ("hips and legs share 'average' (hips average, legs short)",
         "Her hips and legs are average.", sheet(legs="short")),
        ("the real model line, verbatim, with a second clause",
         "Her hips and legs are average, though her legs are short.", sheet(legs="short")),
        ("arms and legs are thin (arms thin, legs long)",
         "Her arms and legs are thin.", sheet(arms="thin", legs="long")),
        ("shoulders and hips are narrow (shoulders narrow, hips average)",
         "Her shoulders and hips are narrow.", sheet(shoulders="narrow")),
        ("three nouns, the word is one of theirs",
         "Her arms, shoulders and hips are thin.", sheet(arms="thin", shoulders="narrow")),
        ("a determiner between the coordinated nouns",
         "His shoulders and his waist are narrow.", sheet(shoulders="narrow", waist="trim")),
        ("the word matches none of two different sheet words",
         "Her hips and legs are wide.", sheet(legs="short")),
        ("an attributive word over two nouns (long arms and legs, legs long)",
         "He has long arms and legs.", sheet(legs="long")),
        ("a list that holds a noun the guard does not know",
         "Her hands and feet are large.", sheet()),
        ("an attributive word over two nouns that share it",
         "She has narrow shoulders and hips.", sheet(shoulders="narrow")),
        # 2. chains must not run across what another word owns
        ("'broad, heavy boots' - the boots own 'heavy'",
         "His shoulders are broad, heavy boots on his feet.", sheet(shoulders="broad")),
        ("'thick thighs' are the thighs'",
         "Her hips wide, thick thighs beneath her skirt.", sheet(hips="wide")),
        ("'thick neck' is the neck's",
         "His shoulders broad, thick neck corded.", sheet(shoulders="broad")),
        ("'thick' belongs to the neck, 'broad' to the shoulders",
         "His neck thick, broad shoulders roll as he walks.", sheet(shoulders="broad")),
        ("'lean' belongs to the build, 'long' to the legs",
         "Her build is lean, long legs and narrow hips.", sheet(legs="long", hips="narrow")),
        ("'long fingers' are the fingers'",
         "His arms thin, long fingers restless.", sheet(arms="thin")),
        # 3. units and other senses
        ("a plait three feet long", "Her braid hangs nearly three feet long.", sheet()),
        ("six feet tall", "He stands six feet tall, broad in the chest.", sheet()),
        ("five feet seven inches",
         "He is a man standing five feet seven inches with an average waist.",
         sheet(waist="average")),
        ("six feet in height", "He is six feet in height, with long legs.", sheet(legs="long")),
        ("a length word on the arms is not a scale word", "He has long arms and large hands.", sheet()),
        ("short arms too", "Her arms are short.", sheet()),
        ("hair to the waist, verbless", "Her hair, waist long and braided, is black.", sheet()),
        ("hair falls to the waist", "Long hair falling to her waist, dark and straight.", sheet()),
        ("heavy arms (not a body's scale word here)", "He bears heavy arms.", sheet()),
        ("a heavy chest is furniture", "A heavy chest sits at the foot of her bed.", sheet()),
        ("a chest of drawers", "A deep chest of drawers stood by the bed.", sheet()),
        ("a coat of arms", "A thick coat of arms hung above the door.", sheet()),
        ("flat feet are a condition", "He walks on flat feet.", sheet()),
        ("round shoulders are stooped shoulders", "A man with round shoulders.", sheet()),
        ("deep shoulders of the valley", "the deep shoulders of the valley", sheet()),
        ("wide-set / heavy-lidded eyes are not the body",
         "Wide-set eyes, heavy-lidded, above a heavy jaw.", sheet()),
    ]
    for name, text, sh in same:
        out, fixes = fix(text, sh)
        check(f"reviewer: no-op: {name}", out == text and fixes == [], repr((out, fixes)))

    fixed = [
        ("a real fix beside a swallowed word: 'thick thighs' stay",
         "Her hips wide, thick thighs beneath her skirt.", sheet(hips="narrow"),
         "Her hips narrow, thick thighs beneath her skirt."),
        ("'broad' on average shoulders, the boots stay",
         "His shoulders are broad, heavy boots on his feet.", sheet(),
         "His shoulders are average, heavy boots on his feet."),
        ("'broad' on average shoulders, the neck stays",
         "His neck thick, broad shoulders roll as he walks.", sheet(),
         "His neck thick, average shoulders roll as he walks."),
        ("the build's 'lean' is not swallowed; the legs' 'long' is fixed",
         "Her build is lean, long legs and narrow hips.", sheet(),
         "Her build is lean, proportionate legs and average hips."),
        ("the fingers stay", "His arms thin, long fingers restless.", sheet(),
         "His arms sinewy, long fingers restless."),
        ("a list of nouns that share ONE sheet word takes it",
         "Her waist and hips are narrow.", sheet(waist="average"),
         "Her waist and hips are average."),
        ("a coordinated attributive run over nouns that share a word",
         "She has narrow waist and hips.", sheet(waist="average"),
         "She has average waist and hips."),
    ]
    for name, text, sh, want in fixed:
        out, fixes = fix(text, sh)
        check(f"reviewer: fix: {name}", out == want and fixes != [], repr((out, fixes)))
    out, fixes = fix("Her waist and hips are narrow.", sheet(waist="average"))
    check("reviewer: a fix for two parts is reported once per part",
          fixes == [("waist", "narrow", "average"), ("hips", "narrow", "average")], repr(fixes))
    out, fixes = fix("Her waist and hips are wide.", sheet(waist="average"))
    check("reviewer: no-op: a shared word that is one part's own but not the other's",
          out == "Her waist and hips are wide." and fixes == [], repr((out, fixes)))


# SIXTEEN REAL SENTENCES, verbatim from the recorded model descriptions (prosebench_*.jsonl), each
# with the sheet the model was handed, and what the guard must do to it (judged by hand).
def _sheet(sh, ch, ar, wa, hi, le, fe):
    return {"shoulders": sh, "chest": ch, "arms": ar, "waist": wa, "hips": hi, "legs": le,
            "feet": fe}


REAL = [
    ("bench-27: hips average, legs short - the coordinated sentence that was corrupted",
     "Her hips and legs are average, though her legs are short.",
     _sheet("narrow", "deep", "average", "average", "average", "short", "large"), None),
    ("bench-199: the same shape, with 'and her arms' before it",
     "Her arms are average and her hips and legs are average.",
     _sheet("sloped", "deep", "average", "heavy", "average", "short", "average"), None),
    ("bench-108: the waist's 'thick' is not the sheet's 'heavy'; the feet are a unit",
     "He is a stocky man, standing five feet eight inches with heavy, broad shoulders and a thick waist.",
     _sheet("broad", "barrel", "average", "heavy", "wide", "proportionate", "average"),
     "He is a stocky man, standing five feet eight inches with heavy, broad shoulders and a heavy waist."),
    ("bench-124: 'thin' is the ARMS' word, moved onto the waist",
     "He has massive, wide shoulders that taper sharply down to a thin waist and narrow hips.",
     _sheet("massive", "average", "thin", "narrow", "narrow", "short", "average"),
     "He has massive, wide shoulders that taper sharply down to a narrow waist and narrow hips."),
    ("bench-124: 'wide and heavy' are no shoulders' words; it stands",
     "His shoulders are wide and heavy against his thin arms and narrow hips.",
     _sheet("massive", "average", "thin", "narrow", "narrow", "short", "average"), None),
    ("bench-141: 'heavy' is the waist's word, moved onto the shoulders; 'wide waist' stands",
     "She is stocky-built, standing 161 cm with thick arms, heavy shoulders, and a wide waist.",
     _sheet("average", "barrel", "thick", "heavy", "narrow", "proportionate", "small"),
     "She is stocky-built, standing 161 cm with thick arms, average shoulders, and a wide waist."),
    ("bench-54: the incident, on a real soul (narrow waist moved onto the hips)",
     "He is slight of build, standing short with narrow hips and a narrow waist, though his shoulders are broad.",
     _sheet("broad", "average", "average", "narrow", "average", "proportionate", "average"),
     "He is slight of build, standing short with average hips and a narrow waist, though his shoulders are broad."),
    ("bench-89: 'slight' is no shoulders' word; it agrees with narrow",
     "Her shoulders are slight, her arms thin, and her waist is narrow above proportionate legs and hips.",
     _sheet("narrow", "deep", "thin", "narrow", "narrow", "proportionate", "average"), None),
    ("bench-89: 'hips slight' stands",
     "Her waist is narrow, her hips slight, and her legs are proportionate to her slight frame.",
     _sheet("narrow", "deep", "thin", "narrow", "narrow", "proportionate", "average"), None),
    ("bench-39: the waist is average on the sheet",
     "Her arms are thin, and her waist is narrow, leading down to wide hips and short legs.",
     _sheet("sloped", "flat", "thin", "average", "wide", "short", "average"),
     "Her arms are thin, and her waist is average, leading down to wide hips and short legs."),
    ("bench-131: the hips are average; the legs' 'long, slender' stay",
     "She is slight of build, standing a short height with narrow hips and long, slender legs.",
     _sheet("average", "average", "thick", "narrow", "average", "long", "small"),
     "She is slight of build, standing a short height with average hips and long, slender legs."),
    ("bench-22: 'wide shoulders' for broad ones stands",
     "He is broad-built with wide shoulders and brawny arms, standing at a medium height.",
     _sheet("broad", "deep", "brawny", "average", "average", "short", "large"), None),
    ("bench-34: the arms are sinewy on the sheet",
     "His eyes are round and hazel, and his arms are thin but corded with muscle.",
     _sheet("average", "deep", "sinewy", "trim", "narrow", "proportionate", "large"),
     "His eyes are round and hazel, and his arms are sinewy but corded with muscle."),
    ("bench-51: the hips are wide on the sheet; 'short, sturdy legs' agree",
     "Her shoulders are broad for her height, leading down to narrow hips and short, sturdy legs.",
     _sheet("broad", "flat", "sinewy", "average", "wide", "short", "average"),
     "Her shoulders are broad for her height, leading down to wide hips and short, sturdy legs."),
    ("bench-136: the shoulders are average; 'five feet seven inches' is a unit",
     "He is a slight man, standing five feet seven inches with narrow shoulders and a slim waist.",
     _sheet("average", "flat", "sinewy", "narrow", "wide", "long", "large"),
     "He is a slight man, standing five feet seven inches with average shoulders and a slim waist."),
    ("bench-3: prose that says the sheet, two sentences",
     "She has average shoulders, thin arms, and a thick waist. Her hips are wide, and her legs are "
     "proportionate to her 163 cm height and 72 kg weight.",
     _sheet("average", "average", "thin", "thick", "wide", "proportionate", "average"), None),
]


def check_real_sentences():
    check("there are at least a dozen real sentences pinned", len(REAL) >= 12)
    for name, text, sh, want in REAL:
        out, fixes = fix(text, sh)
        want = text if want is None else want
        check(f"real: {name}", out == want and (fixes == []) == (want == text), repr((out, fixes)))
        again, more = fix(out, sh)
        check(f"real: idempotent: {name[:40]}", again == out and more == [], repr(again))
        bad = corrupting(text, out, sh)
        check(f"real: not corrupting (oracle): {name[:40]}", not bad, repr(bad))


# ---------------------------------------------------------------------------
# THE ORACLE - "is this rewrite a corruption?", written from the DEFINITION rather than from the
# guard's tokeniser. Each text is read as words in which every maximal run of scale words joined by
# commas / 'and' is ONE token; the guard only ever swaps words inside runs (and a/an), so the two
# texts line up run for run. For every run whose words changed, the changed words are held to:
#   1. they are said of at least one guarded noun (the noun right after the run, when the change
#      reaches the run's end; the noun right before it past a copula, when it reaches the run's
#      start; plus every noun coordinated with it);
#   2. the words put there ARE the sheet's word for every such noun;
#   3. no old word already held the sheet's word of any such noun;
#   4. no unit ('three feet long'), chest of drawers, coat of arms or hair length was touched;
#   5. a chain of several old words ran only over what the noun owns (its last word is followed by
#      the noun or ends the clause; its first word does not follow a copula or a bare noun);
#   6. a length word was never taken off a part that is not the legs.
# ---------------------------------------------------------------------------
_NOUNS = set(GUARDED)
_VOCAB = set(ph._PROSE_SCALE_WORDS)
_COPULA = {"is", "are", "was", "were"}
_DETS = {"his", "her", "their", "its", "the", "a", "an"}
_INTRO = {"a", "an", "the", "his", "her", "their", "its", "with", "and", "but", "or", "of", "in",
          "on", "at", "by", "for", "from", "to", "than", "like", "as", "has", "have", "had",
          "having", "very", "quite", "rather", "somewhat", "most", "more"}
_NUMW = {"one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
         "twelve", "twenty", "thirty", "forty", "fifty", "hundred", "dozen", "half", "few",
         "several", "many", "some", "another"}
_HAIR = {"hair", "braid", "braids", "plait", "plaits", "tresses", "locks", "ponytail", "mane"}
_TERM = set(",.;:!?)") | {"and", "but", "with"}


def _words(text):
    return re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*|\d+|[^\w\s]", text.lower())


def _collapse(text):
    """The words, each maximal run of scale words as one ('RUN', (w1, w2, ...)) token."""
    w, out, i = _words(text), [], 0
    while i < len(w):
        if w[i] not in _VOCAB:
            out.append(w[i])
            i += 1
            continue
        run, j = [w[i]], i + 1
        while True:
            k = j
            if k < len(w) and w[k] == ",":
                k += 1
                if k < len(w) and w[k] == "and":
                    k += 1
            elif k < len(w) and w[k] == "and":
                k += 1
            else:
                break
            if k < len(w) and w[k] in _VOCAB:
                run.append(w[k])
                j = k + 1
            else:
                break
        out.append(("RUN", tuple(run)))
        i = j
    return out


def _is_run(t):
    return isinstance(t, tuple)


def _group_left(a, k):
    out = [k]
    while True:
        j = out[0] - 1
        det = j >= 0 and a[j] in _DETS
        if det:
            j -= 1
        seps = 0
        while j >= 0 and a[j] in ("and", ",") and seps < 2:
            j -= 1
            seps += 1
        if det and seps == 2:
            return out  # ', and his arms are thin' opens a clause, it does not extend a list
        if seps and j >= 0 and a[j] in _NOUNS:
            out.insert(0, j)
        else:
            return out


def _group_right(a, k):
    out = [k]
    while True:
        j = out[-1] + 1
        seps = 0
        while j < len(a) and a[j] in ("and", ",") and seps < 2:
            j += 1
            seps += 1
        if seps and j < len(a) and a[j] in _NOUNS:
            out.append(j)
        else:
            return out


def _run_block(ow, nw):
    """(p1, p2, q1, q2): the words of run `ow` that became `nw[q1:q2]`, once the words the two runs
    share at the front and at the back are set aside. The guard puts ONE word over a stretch of the
    run, so the split that leaves a single new word is the one taken (a diff library would pair a
    kept word with an equal one from the other side and blame the wrong noun)."""
    m = min(len(ow), len(nw))
    best = None
    for prefix_first in (True, False):
        p = s = 0
        if prefix_first:
            while p < m and ow[p] == nw[p]:
                p += 1
            while s < m - p and ow[-1 - s] == nw[-1 - s]:
                s += 1
        else:
            while s < m and ow[-1 - s] == nw[-1 - s]:
                s += 1
            while p < m - s and ow[p] == nw[p]:
                p += 1
        cand = (p, len(ow) - s, p, len(nw) - s)
        best = best or cand
        if cand[3] - cand[2] == 1:
            return cand
    return best


def corrupting(text, out, sheet):
    """[] if `out` is a sound rewrite of `text` against `sheet`, else the reasons."""
    if text == out:
        return []
    a, b = _collapse(text), _collapse(out)
    if len(a) != len(b):
        return [f"the rewrite changed the text's structure ({len(a)} -> {len(b)} tokens)"]
    why = []
    for k, (x, y) in enumerate(zip(a, b)):
        if x == y:
            continue
        if not (_is_run(x) and _is_run(y)):
            if not (x in ("a", "an") and y in ("a", "an")):
                why.append(f"a word that is no scale word changed: {x!r} -> {y!r}")
            continue
        ow, nw = list(x[1]), list(y[1])
        for p1, p2, q1, q2 in [_run_block(ow, nw)]:
            old, new = ow[p1:p2], nw[q1:q2]
            starts, ends = p1 == 0, p2 == len(ow)
            nouns, attr = set(), False
            if ends and k + 1 < len(a) and a[k + 1] in _NOUNS:
                nouns.update(_group_right(a, k + 1))
                attr = True
            pk = k - 1
            if pk >= 0 and a[pk] in _COPULA:
                pk -= 1
            if starts and pk >= 0 and a[pk] in _NOUNS:
                nouns.update(_group_left(a, pk))
            if not nouns:
                why.append(f"unattached rewrite {old}->{new}")
                continue
            for n in sorted(nouns):
                noun, want = a[n], sheet.get(a[n])
                if len(new) != 1 or new[0] != want:
                    why.append(f"put {new} on {noun}, the sheet says {want}")
                if want in old:
                    why.append(f"changed {noun}: {old} already held the sheet's {want}")
                if noun != "legs" and any(w in ("long", "short") for w in old):
                    why.append(f"took a length word {old} off {noun}")
                if noun == "feet" and n > 0 and not _is_run(a[n - 1]) and (
                        a[n - 1].isdigit() or a[n - 1] in _NUMW):
                    why.append("touched a unit 'feet'")
                if noun == "chest" and n + 1 < len(a) and a[n + 1] == "of":
                    why.append("touched a chest of ...")
                if noun == "arms" and n > 0 and a[n - 1] == "of":
                    why.append("touched a coat of arms")
                if noun in ("waist", "shoulders"):
                    j = n - 1
                    while j >= 0 and a[j] == ",":
                        j -= 1
                    if j >= 0 and a[j] in _HAIR:
                        why.append("touched the hair's length")
            if len(old) > 1:
                if attr and starts:
                    before = k - 1
                    if before >= 0 and not _is_run(a[before]) and (
                            a[before] in _COPULA
                            or (a[before] not in _INTRO and a[before] not in _TERM)):
                        why.append(f"chain {old} runs back over what {a[before]!r} owns")
                elif (not attr and ends and k + 1 < len(a)
                      and (_is_run(a[k + 1]) or a[k + 1] not in _TERM)):
                    why.append(f"chain {old} swallows the word before {a[k + 1]!r}")
    return why


def check_oracle_itself():
    """The oracle must catch every corruption the old guard made, or the zero below is worthless."""
    sh = dict(BASE, legs="short")
    bad = [
        ("Her hips and legs are average, though her legs are short.",
         "Her hips and legs are short, though her legs are short.", sh),
        ("His neck thick, broad shoulders roll.", "His neck average shoulders roll.", BASE),
        ("His shoulders are broad, heavy boots on his feet.",
         "His shoulders are average boots on his feet.", BASE),
        ("Her hips wide, thick thighs beneath her skirt.",
         "Her hips narrow thighs beneath her skirt.", dict(BASE, hips="narrow")),
        ("Her build is lean, long legs.", "Her build is proportionate legs.", BASE),
        ("Her braid hangs nearly three feet long.", "Her braid hangs nearly three feet average.", BASE),
        ("He has long arms and large hands.", "He has sinewy arms and large hands.", BASE),
        ("Her hair, waist long and braided, is black.", "Her hair, waist trim and braided, is black.", BASE),
        ("Her arms and legs are thin.", "Her arms and legs are long.", dict(BASE, arms="thin", legs="long")),
    ]
    for old, new, s in bad:
        check(f"oracle flags: {new[:48]!r}", bool(corrupting(old, new, s)))
    good = [
        ("He has narrow hips and proportionate legs.", "He has average hips and proportionate legs.",
         LORD),
        ("She has a trim waist.", "She has an average waist.", dict(BASE, waist="average")),
        ("Her hips are narrow and her legs are proportionate.",
         "Her hips are average and her legs are proportionate.", LORD),
        ("Her waist and hips are wide.", "Her waist and hips are average.", dict(BASE, waist="average")),
    ]
    for old, new, s in good:
        check(f"oracle passes: {new[:48]!r}", not corrupting(old, new, s), repr(corrupting(old, new, s)))


# ---------------------------------------------------------------------------
# THE RECORDED CORPUS - every real description the prose bench captured (327 distinct, 2026-09-29)
# ---------------------------------------------------------------------------
def _corpus():
    """[(cid, description, sheet)] from prosebench_*.jsonl; [] where the files are not on this machine."""
    dirs = [os.environ.get("SOVEREIGN_PROSEBENCH_DIR"), "C:/Users/afoot/.claude/jobs/fa7e863d/tmp"]
    rows, seen = [], set()
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for fp in sorted(glob.glob(os.path.join(d, "prosebench_*.jsonl"))):
            with open(fp, encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                        if r.get("type") != "result" or not r.get("json_ok"):
                            continue
                        try:
                            desc = json.loads(r["raw"]).get("physical_description") or ""
                        except Exception:  # noqa: BLE001
                            desc = r.get("desc") or ""
                        sh = r["sheet"]
                        if isinstance(sh, str):
                            try:
                                sh = ast.literal_eval(sh)
                            except Exception:  # noqa: BLE001
                                sh = json.loads(sh)
                        if desc and desc not in seen and isinstance(sh, dict):
                            seen.add(desc)
                            rows.append((r.get("cid"), desc, sh))
                    except Exception:  # noqa: BLE001 - a malformed line is not the probe's business
                        continue
        if rows:
            break
    return rows


def check_recorded_corpus():
    rows = _corpus()
    if not rows:
        print("note: the recorded prose-bench corpus is not on this machine; the sixteen embedded "
              "real sentences above carry the regression")
        return
    changed = corrupt = fires = not_idem = 0
    bad = []
    for cid, desc, sh in rows:
        out, fixes = fix(desc, sh)
        if out == desc:
            continue
        changed += 1
        fires += len(fixes)
        why = corrupting(desc, out, sh)
        if why:
            corrupt += 1
            bad.append((cid, why))
        if fix(out, sh)[0] != out:
            not_idem += 1
    print(f"corpus: {len(rows)} distinct real descriptions, {changed} changed "
          f"({fires} corrections fired), {corrupt} corrupting, {not_idem} not idempotent")
    check("the recorded corpus is real and sizeable", len(rows) >= 100, str(len(rows)))
    check("recorded corpus: ZERO corrupting rewrites", corrupt == 0, repr(bad[:3]))
    check("recorded corpus: every rewrite is idempotent", not_idem == 0, str(not_idem))
    check("recorded corpus: the guard still fires on real moved words", fires >= 10, str(fires))


# ---------------------------------------------------------------------------
# THE SWEEPS - a TRUE sentence is never touched, on ANY sheet
# ---------------------------------------------------------------------------
def _a(w):
    return f"{ph._an(w)} {w}"


def _true_sentences(sh, coordinated=True):
    """Sentences that say the sheet's OWN words about its parts, in the shapes the model writes."""
    s, c, a, w, h, l, f = (sh[k] for k in GUARDED)
    out = [
        f"She has {s} shoulders, {a} arms and {_a(w)} waist, with {h} hips and {l} legs.",
        f"Her shoulders are {s}, her arms {a}, her waist {w}, her hips {h}, and her legs are {l}.",
        f"Shoulders {s}, arms {a}, waist {w}, hips {h}, legs {l}, feet {f}.",
        f"He is lean-built, standing 169 cm with {h} hips and {l} legs, {_a(c)} chest and {f} feet.",
        f"He stands six feet tall, with {l}, lean legs and {s}, {s} shoulders.",
        f"His {s} shoulders are {s} for his height and his waist is {w} above {h} hips.",
        f"Her legs are {l}, and her feet {f}; her braid hangs three feet long, waist long and braided.",
        f"Broad-shouldered, {s}-looking, with {_a(c)} chest, {_a(w)} waist and {h} hips.",
        f"A {l} man with {a} arms, whose hair falls to his waist; {h} hips and {f} feet.",
        f"Long hair falling to her waist, {s} shoulders and {_a(c)} chest.",
        f"With heavy boots on his {f} feet and {a} arms, {w} waist.",
        f"His neck thick, {s} shoulders roll; his build is lean, {l} legs and {h} hips.",
    ]
    if coordinated:
        # every pair of parts, said with a word that is one of the sheet's for the pair
        for (n1, w1), (n2, w2) in itertools.combinations(zip(GUARDED, (s, c, a, w, h, l, f)), 2):
            out.append(f"Her {n1} and {n2} are {w1}.")
            out.append(f"Her {n1} and {n2} are {w2}.")
            out.append(f"She has {w1} {n1} and {n2}.")
    return out


def _sheets():
    scales = [ph.ORDINAL_SCALES[k] for k in GUARDED]
    for combo in itertools.product(*scales):
        yield dict(zip(GUARDED, combo))


def check_true_sentences_sweep():
    n_sheets = n_sent = 0
    bad = []
    for i, sh in enumerate(_sheets()):
        n_sheets += 1
        # the twelve list/clause shapes on EVERY sheet; the 63 coordinated-pair shapes on every 9th
        for t in _true_sentences(sh, coordinated=(i % 9 == 0)):
            n_sent += 1
            out, fixes = fix(t, sh)
            if out != t or fixes:
                bad.append((t, out, sh))
    print(f"sweep: {n_sheets} sheets, {n_sent} true sentences")
    check("a true sentence is a no-op on every sheet", not bad, repr(bad[:2]))
    check("...and the sweep covered every sheet the scales allow", n_sheets == 13500, str(n_sheets))


def check_wrong_sentences_sweep():
    """The other half: a wrong word on ONE noun is still corrected, on a spread of sheets, in the
    attributive and the predicative shape - the guard has not been made toothless."""
    sheets = list(_sheets())[::23]
    total = fixed_ok = 0
    bad = []
    for sh in sheets:
        for f in GUARDED:
            for wrong in ph.ORDINAL_SCALES[f]:
                if wrong == sh[f]:
                    continue
                for tmpl, want in ((f"She has {_a(wrong)} {f}.", f"She has {_a(sh[f])} {f}."),
                                   (f"Her {f} is {wrong}, and that is all.",
                                    f"Her {f} is {sh[f]}, and that is all.")):
                    total += 1
                    out, _fx = fix(tmpl, sh)
                    if out == want:
                        fixed_ok += 1
                    else:
                        bad.append((tmpl, out, want))
    print(f"sweep: {len(sheets)} sheets, {total} wrong-word sentences, {fixed_ok} corrected")
    check("a wrong word on one noun is corrected on every sampled sheet", not bad, repr(bad[:3]))


def check_fuzz():
    """Random word salad: nothing raises (the private core, so the public guard's own net cannot hide
    it), every rewrite is idempotent, and only guarded runs change (the rest of the text is byte-equal)."""
    rng = random.Random(1066)
    nouns = list(GUARDED) + ["hands", "neck", "eyes", "hair", "face", "thighs", "boots"]
    words = sorted(set(ph._PROSE_SCALE_WORDS) | {"slender", "strong", "tall", "sturdy"})
    func = ["with", "and", "and", ",", ",", "her", "his", "a", "an", "is", "are", "of", "the",
            "has", "to", "but", "three", "six", "cm", "long", "short", "."]
    raised = not_idem = broken = 0
    first = None
    for _ in range(6000):
        toks = []
        for _i in range(rng.randint(3, 14)):
            r = rng.random()
            toks.append(rng.choice(nouns) if r < 0.28 else rng.choice(words) if r < 0.62
                        else rng.choice(func))
        text = ""
        for t in toks:
            text += t if t in (",", ".") else (" " if text else "") + t
        sh = {k: rng.choice(ph.ORDINAL_SCALES[k]) for k in GUARDED}
        try:
            ph._reconcile_prose(text, sh)
        except Exception as exc:  # noqa: BLE001
            raised += 1
            first = first or (text, repr(exc))
            continue
        out, fixes = fix(text, sh)
        if out == text:
            continue
        if fix(out, sh)[0] != out:
            not_idem += 1
            first = first or (text, out)
        # the guard only swaps scale words and articles: the non-scale words, in order, are unchanged
        keep = lambda s: [w for w in _words(s)  # noqa: E731
                          if w not in ph._P_VOCAB and w not in ("a", "an", "and", ",")]
        if keep(text) != keep(out):
            broken += 1
            first = first or (text, out)
    check("fuzz: the guard core never raises on word salad", raised == 0, repr(first))
    check("fuzz: every rewrite is idempotent", not_idem == 0, repr(first))
    check("fuzz: a rewrite only ever swaps scale words and articles", broken == 0, repr(first))


def _grammar_sentence(rng):
    """A sentence built from the shapes the model writes: attributive runs, verbless and copular
    predicates, coordinated nouns, neighbours that are not body parts (neck, thighs, boots), units and
    the hair. Sheets are random, so most sentences are WRONG somewhere; the oracle judges the repair."""
    scale = ph.ORDINAL_SCALES
    alladj = sorted({w for f in GUARDED for w in scale[f]})
    other_noun = ["neck", "hands", "thighs", "face", "boots", "fingers", "eyes", "back", "jaw"]
    other_adj = ["slender", "strong", "sturdy", "tall", "pale", "corded", "lean", "stocky", "slight",
                 "full", "round", "soft"]

    def adj(f=None):
        r = rng.random()
        if f and r < 0.55:
            return rng.choice(scale[f])
        return rng.choice(alladj) if r < 0.85 else rng.choice(other_adj)

    def run(f):
        ws = [adj(f) for _ in range(rng.choice([1, 1, 1, 2, 2, 3]))]
        if len(ws) == 1:
            return ws[0]
        return ", ".join(ws[:-1]) + rng.choice([" and ", ", "]) + ws[-1]

    def np_attr():
        f = rng.choice(GUARDED)
        art = rng.choice(["", "a ", "her ", "his ", "the "])
        if rng.random() < 0.9:
            return f"{art}{run(f)} {f}"
        return f"{run(f)} {f} and {rng.choice(GUARDED)}"

    def clause():
        kind, f = rng.randrange(9), rng.choice(GUARDED)
        poss = rng.choice(["her", "his", "their"])
        cop = rng.choice(["is", "are"])
        if kind == 0:
            return f"{poss} {f} {cop} {run(f)}"
        if kind == 1:
            return f"{poss} {f} {run(f)}"
        if kind == 2:
            return f"{poss} {f} and {rng.choice(GUARDED)} are {run(f)}"
        if kind == 3:
            return f"with {np_attr()} and {np_attr()}"
        if kind == 4:
            return f"{poss} {rng.choice(other_noun)} {run(f)}, {run(f)} {f}"
        if kind == 5:
            return (f"{poss} {f} {cop} {run(f)}, {adj()} {rng.choice(other_noun)} on "
                    f"{poss} {rng.choice(GUARDED)}")
        if kind == 6:
            return f"{poss} build is {rng.choice(other_adj + alladj)}, {run(f)} {f}"
        if kind == 7:
            return (f"standing {rng.choice(['six', 'five', 'three', '5'])} feet "
                    f"{rng.choice(['tall', 'long', 'seven inches'])} with {np_attr()}")
        return (f"{poss} hair, {rng.choice(['waist', 'shoulder'])} {rng.choice(['long', 'short'])} "
                f"and braided, falls past {poss} {run(f)} {f}")

    s = rng.choice([", ", ", and ", "; ", ". "]).join(clause() for _ in range(rng.randint(1, 3)))
    return s[0].upper() + s[1:] + "."


def check_grammar_fuzz():
    """4000 sentences in the model's own shapes against random sheets: every rewrite is idempotent and
    the oracle finds no corruption (deterministic seed; 30000-sentence runs of the same generator on
    three other seeds gave the same: only diff-alignment artefacts, no real corruption)."""
    rng = random.Random(3)
    changed = not_idem = 0
    bad = []
    for _ in range(4000):
        text = _grammar_sentence(rng)
        sh = {f: rng.choice(ph.ORDINAL_SCALES[f]) for f in GUARDED}
        out, _fixes = fix(text, sh)
        if out == text:
            continue
        changed += 1
        if fix(out, sh)[0] != out:
            not_idem += 1
        why = corrupting(text, out, sh)
        if why:
            bad.append((text, out, why))
    print(f"grammar fuzz: 4000 sentences, {changed} rewritten, {len(bad)} flagged, {not_idem} not idempotent")
    check("grammar fuzz: rewrites happen (the fuzz is not vacuous)", changed > 1000, str(changed))
    check("grammar fuzz: every rewrite is idempotent", not_idem == 0, str(not_idem))
    check("grammar fuzz: the oracle finds no corrupting rewrite", not bad, repr(bad[:2]))


def check_gen_hook():
    """World-gen's _apply_enrichment runs the guard on every soul it writes
    (the whole-soul path and the individual retries both call it)."""
    from db import population_engine as pe
    soul = types.SimpleNamespace(
        id="probe-aethelstan", name="Aethelstan", age=30, gender="Male",
        physique=json.dumps(LORD), hidden_traits=[], secret_religion_id=None,
        secret_partner=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pe._apply_enrichment(soul, {"physical_description": AETHELSTAN, "goals": [],
                                    "secret": "", "voice_profile": ""})
    check("_apply_enrichment writes the corrected description",
          soul.physical_description
          == "He is lean-built, standing 169 cm with average hips and proportionate legs.",
          repr(soul.physical_description))
    lines = [ln for ln in buf.getvalue().splitlines() if "physical_description for Aethelstan" in ln]
    check("...and logs one line for the corrected soul", len(lines) == 1, buf.getvalue()[-400:])
    ok = types.SimpleNamespace(
        id="probe-ok", name="Okay", age=30, gender="Male", physique=json.dumps(LORD),
        hidden_traits=[], secret_religion_id=None, secret_partner=None)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        pe._apply_enrichment(ok, {"physical_description": "A narrow waist and average hips."})
    check("_apply_enrichment leaves matching prose alone, silently",
          ok.physical_description == "A narrow waist and average hips."
          and "physical_description for" not in buf.getvalue(), buf.getvalue()[-400:])
    bare = types.SimpleNamespace(id="probe-bare", name="Bare", age=30, gender="Male",
                                 hidden_traits=[], secret_religion_id=None, secret_partner=None)
    pe._apply_enrichment(bare, {"physical_description": "Narrow hips."})
    check("_apply_enrichment on a soul with no sheet keeps the prose",
          bare.physical_description == "Narrow hips.", repr(bare.physical_description))


def main():
    check_incident()
    check_noops()
    check_shapes()
    check_reviewer_cases()
    check_oracle_itself()
    check_real_sentences()
    check_recorded_corpus()
    check_true_sentences_sweep()
    check_wrong_sentences_sweep()
    check_fuzz()
    check_grammar_fuzz()
    check_gen_hook()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
