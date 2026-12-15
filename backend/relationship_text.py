"""
Player-facing relationship language — one voice for the dossier and the intro.

Turns the four directed feeling scores (opinion / trust / fear / attraction,
each -100..100) into short second-person phrases like "Warm toward you" or
"Wary of you". This is the UI/narration vocabulary — deliberately richer than a
single opinion headline — so a character you know well reads as a real person,
not a flat "Indifferent to you".

It ONLY ever describes the NPC -> player direction ("their regard for you").
The player's own feelings toward others are never rendered here.

Band thresholds mirror the LLM-prompt vocabulary in main.py (approx_opinion /
approx_trust / approx_fear / approx_attraction) so the words the dossier shows
and the words the AI reasons with agree.
"""
import hashlib

# --- The bands themselves ---------------------------------------------------
# Every threshold below was a literal inside the chip functions until the
# third-person worder (regard_words_third, used by the memory writer's bond
# block) needed the SAME bands. Two copies of a band drift; a memory that says
# a wife trusts her husband completely, sat under a dossier bar that says she
# merely trusts him, is the exact defect this whole pass exists to end. So the
# numbers live here once and both voices read them.
_OPINION_DESPISES = -80
_OPINION_DISLIKES = -40
_OPINION_COOL = -10
_OPINION_INDIFFERENT = 9
_OPINION_WARM = 39
_OPINION_FOND = 79

_TRUST_DEEP_DISTRUST = -60
_TRUST_WARY = -20
_TRUST_NEUTRAL = 19
_TRUST_PLAIN = 59

_FEAR_NONE = 19
_FEAR_INTIMIDATED = 59

_ATTRACT_NONE = 19
_ATTRACT_DRAWN = 59
_ATTRACT_TAKEN = 99

_ESTEEM_ALL = 40
_ESTEEM_WELL = 15
_ESTEEM_CONTEMPT = -40
_ESTEEM_WANTING = -15


def _opinion_chip(v):
    if v <= _OPINION_DESPISES:
        return "Despises you"
    if v <= _OPINION_DISLIKES:
        return "Dislikes you"
    if v <= _OPINION_COOL:
        return "Cool toward you"
    if v <= _OPINION_INDIFFERENT:
        return "Indifferent to you"
    if v <= _OPINION_WARM:
        return "Warmly disposed toward you"
    if v <= _OPINION_FOND:
        return "Fond of you"
    return "Devoted to you"


def _trust_chip(v):
    if v <= _TRUST_DEEP_DISTRUST:
        return "Deeply distrusts you"
    if v <= _TRUST_WARY:
        return "Wary of trusting you"
    if v <= _TRUST_NEUTRAL:
        return None  # neutral — not worth a chip
    if v <= _TRUST_PLAIN:
        return "Trusts you"
    return "Trusts you completely"


def _fear_chip(v):
    # Boldness/indifference isn't a feeling worth surfacing; fear is.
    if v <= _FEAR_NONE:
        return None
    if v <= _FEAR_INTIMIDATED:
        return "Intimidated by you"
    return "Fears you"


# Revulsion needs a REASON. A low attraction score on its own is not disgust —
# it is the absence of a pull, which is the ordinary condition between almost
# any two people: a loyal knight, a devoted mother, a friend who simply does not
# see you that way. Calling them "repelled by you" libels them. So the cold end
# of the track only speaks of revulsion when their OPINION is cold as well; a
# soul who even mildly likes you is merely not drawn to you. This is why blood
# kin needed no exemption of their own in the end: a mother sits at the bottom
# of the attraction track by the incest penalty, but her opinion is warm, so she
# reads as feeling no such pull — while a brother who genuinely hates you is
# still, correctly, repelled.
_REPELLED_ATTRACTION = -60  # the cold end of the attraction track...
_REPELLED_OPINION = -10     # ...and no warmer than "Cool toward you" alongside it


