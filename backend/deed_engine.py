"""
The lord's private hour - all that is left of the deed engine.

THE FREE-TEXT SOLO DEED BOX IS RETIRED (user decision, 2026-10-06). The lord
used to type a deed ("I kneel and pray", "I climb the wall") into a quiet-moment
box; POST /api/solo/act read it with the act-lane matcher, an item-take matcher
and an LLM referee, rolled the dice, had a resolver model write the outcome and
its stat deltas, and let the household react. That is the last lane on which the
player's PROSE changed the world, and AGENTS.md ("Prose never changes the world",
docs/deed_channel_contract.md) says deeds come only from chips and clicks. The
route, `resolve_deed`, the referee (`classify_deed`), the resolver and its prompt,
the reaction judge, the witnessed-deed event, the understudy and the free-text
take matcher are gone, along with the client's `core/solo.ts` and the two
"Do something..." menu rows. Every deed the box could do that a chip also does
stays on its chip (the right-click furniture and door menus, the take click, the
board, the sleep question, the Wait menu, the parley's deed chips).

WHAT STAYS, with no door in front of it: the PRIVATE HOUR below. It was the one
deed whose resolver flag (`release`) opened a machinery of its own - an hour spent
in short strides so a knock or a soul walking in can cut it short, witnesses who
remember, a pro-rated fill of the love bar. Nothing calls `_spend_private_hour`
now; a chip for it is the way back in (docs/OPEN_ITEMS.md, "Deeds that lost their
only door with the solo box"). `configure` keeps its three-argument shape because
main.py and the probes call it that way; the ai_client is unused.
"""


def _main_module():
    """The LIVE main module, however the server was launched - engines never
    import main at module scope (mainref lesson: a bare import under
    `python main.py` re-executes it and dies on Kuzu's single-writer lock)."""
    import mainref
    return mainref.live_main()


_conn = None
_get_locations = None


def configure(conn, ai_client, get_locations):
    global _conn, _get_locations
    _conn = conn
    _get_locations = get_locations


# ---------------------------------------------------------------------------
# THE PRIVATE HOUR (user, 2026-09-17). The household's private_release lane
# fills love 30 for a soul who found an empty room; the lord got the same
# through a deed the (now retired) resolver flagged `release`. It is the one deed that
# spends its span in SHORT STRIDES, so a knock at the door or a soul walking
# in can cut it short — and anyone awake in the room sees it. The fill is
# pro-rated to the part of the hour that was had; under half is nothing but
# the embarrassment.
RELEASE_MINUTES = 60
RELEASE_STRIDE = 10
RELEASE_LOVE = 30
RELEASE_STRESS = -8
RELEASE_HALF = 0.5            # below this share of the hour, no fill at all
# Player-facing lines. Second person, plain; nothing here is an example the
# model can parrot, these are the engine's own words.
RELEASE_DOOR_HINT = ("The door is not barred. Anyone might walk in — "
                     "you could bolt it first, or take the chance.")
RELEASE_NOT_ALONE = ("You are not alone here. {names} can see exactly what "
                     "you are about, and will not forget it.")
RELEASE_KNOCKED = ("A knock at the door breaks the moment, {minutes} minutes "
                   "in. You are yourself again, sharply.")
RELEASE_WALKED_IN = ("{name} comes in on you, {minutes} minutes in. There is "
                     "no pretending otherwise.")
RELEASE_SEEN_MEMORY = "I came upon {lord} alone in the {room}, about a private business."
RELEASE_PRESENT_MEMORY = ("{lord} took release in front of me in the "
                          "{room}, as if I were furniture.")


# ---------------------------------------------------------------------------
# THE PRIVATE HOUR (user, 2026-09-17) — the machinery. The words it speaks
# are the RELEASE_* constants above; nothing below invents a line.
# ---------------------------------------------------------------------------
# The one signal the tick payload carries for a knock. idle_engine's
# _stage_arrival writes both of its barred-door lines with this exact opening
# (the voiced one and the mute one), and nothing else in the backend writes
# it. A substring match would be brittle; this is a PREFIX match against the
# one writer, and if that writer's wording ever changes the hour simply stops
# being interruptible by a knock rather than misreading some other line as
# one. There is no structured knock on the tick — post_tick returns date,
# time, moved, events, idle_action, travellers and journey_interrupt, and the
# knock lives only in `events`.
_KNOCK_PREFIX = "A soft knock at your door"

# A lighter sting than challenge._sting's -8/-6: an embarrassment, not an
# injury, and the stress for it is paid separately by the witness pass.
_SEEN_OPINION_STING = -4


def release_fill_for(elapsed):
    """PURE: what a private hour of `elapsed` minutes was worth.

    Returns (love, stress, clears_frustrated). Pro-rated to the part of the
    hour that was actually had — and below RELEASE_HALF of it, worth nothing
    at all: an hour that was barely begun was not an hour, and a lord who is
    knocked on at minute five has had an embarrassment, not a release. The
    tick loop is deliberately NOT in here: this is the arithmetic, and the
    probe tests the arithmetic.
    """
    try:
        f = max(0.0, float(elapsed)) / float(RELEASE_MINUTES)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0, 0, False
    if f < RELEASE_HALF:
        return 0, 0, False
    return (int(round(RELEASE_LOVE * f)), int(round(RELEASE_STRESS * f)),
            f >= 1.0)


