"""
The page at the door — audience management as theatre.

The audience queue (one pending approach at a time) kept seekers from
dog-piling the lord, but it was silent machinery: an over-budget seeker
lingered mutely. This engine replaces the mute wait at the PLAYER's door
with a PLAY, staged at the physical threshold every castle room already
has:

    Seeker arrives while the lord is busy (mid-parley, or another
    approach already pending). The lord's own PAGE — who stands in the
    room every castle pass (valet shadow) — meets them at the door:

      PAGE:   "My lord already has an audience — is it urgent, or can
               you come back later?"                      (template)
      SEEKER: "I must speak with him NOW."     (model, in character —
               or they bow out and return another hour)
      PAGE →  the lord, aloud: "{Lady Ethel} is here, my lord — she
               says it is urgent. Shall I send her away, or let her
               in?"          (an approach-parley when the lord is free;
                              a directed line into his OPEN parley when
                              he is mid-audience)
      LORD:   answers in his OWN SPOKEN WORDS — "tell her to come back
               after supper" — caught from his next /api/chat turn and
               interpreted (admit | refuse | wait), his phrasing carried
               back verbatim-ish.
      PAGE →  the seeker: "The lord is indisposed — come back after
               supper."                                   (template)
      SEEKER: decides in character: LEAVE (a slight remembered), WAIT
               by the door, or STORM IN (the honest barge-in).

    Silence is an answer: an ignored relay times out and the page
    withdraws — "the lord could not be drawn away" — and the seeker is
    told to come back later.

Every line is AUDIBLE at the threshold: feed lines land when the player
stands in either room flanking the door. The seeker never sets foot in
the lord's room until admitted (or storming) — the first daytime door
law this world has had.

State is live-only, like errands: a restart drops a mid-play scene and
the world self-heals (the seeker's hold expires; the page resumes his
shadow). The seeker's two decisions ride the idle engine's ABSOLUTE-
PRIORITY door lane on the single-flight background slot — the keep's
one background CONVERSATION slot (parley_session) is never claimed, so
a real scene elsewhere is never blocked.

TODO(door-npc-lords): the whole play is player-door-only for now. The
seams are marked where an NPC lord's version would differ (busy-state =
npc_scene membership; the lord's answer = a summons-style decision turn
instead of spoken words).
"""
import collections
import threading
import time
import zlib

DOOR_DEADLINE_MIN = 240      # a play nobody finishes lapses by evening
DOOR_ASK_TIMEOUT_MIN = 20    # an unanswered seeker decision falls to the understudy
AWAIT_TTL_REAL_S = 240.0     # the lord's silence is an answer after this
DIRECTED_TTL_REAL_S = 90.0   # a directed line nobody consumed falls to the feed
RELAY_TTL_REAL_S = 300.0     # the page's staged approach outlives UI lingering
DONE_KEEP_MIN = 240          # finished plays stay visible this long
DEFAULT_RETRY_MIN = 120      # "come back later", when the lord names no hour
DOOR_TALK_TURNS = 2          # bf1107b P4: the page's talk at the door is SHORT
DOOR_TALK_MAX_MIN = 25       # ...and is closed by the play if the scene drags
PAGE_WALK_MAX_MIN = 25       # a page that cannot reach the lord speaks where he stands

_plays = {}                  # play_id -> rec (live-only)
_seq = {"n": 0}
_LOCK = threading.RLock()
# PENDING DIRECTED LINES — A QUEUE, NOT A SLOT.
#
# This was `{"rec": None}`: one line, and a second `queue_directed_line`
# silently overwrote the first. Harmless while only the page's relay used the
# door; fatal once a KNOCKING seeker enters by it too (souls-who-speak epic,
# 2026-09-06) — two souls arriving at the lord's open talk in the same pump
# lost the first of them, words and all. Oldest first; the bound keeps a
# stalled box from hoarding an afternoon of them.
_directed = collections.deque(maxlen=5)

DOOR_HOLD_STATIC = (
    "You are a {door_keeper_word} in a lord's household in the year 1066, keeping {lord_honorific}'s door. A caller "
    "has come to it, and {lord_honorific} is already in audience with someone. Tell the caller, in one short spoken "
    "line in your own voice, that {lord_honorific} is occupied, and ask whether their business presses or can wait. "
    "Let your nature show in how you say it. Speech only: nothing the narrator would say, no asterisks, no name tag. "
    'Add nothing the facts do not give you. Reply with JSON only: {{"line": "<your words>"}}.'
)

DOOR_RELAY_STATIC = (
    "You are a {door_keeper_word} in a lord's household in the year 1066. A caller waits at the door and presses to "
    "be heard. Step to {lord_honorific} and tell them so, in one short spoken line in your own voice: who the caller "
    "is, as the facts name them, and what they want, if the facts give it - if not, say they would not say. Then ask "
    "what you should tell them. Speech only: nothing the narrator would say, no asterisks, no name tag. Add nothing "
    'the facts do not give you. Reply with JSON only: {{"line": "<your words>"}}.'
)

DOOR_RETURN_STATIC = (
    "You are a {door_keeper_word} in a lord's household in the year 1066, coming back to a caller at the door with "
    "{lord_honorific}'s answer. Give it in one short spoken line in your own voice: if the answer is \"admit\", bid "
    "them in; if it is \"refuse\", tell them {lord_honorific} will not see them now; if it is \"unanswered\", tell them you "
    "could not draw {lord_honorific} away and they should try again later. Speech only: nothing the narrator would "
    'say, no asterisks, no name tag. Add nothing the facts do not give you. Reply with JSON only: {{"line": "<your '
    'words>"}}.'
)

# The seeker's two in-character decisions (the door lane, background slot).
DOOR_URGENCY_STATIC = (
    "You are a character in a grounded medieval life-simulation (year "
    "1066). You came to speak with the ruler of this household - the one "
    "lord_sex and lord_honorific in the user message describe; speak of "
    "and to them accordingly - and the one who keeps their door (the "
    "user message's door_keeper_word) bars the way: the ruler already has "
    "an audience. Is it urgent, or can you come back later? Decide IN "
    "CHARACTER from your nature, your errand and how you stand toward the "
    "ruler. Pressing means the keeper will carry word in and the ruler "
    "will judge whether you were worth interrupting for. "
    "Reply ONLY strict JSON: "
    '{"reasoning": "<one private sentence>", "press": true|false, '
    '"line": "<the one thing you SAY to the keeper, in your own voice>"}'
)

# The seeker in an OPEN room (bug inbox 10-21 eve, user: no knock where there is
# no door - "if they are seeking me and see that I'm in a parley, ask them if
# they want to interrupt or wait"). Same reply shape as the barred door, so the
# lane's parser and understudy are shared: press = interrupt.
DOOR_ROOM_STATIC = (
    "You are a character in a grounded medieval life-simulation (year "
    "1066). You came to speak with the ruler of this household - the one "
    "lord_sex and lord_honorific in the user message describe; speak of "
    "and to them accordingly - and find them in the same open room, "
    "already deep in talk with someone else. There is no door and no one "
    "to bar you: the choice is yours. Interrupt now, or wait until their "
    "talk is done? times_already_waited says how long you have stood "
    "waiting already. Decide IN CHARACTER from your nature, your errand, "
    "how pressing it is and how you stand toward the ruler; interrupting "
    "the ruler mid-talk is a liberty they may resent. "
    "Reply ONLY strict JSON: "
    '{"reasoning": "<one private sentence>", "press": true|false, '
    '"line": "<what you will SAY to the ruler when you step up - now if you '
    'interrupt, or when their talk is done if you wait - in your own voice>"}'
)

DOOR_REACT_STATIC = (
    "You are a character in a grounded medieval life-simulation (year "
    "1066). You came to speak with the ruler of this household - the one "
    "lord_sex and lord_honorific in the user message describe; speak of "
    "and to them accordingly - and were turned away at their door; the "
    "one who keeps it (door_keeper_word) has just carried the answer out "
    "to you. Decide IN CHARACTER what you do: leave (swallow it, for now), "
    "wait (settle by the door until the ruler is free), or storm (force "
    "your way in past the keeper - a grave breach the household will "
    "speak of). Weigh your nature, your errand, and what you have to fear "
    "from the ruler. Reply "
    "ONLY strict JSON: "
    '{"reasoning": "<one private sentence>", '
    '"react": "leave"|"wait"|"storm", '
    '"line": "<the one thing you SAY as you do it, in your own voice>"}'
)


def _seam(text, cap):
    t = (text or '').strip()
    return t if len(t) <= cap else t[:cap].rsplit(' ', 1)[0].rstrip(',;:') + '…'


def _new_id():
    _seq["n"] += 1
    return f"door_{_seq['n']}"


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def active_play(fort_id):
    return next((r for r in _plays.values()
                 if r["fort"] == fort_id and r["stage"] != "done"), None)


def page_busy(page_cid):
    """errand_engine.page_engaged folds this in: a page mid-play carries
    nothing else."""
    return any(r["page"] == page_cid and r["stage"] != "done"
               for r in _plays.values())


def directed_waiting():
    """A relay (a knock, or a storm) waits for the player's open parley to
    consume it — /api/idle/pulse advertises this so the client probes the
    interject. Scans: an expired head must not hide a live line behind it."""
    now = time.monotonic()
    return any(now < (r or {}).get("deadline", 0) for r in _directed)