def _attraction_chip(v, blood_kin=False, opinion=0):
    """The ONE attraction worder — chips (intro) and bars (dossier) both come
    through here, so the two surfaces can never call the same heart by two
    different names. (They once did: the intro said "Repelled" on the score
    alone while the dossier demanded the grudge as well.)"""
    if blood_kin:
        return None  # never romance blood kin (the intro stays chaste)
    if v <= _ATTRACT_NONE:
        # Cool/neutral — no chip; revulsion only with the grudge to back it.
        if v <= _REPELLED_ATTRACTION and opinion <= _REPELLED_OPINION:
            return "Repelled by you"
        return None
    if v <= _ATTRACT_DRAWN:
        return "Drawn to you"
    if v <= _ATTRACT_TAKEN:
        return "Taken with you"
    return "Infatuated with you"


def regard_chips(scores, close, blood_kin=False):
    """NPC -> player regard as a list of short chips.

    close=True (family / court / council / trusted / bonded) -> the full,
    multi-dimensional read across every non-neutral feeling. close=False (a mere
    acquaintance) -> a single vague line, because you can only read the broad
    weather of it.
    """
    scores = scores or {}
    op = int(scores.get("opinion", 0) or 0)
    tr = int(scores.get("trust", 0) or 0)
    fr = int(scores.get("fear", 0) or 0)
    at = int(scores.get("attraction", 0) or 0)

    if not close:
        if op >= 25:
            return ["Seems well-disposed toward you"]
        if op <= -25:
            return ["Seems to bear you some grudge"]
        return ["Seems indifferent toward you"]

    # Opinion always leads for someone you know; the rest join if they're real.
    chips = [_opinion_chip(op)]
    for chip in (_trust_chip(tr), _fear_chip(fr),
                 _attraction_chip(at, blood_kin, opinion=op)):
        if chip:
            chips.append(chip)
    return chips


# --- Dossier feeling BARS: a fuzzy region, never a number -----------------
#
# The dossier shows each of the four feelings (opinion / trust / fear /
# attraction) as a BAND on a track — "somewhere in this region", not a point.
# The band's centre is snapped to a coarse grid and its width grows as your
# familiarity drops, so a confidant reads as a tight zone and an acquaintance
# as a wide haze. The raw -100..100 score is blurred into a coarse [lo, hi]
# HERE, server-side, and never leaves this process: the client only ever sees
# the already-blurred band, so there is nothing precise to reverse-read.

_KNOWN_HALF = 0.09       # confidant: band ~36 pts wide (tight)
_ACQUAINT_HALF = 0.20    # acquaintance: band ~80 pts wide (a broad haze)


def _offset_frac(seed):
    """Where inside the band the TRUE value sits, as a fraction in [0.2, 0.8].

    Derived from a stable hash of (character, feeling), so it is NOT the midpoint
    (a player can't just read the centre) and does NOT jitter between viewings
    (re-opening the dossier can't average the offset away and recover the score).
    """
    h = hashlib.md5(seed.encode("utf-8")).digest()
    return 0.2 + 0.6 * (h[0] / 255.0)


def _track_band(v, half, seed):
    """A blurred [lo, hi] band on a 0..1 track for one -100..100 feeling.

    The true value is placed OFF-centre inside a fixed-width band by a hidden,
    stable amount, so the band tells you "somewhere in here" without the midpoint
    ever handing over the exact figure.
    """
    t = (max(-100, min(100, int(v))) + 100) / 200.0
    width = 2 * half
    frac = _offset_frac(seed)
    lo = t - frac * width
    hi = t + (1.0 - frac) * width
    # Slide (never squash) the band back onto the 0..1 track: keep its width, and
    # keep the true value inside it, so extremes read as "pinned to the end".
    if lo < 0.0:
        hi -= lo
        lo = 0.0
    if hi > 1.0:
        lo -= (hi - 1.0)
        hi = 1.0
    return {"lo": round(max(0.0, lo), 3), "hi": round(min(1.0, hi), 3)}


def _opinion_word(v):
    return _opinion_chip(v)  # already returns a phrase for every band, neutral too


def _trust_word(v):
    return _trust_chip(v) or "Neither trusts nor distrusts you"


def _fear_word(v):
    return _fear_chip(v) or "At ease around you"


