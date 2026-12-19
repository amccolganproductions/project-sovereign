"""Hidden [bracket] action channel for NPC dialogue.

An NPC embeds inline commands in its ``speech``; the frontend hides them, the
server parses them here, carries out the known ones, and strips them from the
displayed and remembered text. Unknown / malformed brackets are dropped as safe
no-ops so the vocabulary can grow without breaking anything.

THE NPC'S CHANNEL ONLY. Since the deed overhaul (2026-09-27) the PLAYER's typed
[brackets] are stripped and never executed (main.post_chat_turn); everything
the player does in a talk rides his CHIPS (`ChatRequest.tokens`, see
docs/deed_channel_contract.md). The player's own give / invite are those chips:
`give` / `give_item` are offers the soul answers (db/handshake._settle_gift ->
`_give_gold` / `_give_item` below), `invite` is main._execute_player_tokens'.

Channels (all hidden from the player):
  * STAT     ``[trust > player > +1]`` / ``[fear > Fiona > +2]`` / ``[stress > +2]``
             The speaker moves their OWN feeling toward a present person, or their
             own stress. A turn moves a stat by at most 2, and the conversation
             channel moves any one (observer, target, stat) by at most 25 net in
             a game day (apply_felt, the one door both lanes use); scores clamped
             [-100,100], stress [0,100].
  * COIN     ``[give 5 gold to Fiona]`` — a real gold transfer (an NPC's act;
             the player's is the `give` chip, answered by the soul first).
  * EMOTE    ``[shy]`` ``[nod]`` ``[flinch]`` … — a one-shot wisp animation.
  * MOOD     ``[mood:angry]`` — recolours the wisp until it changes.
  * WHISPER  ``[whisper]`` / ``[whisper off]`` — a STICKY voice toggle; the voice
             stays low until turned off. Caller persists the whisper state.
  * END      ``[farewell]`` ``[end]`` — the NPC ends the conversation gracefully.
  * INVITE   ``[invite William]`` — pulls a present bystander into the parley.
  * POSE     ``[sit on chair]`` ``[lie on bed]`` … — object interaction (placeholder;
             a subset maps to the existing move_to stations, the rest are stubs).

Each returned entry is ``{verb, target, kind, ok, note, value?, move?}``. Kept
self-contained (raw Cypher, no imports from main) so it cannot introduce a cycle.
"""
import collections
import re
import threading

# A bracket holds a short command; anything longer is prose the model forgot to
# close, so cap the length and never span another '['.
_BRACKET_RE = re.compile(r"\[([^\[\]]{1,80})\]")

# The CONTRACTION is always an address — "m'lady" is spoken TO someone,
# while references use the full form ("my lady", "my Lady Mabel"). Facing
# a lone noble whose sex is plain to the eye, a wrong-sexed contraction is
# a token slip, not a meaning (live play: a handmaid bound to a lady kept
# calling the Duke "m'lady" — her sheet breathes lady-language and the
# small model blends it). Only the contraction is corrected; every "my
# lady" reference to the mistress she serves passes untouched.
_MISADDRESS = {
    "Male": (re.compile(r"\bm'lady\b", re.IGNORECASE), "m'lord"),
    "Female": (re.compile(r"\bm'lord\b", re.IGNORECASE), "m'lady"),
}


def fix_misaddress(text, addressee_gender):
    pair = _MISADDRESS.get(addressee_gender or "")
    if not text or not pair:
        return text
    pat, repl = pair

    def _sub(m):
        w = m.group(0)
        return repl[0].upper() + repl[1:] if w[0].isupper() else repl

    return pat.sub(_sub, text)


# --- The narration channel, repaired mechanically ------------------------------
# Two long-standing complaints about the prose channel, both fought so far with
# prose instruction alone and both still losing. The house already prefers a
# deterministic repair to another rule in the prompt (fix_misaddress just
# above, _guard_secret at world-gen; the whisper sniffer in parley_turn that
# once belonged to the set is removed - prose never changes the world); these
# finish the set.
#
# BOTH functions touch the NARRATION CHANNEL ONLY -- the `action` field and the
# *asterisked beats* -- and never the spoken words. That discipline is the whole
# safety argument: a soul may perfectly well SAY "I bow to no man" or "I am
# afraid", and neither line should move a body or be rewritten into the third
# person.

# Present-tense narration of a body doing something, and the bracket command it
# should have carried. Keyed on the verb STEM so "bows"/"bowed"/"is bowing" all
# land. Deliberately narrow: every verb here is already in _EMOTES, so a wrong
# guess costs one animation and nothing else -- no stat moves, no world state.
_UNBRACKETED = [
    (re.compile(r"\b(?:bows?|bowed|bowing)\b", re.I), "bow"),
    # (kneel left with the verb fence, 2026-11-10: it is a posture, not an
    # expression, and a posture moves only by a structured act.)
    (re.compile(r"\b(?:curtseys?|curtsies|curtsied)\b", re.I), "curtsy"),
    (re.compile(r"\b(?:laughs?|laughed|laughing)\b", re.I), "laugh"),
    (re.compile(r"\b(?:chuckles?|chuckled)\b", re.I), "chuckle"),
    (re.compile(r"\b(?:weeps?|wept|weeping|sobs?|sobbed)\b", re.I), "weep"),
    (re.compile(r"\b(?:flinch(?:es|ed)?|recoils?|recoiled)\b", re.I), "flinch"),
    (re.compile(r"\b(?:winces?|winced)\b", re.I), "wince"),
    (re.compile(r"\b(?:gasps?|gasped)\b", re.I), "gasp"),
    (re.compile(r"\b(?:shrugs?|shrugged)\b", re.I), "shrug"),
    (re.compile(r"\b(?:sighs?|sighed)\b", re.I), "sigh"),
    (re.compile(r"\b(?:scowls?|scowled)\b", re.I), "scowl"),
    (re.compile(r"\b(?:glares?|glared)\b", re.I), "glare"),
    (re.compile(r"\b(?:frowns?|frowned)\b", re.I), "frown"),
    (re.compile(r"\b(?:grins?|grinned)\b", re.I), "grin"),
    (re.compile(r"\b(?:smiles?|smiled)\b", re.I), "smile"),
    (re.compile(r"\b(?:blush(?:es|ed)?|colours?|coloured)\b", re.I), "blush"),
    (re.compile(r"\b(?:bristles?|bristled)\b", re.I), "bristle"),
    (re.compile(r"\b(?:stiffens?|stiffened)\b", re.I), "bristle"),
    (re.compile(r"\b(?:nods?|nodded|nodding)\b", re.I), "nod"),
    (re.compile(r"\b(?:trembles?|trembled|shivers?|shivered)\b", re.I), "tremble"),
    (re.compile(r"\b(?:slumps?|slumped)\b", re.I), "slump"),
    (re.compile(r"\b(?:stomps?|stomped)\b", re.I), "stomp"),
]


def narration_of(action, speech):
    """The prose channel and nothing else: the opening beat plus every
    *asterisked* span inside the speech. What lies between the asterisks is
    stage direction; what lies outside them is a person talking."""
    return (action or "") + " " + " ".join(
        re.findall(r"\*([^*]+)\*", speech or ""))


def infer_missing_brackets(action, speech, already=()):
    """-> [raw_command] for stage directions the model narrated but never
    bracketed.

    The prompt already forbids this in three separate places ("a posture you
    narrate WITHOUT its bracket has NOT happened", "PROSE ALONE DOES NOT MOVE
    YOUR BODY", and the emote list's own instruction) and the model still does
    it: the text says she bowed, the body never moved, and the player watches a
    motionless wisp described as bowing. (Postures once had a net of their own -
    the prose matcher and the body referee - REMOVED 2026-10-06: a posture moves
    only by a structured `pose` act. This emote repair is an animation and
    changes no world state.)

    `already` is the set of commands the turn DID bracket, so a correctly
    bracketed bow is not played twice.
    """
    narr = narration_of(action, speech)
    if not narr.strip():
        return []
    seen = {str(a).strip().lower().split()[0] for a in (already or []) if str(a).strip()}
    out = []
    for pat, cmd in _UNBRACKETED:
        if cmd in seen or cmd in out:
            continue
        if pat.search(narr):
            out.append(cmd)
    # A turn that narrates five things is describing a scene, not performing
    # one; take the first two and let the prose carry the rest.
    return out[:2]


_FIRST_PERSON = re.compile(r"\b(I|I'm|I've|I'll|I'd|my|mine|me|myself)\b")
# Verb fixes for the handful that actually appear at the head of a beat. A verb
# not listed keeps its bare stem, which reads correctly for most English verbs
# once the subject is third-person singular ("She step" would be wrong, so the
# generic -s rule below handles it).
_IRREGULAR = {"am": "is", "have": "has", "do": "does", "go": "goes",
              "was": "was", "'m": "is", "'ve": "has"}

# A beat is usually two clauses ("I rise and cross to the window"), and only the
# verb touching the "I" gets fixed by the subject rule -- the conjoined one keeps
# its bare stem and reads as a typo. Conjugating ANY word after "and" would
# wreck adverbs ("and slowly cross" -> "slowlys"), so the second verb is fixed
# only when it is one of these. Narration verbs, deliberately bounded.
_CONJOINED_VERBS = frozenset("""
rise stand sit step cross walk turn look watch glance set put take hold reach
draw lean move go come wait pause speak say ask nod think feel know see hear
touch offer give keep leave stay follow lower raise open close pull push catch
meet find shift settle drop lift press bend straighten listen wave point smile
frown study consider answer reply nod continue begin stop
""".split())


def fix_narration_person(text, speaker_name, gender=None):
    """Rewrite a FIRST-PERSON stage direction into the narrator's third person.

    Rule 1b of the dialogue prompt has always said a beat is read aloud by a
    narrator and must be third person, naming yourself -- and the `action`
    field's own schema line, the one place a model actually looks, says only
    "optional opening physical action" and repeats none of it. So the channel
    drifts, and the player reads narration that has quietly become the speaker's
    own voice mid-scene.

    Never call this on spoken words. It is for the `action` field and for the
    inside of *beats* only.
    """
    if not text or not _FIRST_PERSON.search(text):
        return text
    first = (str(speaker_name or "").strip().split() or ["They"])[-1]
    them, their, themself = "them", "their", "themself"
    if gender == "Male":
        them, their, themself = "him", "his", "himself"
    elif gender == "Female":
        them, their, themself = "her", "her", "herself"

    def _cap(word, like):
        return word[0].upper() + word[1:] if like[:1].isupper() else word

    # Subject "I" -> the speaker's name, and the verb that follows loses its
    # first-person agreement. Done before the object/possessive passes so "I my"
    # cannot be half-rewritten.
    def _subject(m):
        verb = m.group(1)
        low = verb.lower()
        if low in _IRREGULAR:
            verb = _cap(_IRREGULAR[low], verb)
        elif re.fullmatch(r"[a-z]+", low) and not low.endswith(("s", "ed", "ing")):
            verb = verb + ("es" if low.endswith(("sh", "ch", "ss", "x", "o")) else "s")
        return f"{first} {verb}"

    out = re.sub(r"\bI\s+([A-Za-z']+)", _subject, text)
    out = re.sub(r"\bI\b", first, out)

    # ...and the clause hanging off it ("and cross", ", then think").
    def _conj(m):
        lead, verb = m.group(1), m.group(2)
        low = verb.lower()
        if low not in _CONJOINED_VERBS:
            return m.group(0)
        if low in _IRREGULAR:
            return f"{lead}{_cap(_IRREGULAR[low], verb)}"
        return f"{lead}{verb}" + ("es" if low.endswith(("sh", "ch", "ss", "x", "o")) else "s")

    out = re.sub(r"((?:\band\b|\bthen\b|\bbut\b|\bor\b)\s+)([a-z]+)\b", _conj, out)
    out = re.sub(r"\bmyself\b", themself, out, flags=re.I)
    out = re.sub(r"\bmy\b", lambda m: _cap(their, m.group(0)), out)
    out = re.sub(r"\bmine\b", lambda m: _cap(their + "s", m.group(0)), out)
    # "me" is the object; leave "me" inside a word alone (the \b handles it).
    out = re.sub(r"\bme\b", lambda m: _cap(them, m.group(0)), out)
    return out


def fix_narration_person_all(action, speech, speaker_name, gender=None):
    """Apply fix_narration_person to the whole `action` and to each *beat*
    inside `speech`, leaving every spoken word untouched. -> (action, speech)"""
    new_action = fix_narration_person(action, speaker_name, gender)
    if speech and "*" in speech:
        speech = re.sub(
            r"\*([^*]+)\*",
            lambda m: "*" + fix_narration_person(m.group(1), speaker_name, gender) + "*",
            speech)
    return new_action, speech


_STAT_EDGES = {"opinion": "OPINION_OF", "trust": "TRUST_OF",
               "fear": "FEAR_OF", "attraction": "ATTRACTION_TO"}
_STAT_KEYS = set(_STAT_EDGES) | {"stress"}
# The RAW writer's own bound (_apply_stat) — what a non-conversation caller
# (handshake's feeding opinion) rides. The conversation channel is held far
# tighter, by FEEL_TURN_CAP / FEEL_DAY_CAP below, before it ever gets here.
_STAT_MAX_DELTA = 5

# THE FEELING CAP (the user's rule, 2026-10-05; the turn step 2 -> 1, 2026-10-20). A soul's feeling toward
# another soul (opinion / trust / fear / attraction) and their own stress,
# when moved by the CONVERSATION channel — a bracket or a structured
# `feelings` entry — may change by at most FEEL_TURN_CAP per turn (either
# sign) and by at most FEEL_DAY_CAP net, in either direction, per game day for
# each (observer, target, stat) — for stress, per (soul, 'stress'). The
# end-of-talk referee (db/reckoning.py) no longer settles feelings at all, so
# these per-turn moves ARE the truth; the cap is what keeps a talk from
# remaking a soul. Mirrored in the turn schema (db/deed_menu.turn_schema:
# delta -1..1) and the dialogue prompt (dialogue_prompts.py: "-1 to 1").
FEEL_TURN_CAP = 1
FEEL_DAY_CAP = 25
# The day's running NET per (game_day, observer_cid, target_cid|'self', stat).
# Process-local on purpose: a restart forgets today's tally and a soul may
# then move up to the cap again — acceptable, the cap is a pace, not a ledger.
# Entries of past game days are pruned on every touch, so it never grows.
_FEEL_DAY_NET = {}
_FEEL_LOCK = threading.Lock()

# One-shot emote animations (the frontend maps each to a motion primitive; an
# unknown emote falls back to a gentle pulse there).
#
# THE EXPRESSIONS (the verb fence, 2026-11-10): an `emote` is a passing
# expression of the face or body and nothing else. ORDERED, because the static
# prompt lists them in this order (dialogue_prompts' Passing Expression line;
# verb_fence_probe pins the two equal) and the grammar's enum follows it. Gone
# from the old set: gaze (its own act now, a held look), the postures and holds
# (sit, stand, rise, kneel, embrace, hug, dance), the answers (refuse, deny,
# agree) and the moods (shy, nervous, proud, weary, wilt, perk, fume); curtsey
# is curtsy. Measured: 36 of 55 old names were never used, and the prompt
# never listed any.
EXPRESSIONS = (
    "bow", "curtsy", "nod", "shake", "shrug", "smile", "grin", "laugh",
    "chuckle", "giggle", "frown", "scowl", "glare", "stare", "pout", "blush",
    "pale", "flinch", "recoil", "wince", "gasp", "startle", "tremble",
    "shiver", "fidget", "sigh", "slump", "weep", "sob", "sniff", "stomp",
    "bristle", "beam", "brighten", "wink", "stretch",
)
_EMOTES = set(EXPRESSIONS)

# Near-miss door verbs the model writes off the menu -> the `door` deed's do
# (verb fence; see the door branch in the act loop).
_DOOR_NEAR_MISS = {
    "close_door": "close", "shut_door": "close", "shut": "close",
    "close": "close", "open_door": "open", "open": "open",
    "bar_door": "bolt", "bolt_door": "bolt", "bar": "bolt",
    "unbar_door": "unbolt", "unbolt_door": "unbolt", "unbar": "unbolt",
    "lock_door": "lock", "unlock_door": "unlock",
}

# One body reaching another — no consent handshake: these simply HAPPEN,
# and the receiver's visible reaction (a stagger, a flush) is the client's
# business while their feelings are settled turn by turn (apply_felt; the
# referee no longer scores them, since 2026-10-05). The violent half also
# costs the receiver stress (parley_turn).
_CONTACT_VERBS = {"touch", "stroke", "caress",
                  "punch", "slap", "shove", "kick", "push"}
_VIOLENT_CONTACT = {"punch", "slap", "shove", "kick", "push"}
# Two-body deeds that need BOTH bodies to AGREE — and, since the pose
# epic, they enter a HELD JOINT POSE when taken (kiss included: a kiss is
# asked, not landed). Parsed as their own kind; parley_turn settles the
# ask through the target's own reply. `wrestle` stays parsed and
# unstaged — the ring can wait.
_HANDSHAKE_VERBS = {"wrestle", "dance", "embrace", "hug", "kiss"}

