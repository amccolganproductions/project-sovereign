"""
The valet (page/valet epic) — the bound page as BODY SERVANT.

errand_engine gave every noble's page work to run; this module gives them
a post: at their lord's side. Four duties, one home:

  SHADOW    — every attendant in the castle bubble stands where their lord
              stands (a room behind, never underfoot). Computed as schedule
              overrides injected into tick_engine._castle_pass, so the pass
              that moves the whole household moves the pages too. Unlike
              drama staging, a shadow is CAP-GOVERNED — the room law holds.
  REMINDERS — the page bids the lord to table (dinner and supper), by
              mouth, through errand_engine.page_reminder's seek-and-speak.
  MORNING   — when a night's sleep ends, the page comes in with washing
              water and the lord's clothes: a staged approach beat the
              /api/room walk-in block opens as a parley (kind "valet").
  COMMANDS  — dismiss (leave till the morrow), wait (a fixed post, here or
              without the door), attend (back to heel). Day-scoped state
              lives in GameState.valet_state (the pastime_state pattern)
              so a restart cannot march a dismissed page back to your elbow.

The shadow itself is stateless and self-heals; only the player-scoped
day states persist. The page is a LISTENER, never a participant: nothing
here touches active_parley_members or arms follow lanes — no chips, no
rail cards, no bids. He stands in the corner; that is the whole point.
"""
import json
import math
import os
import time
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import world_clock

# The page's day is the HOUSEHOLD's day for the date (room lighting epic):
# rising to bedtime, at the hour granularity the castle day keeps — see
# `duty_hour`. These two are now only the dateless fallback (a bare
# minute-of-day), the old fixed 06-21.
DUTY_START_H = 6            # the page's day (schedule_model CASTLE_DAY)
DUTY_END_H = 21
DINNER_H = 10               # CASTLE_MEAL_HOURS: the two hall sittings
SUPPER_H = 17
MORNING_LO_H = 6            # the valet greeting: from the date's rising
MORNING_HI_H = 11           # ...until 11:00 (LO_H is the dateless fallback)
VALET_TTL_REAL_S = 900.0    # a staged morning greet outlives a lingered vignette

# The FACT of the call, never words for the page's mouth (2026-09-23): the
# opening writer voices it through `why`, in his own manner.
MEAL_FACTS = {
    "dinner": "The hall is laid for dinner and the household gathers.",
    "supper": "Supper is served, and the hall waits on the lord.",
}
_MEAL_STATE_FACTS = {
    "feast": {
        "dinner": "The hall is dressed for a feast at dinner and the household gathers.",
        "supper": "The hall is dressed for a feast at supper and awaits the lord.",
    },
    "rations": {
        "dinner": "The hall is laid with lean rations for dinner; the larder runs short.",
        "supper": "Lean rations are set out for supper; the larder runs short.",
    },
    "empty": {
        "dinner": "The dinner hour has come, but the hall board stands bare and the larder is empty.",
        "supper": "The supper hour has come, but the hall board stands bare and the larder is empty.",
    },
}

# Said once ever, the first daylight hour the player and their attendant
# share the keep: who this soul is and what the post is FOR — the epic's
# mechanics said in-world, instead of a tooltip. These are the REASON the
# attendant comes (the opening writer's why_you_have_come), not the words:
# a soul's spoken line is always the model's (bf1104c, report 165545 - the
# fixed "God save you, my lady" broke a Sisters-of-the-Moon house at once).
INTRO_LINE = (
    "You are {name}, newly the {kind} who serves {sir} in body, and you present "
    "yourself for the first time: who you are and what your post is for. You "
    "wake {sir} of a morning, see {sir} dressed, run errands and carry words "
    "about the castle, and call {sir} when the hall is laid; at a word you will "
    "wait without the door, or take your leave till the morrow.")

# ...and if the council gathers this same morning, the post's FIRST errand is
# to say so. The whole opening turns on this sentence: a lord who is never told
# his council is sitting stands in his solar while ten men wait round a board he
# does not know exists. (The lead_offer chip carries the way there whatever
# the model's words.)
INTRO_COUNCIL_LINE = (
    " Above all, {sir}'s council gathers in the {room} this hour"
    "{matter}: say so, and offer to show the way.")
# ...and the same word for a council that has not been summoned YET. A world
# opens at 14:00 and the page says his piece in that very minute, so on a
# fresh world the sitting was always still ahead of the summons and this
# sentence was the one the lord actually needed. Without it he was told
# nothing at all, and asking the page got nothing either — there was no
# council in his mouth to know about.
INTRO_COUNCIL_SOON_LINE = (
    " Above all, {sir}'s council sits in the {room} {when}{matter}: say so, "
    "and offer to show the way - you may go early and wait on them.")

_conn = None
router = APIRouter()

_PID = {"cid": None}
_SERVES_CACHE = {"t": 0.0, "map": {}}


def configure(conn):
    global _conn
    _conn = conn
    try:
        conn.execute("ALTER TABLE GameState ADD valet_state STRING DEFAULT ''")
        print("Added GameState.valet_state column.")
    except Exception:
        pass  # already present
    # Suite plumbing: a deterministic spec run pre-marks the once-ever
    # introduction (SOVEREIGN_INTRO_DONE=1 in start-backend.ps1) so an
    # unrelated scenario is never interrupted by the page's hello — the
    # intro's own spec re-arms it through /api/dev/valet/intro.
    if os.environ.get("SOVEREIGN_INTRO_DONE") == "1":
        try:
            mark_intro_done(conn)
        except Exception:
            pass


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _player_cid(conn):
    if _PID["cid"] is None:
        row = _one(conn,
                   "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")
        _PID["cid"] = row[0] if row else ""
    return _PID["cid"] or None


_HON = {"word": None}