def _attraction_word(v, blood_kin=False, opinion=0):
    # The dossier SHOWS kin their attraction row (the score already carries the
    # incest penalty), so the chip is asked without the kin veto — only the
    # "no pull" wording still names the natural order for kin.
    chip = _attraction_chip(v, opinion=opinion)
    if chip:
        return chip  # Drawn to / Taken with / Infatuated — or Repelled, grudge-backed
    # "No SUCH pull" for kin: it names the reason as the natural order rather
    # than a verdict on your face.
    return "Feels no such pull toward you" if blood_kin else "Feels no pull toward you"


# Esteem (soul M3): the moral read — do you measure up to what THEY admire?
# The envy branch (reproach) reads COLD rather than merely low: "cannot
# forgive you" is a different feeling from "finds you wanting", and it is
# the one the player most needs to be able to read on a face. Its twin, the
# admiration flag (esteem-flags, 10-20), is the same shortfall taken
# graciously: you are what they wish they were. The flags outrank the number.
def _esteem_word(v, reproach=False, admires=False):
    if reproach:
        return "Cannot forgive you for being what they are not"
    if admires:
        return "Looks up to you as all they wish they were"
    if v >= _ESTEEM_ALL:
        return "Holds you as all a person should be"
    if v >= _ESTEEM_WELL:
        return "Thinks well of your measure"
    if v <= _ESTEEM_CONTEMPT:
        return "Holds you beneath contempt"
    if v <= _ESTEEM_WANTING:
        return "Finds you wanting"
    return "Has taken no measure of you yet"


# --- The same bands, told about a third party --------------------------------
# The dossier says "Trusts you completely" to the player's face. A memory
# payload needs the same reading told ABOUT somebody -- "trusts him completely"
# -- because the memory writer hands the LLM a pair's standing and the player
# reads the resulting prose one inch under the very bars these words came from.
# Every threshold is the shared constant above, so the two can never disagree.

def regard_nouns_third(scores, feeler_possessive, target_object,
                       reproach=False, admires=False):
    """One directed regard as NOUN PHRASES, keyed by axis, with every
    NEUTRAL band OMITTED.

    Built for the memory writer's payload, and shaped by two measured
    facts (earth-6, 2026-09-02): the verb phrases regard_words_third
    returns were pasted into the prose as clauses ("I find her wanting,
    but I am at ease with her" in three standings running), and a
    neutral band carries nothing a story can use yet was dutifully
    written every time -- once inverted into "I do not trust him". A noun
    phrase is a subject the model writes TO; an absent key cannot be
    quoted. Same thresholds as the chips, so the bars and the prose
    cannot drift. `feeler_possessive` is the possessive of whoever holds
    the feeling ("her", "my"), `target_object` the object pronoun of whom
    it is for ("me", "him").
    """
    scores = scores or {}
    P, T = feeler_possessive or "their", target_object or "them"
    op = int(scores.get("opinion", 0) or 0)
    tr = int(scores.get("trust", 0) or 0)
    fr = int(scores.get("fear", 0) or 0)
    at = int(scores.get("attraction", 0) or 0)
    es = int(scores.get("esteem", 0) or 0)
    out = {}
    if op <= _OPINION_DESPISES:
        out["opinion"] = f"{P} loathing of {T}"
    elif op <= _OPINION_DISLIKES:
        out["opinion"] = f"{P} dislike of {T}"
    elif op <= _OPINION_COOL:
        out["opinion"] = f"{P} coolness toward {T}"
    elif op <= _OPINION_INDIFFERENT:
        pass
    elif op <= _OPINION_WARM:
        out["opinion"] = f"{P} warmth toward {T}"
    elif op <= _OPINION_FOND:
        out["opinion"] = f"{P} fondness for {T}"
    else:
        out["opinion"] = f"{P} devotion to {T}"
    if tr <= _TRUST_DEEP_DISTRUST:
        out["trust"] = f"{P} deep distrust of {T}"
    elif tr <= _TRUST_WARY:
        out["trust"] = f"{P} wariness of trusting {T}"
    elif tr <= _TRUST_NEUTRAL:
        pass
    elif tr <= _TRUST_PLAIN:
        out["trust"] = f"{P} trust in {T}"
    else:
        out["trust"] = f"{P} whole trust in {T}"
    if fr <= _FEAR_NONE:
        pass
    elif fr <= _FEAR_INTIMIDATED:
        out["fear"] = f"{P} unease before {T}"
    else:
        out["fear"] = f"{P} fear of {T}"
    if at <= _ATTRACT_NONE:
        if at <= _REPELLED_ATTRACTION and op <= _REPELLED_OPINION:
            out["attraction"] = f"{P} revulsion at {T}"
    elif at <= _ATTRACT_DRAWN:
        out["attraction"] = f"{P} eye for {T}"
    elif at <= _ATTRACT_TAKEN:
        out["attraction"] = f"{P} strong pull toward {T}"
    else:
        out["attraction"] = f"{P} infatuation with {T}"
    if reproach:
        out["esteem"] = f"{P} envious grudge against {T}"
    elif admires:
        out["esteem"] = f"{P} admiration for {T}"
    elif es >= _ESTEEM_ALL:
        out["esteem"] = f"{P} high measure of {T}"
    elif es >= _ESTEEM_WELL:
        out["esteem"] = f"{P} good opinion of {T}"
    elif es <= _ESTEEM_CONTEMPT:
        out["esteem"] = f"{P} contempt for {T}"
    elif es <= _ESTEEM_WANTING:
        out["esteem"] = f"{P} low measure of {T}"
    return out