# Valid mood values (wisp colour). The frontend palette maps these to hues.
_MOODS = {
    "angry", "afraid", "fear", "fearful", "anxious", "sad", "sorrowful",
    "happy", "content", "glad", "joyful", "shy", "bashful", "proud",
    "disgust", "disgusted", "flirty", "amorous", "calm", "neutral",
    "uneasy", "nervous", "jovial", "merry", "jolly", "mirthful", "ashamed",
}

# The moods the LLM is OFFERED (dialogue prompt's [mood:...] line) — one word
# per distinct hue, deliberately small for prompt compliance. _MOODS above
# stays the wider accept-set (synonyms the model emits anyway still validate).
# db/sync_check.py asserts this stays ⊆ _MOODS and mood.ts stays == _MOODS.
CANONICAL_MOODS = ("angry", "afraid", "sad", "happy", "shy", "proud",
                   "disgust", "flirty", "calm", "uneasy", "jovial", "ashamed")
assert set(CANONICAL_MOODS) <= _MOODS, "CANONICAL_MOODS must be a subset of _MOODS"

_END_VERBS = {"farewell", "end", "goodbye", "goodnight", "dismiss", "part", "adjourn"}
_INVITE_VERBS = {"invite", "call", "bring", "summon", "beckon", "wave"}
_GIVE_VERBS = {"give", "gift", "hand", "offer", "pass"}
# The `attempt` act's stakes: db/deed_menu.ATTEMPT_STAKES, restated (no db
# import here; the npc_attempt probe pins the two equal).
_ATTEMPT_STAKES = ("small", "favour", "against", "grave")

# Object interaction (REAL since The Stage M4 — parley_turn resolves the
# named furnishing and act_engine truly moves the body). Verbs that overlap
# emotes (sit/stand/gaze/kneel) count as a POSE only when an object target
# follows.
_POSE_VERBS = {"sit", "lie", "lay", "lean", "stand", "warm", "gaze", "perch",
               "rest", "recline", "crouch", "sprawl", "kneel", "rise"}
# Where a pose maps onto an existing move_to station, wire it so the client
# wisp still stages coarsely even when no furnishing resolves.
_POSE_TO_MOVE = {"sit": "seat", "rest": "seat", "perch": "seat",
                 "warm": "hearth", "gaze": "window"}
# THE TWO STATIONS A POSE BRACKET CANNOT NAME.
#
# The `move_to` JSON key is gone (it duplicated the bracket act lane, and the
# body block already let a real pose beat it — so it was a second, weaker way
# to say the same thing, which is why it was so rarely used well). Four of its
# six values were always sayable as poses: 'seat' is [sit on <bench>],
# 'hearth' is [warm by <fire>], 'window' is [gaze at <window>], 'none' is
# saying nothing. The two that had no bracket are these — they are about a
# PERSON and a THRESHOLD rather than a furnishing, so they get their own verbs
# instead of being wedged into the pose vocabulary.
_STATION_VERBS = {
    "approach": "approach",   # [approach <name>] — cross to who you address
    "withdraw": "door",       # [withdraw to the door] — step to the threshold
    "linger": "door",         # [linger by the door]
}
# Door verbs (The Stage M4): [close the door], [bolt the door to the hall].
# bolt/bar/unbolt read as door acts even without the word "door".
_DOOR_VERB_MAP = {"open": "open_door", "close": "close_door",
                  "shut": "close_door", "bolt": "bolt_door",
                  "bar": "bolt_door", "latch": "bolt_door",
                  "unbolt": "unbolt_door", "unbar": "unbolt_door",
                  "unlatch": "unbolt_door"}
_DOOR_WORD_RE = re.compile(r"\bdoor\b|\bgate\b|\bdoorway\b", re.I)


def parse_and_strip(speech):
    """Return ``(clean_speech, [raw_command_strings])`` — removes every ``[..]``
    from the text the player sees and returns the inner command strings."""
    if not speech:
        return speech or "", []
    raws = [m.group(1).strip() for m in _BRACKET_RE.finditer(speech)]
    clean = _BRACKET_RE.sub("", speech)
    clean = re.sub(r"[ \t]{2,}", " ", clean)
    clean = re.sub(r"\s+([,.;:!?])", r"\1", clean)
    clean = re.sub(r"\*\s*\*", "", clean)  # empty *  * left by a stripped action
    return clean.strip(), raws


def _first_word(raw):
    s = raw.strip()
    parts = s.split(None, 1)
    return parts[0].strip().lower().rstrip(":"), (parts[1].strip() if len(parts) > 1 else "")


def _clean_target(target):
    t = (target or "").lower().strip(" .,'\"")
    t = re.sub(r"^(?:on|onto|in|into|by|at|from|upon|against|beside|near|to|toward|towards|the|of|for|my|a|an|lady|lord|sir|dame|master|mistress)\s+",
               "", t).strip()
    t = re.sub(r"^the\s+", "", t).strip()
    return t


def _resolve(target, present_by_name):
    """Best-effort map a free-text target to a present character id. The caller
    passes a ``"player"`` alias key so ``[trust > player > +1]`` resolves."""
    t = _clean_target(target)
    if not t:
        return None, None
    for name, cid in present_by_name.items():
        nl = (name or "").lower()
        if nl and (t == nl or t == nl.split()[0] or t in nl.split()):
            return cid, name
    for name, cid in present_by_name.items():
        nl = (name or "").lower()
        if nl and (t in nl or nl.split()[0] in t):
            return cid, name
    return None, None


def _parse_stat(raw):
    """`trust > player > +1` / `stress > +2` / `opinion of William -3` ->
    (stat, target_or_None, delta) or None."""
    m = re.match(r"\s*(opinion|trust|fear|attraction|stress)\b(.*)$", raw, re.I)
    if not m:
        return None
    stat = m.group(1).lower()
    rest = m.group(2)
    dm = re.search(r"([+-]\s*\d+)", rest)
    if not dm:
        return None
    delta = int(dm.group(1).replace(" ", ""))
    target = rest[:dm.start()].strip(" >:,").strip()
    return stat, (target or None), delta


def _write_stat(conn, speaker_id, target_id, stat, delta):
    """The raw stat writer, bounded by _STAT_MAX_DELTA. -> (old, new), the
    value before and after; (None, None) when there is nothing to move (a
    feeling with no target). The ONE place a stat's number is written."""
    delta = max(-_STAT_MAX_DELTA, min(_STAT_MAX_DELTA, int(delta)))
    if stat == "stress":
        row = conn.execute("MATCH (c:Character {id:$id}) RETURN c.stress", {"id": speaker_id})
        cur = (row.get_next()[0] if row.has_next() else 0) or 0
        new = max(0, min(100, cur + delta))
        conn.execute("MATCH (c:Character {id:$id}) SET c.stress=$s", {"id": speaker_id, "s": new})
        return cur, new
    if not target_id:
        return None, None
    edge = _STAT_EDGES[stat]
    row = conn.execute(
        f"MATCH (a:Character {{id:$a}})-[r:{edge}]->(b:Character {{id:$b}}) RETURN r.score",
        {"a": speaker_id, "b": target_id})
    if row.has_next():
        cur = row.get_next()[0] or 0
        new = max(-100, min(100, cur + delta))
        conn.execute(
            f"MATCH (a:Character {{id:$a}})-[r:{edge}]->(b:Character {{id:$b}}) SET r.score=$s",
            {"a": speaker_id, "b": target_id, "s": new})
    else:
        cur = 0
        new = max(-100, min(100, delta))
        conn.execute(
            f"MATCH (a:Character {{id:$a}}), (b:Character {{id:$b}}) "
            f"CREATE (a)-[:{edge} {{score:$s}}]->(b)",
            {"a": speaker_id, "b": target_id, "s": new})
    return cur, new


def _apply_stat(conn, speaker_id, target_id, stat, delta):
    """Move a stat by `delta` (bounded by _STAT_MAX_DELTA) and return its new
    value. The UNCAPPED writer: the conversation channel never calls this — it
    goes through apply_felt, which holds a feeling to the turn and day caps.
    What still calls it directly is a deed's own fixed consequence
    (handshake's feeding opinion), which is not a thing said in a talk."""
    return _write_stat(conn, speaker_id, target_id, stat, delta)[1]


def _feel_day(conn):
    """The game day (absolute minute // 1440) of the world clock — the day the
    cap's tally is kept under. -1 when no clock can be read, so an unreadable
    clock still caps (against one long 'day') rather than lifting the cap."""
    try:
        from db import drama_engine as _de      # lazy: no db import at load
        now = _de.now_abs(conn)                 # also notes the clock (db/when)
        if now:
            return int(now) // 1440
    except Exception:
        pass
    try:
        from db import when as _when
        now = _when.current_abs()
        if now is not None:
            return int(now) // 1440
    except Exception:
        pass
    return -1


def apply_felt(conn, observer_id, target_id, stat, delta, turn_cap=None):
    """THE ONE DOOR (apply_felt_detail does the work): -> (applied, new_value),
    the 2-tuple every talk caller and feelings_cap_probe unpack."""
    moved, new, _why = apply_felt_detail(conn, observer_id, target_id, stat,
                                         delta, turn_cap=turn_cap)
    return moved, new


def apply_felt_detail(conn, observer_id, target_id, stat, delta, turn_cap=None):
    """THE ONE DOOR for a feeling or stress the conversation channel moves —
    the bracket lane (execute_actions) and the structured `feelings` lane
    (execute_structured) both come through here, and nothing else in a talk
    writes these numbers (the referee no longer does, since 2026-10-05).

    `delta` is clamped to +/-FEEL_TURN_CAP, then to what is left of the game
    day's allowance: the running net for (day, observer, target, stat) — for
    stress (day, soul, 'self', 'stress'), `target_id` None — never leaves
    [-FEEL_DAY_CAP, +FEEL_DAY_CAP]. The tally counts what actually MOVED the
    number (a soul already at the ceiling spends none of it), and a write
    that throws gives its reservation back.

    -> (applied, new_value, why). `applied` is the signed change that really
    landed after every clamp; 0 (with new_value None) means capped out, or
    nothing to move (a score already at its bound), and the day's allowance
    was not spent. bf1107b P5 (user 11-05: "I don't get the asked section?" -
    a letter's attraction already at 100 read as a cap): `why` names what held
    the move short of `delta` - None (all of it landed), "turn_cap" (the
    turn's or the letter's own cap), "day_cap" (the game day's allowance),
    "bound" (the score at its floor or ceiling), "nothing" (nothing asked, or
    no target to move)."""
    try:
        asked = int(delta)
    except (TypeError, ValueError):
        return 0, None, "nothing"
    # turn_cap: a LETTER read moves up to letter_form.LETTER_FEEL_CAP (user 11-04); a talk turn 1.
    cap = FEEL_TURN_CAP if turn_cap is None else max(0, int(turn_cap))
    want = max(-cap, min(cap, asked))
    if not want:
        return 0, None, ("turn_cap" if asked else "nothing")
    day = _feel_day(conn)
    key = (day, observer_id, target_id or "self", stat)
    with _FEEL_LOCK:
        for k in [k for k in _FEEL_DAY_NET if k[0] < day]:
            del _FEEL_DAY_NET[k]                      # past days are forgotten
        net = _FEEL_DAY_NET.get(key, 0)
        applied = max(-FEEL_DAY_CAP - net, min(FEEL_DAY_CAP - net, want))
        if applied:
            _FEEL_DAY_NET[key] = net + applied        # reserve; settled below
    if applied != asked:
        print(f"[feel] {stat} {(observer_id or '')[:8]}->"
              f"{(target_id or 'self')[:8]}: asked {asked:+d}, "
              f"{applied:+d} allowed (day net {net:+d}/{FEEL_DAY_CAP})")
    if not applied:
        return 0, None, "day_cap"
    try:
        old, new = _write_stat(conn, observer_id, target_id, stat, applied)
    except Exception:
        with _FEEL_LOCK:
            _FEEL_DAY_NET[key] = _FEEL_DAY_NET.get(key, 0) - applied
        raise
    if old is None:                                   # nothing to move
        with _FEEL_LOCK:
            _FEEL_DAY_NET[key] = _FEEL_DAY_NET.get(key, 0) - applied
        return 0, None, "nothing"
    moved = new - old                                 # the score's own bounds
    if moved != applied:
        with _FEEL_LOCK:
            _FEEL_DAY_NET[key] = _FEEL_DAY_NET.get(key, 0) - applied + moved
    if not moved:                                     # already at its bound
        return 0, None, "bound"
    # What held a partial move short (bf1107b P5): the score's bound first
    # (it is the last clamp), then the day's allowance, then the turn's cap.
    why = ("bound" if moved != applied
           else "day_cap" if applied != want
           else "turn_cap" if want != asked else None)
    return moved, new, why


def reserve_day_allowance(conn, observer_id, target_id, stat, want):
    """The DAY's cap for a writer OUTSIDE the turn (the user, 2026-10-05: the
    referee may not go over the daily cap either) - the Reckoning's own
    stress and a courtship date's stakes. No per-turn clamp (they speak once,
    at the close); only the same day's net as apply_felt, on the same key.

    -> the part of `want` the day still allows (0 = capped out), already
    counted as spent; the caller writes it. Conservative by design: if the
    score's own bound then moves it less, the tally still counts it whole."""
    try:
        want = int(want)
    except (TypeError, ValueError):
        return 0
    if not want:
        return 0
    day = _feel_day(conn)
    key = (day, observer_id, target_id or "self", stat)
    with _FEEL_LOCK:
        for k in [k for k in _FEEL_DAY_NET if k[0] < day]:
            del _FEEL_DAY_NET[k]                      # past days are forgotten
        net = _FEEL_DAY_NET.get(key, 0)
        allowed = max(-FEEL_DAY_CAP - net, min(FEEL_DAY_CAP - net, want))
        if allowed:
            _FEEL_DAY_NET[key] = net + allowed
    if allowed != want:
        print(f"[feel] {stat} {(observer_id or '')[:8]}->"
              f"{(target_id or 'self')[:8]}: the close asked {want:+d}, "
              f"{allowed:+d} allowed (day net {net:+d}/{FEEL_DAY_CAP})")
    return allowed


# Every coin _give_gold moves, as (from, to, pence), for whoever must reckon
# it: the toll bar counts what the party handed its keeper in the talk
# (travel_api.note_toll_turn, which drains it after each turn). Bounded, so
# nothing keeps it growing when no toll is being settled.
GOLD_MOVES = collections.deque(maxlen=64)


def _give_gold(conn, a_id, b_id, amount):
    """Hand coin from one soul to another. A facade over db/purse.transfer
    (the ONE coin primitive): keep the name and signature, travel_api drains
    GOLD_MOVES and attempt_command_probe monkeypatches this function. A short
    purse gives what it has (partial), never below 0; returns the pence moved."""
    from db import purse as _purse      # lazy: this module imports no db at load
    moved = _purse.transfer(conn, ("char", a_id), ("char", b_id),
                            int(amount), "given in talk", partial=True)
    if moved <= 0:
        return 0
    GOLD_MOVES.append((a_id, b_id, moved))
    try:        # SUPPORTS (1.8): coin as a favour; the coin has already moved
        from db import supports as _supports
        _supports.note_gift(conn, a_id, b_id, moved)
    except Exception as exc:
        print(f"[supports] gift unnoted: {exc}")
    return moved


GIFTABLE_GARMENT_PREFIX = "gar_buy_"


def _bought_jewellery(raw):
    """True for a garment blob that is a Jeweler's bought good (its `good_key` is one of
    arms.JEWELLERY_GOODS)."""
    import json as _json
    try:
        blob = _json.loads(raw) if isinstance(raw, str) and raw else (raw or {})
    except Exception:
        return False
    if not isinstance(blob, dict):
        return False
    from db import arms as _arms
    return blob.get("good_key") in _arms.JEWELLERY_GOODS


def giftable_item(conn, cid, item_id):
    """The carried thing `cid` may hand over by hand -> (name, "") or
    (None, reason). It must be OWNED by him (OWNS_ITEM), and it is not a
    garment (clothes live in the wardrobe, worn or packed - never the satchel)
    nor part of the lord's light kit (`unsellable`: the household restocks
    those free every day, so passing them on would be a mint)."""
    import json as _json
    if not item_id:
        return None, "you do not carry that"
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
        "RETURN i.name, coalesce(i.blob, '')", {"c": cid, "i": item_id})
    if not res.has_next():
        return None, "you do not carry that"
    name, raw = res.get_next()
    from db import outfit_store as _ostore
    if _ostore.is_garment(raw):
        # A BOUGHT or commissioned piece (`gar_buy_`, clothes_shop.mint_for) is
        # the lord's to pass on; his own roll and plain riding set are the
        # household's, restocked free (and deleted by age), so never a gift.
        # The Jeweler's old silver goods (silver_ring, arm_ring) are minted as `item_<hex>`
        # garments that keep their `good_key` (arms.JEWELLERY_GOODS): jewellery the lord
        # BOUGHT is his to pass on exactly like a `gar_buy_` piece.
        if not str(item_id).startswith(GIFTABLE_GARMENT_PREFIX) \
                and not _bought_jewellery(raw):
            return None, "that is a garment, not a thing to hand over"
        # By HAND: on his back or on his person, never in a chest at home or
        # packed with a page (the picker lists only these: inventory_api
        # garments=1).
        try:
            gb = _json.loads(raw) if raw else {}
        except Exception:
            gb = {}
        if not isinstance(gb, dict) or gb.get("carrier") != cid \
                or gb.get("kept") not in (_ostore.CARRIED, _ostore.WORN):
            return None, "you do not carry that"
        return str(name or "a garment"), ""
    try:
        blob = _json.loads(raw) if raw else {}
    except Exception:
        blob = {}
    if isinstance(blob, dict) and blob.get("unsellable"):
        return None, "that is not yours to give away"
    return str(name or "something"), ""