def _honorific(conn):
    """'my lord' / 'my lady' by the PLAYER's own gender — every canned valet
    line passes through here (a duchess is nobody's 'my lord')."""
    if _HON["word"] is None:
        row = _one(conn,
                   "MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "RETURN c.gender")
        _HON["word"] = ("my lady" if row and str(row[0] or "")
                        .lower().startswith("f") else "my lord")
    return _HON["word"]


def forget_player(conn=None):
    """Clear the dead lord's cached player id, honorific, servant map, and
    GameState.valet_state (dismissed_until, wait, respite, intro_done)."""
    _PID["cid"] = None
    _HON["word"] = None
    _SERVES_CACHE.update(t=0.0, map={})
    c = conn if conn is not None else _conn
    if c is not None:
        try:
            _save(c, {})
        except Exception:
            pass


def _now_abs(conn):
    from db import drama_engine as de
    return de.now_abs(conn)


def serves_pairs(conn):
    """{page_cid: lord_cid} for every living bound servant — 5s cache (the
    roster stamp and shadow both read it every refresh/tick)."""
    if time.monotonic() - _SERVES_CACHE["t"] > 5.0:
        m = {}
        try:
            # (bug inbox 10-21: "two servants following me around".) ONE
            # personal attendant per lord - the bonded Page / Handmaid, the
            # same pick household_generator.page_of makes (lowest id). A
            # roleless child whose serves_cid pointed at the lord (Mildred
            # Forester, 9) was shadowed into every room beside the page; every
            # other servant keeps her own post and schedule.
            res = conn.execute(
                "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') <> '' "
                "AND coalesce(p.is_dead, false) = false "
                "AND ('Page' IN p.roles OR 'Handmaid' IN p.roles) "
                "AND NOT ('Lady-in-waiting' IN p.roles OR 'Companion' IN p.roles OR 'Squire' IN p.roles) "
                "RETURN p.id, p.serves_cid ORDER BY p.id")
            seen = set()
            while res.has_next():
                a, b = res.get_next()
                if b in seen:
                    continue
                seen.add(b)
                m[a] = b
        except Exception:
            m = dict(_SERVES_CACHE["map"])
        _SERVES_CACHE.update(t=time.monotonic(), map=m)
    return _SERVES_CACHE["map"]


# ---------------------------------------------------------------------------
# State (GameState.valet_state — the pastime_state pattern)
# ---------------------------------------------------------------------------

def _load(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.valet_state")
        raw = row[0] if row else ""
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _save(conn, blob):
    conn.execute("MATCH (g:GameState) SET g.valet_state = $s",
                 {"s": json.dumps(blob) if blob else ""})


def _dismissed_until(blob):
    try:
        return int(blob.get("dismissed_until") or 0)
    except (TypeError, ValueError):
        return 0


def _wait_rec(blob, now_min):
    w = blob.get("wait")
    if not w or not w.get("room"):
        return None
    try:
        if int(w.get("until") or 0) <= now_min:
            return None
    except (TypeError, ValueError):
        return None
    return w


# A RESPITE FROM THE SHADOW (parley-first, 10-06).
#
# The shadow stands every attendant where her lord stands, on every castle
# pass, and until now it had no notion of her LEAVING him. Nesta Potter, the
# lord's handmaid, said "I shall return to the Great Hall then" and walked out
# of the solar; the next pass found her free of every lane, read "an attendant
# stands where her lord stands", and put her back by the map table - fifteen
# game minutes later, in front of the man she had just wanted to be away from.
#
# So a soul who leaves the lord's presence of her OWN will (order_engine.
# note_own_departure) is given RESPITE_MIN game minutes in which the shadow
# skips her. It ends sooner when the lord bids her back: `page_attend` ("back
# to heel"), any order from another hand (order_engine.give_order - the
# errand's summons, his own command, the council), or it simply runs out.
# Stored in valet_state beside the day-scoped dismiss/wait states, so a restart
# cannot march her back either. Only the SHADOW consults it: his dismiss and
# his fixed post are his word and outrank it.
RESPITE_MIN = 60


def _respite_until(blob, cid):
    try:
        return int(((blob or {}).get("respite") or {}).get(cid) or 0)
    except (TypeError, ValueError):
        return 0


def grant_respite(conn, cid, now_min, minutes=RESPITE_MIN):
    """Give an attendant of the lord's a respite from the shadow. Returns True
    when one was recorded (False for a soul who serves nobody)."""
    if not cid or cid not in serves_pairs(conn):
        return False
    until = int(now_min) + int(minutes)
    blob = _load(conn)
    book = {c: u for c, u in (blob.get("respite") or {}).items()
            if _respite_until(blob, c) > int(now_min)}
    book[cid] = until
    blob["respite"] = book
    _save(conn, blob)
    print(f"[valet] {cid[:8]} is given a respite from the shadow "
          f"({int(minutes)}m)")
    return True


def end_respite(conn, cid):
    """The lord has bidden her back (or anyone with authority has): the
    shadow resumes. A read when there is nothing to end - this is called on
    every order written."""
    blob = _load(conn)
    book = blob.get("respite") or {}
    if cid not in book:
        return False
    book = {c: u for c, u in book.items() if c != cid}
    blob["respite"] = book or None
    _save(conn, blob)
    return True


def in_respite(conn, cid, now_min=None):
    """Is this attendant on respite right now (for probes and the roster)?"""
    now_min = now_min if now_min is not None else _now_abs(conn)
    return _respite_until(_load(conn), cid) > int(now_min)


def clear_wait(conn, cid, room_id=None):
    """Clear the page's / handmaid's `wait` post when the lord's `goto` word
    that it mirrors is spent (2026-11-15). Only the lord's own bound attendant
    holds `valet_state['wait']`, and when `room_id` is given only a post in
    that room is cleared."""
    if not cid:
        return False
    pid = _player_cid(conn)
    if not pid:
        return False
    if serves_pairs(conn).get(cid) != pid:
        from db.household_generator import page_of
        if page_of(conn, pid) != cid:
            return False
    blob = _load(conn)
    w = blob.get("wait")
    if not w:
        return False
    if room_id and w.get("room") != room_id:
        return False
    blob["wait"] = None
    _save(conn, blob)
    return True


def _next_morning(now_min):
    """Leave and posts run till the morrow's rising (room lighting epic:
    the NEXT day's, which the season moves between 05:00 and 07:00)."""
    day = now_min // 1440 + 1
    if now_min < 1440:      # a bare minute-of-day: the old fixed hour
        return day * 1440 + DUTY_START_H * 60
    return day * 1440 + world_clock.rising(world_clock.split_tick(day * 1440)[0])


# ---------------------------------------------------------------------------
# Duty gates
# ---------------------------------------------------------------------------

def duty_hour(day, hour):
    """Is this hour of this day inside the page's waking service? The
    household's day for the date — up at rising, abed at bedtime — tested at
    the hour's half-past exactly as schedule_model's castle day tests it, so
    the page is on duty precisely while the rota has him up. `day` is a date
    or ISO key; without one, the old fixed 06-21."""
    return not world_clock.household_night_hour(day, hour)


def duty_hour_at(now_min):
    """`duty_hour` for an absolute game minute."""
    d, m = world_clock.split_tick(now_min)
    return duty_hour(d, m // 60)


def on_duty(conn, page_cid, now_min):
    """The shared gate reminders and the morning scene use: waking service
    hours, and — for the lord's own attendant — not stood down (leave, or
    holding a fixed post)."""
    if not duty_hour_at(now_min):
        return False
    pid = _player_cid(conn)
    if pid and serves_pairs(conn).get(page_cid) == pid:
        blob = _load(conn)
        if _dismissed_until(blob) > now_min:
            return False
        if _wait_rec(blob, now_min):
            return False
    return True


def _ensure_page_enriched(conn, page_cid):
    """A placeholder cannot hold a parley — the chat pipeline casts only
    enriched souls, so a thin page would SETTLE every turn of his own
    morning scene. The lord's attendant earns his real sheet the first
    time the valet routine puts words in his mouth. LLM-time only: an
    understudy sheet would freeze a thin soul into the world for good."""
    try:
        if os.environ.get("SOVEREIGN_NO_LLM") == "1":
            return False
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) "
                   "RETURN coalesce(c.is_placeholder, false)",
                   {"id": page_cid})
        if not row or not row[0]:
            return False
        import mainref
        M = mainref.live_main()
        M.generate_placeholder_character_on_demand(conn, page_cid)
        print("[valet] the lord's attendant is enriched — fit to speak")
        return True
    except Exception as exc:
        print(f"[valet] page enrichment skipped: {exc}")
        return False


def page_state_word(conn, page_cid, now_min=None):
    """One word for the player's page: attending | waiting | dismissed |
    errand | away | asleep. Cheap enough for the roster stamp. `away` is a
    live respite: he left the lord's presence of his own will and the shadow
    skips him until he is called back (page_call) or the respite runs out."""
    now_min = now_min if now_min is not None else _now_abs(conn)
    if not duty_hour_at(now_min):
        return "asleep"
    blob = _load(conn)
    if _dismissed_until(blob) > now_min:
        return "dismissed"
    if _wait_rec(blob, now_min):
        return "waiting"
    try:
        from db import errand_engine
        if errand_engine.page_engaged(page_cid, ignore_parley=True):
            return "errand"
    except Exception:
        pass
    if _respite_until(blob, page_cid) > now_min:
        return "away"
    return "attending"


# ---------------------------------------------------------------------------
# The shadow (called from tick_engine._castle_pass, every pass)
# ---------------------------------------------------------------------------

def shadow_overrides(conn, fort_id, hour, night, locations, by_role,
                     fort_rooms, resident_ids, skip, day=None, walk=False):
    """{page_cid: room_id} — every attendant under this roof stands where
    their lord stands (the lord's LIVE room, so drama holds, parleys and
    cap-bounces are all trailed correctly, one pass behind).

    Residents come back as overrides for the castle pass to walk (and to
    cap-divert honestly); a VISITING attendant — one who rode here in the
    lord's party and is no resident — is walked by hand, since the resident
    loop will never reach them. Lanes (search/follow/lead), parleys and
    journeys all win: anyone in `skip` is left alone, so an errand simply
    suspends the shadow and the shadow resumes when the errand ends.

    `day` is the pass's own date (a date or ISO key): the castle pass holds
    it, and a pass run for another day must not read the live clock's
    (code review A5). Without it, the live clock's date as before."""
    if night:
        return {}
    if day is not None:
        _duty_day = day
    else:
        # The DATE comes off the live clock (the caller handed only an hour).
        try:
            _duty_day = world_clock.split_tick(_now_abs(conn))[0]
        except Exception:
            _duty_day = None
    if not duty_hour(_duty_day, hour):
        return {}
    serves = serves_pairs(conn)
    if not serves:
        return {}
    pid = _player_cid(conn)
    grounds = (by_role.get("__fort__") or [fort_id])[0]
    # the gaol and, since the cell block, every cell off its passage
    gaol = set(by_role.get("gaol") or []) | set(by_role.get("cell") or [])
    out = {}
    blob = None
    now_min = None
    for page_cid, lord_cid in serves.items():
        if page_cid in skip:
            continue
        resident = page_cid in resident_ids
        page_room = locations.get(page_cid)
        if not resident and not (page_room in fort_rooms
                                 or page_room == fort_id):
            continue  # not under this roof at all
        target = None
        if pid and lord_cid == pid:
            if blob is None:
                blob = _load(conn)
                now_min = _now_abs(conn)
            if _dismissed_until(blob) > now_min:
                target = grounds  # off about the yard, out of every room
            else:
                w = _wait_rec(blob, now_min)
                if w:
                    if w["room"] in fort_rooms:
                        target = w["room"]  # holding the post he was given
                    else:
                        continue  # posted under another roof: hold
                else:
                    try:
                        from db import sneak_state
                        if sneak_state.is_sneaking(conn, pid):
                            continue  # a skulking lord keeps no train
                    except Exception:
                        pass
        if target is None:
            # SHE LEFT HIM OF HER OWN WILL: no shadow until the respite is
            # over or he bids her back (see RESPITE_MIN). Only for the lord's
            # own attendants - the blob was loaded above for exactly them.
            if blob is not None and _respite_until(blob, page_cid) > now_min:
                continue
            lord_room = locations.get(lord_cid)
            if not lord_room or (lord_room not in fort_rooms
                                 and lord_room != fort_id):
                continue  # lord not under this roof: the catalog day stands
            if lord_room in gaol:
                continue  # iron between them: the page waits without
            target = lord_room
            # A room she has barred to herself (order_engine.set_self_avoid -
            # she WITHDREW from him) is not one the shadow walks her into: the
            # castle pass's own avoid filter only reaches RESIDENTS, and a
            # visiting attendant is placed by hand just below.
            try:
                from db import order_engine as _oe_s
                if now_min is None:
                    now_min = _now_abs(conn)
                _av = _oe_s.self_avoid(conn, page_cid, now_min)
                if _av and _av.get("room") == target:
                    continue
            except Exception:
                pass
        # HE WAITS OUTSIDE (BC B4.1, user 12-02: the page walked in on him by
        # a side door when his respite ran out inside a fade - "just have him
        # wait outside"): while a bar stands on the lord's room or his hour
        # is private, the shadow walks the attendant to the room outside his
        # door, never in, and holds him there (not dismissed: the post is
        # kept, he simply waits). One already inside stays where he is.
        if target and target == locations.get(lord_cid) \
                and page_room != target:
            from db import door_locks as _dl_ho
            if now_min is None:
                now_min = _now_abs(conn)
            if _dl_ho.attendant_held_out(conn, target, now_min, locations):
                outside = _valet_outside_room(conn, page_cid, target,
                                              locations)
                if not outside:
                    continue    # no way round to his door: the day stands
                target = outside    # (his own room when already at the door)
        if resident:
            out[page_cid] = target
        elif locations.get(page_cid) != target:
            # THE ONE DOOR (walk-only epic): on the live tick a visiting
            # attendant WALKS (idle_engine.send_to); a settle (boot, an
            # entering seed) places her, but never behind wood or iron.
            if now_min is None:
                now_min = _now_abs(conn)
            if walk:
                from db import idle_engine as _ie_sh
                _ie_sh.send_to(conn, fort_id, page_cid, "", target, "",
                               locations, now_min, why="valet_shadow")
            else:
                from db import door_locks as _dl_sh
                if _dl_sh.sealed_against(conn, page_cid, target, now_min,
                                         locations):
                    print(f"[valet] attendant {page_cid} held outside "
                          f"{target}: sealed")
                else:
                    locations[page_cid] = target
    return out


def shadow_abroad(conn, locations, now_min):
    """THE SHADOW OUT OF HIS CASTLE (on-foot P1.2a, S4.5): in a town or village
    bubble no castle pass runs, so a page who rode in with the lord stopped
    shadowing him the moment his arrival tail ended. The town pass calls this:
    the lord's own ATTENDING servant (page_state_word: not asleep, dismissed,
    posted, on an errand or in respite) who stands one walk from him (the one
    location-chain resolver - never across the map) walks to him by send_to,
    door by door, out of the keep a town draws included (_ground_stage). The
    castle shadow's guards hold: no lane or talk of his own is broken, a skulking
    or gaoled lord keeps no train, a room she barred to herself is not walked
    into, and at a barred or private door HE WAITS OUTSIDE (BC B4.1). Returns
    how many were sent."""
    pid = _player_cid(conn)
    lord_room = locations.get(pid) if pid else None
    if not lord_room:
        return 0
    from db import idle_engine as _ie, location_chain
    sent = 0
    for page, lord in sorted(serves_pairs(conn).items()):
        here = locations.get(page)
        if lord != pid or not here or here == lord_room \
                or page_state_word(conn, page, now_min) != "attending":
            continue
        n = _ie._notes.get(page) or {}
        if n.get("lead") or (n.get("goto") and n["goto"].get("why") != "valet_shadow") \
                or page in _ie._parley_members() \
                or not location_chain.with_each_other(conn, here, lord_room):
            continue
        try:
            from db import dungeon, order_engine, sneak_state
            if sneak_state.is_sneaking(conn, pid) or dungeon.confined(pid, conn):
                return sent
            _av = order_engine.self_avoid(conn, page, now_min)
            if _av and _av.get("room") == lord_room:
                continue
            target = lord_room
            from db import door_locks as _dl_ab
            if _dl_ab.attendant_held_out(conn, target, now_min, locations):
                target = _valet_outside_room(conn, page, target, locations)
                if not target or target == here:
                    continue        # he waits outside (or no way round to the door)
            if _ie.send_to(conn, location_chain.place_of_location(conn, lord_room), page, "",
                           target, "", locations, now_min,
                           why="valet_shadow") in ("walk", "placed"):
                sent += 1
        except Exception as exc:
            print(f"[valet] shadow abroad skipped for {page}: {exc}")
    return sent


# ---------------------------------------------------------------------------
# The introduction (called from tick_engine.post_tick, beside the meal pass)
# ---------------------------------------------------------------------------

INTRO_RETRY_MIN = 90       # a fizzled hunt tries again after this many game-min
INTRO_KNOCK_MIN = 15       # a knock at a barred door waits this long to knock again


def mark_intro_done(conn):
    """The introduction was DELIVERED (main's walk-in committed the parley):
    never again."""
    blob = _load(conn)
    if not blob.get("intro_done"):
        blob["intro_done"] = True
        _save(conn, blob)


def _valet_outside_room(conn, page, lord_room, locations):
    """Pick an adjacent room outside the lord's door for the page to step in
    from (or knock if barred). None falls back to in-room staging."""
    try:
        if not lord_room:
            return None
        page_room = locations.get(page) if locations else None
        if page_room == lord_room:
            return None
        if page_room:
            from db import idle_engine as _ie
            outside = _ie._first_step(conn, lord_room, page_room)
            if outside:
                return outside
        from db import door_locks as _dl
        nbrs = sorted(oid for oid, is_room, _ in _dl._room_exits(conn, lord_room)
                      if is_room)
        if nbrs:
            return nbrs[0]
    except Exception:
        pass
    return None


def intro_pass(conn, events, now_min):
    """Once ever: the first daylight hour the lord and their bound attendant
    share the keep, the page walks up, names himself, and says what the post
    is FOR. Marked done at DELIVERY (flags.valet_intro through main's
    walk-in), not at staging — a hunt that fizzled (the lord rode out
    mid-seek) simply tries again after INTRO_RETRY_MIN."""
    pid = _player_cid(conn)
    if not pid:
        return False
    blob = _load(conn)
    if blob.get("intro_done"):
        return False
    # NOT WHILE THE LORD'S CIRCLE SITS (user, 2026-10-06; parley_session.
    # multi_live): staging the hello may write the page's sheet - a whole-soul
    # model call - and his bid round needs that slot. Nothing is stamped, so the
    # next pulse asks again once the circle has broken.
    try:
        import parley_session as _ps_vi
        if _ps_vi.multi_live(pid):
            return False
        # ...nor while he talks with one soul: the greeting is the model's now
        # (opening ""), and a word-less beat cannot knock into a live talk
        # (idle_engine._knock_if_parley needs the words) - asked again next
        # pulse, as petitions.pass_ does (Argon on bf1104c)
        if _ps_vi.player_parley_busy():
            return False
    except Exception:
        pass
    try:
        staged = int(blob.get("intro_staged") or 0)
    except (TypeError, ValueError):
        staged = 0
    # A KNOCK AT A BARRED DOOR (walk-only epic): the page stood outside, the
    # bolt refused him, and he knocked. Nothing else is stamped on a knock, so
    # without this every pulse (6 s) knocked again until the lord unbarred.
    try:
        knocked = int(blob.get("intro_knocked") or 0)
    except (TypeError, ValueError):
        knocked = 0
    if knocked and 0 <= now_min - knocked < INTRO_KNOCK_MIN:
        return False
    if staged and now_min - staged < INTRO_RETRY_MIN:
        # The window only holds while something of the hello still STANDS —
        # a hunt on its feet, or a beat awaiting delivery. A hello that died
        # unseen (a new game's intro slideshow outlives the beat's real-time
        # TTL; the household stands held the whole while) must not buy
        # ninety minutes of silence on top.
        alive = False
        try:
            from db.household_generator import page_of as _po_iv
            from db import idle_engine as ie_iv
            _pg_iv = _po_iv(conn, pid)
            if _pg_iv:
                s_iv = (ie_iv._notes.get(_pg_iv) or {}).get("search") or {}
                if (s_iv.get("flags") or {}).get("valet_intro"):
                    alive = True
                if not alive:
                    ev_iv = conn.execute(
                        "MATCH (e:EventNode) WHERE e.template_key = "
                        "'approach_beat' AND e.subject_id = $s AND "
                        "e.state = 'scheduled' RETURN e.detail",
                        {"s": _pg_iv})
                    while ev_iv.has_next() and not alive:
                        try:
                            _fl = (json.loads(ev_iv.get_next()[0] or "{}")
                                   .get("flags") or {})
                        except (TypeError, ValueError):
                            _fl = {}
                        if _fl.get("valet_intro"):
                            alive = True
        except Exception:
            alive = True   # fail closed: a broken check keeps the window
        if alive:
            return False
        # Nothing stands: fall through and stage the hello afresh.
    try:
        from db import pastime_engine as pt
        if pt.active(conn):
            return False   # the introduction can wait out any pastime
    except Exception:
        pass
    p_room = fort = None
    try:
        import tick_engine
        from db import post_engine
        p_room = tick_engine._get_locations().get(pid)
        fort = post_engine.place_of_char(conn, pid)
    except Exception:
        pass
    if not p_room or not fort or p_room == fort:
        # On the fort grounds (or adrift): walk-ins deliver INDOORS —
        # staging here would only fizzle and burn the retry window.
        # (main's boot doctor now seats the lord in his solar on a fresh
        # world, so this no longer refuses the whole opening.)
        return False
    from db.household_generator import page_of
    page = page_of(conn, pid)
    if not page:
        return False
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
               {"id": page})
    if not row:
        return False
    kind = ("handmaid" if "handmaid" in " ".join(row[1] or []).lower()
            else "page")
    first = (row[0] or "").split(" ")[0] or ("your " + kind)
    _ensure_page_enriched(conn, page)   # the greeting ends in a parley
    _sir = _honorific(conn)
    line = INTRO_LINE.format(sir=_sir, name=first, kind=kind)

    # THE COUNCIL, IF ONE GATHERS. The page is the only soul in the game who
    # reliably reaches a lord standing still, so he is the one who tells him —
    # and he carries the offer to walk him there, because there is no other
    # deterministic way to arm a lead (see /api/lead/request).
    lead_offer = None
    try:
        from db import council_session as _cs_iv
        from db import drama_engine as _de_iv
        # `upcoming`, not `gathering`: a council still an hour off is the
        # whole reason the lord needs telling. Walking there early is no
        # loss — the walk itself turns the clock, so the summons goes out
        # under their feet and the table fills as he arrives.
        _gath = _cs_iv.upcoming(conn, fort, now_min)
        if _gath and _gath["room_id"] != p_room:
            _matter = (_gath.get("detail") or {}).get("matter_line") or ""
            _hall = _cs_iv.the(_gath["room_name"])
            _m_txt = f", upon {_matter}" if _matter else ""
            if _gath.get("gathering"):
                line += INTRO_COUNCIL_LINE.format(
                    sir=_sir, room=_hall, matter=_m_txt)
            else:
                line += INTRO_COUNCIL_SOON_LINE.format(
                    sir=_sir, room=_hall, matter=_m_txt,
                    when=_cs_iv.clock_words(_gath["abs_minute"]))
            lead_offer = {"cid": page, "name": row[0] or first,
                          "room_id": _gath["room_id"],
                          "room_name": _gath["room_name"],
                          "label": f"Take me to the {_hall}"}
    except Exception as exc:
        print(f"[valet] council word skipped: {exc}")

    # THE PAGE IS ALREADY AT HIS LORD'S ELBOW. He does not have to FIND him.
    #
    # This used to go through errand_engine.page_reminder, which arms a SEARCH:
    # the page sets out and walks one room per game MINUTE. The world is frozen
    # unless the player spends time, and /api/idle/pulse — the only thing
    # running while he stands still reading the opening — advances no clock at
    # all. So the hunt was begun and never took a step. That is the "he seeks me
    # but can't get to me" bug, and the clock is only half of it: arming the
    # search puts the page into idle_engine.active_searchers(), which
    # tick_engine._castle_pass folds into `skip` and hands to shadow_overrides,
    # which skips him — so beginning the hunt RELEASED him from the very shadow
    # that had been keeping him at his lord's side. A self-inflicted deadlock.
    #
    # There are two families of "an NPC opens a conversation with the player",
    # and only one works while the player is still: teleport-then-stage
    # (accost_on_entry, and on_pastime_end's morning greet below) versus
    # walk-then-stage. The lord's own bound attendant belongs to the first. He
    # is supposed to be within arm's reach; the shadow puts him there every
    # pass; the hunt was the only thing taking him away. He is now staged one
    # room out, through the door, so he visibly walks in and knocks if the door
    # is barred.
    #
    # ttl_s is the valet's 900s, not the default 240s approach TTL, because a
    # new game's intro slideshow outlives four real minutes — a fact this
    # module's own retry comment above already records.
    try:
        import tick_engine as _te_iv
        from db import idle_engine as _ie_iv
        locations = _te_iv._get_locations()
        # THE DOOR LAW (doors epic WP2): a page locked in where he stands
        # cannot be at his lord's elbow. The introduction is not staged this
        # time — exactly as when the staging fails — and is asked again later.
        _pg_here = locations.get(page)
        if _pg_here and _pg_here != p_room:
            from db import door_locks as _dl_iv
            if _dl_iv.shut_in(conn, page, _pg_here, now_min, locations):
                print(f"[valet] page {page} is shut in {_pg_here}; "
                      f"intro not staged")
                return False
        # WOOD AND IRON (walk-only R2 / door knock): stage the page one room
        # out through the door so _stage_arrival's own door check knocks if
        # barred, or places him into the room (and the client animates the
        # walk-in).
        name = row[0] or first
        outside = _valet_outside_room(conn, page, p_room, locations)
        if outside:
            print(f"[valet] {name} waits outside {outside} for the lord's door")
            locations[page] = outside
        else:
            from db import door_locks as _dl_iv2
            if _dl_iv2.sealed_against(conn, page, p_room, now_min, locations):
                print(f"[valet] page {page} is sealed out of {p_room}; "
                      f"intro not staged")
                return False
            locations[page] = p_room
        with _ie_iv._PUMP_LOCK:
            res = _ie_iv._stage_arrival(
                conn, {"cid": page, "name": name, "fort_id": fort},
                {"opening": "", "why": line, "urgent": True,
                 "flags": {"valet_routine": True, "valet_intro": True},
                 **({"lead_offer": lead_offer} if lead_offer else {})},
                locations, pid, events, p_room, cordial=True,
                now_min=now_min, ttl_s=VALET_TTL_REAL_S)
    except Exception as exc:
        print(f"[valet] intro staging skipped: {exc}")
        return False
    if res == "seek_player":
        blob["intro_staged"] = now_min
        _save(conn, blob)
        return True
    if res == "seek:knocked_bar":
        blob["intro_knocked"] = now_min   # intro_pass waits INTRO_KNOCK_MIN
        _save(conn, blob)
    return False


