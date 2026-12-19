"""The soul sheet — what a character DOES, not merely what they are like.

`personality_description` is a paragraph. A paragraph tells the model what a
soul is *like*; it never tells it what the soul *does* when the hall goes quiet
and someone says the wrong thing. This module owns the sheet that does:

    values        3 poles this soul ADMIRES        (rolled — a closed vocabulary)
    outlook       0..100 temperament               (rolled — NEVER shown to the model)
    soul (JSON)   likes/dislikes, the wound, the identity question,
                  the public and private faces, what they would never do,
                  a REACTION for every mood, and an UNRAVELLING for every
                  stress band                      (LLM-written, dice-seeded)

The keystone is that a TRAIT and a VALUE are different things:

    trait  = the pole you EMBODY   (visible_traits — rolled in generator.py)
    value  = the pole you ADMIRE   (rolled here, from the SAME 17 moral axes)

Roll them separately and a Craven man may honour Brave. That shortfall is the
contradiction the character turns on: it is the lie he tells about himself, it
is the question he cannot answer, and — because betraying a value costs him
stress — it is the shame that eventually breaks him.

REACTION KEYS ARE CANONICAL_MOODS ON PURPOSE. mood_for() already returns one of
those ten words, so the dialogue prompt's selector is a plain dict lookup with
no new vocabulary to keep in sync. db/sync_check.py asserts the two stay equal.

OUTLOOK IS DELIBERATELY HIDDEN FROM THE DIALOGUE PROMPT. Hand a model the word
"Optimist" and it will perform optimism in every line; labels get performed.
Outlook instead steers how the sheet is WRITTEN (a sunny soul's wound is small
and healed over; a bleak soul's still aches), sets the stress decay rate, and
tips the admiration-vs-envy roll. The model sees the consequences, never the word.
"""

import json
import re
import os
import random
import sys

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)  # script mode: `import dialogue_actions` resolves

from db.ages import INFANT_AGE, is_infant
from db import secret_store as _secrets

_TRAITS_PATH = os.path.join(os.path.dirname(__file__), "traits.json")

with open(_TRAITS_PATH, "r", encoding="utf-8") as _f:
    _TRAITS = json.load(_f)

# The 17 moral axes. (traits.json drops the intelligence axis — nobody holds
# "Imbecile" as an ideal — and the independent traits, which are not axes.)
VALUE_AXES = [tuple(p) for p in _TRAITS["value_axes"]]
NOT_ADMIRABLE = set(_TRAITS["not_admirable"])

# pole -> the pole it despises. Both directions, so disdain is a dict lookup.
OPPOSITE = {}
for _a, _b in VALUE_AXES:
    OPPOSITE[_a] = _b
    OPPOSITE[_b] = _a

ADMIRABLE = [p for p in OPPOSITE if p not in NOT_ADMIRABLE]

# --- Knobs ------------------------------------------------------------------
N_VALUES = 5
# How many of the 3 values must land on an axis this soul HAS A NATURE ON.
#
# This knob is load-bearing and was found by measurement. Sampling all 3 axes
# freely from the 17 looked reasonable and was quietly broken: a soul holds
# traits on only 3 axes, so a free draw almost never lands on one, and the
# admired-but-not-embodied shortfall — the coward who worships courage, the
# hinge of this whole system — appeared in barely a fifth of souls. A value on
# an axis the soul embodies nothing on is INERT for shame: he honours patience,
# is neither patient nor impatient, and so has nothing to betray. (It still
# works fine for esteem: he thinks well of patient men either way.)
#
# Values are sharpest where a person has something at stake, so most of them
# should sit where the soul has a nature.
HELD_AXES_DRAWN = 3
# The rate at which a soul admires the pole OPPOSITE the one they embody.
# Deliberately low, because it is NOT the main source of contradiction — see
# NOT_ADMIRABLE, which forces the interesting cases outright.
CONTRADICTION_P = 0.15
#
# MEASURED at these settings (N_VALUES = 5, HELD_AXES_DRAWN = 3; N=6000,
# soul_probe pins it): 56% of souls carry at least one standing shortfall —
# 44% none / 42% one / 13% two / 1% three (max 3 of 5), and 55% of all values
# land on an axis the soul has a nature on. (Before the esteem-flags epic, 3
# values / 2 held: 47% — 53/40/7/0 — and two thirds on-axis.) That shape is the
# goal: a shortfall should be common enough to meet often and rare enough to
# mean something, and NOBODY should be a walking bundle of hypocrisies.
#
# A standing shortfall is a character hook, not a permanent stress drain: shame
# fires on ACTS that betray a value, not on merely holding one you fall short
# of. The coward pays only when he actually runs.
# Outlook is the mean of 3d100: mean 50, sd ~16.7, so bleak souls are genuinely
# RARE rather than merely discouraged by a prompt rule. This is the real
# statistical counterweight to "the LLM makes everyone tragic".
OUTLOOK_DICE = 3

# --- Stress bands -----------------------------------------------------------
# Extends main._stress_band. STEADY has no sheet entry: a calm soul shows nothing.
BAND_STEADY = "steady"
BANDS = (
    (90, "breaking"),   # 90-100 — how THIS soul comes apart
    (70, "fraying"),    # 70-89  — visible cracks a perceptive player can read
    (40, "strained"),   # 40-69  — the early tells, before anyone would name it
)


def band_of(stress):
    """Stress 0-100 -> the unravelling key, or 'steady' below 40."""
    try:
        s = int(stress or 0)
    except (TypeError, ValueError):
        s = 0
    for floor, name in BANDS:
        if s >= floor:
            return name
    return BAND_STEADY


# --- The sheet's shape ------------------------------------------------------
# Imported from dialogue_actions so there is exactly ONE mood vocabulary. A
# circular import is impossible: dialogue_actions imports nothing from db.
from dialogue_actions import CANONICAL_MOODS  # noqa: E402

SITUATIONAL = ("pressure", "shame", "grief")
REACTION_KEYS = tuple(CANONICAL_MOODS) + SITUATIONAL
UNRAVELLING_KEYS = ("strained", "fraying", "breaking")
PROSE_KEYS = ("wound", "identity_question", "public_face", "private_face",
              "never_would", "voice")
LIST_KEYS = ("likes", "dislikes")


# --- The dice ---------------------------------------------------------------
def _pick_axes(held, rng):
    """Choose which N_VALUES axes this soul has an opinion about.

    HELD_AXES_DRAWN of them come from axes the soul has a nature on (that is
    where a value bites); the remainder are drawn freely from the rest.
    """
    on_axis = [ax for ax in VALUE_AXES if ax[0] in held or ax[1] in held]
    free = [ax for ax in VALUE_AXES if ax not in on_axis]

    n_held = min(HELD_AXES_DRAWN, len(on_axis), N_VALUES)
    picked = rng.sample(on_axis, n_held)
    picked += rng.sample(free, min(N_VALUES - n_held, len(free)))
    return picked


