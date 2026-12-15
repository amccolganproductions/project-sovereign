"""THE CONDUCTOR - the idle engine's pipeline, and the rhythm the client follows.

(2026-10-06, plans/conductor.md phase 1.) The model is not the bottleneck; the
SCHEDULE was. One pulse did one thing, a scene line lived INSIDE the request, a
live scene locked the whole keep out, and the client pulsed every six seconds
whatever was happening. The pipeline instead keeps exactly one background model
job in flight whenever there is work, and every pulse does two things in order:

    (a) APPLY the job that finished - a scene line is committed (npc_scene.
        advance_commit), a decision is executed - on the request thread, where
        the Kuzu connection lives;
    (b) CHOOSE and START the next job: its prompt is built on the request thread
        (the database reads), and only the model call goes to the background
        thread.

This module holds the small amount of state that is about the PIPELINE rather
than about any one kind of job: who held the slot last (so a live scene and the
league alternate one for one), how long the recent jobs took (so the server can
tell the client when to look again), and whether anything at all can act (so a
keep with nothing to do is asked about only every twenty seconds). It touches no
database and no game state - live-only, like every other idle layer - and idle_
engine.pump is its only writer.

PHASE 2 - THE LEAGUE IN ROUNDS, GATED BY GAME TIME (2026-10-06). The user's rule:
"I wouldn't have the idle engine league loop back around unless a certain number
of minutes passes in game. This way, if the player is truly AFK, then there won't
be hours worth of stuff happen in the space of 2 minutes of game time." A pulse
buys no game time, so an AFK lord means a frozen clock; the rounds below are what
turn that into "one round and then quiet". The league's ordinary turns are dealt
in ROUNDS: every eligible soul gets at most ONE per round, most urgent first, and
a new round opens only when ROUND_MIN game minutes have passed since the current
one opened - never because the round ran out. This module holds the round's
bookkeeping (who has had their turn, who has had their one urgent extra); the
pump decides who is eligible and who is busy, and which lanes stand outside it.

THE MULTI-PERSON PARLEY GATE (user, 2026-10-06). While the lord's parley holds two
or more NPCs (parley_session.multi_live - the circle that bids every turn) the
pipeline starts NO new model job: that bid is on his critical path, on the same
slot, and a bid that queues behind a background job costs him 3-4 s a turn. A job
already in flight finishes and is applied as usual; everything with no model call
goes on. This module holds only the gate's EDGE (so the monitor says once when it
closes and once when it lifts); idle_engine._pump holds the gate itself, and the
pulse answers while it is closed with the feet beat if anything is afoot, else
the quiet beat - never the ready one, since nothing can start.
"""
import threading
import time
from collections import deque

# What the pulse response's `next_pulse_ms` may say. A job in flight: when it
# should be done, never sooner than the floor (a pulse any closer is a pulse
# that finds the job still running) nor later than the ceiling. Nothing can act:
# the lazy beat. Otherwise the floor - the next pulse starts the next job.
FLOOR_MS = 1500
CEIL_MS = 10_000
QUIET_MS = 20_000
READY_MS = FLOOR_MS
# A job's duration before any has been measured: about what a scene line costs.
DEFAULT_JOB_S = 4.0
# The margin added to the expected finish, so the pulse lands just AFTER it.
MARGIN_MS = 250
# How many recent jobs the estimate averages.
WINDOW = 6
# What the pulse response says when the league has nothing to start but a soul is
# still walking, hunting or following (the feet step on the pulse): the gait's own
# old beat. Neither the 20 s of a keep with nothing at all to do - a walker would
# crawl, one room per twenty seconds - nor the floor, which would run every walk
# four times faster than it ever did.
FEET_MS = 6000
# THE READING GAP (user, 2026-10-06: "I could barely read the speech bubbles
# before they disappeared and the next one appeared... add 3 more seconds").
# Once a scene line is SHOWN, the next pulse - which may show the next line -
# comes no sooner than LINE_GAP_S after it. The model is not slowed: the next
# job still starts at once and simply waits, done, for the pulse. ~4 s was the
# pipeline's natural line-to-line gap; 3 s more to read.
LINE_GAP_S = 7.0

# THE ROUND (phase 2). A new round opens only when this many GAME minutes have
# passed since the current one opened. Ten: long enough that the household cannot
# take more than a handful of turns in a short stretch of the lord's time, short
# enough that a lord spending his minutes sees the keep breathe.
ROUND_MIN = 10