# ---------------------------------------------------------------------------
# Meal reminders (called from tick_engine.post_tick, beside the muster nudge)
# ---------------------------------------------------------------------------

def meal_reminder_pass(conn, events, now_min):
    """Within the dinner/supper hour, once per day per meal: the page seeks
    the lord and bids him to table. Every miss is silent — the errand
    philosophy — and a sleeping lord is never woken for a meal."""
    hour = (now_min % 1440) // 60
    meal = ("dinner" if hour == DINNER_H
            else "supper" if hour == SUPPER_H else None)
    if not meal:
        return False
    pid = _player_cid(conn)
    if not pid:
        return False
    blob = _load(conn)
    day_ord = now_min // 1440
    meals = blob.get("meals") or {}
    if meals.get("day") != day_ord:
        meals = {"day": day_ord, "fired": []}
    if meal in (meals.get("fired") or []):
        return False

    def _mark():
        meals["fired"] = sorted(set((meals.get("fired") or []) + [meal]))
        blob["meals"] = meals
        _save(conn, blob)

    try:
        from db import pastime_engine as pt
        pblob = pt.active(conn)
        if pblob and (pt._SLEEP_RE.search(pblob.get("activity") or "")
                      or int(pblob.get("planned_minutes") or 0) >= 300):
            return False  # nobody wakes the lord for dinner; retry on rising
    except Exception:
        pass
    fort = None
    try:
        import tick_engine
        from db import post_engine
        from db import idle_engine as ie
        player_room = tick_engine._get_locations().get(pid)
        fort = post_engine.place_of_char(conn, pid)
        if fort:
            by_role, _ch = ie._castle_pools(conn, fort)
            if player_room in set(by_role.get("great_hall") or []):
                _mark()   # already at table: the call is moot
                return False
    except Exception:
        pass
    why_line = MEAL_FACTS[meal]
    if fort:
        try:
            from db import keep_table as _kt_v
            _ts_v = _kt_v.table_state_of(conn, fort, now_min=now_min)
            why_line = (_MEAL_STATE_FACTS.get(_ts_v.get("state") or "") or {}).get(meal, MEAL_FACTS[meal])
        except Exception:
            pass
    from db import errand_engine
    try:
        from db.household_generator import page_of
        pg_cid = page_of(conn, pid)
        if pg_cid:
            _ensure_page_enriched(conn, pg_cid)  # the call ends in a parley
    except Exception:
        pass
    if errand_engine.page_reminder(conn, events, pid, None,
                                   flags={"valet_routine": True},
                                   why=why_line):
        _mark()
        return True
    return False