def _rehome_garment(conn, a_id, b_id, item_id):
    """A garment that changed hands is the receiver's to wear: first off the
    giver's back (outfit_store.wear, the one writer - he is left bare in that
    slot, and `last` forgets it), then its blob says it is CARRIED by the
    receiver. Without this the edge moved but the blob still read 'worn by' /
    'packed with' the giver and she could never put it on. A non-garment is
    left alone."""
    from db import outfit_store as _os
    from db import wardrobe as _wd
    b = _wd._blob_of(conn, item_id)
    if b is None or not _os.is_garment(b):
        return
    rec = _os.load_outfit(conn, a_id) or {}
    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    on = [s for s, i in worn.items() if i.get("item_id") == item_id]
    old_last = rec.get("last") or {}
    last = {s: i for s, i in old_last.items()
            if i and i.get("item_id") != item_id}
    if on or len(last) != len(old_last):
        for s in on:
            del worn[s]
        _os.wear(conn, a_id, worn, station=rec.get("station"),
                 tag=rec.get("tag"), band=rec.get("band"),
                 last=last or None, off_kept=_os.CARRIED)
    b = _wd._blob_of(conn, item_id) or b      # wear() may have rewritten it
    b["kept"], b["carrier"] = _os.CARRIED, b_id
    # A GIFT she has yet to put on (db/dressing.receive_gift weighs it now,
    # gift_morning each morning after). Never for the player: he dresses by
    # his own chips.
    from db import dressing as _dr
    if _dr._is_player(conn, b_id):
        b.pop(_dr.GIFT_PENDING, None)
    else:
        b[_dr.GIFT_PENDING] = True
    _wd._set_blob(conn, item_id, b)


def _gift_worth(conn, item_id, receiver):
    """(the item's value in pence, extra deed facts) for a thing handed over. The facts name an
    engraving that is the RECEIVER'S own name: `engraved_cid:<cid>` and `engraved:<name>` (a
    comma is the facts' separator, so none is kept in a name)."""
    res = conn.execute("MATCH (i:ItemNode {id: $i}) RETURN coalesce(i.value, 0), "
                       "coalesce(i.blob, '')", {"i": item_id})
    if not res.has_next():
        return 0, []
    value, raw = res.get_next()
    facts = []
    try:
        import json as _json
        blob = _json.loads(raw) if raw else {}
        params = ((blob.get("values") or {}).get("params") or {}) if isinstance(blob, dict) else {}
        if params.get("engraved_kind") == "name" and params.get("engraved_cid") == receiver:
            nm = str(params.get("engraving") or "").replace("the name ", "", 1).replace(",", "")
            facts = [f"engraved_cid:{receiver}", f"engraved:{nm}"]
    except Exception:
        facts = []
    return int(value or 0), facts


def _give_item(conn, a_id, b_id, item_id, locations=None):
    """Hand a carried thing from one soul to another, openly: the OWNS_ITEM
    edge moves (post_engine._give_item, the item door) and the gift is noted
    through the SAME door as coin (supports.note_gift, item_name) - the gift
    deed, the receiver learns it. -> {ok, name, reason}; moves nothing and
    says why when `a_id` does not carry it or it cannot be given."""
    name, why = giftable_item(conn, a_id, item_id)
    if name is None:
        return {"ok": False, "name": "", "reason": why}
    from db import post_engine as _post
    _post._give_item(conn, item_id, b_id)
    _rehome_garment(conn, a_id, b_id, item_id)
    try:
        from db import supports as _supports
        # The gift's REAL value rides the ledger (visits.on_gift read 0d for a gold ring), and a
        # piece ENGRAVED WITH THE RECEIVER'S NAME says so in the deed's facts (the jeweller):
        # `engraved_cid:<cid>` is what deeds.severity_factor reads to double the gift's weight.
        value, extra = _gift_worth(conn, item_id, b_id)
        _supports.note_gift(conn, a_id, b_id, value, item_name=name, extra_facts=extra,
                             item_id=item_id)
    except Exception as exc:
        print(f"[supports] item gift unnoted: {exc}")
    # A garment: she puts it on now when she is warm to the giver (the regard
    # the gift deed has just moved), else keeps it for the morning.
    # ...from where she STANDS: the live map (a companion travelling with the lord is in a town
    # inn, not in the castle bedroom her LOCATED_IN edge still names, and the gown she puts
    # off must not be teleported into the castle chest - review 2026-11-12).
    if locations is None:
        try:
            import move_engine as _me_gift
            locations = _me_gift._get_locations()
        except Exception:
            locations = None
    from db import dressing as _dr
    _dr.receive_gift(conn, b_id, a_id, item_id, locations=locations)
    return {"ok": True, "name": name, "reason": ""}


def execute_actions(conn, speaker, raws, present_by_name):
    """Run each parsed command; return a list of result dicts for the payload.

    A stat may be moved at most once per turn (no machine-gunning +trust).
    """
    results = []
    stats_done = set()
    for raw in raws:
        if not raw:
            continue

        # 1) STAT: [trust > player > +1] / [stress > +2]
        st = _parse_stat(raw)
        if st:
            stat, target, delta = st
            # `value` is the delta that LANDED (apply_felt: the turn clamp,
            # then the game day's allowance) — 0 on any entry that moved
            # nothing, so a reader never shows a feeling that did not change.
            entry = {"verb": stat, "target": target or "", "kind": "stat",
                     "ok": True, "note": "", "value": 0}
            if stat in stats_done:
                entry.update(ok=False, note="stat already moved this turn")
            elif stat == "stress":
                try:
                    applied, nv = apply_felt(conn, speaker["id"], None,
                                             "stress", delta)
                    if not applied:
                        continue        # capped out for the day: no change, no entry
                    stats_done.add(stat)
                    entry.update(value=applied, note=f"stress -> {nv}",
                                 self=True)
                except Exception as e:
                    entry.update(ok=False, note=f"err:{e}")
            else:
                cid, cname = _resolve(target, present_by_name)
                if not cid:
                    entry.update(ok=False, note="no present target")
                else:
                    try:
                        applied, nv = apply_felt(conn, speaker["id"], cid,
                                                 stat, delta)
                        if not applied:
                            continue    # capped out for the day: no change, no entry
                        stats_done.add(stat)
                        # target_id rides along so a reader (the client's
                        # "liked that" notice) names the soul by cid, not word.
                        entry.update(value=applied, target=cname,
                                     target_id=cid,
                                     note=f"{stat}->{cname} = {nv}")
                    except Exception as e:
                        entry.update(ok=False, note=f"err:{e}")
            results.append(entry)
            continue

        # 2) MOOD: [mood:angry] / [mood angry]
        mm = re.match(r"\s*mood\b[\s:>=,-]*([a-zA-Z]+)", raw, re.I)
        if mm:
            val = mm.group(1).lower()
            ok = val in _MOODS
            results.append({"verb": "mood", "target": "", "kind": "mood",
                            "ok": ok, "value": val,
                            "note": "" if ok else "unknown mood (ignored)"})
            continue

        # 2b) WHISPER: a STICKY voice toggle. [whisper] drops the voice and it
        #     STAYS low until [whisper off] / [speak up]. Mirrors the JSON
        #     'whisper' key; the caller persists the whisper state.
        wl = raw.strip().lower()
        if re.match(r"(whisper|hush|murmur|speak|aloud|lower)\b", wl):
            if wl.startswith(("speak", "aloud")):
                val = False                    # "speak up" / "aloud" -> normal voice
            elif re.search(r"\b(off|up|out|normal|normally|loud|louder)\b", wl):
                val = False                    # "whisper off"
            else:
                val = True                     # "whisper"/"hush"/"murmur"/"lower voice"
            results.append({"verb": "whisper", "target": "", "kind": "whisper",
                            "ok": True, "value": val,
                            "note": "whisper on" if val else "whisper off"})
            continue

        # 2c-pre) LEAD: [follow me] / [come with me] — the speaker asks the
        #     PLAYER to walk with THEM (walk-and-talk S6). MUST be sniffed
        #     before the follow branch: "follow me" would otherwise arm the
        #     speaker as a tail on the player — exactly backwards.
        if re.match(r"(?:follow me|come(?:\s+(?:along|with))?\s*(?:with\s+)?me"
                    r"|walk with me|lead)\b", wl):
            results.append({"verb": "lead", "target": "", "kind": "lead",
                            "ok": True, "value": True,
                            "note": "asks the player to walk with them"})
            continue

        # 2c-pre2) GOTO: [go to the Great Hall] — the speaker means to truly
        #     walk somewhere (the caller resolves the place against what
        #     their feet can reach and begins the leader-walk).
        gm2 = re.match(r"(?:go|goto|head|make|walk)\b"
                       r"(?:\s+(?:to|for|toward|towards))?\s+(.+)", wl)
        if gm2 and gm2.group(1).strip():
            results.append({"verb": "goto", "target": gm2.group(1).strip(),
                            "kind": "goto", "ok": True,
                            "note": f"means to go to {gm2.group(1).strip()}"})
            continue

        # 2c) FOLLOW: [follow] commits the speaker to keeping on the player's
        #     heels (the server-driven tail); [follow off] / [stay behind]
        #     releases it. Sticky like whisper; the caller arms the tail.
        if re.match(r"(follow|accompany|stay behind)\b", wl):
            val = not (wl.startswith("stay behind")
                       or re.search(r"\b(off|stop|no (?:more|longer))\b", wl))
            results.append({"verb": "follow", "target": "", "kind": "follow",
                            "ok": True, "value": val,
                            "note": "falls in behind" if val else "stays behind"})
            continue

        verb, target = _first_word(raw)
        base = verb[:-1] if (verb.endswith("s") and verb[:-1] in
                             (_EMOTES | _POSE_VERBS | _END_VERBS | _INVITE_VERBS)) else verb

        # A rise IS a stand. [rise], [rise from the bench], [get up] and
        # [stand up] all mean one thing: the body leaves its seat. Normalize
        # to the bare executor verb so the pose lane below claims it — left
        # alone, "stand" would fall to the EMOTE lane and play a 0.1m bob
        # while the server still believed the soul was seated.
        if base == "get" and re.match(r"^\s*up\b", target or "", re.I):
            base, target = "stand", ""
        elif base == "rise":
            base, target = "stand", ""
        if base == "stand":
            target = re.sub(r"^\s*(?:up|back up|from\b.*|to\s+(?:my|her|his|their)\s+feet\b.*)\s*$",
                            "", target or "", flags=re.I)

        # 3) END: [farewell] / [end] / [goodbye]
        if base in _END_VERBS:
            results.append({"verb": base, "target": "", "kind": "end", "ok": True, "note": "ends parley"})
            continue

        # 4) INVITE: [invite William]  (wave only counts if a target follows)
        if base in _INVITE_VERBS and (base != "wave" or target):
            cid, cname = _resolve(target, present_by_name)
            results.append({"verb": "invite", "target": cname or target, "kind": "invite",
                            "ok": bool(cid), "value": cid,
                            "note": (f"invite {cname}" if cid else "no present target")})
            continue

        # 5) COIN: [give 5 gold to Fiona]
        if base in _GIVE_VERBS:
            gm = re.search(r"(\d+)\s*(?:gold|coin|coins|sovereign|sovereigns|pennies|penny|marks?)",
                           target, re.I)
            cid, cname = _resolve(re.sub(r".*?\bto\b", "", target) or target, present_by_name)
            entry = {"verb": "give", "target": cname or "", "kind": "gold", "ok": False, "note": ""}
            if gm and cid:
                try:
                    moved = _give_gold(conn, speaker["id"], cid, int(gm.group(1)))
                    entry.update(ok=moved > 0, value=moved, target_id=cid,
                                 note=f"{moved} gold -> {cname}" if moved else "no coin to give")
                except Exception as e:
                    entry.update(note=f"err:{e}")
            else:
                entry.update(kind="gesture", ok=True, note="offered (narrative)")
            results.append(entry)
            continue

        # 6) DOOR (The Stage M4): the wood truly moves — parley_turn resolves
        #    the named room and act_engine executes (gaol iron and ownership
        #    refuse inside the primitive).
        if base in _DOOR_VERB_MAP and (
                base in ("bolt", "bar", "latch", "unbolt", "unbar", "unlatch")
                or _DOOR_WORD_RE.search(target or "")):
            results.append({"verb": base, "act": _DOOR_VERB_MAP[base],
                            "target": _clean_target(target), "kind": "door",
                            "ok": True, "note": ""})
            continue

        # 6c) CONTACT: [touch Fiona] / [stroke her hair] / [punch Godwin]
        #    / [kick the bench] — one body reaching another (or a thing),
        #    landing without asking. NOT kiss: the pose epic moved that to
        #    _HANDSHAKE_VERBS below, where it is asked and her reply decides.
        #    (This comment named it as a contact example long after it stopped
        #    being one, and a probe was written from the comment.)
        if base in _CONTACT_VERBS:
            # STROKE IS FOLDED INTO CARESS (2026-10-07): mechanically the same
            # hand (love, stress, minor fence, line); only the verb word and an
            # arm animation differed. Still accepted, read as a caress.
            if base == "stroke":
                base = "caress"
            results.append({"verb": base, "target": _clean_target(target),
                            "kind": "contact", "ok": True,
                            "violent": base in _VIOLENT_CONTACT, "note": ""})
            continue
        if base in _HANDSHAKE_VERBS:
            _staged = base != "wrestle"
            results.append({"verb": base, "target": _clean_target(target),
                            "kind": "handshake", "ok": _staged,
                            "note": ("" if _staged
                                     else "the ring can wait")})
            continue

        # 6d) POSE ANSWER / RELEASE (held-pose epic): [take the embrace]
        #    accepts a reach aimed at you this turn; [let go] / [step back] /
        #    [pull away] refuses it — or, with no reach pending, breaks the
        #    pose you stand in. parley_turn settles both.
        if base == "take":
            results.append({"verb": "take", "target": _clean_target(target),
                            "kind": "pose_answer", "accept": True,
                            "ok": True, "note": ""})
            continue
        if (base, (target or "").strip().lower()) in (
                ("let", "go"), ("pull", "away"), ("step", "back")):
            results.append({"verb": base, "kind": "pose_release",
                            "ok": True, "note": ""})
            continue

        # 6b) GAZE: [gaze at X] is an emote WITH a target — the body truly
        #    TURNS toward whoever or whatever is named (the client resolves
        #    the name against the player, the room's souls and its
        #    furnishings). Kept out of the pose lane on purpose: a gaze
        #    claims no station and costs nothing; it used to fall into the
        #    pose resolver and die silently on any target that was a person.
        if base == "gaze":
            results.append(_gaze_row(_clean_target(target)))
            continue

        # 6c) STATION: [approach <name>] / [withdraw to the door] / [linger by
        #     the door] — the two coarse placements that name a person or a
        #     threshold rather than a furnishing (see _STATION_VERBS).
        if base in _STATION_VERBS:
            results.append({"verb": base, "target": _clean_target(target),
                            "kind": "station", "ok": True,
                            "value": _STATION_VERBS[base], "note": ""})
            continue

        # 7) POSE (real): [sit on chair] / [lie on bed] — a POSE verb WITH
        #    an object target. Bare sit/gaze fall through to EMOTE below;
        #    bare STAND is a real pose (rising claims nothing), never a bob.
        if base in _POSE_VERBS and (target or base == "stand"):
            results.append({"verb": base, "target": _clean_target(target), "kind": "pose",
                            "ok": True, "move": _POSE_TO_MOVE.get(base),
                            "note": ""})
            continue

        # 7) EMOTE: [shy] / [nod] / [bow to Fiona]
        if base in _EMOTES:
            results.append({"verb": base, "target": _clean_target(target), "kind": "emote",
                            "ok": True, "note": ""})
            continue

        results.append({"verb": base, "target": target, "kind": "unknown",
                        "ok": False, "note": "unknown verb (ignored)"})
    return results