def roll_values(visible_traits, rng=random):
    """Pick the N_VALUES poles this soul ADMIRES.

    On an axis where they hold a trait, they usually admire the pole they
    embody — but CONTRADICTION_P of the time they admire its opposite, and if
    the pole they embody is un-admirable they are pushed to the opposite pole
    outright. On an axis they hold nothing, either admirable pole will do.

    That forced case is the main engine of contradiction, and it is honest
    psychology rather than a hack: nobody holds cowardice, sloth or fickleness
    up as the measure of a man. A Wrathful soul may well admire Wrath — there
    is such a thing as righteous fury — but a Craven soul who has any opinion
    at all about courage must admire the pole he fails to reach. Shame
    concentrates precisely on the traits a person cannot make an ideal of.
    """
    held = set(visible_traits or [])
    values = []
    for a, b in _pick_axes(held, rng):
        mine = a if a in held else (b if b in held else None)
        if mine is None:
            choices = [p for p in (a, b) if p not in NOT_ADMIRABLE]
            values.append(rng.choice(choices) if choices else a)
            continue

        other = OPPOSITE[mine]
        if mine in NOT_ADMIRABLE:
            values.append(other)          # the shortfall, forced
        elif other not in NOT_ADMIRABLE and rng.random() < CONTRADICTION_P:
            values.append(other)          # the shortfall, rolled
        else:
            values.append(mine)           # he honours what he is
    return values


def roll_outlook(rng=random):
    """0 (bleak) .. 100 (sunny), clustered hard around the middle."""
    return int(round(sum(rng.randint(1, 100) for _ in range(OUTLOOK_DICE))
                     / float(OUTLOOK_DICE)))


def shortfalls(values, visible_traits):
    """The values this soul admires but does NOT embody — where the shame lives.

    A value they hold no trait on either side of is NOT a shortfall: he honours
    patience and is neither patient nor impatient, so there is nothing to betray.
    Only the pole he admires while embodying its opposite bites.
    """
    held = set(visible_traits or [])
    return [v for v in (values or []) if OPPOSITE.get(v) in held]


def outlook_word(outlook):
    """For the GENERATION prompt only. Never reaches the dialogue prompt."""
    o = 50 if outlook is None else int(outlook)
    if o >= 72:
        return ("sunny — trouble passes, people mostly mean well, and what was "
                "broken in them has largely healed over")
    if o >= 58:
        return "even-tempered, and inclined to think the best of a day"
    if o <= 28:
        return ("bleak — they expect the worst and are seldom surprised; the old "
                "hurt has never stopped aching")
    if o <= 42:
        return "wary and a little sour; they brace for the bad news"
    return "middling — neither hopeful nor despairing, as most people are"


# --- The deterministic fallback ---------------------------------------------
# When the LLM is dead or drifts, a soul must STILL have a usable sheet. These
# are plain and unremarkable on purpose: a fallback should read as an ordinary
# person, not as a broken one. (Replaces the old "Standard demeanor." stub.)
_TRAIT_REACTIONS = {
    "Wrathful": {"angry": "The cup goes down too hard, and he says the thing he cannot take back."},
    "Calm": {"angry": "He goes quiet and level, and asks you to say it again."},
    "Craven": {"afraid": "He agrees too fast, and leaves by the nearest door.",
               "pressure": "He gives you whatever you asked for, and resents you for it after."},
    "Brave": {"afraid": "He plants his feet and makes himself look at it.",
              "pressure": "He does not move, and lets the silence cost you something."},
    "Shy": {"happy": "He smiles at the floor and says almost nothing."},
    "Gregarious": {"happy": "He talks twice as much and stands too close."},
    "Proud": {"shame": "He turns it outward and mocks whoever saw it."},
    "Humble": {"shame": "He says plainly that he was wrong, and it costs him little."},
    "Paranoid": {"uneasy": "He watches the doors and counts who is behind him."},
    "Vengeful": {"angry": "He says nothing, and remembers it exactly."},
    "Deceitful": {"pressure": "He agrees warmly and means none of it."},
    "Honest": {"pressure": "He says the unhelpful true thing and lets it land."},
}

_TRAIT_DESCRIPTIONS_YOU = {
    "Wrathful": "Your cup goes down hard, and you say the thing you cannot take back in anger.",
    "Calm": "You go quiet and level, listening before you speak.",
    "Craven": "You agree too fast, and leave by the nearest door when threatened.",
    "Brave": "You plant your feet and face danger without flinching.",
    "Shy": "You smile at the floor, looking past their shoulder when answering.",
    "Gregarious": "You talk twice as much, stand close, and seek out company.",
    "Proud": "You stand tall, turn shame outward, and mock whoever questions your honor.",
    "Humble": "You state plainly when you were wrong, and it costs you little.",
    "Paranoid": "You watch the doors and suspect hidden motives behind every smile.",
    "Vengeful": "You say nothing, hold grudges, and remember every slight exactly.",
    "Deceitful": "You agree warmly, wear smiles as armor, and mean none of it.",
    "Honest": "You say the unhelpful true thing and let it land.",
    "Diligent": "You keep to your task with brisk focus until the work is done.",
    "Lazy": "You seek ease, delegate effort, and slip away when labor calls.",
    "Generous": "You share freely what you have, giving without counting the cost.",
    "Greedy": "You keep tight hold on gold and goods, ever eyeing what others hold.",
    "Compassionate": "You feel the pain of others and move to ease their burdens.",
    "Callous": "You look on suffering unmoved, prioritizing cold practicality.",
    "Ambitious": "You reach for higher standing and power, ever looking to the next step.",
    "Content": "You are satisfied with your lot and hunger for no higher seat.",
    "Chaste": "You guard your purity and turn away from wanton desires.",
    "Lustful": "You are driven by strong physical desire; when your passion is unfulfilled, you become restless and easily distracted by temptation.",
    "Forgiving": "You let slights pass and hold no lingering malice.",
    "Zealous": "Your faith burns hot and guides your every judgment.",
    "Cynical": "You doubt noble words and look for the selfish motive.",
    "Just": "You weigh right and wrong evenly without fear or favor.",
    "Arbitrary": "You rule by whim and shift your mind as the mood takes you.",
    "Temperate": "You take all things in moderation and keep tight mastery of your appetite.",
    "Drunkard": "You need the cup to function; when sober for too long, you are irritable and seek drink above all else.",
    "Gluttonous": "You live from one meal to the next; hunger comes on you fast and hard, and a laid board is the best hour of your day.",
    "Patient": "You wait out the hour and let time work for you.",
    "Impatient": "You chafe at delay and push for immediate movement.",
    "Trusting": "You take people at their word until proven wrong.",
    "Fickle": "Your affections shift easily with the wind.",
    "Stubborn": "You plant your heels and refuse to bend your mind.",
    "Loyal": "You stand by those you serve and never break a sworn bond.",
    "Beautiful": "You capture the eyes of everyone wherever you go.",
    "Handsome": "You capture the eyes of everyone wherever you go.",
    "Comely": "Your fine features draw warm glances wherever you walk.",
    "Hideous": "Your features are harsh and unsettling to those who look upon you.",
    "Homely": "Your features are plain and unremarkable.",
    "Strong": "Your physical power is formidable, letting you exert force with ease.",
    "Frail": "Your body is delicate, tiring quickly under physical strain.",
    "Scarred": "Your body bears visible battle or accident marks of past trauma.",
    "One-eyed": "You have lost an eye, giving you a sharp, singular gaze.",
    "Sadistic": "You take quiet, secret pleasure in the suffering of others.",
    "Schemer": "You weave quiet webs of plot and intrigue behind a calm face.",
    "Murderer": "You have crossed the line of taking life in cold secret.",
    "Thief": "Your fingers move in secret to take what is not yours.",
    "Adulterer": "You break sacred vows in secret passion.",
    "Kinslayer": "You carry the dark stain of blood spilled against kin.",
}