# ---------------------------------------------------------------------------
# The morning valet (hooked from /api/pastime/end, blob in hand)
# ---------------------------------------------------------------------------

def on_pastime_end(conn, blob):
    """A night's sleep has just ended (the vignette is being written and the
    pastime blob cleared). If it is morning and the lord woke in his own
    bed, the page slips in — washing water, shutters, clothes laid out — as
    a staged approach beat flagged `valet`, which the next /api/room opens
    as a parley. Staging HERE (not at the completion tick) is what keeps
    the wake vignette safe: the beat cannot exist while the sleep still
    stands, so nothing can stomp the panel."""
    try:
        if not blob or blob.get("interrupted"):
            return None
        from db import pastime_engine as pt
        activity = blob.get("activity") or ""
        if not (pt._SLEEP_RE.search(activity)
                or int(blob.get("planned_minutes") or 0) >= 300):
            return None
        if int(blob.get("elapsed") or 0) < int(blob.get("planned_minutes") or 0):
            return None  # roused early, not rested — no ceremony
        now_min = _now_abs(conn)
        # From the household's rising for this date (room lighting epic)
        # until eleven.
        _md, _mm = world_clock.split_tick(now_min)
        _lo = world_clock.rising(_md) if _md is not None else MORNING_LO_H * 60
        if not (_lo <= _mm < MORNING_HI_H * 60):
            return None
        vblob = _load(conn)
        day_ord = now_min // 1440
        if vblob.get("morning_day") == day_ord:
            return None  # one good-morrow a day is plenty
        pid = blob.get("pid") or _player_cid(conn)
        if not pid:
            return None
        from db.household_generator import page_of
        page = page_of(conn, pid)
        if not page:
            return None
        if not on_duty(conn, page, now_min):
            return None
        from db import errand_engine
        if errand_engine.page_engaged(page):
            return None
        _ensure_page_enriched(conn, page)  # the greeting ends in a parley
        import tick_engine
        locations = tick_engine._get_locations()
        bed = _one(conn,
                   "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                   "(r:LocationNode) RETURN r.id", {"id": pid})
        player_room = locations.get(pid)
        if not bed or not player_room or player_room != bed[0]:
            return None  # the lord slept from home: no valet this morning
        row = _one(conn,
                   "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
                   {"id": page})
        p_name = (row[0] if row else None) or "your page"
        p_word = ("handmaid" if "handmaid" in
                  " ".join(row[1] or []).lower() else "page") if row else "page"
        # The words are the model's (bf1104c: "God give you good morrow" in a
        # house that keeps no God); this is only why the attendant comes.
        why = (f"It is morning and you come in to wake {_honorific(conn)}: "
               "the washing water is set down and the clothes laid out.")
        story = (f"{p_name} slips in quietly — washing water set down, the "
                 f"shutters drawn back, your clothes laid ready.")
        from db import post_engine
        fort = post_engine.place_of_char(conn, pid)
        from db import idle_engine as ie
        # The night killed any word left undelivered: a supper call staged
        # yesterday evening must not ambush the lord at dawn in the valet's
        # place. The page's older approach beats go stale before the
        # morning's own is laid.
        try:
            from db import drama_engine as de
            stale_rows = conn.execute(
                "MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
                "AND e.subject_id = $s AND e.state = 'scheduled' "
                "RETURN e.id", {"s": page})
            while stale_rows.has_next():
                old_id = stale_rows.get_next()[0]
                de._set_state(conn, {"id": old_id}, "stale")
                ie._live_approaches.pop(old_id, None)
        except Exception:
            pass
        # WOOD AND IRON (walk-only R2 / door knock): stage one room out so
        # _stage_arrival knocks if barred, or walks in if allowed.
        outside = _valet_outside_room(conn, page, player_room, locations)
        if outside:
            print(f"[valet] {p_name} waits outside {outside} for the lord's door")
            locations[page] = outside
        else:
            from db import door_locks as _dl_mv
            if _dl_mv.sealed_against(conn, page, player_room, now_min, locations):
                print(f"[valet] page {page} is sealed out of {player_room}; "
                      f"no morning valet")
                return None
            locations[page] = player_room
        with ie._PUMP_LOCK:
            res = ie._stage_arrival(
                conn, {"cid": page, "name": p_name, "fort_id": fort},
                {"opening": "", "why": why, "story": story,
                 "flags": {"valet": True}, "urgent": True},
                locations, pid, None, player_room, cordial=True,
                now_min=now_min, ttl_s=VALET_TTL_REAL_S)
        if res == "seek_player":
            vblob["morning_day"] = day_ord
            _save(conn, vblob)
            try:
                ie._write_plan_note(
                    conn, page,
                    f"I am about {_honorific(conn)}'s morning routine, as a "
                    f"{p_word} should be.", now_min)
            except Exception:
                pass
            return {"staged": True, "page": page}
        return None
    except Exception as exc:
        print(f"[valet] morning scene skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# Pallets (called from boot, after the noble-attendants law)
# ---------------------------------------------------------------------------

_PALLET = "Straw Pallet"


def _rows_all(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _room_centroid(conn, room_id):
    try:
        row = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.polygon",
                   {"rid": room_id})
        data = json.loads(row[0]) if row and row[0] else None
        if not data:
            return None
        ring = data[0] if (isinstance(data[0], list) and data[0]
                           and isinstance(data[0][0], (list, tuple))) else data
        xs = [float(p[0]) for p in ring]
        ys = [float(p[1]) for p in ring]
        if not xs:
            return None
        return sum(xs) / len(xs), sum(ys) / len(ys)
    except Exception:
        return None


def _mint_pallet(conn, room_id, salt, common=False):
    """One straw pallet for the attendant, the sleeping place made visible:
    head to a free wall of the room, beside the room's other pallets when it
    has some (noble_lodging._place_bed_in_room, the footprint law) -- never
    angled across the floor at the foot of the bed (castle-beds A/B, 11-05:
    "a scattered roll up bed"), and on the room's OWN storey (the old mint
    wrote z_level 0, so an upper chamber's straw was drawn in the hall).
    Only a room no wall of which has room for it falls back to the old fan
    at the bed's foot."""
    try:
        from db import noble_lodging
        krow = _one(conn, "MATCH (k:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $rid}) "
                          "RETURN k.id ORDER BY k.id LIMIT 1", {"rid": room_id})
        frow = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(k:LocationNode {id: $k}) "
                          "RETURN f.id ORDER BY f.id LIMIT 1", {"k": krow[0]}) if krow else None
        if krow and noble_lodging._place_bed_in_room(
                conn, krow[0], frow[0] if frow else None, room_id, _PALLET,
                extra_blob={"valet": True, "wall": True}):
            return 1
    except Exception as exc:
        print(f"[valet] wall pallet in {room_id} skipped: {exc}")
    if common:
        # a room of bunks: in the row or not at all, never the fan below
        return 0
    from db.sleep_assign import BED_ASSETS, BED_CAPACITY
    beds = []
    others = []
    try:
        res = conn.execute(
            "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "RETURN a.name, a.local_x, a.local_y", {"rid": room_id})
        while res.has_next():
            nm, ax, ay = res.get_next()
            others.append((float(ax or 0.0), float(ay or 0.0)))
            if nm in BED_ASSETS:
                beds.append((nm, ax, ay))
    except Exception:
        pass
    cx, cy = _room_centroid(conn, room_id) or (0.0, 0.0)
    if beds:
        beds.sort(key=lambda b: -BED_CAPACITY.get(b[0], 1))
        bx, by = float(beds[0][1] or 0.0), float(beds[0][2] or 0.0)
    else:
        bx, by = cx, cy
    dx, dy = cx - bx, cy - by
    dist = math.hypot(dx, dy) or 1.0
    ux, uy = dx / dist, dy / dist
    # Candidates: the classic foot-of-bed post (fanned sideways per
    # sibling) first, then wider and deeper steps — first clear spot wins,
    # and the classic spot stands if nothing is clear.
    cands = []
    for step in (0.0, 0.55, -0.55, 1.1, -1.1):
        for depth in (1.6, 2.3):
            cands.append((bx + ux * depth - uy * (0.9 * salt + step),
                          by + uy * depth + ux * (0.9 * salt + step)))
    px, py = cands[0]
    for qx, qy in cands:
        if all(math.hypot(qx - ox, qy - oy) >= 0.55 for ox, oy in others):
            px, py = qx, qy
            break
    yaw = math.atan2(bx - px, by - py)
    zrow = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.z_level", {"rid": room_id})
    rz = int((zrow[0] if zrow else 0) or 0)
    aid = f"loc_{uuid.uuid4()}"
    conn.execute(
        "CREATE (a:LocationNode {id: $id, name: $n, type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $ax, local_y: $ay, "
        "width: 0.0, height: 0.0, z_level: $z, polygon: '[]', blob: $blob, footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": aid, "n": _PALLET, "ax": px, "ay": py, "z": rz,
         # `valet: True` is the maker's mark, and the sweep below depends on
         # it. Straw laid HERE belongs to an attendant and follows their lord's
         # bed about; straw laid by the castle plan belongs to a kitchen boy or
         # a groom and is simply where that soul sleeps. They are the same
         # asset name, and telling them apart is the difference between
         # tidying an abandoned chamber and deleting a servant's bed.
         "blob": json.dumps({"yaw": yaw, "valet": True})})
    conn.execute(
        "MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) "
        "CREATE (r)-[:CONTAINS]->(a)", {"r": room_id, "a": aid})
    return 1


def ensure_pallets(conn, fort_id):
    """Every attendant sleeps at the foot of their lord's bed: re-anchor the
    page's SLEEPS_AT to the lord's chamber and lay a real straw pallet there
    (a married pair's two attendants get two). Idempotent; the night-bed
    cap exemption already covers the extra soul in the chamber."""
    from db.household_generator import _fort_nobles, page_of
    moved = 0
    minted = 0
    pallets_needed = {}
    try:
        nobles = sorted(_fort_nobles(conn, fort_id, include_ladies_in_waiting=True))
    except Exception:
        nobles = []
    for noble in nobles:
        page = page_of(conn, noble)
        if not page:
            continue
        lord_bed = _one(conn,
                        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                        "(r:LocationNode) RETURN r.id", {"id": noble})
        if not lord_bed:
            continue
        room = lord_bed[0]
        page_bed = _one(conn,
                        "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                        "(r:LocationNode) RETURN r.id", {"id": page})
        if not page_bed or page_bed[0] != room:
            conn.execute(
                "MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->() DELETE r",
                {"id": page})
            conn.execute(
                "MATCH (c:Character {id: $cid}), (r:LocationNode {id: $rid}) "
                "CREATE (c)-[:SLEEPS_AT]->(r)", {"cid": page, "rid": room})
            moved += 1
        pallets_needed[room] = pallets_needed.get(room, 0) + 1
    # A lord who beds in a COMMON room (a dorm, a guard room, a barracks, a
    # hall) brings his attendant to a room of bunks: the attendant takes a
    # free place in them, and a pallet is laid only for the attendants the
    # room's beds cannot hold (castle-beds round 3, 11-05: a long-house dorm
    # with free bunk places showed one attendant's pallet rolled alone by the
    # wall, out of every row). Such a pallet goes in a row or not at all
    # (_mint_pallet, common=True).
    common_rooms = set()
    try:
        from db.noble_lodging import _COMMON_BED_ROLES
        from db.sleep_assign import BED_CAPACITY
        for room in list(pallets_needed):
            rrow = _one(conn, "MATCH (r:LocationNode {id: $rid}) RETURN r.blob", {"rid": room})
            try:
                role = str((json.loads((rrow[0] if rrow else None) or "{}") or {}).get("room_role") or "").lower()
            except (TypeError, ValueError):
                role = ""
            if role not in _COMMON_BED_ROLES:
                continue
            common_rooms.add(room)
            places = 0
            for (nm, ablob) in _rows_all(
                    conn,
                    "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
                    "WHERE a.type = 'AssetPoint' RETURN a.name, a.blob", {"rid": room}):
                try:
                    valet_laid = bool((json.loads(ablob or "{}") or {}).get("valet"))
                except (TypeError, ValueError):
                    valet_laid = False
                if not valet_laid:
                    places += BED_CAPACITY.get(nm, 0)
            srow = _one(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $rid}) "
                              "WHERE coalesce(c.is_dead, false) = false RETURN count(c)", {"rid": room})
            sleepers = int(srow[0]) if srow else 0
            pallets_needed[room] = min(pallets_needed[room], max(0, sleepers - places))
    except Exception as exc:
        print(f"[valet] common-room pallets left as they were: {exc}")
    # Straw the OLD mint laid (angled at a bed's foot, on storey 0 whatever
    # the room's storey: no `wall` mark) is taken up once and laid again
    # against a wall below, so a save's pallets are tidied too.
    relaid = 0
    try:
        for (aid, ablob) in _rows_all(
                conn,
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
                "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                "WHERE a.type = 'AssetPoint' AND a.name = $n RETURN a.id, a.blob",
                {"f": fort_id, "n": _PALLET}):
            try:
                b = json.loads(ablob or "{}") or {}
            except (TypeError, ValueError):
                b = {}
            if b.get("valet") and not b.get("wall"):
                conn.execute("MATCH (a:LocationNode {id: $id}) DETACH DELETE a", {"id": aid})
                relaid += 1
    except Exception as exc:
        print(f"[valet] old pallet re-lay skipped: {exc}")
    for room, need in pallets_needed.items():
        row = _one(conn,
                   "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->"
                   "(a:LocationNode) WHERE a.type = 'AssetPoint' "
                   "AND a.name = $n RETURN count(a)",
                   {"rid": room, "n": _PALLET})
        have = int(row[0]) if row else 0
        for i in range(max(0, need - have)):
            try:
                minted += _mint_pallet(conn, room, have + i, common=room in common_rooms)
            except Exception as exc:
                print(f"[valet] pallet mint failed in {room}: {exc}")
    # RECONCILE the other way: a pallet whose attendant no longer beds in
    # that room is clutter. Noble beds reshuffle between boots, and every
    # abandoned anchor kept its straw — accumulating and fanning across the
    # chamber ("beds all over the floors"). Sweep every room of the fort
    # down to exactly what it needs; old saves self-clean at boot.
    removed = 0
    try:
        # ONLY VALET-LAID STRAW IS THE VALET'S TO SWEEP. This walked every room
        # in the fort and deleted pallets down to `pallets_needed` — a map that
        # only ever counts ATTENDANTS. A kitchen boy, an under-cook and a groom
        # do not have attendants; they have straw beds of their own, laid by the
        # castle plan in the kitchen and the hall, and those rooms are absent
        # from the map, so their beds were swept as clutter. Invisible until a
        # PLAN_VERSION bump re-emitted them and the very next sweep took them
        # away again (measured exactly: the rebuild laid 4, the sweep removed 4,
        # the world ended with none, and act_probe's "world holds a bed mat"
        # went red).
        #
        # Filtering by room was the wrong axis — it also stopped the sweep
        # tidying a chamber the lord no longer sleeps in, which is the "beds all
        # over the floors" bug this reconcile exists for. The right axis is WHO
        # LAID IT: _mint_pallet stamps `valet: true` in the asset blob.
        rows = conn.execute(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' AND a.name = $n "
            "RETURN r.id, a.id, a.blob", {"f": fort_id, "n": _PALLET})
        _by_room = {}
        while rows.has_next():
            rid, aid, ablob = rows.get_next()
            try:
                mine = bool((json.loads(ablob or "{}") or {}).get("valet"))
            except (TypeError, ValueError):
                mine = False
            if mine:
                _by_room.setdefault(rid, []).append(aid)
        for rid, aids in _by_room.items():
            keep = pallets_needed.get(rid, 0)
            for aid in sorted(aids or [])[keep:]:
                conn.execute(
                    "MATCH (a:LocationNode {id: $id}) DETACH DELETE a",
                    {"id": aid})
                removed += 1
    except Exception as exc:
        print(f"[valet] pallet sweep skipped: {exc}")
    if moved or minted or removed or relaid:
        print(f"[valet] pallets: {moved} attendants re-bedded, "
              f"{minted} laid, {removed} swept"
              + (f", {relaid} old ones taken up to lie against a wall" if relaid else ""))
    return moved + minted + removed