def queue_directed_line(page_cid, shown_name, line, play_id, join_cid=None,
                        hostile=False, room=None, kind="page",
                        overheard=False, generate=False, why=None,
                        reasoning=None, word_ids=None, fetched_cid=None):
    """`kind` says who is coming through the door: "page" (a relay carried in
    from the door play) or "knock" (a seeker who walked up on a talk already
    in progress and was given words rather than a canned brush-off). The
    interject reads it to pick the newcomer's role, motive and stage action.

    `generate` (PLAN_opener N2, 11-30): no line is carried - the joiner's first
    word is a real turn of the talk (/api/parley/interject plays it through the
    opener lane), told `why` she came (her entry reason) and her `reasoning`.
    `fetched_cid`: the summoned soul a page brings home with this knock - she
    steps in with him (errand_engine.admit_fetched_with); no other does."""
    _directed.append({"page": page_cid, "name": shown_name, "line": line,
                      "play_id": play_id, "join": join_cid or page_cid,
                      "hostile": hostile, "room": room, "kind": kind,
                      "overheard": bool(overheard),
                      "generate": bool(generate), "why": why or None,
                      "reasoning": reasoning or None,
                      # household word she carries (no beat records it here)
                      "word_ids": list(word_ids or ()) or None,
                      "fetched_cid": fetched_cid or None,
                      "deadline": time.monotonic() + DIRECTED_TTL_REAL_S})


def pop_directed_line():
    """Single-consume, OLDEST FIRST; expired lines are dropped on the way
    past (the pump's fallback feed line covers them)."""
    while _directed:
        rec = _directed.popleft()
        if time.monotonic() < rec["deadline"]:
            return rec
    return None


def _hon(conn):
    try:
        from db import valet_engine
        return valet_engine._honorific(conn)
    except Exception:
        return "my lord"


def _page_word(role_str):
    return "handmaid" if "handmaid" in (role_str or "").lower() else "page"


def _log(conn, cid, name, text, now_min, target=None, applied=None):
    try:
        from db.idle_engine import _log_lane
        _log_lane("door", cid, name, text, now_min, target=target,
                  applied=applied)
    except Exception:
        pass


# Rooms where a door line was just spoken out of the lord's hearing: the pulse's
# lintel murmur reads this (bug inbox 10-21 eve: a relayed door line is SPEECH,
# never Chronicle text - in the lord's room it is a speech bubble with the
# Join contract, beyond a door it is the murmur and never the words).
_murmur = {}                 # room_id -> monotonic expiry
MURMUR_TTL_REAL_S = 25.0


def murmur_rooms():
    """Rooms a door line has just been murmured in (words withheld)."""
    now = time.monotonic()
    for r in [r for r, t in _murmur.items() if t <= now]:
        _murmur.pop(r, None)
    return set(_murmur)


def _speak(events, locations, player_id, rooms, who, line, cid=None):
    """A threshold line reaches the lord as SPEECH (bug inbox 10-21 eve).

    The old route appended `who: "line"` to the feed, which is Chronicle text
    - every other spoken line the lord can hear is a bubble over its speaker
    with a Join button. So: the speaker is in the lord's own room -> the line
    is queued on npc_scene.show_line (the bubble); the speaker is across the
    door from him (he stands in the other flanking room) -> words through
    wood are no words, only the lintel murmur (`murmur_rooms`)."""
    if not line:
        return
    here = locations.get(player_id)
    if not here or here not in {r for r in rooms if r}:
        return
    spot = locations.get(cid) if cid else None
    if not cid or not spot or spot == here:
        try:
            from db import npc_scene
            npc_scene.show_line(f"door|{cid or who}", cid or f"door:{who}",
                                who, line)
            return
        except Exception as exc:
            print(f"[door] speech bubble skipped: {exc}")
            return
    _murmur[spot or here] = time.monotonic() + MURMUR_TTL_REAL_S


def _narrate(events, locations, player_id, rooms, text):
    if events is not None and text \
            and locations.get(player_id) in {r for r in rooms if r}:
        events.append(text)


def _release(conn, seeker_cid, now_min, next_after=None, urge=None):
    from db import idle_engine as ie
    n = ie._notes.get(seeker_cid)
    if not n:
        return
    n.pop("door", None)
    n.pop("door_ask", None)
    n["next_after"] = next_after if next_after is not None else now_min
    if urge is not None:
        n["urge"] = max(n.get("urge", 0), urge)


def _main_live():
    from db import idle_engine as ie
    return ie._main_live()


def _in_players_parley(player_id):
    m = _main_live()
    members = set(getattr(m, "active_parley_members", None) or []) if m else set()
    return (m, members) if player_id in members else (m, set())


def _release_page_from_parley(page_cid):
    """bf1107b review r2 (Argon, page_parley_roster_and_walk): the page must not
    stay in the lord's parley roster once his errand is not the lord's talk. A
    page still in active_parley_members is read by npc_scene as 'the lord called
    one of them away' (the door talk dies on its first pulse) and by
    idle_engine._advance_gotos as 'in talk' (his walk back to the door pauses)."""
    try:
        m = _main_live()
        if m is not None:
            m.active_parley_members.discard(page_cid)
            m._drop_seek_state(page_cid)  # out of the circle: his seek state goes (review C5)
            m.turns_since_last_speech.pop(page_cid, None)
    except Exception:
        pass


def _page_keeps_the_door(conn, page_cid, now_min):
    """Door duty is its OWN duty: waking hours and not stood down for leave.
    A WAIT post never disqualifies — valet_engine.on_duty says False for a
    posted page (no meal calls from a fixed post), but a page told to wait
    without the door is not off duty, he is exactly where a doorman stands.
    The co-location check decides whether his post actually flanks the door."""
    try:
        from db import valet_engine as ve
        # Waking hours are the household's for the date (room lighting epic).
        if not ve.duty_hour_at(now_min):
            return False
        blob = ve._load(conn)
        if ve._dismissed_until(blob) > now_min:
            return False
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# The intercept (called from idle_engine._stage_arrival, cordial arrivals)
# ---------------------------------------------------------------------------

def try_intercept(conn, ctx, decision, locations, player_id, events_out,
                  room, cordial, now_min):
    """Divert a cordial arrival at a BUSY lord into the doorway play.
    Returns "seek:door" when the page takes them; None falls through to the
    linger queue (no page, page off-duty/busy/elsewhere, a play already
    live, or the lord is simply free)."""
    try:
        cid, name = ctx["cid"], ctx["name"]
        flags = decision.get("flags") or {}
        if not cordial or decision.get("urgent"):
            return None
        if flags.get("valet") or flags.get("valet_routine") \
                or flags.get("door_relay") or flags.get("door_admitted") \
                or flags.get("storm"):
            return None

        # Is the lord busy? Mid-parley, or an approach already pending.
        # TODO(door-npc-lords): busy-state for an NPC lord would read
        # npc_scene membership / council session instead.
        from db import idle_engine as ie
        m = _main_live()
        in_parley = bool(m and player_id in
                         (getattr(m, "active_parley_members", None) or set()))
        if not in_parley and not ie._live_approaches:
            return None

        fort_id = ctx.get("fort_id") or ""
        if active_play(fort_id):
            return None  # one play at a time; the queue takes the rest

        threshold = locations.get(cid)
        at_door = bool(threshold) and threshold != room
        if not threshold:
            threshold = room

        from db.household_generator import page_of
        page = page_of(conn, player_id)
        if not page or page == cid:
            return None
        if not _page_keeps_the_door(conn, page, now_min):
            return None
        from db import errand_engine
        if errand_engine.page_engaged(page):
            return None
        if locations.get(page) not in (room, threshold):
            # Neither in the lord's room nor at the door's far side — the
            # shadow lags a pass, or he holds some other post; the queue
            # covers this hour. A page told to WAIT WITHOUT the door stands
            # in the threshold room, and is the ideal doorman.
            return None

        prow = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, c.roles", {"id": page})
        page_name = (prow[0] if prow else None) or "the page"
        pword = _page_word(" ".join((prow[1] if prow else None) or []))
        shown = ie._seeker_shown_name(conn, cid, name, player_id)

        rec = {"id": _new_id(), "fort": fort_id,
               "page": page, "page_name": page_name, "page_word": pword,
               "seeker": cid, "seeker_name": name, "seeker_shown": shown,
               "lord_room": room, "threshold_room": threshold,
               "at_door": at_door,
               "opening": _seam(decision.get("opening"), 400) or None,
               # her errand and her reckoning, for her first turn once admitted
               # or stormed in (review N7: held at the door, both were lost)
               "why": _seam(decision.get("why"), 300) or None,
               "reasoning": _seam(decision.get("reasoning"), 400) or None,
               "word_ids": list(flags.get("word") or ()) or None,
               "seeker_line": None, "urgent": False,
               "stage": "ask", "verdict": None, "message": None,
               "retry_min": DEFAULT_RETRY_MIN,
               "created_min": now_min, "created_tick": ie._pulse_tick["n"],
               "asked_min": None, "asked_tick": None,
               "await_deadline_real": None, "directed_queued": False,
               "outcome": None, "done_min": None, "done_tick": None}
        rec.update(_lord_facts(conn))
        _plays[rec["id"]] = rec

        n = ie._note(cid)
        n["door"] = rec["id"]
        n["next_after"] = now_min + 600  # held for the play; released at its end

        ask = (_relay_line(conn, rec, "hold")
               if locations.get(player_id) in {room, threshold} else "")
        if at_door:
            _narrate(events_out, locations, player_id,
                     (room, threshold),
                     f"At the door, {page_name} meets {shown}.")
        else:
            _narrate(events_out, locations, player_id, (room, threshold),
                     f"{page_name} steps in front of {shown}, a pace short "
                     f"of you.")
        _speak(events_out, locations, player_id, (room, threshold),
               page_name, ask, cid=page)
        try:
            ie._write_plan_note(conn, cid,
                                f"A {pword} held me at the lord's door; "
                                f"my business waits on their word.", now_min)
        except Exception:
            pass
        _log(conn, cid, name, f"is held at the door by {page_name}", now_min,
             target=page_name, applied="door:held")
        return "seek:door"
    except Exception as exc:
        print(f"[door] intercept skipped: {exc}")
        return None


