"""Deterministic prose -> act intent (The Stage, M1).

The player's typed words are the controller: `*I sit on the bench*` (or the
bare imperative `sit on the bench`) becomes a real act against the room's
REAL affordances — matched by an anchored verb lexicon + word-overlap object
resolution, never by an LLM. A miss returns None and costs nothing: the line
stays flavor, exactly as it always was. That asymmetry is the contract —
false negatives are free, false positives eat the fiction, so every rule
here leans toward the miss.

Pure functions: no conn, no main import. The prose matcher (match_act) is
gone (nothing called it), so what stays live is the object resolvers
(resolve_asset / resolve_door, read by main.py and parley_turn.py) and the
verb lexicon pose_probe still pins.

Verb rows are added per milestone: postures now; doors, listening and mats
join when their executors land (a matched verb with no executor would be a
lie in gold ink).
"""
import re

# Generic nouns that name a KIND of furnishing rather than a listed name —
# "the seat", "a fire", "the window" — resolved by stance when no name hits.
_GENERIC_KIND = {
    "seat": "seat", "chair": "seat", "bench": "seat", "stool": "seat",
    "bed": "rest", "cot": "rest", "pallet": "rest", "mat": "rest",
    "bedroll": "rest",
    "fire": "warm", "hearth": "warm", "flames": "warm", "brazier": "warm",
    "window": "gaze",
    "candle": "light", "taper": "light", "sconce": "light", "torch": "light",
    "lantern": "light", "lamp": "light", "candles": "light",
    # Room lighting (2026-09-25): the furnisher's new fittings. "Candelabrum"
    # does not contain "candle", so it has to be named in its own right.
    "candelabrum": "light", "candelabra": "light", "rushlight": "light",
    "rushlights": "light",
}