# ---------------------------------------------------------------------------
# Travel obedience: the bound servant is never ASKED, only brought
# ---------------------------------------------------------------------------

def bound_servants_of(conn, cids, lord_cid):
    """Which of these cids are the lord's own bound servants (serves_cid)."""
    if not cids or not lord_cid:
        return set()
    pairs = serves_pairs(conn)
    return {c for c in cids if pairs.get(c) == lord_cid}


# ---------------------------------------------------------------------------
# Commands (API)
# ---------------------------------------------------------------------------

class WaitBody(BaseModel):
    where: str | None = "here"   # "here" | "without"


def _page_context(need_present=True, allow_engaged=True, allow_asleep=False):
    """The player's page, or an HTTPException in the errand endpoints'
    reason vocabulary. Dismissal must work on a busy page (it simply takes
    effect when the lane ends), so gates are opt-in per command."""
    from db.household_generator import page_of
    from db import drama_engine as de
    from db import errand_engine
    from db import idle_engine as ie
    from db import post_engine
    import tick_engine
    pid = _player_cid(_conn)
    if not pid:
        raise HTTPException(status_code=404, detail={"reason": "no_player"})
    page = page_of(_conn, pid)
    if not page:
        raise HTTPException(status_code=404, detail={"reason": "no_page"})
    row = _one(_conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
               {"id": page})
    name = (row[0] if row else None) or "your page"
    kind = ("handmaid" if row and "handmaid" in
            " ".join(row[1] or []).lower() else "page")
    now_min = _now_abs(_conn)
    hour = (now_min % 1440) // 60
    locations = tick_engine._get_locations()
    fort = post_engine.place_of_char(_conn, pid)
    # THE LORD'S LIVE PLACE (on-foot P1.2a, S4.5): home-anchor presence held only
    # while he stands in his own household's castle (a keep room or its grounds,
    # through the one location-chain resolver). Anywhere else - a town, another's
    # castle, the road - his page is present only standing where he stands: a page
    # left at home is AWAY, never called across the map onto the street.
    # (A lord nowhere on the live map - a fresh load - keeps the home rule.)
    from db import location_chain
    lord_at = locations.get(pid)
    live = location_chain.place_of_location(_conn, lord_at)
    if not fort:
        fort = live
    away = bool(lord_at and fort) and live != fort
    with_lord = location_chain.with_each_other(_conn, locations.get(page), lord_at)
    if away and live:
        # the walks and the yard are where he stands (his place), never home
        fort = live
    if need_present:
        present = False
        if away:
            present = with_lord
        elif fort:
            try:
                roster = de._load_roster(_conn, fort)
                present = any(m["cid"] == page for m in roster)
            except Exception:
                present = False
        if not present:
            raise HTTPException(status_code=409,
                                detail={"reason": "page_away"})
    if not allow_asleep and not duty_hour_at(now_min):
        raise HTTPException(status_code=409, detail={"reason": "page_asleep"})
    if not allow_engaged and errand_engine.page_engaged(page):
        raise HTTPException(status_code=409, detail={"reason": "page_busy"})
    return {"pid": pid, "page": page, "name": name, "kind": kind,
            "fort": fort, "now_min": now_min, "hour": hour,
            "locations": locations, "away": away, "with_lord": with_lord}