_lock = threading.Lock()
_durations = deque(maxlen=WINDOW)    # seconds, newest last
_state = {
    "last": None,          # "scene" | "league": who held the slot most recently
    "quiet": False,        # the last pump found nothing that could act
    "scene_this_pump": False,   # a scene line took the floor in the current pump
    "shown_at": None,           # monotonic time the last scene line was SHOWN
    "feet": False,         # nothing to START, but feet are stepping on the pulse
    "held": False,         # the multi-person parley gate is closed (no model job starts)
}
# The league's round. `acted`: cid -> the urgent things that soul had on her plate
# when she took her turn this round (a frozenset of (kind, token) pairs); `extra`:
# the souls who have spent their one urgent extra turn; `undo`: how to take back
# the latest turn, if it turns out never to have been spent (a deferred one).
_round = {"n": 0, "opened": None, "acted": {}, "extra": set(),
          "undo": None, "spent_logged": False}


def reset():
    """Forget everything (a world switch, a probe's clean slate)."""
    with _lock:
        _state["shown_at"] = None
        _durations.clear()
        _state["last"] = None
        _state["quiet"] = False
        _state["scene_this_pump"] = False
        _state["feet"] = False
        _state["held"] = False
        _round.update(n=0, opened=None, acted={}, extra=set(), undo=None,
                      spent_logged=False)


# ---- job durations ---------------------------------------------------------

def record_duration(seconds):
    """A job has finished and took `seconds` of the model's time."""
    try:
        sec = float(seconds)
    except (TypeError, ValueError):
        return
    if sec <= 0:
        return
    with _lock:
        _durations.append(sec)


def expected_job_s():
    """How long a job is expected to take: the mean of the recent ones."""
    with _lock:
        if not _durations:
            return DEFAULT_JOB_S
        return sum(_durations) / len(_durations)


# ---- the alternation -------------------------------------------------------

def begin_pump():
    """A pump is starting: nothing has taken the floor yet, and the keep is not
    (yet) known to be idle."""
    with _lock:
        _state["scene_this_pump"] = False
        _state["quiet"] = False
        _state["feet"] = False


def end_pump(busy_before, busy_now):
    """A pump has ended. A slot that was free when it began and is held now was
    taken by the league (the scene says so itself, in note_start) - so the next
    time both have work, it is the other's turn."""
    with _lock:
        if (not busy_before) and busy_now and not _state["scene_this_pump"]:
            _state["last"] = "league"


def note_start(kind):
    """`kind` ("scene" | "league") has just taken the slot."""
    with _lock:
        _state["last"] = kind
        if kind == "scene":
            _state["scene_this_pump"] = True


def last_kind():
    with _lock:
        return _state["last"]


def scene_first():
    """Whose turn is it when BOTH a live scene and a league soul could act: the
    scene's, unless the scene held the slot last. One for one."""
    with _lock:
        return _state["last"] != "scene"


# ---- the multi-person parley gate ------------------------------------------

def note_hold(flag):
    """The pump has looked at the gate: `flag` True when the lord's parley holds
    two or more NPCs. Returns "closed" the moment it closes, "lifted" the moment it
    opens again, None when nothing changed - so the monitor logs each edge once."""
    flag = bool(flag)
    with _lock:
        if flag == _state["held"]:
            return None
        _state["held"] = flag
        return "closed" if flag else "lifted"


def is_held():
    """Is the gate closed - is the pipeline holding every new model job?"""
    with _lock:
        return bool(_state["held"])


# ---- whether anything can act ---------------------------------------------

def set_quiet(flag):
    with _lock:
        _state["quiet"] = bool(flag)


def is_quiet():
    with _lock:
        return bool(_state["quiet"])


def set_feet(flag):
    """The league has nothing to start, but a walk, a hunt or a tail is stepping on
    the pulse metronome: the pulse must keep coming at the gait's own beat."""
    with _lock:
        _state["feet"] = bool(flag)


def is_feet():
    with _lock:
        return bool(_state["feet"])


def note_line_shown(now=None):
    """A scene line has just been committed and shown over a head: the next
    line waits out the reading gap (LINE_GAP_S)."""
    with _lock:
        _state["shown_at"] = time.monotonic() if now is None else now


def clear_reading_gap():
    """Forget the last shown line (a reset; probes)."""
    with _lock:
        _state["shown_at"] = None


def _reading_floor_ms():
    """How long until the last shown line has had its reading gap - 0 when it
    has (or no line has been shown). Real time always: it paces the screen."""
    with _lock:
        shown = _state.get("shown_at")
    if shown is None:
        return 0
    return max(0, int((shown + LINE_GAP_S - time.monotonic()) * 1000))


def next_pulse_ms(busy, since=None, now=None, quiet=None, feet=None):
    """The pulse response's beat: `_beat` below - and when the next pulse could
    SHOW a line (a job in flight, or ready to start one), never sooner than the
    reading gap of the last line shown. Held / quiet / feet beats show no line,
    so the gap does not touch them."""
    base = _beat(busy, since=since, now=now, quiet=quiet, feet=feet)
    if not busy and base != READY_MS:
        return base
    floor = _reading_floor_ms()
    return max(base, floor) if floor else base


