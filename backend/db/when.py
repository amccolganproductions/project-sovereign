"""When — the ONE door for time inside a prompt (2026-09-23).

THE QUESTION THAT STARTED IT (the user's): "does the dialogue prompt tell the
LLM what time a line was said? Does an LLM know if 2 hours have passed between
lines?" It did not. A transcript was bare (speaker, text) tuples, rendered
`Speaker: "text"`, and only the CURRENT hour was ever stated (THE MOMENT line).
Yet time passes inside a live transcript: a parley turn costs a minute per 60
words, walk-and-talk bills room crossings, ride-and-talk ten minutes a turn, a
council division five, and an NPC scene may run four hours. Memory lists the
model reads were undated too, so "yesterday" and "a month ago" read alike.

WHAT THIS MODULE OWNS
---------------------
  * THE STAMP. `Said` is a `str` carrying `.at`, the absolute game minute
    (ordinal * 1440 + minute of day, drama_engine's convention) at which the
    line was said. It is still a str: every one of the ~40 readers that unpack
    `(speaker, text)` and compare, strip, slice or format the text keeps
    working, and a copied/sliced transcript keeps its stamps for free.
  * THE STAMPER. `Transcript` is a list that stamps a plain-str line with the
    current game minute AT APPEND TIME. Every append site in the game is
    covered without being edited. `WitnessBook` is the cid -> Transcript dict
    the witnessed-history containers are.
  * THE RENDERER. `render_transcript` / `transcript_lines` — one rendering for
    every prompt that shows a conversation, with the decided wording:
        {Name} ({clock}): "{text}"            a spoken line
        {Name} (to X, whispering, {clock}): "{text}"
                                              the label's parts, each present
                                              only when it applies, in that order
        *a stage direction*                   bare, never stamped
        — 12 February 1066 —                  a day header (rule below)
        *Half an hour passes.*                a gap beat between two lines
  * DATED MEMORY ITEMS. `dated(text, when)` -> "(12 February 1066) text".
  * THE REPLY GUARD. `strip_copied_stamp` — a model shown stamped lines may
    copy the shape into its own speech; the leading stamp/header is cut.

LAWS
----
  * ABSOLUTE STAMPS ONLY, never "two hours ago". Relative text changes every
    game minute and would break the llama.cpp KV-cache split the dialogue and
    bid prompts rely on (the transcript rides the top of the volatile half,
    append-only). A gap beat is computed from two FIXED stamps, so once written
    it never changes; a new line only ever appends.
  * NO FAKE TIMES. A line with no stamp (older data, a probe's plain list, a
    transform that lost the stamp) renders exactly as it always did — no clock,
    no beat, no header. A COPY of lines from one transcript into another must
    go through `carry`, never a bare append: a bare append would stamp the old
    line with NOW.
  * THE DATE HEADER is shown only when the transcript spans more than one day,
    or its first stamped line is on a day other than today. A same-day
    transcript gets none: the prompt's own clock line already says today.
  * Dates are "12 February 1066" — day, English month, year — NEVER numeric
    (a model reads 12/02 as December).

WHERE THE CLOCK COMES FROM AT APPEND TIME
-----------------------------------------
An append site has no `conn`. The game clock is only ever moved through
world_clock.write_clock / jump_to (the single door) and read through
world_clock.read_clock and drama_engine.game_clock; all four call
`note_clock`, so `current_abs()` is the last clock anyone read or wrote in
this process — which, because every turn reads the clock before it speaks, is
the clock of the line being appended. Before the first read it is None, and a
line appended then is simply unstamped. A world switch restarts the process,
so the note never outlives its world.
"""
import datetime
import re

# ---------------------------------------------------------------------------
# The clock, as last read or written in this process
# ---------------------------------------------------------------------------

_CLOCK = {"abs": None}


def note_clock(g_date, g_time):
    """Record the clock world_clock / drama_engine just read or wrote."""
    try:
        if g_date is None:
            return
        t = 480 if g_time is None else int(g_time)
        _CLOCK["abs"] = g_date.toordinal() * 1440 + t
    except Exception:
        pass