def regard_words_third(scores, pronoun_object="them", reproach=False,
                       admires=False):
    """One directed regard as five present-tense phrases about {o}.

    `scores` is a raw five-key regard dict (familiarity.regard's shape);
    `pronoun_object` is the object pronoun of whoever the feeling is FOR.
    Callers that must not surface an attraction (blood kin with no lover
    edge) drop the key themselves -- this worder has no view on who the pair
    are, only on what the numbers say.
    """
    scores = scores or {}
    o = pronoun_object or "them"
    op = int(scores.get("opinion", 0) or 0)
    tr = int(scores.get("trust", 0) or 0)
    fr = int(scores.get("fear", 0) or 0)
    at = int(scores.get("attraction", 0) or 0)
    es = int(scores.get("esteem", 0) or 0)

    if op <= _OPINION_DESPISES:
        opinion = f"despises {o}"
    elif op <= _OPINION_DISLIKES:
        opinion = f"dislikes {o}"
    elif op <= _OPINION_COOL:
        opinion = f"cool toward {o}"
    elif op <= _OPINION_INDIFFERENT:
        opinion = f"indifferent to {o}"
    elif op <= _OPINION_WARM:
        opinion = f"warmly disposed toward {o}"
    elif op <= _OPINION_FOND:
        opinion = f"fond of {o}"
    else:
        opinion = f"devoted to {o}"

    if tr <= _TRUST_DEEP_DISTRUST:
        trust = f"deeply distrusts {o}"
    elif tr <= _TRUST_WARY:
        trust = f"wary of trusting {o}"
    elif tr <= _TRUST_NEUTRAL:
        trust = f"neither trusts nor distrusts {o}"
    elif tr <= _TRUST_PLAIN:
        trust = f"trusts {o}"
    else:
        trust = f"trusts {o} completely"

    if fr <= _FEAR_NONE:
        fear = f"at ease with {o}"
    elif fr <= _FEAR_INTIMIDATED:
        fear = f"intimidated by {o}"
    else:
        fear = f"fears {o}"

    # Revulsion needs the same grudge behind it that the chips demand, or a
    # devoted mother reads as disgusted by her own son.
    if at <= _ATTRACT_NONE:
        attraction = (f"repelled by {o}"
                      if at <= _REPELLED_ATTRACTION and op <= _REPELLED_OPINION
                      else f"feels no pull toward {o}")
    elif at <= _ATTRACT_DRAWN:
        attraction = f"drawn to {o}"
    elif at <= _ATTRACT_TAKEN:
        attraction = f"taken with {o}"
    else:
        attraction = f"infatuated with {o}"

    if reproach:
        esteem = f"cannot forgive {o} for being what they are not"
    elif admires:
        esteem = f"looks up to {o} as all they wish they were"
    elif es >= _ESTEEM_ALL:
        esteem = f"holds {o} as all a person should be"
    elif es >= _ESTEEM_WELL:
        esteem = f"thinks well of {o}"
    elif es <= _ESTEEM_CONTEMPT:
        esteem = f"holds {o} beneath contempt"
    elif es <= _ESTEEM_WANTING:
        esteem = f"finds {o} wanting"
    else:
        esteem = f"has taken no measure of {o} yet"

    return {"opinion": opinion, "trust": trust, "fear": fear,
            "attraction": attraction, "esteem": esteem}