def _beat(busy, since=None, now=None, quiet=None, feet=None):
    """The `next_pulse_ms` of a pulse response.

    busy   a job is in flight: the expected time until it is done - the recent
           mean less what it has already taken, plus a small margin - clamped to
           FLOOR_MS..CEIL_MS.
    quiet  nothing at all can act: QUIET_MS.
    feet   nothing to start, but feet are stepping on the pulse: FEET_MS.
    held   the multi-person parley gate is closed, so nothing CAN start: the feet
           beat if anything is afoot (above), else QUIET_MS - never READY_MS.
    else   READY_MS, so the next pulse starts the next job promptly.
    """
    if busy:
        t = time.monotonic() if now is None else now
        taken = max(0.0, t - since) if since else 0.0
        left_ms = (expected_job_s() - taken) * 1000.0 + MARGIN_MS
        return int(max(FLOOR_MS, min(CEIL_MS, left_ms)))
    # HELD: nothing can start, but the circle may break at any moment - the
    # feet beat (cheap, no model call) keeps the keep from lying dead for the
    # quiet 20 s after it does (orchestrator, 2026-10-06).
    if is_held():
        return FEET_MS
    if (is_quiet() if quiet is None else quiet):
        return QUIET_MS
    if (is_feet() if feet is None else feet):
        return FEET_MS
    return READY_MS


# ---- the league's rounds (phase 2) ------------------------------------------

def round_poll(now_min):
    """Open a new round if one is due; return its number when THIS call opened it,
    else None.

    Due means: none has opened yet (a fresh process), or at least ROUND_MIN GAME
    minutes have passed since the current one opened, or the clock has gone
    BACKWARDS (a different world was loaded into the live process). Never because
    the round ran out: a spent round on a frozen clock simply stays spent, and
    that is the whole of the user's AFK rule. `now_min` is the game clock."""
    now_min = int(now_min)
    with _lock:
        opened = _round["opened"]
        if opened is not None and 0 <= now_min - opened < ROUND_MIN:
            return None
        _round["n"] += 1
        _round["opened"] = now_min
        _round["acted"] = {}
        _round["extra"] = set()
        _round["undo"] = None
        _round["spent_logged"] = False
        return _round["n"]


def round_number():
    with _lock:
        return _round["n"]


def round_opened():
    """The game minute the current round opened at, or None before the first."""
    with _lock:
        return _round["opened"]


def round_minutes_left(now_min):
    """Game minutes until the next round may open (0 when one is due now)."""
    with _lock:
        opened = _round["opened"]
        if opened is None:
            return 0
        return max(0, ROUND_MIN - (int(now_min) - opened))


def round_turns():
    """How many souls have taken their turn in the current round."""
    with _lock:
        return len(_round["acted"])


def round_has_acted(cid):
    with _lock:
        return cid in _round["acted"]


def round_may_act(cid, urgent=frozenset()):
    """May this soul take a league turn in the open round?

    Yes if she has not had one. Once she has, only ONE extra - and only when
    something urgent has come onto her plate SINCE her turn (`urgent` holds this
    moment's (kind, token) pairs; the turn recorded the ones she already had):
    new mail, a fresh grievance. The same item never grants it twice, and the
    extra is spent once per round."""
    with _lock:
        seen = _round["acted"].get(cid)
        if seen is None:
            return True
        if cid in _round["extra"]:
            return False
        return bool(frozenset(urgent) - seen)


def round_note_turn(cid, urgent=frozenset()):
    """`cid` has taken a league turn this round (a model job started for her, or
    her turn ran inline). A second turn is her urgent extra."""
    urgent = frozenset(urgent)
    with _lock:
        prev = _round["acted"].get(cid)
        was_extra = cid in _round["extra"]
        if prev is not None:
            _round["extra"].add(cid)
            _round["acted"][cid] = prev | urgent
        else:
            _round["acted"][cid] = urgent
        _round["undo"] = (cid, prev, was_extra)


def round_refund(cid):
    """The turn just taken for `cid` came to nothing (a deferred turn: the hour
    was never spent, she keeps it). Take it back - once, and only if it is the
    latest turn noted for her."""
    with _lock:
        undo = _round["undo"]
        if not undo or undo[0] != cid:
            return False
        _round["undo"] = None
        _, prev, was_extra = undo
        if prev is None:
            _round["acted"].pop(cid, None)
        else:
            _round["acted"][cid] = prev
        if not was_extra:
            _round["extra"].discard(cid)
        return True


def round_forget(cid):
    """A soul is gone (death, exile): she holds no place in the round."""
    with _lock:
        _round["acted"].pop(cid, None)
        _round["extra"].discard(cid)
        if _round["undo"] and _round["undo"][0] == cid:
            _round["undo"] = None


def round_note_spent():
    """The round has nobody left who can act. True the FIRST time it is said in
    a round (so the monitor logs it once, not on every quiet pulse)."""
    with _lock:
        if _round["spent_logged"] or _round["opened"] is None:
            return False
        _round["spent_logged"] = True
        return True