def begin_page_relay(conn, knock, business, locations, player_id, now_min,
                     why=None, reasoning=None, word_ids=None):
    """bf1107 D-DOOR-1 (user 11-07: "Bjorn answers the door, yet I'm still
    pulled into the conversation. It's meant to be that he answers and then
    tells me what they want, and I can tell him to let them in or not").

    The lord told his PAGE to answer a knock (idle_engine.answer_knock,
    choice 'page'). The page has opened the door; the seeker stays on her
    threshold. Instead of opening a talk between the LORD and the seeker, the
    page takes her business and carries it to the lord through the existing
    relay: a play that starts at stage "relay" (the page's own model-written
    line, a directed line into the lord's open talk or the page's approach
    when he is free), then the lord's chips (door_matters: Admit them / Have
    them wait / Send them away) settle it, exactly as for a held seeker.
    `business` = the seeker's own WORDS (her model-written opening) or "";
    `why` = her private reason, kept apart: it is only ever handed to the
    opener writer on admit (never spoken as a line, never shown to the page
    as what she said - bf1107 D-DOOR-1 review).
    -> the play id, or None (a play already live, no fort: the caller keeps
    the old threshold talk)."""
    try:
        from db import idle_engine as ie
        cid, name = knock["seeker_cid"], knock["seeker_name"]
        fort_id = knock.get("fort_id") or ""
        page = knock.get("page_cid")
        if not page or active_play(fort_id):
            return None
        prow = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN c.name, c.roles", {"id": page})
        page_name = (prow[0] if prow else None) or knock.get("page_name") or "the page"
        pword = _page_word(" ".join((prow[1] if prow else None) or []))
        shown = ie._seeker_shown_name(conn, cid, name, player_id)
        rec = {"id": _new_id(), "fort": fort_id,
               "page": page, "page_name": page_name, "page_word": pword,
               "seeker": cid, "seeker_name": name, "seeker_shown": shown,
               "lord_room": knock["room_id"], "threshold_room": knock["door_to"],
               "at_door": True,
               "opening": _seam(business, 400) or None,
               "why": _seam(why, 300) or None,
               "reasoning": _seam(reasoning, 400) or None,
               "word_ids": list(word_ids or ()) or None,
               "seeker_line": _seam(business, 220) or None, "urgent": False,
               "stage": "relay", "verdict": None, "message": None,
               "retry_min": DEFAULT_RETRY_MIN,
               "created_min": now_min, "created_tick": ie._pulse_tick["n"],
               "asked_min": None, "asked_tick": None,
               "await_deadline_real": None, "directed_queued": False,
               "outcome": None, "done_min": None, "done_tick": None}
        rec.update(_lord_facts(conn))
        with _LOCK:
            _plays[rec["id"]] = rec
        # bf1107b P4 (user 11-07: "page answers, opens a parley with a person
        # at the door. They talk. Then the page leaves that conversation, comes
        # to me, and says what they want"): before the relay the page and the
        # caller TALK, in a short npc_scene across the doorway. No voice, or
        # the keep's one background slot taken -> straight to the relay.
        _release_page_from_parley(page)   # bf1107b r2: not in the lord's roster at the door
        _open_door_talk(conn, rec, knock, locations, now_min)
        n = ie._note(cid)
        n["door"] = rec["id"]
        n["next_after"] = now_min + 600  # held for the play; released at its end
        try:
            ie._write_plan_note(conn, cid,
                                f"A {pword} answered the lord's door and took "
                                f"my business in; it waits on their word.",
                                now_min)
        except Exception:
            pass
        _log(conn, cid, name, f"is answered at the door by {page_name}",
             now_min, target=page_name, applied="door:held")
        return rec["id"]
    except Exception as exc:
        print(f"[door] page relay skipped: {exc}")
        return None


def _has_voice():
    import os
    if os.environ.get("SOVEREIGN_NO_LLM") == "1":
        return False
    return getattr(_main_live(), "ai_client", None) is not None


def has_live_door_talk():
    """True while a page-and-caller threshold talk (`door_talk`) is live.
    Used by idle_engine's enrichment gate to avoid starving door talk turns
    behind low-priority background character sheet builds."""
    with _LOCK:
        return any(r.get("stage") == "door_talk" for r in _plays.values())


def door_talk_waiting():
    """True when a live `door_talk` scene needs slot 1 for its next line
    (no started job in flight yet). Non-priority background jobs yield."""
    if not has_live_door_talk():
        return False
    try:
        from db import npc_scene
        sc = npc_scene.live()
        if not sc or not sc.get("door_play"):
            return False
        pj = npc_scene.pending_job()
        return pj is None or not getattr(pj, "started", False)
    except Exception:
        return False


def _open_door_talk(conn, rec, knock, locations, now_min):
    """bf1107b P4 stage 'door_talk': the page and the caller talk across the
    open door. Grounded with `premise` carrying `rec['why']` so word-bearers
    with `opening=None` state their actual errand instead of drifting into STM,
    while the page hears their business for the lord and keeps them at the
    threshold. -> True when the scene opened (stage 'door_talk'), else the
    play stays at 'relay'."""
    try:
        if not _has_voice():
            return False
        from db import npc_scene
        lord_word = "the lady" if rec.get("lord_sex") == "female" else "the lord"
        pword = rec.get("page_word") or "page"
        why_text = (rec.get("why") or "").strip()
        if why_text:
            seeker_premise = (
                f"You came to {lord_word}'s door with business: {why_text}. "
                f"The {pword} has opened the door; state your business plainly "
                f"and wait at the threshold for {lord_word}'s word."
            )
        else:
            seeker_premise = (
                f"You came to {lord_word}'s door seeking a word. "
                f"The {pword} has opened the door; state your business plainly "
                f"and wait at the threshold for {lord_word}'s word."
            )
        page_premise = (
            f"You are {lord_word}'s {pword} and have opened the door to a caller. "
            f"Hear who they are and what business they bring so you can report "
            f"it to {lord_word}, keeping them at the threshold until {lord_word} answers."
        )
        ok = npc_scene.open_scene(
            conn, rec["fort"],
            {"cid": rec["seeker"], "name": rec["seeker_name"]},
            {"cid": rec["page"], "name": rec["page_name"]},
            rec["lord_room"], now_min, opening=rec.get("opening"),
            reason="a caller at the lord's door", tone=None,
            premise={rec["seeker"]: seeker_premise, rec["page"]: page_premise},
            locations=locations, max_turns=DOOR_TALK_TURNS, no_date=True,
            threshold_rooms=(rec["lord_room"], rec["threshold_room"]))
        sc = npc_scene.live() if ok else None
        if not sc or sc["a"]["cid"] != rec["seeker"]:
            return False
        sc["door_play"] = rec["id"]
        from db import idle_engine as ie
        rec["scene"] = sc
        rec["talk_min"], rec["talk_tick"] = now_min, ie._pulse_tick["n"]
        rec["stage"] = "door_talk"
        return True
    except Exception as exc:
        print(f"[door] door talk skipped: {exc}")
        return False


def on_door_scene_closed(sc, reason=""):
    """npc_scene.close's hook (bf1107b P4): the talk at the door is over,
    however it ended. What the CALLER actually said in it becomes the words the
    page carries to the lord; the play moves on to 'relay'."""
    with _LOCK:
        rec = _plays.get(sc.get("door_play"))
        if not rec or rec.get("stage") != "door_talk":
            return
        said = []
        try:
            from db import npc_scene
            lines = sc.get("lines") or []
            stage = npc_scene._stage_flags(sc, len(lines))
            by = sc.get("line_by") or []
            for i, t in enumerate(lines):
                if i < len(by) and by[i] == rec["seeker"] and not stage[i]:
                    try:
                        from db.name_knowledge import strip_narration
                        t = strip_narration(t)
                    except Exception:
                        pass
                    t = " ".join(str(t or "").replace("*", "").split())
                    if t:
                        said.append(t)
        except Exception as exc:
            print(f"[door] the door talk's lines unread: {exc}")
        if said:
            rec["seeker_line"] = _seam(" ".join(said), 320)
        rec["door_said"] = bool(said)
        rec["scene"] = None
        rec["stage"] = "relay"
        print(f"[door] the talk at the door ends ({reason}); the page "
              f"carries {rec['seeker_name']}'s word to the lord")
    try:
        from db import idle_engine as _ie_wk
        _ie_wk.wake_enrich_gate()
    except Exception:
        pass


def _step_door_talk(conn, rec, locations, player_id, events, now_min):
    """The talk at the door runs on the scene lane; this only watches it."""
    from db import idle_engine as ie
    from db import npc_scene
    sc = rec.get("scene")
    if sc is None or npc_scene.live() is not sc:
        # closed by a path that did not reach the hook, or replaced
        on_door_scene_closed(sc or {"door_play": rec["id"]}, "gone")
        if rec["stage"] == "door_talk":
            rec["stage"] = "relay"
        return
    if ie._elapsed(rec, now_min, "talk_min", "talk_tick") > DOOR_TALK_MAX_MIN:
        npc_scene.close("the hour grew late")   # its hook moves the play on


def _page_walk(conn, rec, dest, locations, now_min):
    """bf1107b P4: the page really WALKS (the goto lane) to `dest`. -> True
    while he is still on his way (the caller waits a pump); False when he
    stands there, cannot get there, or has walked too long (he then speaks
    from where he is - a play never stalls on feet)."""
    from db import idle_engine as ie
    page = rec["page"]
    here = locations.get(page)
    if not dest or not here:
        return False
    if here == dest:
        # bf1107b r2: arrived - forget the leg, or a later leg to the same room
        # (relay to the lord's room, back, relay again) reads as already begun.
        rec.pop("walk_dest", None)
        rec.pop("walk_failed", None)
        return False
    if rec.get("walk_dest") != dest:
        rec["walk_dest"], rec["walk_failed"] = dest, False
        verdict = ie._begin_goto(conn, rec["fort"], page, rec["page_name"],
                                 dest, ie._room_name_str(conn, dest) or "",
                                 locations, now_min)
        if verdict != "goto:begin":
            rec["walk_failed"] = True
            return False
        rec["walk_min"], rec["walk_tick"] = now_min, ie._pulse_tick["n"]
        return True
    if rec.get("walk_failed"):
        return False
    if (ie.goto_dest_of(page) == dest
            and ie._elapsed(rec, now_min, "walk_min", "walk_tick")
            <= PAGE_WALK_MAX_MIN):
        return True
    rec["walk_failed"] = True
    return False