TEMP_TRAIT_DESCRIPTIONS_YOU = {
    "Drunk": "Drunk (You are inebriated — slur your words, speak uninhibitedly, stumble, and let your filter drop.)",
    "Tipsy": "Tipsy (You have taken wine — your laughter comes easily and your speech is slightly warm and loose.)",
    "Withdrawal": "Withdrawal (You haven't had a drink in hours — you are cranky, short-tempered, and actively seeking ale or wine.)",
    "Frustrated": "Frustrated (You have gone too long without romantic or physical release — you are restless, quick to flirt, easily distracted, and actively seek intimacy.)",
    "Wounded": "Wounded (You suffer from a painful injury — wince in pain, speak with laboured breath, and complain of agony.)",
    "Ill": "Ill (You are stricken with sickness — you shiver, sweat, speak in laboured breath, and tire rapidly.)",
    "Feverish": "Feverish (You burn with fever — your thoughts wander, your breath is hot and heavy, and you shudder in pain.)",
    "Pregnant": "Pregnant (You carry child within you — you feel subtle shifts in mood and energy.)",
    "Pregnant (Showing)": "Pregnant (Showing) (You are visibly with child — rest your hand upon your belly, move cautiously, and experience vivid emotional shifts.)",
    "Exhausted": "Exhausted (You have gone too long without sleep — your eyes droop, your mind is sluggish, your temper is short, and you long for your bed.)",
    "Convalescing": "Convalescing (You are recovering under a physician's care — move gently and rest your strength.)",
    "Hungry": "Hungry (You have not eaten in too long — your belly gnaws at you, food is on your mind, and the hall or the kitchen pulls at your feet.)",
    "Lonely": "Lonely (You have had no true company in too long — you are drawn to wherever people are, quicker to talk, and slower to leave.)",
    "Restless": "Restless (You have had no ease or amusement in too long — you fidget, you are bored by duty, and you want a drink, a game, or a liked thing.)",
    "Aimless": "Aimless (You have done nothing of purpose in too long — you feel useless, your pride smarts, and you want work or a design of your own to be about.)",
}

BOND_DESCRIPTIONS_YOU = {
    "friend": "friend (You dispense with formalities in private, trust their intentions, feel at ease in their presence, and seek out opportunities to spend time together.)",
    "rival": "rival (You watch their every gesture for weakness; their triumphs sting and you compete for standing.)",
    "lover": "lover (Your heart warms at their touch; you seek opportunities to be near them and hold deep devotion.)",
    "spouse": "spouse (You share house, bed, and name; your lives and honors are bound together for better or worse.)",
    "parent": "parent (They gave you life and raised you; your blood tie and shared history run deep, for good or ill.)",
    "child": "child (You brought them into the world; your blood and lineage are tied to them, and their choices reflect on you.)",
    "sibling": "sibling (You grew up under the same roof and share blood; your shared history is deep and familiar, for better or worse.)",
    "lord": "lord (Your master and liege; proper address and deference are expected, and their favor governs your station.)",
    "vassal": "vassal (Your sworn subordinate; you owe them protection, justice, and clear leadership.)",
}

# The vampire epic's temp cards live BESIDE their mechanics (the text is the
# orchestrator's, in those modules): trait -> (module, constant). Looked up
# lazily — both modules import far more than soul.py may at import time — and
# a missing constant reads as the bare trait name.
_TEMP_DESC_YOU_ELSEWHERE = {
    "Sun-sick": ("db.vampire_sun", "SUN_SICK_DESC_YOU"),
    "Drained": ("db.crime_actions", "DRAINED_DESC_YOU"),
}


def _temp_desc_elsewhere(t):
    mod_name, const = _TEMP_DESC_YOU_ELSEWHERE[t]
    try:
        import importlib
        return getattr(importlib.import_module(mod_name), const, None) or t
    except Exception:
        return t


def trait_desc_you(t):
    """Return 2nd-person 'YOU' trait description for direct LLM steering."""
    if t in TEMP_TRAIT_DESCRIPTIONS_YOU:
        return TEMP_TRAIT_DESCRIPTIONS_YOU[t]
    if t in _TEMP_DESC_YOU_ELSEWHERE:
        return _temp_desc_elsewhere(t)
    if t in _TRAIT_DESCRIPTIONS_YOU:
        return f"{t} ({_TRAIT_DESCRIPTIONS_YOU[t]})"
    r = _TRAIT_REACTIONS.get(t)
    if isinstance(r, dict):
        # Convert 'He/She' in reaction fallback to 2nd person
        lines = []
        for v in r.values():
            s = v.replace("He ", "You ").replace("She ", "You ").replace("his ", "your ").replace("her ", "your ").replace("him ", "you ")
            lines.append(s)
        return f"{t} ({'; '.join(lines)})"
    return t
_DEFAULT_REACTIONS = {
    "angry": "He goes short with his words and finds work to do elsewhere.",
    "afraid": "He keeps very still and says little.",
    "sad": "He works through it and speaks only when spoken to.",
    "happy": "He is easier company than usual, and slower to leave.",
    "shy": "He looks past your shoulder while he answers.",
    "proud": "He stands straighter and tells the story again.",
    "disgust": "He steps back half a pace and keeps his face flat.",
    "flirty": "He finds reasons to stay, and asks questions he knows the answer to.",
    "calm": "He listens more than he speaks.",
    "uneasy": "He fidgets with whatever is nearest to hand.",
    "jovial": "He laughs more readily than usual, and is quick to set others laughing.",
    "ashamed": "He drops his eyes and finds something small to adjust with his hands.",
    "pressure": "He gives ground slowly, and only on the small things.",
    "shame": "He becomes very busy, and will not meet your eye.",
    "grief": "He does the day's work exactly as always, which is how you know.",
}
_DEFAULT_UNRAVELLING = {
    "strained": "Shorter answers than usual. He sleeps badly and it shows.",
    "fraying": "He snaps at small things, then apologises too much for it.",
    "breaking": "He says far more than he means to, and cannot stop himself.",
}


def light_soul_from_traits(visible_traits, values=None, gender="Male"):
    """A plain, complete sheet built from the dice alone — no LLM.

    Used when enrichment fails, and by NO_LLM probe runs. It is deliberately
    unremarkable: an ordinary person, not a broken one.
    """
    traits = list(visible_traits or [])
    reactions = dict(_DEFAULT_REACTIONS)
    for t in traits:
        reactions.update(_TRAIT_REACTIONS.get(t, {}))

    if gender == "Female":
        reactions = {k: v.replace("He ", "She ").replace(" he ", " she ")
                     .replace("him", "her").replace("his ", "her ")
                     for k, v in reactions.items()}

    short = shortfalls(values or [], traits)
    return {
        "likes": [], "dislikes": [],
        "wound": "",
        "identity_question": (
            f"Am I truly {short[0].lower()}, or only when it costs me nothing?"
            if short else ""),
        "public_face": "", "private_face": "", "never_would": "",
        "voice": "",
        "reactions": reactions,
        "unravelling": dict(_DEFAULT_UNRAVELLING),
    }