def _name_list(names):
    """'Osmund', 'Osmund and Nesta', 'Osmund, Nesta and the page'."""
    names = [n for n in (names or []) if n]
    if not names:
        return "someone"
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


def _release_roster(room, locations):
    """Everyone the location map puts in this room, the player excluded —
    roster_for_rooms drops 'Player' itself. Asleep or awake: this is the
    before/after set the walk-in check compares, and a sleeper who was
    already here did not walk in."""
    if not room:
        return []
    try:
        from db import sneak_state as _sn_rr
        return _sn_rr.roster_for_rooms(_conn, locations or {}, {room})
    except Exception as exc:
        print(f"[deed] release roster skipped: {exc}")
        return []


def _release_watchers(room, locations, now_min):
    """Of those, the ones with their eyes open. The schedule oracle's word is
    the same one the idle engine trusts — never a guess from the hour."""
    try:
        from db import idle_engine as _ie_rw
        from db import drama_engine as _de_rw
        hour = (int(now_min) % 1440) // 60
        day_key = _de_rw.date_of_abs(int(now_min)).isoformat()
        return [m for m in _release_roster(room, locations)
                if not _ie_rw._is_asleep(m, hour, day_key)]
    except Exception as exc:
        print(f"[deed] release watchers skipped: {exc}")
        return []


def _release_sting(witness_cid, player_cid):
    """The witness thinks a little less of him. Opinion ONLY — trust is not
    in this, and the stress is paid by the caller — so it stays well short of
    a full-failed hostile attempt's price."""
    try:
        r = _conn.execute(
            "MATCH (a:Character {id: $a})-[e:OPINION_OF]->"
            "(b:Character {id: $b}) RETURN e.score",
            {"a": witness_cid, "b": player_cid})
        if r.has_next():
            cur = r.get_next()[0] or 0
            _conn.execute(
                "MATCH (a:Character {id: $a})-[e:OPINION_OF]->"
                "(b:Character {id: $b}) SET e.score = $s",
                {"a": witness_cid, "b": player_cid,
                 "s": max(-100, min(100, cur + _SEEN_OPINION_STING))})
        else:
            _conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "CREATE (a)-[:OPINION_OF {score: $s}]->(b)",
                {"a": witness_cid, "b": player_cid,
                 "s": _SEEN_OPINION_STING})
    except Exception as exc:
        print(f"[deed] release sting skipped: {exc}")


def _release_witness(M, witness_cid, player, room, now_min, mem_text):
    """One soul's whole account of what they saw: the memory, the stress, and
    — unless they are the one he is bound to — a little less regard.

    NOT sneak_state.catch_sneaker: that queues _pending['rec'] and the next
    /api/room would play the "creeping like a thief" reaction over the top of
    this one. The memory goes through drama_engine._witness_memory with an
    EventNode-shaped dict; no EventNode is minted for it, so the memory's
    REFERS_TO_EVENT match simply finds nothing and the memory stands alone,
    which is exactly what is wanted — this is a thing remembered, not a thing
    the castle gossips about by machinery.
    """
    try:
        from db import drama_engine as _de_rwm
        ev = {"id": f"evw_release_{room}_{int(now_min)}",
              "abs_minute": int(now_min), "juiciness": 5,
              "subject_id": player["id"], "target_id": None,
              "room_id": room}
        _de_rwm._witness_memory(_conn, ev, {"cid": witness_cid}, mem_text)
    except Exception as exc:
        print(f"[deed] release witness memory skipped: {exc}")
    try:
        from db import affect as _aff_rw
        _aff_rw.feel(_conn, witness_cid, stress=4,
                     moods=getattr(M, "character_moods", None),
                     locations=getattr(M, "character_locations", None),
                     now_min=int(now_min),
                     why="what the lord did in front of me",
                     tag="deed/release")
    except Exception as exc:
        print(f"[deed] release witness stress skipped: {exc}")
    try:
        from db import contact_engine as _ce_rw
        if not _ce_rw.is_paired(_conn, player["id"], witness_cid):
            _release_sting(witness_cid, player["id"])
    except Exception as exc:
        print(f"[deed] release regard skipped: {exc}")


def _release_room_name(room):
    try:
        from db import door_locks as _dl_rn
        row = _dl_rn._room_row(_conn, room)
        return (row or {}).get("name") or "chamber"
    except Exception:
        return "chamber"