def _end_queued_wait(page, why):
    """The lord's hand on his page ends any scene she queued to open (the
    scene queue): the queue never resumes behind his back."""
    try:
        from db import idle_engine as _ie_q
        _ie_q.cancel_pending(page, why)
    except Exception as exc:
        print(f"[valet] queued-scene cancel skipped for {page}: {exc}")


def _him(kind):
    return "she" if kind == "handmaid" else "he"


@router.post("/api/page/dismiss")
def page_dismiss():
    """Leave till the morrow: reminders fall silent, the shadow lifts, the
    page goes off about the yard until tomorrow's first duty hour."""
    cc = _page_context(need_present=False)
    blob = _load(_conn)
    if _dismissed_until(blob) > cc["now_min"]:
        raise HTTPException(status_code=409,
                            detail={"reason": "already_dismissed"})
    # AFTER the refusal, never before it: a call that 409s must change
    # nothing. The lord's hand on her shoulder outranks her own resolve,
    # exactly as his spoken order does (give_order clears a self-order too).
    try:
        from db import order_engine as _oe_v
        _oe_v.clear_self(_conn, cc["page"])
    except Exception:
        pass
    _end_queued_wait(cc["page"], "the lord dismissed her")
    blob["dismissed_until"] = _next_morning(cc["now_min"])
    blob["wait"] = None
    _save(_conn, blob)
    try:
        from db import errand_engine
        # (on-foot P1.2a) away from home, only a page who stands with him goes off
        # about HIS yard; one left at home is not moved across the map to it
        if cc["fort"] and not errand_engine.page_engaged(cc["page"]) \
                and (not cc.get("away") or cc.get("with_lord")):
            cc["locations"][cc["page"]] = cc["fort"]  # straight to the yard
    except Exception:
        pass
    try:
        import mainref
        M = mainref.live_main()
        if M and cc["page"] in (getattr(M, "active_parley_members", None) or set()):
            getattr(M, "active_parley_members", set()).discard(cc["page"])
            if len(getattr(M, "active_parley_members", set())) <= 1:
                M.post_parley_leave()
    except Exception:
        pass
    return {"ok": True, "state": "dismissed",
            "narration": (f"{cc['name']} bows, and is gone before you "
                          f"finish the sentence.")}