# ---------------------------------------------------------------------------
# The open room (bug inbox 10-21 eve: "What door is he knocking on? I'm in the
# courtyard.") - the lord is in a parley in a room with NO bar on it. There is
# no door to knock at and no page to hold anyone: the caller DECIDES, on the
# same mind lane the door ask rides, whether to break in or to wait his turn.
# ---------------------------------------------------------------------------

ROOM_MAX_WAITS = 2           # waits before a caller gives the errand up


def begin_room_ask(conn, ctx, decision, locations, player_id, events_out,
                   room, now_min, asked=0):
    """Arm the seeker's INTERRUPT-or-WAIT decision (the urgency ask) for a
    lord who is mid-parley in an open room. Returns "seek:door" (the hold the
    caller treats as a sent seeker) or None when nothing was armed (she is
    already in a play)."""
    try:
        from db import idle_engine as ie
        cid, name = ctx["cid"], ctx["name"]
        n = ie._note(cid)
        if n.get("door") or n.get("door_ask"):
            return None
        shown = ie._seeker_shown_name(conn, cid, name, player_id)
        keep = {k: v for k, v in decision.items()
                if k in ("opening", "tone", "why", "reasoning", "flags",
                         "story", "lead_offer",
                         # the gossip she came to tell (review C7)
                         "tell_deed", "tell_from",
                         # the soul the lord sent for (review C2)
                         "fetched_cid", "fetched_name")}
        rec = {"id": _new_id(), "fort": ctx.get("fort_id") or "",
               "page": None, "page_name": "", "page_word": None,
               "seeker": cid, "seeker_name": name, "seeker_shown": shown,
               "lord_room": room, "threshold_room": room, "at_door": False,
               "open_room": True, "decision": keep, "asked_count": int(asked),
               "opening": _seam(decision.get("opening"), 400) or None,
               "seeker_line": None, "urgent": False,
               "stage": "ask", "verdict": None, "message": None,
               "retry_min": DEFAULT_RETRY_MIN,
               "created_min": now_min, "created_tick": ie._pulse_tick["n"],
               "asked_min": None, "asked_tick": None,
               "await_deadline_real": None, "directed_queued": False,
               "outcome": None, "done_min": None, "done_tick": None}
        rec.update(_lord_facts(conn))
        _plays[rec["id"]] = rec
        n["door"] = rec["id"]
        n["next_after"] = now_min + 600   # held for the ask; released at its end
        _log(conn, cid, name, "finds the lord in talk and weighs breaking in",
             now_min, applied="door:room-ask")
        return "seek:door"
    except Exception as exc:
        print(f"[door] room ask skipped: {exc}")
        return None


def _open_room_decided(conn, rec, decision, locations, player_id, events,
                       now_min):
    """The seeker has chosen. INTERRUPT (press): she walks up and speaks, by
    the same directed-line door an approach uses. WAIT: she holds within sight
    until his talk ends (idle_engine.room_wait), asked again if he leaves or
    an hour passes; after ROOM_MAX_WAITS waits she gives it up."""
    from db import idle_engine as ie
    cid = rec["seeker"]
    if "press" not in decision:
        # The understudy's press line is canned text: never spoken (an
        # interrupt speaks her own first turn in the talk, PLAN_opener).
        decision = {**_understudy_decision(conn, rec, "urgency"), "line": ""}
    line = _seam(decision.get("line"), 400) or None
    ctx = {"cid": cid, "name": rec["seeker_name"], "fort_id": rec["fort"]}
    dec = dict(rec.get("decision") or {})
    room = rec["lord_room"]
    rooms = (room,)

    def _done(outcome):
        rec["outcome"] = outcome
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]

    # An INTERRUPT enters speaking her own first turn (PLAN_opener N2, 11-30):
    # _knock_if_parley no longer needs written words, so the press is hers
    # whatever `line` the door ask wrote (bug inbox 10-21 eve gated it on one).
    press = bool(decision.get("press"))
    if press:
        _release(conn, cid, now_min)
        _done("interrupted")
        dec["urgent"] = True
        dec["flags"] = {**(dec.get("flags") or {}), "room_asked": True}
        _log(conn, cid, rec["seeker_name"], "breaks in on the lord's talk",
             now_min, applied="door:interrupt")
        try:
            # bf1107 D-DOOR-3 (user: "I can't see anything in the idle engine ... to tell me her
            # thought process, and if anything got stored to tell her future self why she was
            # angry"): the press is the seeker's own DECISION, kept as data with the model's
            # reasoning. 'door_react' stays in idle_engine._LEDGER_ROUTINE - this module records
            # its own entries (the other two are in _resolve_react). What she SAW is U4's.
            ie._ledger(conn, cid, "broke_in_on_the_lord",
                       {"at": "the lord's door", "while": "he was in talk",
                        "outcome": "pressed in and spoke"},
                       reason=_seam(decision.get("reasoning"), 400) or "", now_min=now_min)
        except Exception:
            pass
        ie._stage_arrival(conn, ctx, dec, locations, player_id, events,
                          room, True, now_min)
        return
    if rec.get("asked_count", 0) + 1 > ROOM_MAX_WAITS:
        # (no spoken line: `line` is what she would say on stepping up, and she
        # is leaving without stepping up)
        _narrate(events, locations, player_id, rooms,
                 f"{_cap(rec['seeker_shown'])} gives it up and goes.")
        try:
            ie._write_plan_note(conn, cid, "The lord was long in talk; I "
                                "shall seek him another hour.", now_min)
        except Exception:
            pass
        _release(conn, cid, now_min, next_after=now_min + 90
                 + zlib.crc32(f"{cid}|room".encode()) % 7, urge=3)
        _done("gave_up")
        _log(conn, cid, rec["seeker_name"], "gives up waiting on the lord",
             now_min, applied="door:room-gave-up")
        return
    # A WAIT never speaks (bug inbox 10-21 eve: the waiting soul popped a speech
    # bubble over her head while standing quietly by); when his talk ends and
    # she steps up, her first word is her own turn (PLAN_opener).
    _narrate(events, locations, player_id, rooms,
             f"{_cap(rec['seeker_shown'])} waits nearby for the lord to be "
             f"free.")
    try:
        ie._write_plan_note(conn, cid, "The lord is in talk; I wait my "
                            "moment.", now_min)
    except Exception:
        pass
    _release(conn, cid, now_min, next_after=now_min + 600)
    _done("waits")
    ie.room_wait(conn, ctx, dec, locations, room, now_min,
                 asked=rec.get("asked_count", 0) + 1)
    _log(conn, cid, rec["seeker_name"], "waits for the lord's talk to end",
         now_min, applied="door:room-waits")


# ---------------------------------------------------------------------------
# The pump steps (called from idle_engine.pump, same request thread)
# ---------------------------------------------------------------------------

def on_pump(conn, fort_id, locations, roster, player_id, events, now_min):
    from db import idle_engine as ie
    # Callers who WAITED out the lord's talk in an open room (bug inbox 10-21
    # eve): the talk ended, he left, or an hour passed.
    try:
        ie.tick_room_waiters(conn, locations, player_id, events, now_min,
                             fort_id=fort_id, roster=roster)
    except Exception as exc:
        print(f"[door] room waiters skipped: {exc}")
    if not _plays:
        return
    from db import location_chain as _lc_op
    with _LOCK:
        for rec in list(_plays.values()):
            if rec["stage"] == "done":
                if ie._elapsed(rec, now_min, "done_min", "done_tick") > DONE_KEEP_MIN:
                    _plays.pop(rec["id"], None)
                continue
            if ie._elapsed(rec, now_min, "created_min", "created_tick") > DOOR_DEADLINE_MIN:
                _lapse(conn, rec, locations, player_id, events, now_min)
                continue
            if not _lc_op.one_ground(rec["fort"], fort_id):
                continue
            if rec["stage"] == "ask":
                _step_ask(conn, rec, locations, player_id, events, now_min)
            elif rec["stage"] == "door_talk":
                _step_door_talk(conn, rec, locations, player_id, events,
                                now_min)
            elif rec["stage"] == "relay":
                _step_relay(conn, rec, locations, player_id, events, now_min)
            elif rec["stage"] == "await":
                _step_await(conn, rec, locations, player_id, events, now_min)
            elif rec["stage"] == "return":
                _step_return(conn, rec, locations, roster, player_id, events,
                             now_min)
            elif rec["stage"] == "reacting":
                _step_reacting(conn, rec, locations, player_id, events,
                               now_min)
        _reap_orphans(now_min)


def _reap_orphans(now_min):
    """A restart forgets plays but not notes: a seeker holding a `door` key
    for a play this module no longer knows is freed."""
    from db import idle_engine as ie
    for cid, n in list(ie._notes.items()):
        pid = n.get("door")
        if pid and pid not in _plays:
            n.pop("door", None)
            n.pop("door_ask", None)
            n["next_after"] = min(n.get("next_after", now_min), now_min)


def _step_ask(conn, rec, locations, player_id, events, now_min):
    """Arm the seeker's urgency decision (the door lane answers it); fall to
    the understudy if the lane never does."""
    from db import idle_engine as ie
    n = ie._note(rec["seeker"])
    if rec["asked_min"] is None:
        rec["asked_min"] = now_min
        rec["asked_tick"] = ie._pulse_tick["n"]
        n["door_ask"] = {"play_id": rec["id"], "stage": "urgency",
                         "page_name": rec["page_name"],
                         "opening": rec["opening"],
                         **_ask_facts(rec),
                         "asked_min": now_min,
                         "asked_tick": ie._pulse_tick["n"]}
        return
    if "door_ask" not in n and rec["stage"] == "ask":
        return  # claimed by the lane; the decision is in flight
    if ie._elapsed(rec, now_min, "asked_min", "asked_tick") > DOOR_ASK_TIMEOUT_MIN:
        _held = bool((n.pop("door_ask", None) or {}).get("mp_held"))
        on_door_decided(conn, rec["fort"],
                        _understudy_decision(conn, rec, "urgency",
                                             held=_held),
                        rec["seeker"], locations, player_id, events, now_min)