def _release_door_unbarred(room, player_cid, now_min):
    """True when this room CAN be bolted by the lord's own hand and no bolt of
    his is drawn on any of its doors.

    Both halves matter. Without the can-bar test the hint would be a lie in
    every hall in the keep — the client greys the verb there for the same
    reason (/api/room's can_bolt_here, which since the door law is "a door of
    this room is barred from this side", not ownership). Without the side
    test it would nag a man who had already shot the bolt.
    """
    if not room or not player_cid:
        return False
    try:
        from db import door_locks as _dl_rd
        if not _dl_rd.can_bar_any(_conn, room):
            return False
        from db import door_state as _ds_rd
        from db import sneak_state as _sn_rd
        mine = _ds_rd._room_key(_conn, room)
        for adj in _sn_rd._adjacent_rooms(_conn, room):
            entry = _ds_rd.get(_conn, room, adj, int(now_min))
            if entry and entry.get("state") == "bolted" \
                    and entry.get("side") == mine:
                return False
        return True
    except Exception as exc:
        print(f"[deed] release door check skipped: {exc}")
        return False


def _spend_private_hour(M, player, narrative):
    """The hour itself. Returns {narrative, tick, events, elapsed}.

    The ONE deed that does not spend its span as a single tick: the world
    moves in RELEASE_STRIDE strides, and after each one the door is asked
    whether it held. A knock or a soul walking in ends it where it stands,
    and the fill is pro-rated to what was had (release_fill_for).

    `narrative` is the caller's one line of prose for the hour; the stress
    below is the hour's own, on top of anything the caller priced the act at.
    """
    import tick_engine
    from db import drama_engine as _de_ph

    locations = dict(_get_locations() or {})
    room = locations.get(player["id"])
    start_min = _de_ph.now_abs(_conn)
    lines = []
    events = []

    # a. WHO IS HERE. The deed still happens — that is the user's call — but
    # it happens in front of them, and they do not forget it.
    watchers = _release_watchers(room, locations, start_min)
    if watchers:
        lines.append(RELEASE_NOT_ALONE.format(
            names=_name_list([w.get("name") for w in watchers])))
        room_name = _release_room_name(room)
        for w in watchers:
            _release_witness(M, w["cid"], player, room, start_min,
                             RELEASE_PRESENT_MEMORY.format(
                                 lord=player.get("name") or "the lord",
                                 room=room_name))

    # b. THE DOOR. A hint, never a refusal: the hour proceeds either way.
    if _release_door_unbarred(room, player["id"], start_min):
        lines.append(RELEASE_DOOR_HINT)

    # c. THE SPAN, in strides.
    before = {m["cid"] for m in _release_roster(room, locations)}
    elapsed = 0
    tick = None
    tail = None
    while elapsed < RELEASE_MINUTES:
        stride = min(RELEASE_STRIDE, RELEASE_MINUTES - elapsed)
        tick = tick_engine.post_tick(
            tick_engine.TickRequest(minutes=stride, skip_idle=False))
        elapsed += stride
        stride_events = [e for e in (tick.get("events") or []) if e]
        events.extend(stride_events)

        if any(str(e).startswith(_KNOCK_PREFIX) for e in stride_events):
            tail = RELEASE_KNOCKED.format(minutes=elapsed)
            break

        locations = dict(_get_locations() or {})
        now_here = _release_roster(room, locations)
        walked_in = [m for m in now_here if m["cid"] not in before]
        if walked_in:
            comer = walked_in[0]
            tail = RELEASE_WALKED_IN.format(
                name=comer.get("name") or "Someone", minutes=elapsed)
            _release_witness(M, comer["cid"], player, room,
                             _de_ph.now_abs(_conn),
                             RELEASE_SEEN_MEMORY.format(
                                 lord=player.get("name") or "the lord",
                                 room=_release_room_name(room)))
            break
        before = {m["cid"] for m in now_here}

    if tail:
        lines_after = [tail]
    else:
        lines_after = []

    # d. THE FILL, pro-rated.
    love, stress, clears = release_fill_for(elapsed)
    end_min = _de_ph.now_abs(_conn)
    if love or stress:
        try:
            from db import needs as _needs_ph
            if love:
                _needs_ph.fill(_conn, player["id"], end_min,
                               why="an hour to yourself", love=love)
        except Exception as exc:
            print(f"[needs] private-hour love skipped: {exc}")
        try:
            from db import affect as _aff_ph
            if stress:
                _aff_ph.feel(_conn, player["id"], stress=stress,
                             moods=getattr(M, "character_moods", None),
                             locations=getattr(M, "character_locations", None),
                             now_min=end_min, why="an hour to yourself",
                             tag="deed/release")
        except Exception as exc:
            print(f"[needs] private-hour ease skipped: {exc}")
        try:
            _conn.execute("MATCH (c:Character {id: $cid}) "
                          "SET c.last_intimacy_min = $now",
                          {"cid": player["id"], "now": int(end_min)})
        except Exception as exc:
            print(f"[needs] private-hour stamp skipped: {exc}")
    if clears:
        try:
            from db import temp_traits_engine as _tte_ph
            _tte_ph.remove_temp_trait(_conn, player["id"], "Frustrated")
        except Exception as exc:
            print(f"[needs] private-hour trait skipped: {exc}")
    print(f"[needs] the lord's private hour: {elapsed}/{RELEASE_MINUTES} min, "
          f"love +{love}")

    whole = lines + [narrative] + lines_after
    return {"narrative": " ".join(p for p in whole if p),
            "tick": tick, "events": events, "elapsed": elapsed}