def current_abs():
    """The absolute game minute last seen, or None before any clock read."""
    return _CLOCK["abs"]


def forget_clock():
    _CLOCK["abs"] = None


# ---------------------------------------------------------------------------
# Words for a moment
# ---------------------------------------------------------------------------

_MONTH_NAMES = ("", "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November",
                "December")


def _date_of_abs(abs_minute):
    """drama_engine.date_of_abs — the one convention for game minutes."""
    try:
        from db import drama_engine as _de
        return _de.date_of_abs(int(abs_minute))
    except Exception:
        return datetime.date.fromordinal(int(abs_minute) // 1440)


def _as_date(when):
    """A date from a date, a datetime, or an absolute game minute. Zero,
    negative and None are 'no date' (EventNode.abs_minute defaults to 0)."""
    if when is None:
        return None
    if isinstance(when, datetime.datetime):
        return when.date()
    if isinstance(when, datetime.date):
        return when
    try:
        n = int(when)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    try:
        return _date_of_abs(n)
    except Exception:
        return None


def day_words(when):
    """'12 February 1066' — day number, English month, year. Never numeric."""
    d = _as_date(when)
    if d is None:
        return ""
    return f"{d.day} {_MONTH_NAMES[d.month]} {d.year}"


def clock(at):
    """The clock face of an absolute game minute — scene_context.clock_str."""
    import scene_context
    return scene_context.clock_str(int(at) % 1440)


def date_header(when):
    """The day header line: '— 12 February 1066 —'."""
    return f"— {day_words(when)} —"


def dated(text, when):
    """A memory item with its own date in front: '(12 February 1066) text'.
    With no usable date the item stands as it was."""
    words = day_words(when)
    if not words:
        return text
    return f"({words}) {text}"


_NUMBER_WORDS = {
    2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven",
    8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
    13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty",
    21: "twenty-one", 22: "twenty-two", 23: "twenty-three",
}


def gap_words(minutes):
    """The beat between two lines `minutes` apart, or None under 15.

      15-22 A quarter of an hour passes.   23-37 Half an hour passes.
      38-52 Three quarters of an hour pass. 53-89 An hour passes.
      90 min to under a day: whole hours, rounded half up, in words
      (two ... twenty-three; 23.5 h and over still reads twenty-three —
      a day is only a day once 24 h have passed).
      A day or more: whole days (floor) — A day passes / N days pass,
      N in words up to twenty and digits after.
    """
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return None
    if m < 15:
        return None
    if m <= 22:
        return "*A quarter of an hour passes.*"
    if m <= 37:
        return "*Half an hour passes.*"
    if m <= 52:
        return "*Three quarters of an hour pass.*"
    if m <= 89:
        return "*An hour passes.*"
    if m < 1440:
        n = min(23, (m + 30) // 60)
        return f"*{_NUMBER_WORDS[n].capitalize()} hours pass.*"
    n = m // 1440
    if n == 1:
        return "*A day passes.*"
    word = _NUMBER_WORDS[n].capitalize() if n <= 20 else str(n)
    return f"*{word} days pass.*"


# ---------------------------------------------------------------------------
# The stamp and the stamper
_UNSET = object()


class Said(str):
    """A transcript line's text that knows when it was said, the voice it
    was spoken in and whom it was said TO.

    `.at` is the absolute game minute, or None when it is not known (a line
    carried from somewhere that had no stamp — it stays unstamped rather than
    being handed a fake time). `.voice` is the voice attribute ('whisper' or
    None). `.to` is the addressee's display label ('Rhiannon of Merecombe',
    'all') or None for a line with no addressee. Everything a str does, this
    does; any string OPERATION (strip, format, +) returns a plain str and so
    drops the stamp, voice and addressee — a transform that must keep them
    goes through `carry`.

    THE ADDRESSEE RIDES IN THE LABEL, never in the words (10-05, the same
    lesson as the voice's 10-01): a player's line used to be stored as
    '(to Rhiannon of Merecombe) the words he typed', the transcript showed
    that inside the quotes, and the model copied the shape into its own speech
    ('(to Rhiannon of Merecombe via whisper) Oh, Bohemond...'). The words are
    now exactly what was typed; `render_line` shows the addressee in the label.
    """

    def __new__(cls, text="", at=None, voice=_UNSET, thought=None, speaker_id=None, to=_UNSET,
                heard=_UNSET, in_room=_UNSET, deeds=_UNSET, to_id=_UNSET):
        obj = super().__new__(cls, "" if text is None else text)
        # WHO HEARD IT (2026-10-11, the user: a soul is shown only what it
        # heard): the cids in earshot when the line was said, frozen then by
        # RoomTranscript. None = not known (an old save, a carried line) -
        # such a line reads as heard by everyone, as every line used to.
        if heard is _UNSET:
            heard = getattr(text, "heard", None) if isinstance(text, str) else None
        obj.heard = None if heard is None else frozenset(heard)
        # WHO SHARED THE ROOM, AND WHAT HANDS DID (bug 20261120-223122, user
        # 11-21: a joiner gets a whisper veiled, but the deeds done while she
        # stood there stay visible - in every direction). `in_room`: the cids
        # who stood in the room when a WHISPER was said (they saw the lean-in,
        # not the words); None on a spoken line, whose audience is the room.
        # `deeds`: the turn's visible stage lines glued onto the whispered
        # words (coin, a let-go, a reach, a touch), which the veil keeps.
        if in_room is _UNSET:
            in_room = getattr(text, "in_room", None) if isinstance(text, str) else None
        obj.in_room = None if in_room is None else frozenset(in_room)
        if deeds is _UNSET:
            deeds = getattr(text, "deeds", None) if isinstance(text, str) else None
        obj.deeds = tuple(str(d) for d in deeds if d) if deeds else ()
        try:
            obj.at = None if at is None else int(at)
        except (TypeError, ValueError):
            obj.at = None
        if voice is _UNSET:
            obj.voice = getattr(text, "voice", None) if isinstance(text, str) else None
        else:
            obj.voice = str(voice) if voice else None
        obj.thought = thought if thought is not None else getattr(text, "thought", None)
        obj.speaker_id = speaker_id if speaker_id is not None else getattr(text, "speaker_id", None)
        if to is _UNSET:
            to = getattr(text, "to", None) if isinstance(text, str) else None
        obj.to = _clean_to(to)
        if to_id is _UNSET:
            to_id = getattr(text, "to_id", None) if isinstance(text, str) else None
        obj.to_id = _clean_to(to_id)
        return obj

    def __reduce__(self):
        return (Said, (str(self), self.at, self.voice, self.thought, self.speaker_id, self.to,
                       None if self.heard is None else tuple(sorted(self.heard)),
                       None if self.in_room is None else tuple(sorted(self.in_room)),
                       tuple(self.deeds), self.to_id))


def _clean_to(label):
    """An addressee label as stored: a stripped str, or None for 'nobody'."""
    if label is None:
        return None
    t = str(label).strip()
    return t or None


def stamp_of(text):
    """The absolute minute a line was said at, or None."""
    return getattr(text, "at", None) if isinstance(text, str) else None


def voice_of(text):
    """The voice a line was spoken in ('whisper', etc.), or None."""
    return getattr(text, "voice", None) if isinstance(text, str) else None


def thought_of(text):
    """The speaker's private thought when this line was spoken, or None."""
    return getattr(text, "thought", None) if isinstance(text, str) else None


def speaker_id_of(text):
    """The character id who spoke this line, or None."""
    return getattr(text, "speaker_id", None) if isinstance(text, str) else None


def addressee_of(text):
    """The display label of whom a line was said to ('Rhiannon of Merecombe',
    'all'), or None when it carries no addressee."""
    return getattr(text, "to", None) if isinstance(text, str) else None


def addressee_id_of(text):
    """The character id of whom a line was said to, or None."""
    return getattr(text, "to_id", None) if isinstance(text, str) else None


# An OLD save holds a player's line as '(to X) the words'. X is a display
# label - a name or a masked figure ("A girl", "A figure in the dark": always
# capitalised) or 'all' - never parentheses or a newline. A lower-case
# "(to be fair) ..." is the lord's own words, not a stamp, and is left alone.
_LEGACY_TO_RE = re.compile(r"^\(to\s+([A-Z][^()\n]{0,59}|all)\)(?:\s+|$)")


def split_legacy_addressee(text):
    """(label, words) for a line filed the OLD way, '(to X) words' — the
    addressee written into the text before the 10-05 change. A line without
    that prefix is (None, text) untouched. Only a loader of OLD data should
    call this, and only on the PLAYER's own lines (the only ones that ever
    carried the prefix): a new line is never prefixed."""
    if not isinstance(text, str):
        return None, text
    m = _LEGACY_TO_RE.match(text)
    if not m:
        return None, text
    return m.group(1).strip(), text[m.end():]


def said(text, at=_UNSET, voice=_UNSET, thought=_UNSET, speaker_id=_UNSET, to=_UNSET, to_id=_UNSET):
    """`text`, stamped at `at` (None = explicitly unstamped), with optional `voice`, `thought`, `speaker_id`, addressee `to` and addressee id `to_id`."""
    if at is _UNSET:
        at = text.at if isinstance(text, Said) else None
    if voice is _UNSET:
        voice = getattr(text, "voice", None) if isinstance(text, str) else None
    if thought is _UNSET:
        thought = getattr(text, "thought", None) if isinstance(text, str) else None
    if speaker_id is _UNSET:
        speaker_id = getattr(text, "speaker_id", None) if isinstance(text, str) else None
    prev_to = getattr(text, "to", None) if isinstance(text, str) else None
    if to is _UNSET:
        to = prev_to
        if to_id is _UNSET:
            to_id = getattr(text, "to_id", None) if isinstance(text, str) else None
    elif to_id is _UNSET:
        # Changing or clearing the addressee label drops any stale id from the prior addressee.
        to_id = (getattr(text, "to_id", None) if isinstance(text, str) else None) if to == prev_to else None
    return Said(text, at, voice=voice, thought=thought, speaker_id=speaker_id, to=to, to_id=to_id)


def carry(src, new_text=None):
    """Move a line (or a transformed copy of it) without losing WHEN it was
    said: the result carries `src`'s stamp, and a line that had none is marked
    explicitly unstamped so no Transcript will ever stamp it with NOW."""
    return Said(
        src if new_text is None else new_text,
        stamp_of(src),
        voice=voice_of(src),
        thought=thought_of(src),
        speaker_id=speaker_id_of(src),
        to=addressee_of(src),
        heard=heard_of(src),
        in_room=in_room_of(src),
        deeds=deeds_of(src),
        to_id=addressee_id_of(src),
    )


def heard_of(text):
    """The frozenset of cids who heard this line, or None (not known)."""
    return getattr(text, "heard", None) if isinstance(text, str) else None


def in_room_of(text):
    """The frozenset of cids who stood in the room for a WHISPERED line (saw
    the lean-in, not the words), or None."""
    return getattr(text, "in_room", None) if isinstance(text, str) else None


def deeds_of(text):
    """The visible stage lines a whispered turn carried beside its words."""
    return tuple(getattr(text, "deeds", None) or ()) if isinstance(text, str) else ()


def heard_by(text, cid):
    """Did `cid` hear this line? A line with no audience on record (an old
    save, a carried line, a plain str) counts as heard - the old behaviour."""
    h = heard_of(text)
    return h is None or not cid or cid in h


# What one who shared the room sees of a whisper (npc_scene uses the same
# words for its bubbles and the room's copy). Narration, not a soul's voice.
LOW_VEIL = "*They lean close, voices too low to catch.*"


def veiled(text):
    """The face a whispered line shows the room: the veil, then the turn's
    visible deeds. Keeps when and who (`at`, `speaker_id`); never the words,
    the thought or the voice - it is a stage line, seen by all who see it."""
    body = " ".join([LOW_VEIL] + [d for d in deeds_of(text)
                                  if is_stage_direction(d)])
    return Said(body, stamp_of(text), voice=None, speaker_id=speaker_id_of(text),
                to=None, heard=None, in_room=None, deeds=(), to_id=None)


def seen_as(text, cid):
    """THE ONE RULE for what a soul gets of a line (bug 20261120-223122, user
    11-21, in every direction: the lord joining a talk, a soul joining his, a
    soul joining another's). Heard it -> the line itself. Stood in the room
    for a whisper but was not party to it -> the veil and the turn's deeds.
    Not there -> None."""
    if heard_by(text, cid):
        return text
    ir = in_room_of(text)
    if ir is not None and cid in ir:
        return veiled(text)
    return None


def heard_only(lines, cid, name=None):
    """The (speaker, text, ...) lines `cid` heard, in order - what a speaker's
    prompt may show of the room's talk. The ONE filter: every prompt that lays
    a soul's view of the transcript goes through it. `name` (the soul's own
    transcript name): its OWN lines always count as heard, even one filed
    while it was still walking up and not yet in the room.

    A whisper `cid` stood in the room for but was not party to comes back
    VEILED (`seen_as`): the lean-in and the hands, never the words; a run of
    bare veils reads as one. The veiled item is cached on its line, so two
    readers with the same view hold the same objects (the arbiter groups
    bidders by `id`, parley_turn's bid round)."""
    out = []
    for ln in (lines or []):
        text = ln[1] if len(ln) > 1 else None
        if (name and ln and ln[0] == name) or heard_by(text, cid):
            out.append(ln)
            continue
        if seen_as(text, cid) is None:
            continue
        item = getattr(text, "_veil_item", None)
        if item is None or item[0] != ln[0] or len(item) != len(ln):
            v = veiled(text)
            item = (ln[0], v) + tuple(ln[2:])
            try:
                text._veil_item = item
            except Exception:
                pass
        if not deeds_of(text) and out and len(out[-1]) > 1 \
                and str(out[-1][1]) == LOW_VEIL:
            continue
        out.append(item)
    return out


# The audience provider: main.py registers `fn(voice) -> iterable of cids |
# None` (who is in earshot of the lord's talk right now). Unregistered (a
# probe, the forge) -> no audience is recorded and every line reads as heard.
_AUDIENCE = {"fn": None}


def set_audience(fn):
    _AUDIENCE["fn"] = fn


def _current_audience(voice):
    fn = _AUDIENCE["fn"]
    if fn is None:
        return None
    try:
        aud = fn(voice)
        return None if aud is None else frozenset(c for c in aud if c)
    except Exception:
        return None



def _fresh(item, at):
    """Stamp a (speaker, text, ...) item whose text is a plain str."""
    if at is None:
        return item
    if isinstance(item, tuple) and len(item) >= 2 \
            and isinstance(item[1], str) and not isinstance(item[1], Said):
        return (item[0], Said(item[1], at, voice=getattr(item[1], "voice", None),
                              to=getattr(item[1], "to", None),
                              to_id=getattr(item[1], "to_id", None))) + tuple(item[2:])
    if isinstance(item, list) and len(item) >= 2 \
            and isinstance(item[1], str) and not isinstance(item[1], Said):
        return [item[0], Said(item[1], at, voice=getattr(item[1], "voice", None),
                              to=getattr(item[1], "to", None),
                              to_id=getattr(item[1], "to_id", None))] + list(item[2:])
    return item


class Transcript(list):
    """[(speaker, text), ...] that stamps each line as it arrives.

    `append`, `insert` and item assignment are a line being SAID NOW: a plain
    str text is wrapped in `Said` at `current_abs()`. `extend`, `+=` and the
    constructor are COPIES and never stamp — a batch of lines arriving at once
    is somebody else's transcript being carried in, and stamping it with now
    would be the fake time this module forbids (use `carry` to keep theirs).
    A text that is already a `Said` — stamped or explicitly unstamped — is
    never touched.
    """

    def append(self, item):
        super().append(_fresh(item, current_abs()))

    def insert(self, index, item):
        super().insert(index, _fresh(item, current_abs()))

    def __setitem__(self, index, value):
        at = current_abs()
        if isinstance(index, slice):
            value = [_fresh(v, at) for v in value]
        else:
            value = _fresh(value, at)
        super().__setitem__(index, value)

    # A copy is a copy: the generic list-subclass copy rebuilds by APPENDING,
    # which would stamp an unstamped line with the minute of the copy.
    def __copy__(self):
        return Transcript(self)

    def __deepcopy__(self, memo):
        import copy as _copy
        return Transcript(_copy.deepcopy(list(self), memo))


def _hear(item):
    """Freeze the audience onto a (speaker, text, ...) item as it is said.
    A text that already carries an audience keeps it; with no provider the
    item is left exactly as it was."""
    if not isinstance(item, (tuple, list)) or len(item) < 2 \
            or not isinstance(item[1], str):
        return item
    text = item[1]
    if heard_of(text) is not None:
        return item
    aud = _current_audience(voice_of(text))
    if aud is None:
        return item
    # A WHISPER is also stamped with the room that saw it said (bug
    # 20261120-223122): a bystander the talk later takes in reads the veil
    # and the deeds (seen_as), never the words.
    room = _current_audience(None) if voice_of(text) == "whisper" else None
    # Said(text) keeps a Said's stamp/voice/addressee; a plain str (no clock)
    # becomes an explicitly unstamped Said, which no Transcript re-stamps.
    new = Said(text, stamp_of(text), heard=aud,
               in_room=None if room is None else (room | aud))
    if isinstance(item, tuple):
        return (item[0], new) + tuple(item[2:])
    return [item[0], new] + list(item[2:])


class RoomTranscript(Transcript):
    """The lord's room talk (main.session_history): a Transcript that also
    records, on each line as it is SAID, who was in earshot - so each
    speaker's prompt shows only what that soul heard (`heard_only`). A soul
    who walks in mid-talk does not read what was said before he came; a
    whisper reaches the talk's members, not the room. Copies (extend, +=, the
    constructor) carry lines as they are, audience and all."""

    def append(self, item):
        super().append(_hear(_fresh(item, current_abs())))

    def insert(self, index, item):
        super().insert(index, _hear(_fresh(item, current_abs())))

    def __setitem__(self, index, value):
        at = current_abs()
        if isinstance(index, slice):
            value = [_hear(_fresh(v, at)) for v in value]
        else:
            value = _hear(_fresh(value, at))
        list.__setitem__(self, index, value)

    def __copy__(self):
        return RoomTranscript(self)

    def __deepcopy__(self, memo):
        import copy as _copy
        return RoomTranscript(_copy.deepcopy(list(self), memo))


class WitnessBook(dict):
    """cid -> Transcript: what each soul heard, stamped as they heard it.

    Every writer does `book.setdefault(cid, []).append(...)` or
    `book[cid] = []` then `book[cid].append(...)`; both land on a Transcript.
    """

    def __setitem__(self, key, value):
        if isinstance(value, list) and not isinstance(value, Transcript):
            value = Transcript(value)
        super().__setitem__(key, value)

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = Transcript() if default is None else default
        return self[key]

    def update(self, *args, **kwargs):
        for k, v in dict(*args, **kwargs).items():
            self[k] = v


# ---------------------------------------------------------------------------
# The renderer
# ---------------------------------------------------------------------------

def is_stage_direction(text):
    """main._is_stage_direction, the same test: wholly asterisk-wrapped with
    no spoken words inside. Such a line is narration and renders bare."""
    t = (text or "").strip()
    # Words OUTSIDE the asterisk spans are speech, quoted or not: a turn
    # filed as "*a nod* As you command, my lord. *She walks out.*" was read
    # as bare narration and lost its speaker's name in the transcript
    # (live smoke 2026-10-04). Only a line that is nothing but spans is.
    return (len(t) >= 2 and t.startswith("*") and t.endswith("*")
            and '"' not in t and not re.sub(r"\*[^*]*\*", "", t).strip())


def render_line(speaker, text, quoted=True, bullet="", reader=None, reader_id=None):
    """One line, no newline: `{bullet}{Name} ({label parts}): "{text}"`.

    The label's parts, in this order and each present only when it applies:
    `to X` (the addressee), `whispering` (the voice), the clock (a stamped
    line). A line with none of them is `Name: "..."`; a stage direction
    stands bare. `reader` / `reader_id` identify whoever the transcript is
    being shown TO: a line addressed to them reads `to you`, not their name
    or masked label (`to_id == reader_id` wins when present, with `to == reader`
    as fallback for lines with no id).
    """
    if is_stage_direction(text):
        return f"{bullet}{(text or '').strip()}"
    # A line FILED already quoted (openers, walk-up lines and the like are
    # stored as '"..."') is not quoted twice. The doubled '""...""' set the
    # page's own greeting apart from his other lines, and in the replayed
    # turn of 2026-09-29 it helped the model hear that greeting as someone
    # else's recital and answer as the lord.
    _t = (text or "").strip()
    _prequoted = len(_t) >= 2 and _t.startswith('"') and _t.endswith('"')
    body = f"\"{text}\"" if quoted and not _prequoted else f"{text}"
    at = stamp_of(text)
    parts = []
    # THE ADDRESSEE RIDES IN THE LABEL, never in the words (10-05): stored as
    # '(to X) ...' inside the text, the shape was copied into the model's own
    # speech. A line with no addressee adds nothing here.
    to = addressee_of(text)
    if to:
        to_id = addressee_id_of(text)
        if reader_id and to_id:
            is_reader = (to_id == reader_id)
        else:
            is_reader = bool(reader and to == reader)
        parts.append("to you" if is_reader else f"to {to}")
    # THE VOICE RIDES IN THE LABEL, never in the words (10-01): with no mark
    # on a whispered line the model invented "<whisper>" tags inside its own
    # speech and copied them from turn to turn. A normal line renders exactly
    # as before - byte-identical, for the cached prompt prefix.
    if voice_of(text) == "whisper":
        parts.append("whispering")
    if at is not None:
        parts.append(clock(at))
    if not parts:
        return f"{bullet}{speaker}: {body}"
    return f"{bullet}{speaker} ({', '.join(parts)}): {body}"


def transcript_lines(lines, now=None, quoted=True, bullet="", reader=None, reader_id=None):
    """Render a transcript as a list of prompt lines (no newlines).

    `now` is the absolute minute the prompt is written at — it decides only
    whether the first day gets a header. Omitted, the last clock read in this
    process stands in for it. `reader` is passed to `render_line` (a line
    addressed to the reader reads `to you`).
    """
    lines = list(lines or [])
    if now is None:
        now = current_abs()
    today = (int(now) // 1440) if now is not None else None
    stamps = []
    for item in lines:
        try:
            stamps.append(stamp_of(item[1]))
        except Exception:
            stamps.append(None)
    days = [s // 1440 for s in stamps if s is not None]
    headers = bool(days) and (len(set(days)) > 1
                              or (today is not None and days[0] != today))
    out = []
    prev = None
    header_day = None
    for item, at in zip(lines, stamps):
        try:
            speaker, text = item[0], item[1]
        except Exception:
            continue
        if at is None:
            prev = None          # no stamp: no beat across it, either side
        else:
            if prev is not None:
                beat = gap_words(at - prev)
                if beat:
                    out.append(f"{bullet}{beat}")
            if headers and at // 1440 != header_day:
                out.append(date_header(at))
                header_day = at // 1440
            prev = at
        out.append(render_line(speaker, text, quoted=quoted, bullet=bullet,
                               reader=reader, reader_id=reader_id))
    return out


def render_transcript(lines, now=None, quoted=True, bullet="", reader=None, reader_id=None):
    """The transcript as one block, every line newline-terminated — the same
    shape the old `_render_history_line` concatenation produced."""
    return "".join(f"{ln}\n" for ln in transcript_lines(
        lines, now=now, quoted=quoted, bullet=bullet, reader=reader, reader_id=reader_id))


# ---------------------------------------------------------------------------
# The reply guard
# ---------------------------------------------------------------------------

_CLOCK_PAT = r'\d{1,2}:\d{2}\s*[AP]M'
# `to X` - X is the addressee's label (a name, a masked figure, 'all'): lazy,
# and never a paren, newline, colon or quote.
_TO_PAT = r'[Tt]o\s+[^()\n:"]{1,60}?'
_COPIED_STAMP_RE = re.compile(
    # A clock stamp (bare or whispering) may lose its colon; a named bare
    # "(whispering)" label must keep it - without one it is ordinary speech
    # ("It was (whispering) that betrayed them."). Unnamed, at the very start,
    # it is the label alone and goes.
    #
    # THE ADDRESSEE LABEL (10-05; render_line puts `to X` first in the label's
    # parentheses: "Name (to X, whispering, 2:05 PM):"). The same discipline:
    #   * a "(to X ...)" carrying a clock, a whispering part or a "via whisper"
    #     is label-shaped by itself and goes, colon or none, named or not -
    #     that is the 10-05 hybrid "(to Rhiannon of Merecombe via whisper) Oh";
    #   * a plain "(to X)" must keep its colon to go after a NAME ("Name (to
    #     X): ...") - "I said (to Hugh) that..." is speech, and the name in
    #     front must open with a capital, as a speaker's label does;
    #   * a plain "(to X)" at the very start with NO colon goes only when X
    #     opens with a capital or is "all"/"you" - the stamp's own forms. The
    #     opening "(to be fair) ..." and "(to the left) ..." are speech.
    r'^\s*(?:(?:[^\n:"]{1,40}\s)?'
    r'(?:\((?:[Ww]hispering,\s*)?' + _CLOCK_PAT + r'\)\s*:?|\([Ww]hispering\)\s*:)'
    r'|(?:[^\n:"]{1,40}\s)?'
    r'\(' + _TO_PAT + r'(?:\s+via\s+[Ww]hisper(?:ing)?|,\s*[Ww]hispering(?:,\s*' + _CLOCK_PAT
    + r')?|,\s*' + _CLOCK_PAT + r')\)\s*:?'
    r'|(?:[A-Z][^\n:"]{0,39}\s)?\(' + _TO_PAT + r'\)\s*:'
    r'|\([Ww]hispering\)\s*:?'
    r'|\([Tt]o\s+(?:[A-Z][^()\n:"]{0,59}|all|you)\)\s*:?)\s*')
_COPIED_HEADER_RE = re.compile(
    r"^\s*[—–]\s*\d{1,2}\s+(?:" + "|".join(_MONTH_NAMES[1:])
    + r")\s+\d{3,4}\s*[—–]\s*")


def strip_copied_stamp(text):
    """Cut a transcript shape the model copied onto the front of its own
    words: a leading `Name (10:32 PM):` / `(10:32 PM)` / `Name (whispering, 10:32 PM):`
    / `Name (whispering):` / `Name (to X, whispering, 10:32 PM):` / `Name (to X):`
    stamp, a bare leading `(to X)` / `(to X via whisper)` (the addressee label
    copied into the speech itself), and a leading `— 12 February 1066 —`
    header. When a stamp was cut and what is left is one quoted utterance, the
    transcript's quotes go with it."""
    if not text or not isinstance(text, str):
        return text
    t = text
    cut = False
    for _ in range(4):
        n = _COPIED_HEADER_RE.sub("", t, count=1)
        n = _COPIED_STAMP_RE.sub("", n, count=1)
        if n == t:
            break
        cut = True
        t = n
    if not cut:
        return text
    t = t.strip()
    if len(t) >= 2 and t.startswith('"') and t.endswith('"') \
            and t.count('"') == 2:
        t = t[1:-1].strip()
    return t