@router.post("/api/page/wait")
def page_wait(body: WaitBody):
    """A fixed post: hold this room, or step without the door, until bidden
    back (or the morrow relieves the watch)."""
    cc = _page_context(allow_engaged=False)
    # The lord's hand on her shoulder outranks her own resolve, exactly
    # as his spoken order does (give_order clears a self-order too).
    try:
        from db import order_engine as _oe_v
        _oe_v.clear_self(_conn, cc["page"])
    except Exception:
        pass
    _end_queued_wait(cc["page"], "the lord bade her wait")
    where = (body.where or "here").strip().lower()
    if where not in ("here", "without"):
        where = "here"
    room = cc["locations"].get(cc["page"]) or cc["locations"].get(cc["pid"])
    if where == "without":
        anchor = cc["locations"].get(cc["pid"]) or room
        try:
            from db import sneak_state
            neigh = sorted(sneak_state._adjacent_rooms(_conn, anchor) or [])
        except Exception:
            neigh = []
        if neigh:
            room = neigh[0]
        else:
            where = "here"  # nowhere without to stand
    if not room:
        raise HTTPException(status_code=409, detail={"reason": "page_away"})
    blob = _load(_conn)
    blob["dismissed_until"] = 0
    blob["wait"] = {"room": room, "where": where,
                    "until": _next_morning(cc["now_min"])}
    _save(_conn, blob)
    cc["locations"][cc["page"]] = room
    try:
        import mainref
        M = mainref.live_main()
        if M and cc["page"] in (getattr(M, "active_parley_members", None) or set()):
            getattr(M, "active_parley_members", set()).discard(cc["page"])
            if len(getattr(M, "active_parley_members", set())) <= 1:
                M.post_parley_leave()
    except Exception:
        pass
    narr = (f"{cc['name']} steps without, to wait upon your word."
            if where == "without"
            else f"{cc['name']} takes a post by the wall, and waits.")
    return {"ok": True, "state": "waiting", "room_id": room,
            "narration": narr}


PAGE_CALL_WHY = "page_call"   # the walk's `why` (idle_engine.send_to)


def page_walking_to_lord(page):
    """Is a call/attend walk of this page under way (HUD: 'coming')?"""
    try:
        from db import idle_engine as _ie
        G = (_ie._notes.get(page) or {}).get("goto")
        return bool(G and G.get("why") == PAGE_CALL_WHY)
    except Exception:
        return False


def _bid_page_back(cc, walk=True):
    """The lord bids his page to him. Clears everything that kept him away
    (leave, fixed post, respite, his own avoidance and resolve, a queued
    scene) and starts a REAL walk to the lord's current room - never a
    teleport (walk-only law). The walk is idle_engine.send_to, the ONE DOOR
    every mover uses: an on-stage page walks room by room (_advance_gotos), one
    who is out in the grounds is set at the building's threshold and walks in.

    Returns (was, coming): `was` what he had been (dismissed | waiting | away
    | None); `coming` here | at_once | sent_for | blocked | busy.

    Earshot is the page standing in the lord's room, or in a room joined to it
    by a door/stair (sneak_state._adjacent_rooms): he comes at once (the next
    minute's step). Further off he is sent for and walks the whole way.

    A walk is NOT re-aimed if the lord moves on mid-way: it ends at the room
    he was bidden to, and the shadow then walks him to wherever the lord now
    is. Pressing Call again re-aims it (send_to re-arms a walk whose dest
    differs)."""
    page, pid = cc["page"], cc["pid"]
    blob = _load(_conn)
    try:
        from db import order_engine as _oe_v
        _oe_v.clear_self(_conn, page)
    except Exception:
        pass
    _end_queued_wait(page, "the lord called her to heel")
    was = ("dismissed" if _dismissed_until(blob) > cc["now_min"]
           else "waiting" if _wait_rec(blob, cc["now_min"])
           else "away" if _respite_until(blob, page) > cc["now_min"]
           else None)
    blob["dismissed_until"] = 0
    blob["wait"] = None
    _book = {c: u for c, u in (blob.get("respite") or {}).items()
             if c != page}
    blob["respite"] = _book or None
    _save(_conn, blob)
    try:
        from db import order_engine as _oe_a
        _oe_a.clear_self_avoid(_conn, page)
    except Exception:
        pass
    locations = cc["locations"]
    lord_room = locations.get(pid)
    page_room = locations.get(page)
    try:
        from db import errand_engine
        # A talk WITH the lord is not an errand (Argon 11-08): page_engaged
        # counts parley membership, which read the page standing in the
        # lord's own talk as busy.
        if errand_engine.page_engaged(page, ignore_parley=True):
            return was, "busy"
    except Exception:
        pass
    if not walk or not lord_room:
        return was, "blocked"
    if page_room == lord_room:
        return was, "here"
    near = False
    try:
        from db import sneak_state
        near = lord_room in (sneak_state._adjacent_rooms(_conn, page_room)
                             or [])
    except Exception:
        near = False
    dest_name = ""
    try:
        r = _one(_conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                 {"id": lord_room})
        dest_name = (r[0] if r else "") or ""
    except Exception:
        pass
    from db import idle_engine as _ie
    got = _ie.send_to(_conn, cc["fort"], page, cc["name"], lord_room,
                      dest_name, locations, cc["now_min"],
                      why=PAGE_CALL_WHY)
    if got == "held":
        return was, "blocked"
    if got == "already":
        return was, "here"
    # send_to reuses a walk already aimed at this room (a shadow's) without
    # restamping it, and a page set at the threshold walks on under a 'rota'
    # goto: either way this is now the lord's call, so the HUD reads him
    # as coming (Argon 11-08).
    try:
        G = (_ie._notes.get(page) or {}).get("goto")
        if G and lord_room in (G.get("dest"), G.get("final")):
            G["why"] = PAGE_CALL_WHY
    except Exception:
        pass
    return was, ("at_once" if near else "sent_for")