# --- The voice, when no sheet has one ---------------------------------------
# The fallback the whole cast used to share was two quoted courtly aphorisms and
# "Clear, natural, historically appropriate medieval court register" — handed to
# swineherd and abbess alike, under an instruction to pattern-match them exactly.
# This replaces it with a DESCRIPTION assembled from the dice the soul already
# carries. It is still generic by nature, but it is generic ALONG THE AXES THAT
# MATTER (age, station, wits, temper) instead of being one voice for everyone,
# and it quotes nothing, so there is nothing to parrot.
_VOICE_TRAIT_NOTES = {
    "Shy": "You speak softly and briefly, and trail off rather than finish a bold thought.",
    "Craven": "You hedge before you commit to anything, and soften a refusal until it barely reads as one.",
    "Blunt": "You say the plain thing first and worry afterwards; you do not decorate.",
    "Deceitful": "You answer near the question rather than in it, and leave yourself a way back from every sentence.",
    "Honest": "You answer the question actually asked, even when the answer costs you.",
    "Ambitious": "You steer talk toward what could be had, and take note of who can give it.",
    "Wrathful": "Your patience is short and it shows in your sentences before it shows in your words.",
    "Patient": "You let a silence run rather than fill it, and answer only once you have heard the whole of a thing.",
    "Proud": "You do not explain yourself twice, and you notice slights the speaker did not intend.",
    "Humble": "You give credit sideways and take it reluctantly.",
    "Zealous": "Your faith surfaces in your ordinary speech, unbidden and unremarked.",
    "Cynical": "You treat fine words as a cover for an interest, and often say so.",
    "Gregarious": "You talk readily, follow your own tangents, and ask more than you are asked.",
    "Shrewd": "You listen for what was left out, and your questions are narrower than they first sound.",
}


def voice_from_dice(npc, sheet=None):
    """A described voice for this one soul — never a quoted line.

    Prefers the sheet's own `voice` (written once by the LLM); otherwise
    assembles one from age, station, wits and up to two traits.
    """
    written = (sheet or {}).get("voice")
    if isinstance(written, str) and written.strip():
        return written.strip()

    traits = list(npc.get("visible_traits") or [])
    age = int(npc.get("age") or 30)
    bits = []

    if age < 14:
        bits.append("You are a child: short sentences, plain words, and a "
                    "readiness to say the thing an adult would not.")
    elif age >= 60:
        bits.append("You are old: you take your time, circle back to what you "
                    "have seen before, and are not hurried by a young voice.")

    if "Imbecile" in traits or "Unintelligent" in traits:
        pass  # the wits line in the prompt already governs the mouth
    elif npc.get("is_noble"):
        bits.append("You were raised to be listened to: your sentences are "
                    "finished, your requests are not quite requests.")
    else:
        bits.append("You speak as working folk do: short, concrete, and about "
                    "the thing in front of you rather than the idea behind it.")

    # AT MOST ONE trait note, and only one that is genuinely about the MOUTH.
    # db/trait_play.py now spells out every trait this soul carries a few lines
    # further down the prompt, so pouring the same notes in here just said the
    # same thing twice in one breath — a Deceitful soul was told to "leave
    # yourself a way back from every sentence" in both blocks, verbatim.
    for t in traits:
        note = _VOICE_TRAIT_NOTES.get(t)
        if note:
            bits.append(note)
            break

    bits.append("Build your own sentences fresh each turn; you have no set "
                "phrases and no lines you must reach for.")
    return " ".join(bits)


# --- The taste cue ----------------------------------------------------------
# Words too common to say a like or dislike is in play: a "dice game of the
# manor" must not fire on every mention of the manor.
_TASTE_SKIP = frozenset("""
the of a an and or with from for in on at to by my your their his her its our
being having making when that this those these other others people time day
days night thing things sound sounds sight smell taste feel feeling good small
little great long old new them every all any some kind way ways own one ones
manor hall castle house home lord lady village church town folk work
""".split())


def _taste_words(phrase):
    """The distinctive words of a like/dislike phrase (4+ letters, not in
    _TASTE_SKIP), with a trailing plural 's' dropped."""
    out = set()
    for w in re.findall(r"[a-z]+", str(phrase or "").lower()):
        if len(w) < 4 or w in _TASTE_SKIP:
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out


def taste_cue(sheet, texts):
    """WHAT TOUCHES YOUR OWN TASTES THIS TURN - the per-turn line naming a
    like or dislike of this soul that what was just said or done touches, or
    "" (bug inbox 10-29: Sadb, who dislikes "the curd of sour milk", was
    offered sour curd and took it for a strange gift). The standing sheet
    line alone, however worded, went 0 of 4 on that saved prompt; this line
    beside the newest turn went 4 of 4. A loose word match is fine: a stray
    hit names a true taste the soul can let pass."""
    import dialogue_dynamic_ext as ddx
    if not isinstance(sheet, dict):
        return ""
    said = " ".join(str(t or "") for t in (texts or [])).lower()
    if not said.strip():
        return ""
    words = {w[:-1] if w.endswith("s") and len(w) > 4 else w
             for w in re.findall(r"[a-z]+", said)}
    hits = []
    for key, kind in (("likes", "likes"), ("dislikes", "dislikes")):
        for phrase in sheet.get(key) or []:
            if _taste_words(phrase) & words:
                p = str(phrase).strip()
                p = p[:1].lower() + p[1:]   # mid-sentence
                hits.append(ddx.fill(ddx.DYN_TASTE_HIT, phrase=p, kind=kind))
    if not hits:
        return ""
    return "\n" + ddx.fill(ddx.DYN_TASTE_CUE, hits="; ".join(hits[:3]))


# --- Storage ----------------------------------------------------------------
def load_soul(row):
    """The `soul` column (a JSON string) -> dict, or {} when unwritten."""
    raw = (row or {}).get("soul") if isinstance(row, dict) else row
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def has_soul(row):
    """A soul is 'written' once it carries a reaction ladder — the one field
    every consumer depends on. Likes and wounds may legitimately be empty."""
    return bool(load_soul(row).get("reactions"))