# TENSE AND PERSON ARE NOT THE POINT. The lexicon was written for exactly
# one way of typing an act — first person, present tense, "I stand up" — and
# missed every other way a player actually writes one. From live play: the
# player typed that he STOOD UP, the narration agreed he had, and the server
# left him sitting on the floor, because "stood" is not "stand".
#
# Three shapes were being thrown away, and all three are ordinary:
#   * past tense           — "I stood up", "I sat on the bench", "I knelt"
#   * third-person beats   — "*Owen stands*", "*stands and crosses to the
#                             window*" (the game's OWN narration convention
#                             is third person, so players mirror it)
#   * a trailing clause    — "I stand up and walk to the door"
#
# The contract at the top of this file is unchanged and every row below
# still honours it — these are more spellings of the same verbs, not looser
# verbs. Where a wider form would drag in an idiom ("I stand by my word",
# "I lay out the mat", "I bow out") the row keeps a lookahead to refuse it.
_VERB_ROWS = [
    (re.compile(r"^(?:sits?|sat|seats? (?:my|him|her|them)self"
                r"|seated (?:my|him|her|them)self|settles?|settled"
                r"|perch(?:es|ed)?|takes? a seat|took a seat)\b",
                re.I), "sit"),
    (re.compile(r"^(?:stands?(?: up)?|stood(?: up)?|rises?|risen|rose"
                r"|gets? (?:up|to (?:my|his|her|their) feet)"
                r"|got (?:up|to (?:my|his|her|their) feet))\b",
                re.I), "stand"),
    # "lay" without its "out": a laid-out MAT is the mat lane's verb, and
    # letting this row eat it would resolve the bedroll as a lie-down and
    # never reach lay_mat at all (the rows below it are unreachable once
    # one matches).
    (re.compile(r"^(?:lies?(?! to\b)|lie(?! to\b)|lay(?!\s+out\b)|lain"
                r"|lays? (?:my|him|her|them)self"
                r"|laid (?:my|him|her|them)self"
                r"|stretch(?:es|ed)?(?: (?:my|him|her|them)self)? out"
                r"|reclines?|reclined)\b", re.I), "lie"),
    (re.compile(r"^(?:kneels?|knelt|kneeled)\b", re.I), "kneel"),
    # Gestures. "bow out" is an idiom, not a bend at the waist.
    (re.compile(r"^(?:bows?|bowed)\b(?!\s+out\b)", re.I), "bow"),
    (re.compile(r"^(?:curtse?y(?:s|ies|ed)?|curtsied"
                r"|drops?(?: a)? curtsy|dropped(?: a)? curtsy)\b",
                re.I), "curtsy"),
    # DELIBERATELY narrow, and it must stay so. A bare "work" cannot be a
    # trigger or "I work the land" and "I work for the abbot" both become
    # acts — this module's own rule is that false negatives are free and
    # false positives eat the fiction.
    (re.compile(r"^(?:sets? to work|set to work|gets? to work|got to work"
                r"|works? at|worked at"
                r"|takes? up (?:the|my|his|her) (?:work|task)"
                r"|took up (?:the|my|his|her) (?:work|task))\b",
                re.I), "work"),
    (re.compile(r"^(?:warms?|warmed)\s+"
                r"(?:(?:my|him|her|them)self"
                r"|(?:my|his|her|their) hands)\b", re.I), "warm"),
    (re.compile(r"^(?:gazes?|gazed|looks?|looked) out\b", re.I), "gaze"),
    # Door verbs (M2). Order matters: open before close ("pull open" must
    # not read as a pull-to), unbolt before bolt ("slide back the bolt" is
    # a drawing, not a throwing).
    (re.compile(r"^(?:opens?|opened|pulls? open|pulled open|pushes? open"
                r"|pushed open|throws? open|threw open)\b"
                r"(?=.{0,40}\bdoor\b)", re.I), "open_door"),
    (re.compile(r"^(?:closes?|closed|shuts?|draws?|drew"
                r"|pulls?(?!\s+open)|pulled(?!\s+open))\b"
                r"(?=.{0,40}\bdoor\b)", re.I), "close_door"),
    (re.compile(r"^(?:unbolts?|unbolted|unbars?|unbarred|unlatch(?:es|ed)?)\b"
                r"|^(?:draws?|drew|slides?|slid|pulls?|pulled) back the bolt\b",
                re.I), "unbolt_door"),
    (re.compile(r"^(?:bolts?|bolted|bars?|barred|latch(?:es|ed)?)\b"
                r"(?=.{0,40}\bdoor\b)"
                r"|^(?:throws?|threw|slides?|slid|shoots?|shot) the bolt"
                r"(?: home)?\b", re.I), "bolt_door"),
    # The risky ear (M3).
    (re.compile(r"^(?:listens? at|listened at"
                r"|(?:press(?:es|ed)?|puts?|put|sets?|set)"
                r"\s+(?:(?:my|his|her|their) )?ear)\b",
                re.I), "listen_door"),
    # Bed mats (M6).
    (re.compile(r"^(?:rolls? out|rolled out|lays? out|laid out"
                r"|unrolls?|unrolled|spreads?|spread)\b"
                r"(?=.{0,30}\b(?:mat|pallet|bedroll)\b)", re.I), "lay_mat"),
    (re.compile(r"^(?:rolls? up|rolled up|stows?|stowed"
                r"|puts? away|put away)\b"
                r"(?=.{0,30}\b(?:mat|pallet|bedroll)\b)", re.I), "roll_mat"),
    # Lights (Track C). The lookahead is doing real work here. "light" is one
    # of the most overloaded words in English, and the module contract at the
    # top of this file is explicit — FALSE NEGATIVES ARE FREE, FALSE POSITIVES
    # EAT THE FICTION — so "a light step", "light of heart" and "make light of
    # it" must all miss, and only a lighting with a NAMED fitting close behind
    # it may hit.
    (re.compile(r"^(?:lights?|lit|kindles?|kindled|sets? a flame to"
                r"|set a flame to|puts? a flame to|put a flame to)\b"
                r"(?=.{0,30}\b(?:candelabr(?:um|a)|rushlight|candle|taper"
                r"|sconce|torch|lantern|lamp|cresset)s?\b)", re.I), "light"),
    (re.compile(r"^(?:snuffs?|snuffed|pinch(?:es|ed)? out|puts? out|put out"
                r"|douses?|doused|extinguish(?:es|ed)?)\b"
                r"(?=.{0,30}\b(?:candelabr(?:um|a)|rushlight|candle|taper"
                r"|sconce|torch|lantern|lamp|cresset)s?\b)", re.I), "snuff"),
]

_STRIP_LEAD_RE = re.compile(
    r"^(?:on|onto|in|into|by|at|upon|against|beside|near|to|toward|towards"
    r"|the|a|an|my|his|her|their|your|own)\s+", re.I)
_WORD_RE = re.compile(r"[a-z']+")