def _come_narration(name, was, coming, him="he"):
    if coming == "here":
        return (f"{name} falls in at your heel." if was
                else f"{name} is already in attendance.")
    if coming == "at_once":
        return f"{name} hears you, and comes in."
    if coming == "sent_for":
        way = "her" if him == "she" else "his"
        return f"{name} is sent for, and is on {way} way."
    if coming == "busy":
        return f"{name} is about an errand, and will come when it is done."
    return f"{name} cannot get to you."


@router.post("/api/page/call")
def page_call():
    """Call the page: he comes to the lord's room on his own feet. In
    earshot he comes in at once; otherwise he is sent for and walks back."""
    # A page in the lord's own talk is not busy (Argon 11-08): refuse a real
    # errand only, before anything is cleared.
    cc = _page_context()
    from db import errand_engine as _ee_c
    if _ee_c.page_engaged(cc["page"], ignore_parley=True):
        raise HTTPException(status_code=409, detail={"reason": "page_busy"})
    was, coming = _bid_page_back(cc)
    narr = _come_narration(cc["name"], was, coming, _him(cc["kind"]))
    return {"ok": True, "state": "attending", "coming": coming,
            "narration": narr}


@router.post("/api/page/attend")
def page_attend():
    """Back to heel (older callers): the same bidding as /api/page/call, but
    it does not refuse a page on an errand - the shadow resumes when it ends.
    No teleport: he walks."""
    cc = _page_context()
    was, coming = _bid_page_back(cc)
    return {"ok": True, "state": "attending", "coming": coming,
            "narration": _come_narration(cc["name"], was, coming,
                                         _him(cc["kind"]))}


@router.get("/api/page/state")
def page_state():
    """Identity + duty state for the client's menu, planner and HUD chip.
    Subsumes /api/errand/page (which stays for older probes)."""
    from db.household_generator import page_of
    pid = _player_cid(_conn)
    page = page_of(_conn, pid) if pid else None
    if not page:
        return {"page": None, "state": None, "where": None, "wait": None,
                "until": None, "morning_pending": False}
    row = _one(_conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles",
               {"id": page})
    name = (row[0] if row else None) or "your page"
    kind = ("handmaid" if row and "handmaid" in
            " ".join(row[1] or []).lower() else "page")
    now_min = _now_abs(_conn)
    state = page_state_word(_conn, page, now_min)
    blob = _load(_conn)
    w = _wait_rec(blob, now_min)
    where = None
    try:
        import tick_engine
        rid = tick_engine._get_locations().get(page)
        if rid:
            rrow = _one(_conn,
                        "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                        {"id": rid})
            where = {"room_id": rid,
                     "room_name": (rrow[0] if rrow else None) or ""}
    except Exception:
        pass
    morning_pending = False
    try:
        from db import idle_engine as ie
        morning_pending = any(rec.get("cid") == page
                              for rec in ie._live_approaches.values())
    except Exception:
        pass
    in_room = False
    try:
        import tick_engine
        _locs = tick_engine._get_locations()
        in_room = bool(_locs.get(page) and _locs.get(page) == _locs.get(pid))
    except Exception:
        pass
    bed = None
    try:
        brow = _one(_conn,
                    "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
                    "<-[:SLEEPS_AT]-(c:Character {id: $id}) "
                    "WHERE b.type = 'Structure' "
                    "RETURN r.id, b.id", {"id": pid})
        if brow:
            bed = {"room_id": brow[0], "structure_id": brow[1]}
    except Exception:
        pass
    return {"page": {"cid": page, "name": name, "kind": kind},
            "state": state,
            "where": where,
            "wait": ({"where": w.get("where") or "here"} if w else None),
            "until": ("till the morrow"
                      if state in ("dismissed", "waiting") else None),
            "morning_pending": morning_pending,
            "walking_to_you": page_walking_to_lord(page),
            "in_room": in_room,
            "intro_done": bool(blob.get("intro_done")),
            "bed": bed}


@router.get("/api/dev/valet/engagement")
def dev_valet_engagement():
    """Probe/spec plumbing: WHY the page reads engaged, piece by piece."""
    from db.household_generator import page_of
    from db import idle_engine as ie
    from db import errand_engine as ee
    pid = _player_cid(_conn)
    pg = page_of(_conn, pid) if pid else None
    if not pg:
        return {"page": None}
    n = ie._notes.get(pg) or {}
    try:
        in_parley = pg in ie._parley_members()
    except Exception:
        in_parley = None
    return {"page": pg,
            "search": (n.get("search") or {}).get("opening"),
            "follow": bool(n.get("follow")),
            "parley": in_parley,
            "errands": [{"id": k, "stage": r.get("stage"),
                         "kind": r.get("kind")}
                        for k, r in ee._errands.items()
                        if r.get("actor") == pg],
            "live_approaches": [ev for ev, rec in ie._live_approaches.items()
                                if rec.get("cid") == pg]}


class IntroBody(BaseModel):
    done: bool = True
    # Spec plumbing: also clear EVERY piece of standing business the page
    # carries — hunts, staged beats, live approach records, a parley he is
    # caught in — so a deterministic scenario starts from a page at heel.
    sweep: bool = False


@router.post("/api/dev/valet/intro")
def dev_valet_intro(body: IntroBody):
    """Probe/spec plumbing: set or clear the once-ever introduction flag, so
    a deterministic spec can either FORCE the intro next tick (done=false)
    or keep it out of an unrelated scenario's way (done=true). `sweep`
    additionally clears the page's whole standing business (dev only)."""
    blob = _load(_conn)
    if body.done:
        blob["intro_done"] = True
        # Done means DONE: sweep the intro's own hunt or beat already in
        # flight, or a hello staged minutes ago would still be delivered.
        try:
            from db.household_generator import page_of
            from db import idle_engine as ie
            from db import drama_engine as de
            pid = _player_cid(_conn)
            pg = page_of(_conn, pid) if pid else None
            if pg:
                n = ie._notes.get(pg) or {}
                s = n.get("search") or {}
                if body.sweep or (s.get("flags") or {}).get("valet_intro"):
                    n.pop("search", None)
                if body.sweep:
                    n.pop("follow", None)
                ev_rows = _conn.execute(
                    "MATCH (e:EventNode) WHERE e.template_key = "
                    "'approach_beat' AND e.subject_id = $s AND "
                    "e.state = 'scheduled' RETURN e.id, e.detail", {"s": pg})
                while ev_rows.has_next():
                    ev_id, det_raw = ev_rows.get_next()
                    try:
                        flags = (json.loads(det_raw or "{}").get("flags")
                                 or {})
                    except (TypeError, ValueError):
                        flags = {}
                    if body.sweep or flags.get("valet_intro"):
                        de._set_state(_conn, {"id": ev_id}, "stale")
                        ie._live_approaches.pop(ev_id, None)
                if body.sweep:
                    for ev_id, rec in list(ie._live_approaches.items()):
                        if rec.get("cid") == pg:
                            ie._live_approaches.pop(ev_id, None)
                    try:
                        import mainref
                        M = mainref.live_main()
                        if pg in (M.active_parley_members or set()):
                            M.post_parley_leave()
                    except Exception:
                        pass
                    # A background NPC↔NPC scene holds the keep's one slot
                    # for its whole life, and under webdriver the idle pulse
                    # that would step it to its end never runs — close it.
                    try:
                        from db import npc_scene
                        sc = npc_scene.live()
                        if sc and pg in getattr(sc.get("sess"), "members", []):
                            npc_scene.close("dev sweep")
                    except Exception:
                        pass
        except Exception as exc:
            print(f"[valet] intro sweep skipped: {exc}")
    else:
        blob.pop("intro_done", None)
        blob.pop("intro_staged", None)
    _save(_conn, blob)
    return {"ok": True, "intro_done": bool(blob.get("intro_done"))}