def prompt_sheet(conn, cid):
    """The soul as a PROMPT BUILDER reads it: the real sheet, with the facts
    the sheet never carried laid beside it, read where they TRULY live.

    `load_soul` wants the `soul` COLUMN's JSON. The sheet holds likes,
    dislikes, the wound, the faces, never_would, reactions, voice - and NOT
    faith, roles, traits, values, goals or the secret, which are Character
    columns and faith EDGES. A builder that called `load_soul(cid)` got {}
    for everyone (so every memory prompt said "rel_catholic" and "none" all
    the way down). One MATCH here, then a dict with:

        the sheet's own keys                        (soul column)
        faith / secret_faith   religion IDS         (FOLLOWS_RELIGION /
                               SECRETLY_FOLLOWS edges - an id, because
                               religion_catalog.get falls back to Catholicism
                               for a NAME)
        trade                  the station role     (what she IS - the
        roles                  the other real roles  container brackets
                               (Resident, Household, Player, Liege, Shadow,
                               Contact) name none)
        visible_traits / hidden_traits / physical_traits / values / goals
        secret                 every secret, joined (db/secret_store)

    The graph wins on a shared key. Never raises: a failed read leaves the
    sheet alone (and says so)."""
    sheet = {}
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id}) "
            "OPTIONAL MATCH (c)-[:FOLLOWS_RELIGION]->(f:ReligionNode) "
            "OPTIONAL MATCH (c)-[:SECRETLY_FOLLOWS]->(x:ReligionNode) "
            "RETURN coalesce(c.soul, ''), c.roles, c.visible_traits, "
            "c.hidden_traits, c.physical_traits, c.values, c.goals, "
            "f.id, x.id ORDER BY f.id, x.id",
            {"id": cid})
        if not res.has_next():
            return sheet
        row = res.get_next()
        sheet = dict(load_soul(row[0]))
        from db.masked_presence import CONTAINER_ROLES
        real = [r for r in (row[1] or [])
                if r and r not in CONTAINER_ROLES and r != "Contact"]
        # 'Ruler' and the tier are the TITLE's word, not a stamp: a deposed
        # duke keeps them on his roles but must not be voiced as a ruler
        # (lieges.TITLE_ROLE_WORDS; plans/station-follows-title.md).
        from db import lieges
        tier = lieges.top_tier_of(conn, cid)
        real = (["Ruler", tier] if tier else []) + lieges.strip_title_roles(real)
        sheet["trade"] = real[0] if real else ""
        sheet["roles"] = real[1:]
        sheet["visible_traits"] = list(row[2] or [])
        sheet["hidden_traits"] = list(row[3] or [])
        sheet["physical_traits"] = list(row[4] or [])
        sheet["values"] = list(row[5] or [])
        sheet["goals"] = list(row[6] or [])
        # The secrets are Deeds (db/deeds.py): read through the one door.
        sheet["secret"] = _secrets.joined(_secrets.read(conn, cid)) or ""
        if row[7]:
            sheet["faith"] = row[7]
        if row[8]:
            sheet["secret_faith"] = row[8]
    except Exception as exc:
        print(f"[soul] prompt_sheet({str(cid)[:8]}) read failed: {exc}")
    return sheet


# --- Writing the sheet ------------------------------------------------------
# The soul is a SECOND, LAZY llm call, deliberately NOT bolted onto the batch
# enrichment in population_engine. Two reasons:
#   1. That batch call already carries a circuit breaker because Gemma returns
#      empty completions on its big batched json_object schema. Another ~400
#      tokens per character would trip it.
#   2. A soul is only needed when someone SPEAKS. Filling it on first parley
#      (as placeholder promotion already does) keeps world-gen cost at zero.
# clean_soul_shape lives here rather than in llm_util because it is the SHAPE
# that llm_util would have to import back out of this module anyway.

_REACTION_PROMPT_ORDER = REACTION_KEYS


def _soul_schema_block():
    from prompt_fill import fill
    reactions = ",\n    ".join(f'"{k}": "<string>"' for k in REACTION_KEYS)
    unravel = ",\n    ".join(f'"{k}": "<string>"' for k in UNRAVELLING_KEYS)
    return fill(SOUL_SCHEMA, reactions=reactions, unravelling=unravel)


# --- Dealt sense-domains for likes/dislikes ---------------------------------
# Measured in earth-5 (2026-09-01), fifteen souls: "the smell of dried
# lavender" x3, "the smell of stale ale" x5, hearth-warmth x4, a wool cloak
# x4 — cross-call sameness, the exact disease the memory epic cured. Two
# causes, both the known ones: rule 1 QUOTED sample likes ("The smell of a
# forge", "wet wool") which forty separate calls collapsed onto, and nothing
# dealt variety — frequency_penalty cannot act across calls. Same medicine as
# gen_style's memory tables: the samples are gone, and each soul is DEALT six
# distinct domains (three to like, three to dislike — never the same domain
# both ways), noun phrases naming the KIND of thing, so the model writes the
# concrete thing within its dealt lane and no shared example exists.
#
# The needs epic (2026-09-10) turned the domains from SENSATIONS into THINGS A
# PERSON CAN DO, EAT, OR AVOID: a like is now how a soul fills a want (the
# idle engine's `pastime` picks from this list, `pick_relief` names it) and a
# dislike is a thing that drains one. "The feel of silk" moved nobody's feet;
# "weaving" does. Each entry still names only the KIND — no sample thing.
_SENSE_DOMAINS = {
    "drink": "a drink — the one they reach for, by its plain name",
    "dish": "a dish or a food of the table",
    "craft": "a craft or handiwork done with the hands",
    "game": "a game, a sport, or a contest of the yard or the board",
    "music": "music, a song, or dancing",
    "company": "a kind of company — how many, who, how loud",
    "creature": "a beast or a bird, by its kind",
    "place": "a place of their world — a room, a yard, a road, a field",
    "chore": "a chore or a task of the household or the trade",
    "weather": "a weather or a season",
    "noise": "a particular noise of daily life",
    "pleasure": "a pleasure of the body — the bed, a bath, the fire, sleep, food",
    "holy": "a thing of the church — a rite, a bell, a psalm, a fast",
}

# The first trait in visible_traits that has a pin wins.
TRAIT_PINS = {
    "Drunkard": ("drink", "like"),
    "Gluttonous": ("dish", "like"),
    "Zealous": ("holy", "like"),
    "Gregarious": ("company", "like"),
    "Lustful": ("pleasure", "like"),
    "Lazy": ("pleasure", "like"),
    "Diligent": ("craft", "like"),
    "Shy": ("company", "dislike"),
    "Temperate": ("drink", "dislike"),
    "Cynical": ("holy", "dislike"),
}


def deal_sense_domains(seed, traits=None):
    """Six DISTINCT domains for one soul: the first three are liked, the last
    three disliked. Stable per seed, so a regenerated soul keeps their
    palate."""
    from db.gen_style import deal_distinct
    pin = None
    if traits:
        for t in traits:
            if t in TRAIT_PINS:
                pin = (t, TRAIT_PINS[t][0])
                break
    if pin:
        trait, domain_key = pin
        side = TRAIT_PINS[trait][1]
        pinned = _SENSE_DOMAINS[domain_key]
        remaining = {k: v for k, v in _SENSE_DOMAINS.items() if k != domain_key}
        dealt = deal_distinct(remaining, f"souldeal:{seed}", 5)
        if side == "like":
            likes = [pinned] + dealt[:2]
            dislikes = dealt[2:]
        else:
            likes = dealt[:3]
            dislikes = [pinned] + dealt[3:]
        return likes, dislikes, pin

    dealt = deal_distinct(_SENSE_DOMAINS, f"souldeal:{seed}", 6)
    return dealt[:3], dealt[3:], None