_FEEL_ROWS = (
    ("opinion", "Opinion", lambda v, kin, op: _opinion_word(v)),
    ("trust", "Trust", lambda v, kin, op: _trust_word(v)),
    ("fear", "Fear", lambda v, kin, op: _fear_word(v)),
    ("attraction", "Attraction", lambda v, kin, op: _attraction_word(v, kin, op)),
    ("esteem", "Esteem", None),  # worded separately — needs the reproach flag
)


def regard_bars(scores, state, blood_kin=False, seed_id="", minor=False):
    """Per-feeling bars for the dossier: [{key,label,state,word,band}, ...].

    state:
      "known"        -> tight band + a specific vibe word (you read them well)
      "acquaintance" -> a WIDE band, no word (you sense only the broad weather)
      "stranger"     -> no band at all; the UI greys the row and invites you to
                        go and meet them for a first impression.

    seed_id (the character's id) fixes the per-feeling off-centre offset, so a
    given person's bars are stable across viewings. Blood kin get the attraction
    row like anyone else — the score already carries the incest penalty, and a
    sibling who is drawn to you is precisely what a lord should be able to read
    on the page. `minor` drops the attraction row outright: romance does not
    exist around the under-16 in either direction (the score is already masked to
    -100 for them), so the row would be a lie with a bar drawn under it. All
    blurring happens here so the exact score never reaches the client.
    """
    scores = scores or {}
    half = _ACQUAINT_HALF if state == "acquaintance" else _KNOWN_HALF
    opinion = int(scores.get("opinion", 0) or 0)
    reproach = bool(scores.get("reproach"))
    admires = bool(scores.get("admires"))
    rows = []
    for key, label, worder in _FEEL_ROWS:
        if key == "attraction" and minor:
            continue
        if state == "stranger":
            rows.append({"key": key, "label": label, "state": "stranger",
                         "word": None, "band": None})
            continue
        v = int(scores.get(key, 0) or 0)
        if key == "esteem":
            word = (_esteem_word(v, reproach, admires) if state == "known"
                    else None)
        else:
            word = worder(v, blood_kin, opinion) if state == "known" else None
        rows.append({
            "key": key, "label": label, "state": state,
            "word": word,
            "band": _track_band(v, half, f"{seed_id}:{key}"),
        })
    return rows


def regard_phrase(scores, blood_kin=False):
    """A single lowercase clause for prose, e.g. "is fond of you and trusts you".

    Used by the new-game intro chronicle. Returns "" when nothing is notable.
    Always uses the full (close) reading — the intro only describes people the
    player already knows well.
    """
    chips = regard_chips(scores, close=True, blood_kin=blood_kin)
    parts = [c[0].lower() + c[1:] for c in chips]
    # Drop a lone bare "indifferent to you" — it adds nothing to prose.
    if parts == ["indifferent to you"]:
        return ""
    if not parts:
        return ""
    # A clause that opens on its own verb takes no "is": the list once held
    # only four, and the chronicle printed "is deeply distrusts you", "is
    # neither trusts nor distrusts you" and "is feels no pull toward you".
    verbed = ["is " + p if not p.startswith((
        "trusts", "fears", "despises", "dislikes", "deeply distrusts",
        "neither trusts", "feels ", "finds ", "holds ", "thinks ", "has ",
        "cannot ")) else p for p in parts]
    if len(verbed) == 1:
        return verbed[0]
    return ", ".join(verbed[:-1]) + " and " + verbed[-1]