# ---------------------------------------------------------------------------
# THE STRUCTURED TURN (Epic A — docs/deed_channel_contract.md)
#
# The NPC's deeds arrive as `acts` (+ `feelings`, `mood`, `voice`,
# `reply_to_offer`), every target an id from the turn's DeedMenu
# (db/deed_menu.py). Prose never changes the world: `speech` and `beat` are
# flavour, and a bracket found in either is stripped and logged, NEVER run.
# execute_structured hands back the SAME result dicts execute_actions does, so
# every consumer in parley_turn keeps one shape; where an id was resolved the
# dict carries it (`target_id`, `asset_id`/`slot`, `door_room_id`,
# `place_id`) and the consumer uses it instead of any word.
# ---------------------------------------------------------------------------

_STAR_SPAN_RE = re.compile(r"\*([^*]+)\*")
_ANY_BRACKET_RE = re.compile(r"\[[^\[\]]*\]")
_VOICE_TAG_WORDS = (
    r"(?:whisper|whispering|whispers|normal|voice|low|soft|quiet)"
    r"(?:\s+(?:whisper|whispering|whispers|normal|voice|low|soft|quiet))*"
)
_VOICE_TAG_RE = re.compile(
    rf"<\s*/?\s*{_VOICE_TAG_WORDS}\s*/?\s*>",
    re.IGNORECASE,
)
_VOICE_PAREN_RE = re.compile(
    rf"^\s*(\(\s*{_VOICE_TAG_WORDS}\s*\))[\s:,.\-]*",
    re.IGNORECASE,
)
_VOICE_LEAK_RE = re.compile(r"\s*(whisper|normal)\b[\s:,.\-]*")


# Scripts this world never writes. A model line once carried a Devanagari
# token (a Hindi word before "days past"); a run of these is cut from speech
# and beat. Latin, Latin-1, Latin Extended (Ae/Eth/Thorn, accents - real names
# such as Saethryth use them), punctuation, dashes and quotes sit outside it.
_ALIEN_SCRIPT_RE = re.compile(
    "[\u0370-\u058f\u0590-\u08ff\u0900-\u0fff\u1000-\u109f\u10a0-\u10ff"
    "\u1100-\u139f\u1780-\u17ff\u2e80-\u2fdf\u3040-\u31ff\u3400-\u4dbf"
    "\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\uff66-\uffdc"
    "\U00020000-\U0002fa1f]+")


def structured_hygiene(speech, beat, tag="deeds"):
    """-> (speech, beat, strays). Contract hygiene for a structured turn:
    a `[…]` in speech or beat is stripped and logged, never executed; a
    `*…*` span in speech is moved to the end of the beat."""
    speech = speech or ""
    beat = beat or ""
    strays = []
    # Strip angle-bracket voice tags anywhere in speech (<whisper>, </whisper>, etc.)
    # and parenthesised voice markers at the start of speech ((whispering) ...).
    # Square brackets ([whisper], [whisper off]) are actions the bracket parser
    # reads, so square brackets are left alone here.
    found_tags = _VOICE_TAG_RE.findall(speech)
    if found_tags:
        for vt in found_tags:
            print(f"[deeds] voice tag in speech: {vt!r}")
        speech = _VOICE_TAG_RE.sub(" ", speech)
        speech = re.sub(r"[ \t]{2,}", " ", speech)
        speech = re.sub(r"\s+([,.;:!?])", r"\1", speech).strip()
    while True:
        _vp = _VOICE_PAREN_RE.match(speech)
        if not _vp:
            break
        vptag = _vp.group(1).strip()
        print(f"[deeds] voice tag in speech: {vptag!r}")
        speech = speech[_vp.end():]
        speech = re.sub(r"[ \t]{2,}", " ", speech)
        speech = re.sub(r"\s+([,.;:!?])", r"\1", speech).strip()
    # The VOICE KEY'S VALUE LEAKED INTO SPEECH (live smoke 09-28: speech
    # "whisper" / "whisper *leans in* I am here" with voice "whisper"). The
    # model writes the lower-case key value; real speech opens with a
    # capital, so only the lower-case word is taken.
    _vl = _VOICE_LEAK_RE.match(speech)
    if _vl:
        print(f"[deeds] voice word in speech: {_vl.group(1)!r}")
        speech = speech[_vl.end():]
    for field in ("speech", "beat"):
        text = speech if field == "speech" else beat
        _alien = _ALIEN_SCRIPT_RE.findall(text)
        if _alien:
            for a in _alien:
                print(f"[deeds] non-Latin script in {field}: {a!r}")
            text = _ALIEN_SCRIPT_RE.sub("", text)
            text = re.sub(r"[ \t]{2,}", " ", text)
            text = re.sub(r"\s+([,.;:!?])", r"\1", text).strip()
        found = _ANY_BRACKET_RE.findall(text)
        if found:
            for b in found:
                print(f"[deeds] stray bracket: {b}")
                strays.append(b)
            text = _ANY_BRACKET_RE.sub("", text)
            text = re.sub(r"[ \t]{2,}", " ", text)
            text = re.sub(r"\s+([,.;:!?])", r"\1", text).strip()
        # A voice tag in the beat, or a stray angle bracket opening or closing
        # either field ("<Lucy breaks the kiss with a gasp..."). Only VOICE
        # tags are cut whole: a blanket `<[^>]*>` would delete a beat the
        # model wrapped entire in angle brackets, and voice_tag_probe pins
        # that unrelated tags are left alone.
        text = _VOICE_TAG_RE.sub(" ", text)
        text = re.sub(r"^<+\s*", "", text)
        text = re.sub(r"\s*>+$", "", text)
        text = re.sub(r"[ \t]{2,}", " ", text)
        text = re.sub(r"\s+([,.;:!?])", r"\1", text).strip()
        if field == "speech":
            speech = text
        else:
            beat = text
    spans = [s.strip() for s in _STAR_SPAN_RE.findall(speech) if s.strip()]
    if spans or "*" in speech:
        for s in spans:
            print(f"[deeds] stray beat: {s}")
        speech = _STAR_SPAN_RE.sub(" ", speech).replace("*", "")
        speech = re.sub(r"[ \t]{2,}", " ", speech)
        speech = re.sub(r"\s+([,.;:!?])", r"\1", speech).strip()
        beat = " ".join([beat.replace("*", "").strip()] + spans).strip()
    return speech, beat, strays


# The `offer` act's vocabulary. MIRROR: db/deed_menu.OFFER_WHATS and
# db/contact_engine.HANDSHAKE_WHATS (restated: no db import here; the
# handshake probe pins all three equal).
_OFFER_WHATS = {"hug", "embrace", "kiss", "dance", "arm", "hold_hands",
                "lie_beside", "be_intimate", "lie_together",
                # consensual feeding (vampires R6) — gated per person by the
                # menu (feed_offers) and by handshake.feeding_open
                "offer_neck", "ask_drink"}
# The feeding offers (vampires R6): offered only to the targets the menu's
# `feed_offers` lists for each (db/deed_menu), never through the plain enum.
_FEEDING_WHATS = {"offer_neck", "ask_drink"}

# THE BITE (vampires V6): the kinds a vampire NPC's `bite` act may carry.
# Never a kill from an act (the player is never killed by an NPC's act, and
# a death mid-talk is the player's own deed alone).
_BITE_ACT_KINDS = ("drain", "turn")
# ORCHESTRATOR TEXT — placeholders. The third-person line a landed NPC bite
# leaves in the shared transcript ({a} the biter, {b} the bitten).
BITE_ACT_LINES = {
    "drain": "*{a} sinks their teeth into {b}'s throat and drinks.*",
    "turn": "*{a} sinks their teeth into {b}'s throat and drinks deep.*",
}
# Legacy alias (contact_engine.LEGACY_WHATS, restated): the what it now means.
# bf1107b P2: "intercourse" is the model-facing name of lie_together.
_OFFER_LEGACY = {"lie_with": "lie_together", "intercourse": "lie_together"}

_DOOR_DO_ACT = {"open": "open_door", "close": "close_door",
                "bolt": "bolt_door", "unbolt": "unbolt_door",
                "lock": "lock_door", "unlock": "unlock_door"}
_STRUCT_POSE_VERBS = {"sit", "lie", "kneel", "warm", "gaze", "work"}
# A kneel's `do` (its manner). MIRROR: db/pose_book.KNEEL_MANNERS.
_KNEEL_DOS = ("pray", "homage")
# The `place` act's `do` values. MIRROR: db/bind_rules.PLACE_DOS (restated: no
# db import here; the place probe pins the two equal).
_PLACE_DOS = ("front", "behind", "beside")


# The acts an accepted arm-wrestle drops from the same turn (see
# execute_structured): going, leading, leaving the talk, giving, trying someone.
_BOUT_ACCEPT_DROPS = frozenset({"go", "lead", "withdraw", "give", "attempt"})
# The acts a CHALLENGE (an `arm_wrestle` act issued) drops from the same turn:
# her stake must stay in her purse until they answer, and she must not walk out
# or end the talk with the challenge pending. `leave_room` is cleared too (below).
_BOUT_ISSUE_DROPS = frozenset({"give", "offer", "withdraw", "farewell", "go",
                               "lead"})


def _arm_wrestle_issue(a, menu, _real):
    """-> (target_cid, stake) when `a` is a valid arm_wrestle challenge
    under the menu's own gate (target among menu['arm_wrestle_targets'], stake
    an integer 0..her purse), else None. A stake above her purse is refused,
    never trimmed: a stake never silently becomes another sum."""
    if not isinstance(a, dict) or str(a.get("verb") or "").strip().lower() \
            != "arm_wrestle":
        return None
    tid = _real(a.get("target"))
    if not tid or tid not in (menu.get("arm_wrestle_targets") or ()):
        return None
    try:
        stake = int(a.get("stake") or 0)
    except (TypeError, ValueError):
        return None
    purse = menu.get("purse")
    if stake < 0 or stake > (int(purse) if purse is not None else 0):
        return None
    return tid, stake


_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _gaze_row(target, target_id=None, free=None):
    """THE ONE GAZE ROW: an emote WITH a target, the body turning toward
    whoever or whatever is named. The bracket lane's [gaze at X] (step 6b of
    execute_actions) and the structured `gaze` act's held look both come
    through here. `free` (structured only) is True when the target is not a
    person: a furnishing's name or plain words, which the client keeps as
    free text."""
    row = {"verb": "gaze", "kind": "emote", "ok": True, "target": target}
    if free is not None:
        row.update(target_id=target_id, free=bool(free), value="gaze")
    row["note"] = ""
    return row


def _word_hit(key, form):
    """A clear containment match, either way, on word boundaries."""
    if not key or not form or len(key) < 3:
        return False
    if key == form:
        return True
    try:
        return bool(re.search(r"\b" + re.escape(key) + r"\b", form)
                    or (len(form) >= 3
                        and re.search(r"\b" + re.escape(form) + r"\b", key)))
    except re.error:
        return False


def resolve_gaze(raw, menu, names=None):
    """THE HELD LOOK'S TARGET (the verb fence, 2026-11-10) -> None for an empty
    target, else {"kind": "person"|"station"|"words", "id", "text"}, in this
    order: an id this turn's menu knows (an alias, or a real id - the
    json_object fallback's habit) for a person or a station; else the name of
    a person present (case-insensitive, a clear containment match either way;
    two souls matching is ambiguous and reads as words); else a furnishing's
    name in the room (several slots of one furnishing are one name); else the
    words themselves ("the treeline"). Control characters are stripped and the
    words kept to 60 characters."""
    menu = menu or {}
    t = _CTRL_RE.sub("", str(raw or "")).strip()[:60].strip()
    if not t:
        return None
    alias = menu.get("alias") or {}
    people = {p["id"]: p for p in menu.get("people") or [] if p.get("id")}
    stations = {s["id"]: s for s in menu.get("stations") or [] if s.get("id")}
    rid = alias.get(t, t)
    if rid in people:
        return {"kind": "person", "id": rid, "text": t}
    if rid in stations:
        return {"kind": "station", "id": rid, "text": t}
    names = dict(names or {})
    names.update(menu.get("names") or {})
    key = _clean_target(t)
    low = t.lower()

    def _forms(*words):
        out = set()
        for w in words:
            w = (w or "").strip().lower()
            if w:
                out.add(w)
                out.add(re.sub(r"^(?:the|an?)\s+", "", w))
        return {f for f in out if f}
    hits = set()
    for pid, p in people.items():
        forms = _forms(p.get("label"), names.get(pid))
        if key in forms or low in forms:
            hits.add(pid)
    if not hits:
        # A PERSON is matched more strictly than a furnishing: her whole name
        # inside the words ("the chair beside Halla of Deepford"), or the
        # words being one of the names she goes by BEFORE any "of ..." (her
        # given name, her title). Never the place she is OF: a look at
        # "Deepford" on the road is the town, not Halla of Deepford.
        def _name_hit(k, form):
            if not k or not form or len(k) < 3:
                return False
            try:
                if re.search(r"\b" + re.escape(form) + r"\b", k):
                    return True
            except re.error:
                return False
            head = re.split(r"\s+of\s+", form, 1)[0].split()
            return (" " not in k) and k in [w for w in head if len(w) >= 3]
        for pid, p in people.items():
            if any(_name_hit(key, f) or _name_hit(low, f)
                   for f in _forms(p.get("label"), names.get(pid))):
                hits.add(pid)
    if len(hits) == 1:
        return {"kind": "person", "id": next(iter(hits)), "text": t}
    if len(hits) > 1:
        return {"kind": "words", "id": None, "text": t}
    by_label = {}
    for sid_, s in sorted(stations.items()):
        forms = _forms(s.get("label"))
        if key in forms or low in forms or any(_word_hit(key, f)
                                               for f in forms):
            by_label.setdefault((s.get("label") or "").lower(), []).append(sid_)
    if len(by_label) == 1:
        ids = next(iter(by_label.values()))
        # A window among the slots of one name is the one a gaze steps to.
        pick = next((i for i in ids if "gaze" in (stations[i].get("verbs")
                                                  or ())), ids[0])
        return {"kind": "station", "id": pick, "text": t}
    return {"kind": "words", "id": None, "text": t}


def _pick_pool_station(conn, actor_id, speaker, room_id, pool, fallback_tid):
    """Resolve a collapsed furniture pool to the nearest free concrete slot."""
    if not pool:
        return fallback_tid
    occ, now_min = {}, 0
    if conn and room_id:
        try:
            from db import drama_engine as _de_ps, pose_book as _pb_ps
            now_min = int(_de_ps.now_abs(conn) or 0)
            occ = _pb_ps.occupants(conn, room_id, now_min)
        except Exception:
            occ = {}
    free = []
    for p in pool:
        pid = p.get("id")
        if not pid:
            continue
        m = re.match(r"^(.*):([a-c])$", str(pid))
        base, slot = (m.group(1), m.group(2)) if m else (pid, None)
        rows = occ.get(base, ())
        if (slot not in {s for c, s in rows if c != actor_id}) if slot else not any(c != actor_id for c, _ in rows):
            free.append(p)
    if not free:
        return fallback_tid
    sx = speaker.get("x") if isinstance(speaker, dict) else None
    sz = speaker.get("z") if isinstance(speaker, dict) else None
    if (sx is None or sz is None) and conn and room_id and actor_id:
        try:
            from db import pose_book as _pb_ps
            rec = _pb_ps.get(conn, actor_id, now_min)
            if rec and rec.get("room") == room_id and rec.get("asset"):
                import act_engine as _ae_ps
                hit = next((a for a in (_ae_ps.affordances_for(conn, room_id).get("assets") or ())
                            if a.get("id") == rec["asset"]), None)
                if hit:
                    sx, sz = hit.get("x"), hit.get("z")
        except Exception:
            pass
    if isinstance(sx, (int, float)) and isinstance(sz, (int, float)):
        xy = [(i, p) for i, p in enumerate(free)
              if isinstance(p.get("x"), (int, float)) and isinstance(p.get("z"), (int, float))]
        if xy:
            return min(xy, key=lambda ip: ((ip[1]["x"] - sx) ** 2 + (ip[1]["z"] - sz) ** 2, ip[0]))[1]["id"]
    return free[0]["id"]