def _quoted(text):
    """A line to sit inside quotation marks and be followed by the sentence's
    own full stop: its END punctuation goes (bug inbox 10-21 eve: a seeker
    line ending in '.' rendered as '.".' - doubled)."""
    return (text or "").strip().strip("\"'“”‘’").rstrip(
        " .,;:—-…").strip()


def _cap(text):
    """A sentence starts with a capital ('a figure...' -> 'A figure...'; bug
    inbox 10-21 eve: the stranger's descriptor opened the page's line
    lowercase)."""
    t = (text or "").lstrip()
    return t[:1].upper() + t[1:]


def _lord_facts(conn):
    """Who the lord IS, for the door prompts' payloads (bug inbox 10-21 eve:
    the caller's line and the handmaid's verdict assumed a man - 'Tell him',
    'my lord' - for a duchess). The static prompt text is the orchestrator's;
    these are DATA fields only: `lord_sex`, `lord_honorific`."""
    try:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.gender")
        fem = bool(row and str(row[0] or "").lower().startswith("f"))
    except Exception:
        fem = False
    return {"lord_sex": "female" if fem else "male",
            "lord_honorific": "my lady" if fem else "my lord"}


def _ask_facts(rec):
    """The prompt-payload facts a door ask carries from its play record."""
    return {"lord_sex": rec.get("lord_sex"),
            "lord_honorific": rec.get("lord_honorific"),
            "door_keeper_word": rec.get("page_word"),
            "open_room": bool(rec.get("open_room")),
            "asked_count": int(rec.get("asked_count") or 0)}


def _relay_line(conn, rec, kind="relay"):
    import json, llm_util, os
    client = (None if os.environ.get("SOVEREIGN_NO_LLM") == "1"
              else getattr(_main_live(), "ai_client", None))
    if client is None:
        return ""
    row = (_one(conn, "MATCH (c:Character {id: $id}) RETURN "
                      "c.personality_description, coalesce(c.visible_traits, [])",
                {"id": rec["page"]}) if (conn and rec.get("page")) else None)
    pword, hon = rec.get("page_word") or "page", rec.get("lord_honorific") or _hon(conn)
    tmpl = (DOOR_HOLD_STATIC if kind == "hold" else
            DOOR_RELAY_STATIC if kind == "relay" else DOOR_RETURN_STATIC)
    v = "unanswered" if kind == "unanswered" else (rec.get("verdict") or "wait")
    facts = {"you": rec.get("page_name") or f"the {pword}",
             "your_nature": ((row[0] if row else "") or "")[:300],
             "traits": sorted((row[1] if row else None) or []),
             "lord_sex": rec.get("lord_sex") or "male",
             "lord_honorific": hon, "door_keeper_word": pword,
             "caller": (rec.get("seeker_shown") or "someone") if kind != "hold" else "",
             "what_they_want": _quoted(rec.get("seeker_line")) if kind == "relay" else "",
             "answer": ("refuse" if v == "wait" else v) if kind in ("return", "unanswered") else "",
             "lord_bade_wait": (v == "wait" and kind == "return")}
    data = llm_util.chat_json(
        client, tmpl.format(door_keeper_word=pword, lord_honorific=hon),
        json.dumps({k: val for k, val in facts.items() if val}),
        temperature=0.7, max_tokens=180, timeout=20.0, thinking_budget=0)
    line = str((data or {}).get("line") or "")
    try:
        from db.name_knowledge import strip_narration
        line = strip_narration(line)
    except Exception:
        pass
    line = " ".join(line.replace("*", "").split())[:220].strip().strip('"')
    return _cap(line) if line else ""


# The page's reason for coming to a free lord with word from the door (his entry
# reason, DYN_ENTRY_REASON's {why}). PLAN_opener N3.
# [PLACEHOLDER WORDING — the orchestrator owns these two lines.]
RELAY_ENTRY_WHY = ("{seeker} is at the lord's door asking to see the lord, and "
                   "you have come from the door to say so{said}")
RELAY_ENTRY_SAID = "; at the door they said: \"{line}\""


def _step_relay(conn, rec, locations, player_id, events, now_min):
    """Carry the word to the lord — a directed line into his open parley,
    or the page's own approach when he is free."""
    from db import idle_engine as ie
    m, members = _in_players_parley(player_id)
    # bf1107b P4: the page LEAVES the door and comes to the lord - a real walk
    # when he is not already in the lord's room (a same-room walk is none).
    lord_at = locations.get(player_id) or rec["lord_room"]
    # A BARRED OR PRIVATE ROOM: the page waits outside with his word (user
    # 12-02, "just have him wait outside"). His walk in is refused at the bar,
    # and the relay below would have PLACED him in the room anyway (its
    # directed line carries room=lord_at, which main's interject sets): the
    # bar breached by the back door. The play waits; its deadline still runs.
    if locations.get(rec["page"]) != lord_at:
        try:
            from db import door_locks as _dlk_r
            if _dlk_r.attendant_held_out(conn, lord_at, now_min, locations):
                return
        except Exception as exc:
            print(f"[door] the page's held-out check failed: {exc}")
    if _page_walk(conn, rec, lord_at, locations, now_min):
        return
    # A refused walk two+ doors back (a lock, a sitting) must not interject
    # into a parley from across the keep or place him into the lord's room:
    # _stage_arrival's _door_allows judges only the edge (from_room, lord_at).
    # One door off keeps the threshold relay / soft knock; further back waits
    # until DOOR_DEADLINE_MIN.
    if (rec.get("walk_failed") and locations.get(rec["page"]) != lord_at
            and ie._first_step(conn, locations.get(rec["page"]), lord_at) != lord_at):
        return
    if members:
        line = _relay_line(conn, rec)
        if not rec["directed_queued"]:
            queue_directed_line(
                rec["page"], rec["page_name"], line, rec["id"],
                room=(None if rec.get("walk_failed") else lord_at))
            rec["directed_queued"] = True
            rec["await_deadline_real"] = time.monotonic() + AWAIT_TTL_REAL_S
            rec.pop("walk_dest", None)
            rec.pop("walk_failed", None)
            rec["stage"] = "await"
            _log(conn, rec["page"], rec["page_name"],
                 f"carries word of {rec['seeker_shown']} to the lord's ear",
                 now_min, target=rec["seeker_shown"], applied="door:relay")
        return
    # The lord is free (the queue held the seeker): the page approaches and the
    # parley the entry event opens IS the ask - his first word his own turn
    # (PLAN_opener N3), told who waits at the door and what they said there.
    _said = (rec.get("seeker_line") or "").strip()
    res = ie._stage_arrival(
        conn, {"cid": rec["page"], "name": rec["page_name"],
               "fort_id": rec["fort"]},
        {"why": RELAY_ENTRY_WHY.format(
            seeker=rec.get("seeker_shown") or "someone",
            said=(RELAY_ENTRY_SAID.format(line=_said) if _said else "")),
         "urgent": True,
         "flags": {"door_relay": rec["id"]}},
        locations, player_id, events, lord_at, cordial=True,
        now_min=now_min, ttl_s=RELAY_TTL_REAL_S)
    if res in ("seek_player", "seek:knock"):
        rec["await_deadline_real"] = time.monotonic() + AWAIT_TTL_REAL_S
        rec.pop("walk_dest", None)
        rec.pop("walk_failed", None)
        rec["stage"] = "await"
        _log(conn, rec["page"], rec["page_name"],
             f"carries word of {rec['seeker_shown']} to the lord", now_min,
             target=rec["seeker_shown"], applied="door:relay")
    # any other outcome (a barred door, a race): retry next pump


def _step_await(conn, rec, locations, player_id, events, now_min):
    """The lord's silence is an answer. A directed line that expired
    unconsumed falls back to a plain feed line first (still awaiting)."""
    from db import location_chain as _lc_aw
    lord_at = locations.get(player_id) or rec["lord_room"]
    same_place = (lord_at == rec["lord_room"]
                  or _lc_aw.with_each_other(conn, lord_at, rec["lord_room"]))
    drec = next((d for d in _directed if d.get("play_id") == rec["id"]), None)
    if rec["directed_queued"] and drec \
            and time.monotonic() >= drec["deadline"]:
        try:
            _directed.remove(drec)
        except ValueError:
            pass
        rec["directed_queued"] = False
        _speak(events, locations, player_id,
               (lord_at,) if same_place else (rec["lord_room"],),
               rec["page_name"], drec.get("line") or "", cid=rec["page"])
    if time.monotonic() < (rec["await_deadline_real"] or 0):
        return
    if rec.get("verdict") in _DOOR_CHIP_LINES:
        rec.pop("walk_dest", None)
        rec.pop("walk_failed", None)
        _release_page_from_parley(rec["page"])
        rec["stage"] = "return"
        return
    # Withdraw: the lord could not be drawn away.
    m, members = _in_players_parley(player_id)
    if m is not None and rec["page"] in members:
        try:
            m.active_parley_members.discard(rec["page"])
            m._drop_seek_state(rec["page"])  # out of the circle: his seek state goes (review C5)
            m.turns_since_last_speech.pop(rec["page"], None)
        except Exception:
            pass
    _narrate(events, locations, player_id,
             ((lord_at, rec["lord_room"], rec["threshold_room"])
              if same_place else (rec["lord_room"], rec["threshold_room"])),
             f"{_cap(rec['page_name'])} withdraws unanswered from your side.")
    rec["unanswered"] = True
    rec["verdict"] = "wait"
    rec["message"] = None
    rec["stage"] = "return"
    _log(conn, rec["page"], rec["page_name"],
         "withdraws unanswered from the lord's side", now_min,
         target=rec["seeker_shown"], applied="door:unanswered")


