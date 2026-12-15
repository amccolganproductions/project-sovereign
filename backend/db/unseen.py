"""
WHO CANNOT BE SEEN, WHEREVER THEY STAND (doors epic WP4 — identity by voice).

The user's decision (2026-09-28): a soul you cannot see is not a soul you
cannot KNOW. In a pitch-black room — and, for WP5, through a closed door —
you do not know who it is until they say something; then you recognise the
voice of someone you know (and can open their dossier as normal), while
their face, clothing and bearing stay foggy.

main.py owns the ROOM darkness (player_dark_view, `dark_identified`,
`voice_heard`). This module is the other half: a soul marked unseen is
sight-masked to the player wherever they stand — the soul answering him
through a closed door, say — so main.sight_masked() is true for them in a
lit room too. Identification for such a soul is kept HERE, per soul, since
they are in no room the player stands in:

  - `voice`: the player heard them speak a line (recognised only if he
    already knows them — main decides that, the same knows_name + HAS_MET
    test perceived_player uses);
  - `named`: the player heard their name spoken (identifies even a stranger).

And its mirror for the NPC side: `heard_player` — has this unseen soul heard
the PLAYER speak in the current exchange. Until then the player is masked to
them in their prompts (name_knowledge.perceived_player); once they have, the
ordinary knows_name + HAS_MET gate decides, as for anyone.

Unmarking a soul (mark_unseen(cid, False)) forgets all three: a new exchange
through a door is a new exchange. Pure process memory, like the darkness it
extends; nothing here touches the graph.

SIGHT WITHOUT FORGETTING (WP5): a door opened mid-exchange lets sight pass,
and shutting it again masks her once more — but what was HEARD in the
exchange must survive both. `set_seen(cid, True)` keeps the record and lifts
the sight mask (is_unseen is False while seen; the record's voice / named /
heard_player flags stay); `set_seen(cid, False)` masks her again. Only
mark_unseen(cid, False) forgets. `sighted` records that the player has seen
her during this exchange (main._identified reads it: a face he knows, once
seen, is known).
"""
import threading

_LOCK = threading.RLock()
_UNSEEN = {}   # cid -> {"voice", "named", "heard_player", "seen", "sighted"}

# WHAT AN UNSEEN SOUL MAY CALL THE PLAYER before he has spoken to them — the
# perceived_player label/name, and the connection line the dialogue prompt
# states about him. Prompt text: the orchestrator writes these. Nothing marks
# a soul unseen before WP5, so neither string reaches a prompt until then.
UNSEEN_PLAYER_NAME = "whoever is at the door"
UNSEEN_PLAYER_LABEL = ("whoever is at the door — someone you cannot see and "
                       "have not yet heard speak")
# ...and once he HAS spoken, in a voice she does not know: still unseen, so
# still nothing of his dress (perceived_player used to fall through to the
# clothes descriptor here, 10-07).
VOICE_ONLY_NAME = "the voice behind the door"
VOICE_ONLY_LABEL = ("the voice behind the door — someone you cannot see, "
                    "speaking in a voice you do not know")
UNSEEN_PLAYER_CONTEXT = (
    "you cannot see them and have not yet heard their voice, so you do NOT "
    "know who they are — not their name, their rank, their business, nor "
    "anything of their dress or bearing. Once they speak you will know the "
    "voice if it is one you know")


def _blank():
    return {"voice": False, "named": False, "heard_player": False,
            "seen": False, "sighted": False}


def mark_unseen(cid, unseen=True):
    """Mark (or release) a soul as unseen by the player wherever they stand.
    Releasing forgets what was heard in either direction."""
    if not cid:
        return
    with _LOCK:
        if unseen:
            _UNSEEN.setdefault(cid, _blank())
        else:
            _UNSEEN.pop(cid, None)


def is_unseen(cid):
    """Is this soul unseen by the player right now? Marked, and not seen
    through an open door this moment (set_seen)."""
    if not cid:
        return False
    with _LOCK:
        rec = _UNSEEN.get(cid)
        return rec is not None and not rec.get("seen")


def is_marked(cid):
    """Is this soul in an exchange this module keeps (seen or not)?"""
    if not cid:
        return False
    with _LOCK:
        return cid in _UNSEEN


def set_seen(cid, seen=True):
    """Let sight pass (the door stands open) or stop it again (shut), KEEPING
    what was heard in either direction. A no-op for an unmarked soul."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        if rec is not None:
            rec["seen"] = bool(seen)
            if seen:
                rec["sighted"] = True


def unseen_cids():
    """The souls unseen right now (marked, and not seen this moment)."""
    with _LOCK:
        return frozenset(c for c, r in _UNSEEN.items() if not r.get("seen"))


def note_voice_heard(cid):
    """The player heard this unseen soul speak a line."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        if rec is not None:
            rec["voice"] = True


def note_name_heard(cid):
    """The player heard this unseen soul's name spoken."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        if rec is not None:
            rec["named"] = True


def heard_state(cid):
    """{"voice", "named", "heard_player"} for an unseen soul; {} otherwise."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        return dict(rec) if rec is not None else {}


def note_player_heard_by(cid):
    """This unseen soul heard the player speak in the current exchange."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        if rec is not None:
            rec["heard_player"] = True


def player_heard_by(cid):
    """Has this soul heard the player speak in the current exchange? Only
    recorded for unseen souls (False for anyone else — the question does not
    arise for a soul who can see him)."""
    with _LOCK:
        rec = _UNSEEN.get(cid)
        return bool(rec and rec.get("heard_player"))


def clear():
    """Forget every unseen soul (a world swap, a probe)."""
    with _LOCK:
        _UNSEEN.clear()