# The one-soul inner-life call (system_prompt), in pieces. Glue newlines live in
# system_prompt, not at a template's edges. Slots: {year} in SOUL_SYS_HEAD only;
# SOUL_SCHEMA takes {reactions} and {unravelling} (the key lists, built in code).
SOUL_SYS_HEAD = (
    "You are an expert medieval world builder writing the inner life of ONE "
    "soul in England, {year}. You are given the dice that made them -- their "
    "traits, their values, their station. Write what those dice FEEL like "
    "from the inside.")

# What replaces gs.ORDINARY_WOUNDS for a child.
SOUL_CHILD_NOTE = (
    "THIS IS A CHILD. Keep everything innocent: no sex, no politics, no drink, "
    "no violence. Their 'wound' is a child's hurt -- a dead lamb, a mocking "
    "older brother, a mother too busy. Their reactions are a child's: they cry, "
    "they hide, they sulk, they cling, they show off.")

# The numbered field list. system_prompt prefixes it with "\nTHE FIELDS:\n" and
# follows it with a blank line; whole_soul reads the very same text.
SOUL_FIELDS = (
    "1. likes / dislikes: THREE each, one from each DEALT DOMAIN the "
    "profile gives (LIKE DOMAINS in order, then DISLIKE DOMAINS in "
    "order). Each is ONE OR TWO WORDS naming a THING within its domain "
    "-- a thing a person could point at, eat, drink, play, do, or walk "
    "away from -- and this soul's station, trade and age decide WHICH "
    "thing. Not a feeling, not a sensation, not a quality of a thing: "
    "the thing itself, bare, as they would name it to a friend. The "
    "domain names the kind; you write the thing, in your own words, "
    "never the domain's words. NOT 'honesty' or 'injustice' (those are "
    "values, and they already have them).\n"
    "2. wound: one or two plain sentences.\n"
    "3. identity_question: ONE line, FIRST PERSON, present tense -- the question "
    "about themselves they cannot answer. Where they FALL SHORT of a value, that "
    "gap is usually the question.\n"
    "4. public_face: how they hold themselves when others are watching.\n"
    "5. private_face: who they are alone, or with the one person they trust. It "
    "should COST something to see the difference between these two. Not everyone "
    "is hiding pain -- some are hiding tenderness, or boredom, or how little they "
    "care.\n"
    "6. never_would: the ONE deed this soul will not do, though it would PROFIT "
    "them and though they are asked. This is a line someone could walk up and "
    "try to push them over, and they would refuse and wear the cost. It must be "
    "a thing they hold TO THEIR CREDIT: not a weakness, not a preference, not a "
    "habit, and not a vice dressed as a principle. Even a cruel soul keeps one "
    "thing clean. Find theirs from THEIR OWN dice, station and history, and "
    "make it theirs alone: oath-breaking is every man's line in this age and "
    "therefore nobody's. Reach past it.\n"
    "7. reactions: what they DO in each state. One sentence each. Behaviour only "
    "(see the rule above). 'pressure' is being pushed or cornered; 'shame' is "
    "being caught falling short; 'grief' is loss.\n"
    "8. unravelling: this soul coming apart as their stress climbs. 'strained' is "
    "the early tell nobody would name yet; 'fraying' is the visible crack; "
    "'breaking' is how THIS person shatters -- and people shatter differently. "
    "Some go loud. Some go very quiet. Some simply leave.\n"
    "9. voice: HOW THIS ONE SOUL SOUNDS, in two or three sentences of plain "
    "description -- and NOT A SINGLE QUOTED LINE. Give an actor something to "
    "play: sentence length (do they run on, or stop dead?), what they do with a "
    "question, whether they finish their thoughts, how they fill a silence, the "
    "words they reach for and the ones they never would, a habit of speech that "
    "is theirs (a title repeated, a swallowed ending, a hedge before every "
    "opinion, a bluntness that lands wrong). Their station, age, trade and faith "
    "all live in the mouth: a ploughman and an abbess do not build a sentence "
    "the same way. Write NO example dialogue and NO sample phrases -- a sample "
    "line gets repeated verbatim forever; a described habit gets inhabited "
    "freshly every time. Describe the instrument, never play it.")

# The reply shape. {reactions} / {unravelling} are the comma-joined key lines.
SOUL_SCHEMA = (
    "Return STRICT JSON and nothing else, exactly this shape:\n"
    "{\n"
    '  "likes": ["<thing>", "<thing>", "<thing>"],\n'
    '  "dislikes": ["<thing>", "<thing>", "<thing>"],\n'
    '  "wound": "<string>",\n'
    '  "identity_question": "<string, FIRST PERSON>",\n'
    '  "public_face": "<string>",\n'
    '  "private_face": "<string>",\n'
    '  "never_would": "<string>",\n'
    '  "voice": "<string, DESCRIBING how they sound. No quoted lines.>",\n'
    '  "reactions": {\n    {reactions}\n  },\n'
    '  "unravelling": {\n    {unravelling}\n  }\n'
    "}")


def system_prompt(is_child, year=1066):
    from db import gen_style as gs
    from prompt_fill import fill

    head = fill(SOUL_SYS_HEAD, year=year) + "\n\n"
    body = "" if is_child else gs.MATURE_CONTENT
    body += gs.AUTHENTIC_PROSE + gs.VALUES_ARE_CANON + gs.BEHAVIOUR_NOT_LINES
    body += gs.ORDINARY_WOUNDS if not is_child else SOUL_CHILD_NOTE + "\n"

    fields = "\nTHE FIELDS:\n" + SOUL_FIELDS + "\n\n"
    return head + body + fields + _soul_schema_block()


def user_prompt(ctx):
    """ctx: name, age, gender, station, traits, hidden, values, shortfalls,
    outlook, personality, secret, goals."""
    vals = []
    short = set(ctx.get("shortfalls") or [])
    for v in ctx.get("values") or []:
        vals.append(f"{v} (FALLS SHORT -- they admire this and are its opposite)"
                    if v in short else f"{v} (and they live up to it)")

    lines = [
        f"NAME: {ctx['name']}",
        f"AGE: {ctx['age']}   GENDER: {ctx['gender']}",
        f"STATION: {ctx.get('station') or 'a commoner'}",
        f"TRAITS (what they ARE): {', '.join(ctx.get('traits') or []) or 'unremarkable'}",
    ]
    from db import trait_play
    tp = trait_play.play_block(ctx.get("traits"), ctx.get("hidden"), person="third")
    if tp:
        lines.append(tp.rstrip("\n"))
    lines.extend([
        f"VALUES (what they ADMIRE): {'; '.join(vals) or 'nothing in particular'}",
        # Outlook is handed over as PROSE, never as a label. Naming a temperament
        # gets the temperament performed; describing it gets it inhabited.
        f"TEMPERAMENT: {outlook_word(ctx.get('outlook'))}",
    ])
    if ctx.get("hidden"):
        lines.append(f"HIDDEN (they tell no one): {', '.join(ctx['hidden'])}")
    if ctx.get("personality"):
        lines.append(f"KNOWN OF THEM: {ctx['personality']}")
    # THE FUNNEL. Every builder of this ctx (soul.ensure_soul below, main.py's
    # parley npc dict, player_api._soul_row_of, population_engine's gen-time
    # rows) hands the RAW `c.secret` column through, so the list is unpacked
    # once, here — all of them, never just the first (db/secret_store.py).
    _sec = _secrets.joined(ctx.get("secret"))
    if _sec:
        lines.append(f"THEIR SECRET: {_sec}")
    if ctx.get("goals"):
        lines.append(f"WHAT THEY WANT: {'; '.join(ctx['goals'])}")
    if ctx.get("like_domains"):
        lines.append(f"LIKE DOMAINS (one like from each, in order): "
                     f"{'; '.join(ctx['like_domains'])}")
    if ctx.get("dislike_domains"):
        lines.append(f"DISLIKE DOMAINS (one dislike from each, in order): "
                     f"{'; '.join(ctx['dislike_domains'])}")
    if ctx.get("nature_pin"):
        np = ctx["nature_pin"]
        trait, side = np if isinstance(np, (tuple, list)) else (np, TRAIT_PINS.get(np, (None, "like"))[1])
        lines.append(
            f"NATURE PIN: the first {'LIKE' if side == 'like' else 'DISLIKE'} DOMAIN is what their {trait} nature reaches for"
        )
    return "\n".join(lines) + "\n\nWrite their inner life."