def _close_door_behind(conn, rec, locations, player_id, events, now_min):
    """When a turned-away (or withdrawing) caller leaves the threshold, the
    page/handmaid shuts the open door behind them so the chamber does not
    stand wide open."""
    if rec.get("open_room") or not rec.get("page"):
        return False
    lord_room = rec.get("lord_room")
    threshold_room = rec.get("threshold_room")
    if not lord_room or not threshold_room or lord_room == threshold_room:
        return False
    try:
        from db import door_locks as _dl_cl
        from db import door_state as _ds_cl
        st = _dl_cl.door_status(conn, lord_room, threshold_room, now_min,
                                locations=locations)
        if st != "open":
            return False
        _ds_cl.set_state(conn, lord_room, threshold_room, "shut",
                         rec["page"], lord_room, now_min,
                         until=_ds_cl.next_dawn(now_min))
        try:
            from db import idle_engine as _ie_cl
            _ie_cl.mark_moved()
        except Exception:
            pass
        _narrate(events, locations, player_id, (lord_room, threshold_room),
                 f"{_cap(rec['page_name'])} shuts the door behind them.")
        print(f"[door] {rec['page_name']} shuts the door behind "
              f"{rec['seeker_name']}")
        return True
    except Exception as exc:
        print(f"[door] close-behind skipped: {exc}")
        return False


def _step_return(conn, rec, locations, roster, player_id, events, now_min):
    """The page carries the answer back to the threshold."""
    from db import idle_engine as ie
    from db import location_chain as _lc_ret
    lord_at = locations.get(player_id) or rec["lord_room"]
    same_place = (lord_at == rec["lord_room"]
                  or _lc_ret.with_each_other(conn, lord_at, rec["lord_room"]))
    if not same_place:
        # The lord left this place before the page could return: lapse cleanly
        # ("he has gone") — never stage into a room he left.
        _log(conn, rec["seeker"], rec["seeker_name"],
             "is told the lord has gone", now_min,
             target=rec["page_name"], applied="door:gone")
        _lapse(conn, rec, locations, player_id, events, now_min)
        return
    # bf1107b P4: the page leaves the lord's talk and goes BACK to the door
    # (only if he is not already at either side of it) before he answers.
    if locations.get(rec["page"]) not in (rec["lord_room"], rec["threshold_room"]) \
            and _page_walk(conn, rec, rec["lord_room"], locations, now_min):
        return
    line = _relay_line(conn, rec, "unanswered" if rec.get("unanswered") else "return")
    rooms = (lord_at, rec["lord_room"], rec["threshold_room"])
    verdict = rec["verdict"] or "wait"
    if verdict == "admit":
        _speak(events, locations, player_id, rooms, rec["page_name"],
               line, cid=rec["page"])
        try:
            ie._write_event_memory(
                conn, rec["seeker"],
                f"{rec['seeker_name']} was held at the lord's door and then "
                f"admitted.", now_min)
        except Exception:
            pass
        _release(conn, rec["seeker"], now_min)
        rec["outcome"] = "admitted"
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]
        _log(conn, rec["seeker"], rec["seeker_name"], "is admitted", now_min,
             target=rec["page_name"], applied="door:admitted")
        # bf1107 D-DOOR-1 (user 11-07): she waited at the threshold with NO
        # room grant (answer_knock's page branch returns before its grant), so
        # _stage_arrival's _door_allows bounced an ADMITTED caller off the
        # lord's barred/private door ("seek:knocked_bar"). Admit = a grant.
        from db import door_locks as _dl_ad
        seeker_loc = locations.get(rec["seeker"])
        _at_orig_door = (lord_at == rec["lord_room"]
                         and seeker_loc == rec["threshold_room"])
        _at_lord_door = (
            not seeker_loc
            or seeker_loc == lord_at
            or _at_orig_door
            or ie._first_step(conn, seeker_loc, lord_at) == lord_at
            or ie.threshold_step(conn, rec["seeker"], seeker_loc, lord_at,
                                 locations, now_min) == lord_at
        )
        _locked_out = (
            not _at_orig_door
            and bool(seeker_loc)
            and seeker_loc != lord_at
            and _dl_ad._lock_refuses(conn, rec["seeker"], seeker_loc,
                                     lord_at, now_min, locations)
        )
        _admit_flags = {
            "door_admitted": True,
            **({"word": rec["word_ids"]} if rec.get("word_ids") else {}),
        }
        _admit_reason = (rec.get("reasoning")
                         or (rec.get("decision") or {}).get("reasoning"))
        if not _at_lord_door or _locked_out:
            # If the caller wandered away or the lord moved behind another
            # door / across the castle, walk her to him via _begin_search so
            # doors/locks hold and her errand still delivers on arrival.
            try:
                _sv = ie._begin_search(
                    conn, rec["fort"], rec["seeker"], rec["seeker_name"],
                    {"cid": player_id, "name": "the lord", "is_player": True},
                    {"why": rec.get("why"), "reasoning": _admit_reason,
                     "flags": _admit_flags, "direct_room": lord_at},
                    locations, roster or [], player_id, events, now_min)
                if _sv == "seek:begin":
                    _n_ad = ie._note(rec["seeker"])
                    _n_ad["urge"] = max(_n_ad.get("urge", 0), 4)
                    _n_ad["next_after"] = now_min
            except Exception as exc:
                print(f"[door] admit walk-back skipped: {exc}")
            return
        _dl_ad._grant(rec["seeker"], lord_at, now_min)
        # The lord asked for them: urgent skips the queue; a still-busy lord
        # gets the polite join-knock inside _stage_arrival (with door_admitted
        # protected against seek:knocked_busy thwarting).
        ie._stage_arrival(
            conn, {"cid": rec["seeker"], "name": rec["seeker_name"],
                   "fort_id": rec["fort"]},
            {"why": rec.get("why"),
             "reasoning": _admit_reason,
             "urgent": True,
             "flags": _admit_flags},
            locations, player_id, events, lord_at, cordial=True,
            now_min=now_min)
        return
    # refuse / wait: the page speaks the lord's own words, then the seeker
    # decides what to do about it (the door lane again).
    rec["message"] = line or None
    _speak(events, locations, player_id, rooms, rec["page_name"],
           line, cid=rec["page"])
    n = ie._note(rec["seeker"])
    rec["asked_min"] = now_min
    rec["asked_tick"] = ie._pulse_tick["n"]
    n["door_ask"] = {"play_id": rec["id"], "stage": "react",
                     "page_name": rec["page_name"],
                     "message": rec.get("message"),
                     **_ask_facts(rec),
                     "verdict": verdict, "asked_min": now_min,
                     "asked_tick": ie._pulse_tick["n"]}
    rec["stage"] = "reacting"


def _step_reacting(conn, rec, locations, player_id, events, now_min):
    from db import idle_engine as ie
    n = ie._note(rec["seeker"])
    if "door_ask" not in n:
        return  # claimed by the lane; in flight
    if ie._elapsed(rec, now_min, "asked_min", "asked_tick") > DOOR_ASK_TIMEOUT_MIN:
        n.pop("door_ask", None)
        on_door_decided(conn, rec["fort"],
                        _understudy_decision(conn, rec, "react"),
                        rec["seeker"], locations, player_id, events, now_min)


def _lapse(conn, rec, locations, player_id, events, now_min):
    from db import idle_engine as ie
    if rec.get("scene") is not None:
        try:
            from db import npc_scene
            if npc_scene.live() is rec["scene"]:
                npc_scene.close("the hour grew late")
        except Exception as exc:
            print(f"[door] door talk not closed at lapse: {exc}")
        rec["scene"] = None
    if rec.get("open_room"):
        # No door, no page: nobody stood at a threshold to be unanswered.
        # She simply tries again at a better hour.
        _release(conn, rec["seeker"], now_min, next_after=now_min + 30, urge=3)
        rec["outcome"] = rec["outcome"] or "lapsed"
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]
        return
    _release(conn, rec["seeker"], now_min)
    if rec["directed_queued"]:
        for _d in [d for d in _directed if d.get("play_id") == rec["id"]]:
            try:
                _directed.remove(_d)
            except ValueError:
                pass
    rec["outcome"] = rec["outcome"] or "lapsed"
    rec["stage"] = "done"
    rec["done_min"] = now_min
    rec["done_tick"] = ie._pulse_tick["n"]
    # The backstop must not be memoryless: the seeker was held at a
    # door with real business — being turned away by silence is a thing
    # a soul remembers (the leave/wait/storm resolutions all do).
    try:
        from db import idle_engine as _ie_lp
        _ie_lp._write_event_memory(
            conn, rec["seeker"],
            f"{rec['seeker_name']} stood at the lord's door with business "
            f"and no answer ever came.", now_min)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The seeker's decisions (door lane: snapshot -> LLM/understudy -> execute)
# ---------------------------------------------------------------------------

def _snapshot_door(conn, fort_id, member, dnote, player_id, now_min):
    """Main-thread gather (has conn); the decision runs conn-free on the
    background slot. Shaped like the summons lane's snapshot."""
    from db import idle_engine as ie
    cid = member["cid"]
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN c.name, c.personality_description", {"id": cid})
    rel = {"opinion": ie._rel_score(conn, cid, player_id, "OPINION_OF"),
           "trust": ie._rel_score(conn, cid, player_id, "TRUST_OF"),
           "fear": ie._rel_score(conn, cid, player_id, "FEAR_OF")}
    return {"cid": cid,
            "name": (row[0] if row else member.get("name")) or "someone",
            "personality": ((row[1] if row else "") or "")[:300],
            "traits": sorted(member.get("traits") or []),
            "fort_id": fort_id, "door": {**_lord_facts(conn), **dict(dnote)},
            "relations": rel,
            "now_min": now_min, "intent": "door_react", "doing": ""}