# Adverbs and discourse openers that sit in FRONT of the verb: "then I stand",
# "slowly, I rise", "at last he stands". Stripped before the lexicon runs so
# the anchor still means what it says.
_LEAD_FILLER_RE = re.compile(
    r"^(?:then|and|so|but|now|next|slowly|quickly|at last|at length|finally"
    r"|presently|thereupon|wearily|stiffly|carefully|quietly|suddenly)"
    r"[,\s]+", re.I)
# "I" ONLY — never "he"/"she"/"they", and never a bare name: only the
# ACTOR'S own name is stripped (see _strip_self). "*Godwin stands*" in the
# player's message is a report about Godwin, and enacting it on the player's
# body would be precisely the false positive this module forbids.
_SELF_PRON_RE = re.compile(r"^i\s+", re.I)
_NAME_WORD_RE = re.compile(r"[A-Za-z'\-]+")


def _strip_self(beat, actor_name=None):
    """Peel a leading self-reference off a beat: "I ", "he ", and the
    ACTOR'S OWN name ("Owen ", "Lord Owen ", "Owen of Larkhold ").

    Third person is the house narration style — rule 1b tells every NPC to
    write beats that way and players write their own the same — so a beat
    naming yourself is the commonest spelling of an act there is, and the
    lexicon's "I"-only anchor missed all of them."""
    t = (beat or "").strip()
    name_words = set()
    for w in _NAME_WORD_RE.findall(actor_name or ""):
        if len(w) > 1:
            name_words.add(w.lower())
    # Styles that ride in front of a name without being part of it.
    name_words |= {"lord", "lady", "sir", "dame", "father", "brother",
                   "sister", "master", "mistress"} if name_words else set()
    for _ in range(6):
        t2 = _LEAD_FILLER_RE.sub("", t).strip()
        if t2 != t:
            t = t2
            continue
        t2 = _SELF_PRON_RE.sub("", t).strip()
        if t2 != t:
            t = t2
            continue
        head = _NAME_WORD_RE.match(t)
        if head and head.group(0).lower() in name_words \
                and t[head.end():].strip():
            t = t[head.end():].strip()
            continue
        break
    return t


def _clean_phrase(phrase):
    """Strip leading prepositions/articles/possessives, repeatedly."""
    t = (phrase or "").strip().strip(".,;:!")
    while True:
        t2 = _STRIP_LEAD_RE.sub("", t).strip()
        if t2 == t:
            return t
        t = t2


def resolve_door(phrase, doors):
    """The adjoining room a door-phrase names, or the ONLY door when the
    phrase names none — several doors and no name means the beat stays
    flavor (never guess which door a bolt falls on)."""
    t = _clean_phrase(phrase).lower()
    for d in doors or []:
        nm = (d.get("room_name") or "").lower()
        if nm and nm in t:
            return d
    words = set(_WORD_RE.findall(t)) - {"the", "door", "to", "a", "an"}
    best, best_o = None, 0
    for d in doors or []:
        nw = set(_WORD_RE.findall((d.get("room_name") or "").lower())) \
            - {"the", "room"}
        o = len(words & nw)
        if o > best_o:
            best, best_o = d, o
    if best:
        return best
    if len(doors or []) == 1:
        return doors[0]
    return None


def resolve_asset(phrase, assets, want_stance=None):
    """The room asset a phrase names, or None. Word-overlap on names
    ('bench' -> 'Bench', 'bed' -> 'Canopy Bed'); generic kind-words fall
    back to the first asset of the wanted stance; ties prefer the wanted
    stance, then room order."""
    words = set()
    for w in _WORD_RE.findall(_clean_phrase(phrase).lower()):
        words.add(w)
        if w.endswith("'s"):
            words.add(w[:-2])  # "bed's edge" still names the bed
    if not words:
        return None
    best, best_score = None, 0
    for a in assets or []:
        name_words = set(_WORD_RE.findall((a.get("name") or "").lower()))
        overlap = len(words & name_words)
        if not overlap:
            continue
        score = overlap * 10 + (5 if want_stance
                                and a.get("kind") == want_stance else 0)
        if score > best_score:
            best, best_score = a, score
    if best:
        return best
    # Generic kind-words: "the seat", "the fire" — no listed name carries
    # the word, but the KIND is plain.
    kinds = {_GENERIC_KIND[w] for w in words if w in _GENERIC_KIND}
    for a in assets or []:
        if a.get("kind") in kinds:
            return a
    return None