def clean_soul_shape(data, visible_traits=None, values=None, gender="Male"):
    """Normalise an LLM soul payload into the exact shape every consumer reads.

    Gemma drifts: it returns `reactions` as a bare string, omits half the mood
    keys, hands back 5 likes or 1, nests things one level too deep. Every
    consumer does soul['reactions'][mood] on a hot path, so a missing key is a
    KeyError in the middle of a parley. Anything missing falls back to the
    deterministic light sheet rather than to empty — a soul with no reaction for
    'angry' is worse than a plain one.
    """
    base = light_soul_from_traits(visible_traits, values, gender)
    if not isinstance(data, dict):
        return base

    out = {}
    for k in LIST_KEYS:
        raw = data.get(k)
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            raw = []
        items = [str(x).strip() for x in raw if str(x or "").strip()]
        out[k] = items[:3]

    for k in PROSE_KEYS:
        v = data.get(k)
        out[k] = v.strip() if isinstance(v, str) and v.strip() else base.get(k, "")

    for field, keys in (("reactions", REACTION_KEYS),
                        ("unravelling", UNRAVELLING_KEYS)):
        raw = data.get(field)
        raw = raw if isinstance(raw, dict) else {}
        merged = {}
        for k in keys:
            v = raw.get(k)
            merged[k] = (v.strip() if isinstance(v, str) and v.strip()
                         else base[field][k])
        out[field] = merged
    return out


def write_soul(client, ctx, *, is_child=False, year=1066):
    """One lazy LLM call -> a clean sheet. Never raises; falls back to the
    deterministic light sheet, so a soul is ALWAYS usable."""
    from llm_util import chat_json

    traits, values = ctx.get("traits") or [], ctx.get("values") or []
    gender = ctx.get("gender") or "Male"
    # Deal the sense domains here so every caller gets them without knowing
    # they exist. Seeded on the soul's id (name as the fallback for callers
    # that never learned to pass one) — stable per soul, distinct across the
    # cast, which is the whole point.
    if not ctx.get("like_domains"):
        ctx = dict(ctx)
        likes, dislikes, pin = deal_sense_domains(
            ctx.get("id") or ctx.get("name") or "nameless",
            ctx.get("traits"),
        )
        ctx["like_domains"] = likes
        ctx["dislike_domains"] = dislikes
        if pin:
            trait = pin[0]
            side = TRAIT_PINS[trait][1]
            ctx["nature_pin"] = (trait, side)
    data = chat_json(
        client,
        system_prompt(is_child, year),
        user_prompt(ctx),
        temperature=0.85,       # the sheet should surprise us; it is written once
        max_tokens=1400,
        timeout=60.0,
    )
    if not data:
        print(f"[soul] {ctx.get('name')}: llm gave nothing — light sheet")
    return clean_soul_shape(data, traits, values, gender)


# --- Prompt composers (the dialogue prompt reads the sheet through these) ---
# soul_block is STABLE: byte-identical across a conversation's turns, so it
# lives in the system prompt and rides the KV cache — the full ladders cost
# nothing after turn 1. The selectors are VOLATILE one-liners for the user
# message: they change turn to turn and must stay short.

def soul_block(sheet, npc):
    """The stable SECTION 1.2 for the dialogue system prompt."""
    if not sheet or not sheet.get("reactions"):
        return ""
    vals = list(npc.get("values") or [])
    short = set(shortfalls(vals, npc.get("visible_traits") or []))
    import dialogue_dynamic_ext as ddx
    lines = [ddx.DYN_SOUL_HEADER + "\n"]

    if vals:
        lines.append("  " + ddx.fill(
            ddx.DYN_SOUL_VALUES, values=', '.join(vals)) + "\n")
        if short:
            lines.append("  " + ddx.fill(
                ddx.DYN_SOUL_SHORT, short=', '.join(sorted(short))) + "\n")
    if sheet.get("likes") or sheet.get("dislikes"):
        lines.append("  " + ddx.fill(
            ddx.DYN_SOUL_TASTES,
            likes='; '.join(sheet.get('likes') or []) or '—',
            dislikes='; '.join(sheet.get('dislikes') or []) or '—') + "\n")
    if sheet.get("wound"):
        lines.append("  " + ddx.fill(ddx.DYN_SOUL_WOUND, wound=sheet['wound']) + "\n")
    if sheet.get("identity_question"):
        lines.append("  " + ddx.fill(
            ddx.DYN_SOUL_IDENTITY, question=sheet['identity_question']) + "\n")
    if sheet.get("public_face"):
        lines.append("  " + ddx.fill(ddx.DYN_SOUL_PUBLIC, face=sheet['public_face']) + "\n")
    if sheet.get("private_face"):
        lines.append("  " + ddx.fill(
            ddx.DYN_SOUL_PRIVATE, face=sheet['private_face']) + "\n")
    if sheet.get("never_would"):
        lines.append("  " + ddx.fill(
            ddx.DYN_SOUL_NEVER, never=sheet['never_would']) + "\n")

    # DELIBERATELY NOT the full mood ladder. The current mood's reaction is
    # delivered by the VOLATILE selector each turn ("when it does surface,
    # it surfaces YOUR way — ..."), so a soul is told how their anger looks
    # exactly when they are angry — and never carries nine unfelt moods as
    # attention-competing freight. Only the three SITUATIONAL states live
    # here (no selector can fire them; the scene turns to them mid-reply)
    # The unravelling ladder is NOT listed here any more (user 11-26: "the
    # stress descriptions should only appear for the band the character is
    # currently in, like moods"): strain_line gives the current band's tell
    # on the volatile side, and a ladder shown at stress 0 primed every soul
    # to perform coming apart.
    lines.append(ddx.DYN_SOUL_EXTREMIS_HEADER + "\n")
    for k in SITUATIONAL:
        v = sheet["reactions"].get(k)
        if v:
            lines.append("  " + ddx.fill(ddx.DYN_SOUL_SITUATIONAL, state=k, text=v) + "\n")
    return "".join(lines) + "\n"