def _understudy_decision(conn, rec, stage, held=False):
    """Deterministic parity: the world still answers its doors under
    NO_LLM (and when the lane never gets a slot).
    `held` (seekers-loading B2, bug 20261202-215456): the ask timed out
    because the lane was held behind the lord's talk of several (_mp_hold).
    She was never refused - she could not get a word in - so she presses only
    on a real urge or a past thwart, never on the die: the die broke two
    seekers into a talk of three about the same mill."""
    from db import drama_engine as de
    from db import idle_engine as ie
    cid = rec["seeker"]
    if stage == "urgency":
        n = ie._notes.get(cid) or {}
        press = (n.get("urge", 0) >= 4 or int(n.get("thwarts", 0)) > 0
                 or (not held
                     and de.h01(f"{cid}|{rec['id']}|press") < 0.35))
        # No canned voice text (user rule; bug inbox 10-21 eve): the model
        # failed, so she says nothing of her own - a press is relayed as
        # urgent without words, a wait is silent and narrated.
        line = ""
        return {"intent": "door_react", "stage": "urgency",
                "play_id": rec["id"], "press": press, "line": line,
                "doing": "", "again_min": 5}
    # react
    traits = set()
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.visible_traits, [])", {"id": cid})
        traits = set(row[0] or []) if row else set()
    except Exception:
        pass
    dark = bool({"Wrathful", "Vengeful", "Proud", "Sadistic"} & traits)
    meek = bool({"Patient", "Humble", "Content", "Craven"} & traits)
    if dark and de.h01(f"{cid}|{rec['id']}|storm") < 0.5:
        react, line = "storm", "I will NOT be turned away like a beggar!"
    elif rec.get("verdict") == "wait" or meek \
            or de.h01(f"{cid}|{rec['id']}|wait") < 0.4:
        react, line = "wait", "Then I shall wait. My business keeps."
    else:
        react, line = "leave", "So be it. The lord will hear of my going."
    return {"intent": "door_react", "stage": "react", "play_id": rec["id"],
            "react": react, "line": line, "doing": "", "again_min": 5}


def _decide_door_llm(client, dctx):
    """In character, on the background slot (no conn) — the summons lane's
    request shape. A fallback-line drought or any ruin falls to the
    understudy at execute time (press/react key absent)."""
    import json
    d = dctx["door"]
    stage = d.get("stage") or "urgency"
    if client is None:
        return {"intent": "door_react", "stage": stage,
                "play_id": d.get("play_id"), "doing": "", "again_min": 5}
    rel = dctx["relations"]
    ruler = "the lady" if d.get("lord_sex") == "female" else "the lord"
    errand = d.get("opening") or f"a word with {ruler}"
    if stage == "urgency" and d.get("open_room"):
        system = DOOR_ROOM_STATIC
        ask = (f"{ruler[:1].upper()}{ruler[1:]} is in talk with someone else "
               f"here. Your errand, as you meant to open it: \"{errand}\"")
    elif stage == "urgency":
        system = DOOR_URGENCY_STATIC
        ask = (f"{d.get('page_name') or 'The keeper of the door'} bars the "
               f"door: {ruler} already has an audience. Your errand, as you "
               f"meant to open it: \"{errand}\"")
    else:
        system = DOOR_REACT_STATIC
        carried = d.get("message") or f"{ruler[:1].upper()}{ruler[1:]} is indisposed - come back later."
        ask = (f"{d.get('page_name') or 'The keeper of the door'} returns "
               f"from {ruler} and tells you: \"{carried}\"")
    user = json.dumps({
        "you": dctx["name"],
        "your_nature": dctx["personality"],
        "traits": dctx["traits"] or None,
        "the_moment": ask,
        "your_opinion_of_the_lord": rel["opinion"],
        "your_trust_of_the_lord": rel["trust"],
        "your_fear_of_the_lord": rel["fear"],
        # DATA fields (bug inbox 10-21 eve; the static text is the
        # orchestrator's): who the lord is, what the door-keeper is called
        # (handmaid / page), and whether this is an open room (no door).
        "lord_sex": d.get("lord_sex"),
        "lord_honorific": d.get("lord_honorific"),
        "door_keeper_word": d.get("door_keeper_word"),
        "open_room_no_door": bool(d.get("open_room")),
        "times_already_waited": int(d.get("asked_count") or 0),
    })
    try:
        response = client.chat.completions.create(
            model="default",
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            response_format={"type": "json_object"},
            temperature=0.8, max_tokens=400, timeout=40.0,
            extra_body={"thinking_budget_tokens": 120})
        data = json.loads(response.choices[0].message.content or "{}")
        out = {"intent": "door_react", "stage": stage,
               "play_id": d.get("play_id"),
               "line": _seam(data.get("line"), 400) or None,
               "reasoning": _seam(data.get("reasoning"), 400),
               "doing": "", "again_min": 5}
        if stage == "urgency":
            out["press"] = bool(data.get("press"))
        else:
            r = str(data.get("react") or "").strip().lower()
            out["react"] = r if r in ("leave", "wait", "storm") else None
        return out
    except Exception as exc:
        print(f"[door] {stage} decision fell to the understudy: {exc}")
        return {"intent": "door_react", "stage": stage,
                "play_id": d.get("play_id"), "doing": "", "again_min": 5}


def on_door_decided(conn, fort_id, decision, cid, locations, player_id,
                    events, now_min):
    """The seeker has spoken (idle's door lane executes here — or the pump's
    timeout, with the understudy's words)."""
    from db import idle_engine as ie
    rec = _plays.get(decision.get("play_id") or "")
    if not rec or rec["seeker"] != cid or rec["stage"] == "done":
        return
    stage = decision.get("stage")
    rooms = (rec["lord_room"], rec["threshold_room"])

    if stage == "urgency" and rec["stage"] == "ask" and rec.get("open_room"):
        _open_room_decided(conn, rec, decision, locations, player_id, events,
                           now_min)
        return

    if stage == "urgency" and rec["stage"] == "ask":
        if "press" not in decision:
            decision = _understudy_decision(conn, rec, "urgency")
        line = decision.get("line")
        if line:
            _speak(events, locations, player_id, rooms, rec["seeker_shown"],
                   line, cid=cid)
            _log(conn, cid, rec["seeker_name"], f"“{line}”",
                 now_min, target=rec["page_name"], applied="door:line")
        if decision.get("press"):
            rec["seeker_line"] = _seam(line, 400) or None
            rec["urgent"] = True
            rec["stage"] = "relay"
        else:
            try:
                ie._write_plan_note(conn, cid,
                                    "The lord was engaged; I shall return "
                                    "for my word another hour.", now_min)
            except Exception:
                pass
            _narrate(events, locations, player_id, rooms,
                     f"{rec['seeker_shown']} withdraws from the door.")
            _release(conn, cid, now_min,
                     next_after=now_min + 90
                     + zlib.crc32(f"{cid}|door".encode()) % 7, urge=3)
            rec["outcome"] = "deferred"
            rec["stage"] = "done"
            rec["done_min"] = now_min
            rec["done_tick"] = ie._pulse_tick["n"]
            _log(conn, cid, rec["seeker_name"], "will come back later",
                 now_min, target=rec["page_name"], applied="door:deferred")
            if not rec.get("open_room"):
                # Shut the door FIRST so the departing caller's instant first
                # step cannot route through (or into) the lord's open chamber.
                _close_door_behind(conn, rec, locations, player_id, events,
                                   now_min)
                if locations.get(cid) == rec.get("threshold_room"):
                    try:
                        ie.depart_after_parley(conn, cid, now_min,
                                               locations=locations,
                                               via_send_to=True,
                                               avoid_room=rec.get("lord_room"))
                    except Exception:
                        pass
        return

    if stage == "react" and rec["stage"] == "reacting":
        if not decision.get("react"):
            decision = _understudy_decision(conn, rec, "react")
        line = decision.get("line")
        if line:
            _speak(events, locations, player_id, rooms, rec["seeker_shown"],
                   line, cid=cid)
            _log(conn, cid, rec["seeker_name"], f"“{line}”",
                 now_min, target=rec["page_name"], applied="door:line")
        _resolve_react(conn, rec, decision.get("react"), line, locations,
                       player_id, events, now_min)