def execute_structured(conn, speaker, turn, menu, names=None, tag="deeds",
                       looks=None, locations=None):
    """Run a structured turn's `acts`, `feelings`, `mood`, `voice` and
    `reply_to_offer`; return execute_actions-shaped result dicts.

    THE VERB FENCE (2026-11-10). A turn sampled under the json_schema grammar
    (`turn["grammar"] == "json_schema"`) carries a catch-all act variant, so
    every act is first held to THIS turn's menu (deed_menu.act_allowed): one
    the menu does not offer is DROPPED - not run, not defaulted, never mapped
    onto another verb - except a verb that is itself an EXPRESSION, which is
    taken as that emote. A turn without the key (the json_object fallback,
    hand-built turns) runs exactly as before.

    `looks` (cid -> held look) is the talk's memory of where each speaker's
    eyes rest (sess.looks); a `gaze` that changes nothing writes no row. None
    = a throwaway (every caller that keeps no talk).

    Executed HERE (as execute_actions does): stat moves, coin. Everything
    else is a result dict the consumer (parley_turn.resolve_turn) enacts
    through the lane it already owns — pose, door, contact, follow, goto...
    Kinds the later phases wire: "handshake" (offer — A2), "pose_release"
    (let_go — A2), "consume" (drink/eat — A4).

    Every id the model returns is an ALIAS (db/deed_menu.py: `s3`, `c1`,
    `p2`, the player `c0`); each is mapped back to the REAL id FIRST, and
    everything below runs on real ids exactly as before. A real id (the
    json_object fallback's old habit) maps to itself."""
    menu = menu or {}
    turn = turn or {}
    _alias = menu.get("alias") or {}

    def _real(v):
        # deed_menu.real_id, restated (no db import here).
        return _alias.get(v, v) if isinstance(v, str) else v
    names = dict(names or {})
    names.update(menu.get("names") or {})
    people = {p["id"]: p for p in menu.get("people") or []}
    members = set(menu.get("members") or ())
    stations = {s["id"]: s for s in menu.get("stations") or []}
    doors = {d["id"]: d for d in menu.get("doors") or []}
    places = {p["id"]: p for p in menu.get("places") or []}
    results = []

    def _unknown(verb, tid):
        print(f"[deeds] unknown target: {verb} -> {tid!r} "
              f"({speaker.get('name')})")

    def _person(tid):
        return names.get(tid) or (people.get(tid) or {}).get("label") or ""

    # --- the answer to an offer (the reach settles on it) -------------------
    rto = turn.get("reply_to_offer")
    _off_plot = menu.get("offer_to_me")
    if isinstance(_off_plot, dict) and _off_plot.get("kind") == "plot_ask":
        # C5: a plot proposition is answered by the soul's own verdict, never a hand-hold
        if rto in ("accept", "decline", "report"):
            results.append({"verb": "plot_answer", "kind": "plot_answer", "verdict": rto,
                            "plot_id": str(_off_plot.get("plot_id") or ""),
                            "role": str(_off_plot.get("role") or ""),
                            "job": str(_off_plot.get("job") or ""),
                            "asker_id": str(_off_plot.get("from") or ""),
                            "ok": True, "note": "reply_to_offer"})
    elif isinstance(_off_plot, dict) and _off_plot.get("kind") == "rite_ask":
        # Living Towns (stand_godfather) & Babies Epic (ask_godparent): answered via reply_to_offer
        if rto in ("accept", "decline"):
            results.append({"verb": "rite_answer", "kind": "rite_answer", "verdict": rto,
                            "rite_id": str(_off_plot.get("rite_id") or ""),
                            "what": str(_off_plot.get("what") or ""),
                            "child": str(_off_plot.get("child") or ""),
                            "asker_id": str(_off_plot.get("from") or ""),
                            "ok": True, "note": "reply_to_offer"})
    elif isinstance(_off_plot, dict) and _off_plot.get("what") == "offer_drink":
        if rto == "accept":
            try:
                from db import keep_table as _kt_od
                _odr = _kt_od.offer_drink_to(conn, _off_plot.get("from"), speaker.get("id"),
                                             menu.get("room_id"), item_id=_off_plot.get("item_id"),
                                             locations=locations)
                results.append({"verb": "offer_drink", "target": _person(_off_plot.get("from")),
                                "target_id": _off_plot.get("from"), "kind": "consume",
                                "ok": bool(_odr.get("ok")), "value": _odr.get("trait"),
                                "history_line": _odr.get("history_line"), "note": "reply_to_offer"})
            except Exception as _odx:
                print(f"[deeds] offer_drink reply skipped: {_odx}")
    elif rto in ("accept", "decline") and menu.get("offer_to_me"):
        _off = menu["offer_to_me"]
        if rto == "accept":
            results.append({"verb": "take", "target": _person(_off.get("from")),
                            "target_id": _off.get("from"),
                            "kind": "pose_answer", "accept": True,
                            "ok": True, "note": "reply_to_offer"})
        else:
            results.append({"verb": "decline", "kind": "pose_release",
                            "target_id": _off.get("from"),
                            "ok": True, "note": "reply_to_offer"})

    # --- acts ----------------------------------------------------------------
    _tried = False             # one `attempt` a turn
    _acts_in = [x for x in (turn.get("acts") or [])[:3] if isinstance(x, dict)]
    # THE VERB FENCE (2026-11-10): the grammar's catch-all lets any verb spell
    # out whole, and a real verb through WITHOUT its required fields or with a
    # target the old fence refused (out of reach, a romance-barred manner, a
    # place not offered). So the menu is held HERE, exactly as the fence held
    # it, before anything runs: a refused act costs nothing and says nothing.
    if turn.get("grammar") == "json_schema":
        _kept = []
        try:
            from db import deed_menu as _dm_vf
            _variants = _dm_vf.act_variants(menu)
            _person_aliases = {_dm_vf.alias_for(menu, p) for p in people}
        except Exception as _vfx:
            # Fail CLOSED: an act the fence cannot judge does not run.
            print(f"[{tag}] verb fence unavailable, every act dropped: {_vfx}")
            _variants = None
        for a in _acts_in if _variants is not None else ():
            a = dict(a)
            verb = str(a.get("verb") or "").strip().lower()
            a["verb"] = verb
            why = _dm_vf.act_refusal(menu, a, _variants)
            # NO SPELLING RETRY for the child deed (user, 11-11): the model is
            # shown only `intercourse` (contact_engine.MODEL_WHAT_NAMES, 11-07,
            # because it read `lie_together` as "go and lie down"). A model
            # that writes lie_together / lie_with off the menu most likely
            # means lying down, so it is refused, never read as intercourse.
            if why is None:
                _kept.append(a)
                continue
            if verb in ("offer", "touch"):
                # THE ATTEMPT ON A CHILD STILL GOES ON THE BOOK (11-11): a
                # romantic offer or hand the romance bar refuses (a minor, or
                # an unknown age) is not dropped here in silence - it goes on
                # to its own branch below, which refuses it (the offer) or
                # makes it a plain touch (the hand) AND records the attempt
                # (crime_actions.record_child_wrong; 13-15 records nothing).
                # Before the catch-all the grammar could not write it at all.
                # wrongs_probe E. A check that throws drops it (closed).
                try:
                    from db import contact_engine as _ce_vf
                    _tid_vf = _real(a.get("target"))
                    if verb == "offer":
                        _mn_vf = str(a.get("what") or "").strip().lower()
                        _mn_vf = _OFFER_LEGACY.get(_mn_vf, _mn_vf)
                    else:
                        _mn_vf = str(a.get("do") or "").strip().lower()
                        _mn_vf = "caress" if _mn_vf == "stroke" else _mn_vf
                    # A hand is demoted to a PLAIN touch below, and that
                    # touch then runs: kept only if the menu offers a plain
                    # touch at them (reach, room). An offer's branch only
                    # ever refuses, so it needs no such test.
                    if _tid_vf in people and _ce_vf.romance_refused(
                            conn, _mn_vf, speaker.get("id"), _tid_vf) and (
                            verb == "offer" or _dm_vf.act_refusal(
                                menu, dict(a, do="touch"), _variants) is None):
                        _kept.append(a)
                        continue
                except Exception as _rbx:
                    print(f"[deeds] minor fence check failed: {_rbx}")
            if verb in _EMOTES:
                # A verb that is itself an expression ("nod", "shrug"): the
                # emote it names, aimed only at a person this turn offers.
                _tg = a.get("target")
                if isinstance(_tg, str):
                    _tg = _dm_vf.alias_for(menu, _tg)
                _em = {"verb": "emote", "do": verb,
                       "target": _tg if _tg in _person_aliases else None}
                why = _dm_vf.act_refusal(menu, _em, _variants)
                if why is None:
                    print(f"[{tag}] {verb} taken as an emote "
                          f"({speaker.get('name')})")
                    _kept.append(_em)
                    continue
            _ddo = _DOOR_NEAR_MISS.get(verb)
            if _ddo is None and verb == "door":
                _ddo = _DOOR_NEAR_MISS.get(str(a.get("do") or "").strip().lower())
            if _ddo:
                # A DOOR SPELLED WRONG (bug 20261120-230406): she wrote
                # `close_door` with no target, her beat said she pulled the
                # door shut, and the fence dropped it - so the beat told of a
                # deed that never happened. A near-miss door verb is the real
                # `door` deed when it can mean only ONE door: the one she
                # named, else the only door this room offers in the state the
                # deed changes (an open door to close, a shut one to open).
                _drows = list(menu.get("doors") or [])
                _tgd = _dm_vf.real_id(menu, a.get("target"))
                _pick = [d for d in _drows if d.get("id") == _tgd]
                if not _pick:
                    _want = {"close": ("open",), "open": ("shut",),
                             "bolt": ("open", "shut"), "lock": ("open", "shut"),
                             "unbolt": ("bolted",), "unlock": ("locked",)}
                    _pick = [d for d in _drows
                             if d.get("state") in _want.get(_ddo, ())
                             and _ddo in (d.get("dos") or ())]
                if len(_pick) == 1:
                    _dr = {"verb": "door", "do": _ddo,
                           "target": _dm_vf.alias_for(menu, _pick[0]["id"])}
                    why = _dm_vf.act_refusal(menu, _dr, _variants)
                    if why is None:
                        print(f"[{tag}] {verb} taken as door {_ddo} "
                              f"({speaker.get('name')})")
                        _kept.append(_dr)
                        continue
            if verb in _KNEEL_DOS:
                # `pray` / `homage` written as a verb: the kneel in that
                # manner, at what she named, else where she stands (the
                # room's floor or ground station).
                _flr = next((s["id"] for s in menu.get("stations") or ()
                             if s.get("ground")), None)
                _kn = {"verb": "kneel", "do": verb,
                       "target": a.get("target") or (
                           _dm_vf.alias_for(menu, _flr) if _flr else None)}
                if _dm_vf.act_refusal(menu, _kn, _variants) is None:
                    _kept.append(_kn)
                    continue
            print(f"[deeds] dropped {verb or '?'} ({why})")
            # Remembered for the beat's truth (parley_turn: a beat that tells
            # of a deed the fence dropped is not shown).
            turn.setdefault("_dropped_acts", []).append(verb or "?")
        _acts_in = _kept
    # AN ARM-WRESTLE ACCEPTED (2026-11-02): she sets her elbows at once, so a
    # same-turn act that takes her elsewhere or spends coin is dropped here -
    # her `give` would execute during this parse, BEFORE the reach settles.
    _bout_accept = (rto == "accept"
                    and isinstance(menu.get("offer_to_me"), dict)
                    and menu["offer_to_me"].get("what") in ("arm_wrestle", "loan"))   # a loan accepted: her `give` would double the coin
    _bout_issue = any(_arm_wrestle_issue(_x, menu, _real) is not None
                      for _x in _acts_in)
    if _bout_issue:
        # A challenge hangs on their answer: she cannot also walk out of the
        # room (parley_turn reads leave_room from this very turn dict).
        turn["leave_room"] = False
    # ON THE LORD'S ARM, ON THE WAY (bug inbox 20261130-000204, user: "That arm
    # in arm follow failed again. It broke at the door again."). Mid-walk to
    # his solar, Nest answered him "I shall be quick, m'lord" - and listed
    # [let_go, approach Cerdic]: an in-room step toward a third soul, which
    # ends a walking hold by rule (bind_gate.moved), with the let_go that
    # freed her for it. A pair passing THROUGH a room on their way somewhere
    # does not cross it to someone or sit down in it: while the walk with the
    # lord is still on its way (idle_engine.walk_state_of, the same read the
    # YOUR FEET RIGHT NOW line comes from), those in-room moves are dropped,
    # and a let_go listed beside one goes with it. A let_go on its own is
    # still her own answer and stands; so do go / lead / withdraw / farewell.
    _walk_lord = None
    try:
        from db import idle_engine as _ie_mw
        _ws_mw = _ie_mw.walk_state_of(_me_mw := speaker.get("id"))
        if (_ws_mw and _ws_mw.get("is_player")
                and _ws_mw.get("lane") in ("walk_together", "lead", "follow")
                and _ws_mw.get("dest")
                and _ws_mw.get("dest") != menu.get("room_id")):
            _walk_lord = _ws_mw.get("partner")
    except Exception as _mwx:
        print(f"[{tag}] mid-walk read skipped: {_mwx}")
    # pray / homage are kneels (normalised below, after this fence runs).
    _MIDWALK_ROOM_MOVES = ("sit", "lie", "kneel", "pray", "homage", "warm",
                           "work")

    def _midwalk_drop(a):
        v = str(a.get("verb") or "").strip().lower()
        if v in _MIDWALK_ROOM_MOVES:
            return True
        if v in ("approach", "place"):
            t = _real(a.get("target"))
            return bool(t) and t != _walk_lord
        return False
    if _walk_lord:
        _mw_dropped = [a for a in _acts_in if _midwalk_drop(a)]
        if _mw_dropped:
            _mw_kept = []
            for a in _acts_in:
                v = str(a.get("verb") or "").strip().lower()
                if a in _mw_dropped or v == "let_go":
                    print(f"[{tag}] {v or '?'} act dropped: "
                          f"{speaker.get('name')} is on the lord's arm, on "
                          f"the way - no in-room move mid-walk")
                    turn.setdefault("_dropped_acts", []).append(v or "?")
                    # parley_turn withholds her beat on this flag even when a
                    # face / gaze survived (review Carbon #3): the beat tells
                    # of the let-go and the step that did not happen.
                    turn["_midwalk_dropped"] = True
                    continue
                _mw_kept.append(a)
            _acts_in = _mw_kept
    # A YES TO A HOLD, OR THE OFFER OF ONE, IS NOT UNDONE IN THE SAME BREATH
    # (the user, 2026-11-30: "if the problem is that they keep arming something
    # else ... refusing any other action when they are offered or are offering
    # an offer"). Narrow on purpose: an offer's turn keeps every act that fits
    # it - standing to take the arm, turning to him, an expression, a look, a
    # `go` / `lead` (with a walking hold that is the walk proposal) - and drops
    # only what contradicts it: letting go, stepping to or placing herself by
    # SOMEONE ELSE, a farewell or withdrawal, walking out; and, for the two
    # walking holds, sitting / lying / kneeling / settling at a station (which
    # end them). The shapes tonight's arm breaks came in: [take, stand,
    # approach, place beside/front] and [let_go, approach a third soul].
    # "walk": his walk-together proposal, made inside a walking hold (seekers-
    # loading A1b, review): a yes to it is not undone by a let-go, farewell or
    # sitting down in the same reply either.
    _HOLD_WHATS = ("arm", "hold_hands", "embrace", "hug", "kiss", "dance",
                   "lie_beside", "walk")
    _hold_with, _hold_what = None, None
    _off_me = menu.get("offer_to_me") if isinstance(
        menu.get("offer_to_me"), dict) else None
    if rto == "accept" and _off_me and _off_me.get("what") in _HOLD_WHATS:
        _hold_with, _hold_what = _off_me.get("from"), _off_me.get("what")
    else:
        for _oa in _acts_in:
            if str(_oa.get("verb") or "").strip().lower() == "offer":
                _ow = _OFFER_LEGACY.get(str(_oa.get("what") or "").lower(),
                                        str(_oa.get("what") or "").lower())
                if _ow in _HOLD_WHATS:
                    _hold_with, _hold_what = _real(_oa.get("target")), _ow
                break
    if _hold_with:
        _HOLD_CONTRA = {"let_go", "withdraw", "farewell"}
        if _hold_what in ("arm", "hold_hands", "walk"):
            _HOLD_CONTRA |= set(_MIDWALK_ROOM_MOVES)
        _hk = []
        for a in _acts_in:
            v = str(a.get("verb") or "").strip().lower()
            if v in _HOLD_CONTRA or (
                    v in ("approach", "place")
                    and (_real(a.get("target")) or None) not in (None,
                                                                 _hold_with)):
                print(f"[{tag}] {v} act dropped: {speaker.get('name')} "
                      f"{'took' if rto == 'accept' else 'offered'} "
                      f"{_hold_what} - it would undo it in the same breath")
                turn.setdefault("_dropped_acts", []).append(v)
                turn["_midwalk_dropped"] = True    # her beat told of it
                continue
            _hk.append(a)
        _acts_in = _hk
        if turn.get("leave_room"):
            print(f"[{tag}] leave_room dropped: {speaker.get('name')} "
                  f"{'took' if rto == 'accept' else 'offered'} {_hold_what}")
            turn["leave_room"] = False
    # THE HELD LOOK (the verb fence, 2026-11-10): where this speaker's eyes
    # rest, for the life of the talk. Nothing stored = on whoever she is
    # speaking with. A move of the body brings them home (_eyes_home).
    _me = speaker.get("id")
    _looks = looks if isinstance(looks, dict) else {}
    _room_now = menu.get("room_id")
    if _me in _looks and (_looks[_me] or {}).get("room") != _room_now:
        _looks.pop(_me, None)       # a look held in another room is gone

    def _eyes_home():
        _looks.pop(_me, None)
    # A face, a pose change, a step toward someone or to the door, a
    # placement, a shift in a hold, or a walk (go / lead) brings the eyes
    # home - read off the rows each act actually wrote, in act order.
    _MOVED_KINDS = ("pose", "station", "face", "place", "shift", "goto")
    _eyes_from = [len(results)]

    def _settle_eyes():
        if any(r.get("kind") in _MOVED_KINDS
               for r in results[_eyes_from[0]:]):
            _eyes_home()
        _eyes_from[0] = len(results)
    for a in _acts_in:
        _settle_eyes()
        verb = str(a.get("verb") or "").strip().lower()
        if _bout_accept and verb in _BOUT_ACCEPT_DROPS:
            print(f"[{tag}] {verb} act dropped: {speaker.get('name')} "
                  "accepted an arm-wrestle")
            continue
        if _bout_issue and verb in _BOUT_ISSUE_DROPS:
            print(f"[{tag}] {verb} act dropped: {speaker.get('name')} "
                  "challenged to an arm-wrestle")
            continue
        tid = _real(a.get("target"))
        # A KNEEL'S MANNER: `do` on a kneel, or `pray` / `homage` as the verb.
        _kdo = verb if verb in _KNEEL_DOS else (
            str(a.get("do") or "").strip().lower() if verb == "kneel" else "")
        _kdo = _kdo if _kdo in _KNEEL_DOS else None
        if _kdo:
            verb = "kneel"
        if verb == "gaze":
            # THE HELD LOOK (the verb fence, 2026-11-10). A gaze at a window-
            # kind station is today's pose (she steps to it, below); anything
            # else is where her eyes rest, kept for the talk.
            _gz = resolve_gaze(a.get("target"), menu, names)
            if _gz is None:
                print("[deeds] dropped gaze (no target)")
                continue
            _gst = (stations.get(_gz["id"])
                    if _gz["kind"] == "station" else None)
            if _gst is not None and "gaze" in (_gst.get("verbs") or ()):
                tid = _gz["id"]          # the pose branch below takes it
            else:
                if _gz["kind"] == "person":
                    _pid = _gz["id"]
                    _key = ("person", _pid)
                    _row_t, _row_id, _free = _person(_pid), _pid, False
                    _said = ((people.get(_pid) or {}).get("label")
                             or _person(_pid))
                elif _gst is not None:
                    _lbl = _gst.get("label") or _gz["text"]
                    _key = ("thing", _lbl.lower())
                    _row_t, _row_id, _free, _said = _lbl, None, True, _lbl
                else:
                    _key = ("words", _gz["text"].lower())
                    _row_t, _row_id, _free = _gz["text"], None, True
                    _said = _gz["text"]
                _member = _gz["kind"] == "person" and _gz["id"] in members
                # ONLY A TALK OF TWO HAS A DEFAULT. One-on-one her eyes are
                # on the other by nature, so a gaze there is nothing. Among
                # three or more (a council, a hall) fixing her eyes on ONE of
                # them is a deliberate look: said once, then held like any
                # other.
                _home = _member and len([m for m in members if m != _me]) <= 1
                _member = _home
                _held = _looks.get(_me)
                if (_held is None and _member) or (
                        _held is not None and _held.get("key") == _key):
                    # Her eyes are already there: nothing happens, nothing
                    # is said, no minutes pass.
                    print(f"[{tag}] gaze at {_row_t!r}: "
                          f"{speaker.get('name')}'s eyes are already there")
                    continue
                if _member:
                    _eyes_home()         # back on the talk: the default
                else:
                    _looks[_me] = {"key": _key, "label": _said,
                                   "room": _room_now}
                results.append(_gaze_row(_row_t, _row_id, _free))
                continue
        if verb in _STRUCT_POSE_VERBS:
            if verb == "kneel" and (tid is None or tid in people):
                # THE BARE KNEEL (db/deed_menu.act_variants): where she
                # stands — act_engine books it as a floor hold. Aimed at a
                # PERSON (homage before them): the same kneel where she
                # stands, turned toward them (`before`); no walk is invented.
                results.append({"verb": "kneel", "target": "", "kind": "pose",
                                "ok": True, "move": None, "station_id": None,
                                "asset_id": None, "slot": None, "note": "",
                                "manner": _kdo,
                                "before": tid if tid in people else None})
                continue
            st = stations.get(tid)
            _explicit_pool = False
            if st is None and tid:
                st = next((s for s in stations.values()
                           if any(p.get("id") == tid for p in (s.get("pool") or ()))), None)
                _explicit_pool = st is not None
            if st is None or verb not in (st.get("verbs") or ()):
                _unknown(verb, tid)
                continue
            if st.get("ground"):
                # THE GROUND (db/deed_menu's virtual station): no furnishing
                # — a floor hold on the bare ground or floor, `ground`
                # naming which. No coarse move: nothing in the room is the
                # place.
                results.append({"verb": verb, "target": st.get("label") or "",
                                "kind": "pose", "ok": True, "move": None,
                                "station_id": None, "asset_id": None,
                                "slot": None, "ground": st["ground"],
                                "note": "", "manner": _kdo})
                continue
            if not _explicit_pool and len(st.get("pool") or ()) > 1:
                tid = _pick_pool_station(conn, _me, speaker, _room_now, st["pool"], tid)
            # pose_book.split_slot's rule, restated (no db import here).
            _sm = re.match(r"^(.*):([a-c])$", str(tid))
            base, slot = (_sm.group(1), _sm.group(2)) if _sm else (tid, None)
            results.append({"verb": verb, "target": st.get("label") or "",
                            "kind": "pose", "ok": True,
                            "move": _POSE_TO_MOVE.get(verb),
                            "station_id": tid, "asset_id": base,
                            "slot": slot, "note": "", "manner": _kdo})
        elif verb == "stand":
            results.append({"verb": "stand", "target": "", "kind": "pose",
                            "ok": True, "move": None, "note": ""})
        elif verb == "approach":
            if tid not in people:
                _unknown(verb, tid)
                continue
            if tid in set(menu.get("near") or ()):
                # GROUNDING (2026-11-10): she already stands close to them
                # (the menu's `near`, both ways). Nothing happens: no row, no
                # stage line, no walk, no minutes - the held gaze's rule.
                print(f"[deeds] approach at {_person(tid) or tid}: already there")
                continue
            results.append({"verb": "approach", "target": _person(tid),
                            "target_id": tid, "kind": "station", "ok": True,
                            "value": "approach", "note": ""})
        elif verb == "withdraw":
            results.append({"verb": "withdraw", "target": "door",
                            "kind": "station", "ok": True, "value": "door",
                            "note": ""})
        elif verb == "door":
            d = doors.get(tid)
            do = str(a.get("do") or "").lower()
            if d is None or do not in _DOOR_DO_ACT:
                _unknown(verb, tid)
                continue
            results.append({"verb": do, "act": _DOOR_DO_ACT[do],
                            "target": d.get("label") or "", "kind": "door",
                            "door_room_id": d.get("room_id"),
                            "ok": True, "note": ""})
        elif verb == "emote":
            do = str(a.get("do") or "").lower()
            if do not in _EMOTES:
                print(f"[deeds] unknown emote dropped: {do!r}")
                continue
            if tid is not None and tid not in people:
                _unknown(verb, tid)
                tid = None
            results.append({"verb": do, "target": _person(tid) if tid else "",
                            "target_id": tid, "kind": "emote", "ok": True,
                            "note": ""})
        elif verb in ("touch", "strike"):
            if tid not in people:
                _unknown(verb, tid)
                continue
            v = "touch"
            if verb == "strike":
                v = str(a.get("do") or "").lower()
                if v not in _VIOLENT_CONTACT:
                    print(f"[deeds] unknown strike dropped: {v!r}")
                    continue
            else:
                # HOW HER HAND FINDS THEM (2026-10-06): a `touch` act's `do`
                # is the contact verb when it is one of the four tender
                # hands (contact_engine.TENDER_TOUCH_VERBS: touch, peck,
                # stroke, caress); a missing or unknown `do` (the
                # json_object fallback has no such key) reads as a plain
                # touch.
                from db import contact_engine as _ce_td
                _do_t = str(a.get("do") or "").strip().lower()
                if _do_t == "stroke":
                    # Folded into caress (2026-10-07): the same hand, still
                    # accepted from a model that strays off its enum.
                    _do_t = "caress"
                if _do_t in _ce_td.TENDER_TOUCH_VERBS:
                    v = _do_t
                # THE MINOR FENCE, second line (as the `offer` branch below
                # holds it, under db/deed_menu's grammar): a romantic hand
                # (stroke, caress) at a soul romance is barred for - a minor,
                # or an unknown age - falls back to a plain touch, never
                # dropped and never romantic. Fails CLOSED.
                try:
                    _barred_td = _ce_td.romance_refused(
                        conn, v, speaker.get("id"), tid)
                except Exception as _tdx:
                    print(f"[deeds] minor fence failed closed: {_tdx}")
                    _barred_td = _ce_td.is_romantic(v, True)
                if _barred_td:
                    print(f"[deeds] {v} fell back to touch: a minor (or an "
                          f"unknown age) is party to it "
                          f"({speaker.get('name')} -> {_person(tid)})")
                    # The ATTEMPT on a child of 12 or under is a crime
                    # (Crimes & Punishment C4); 13-15 records nothing.
                    try:
                        from db import crime_actions as _ca_cw
                        _ca_cw.record_child_wrong(
                            conn, speaker.get("id"), tid, tender=True,
                            room_id=menu.get("room_id") or "",
                            locations=locations)
                    except Exception as _cwx:
                        print(f"[deeds] child-wrong deed skipped: {_cwx}")
                    v = "touch"
            results.append({"verb": v, "target": _person(tid),
                            "target_id": tid, "kind": "contact", "ok": True,
                            "violent": v in _VIOLENT_CONTACT, "note": ""})
        elif verb == "offer":
            # The handshake (A2): carried in the SAME kind the bracket lane
            # uses; parley_turn puts it to its target (the player's chip, a
            # member's own next turn, a bystander's mechanical mind).
            if tid not in people:
                _unknown(verb, tid)
                continue
            what = str(a.get("what") or "").lower()
            what = _OFFER_LEGACY.get(what, what)
            if what not in _OFFER_WHATS:
                print(f"[deeds] unknown offer dropped: {what!r}")
                continue
            if what in _FEEDING_WHATS and tid not in (
                    (menu.get("feed_offers") or {}).get(what) or ()):
                # The json_object fallback cannot offer what the fence
                # would not (a neck to a soul not known to be a vampire).
                print(f"[deeds] {what} dropped: not offered at "
                      f"{_person(tid)}")
                continue
            # THE MINOR FENCE (2026-10-04) — the second line of defence under
            # db/deed_menu's grammar (a barred soul's `offer` enum has no
            # romantic verb) and ahead of parley_turn's own second fence: the
            # json_object fallback, or a model that strayed off its enum,
            # never gets a romantic offer by or at a minor (or a soul of
            # unknown age) out of here. hold_hands is friendly then and
            # passes. The refusal rides back as a not-ok result carrying the
            # UI line (parley_turn shows it as a declined deed); nothing is
            # asked of anyone. Fails CLOSED.
            from db import contact_engine as _ce_mfd
            try:
                _barred_mfd = _ce_mfd.romance_refused(
                    conn, what, speaker.get("id"), tid)
            except Exception as _mfx:
                print(f"[deeds] minor fence failed closed: {_mfx}")
                _barred_mfd = _ce_mfd.is_romantic(what, True)
            if _barred_mfd:
                print(f"[deeds] {what} dropped: a minor (or an unknown age) "
                      f"is party to it ({speaker.get('name')} -> "
                      f"{_person(tid)})")
                # The ATTEMPT on a child of 12 or under is a crime (Crimes &
                # Punishment C4); 13-15 records nothing.
                try:
                    from db import crime_actions as _ca_cw
                    # The room's eyes are the witnesses: without `locations`
                    # the deed had none (Argon, 11-11).
                    _ca_cw.record_child_wrong(
                        conn, speaker.get("id"), tid,
                        room_id=menu.get("room_id") or "",
                        locations=locations)
                except Exception as _cwx:
                    print(f"[deeds] child-wrong deed skipped: {_cwx}")
                results.append({"verb": what, "target": _person(tid),
                                "target_id": tid, "kind": "handshake",
                                "ok": False, "note": "barred",
                                "line": _ce_mfd.BARRED_LINE})
                continue
            results.append({"verb": what, "target": _person(tid),
                            "target_id": tid, "kind": "handshake",
                            "ok": True, "note": ""})
        elif verb == "arm_wrestle":
            # THE ARM-WRESTLE CHALLENGE (2026-11-02): carried in the SAME kind
            # as an offer (parley_turn puts it to the player's chip or a
            # member's own turn) with its stake. The menu's gate is the fence.
            _aw = _arm_wrestle_issue(a, menu, _real)
            if _aw is None:
                print(f"[deeds] arm_wrestle dropped: {a.get('target')!r} "
                      f"stake {a.get('stake')!r} is not offered "
                      f"({speaker.get('name')})")
                continue
            results.append({"verb": "arm_wrestle", "target": _person(_aw[0]),
                            "target_id": _aw[0], "amount": _aw[1],
                            "kind": "handshake", "ok": True, "note": ""})
        elif verb == "face":
            # TURN AWAY / FACE THEM (db/bind_gate.face): parley_turn turns
            # the body, and a bind answers by its table.
            do = str(a.get("do") or "").lower()
            if do not in ("away", "toward"):
                print(f"[deeds] unknown face dropped: {do!r}")
                continue
            if tid is not None and tid not in people:
                _unknown(verb, tid)
                tid = None
            results.append({"verb": "face", "do": do,
                            "target": _person(tid) if tid else "",
                            "target_id": tid, "kind": "face", "ok": True,
                            "note": ""})
        elif verb == "place":
            # THE PLACEMENT (db/bind_gate.place): stand in front of / behind /
            # beside a soul, or lie so; parley_turn enacts it and the gate
            # refuses what the body cannot do. A model that strays off its
            # enum (the json_object fallback has no such act) is dropped.
            do = str(a.get("do") or "").lower()
            # The menu's own list is the second fence: none while held,
            # `beside` alone for a lying speaker beside a barred soul
            # (db/deed_menu.place_dos_for). A menu without the key allows all.
            _allowed = (menu["place_dos"] if "place_dos" in menu
                        else _PLACE_DOS)
            if do not in _PLACE_DOS or do not in _allowed:
                print(f"[deeds] place dropped: {do!r} is not offered "
                      f"({speaker.get('name')})")
                # review Neon diff2 #6: remembered so a beat telling of it is withheld
                turn.setdefault("_dropped_acts", []).append("place")
                continue
            if tid not in people:
                _unknown(verb, tid)
                continue
            results.append({"verb": "place", "do": do,
                            "target": _person(tid), "target_id": tid,
                            "kind": "place", "ok": True, "note": ""})
        elif verb == "shift":
            # THE SHIFT (db/bind_gate.shift): a position valid in the hold's
            # context; parley_turn enacts it and the gate refuses the rest.
            do = str(a.get("do") or "").lower()
            if do not in (menu.get("shift_dos") or ()):
                print(f"[deeds] shift dropped: {do!r} is not a position "
                      f"this hold allows")
                turn.setdefault("_dropped_acts", []).append("shift")
                continue
            results.append({"verb": "shift", "do": do, "target": "",
                            "kind": "shift", "ok": True, "note": ""})
        elif verb == "let_go":
            # A coupling's MAN ends it by a choice (`finish`: withdraw |
            # finish — the grammar requires it of him alone).
            fin = str(a.get("finish") or "").lower() or None
            results.append({"verb": "let_go", "kind": "pose_release",
                            "ok": True, "note": "",
                            "finish": fin if fin in ("withdraw", "finish")
                            else None})
        elif verb == "break_up":
            if tid not in people:
                _unknown(verb, tid)
                continue
            results.append({"verb": "break_up", "target": _person(tid),
                            "target_id": tid, "kind": "break_up", "ok": True,
                            "note": ""})
        elif verb in ("follow", "unfollow"):
            val = verb == "follow"
            results.append({"verb": "follow", "target": "", "kind": "follow",
                            "ok": True, "value": val,
                            "note": "falls in behind" if val
                            else "stays behind"})
        elif verb in ("lead", "go"):
            p = places.get(tid)
            if p is None:
                _unknown(verb, tid)
                continue
            if verb == "lead":
                results.append({"verb": "lead", "target": "", "kind": "lead",
                                "ok": True, "value": True,
                                "note": "asks the player to walk with them"})
            results.append({"verb": "goto", "target": p.get("label") or "",
                            "target_id": tid, "kind": "goto", "ok": True,
                            "note": f"means to go to {p.get('label')}"})
        elif verb == "give":
            if tid not in people:
                _unknown(verb, tid)
                continue
            entry = {"verb": "give", "target": _person(tid), "target_id": tid,
                     "kind": "gold", "ok": False, "note": ""}
            try:
                amount = int(a.get("amount") or 0)
            except (TypeError, ValueError):
                amount = 0
            if amount > 0:
                try:
                    moved = _give_gold(conn, speaker["id"], tid, amount)
                    entry.update(ok=moved > 0, value=moved,
                                 note=(f"{moved} gold -> {_person(tid)}"
                                       if moved else "no coin to give"))
                except Exception as e:
                    entry.update(note=f"err:{e}")
            results.append(entry)
        elif verb == "invite":
            if tid not in people or tid in members:
                _unknown(verb, tid)
                continue
            results.append({"verb": "invite", "target": _person(tid),
                            "kind": "invite", "ok": True, "value": tid,
                            "target_id": tid,
                            "note": f"invite {_person(tid)}"})
        elif verb == "command":
            do = str(a.get("do") or "").lower()
            if tid not in people or tid in set(menu.get("player_ids") or ()) \
                    or do not in ("leave", "go", "fetch", "release"):
                _unknown(verb, tid)
                continue
            place = _real(a.get("place"))
            if place is not None and place not in places:
                _unknown("command place", place)
                place = None
            if do == "go" and place is None:
                print(f"[deeds] command dropped: go names no place")
                continue
            try:
                minutes = (int(a["minutes"]) if a.get("minutes") is not None
                           else None)
            except (TypeError, ValueError):
                minutes = None
            results.append({
                "verb": "command", "do": do, "target": _person(tid),
                "target_id": tid, "kind": "command", "ok": True,
                "member": tid in members,
                "place_id": place,
                "place_name": (places.get(place) or {}).get("label")
                if place else None,
                # `who` names someone NOT present (whom to fetch); the menu
                # carries no id for the absent, so it stays words — resolved
                # by order_engine.resolve_person at the enacting end. A
                # present soul's alias (or id) put here is turned into the
                # true name that resolver reads.
                "who": ((_person(_real(a.get("who")))
                         if _real(a.get("who")) in people
                         else str(a.get("who")).strip()) or None)
                if a.get("who") else None,
                "minutes": minutes, "note": ""})
        elif verb == "attempt":
            # TRY SOMEONE (deed channel): the dice are parley_turn's
            # (_npc_attempt); here only the menu's own table is asked —
            # menu["attempt_ctypes"], the one the grammar's enums came from
            # (so the json_object fallback cannot try what the fence would
            # not offer: seduction of or by a minor, a price at the player).
            if _tried:
                print(f"[deeds] second attempt dropped: one a turn "
                      f"({speaker.get('name')})")
                continue
            allowed = (menu.get("attempt_ctypes") or {}).get(tid) or ()
            if tid not in people or not allowed:
                _unknown(verb, tid)
                continue
            ctype = str(a.get("ctype") or "").lower()
            stake = str(a.get("stake") or "").lower()
            if ctype not in allowed or stake not in _ATTEMPT_STAKES:
                print(f"[deeds] attempt dropped: {ctype!r}/{stake!r} is not "
                      f"offered at {_person(tid)}")
                continue
            amount = None
            if ctype == "bribery" and a.get("amount") is not None:
                try:
                    amount = max(0, int(a.get("amount")))
                except (TypeError, ValueError):
                    amount = None
                _purse = menu.get("purse")
                if amount is not None and _purse is not None:
                    amount = min(amount, max(0, int(_purse)))
            _tried = True
            results.append({"verb": "attempt", "target": _person(tid),
                            "target_id": tid,
                            # As THIS speaker perceives them (the fog of war
                            # label) — what its own next turn is told.
                            "target_label": (people.get(tid) or {}).get(
                                "label") or _person(tid),
                            "kind": "attempt", "ok": True, "ctype": ctype,
                            "stake": stake, "amount": amount,
                            "note": f"{ctype} at {stake}"})
        elif verb == "bite":
            # A VAMPIRE'S BITE (vampires V6): resolved HERE, as coin is moved
            # here. Only at the menu's `bite_targets` (a vampire speaker,
            # reach-gated, none while its failure cooldown stands); drain
            # unless the act carries turn; never a kill. V9: it ROLLS — the
            # Attempt's own dice (crime_actions.attempt_bite ->
            # challenge.roll_challenge, ctype bite, the stake's tier); a
            # landed bite is crime_actions.bite, the one resolution, and a
            # miss leaves the victim's memory and the day's cooldown.
            # parley_turn carries the band to the victim's next turn.
            if tid not in set(menu.get("bite_targets") or ()):
                _unknown(verb, tid)
                continue
            kind = str(a.get("do") or "").lower()
            if kind not in _BITE_ACT_KINDS:
                kind = "drain"
            entry = {"verb": "bite", "target": _person(tid),
                     "target_id": tid, "kind": "bite", "ok": False,
                     "bite_kind": kind, "events": [], "history_line": None,
                     "band": None, "roll": None, "rolled": False,
                     "identified": None, "note": ""}
            try:
                from db import crime_actions as _crime_ba
                from db import drama_engine as _de_ba
                _room = menu.get("room_id")
                # The company is blocked; the one bitten is not.
                _blk = {c for c in members if c not in (tid, speaker.get("id"))}
                _ev = []
                _at_player = tid in set(menu.get("player_ids") or ())
                _att = _crime_ba.attempt_bite(
                    conn, speaker.get("id"), tid, kind, _room,
                    _de_ba.now_abs(conn), _ev, blocked=_blk,
                    # no sting on the lord (his feelings are his to play)
                    apply_sting=not _at_player,
                    salt=f"act|{speaker.get('id')}") or {}
                _bres = _att.get("result") or {}
                _done = _att.get("kind") or kind
                entry.update(ok=bool(_att.get("ok")), events=list(_ev),
                             bite_kind=_done,
                             turned=bool(_bres.get("turned")),
                             band=_att.get("band"), roll=_att.get("roll"),
                             rolled=bool(_att.get("rolled")),
                             identified=_att.get("identified"),
                             escalate_fight=bool(_att.get("escalate_fight")),
                             crime_kind=_att.get("crime_kind") or "",
                             stake=_att.get("stake") or "",
                             masked=bool(_att.get("masked")),
                             room_id=_room or "",
                             note=(f"{_done}" if _att.get("ok")
                                   else f"refused: {_att.get('reason')}"))
                if _att.get("ok"):
                    entry["history_line"] = BITE_ACT_LINES.get(
                        _done, BITE_ACT_LINES["drain"]).format(
                            a=speaker.get("name") or "Someone",
                            b=_person(tid) or "someone")
            except Exception as _bx:
                entry["note"] = f"err:{_bx}"
                print(f"[deeds] bite skipped: {_bx}")
            results.append(entry)
        elif verb == "chaperone":
            # THE CHILD CALLS FOR HELP (2026-10-07). Offered only to a speaker
            # who is a minor (db/deed_menu.act_variants sets `speaker_minor`);
            # a grown speaker's stray one is DROPPED here, never run. The
            # call carries no target: parley_turn.resolve_turn_steps
            # summons the household (summon_chaperone).
            if not menu.get("speaker_minor"):
                print(f"[deeds] chaperone dropped: {speaker.get('name')} is "
                      "not a child")
                continue
            results.append({"verb": "chaperone", "kind": "chaperone",
                            "ok": True})
        elif verb in ("drink", "eat"):
            # Real-source gated outside venues (S1b-A): never conjure cups or bites from thin air.
            _cres = {"ok": False, "cups": None, "trait": None, "history_line": None}
            _c_note = ""
            try:
                import act_engine as _ae_c
                from db import drama_engine as _de_c, keep_table as _kt_c, venue_menu as _vm_c
                _sid_c, _rid_c = speaker.get("id"), menu.get("room_id") or (locations or {}).get(speaker.get("id"))
                _in_ven = bool(_rid_c and _vm_c.venue_here(conn, _rid_c)[0])
                _can_c, _cups_c = True, 1
                if not _in_ven:
                    if verb == "drink":
                        _dr_c = _kt_c.draw_drink(conn, _sid_c, _rid_c, locations=locations)
                        _can_c = bool(_dr_c.get("ok"))
                        _cups_c = int(_dr_c.get("cups") or 1)
                        if not _can_c:
                            _c_note = str(_dr_c.get("reason") or "dry")
                    else:
                        _can_c = bool(_rid_c and _kt_c.is_dining_room(conn, _rid_c)
                                      and _kt_c.table_state_of(conn, None, room_id=_rid_c).get("state") != "empty")
                        if not _can_c:
                            _c_note = "no_table"
                if _can_c:
                    _cres = _ae_c.consume(conn, _sid_c, verb, _de_c.now_abs(conn),
                                          who=speaker.get("name"), cups=_cups_c)
            except Exception as _cx:
                print(f"[deeds] {verb} skipped: {_cx}")
            results.append({"verb": verb, "target": "", "kind": "consume",
                            "ok": bool(_cres.get("ok")),
                            "value": _cres.get("trait"),
                            "history_line": _cres.get("history_line"),
                            "note": (_c_note or (f"cups={_cres.get('cups')}" if verb == "drink" else ""))})
        elif verb == "offer_drink":
            if tid not in people or tid in set(menu.get("out_of_reach") or ()):
                _unknown(verb, tid)
                continue
            _ores = {"ok": False}
            try:
                from db import keep_table as _kt_o
                _rid_o = menu.get("room_id") or (locations or {}).get(speaker.get("id"))
                _ores = _kt_o.offer_drink_to(conn, speaker.get("id"), tid, _rid_o,
                                             item_id=a.get("item_id"), locations=locations)
            except Exception as _ox:
                print(f"[deeds] offer_drink skipped: {_ox}")
            results.append({"verb": "offer_drink", "target": _person(tid), "target_id": tid,
                            "kind": "consume", "ok": bool(_ores.get("ok")),
                            "value": _ores.get("trait"),
                            "history_line": _ores.get("history_line"),
                            "note": str(_ores.get("reason") or (f"cups={_ores.get('cups')}" if _ores.get("ok") else "dry"))})
        elif verb == "dress":
            # DRESS (clothes-values phase 2): `wear` is {slot: garment alias
            # | null}. Each alias maps back to its item id and must be one of
            # the menu's reachable garments FOR THAT SLOT; null leaves the
            # slot as it is. parley_turn enacts it through db/dressing (the
            # one writer, wear()).
            _gar = {g.get("id"): g for g in menu.get("garments") or []}
            _worn = {}
            _wear = a.get("wear") if isinstance(a.get("wear"), dict) else {}
            for _slot, _al in _wear.items():
                if _al in (None, ""):
                    continue
                _gid = _real(_al)
                _g = _gar.get(_gid)
                if _g is None or _g.get("place") != _slot:
                    _unknown("dress", _gid)
                    continue
                _worn[_slot] = _gid
            if _worn:
                results.append({"verb": "dress", "target": "", "kind": "dress",
                                "ok": True, "worn": _worn, "note": ""})
            else:
                print(f"[deeds] dress with nothing to put on dropped "
                      f"({speaker.get('name')})")
                turn.setdefault("_dropped_acts", []).append("dress")
        elif verb == "undress":
            results.append({"verb": "undress", "target": "", "kind": "dress",
                            "ok": True, "worn": None, "note": ""})
        elif verb == "tell":
            _did = _real(a.get("deed"))
            _tids = {d.get("id") for d in menu.get("tellable_deeds") or ()
                     if isinstance(d, dict) and d.get("id")}
            if not _did or _did not in _tids:
                _unknown("tell", _did)
                continue
            results.append({"verb": "tell", "deed_id": _did})
        elif verb in ("admit", "deny"):
            _did = _real(a.get("deed"))
            _pt = menu.get("put_to")
            _pt_id = _pt.get("id") if isinstance(_pt, dict) else None
            if not _did or _did != _pt_id:
                _unknown(verb, _did)
                continue
            if verb == "admit":
                _is_true = bool(_pt.get("true"))
                if _is_true and conn and (speaker or {}).get("id"):
                    try:
                        from db import deeds as _deeds_ad
                        _inv_ad = _deeds_ad.involved(conn, _did)
                        _is_true = any(
                            c == speaker.get("id")
                            and r in ("actor", "partner", "turner")
                            for c, r in _inv_ad
                        )
                    except Exception:
                        pass
                if not _is_true:
                    print(f"[deeds] admit dropped: "
                          f"{(speaker or {}).get('name')} is not a doer of "
                          f"{_did!r}")
                    continue
            results.append({"verb": verb, "deed_id": _did})
        elif verb in ("comply", "refuse"):
            # THE ANSWER TO A BLACKMAIL DEMAND (Epic C7 part 3): offered only
            # to the soul an open demand is put to (menu["blackmail_put"]).
            # parley_turn settles it through blackmail.settle_response.
            _bmid = _real(a.get("demand"))
            _bp = menu.get("blackmail_put")
            _bp_id = _bp.get("id") if isinstance(_bp, dict) else None
            if not _bmid or _bmid != _bp_id:
                _unknown(verb, _bmid)
                continue
            if verb == "comply" and not _bp.get("can_comply", True):
                print(f"[blackmail] comply dropped (cannot comply): {_bmid!r}")
                continue
            results.append({"verb": verb, "blackmail_id": _bmid})
        elif verb == "answer_plot":
            # THE ANSWER TO A PLOT'S ASKING (Epic C2 part 2): offered only to
            # the asked soul of a live recruitment scene (menu["answer_plot"]);
            # npc_scene commits it (plot_recruit.apply_recruit_answer).
            _apdo = str(a.get("do") or "").strip().lower()
            if not menu.get("answer_plot") or _apdo not in ("join", "refuse", "warn"):
                print(f"[deeds] answer_plot dropped: {_apdo!r}")
                continue
            results.append({"verb": "answer_plot", "target": "", "kind": "answer_plot",
                            "ok": True, "do": _apdo, "note": ""})
        elif verb == "farewell":
            results.append({"verb": "farewell", "target": "", "kind": "end",
                            "ok": True, "note": "ends parley"})
        elif verb in ("take_infant", "lay_infant", "hand_infant", "rock_cradle"):
            _iid = _real(a.get("target"))
            _inf_map = {b["id"]: b for b in (menu.get("infants") or ()) if b.get("id")}
            _binfo = _inf_map.get(_iid)
            if not _binfo:
                continue
            try:
                import mainref as _mr_ia
                from db import infant_care as _ic_da
                _m_ia = _mr_ia.live_main()
                _locs_da = getattr(_m_ia, "character_locations", None) or {}
                _room_da = menu.get("room_id") or _locs_da.get(speaker["id"])
                _gdr = conn.execute("MATCH (g:GameState) RETURN g.current_date, g.current_time")
                _gdt = _gdr.get_next() if _gdr.has_next() else (None, 0)
                _day_da = _gdt[0].toordinal() if _gdt[0] else 0
                _min_da = int(_gdt[1] or 0)
                _bnm, _snm = _binfo["name"], speaker.get("name") or "Someone"
                if verb == "take_infant":
                    _cur_c = _ic_da.carrier_of(conn, _iid)
                    _res = (_ic_da.hand_over(conn, _cur_c, speaker["id"], _iid, day=_day_da, minute=_min_da)
                            if _cur_c else _ic_da.pick_up(conn, speaker["id"], _iid, room_id=_room_da, day=_day_da, minute=_min_da))
                    if _res.get("ok"):
                        _ic_da.soothe_infant(conn, _iid, speaker["id"], _day_da, _min_da)
                        if _room_da:
                            _locs_da[_iid] = _room_da
                        results.append({"verb": verb, "target": _bnm, "target_id": _iid, "kind": "infant_act",
                                        "ok": True, "history_line": f"*{_snm} lifts {_bnm} into their arms.*"})
                elif verb == "lay_infant":
                    _res = _ic_da.lay_down(conn, speaker["id"], _iid, room_id=_room_da)
                    if _res.get("ok"):
                        results.append({"verb": verb, "target": _bnm, "target_id": _iid, "kind": "infant_act",
                                        "ok": True, "history_line": f"*{_snm} lays {_bnm} gently in the cradle.*"})
                elif verb == "hand_infant":
                    _to_id = _real(a.get("to"))
                    if _to_id and _to_id in people:
                        _res = _ic_da.hand_over(conn, speaker["id"], _to_id, _iid, day=_day_da, minute=_min_da)
                        if _res.get("ok"):
                            if _room_da:
                                _locs_da[_iid] = _room_da
                            results.append({"verb": verb, "target": _bnm, "target_id": _iid, "to_id": _to_id,
                                            "kind": "infant_act", "ok": True,
                                            "history_line": f"*{_snm} hands {_bnm} to {_person(_to_id)}.*"})
                elif verb == "rock_cradle":
                    _ic_da.soothe_infant(conn, _iid, speaker["id"], _day_da, _min_da)
                    results.append({"verb": verb, "target": _bnm, "target_id": _iid, "kind": "infant_act",
                                    "ok": True, "history_line": f"*{_snm} rocks {_bnm}'s cradle.*"})
            except Exception as _iax:
                print(f"[{tag}] infant act {verb} skipped: {_iax}")
        elif verb in ("witch_craft_offer", "witch_initiate", "witch_coven_invite"):
            _wkey = {"witch_craft_offer": "witch_craft_targets",
                     "witch_initiate": "witch_initiate_targets",
                     "witch_coven_invite": "witch_coven_targets"}[verb]
            if tid not in set(menu.get(_wkey) or ()):
                _unknown(verb, tid)
                continue
            _sid, _t_nm = str(speaker.get("id") or ""), _person(tid) or "someone"
            _a_nm = speaker.get("name") or "Someone"
            _at_player = tid in set(menu.get("player_ids") or ())
            _entry = {"verb": verb, "target": _t_nm, "target_id": tid,
                      "kind": "witch", "ok": False, "mode": "", "history_line": None, "note": ""}
            try:
                from db import deed_menu as _dm_wa, deeds as _dd_wa, drama_engine as _de_wa, witch_craft as _wc_wa, witch_pois as _wp_wa, witch_social as _ws_wa
                _now_w = int(_de_wa.now_abs(conn) or 0)
                _rid_w = str(menu.get("room_id") or "")
                _cty_w = (_dd_wa.county_of_place(conn, _rid_w) if _rid_w else "") or _dd_wa._home_county(conn, _sid) or ""
                _sp_w = _wp_wa.is_witch_character(conn, _sid)
                if verb == "witch_craft_offer":
                    _cr = str(a.get("craft") or "").strip().lower()
                    if _cr not in _dm_wa.WITCH_CRAFT_OFFERS:
                        _unknown(verb, _cr)
                        continue
                    _cnm = (_wc_wa.CRAFTS.get(_cr) or {}).get("name") or _cr.replace("_", " ")
                    _entry["craft"] = _cr
                    if _sp_w and not _dm_wa.knows_witch(conn, _sid, tid):
                        if _at_player:
                            _entry.update(ok=True, mode="offered", note=_cr,
                                          history_line=f"*{_a_nm} quietly offers a preparation of {_cnm} to {_t_nm}.*")
                        else:
                            _acc, _why = _ws_wa.npc_accepts_craft_offer(conn, tid, _sid, _cr, _now_w)
                            if _acc:
                                _wr = _ws_wa.commission_craft(conn, tid, _sid, _cr, _rid_w, _cty_w, _now_w)
                                _entry.update(ok=bool(_wr.get("ok")), mode=str(_wr.get("mode") or ""), note=str(_wr.get("reason") or _cr),
                                              history_line=(f"*{_a_nm} arranges a preparation of {_cnm} for {_t_nm}.*" if _wr.get("ok") else None))
                            else:
                                _entry.update(ok=False, mode="declined", note=_why)
                    elif _dm_wa.knows_witch(conn, _sid, tid):
                        if _at_player:
                            _entry.update(ok=True, mode="requested", note=_cr,
                                          history_line=f"*{_a_nm} quietly asks {_t_nm} for a preparation of {_cnm}.*")
                        else:
                            _wr = _ws_wa.commission_craft(conn, _sid, tid, _cr, _rid_w, _cty_w, _now_w)
                            _entry.update(ok=bool(_wr.get("ok")), mode=str(_wr.get("mode") or ""), note=str(_wr.get("reason") or _cr),
                                          history_line=(f"*{_a_nm} commissions a preparation of {_cnm} from {_t_nm}.*" if _wr.get("ok") else None))
                    else:
                        _entry["note"] = "not_known_witch"
                elif verb == "witch_initiate":
                    if _sp_w:
                        if _at_player:
                            _chk = _ws_wa.can_initiate(conn, _sid, tid)
                            _entry.update(ok=bool(_chk.get("ok")), mode="offered" if _chk.get("ok") else "refused",
                                          note=str(_chk.get("reason") or "offered"),
                                          history_line=(f"*{_a_nm} quietly offers to instruct {_t_nm} in the craft.*" if _chk.get("ok") else None))
                        else:
                            _op = _ws_wa._rel(conn, tid, _sid, "OPINION_OF")
                            _tr = _ws_wa._rel(conn, tid, _sid, "TRUST_OF")
                            if _op >= 40 and _tr >= 40:
                                _wr = _ws_wa.perform_initiation(conn, _sid, tid, _rid_w, _cty_w, _now_w)
                                _entry.update(ok=bool(_wr.get("ok")), mode="initiated" if _wr.get("ok") else "refused",
                                              note=str(_wr.get("reason") or "initiated"),
                                              history_line=(f"*{_a_nm} swears {_t_nm} into the quiet craft.*" if _wr.get("ok") else None))
                            else:
                                _entry.update(ok=False, mode="declined", note="pupil_declined")
                    elif _dm_wa.knows_witch(conn, _sid, tid):
                        if _at_player:
                            _entry.update(ok=True, mode="requested", note="requested",
                                          history_line=f"*{_a_nm} quietly asks {_t_nm} for instruction in the craft.*")
                        else:
                            _wr = _ws_wa.perform_initiation(conn, tid, _sid, _rid_w, _cty_w, _now_w)
                            _entry.update(ok=bool(_wr.get("ok")), mode="initiated" if _wr.get("ok") else "refused",
                                          note=str(_wr.get("reason") or "initiated"),
                                          history_line=(f"*{_a_nm} takes quiet vows of instruction under {_t_nm}.*" if _wr.get("ok") else None))
                    else:
                        _entry["note"] = "not_known_witch"
                elif verb == "witch_coven_invite":
                    if not (_sp_w and _dm_wa.knows_witch(conn, _sid, tid) and _dm_wa.knows_witch(conn, tid, _sid)):
                        _entry["note"] = "mutual_secret_required"
                    elif _at_player:
                        _entry.update(ok=True, mode="invited", note="invited",
                                      history_line=f"*{_a_nm} invites {_t_nm} into a shared circle of craft.*")
                    else:
                        _op = _ws_wa._rel(conn, tid, _sid, "OPINION_OF")
                        _tr = _ws_wa._rel(conn, tid, _sid, "TRUST_OF")
                        _lin = (_wc_wa.load_witch_state(conn).get("lineage") or {})
                        _kin = any(isinstance(_lin.get(x), dict) and str(_lin[x].get("mentor") or "") == y for x, y in ((_sid, tid), (tid, _sid)))
                        if _kin or (_op >= 20 and _tr >= 20):
                            _wr = _ws_wa.form_or_join_coven(conn, _sid, tid, _cty_w, _now_w)
                            _entry.update(ok=bool(_wr.get("ok")), mode="coven" if _wr.get("ok") else "refused",
                                          coven_id=_wr.get("coven_id") or "", note=str(_wr.get("reason") or "coven"),
                                          history_line=(f"*{_a_nm} binds a circle of craft with {_t_nm}.*" if _wr.get("ok") else None))
                        else:
                            _entry.update(ok=False, mode="declined", note="invite_declined")
            except Exception as _wax:
                _entry["note"] = f"err:{_wax}"
                print(f"[deeds] {verb} skipped: {_wax}")
            results.append(_entry)
        elif verb == "name_penance":
            _pk = str(a.get("kind") or "").strip().lower()
            _fd = a.get("fee_d")
            _fdy = a.get("fast_days")
            results.append({
                "verb": "name_penance", "kind": "faith", "ok": True,
                "penance_kind": None if _pk == "withhold" else (_pk or None),
                "fee_d": (int(_fd) if _fd is not None else None),
                "fast_days": (int(_fdy) if _fdy is not None else None),
                "withhold": _pk == "withhold", "note": _pk,
            })
        elif verb == "break_seal":
            _sdid = _real(a.get("deed"))
            _stid = _real(a.get("target"))
            _sb_ids = {d.get("id") for d in (menu.get("seal_break_deeds") or ())
                       if isinstance(d, dict) and d.get("id")}
            if _sdid in _sb_ids and _stid in people:
                results.append({
                    "verb": "break_seal", "kind": "faith", "ok": True,
                    "deed_id": _sdid, "deed": _sdid,
                    "target_id": _stid, "target": _person(_stid),
                    "reason": str(a.get("reason") or "bribe"), "note": "break_seal",
                })
            else:
                _unknown("break_seal", _sdid or _stid)
        elif verb in ("accept_vows", "refuse_vows", "accept_amends"):
            results.append({"verb": verb, "kind": "rite" if (verb == "refuse_vows" and menu.get("wedding_vows")) else "faith", "ok": True, "note": verb})
        elif verb == "object_wedding":
            _wr = str(a.get("reason") or "").strip().lower()
            if menu.get("wedding_objection") and _wr in ("prior_bond", "kinship", "enmity", "unwilling"):
                results.append({"verb": "object_wedding", "kind": "rite", "ok": True, "reason": _wr, "note": _wr})
            else: _unknown("object_wedding", _wr)
        elif verb == "swear_vows":
            if menu.get("wedding_vows"): results.append({"verb": "swear_vows", "kind": "rite", "ok": True, "note": "swear_vows"})
            else: _unknown("swear_vows", "")
        elif verb in ("swear_homage", "refuse_homage"):
            if menu.get("homage_oath"): results.append({"verb": verb, "kind": "rite", "ok": True, "note": verb})
            else: _unknown(verb, "")
        elif verb in ("grant_annulment", "refuse_annulment"):
            if menu.get("annulment_hearing"):
                _av = "granted" if verb == "grant_annulment" else "refused"
                results.append({"verb": verb, "kind": "church_court", "ok": True, "verdict": _av, "note": _av})
            else: _unknown(verb, "")
        elif verb == "offer_amends":
            _amid = _real(a.get("target"))
            _am_amt = int(a.get("amount") or 0)
            if _amid in people and _am_amt >= 1:
                results.append({
                    "verb": "offer_amends", "kind": "faith", "ok": True,
                    "target_id": _amid, "target": _person(_amid),
                    "amount": _am_amt, "note": f"{_am_amt}d",
                })
            else:
                _unknown("offer_amends", _amid)
        elif verb in ("bestow_favour", "challenge_tilt", "propose_wager", "propose_slip_away", "warn_accident"):
            _g = menu.get("gathering") if isinstance(menu.get("gathering"), dict) else {}
            _gk, _gid, _sid = str(_g.get("kind") or ""), str(_g.get("gathering_id") or ""), speaker["id"]
            _pids = set(menu.get("player_ids") or ())
            _def_opp = next((p for p in people if p in _pids), next((p for p in people if p != _sid), ""))
            _res, _ent = None, {"verb": verb, "kind": "gathering", "ok": False, "executed": True, "gathering_id": _gid, "gathering_kind": _gk, "note": ""}
            try:
                if verb == "bestow_favour":
                    _tid = _real(a.get("target"))
                    if _gk != "tournament" or _tid not in people: _unknown(verb, _tid); continue
                    from db import tournaments as _tm_g
                    _res = _tm_g.bestow_favour(conn, _sid, _tid, _gid)
                    _ent.update(target_id=_tid, target=_person(_tid))
                elif verb == "challenge_tilt":
                    _tid, _ou = _real(a.get("target")), bool(a.get("outrance"))
                    if _gk != "tournament" or _tid not in people: _unknown(verb, _tid); continue
                    from db import tournaments as _tm_g
                    _res = _tm_g.challenge_tilt(conn, _sid, _tid, _gid, outrance=_ou)
                    _ent.update(target_id=_tid, target=_person(_tid), outrance=_ou)
                elif verb == "propose_wager":
                    _pk, _amt = _real(a.get("pick")), int(a.get("amount") or 0)
                    _opp = _real(a.get("opponent") or a.get("target")) or _def_opp
                    if _gk != "tournament" or _pk not in people or _opp not in people or _amt < 1: _unknown(verb, _pk or _opp); continue
                    from db import tournaments as _tm_g
                    _res = _tm_g.place_wager(conn, _sid, _opp, _pk, _amt, _gid)
                    _ent.update(pick_id=_pk, pick=_person(_pk), opponent_cid=_opp, target_id=_opp, target=_person(_opp), amount=_amt)
                elif verb == "propose_slip_away":
                    _pt = _real(a.get("partner") or a.get("target")) or _def_opp
                    if _gk != "hunt" or _pt not in people: _unknown(verb, _pt); continue
                    from db import hunts as _hm_g
                    _res = _hm_g.slip_away(conn, _sid, _pt, locations=locations)
                    _ent.update(partner_cid=_pt, target_id=_pt, target=_person(_pt))
                elif verb == "warn_accident":
                    _tid = _real(a.get("target"))
                    if _gk not in ("tournament", "hunt") or _tid not in people: _unknown(verb, _tid); continue
                    _wfn = None
                    if _gk == "hunt":
                        try:
                            from db import hunts as _hm_g
                            _wfn = getattr(_hm_g, "warn_accident", None)
                        except ImportError: _wfn = None
                    else:
                        from db import tournaments as _tm_g
                        _wfn = _tm_g.warn_accident
                    if _wfn is None: _ent.update(ok=False, note="gathering_unavailable"); results.append(_ent); continue
                    _res = _wfn(conn, _sid, _tid, _gid)
                    _ent.update(target_id=_tid, target=_person(_tid))
                if isinstance(_res, dict):
                    _nar = str(_res.get("narration") or _res.get("line") or "")
                    _ent.update(ok=bool(_res.get("ok")), narration=_nar, history_line=_nar or None, note=str(_res.get("reason") or _res.get("status") or verb))
            except ImportError:
                _ent.update(ok=False, note="gathering_unavailable")
            except Exception as _gx:
                _ent.update(ok=False, note=f"err:{_gx}")
                print(f"[deeds] {verb} skipped: {_gx}")
            results.append(_ent)
        else:
            print(f"[deeds] unknown act dropped: {verb!r}")
    _settle_eyes()

    # --- feelings (one move per stat per PERSON per turn — a soul in a ------
    # --- group may cool toward two people at once; each through apply_felt:
    # --- +/-1 a turn, +/-25 net a game day per pair) ------------------------
    stats_done = set()
    for f in (turn.get("feelings") or [])[:3]:
        if not isinstance(f, dict):
            continue
        stat = str(f.get("stat") or "").lower()
        toward = _real(f.get("toward"))
        try:
            delta = int(f.get("delta") or 0)
        except (TypeError, ValueError):
            continue
        if stat not in _STAT_KEYS or not delta:
            continue
        # `value` is the delta that LANDED (apply_felt: the turn clamp, then
        # the game day's allowance), 0 on any entry that moved nothing.
        entry = {"verb": stat, "target": "", "kind": "stat", "ok": True,
                 "note": "", "value": 0}
        done_key = (stat, None if stat == "stress" else toward)
        if done_key in stats_done:
            entry.update(ok=False, note="stat already moved this turn")
        elif stat == "stress":
            try:
                applied, nv = apply_felt(conn, speaker["id"], None,
                                         "stress", delta)
                if not applied:
                    continue            # capped out for the day: no change, no entry
                stats_done.add(done_key)
                entry.update(value=applied, note=f"stress -> {nv}", self=True)
            except Exception as e:
                entry.update(ok=False, note=f"err:{e}")
        elif toward not in people:
            _unknown(stat, toward)
            continue
        else:
            try:
                applied, nv = apply_felt(conn, speaker["id"], toward, stat,
                                         delta)
                if not applied:
                    continue            # capped out for the day: no change, no entry
                stats_done.add(done_key)
                entry.update(value=applied, target=_person(toward),
                             target_id=toward,
                             note=f"{stat}->{_person(toward)} = {nv}")
            except Exception as e:
                entry.update(ok=False, note=f"err:{e}")
        results.append(entry)

    # --- mood, voice ---------------------------------------------------------
    mood = turn.get("mood")
    if mood:
        mood = str(mood).lower()
        ok = mood in _MOODS
        results.append({"verb": "mood", "target": "", "kind": "mood",
                        "ok": ok, "value": mood,
                        "note": "" if ok else "unknown mood (ignored)"})
    # THE FADE'S `finish` (marriage-under-strain P2): the man's own choice,
    # read only when his grammar carried the key (menu fade_finish_open) AND
    # this very turn offers an intimacy deed or accepts one pending to him.
    fin_turn = str(turn.get("finish") or "").lower()
    if fin_turn in ("withdraw", "finish") and menu.get("fade_finish_open"):
        _ff_offer = menu.get("offer_to_me") or {}
        _ff_in_play = (
            turn.get("reply_to_offer") == "accept"
            and _ff_offer.get("what") in ("be_intimate", "lie_together")
        ) or any(isinstance(_x, dict) and _x.get("verb") == "offer"
                 and _OFFER_LEGACY.get(str(_x.get("what") or ""),
                                       str(_x.get("what") or ""))
                 in ("be_intimate", "lie_together")
                 # the acts the fence kept (a dropped offer is no offer)
                 for _x in _acts_in)
        if _ff_in_play:
            try:
                from db import fade_flow
                from db import drama_engine as _de_ff
                fade_flow.note_npc_finish(speaker.get("id"), fin_turn,
                                          _de_ff.now_abs(conn))
                results.append({"verb": "finish", "target": "",
                                "kind": "fade_finish", "ok": True,
                                "value": fin_turn, "note": ""})
            except Exception as exc:
                print(f"[deeds] fade finish not kept: {exc}")
    voice = turn.get("voice")
    if voice in ("whisper", "normal"):
        val = voice == "whisper"
        results.append({"verb": "whisper", "target": "", "kind": "whisper",
                        "ok": True, "value": val,
                        "note": "whisper on" if val else "whisper off"})
    return results