def reaction_for(sheet, mood):
    """The behaviour this soul's sheet gives for a mood, or None. main.py
    merges it INTO the mood line — one paragraph, state and expression
    together — rather than stacking a second mood paragraph after it."""
    r = (sheet or {}).get("reactions", {}).get(mood)
    return r if isinstance(r, str) and r.strip() else None


EASE_BELOW = 25
# The text lives in the prompt editor (dialogue_dynamic_ext.DYN_SOUL_EASE, no edge whitespace
# by the template rule); the line's own newline stays in code. EASE_LINE is kept as an alias,
# read lazily (module __getattr__) so a saved edit reaches it and ddx is imported only on use.
def _ease_line():
    import dialogue_dynamic_ext as _ddx_ease
    return _ddx_ease.DYN_SOUL_EASE + "\n"


def __getattr__(name):
    if name == "EASE_LINE":
        return _ease_line()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


_UNEASY_MOODS = frozenset({"angry", "afraid", "sad", "uneasy", "disgust", "ashamed",
                           "fear", "fearful", "anxious", "nervous", "sorrowful", "disgusted"})


def strain_line(sheet, stress, mood=None, heat=None, suppress_ease=False):
    """VOLATILE: the unravelling tell for the current stress band; below
    EASE_BELOW, the ease line (calm-tide: calm needs words too, or the model
    plays every soul as wary); between, silent."""
    try:
        # at ease: low stress, not wound above the soul's own rest, and not in a dark mood
        if (not suppress_ease and int(stress or 0) < EASE_BELOW
                and (heat is None or heat <= 5)
                and str(mood or "").lower() not in _UNEASY_MOODS):
            return _ease_line()
    except (TypeError, ValueError):
        pass
    band = band_of(stress)
    if band == BAND_STEADY:
        return ""
    tell = (sheet or {}).get("unravelling", {}).get(band)
    if not tell:
        return ""
    head = {
        "strained": "THE STRAIN ON YOU — you are stretched thin, though no "
                    "one would name it yet",
        "fraying": "THE STRAIN ON YOU — you are fraying, and it is starting "
                   "to show",
        "breaking": "THE STRAIN ON YOU — you are at the very edge of "
                    "yourself, barely held together",
    }[band]
    # "exactly so" turned the sheet's ONE example tell into a script: the same
    # gesture reappeared every turn the band held, which reads as a tic at the
    # table. The tell is an ILLUSTRATION of how this soul frays, not the only
    # way they may do it.
    return (f"{head}: it shows in ways like this — {tell} Let the strain leak "
            "through your bearing in your own way, differently each time; "
            "never name your stress aloud.\n")


def audience_line(sheet, npc, others_present, trust_to_interlocutor,
                  interlocutor_name):
    """VOLATILE: who is watching decides which face this soul wears.

    others_present counts souls in the room BEYOND the npc and the one they
    speak with. The fix this carries: models default to a tough exterior at
    all times, and a soul that never gets to be vulnerable never reads as a
    person — so being genuinely alone with someone trusted must be stated as
    PERMISSION to let the private face show.
    """
    if not sheet or not sheet.get("private_face"):
        return ""
    if others_present > 0:
        return (f"WHO IS WATCHING — you are not alone: {others_present} other "
                f"soul{'s' if others_present > 1 else ''} present can see and "
                "hear you. Wear your PUBLIC face; what you feel stays beneath "
                "it unless it breaks through despite you.\n")
    t = trust_to_interlocutor if trust_to_interlocutor is not None else 0
    if t >= 35:
        return (f"WHO IS WATCHING — no one. You are alone with "
                f"{interlocutor_name}, and you trust them. Here, and almost "
                "nowhere else, your PRIVATE face may show: you may say the "
                "smaller, truer thing you would never say in the hall.\n")
    if t <= -20:
        return (f"WHO IS WATCHING — you are alone with {interlocutor_name}, "
                "and you do NOT trust them. No witnesses cuts both ways; keep "
                "your public face and your guard.\n")
    return (f"WHO IS WATCHING — you are alone with {interlocutor_name}. No "
            "other ears. Your public face may ease a little, though this is "
            "not yet someone for your private one.\n")


# --- The lazy fill ----------------------------------------------------------
def _age_of(dob, today):
    if not dob or not today:
        return 30
    years = today.year - dob.year
    if (today.month, today.day) < (dob.month, dob.day):
        years -= 1
    return max(0, years)


def ensure_values(conn, row, client=None):
    """A soul born before this epic (or by lifecycle, which inserts a bare
    placeholder) has traits but no values. Roll them once, in place.

    A prompt-editor preview client (`_is_fake_preview`) writes nothing and rolls
    nothing: the preview runs on the live connection."""
    if row.get("values"):
        return row["values"]
    if getattr(client, "_is_fake_preview", False):
        return row.get("values") or []
    vals = roll_values(row.get("visible_traits") or [])
    outlook = row.get("outlook")
    outlook = roll_outlook() if outlook in (None, 50) else int(outlook)
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.values = $v, c.outlook = $o",
        {"id": row["id"], "v": vals, "o": outlook})
    row["values"], row["outlook"] = vals, outlook
    return vals


def ensure_soul(conn, client, row, *, today=None, year=1066):
    """Fill this character's sheet if it is missing, and return it.

    Called on the first parley turn (main.py), so world-gen never pays for it.
    Idempotent, and NEVER raises — a failed write yields the light sheet and the
    conversation goes on. The sheet is persisted, so the cost is paid once per
    soul for the life of the world.
    """
    try:
        sheet = load_soul(row)
        if sheet.get("reactions"):
            return sheet

        age = row.get("age") if row.get("age") is not None else _age_of(row.get("dob"), today)
        if is_infant(age):
            return {}

        if getattr(client, "_is_fake_preview", False):
            # The prompt-editor preview runs on the LIVE connection: write no
            # sheet and no values; hand back the light sheet, as on a failed write.
            return light_soul_from_traits(row.get("visible_traits"),
                                          row.get("values"),
                                          row.get("gender") or "Male")

        ensure_values(conn, row, client=client)
        traits = row.get("visible_traits") or []

        ctx = {
            "name": row.get("name"), "age": age,
            "gender": row.get("gender") or "Male",
            "station": row.get("role_desc") or (
                "a noble" if row.get("is_noble") else "a commoner"),
            "traits": traits,
            "hidden": row.get("hidden_traits") or [],
            "values": row.get("values") or [],
            "shortfalls": shortfalls(row.get("values"), traits),
            "outlook": row.get("outlook"),
            "personality": row.get("personality_description"),
            "secret": row.get("secret"),
            "goals": row.get("goals") or [],
        }
        sheet = write_soul(client, ctx, is_child=(age < 13), year=year)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.soul = $s",
            {"id": row["id"], "s": json.dumps(sheet)})
        row["soul"] = json.dumps(sheet)
        print(f"[soul] wrote {row.get('name')} "
              f"(values {row.get('values')}, short {ctx['shortfalls']})")
        return sheet
    except Exception as e:
        print(f"[soul] ensure_soul failed for {row.get('name')}: {e}")
        _a = row.get("age") if row.get("age") is not None else _age_of(row.get("dob"), today)
        if is_infant(_a):
            return {}
        return light_soul_from_traits(row.get("visible_traits"),
                                      row.get("values"),
                                      row.get("gender") or "Male")