def _resolve_react(conn, rec, react, line, locations, player_id, events,
                   now_min):
    from db import idle_engine as ie
    from db import drama_engine as de
    from db import location_chain as _lc_rr
    cid = rec["seeker"]
    lord_at = locations.get(player_id) or rec["lord_room"]
    same_place = (lord_at == rec["lord_room"]
                  or _lc_rr.with_each_other(conn, lord_at, rec["lord_room"]))
    rooms = ((lord_at, rec["lord_room"], rec["threshold_room"])
             if same_place else (rec["lord_room"], rec["threshold_room"]))
    if react == "storm":
        if not same_place:
            _log(conn, cid, rec["seeker_name"], "is told the lord has gone",
                 now_min, target=rec["page_name"], applied="door:gone")
            _lapse(conn, rec, locations, player_id, events, now_min)
            return
        try:
            de._bump_edge(conn, cid, player_id, "OPINION_OF", -8)
        except Exception:
            pass
        try:
            # the seeker's own DECISION: kept as data (user 11-05)
            ie._ledger(conn, cid, "stormed_the_door",
                       {"at": "the lord's door", "after": "being turned away",
                        "outcome": "forced his way in"}, now_min=now_min)
        except Exception:
            pass
        _release(conn, cid, now_min)
        rec["outcome"] = "stormed"
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]
        _log(conn, cid, rec["seeker_name"], "storms past the page", now_min,
             target=rec["page_name"], applied="door:storm")
        m, members = _in_players_parley(player_id)
        # her reckoning rides the storm too (review C8/N7)
        _rs_st = (rec.get("reasoning")
                  or (rec.get("decision") or {}).get("reasoning"))
        # HOW SHE CAME IN (review N10/C10): turned away, and through anyway -
        # with whatever brought her to the door in the first place.
        _why_st = ("you were turned away at the lord's door and pushed past "
                   "the page into the lord's presence"
                   + (f"; {rec['why']}" if rec.get("why") else ""))
        # NO CANNED SHOUT (PLAN_opener N3: "I WILL be heard!" went): she bursts
        # in and her first word is her own turn of the talk.
        if members:
            # Burst into the open audience as a joined speaker — the honest
            # barge-in, by the same directed-line door the relay used.
            queue_directed_line(rec["page"], rec["seeker_shown"], None,
                                rec["id"], join_cid=cid, hostile=True,
                                room=lord_at, generate=True,
                                why=_why_st, reasoning=_rs_st,
                                word_ids=rec.get("word_ids"))
        else:
            # bf1107 D-DOOR-1: a storm is a forced entry; give the room so
            # _stage_arrival's _door_allows does not bounce her at the bar.
            from db import door_locks as _dl_st
            _dl_st._grant(cid, lord_at, now_min)
            ie._stage_arrival(
                conn, {"cid": cid, "name": rec["seeker_name"],
                       "fort_id": rec["fort"]},
                {"why": _why_st, "reasoning": _rs_st,
                 "flags": {"storm": True,
                           **({"word": rec["word_ids"]} if rec.get("word_ids") else {})}},
                locations, player_id, events, lord_at,
                cordial=False, now_min=now_min)
        return
    if react == "wait":
        _narrate(events, locations, player_id, rooms,
             f"{rec['seeker_shown']} settles in to wait by the door.")
        try:
            ie._write_plan_note(conn, cid,
                                "I wait at the lord's door for the moment "
                                "he is free.", now_min)
        except Exception:
            pass
        retry = max(15, min(int(rec.get("retry_min") or 30), 60)) \
            if rec.get("verdict") != "wait" \
            else max(15, int(rec.get("retry_min") or DEFAULT_RETRY_MIN))
        _release(conn, cid, now_min, next_after=now_min + retry, urge=3)
        rec["outcome"] = "waits"
        rec["stage"] = "done"
        rec["done_min"] = now_min
        rec["done_tick"] = ie._pulse_tick["n"]
        _log(conn, cid, rec["seeker_name"], "waits by the door", now_min,
             target=rec["page_name"], applied="door:waits")
        return
    # leave
    try:
        de._bump_edge(conn, cid, player_id, "OPINION_OF", -6)
    except Exception:
        pass
    try:
        ie._ledger(conn, cid, "left_the_door",
                   {"at": "the lord's door",
                    "turned_away_by": f"a {rec['page_word']}",
                    "outcome": "went away unheard"}, now_min=now_min)
    except Exception:
        pass
    _narrate(events, locations, player_id, rooms,
             f"{rec['seeker_shown']} turns and goes, unheard.")
    _release(conn, cid, now_min,
             next_after=now_min + max(30, int(rec.get("retry_min")
                                              or DEFAULT_RETRY_MIN)))
    rec["outcome"] = "left"
    rec["stage"] = "done"
    rec["done_min"] = now_min
    rec["done_tick"] = ie._pulse_tick["n"]
    _log(conn, cid, rec["seeker_name"], "leaves, turned away", now_min,
         target=rec["page_name"], applied="door:left")
    if not rec.get("open_room"):
        # Shut the door FIRST so the turned-away caller's instant first step
        # cannot step into or route through the lord's chamber.
        _close_door_behind(conn, rec, locations, player_id, events, now_min)
        if locations.get(cid) == rec.get("threshold_room"):
            try:
                ie.depart_after_parley(conn, cid, now_min, locations=locations,
                                       via_send_to=True,
                                       avoid_room=rec.get("lord_room"))
            except Exception as exc:
                print(f"[door] turned-away departure skipped: {exc}")
    # The slight can fester: a soul already soured may will a grudge.
    # TODO(door-npc-lords): the same seam serves NPC lords' doors.
    try:
        if ie._rel_score(conn, cid, player_id, "OPINION_OF") <= -40:
            day = de.date_of_abs(now_min)
            de.create_willed_thread(conn, rec["fort"], "feud",
                                    {"cid": cid, "name": rec["seeker_name"]},
                                    {"cid": player_id, "name": "the lord"},
                                    day)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The lord's spoken answer (called from /api/chat, request thread)
# ---------------------------------------------------------------------------

_DOOR_CHIP_LINES = {"admit": "You admit them.", "wait": "You bid them wait.",
                    "refuse": "You send them away."}


def door_matters(conn, player_id, member_ids):
    members, m, out = set(member_ids or ()), _main_live(), []
    for rec in list(_plays.values()):
        if (rec.get("stage") != "await" or rec.get("verdict") in _DOOR_CHIP_LINES
                or rec.get("page") not in members):
            continue
        shown = rec["page_name"]
        try:
            shown = m.masked_turn_name(player_id, rec["page"], shown)
        except Exception:
            pass
        want = _quoted(rec.get("seeker_line"))
        out.append({"id": f"door:{rec['id']}", "source": "At the door",
                    "line": f"{_cap(rec['seeker_shown'])} waits at the door",
                    "full": f"{_cap(rec['seeker_shown'])} presses to be heard"
                    + (f': "{want}".' if want else "."),
                    "cid": rec["page"], "name": shown, "verbs": [
                        {"id": "admit", "label": "Admit them", "enabled": True},
                        {"id": "wait", "label": "Have them wait", "enabled": True},
                        {"id": "refuse", "label": "Send them away", "enabled": True}]})
    return out


def maybe_catch_answer(conn, player, player_msg, active_parley_members,
                       session_history, witnessed_history, locations,
                       ai_client, advance_time, is_whispering=False,
                       verdict=None):
    """Settle an awaiting door relay from a chosen door chip ('admit', 'wait',
    'refuse') — never from typed prose. None = not our moment.

    TODO(door-npc-lords): an NPC lord's answer would ride the summons-style
    lane instead of being parsed from typed words."""
    try:
        player_id = player["id"]
        members = active_parley_members or ()
        rec = next((r for r in _plays.values()
                    if r["stage"] == "await"
                    and (r["page"] in members
                         or (verdict is None and r.get("verdict") in _DOOR_CHIP_LINES))),
                   None)
        if verdict is not None:
            v = str(verdict).strip().lower()
            if (not rec or v not in _DOOR_CHIP_LINES
                    or (isinstance(player_msg, str)
                        and player_msg.startswith("door:")
                        and player_msg != f"door:{rec['id']}")):
                return ({"ok": False, "reason": "No one waits at the door for that word."}
                        if advance_time is None else None)
            rec["verdict"] = v
            # bf1107b r2: the lord has chosen - the page leaves his roster NOW (the
            # chip call hands a throwaway member set, so the live roster is cleared).
            _release_page_from_parley(rec["page"])
            if advance_time is None:
                return {"ok": True, "line": _DOOR_CHIP_LINES[v]}
        if not rec or rec.get("verdict") not in _DOOR_CHIP_LINES or advance_time is None:
            return None

        from db import drama_engine as de
        now_min = de.now_abs(conn)
        rec["message"] = None
        rec["retry_min"] = DEFAULT_RETRY_MIN
        rec.pop("walk_dest", None)
        rec.pop("walk_failed", None)
        rec["stage"] = "return"
        _log(conn, rec["page"], rec["page_name"],
             f"has the lord's answer: {rec['verdict']}", now_min,
             target=rec["seeker_shown"], applied="door:answered")

        active_parley_members.discard(rec["page"])

        m = _main_live()
        try:
            m._drop_seek_state(rec["page"])  # out of the circle: his seek state goes (review C5)
            m.turns_since_last_speech.pop(rec["page"], None)
        except Exception:
            pass
        remaining_npcs = [c for c in active_parley_members if c != player_id]
        closed_parley = not remaining_npcs
        if closed_parley:
            active_parley_members.discard(player_id)
            try:
                live_members = getattr(m, "active_parley_members", None)
                if live_members is not None:
                    live_members.discard(rec["page"])
                    live_rem = [c for c in live_members if c != player_id]
                    if not live_rem:
                        _clr = getattr(m, "_clear_parley_state", None)
                        if callable(_clr):
                            _clr()
                        else:
                            live_members.discard(player_id)
            except Exception:
                pass
            try:
                conn.execute("MATCH (g:GameState) SET g.current_mode = 'solo'")
            except Exception:
                pass
        new_date, new_time = advance_time(conn, 1)
        shown_page = rec["page_name"]
        roster = []
        try:
            shown_page = m.masked_turn_name(player_id, rec["page"],
                                            rec["page_name"])
            if not closed_parley:
                roster = m.parley_roster_payload(player_id)
        except Exception:
            pass
        return {
            "player_message": player_msg,
            "settled": False,
            "ended": closed_parley,
            "is_whispering": bool(is_whispering),
            "current_date": str(new_date),
            "current_time": f"{new_time // 60:02d}:{new_time % 60:02d}",
            "journey_ride": None,
            "roster": roster,
            "roster_events": [{"kind": "left", "how": "walked_out",
                               "name": shown_page}],
            "lead_request": None,
            "goto": None,
            "turn": {
                "winner_name": shown_page,
                "winner_id": rec["page"],
                "winner_role": rec["page_word"],
                "motive": "sent with word",
                "bid_score": 10,
                "action": f"*bows, and slips out to carry your word to "
                          f"{rec['seeker_shown']}.*",
                "speech": "",
                "move_to": "none",
                "leave_room": False,
                "whisper": False,
                "emote": "",
                "roll": None,
                "actions": [],
                "bids": {},
            },
        }
    except Exception as exc:
        print(f"[door] answer catch skipped: {exc}")
        return None
