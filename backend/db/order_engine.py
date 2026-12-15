"""
Standing orders — the lord's spoken word outlasts the parley.

"Leave this room for an hour" / "meet me in the solar" used to die with
the conversation: the NPC said "as you wish, m'lord", walked out, and the
very next castle pass stood them straight back at their scheduled post —
back in three minutes. An ACCEPTED order is now a record
(GameState.orders_state, the pastime_state pattern), and every mover
consults it:

  * tick_engine._castle_pass — 'go' orders ride the override ladder
    BETWEEN drama and the valet shadow (the story still wins; duty
    yields to a direct command), cap-governed like the shadow. 'avoid'
    orders filter the schedule's target after the fact: whatever the
    rota says, their feet do not cross that door until the order runs
    out.
  * idle_engine's decide pump — an order-bound soul spends their idle
    turn KEEPING the order (no LLM call, no work/unwind override): the
    understudy line says so, and the castle pass owns their feet.

Orders come from the parley turn itself: the dialogue JSON carries an
optional 'order' key the model fills when its speech accepts a movement
command (see DLG_STATIC_SCHEMA rule 8c). One order per soul — a new one
replaces the old; expiry is lazy on read.

A STANDING ORDER, WHOEVER GAVE IT — INCLUDING YOURSELF
------------------------------------------------------
The record always carried `by`, the author. The intentions epic makes that
field mean something: a soul's own resolve is an order she gives herself,
written through `set_self_order` and marked `by == cid`.

That is the whole mechanism, and it is deliberately NOT a second ledger.
An override in this blob already re-asserts the room on EVERY castle pass
(schedule_model.castle_room_target returns it verbatim before it ever
consults the rota), which is exactly "be there and stay" — already shipped,
already playtested, already used as a safety net by errand_engine. What the
epic adds is a walk (idle_engine's goto lane, so the feet are honest rather
than teleported) and an author.

Two rules keep the two kinds apart:

  * A soul under SOMEONE ELSE'S order spends her idle turn keeping it, with
    no LLM call at all. A soul under HER OWN still gets her turn — she must
    be able to revise, renew or abandon the plan she is standing there to
    keep, or she is furniture for four hours.
  * The lord's word outranks her own: `set_self_order` refuses while a live
    order from another hand stands, and `give_order` (and the valet's page
    endpoints) clear a self-order outright.

A SOUL'S OWN AVOIDANCE (parley-first, 10-06)
--------------------------------------------
A soul who walks out on the lord with `withdraw` is AVOIDING him, and until
now nothing recorded it: self-orders were goto-only, so the castle pass and
the valet shadow marched her straight back into his room. `set_self_avoid`
writes it. It cannot live in the soul's own slot (`blob[cid]`) - that slot
holds the goto that keeps her where she walked to, and `_end_goto` clears it
whenever a walk fails - so it lives beside it under `avoid:<cid>`, in the same
record shape every reader already knows (`kind: 'avoid'`, `by == cid`), with
`owner` naming the soul. `orders_for_pass` is the one reader that needs to
know the difference.

THREAD SAFETY: this module owns a LEAF lock. Every load-mutate-save runs
under it and nothing else is acquired while it is held. The blob is a
read-modify-write on one GameState column, `tick_engine._conn` is a single
global shared by request threads and the background daemon, and
`_castle_pass` runs OUTSIDE idle_engine's pump lock — so a pass reading
orders genuinely races a parley turn writing one.
"""
import json
import re
import threading

MIN_MINUTES = 10
MAX_MINUTES = 480          # half a waking day; nobody is banished by chat
DEFAULT_MINUTES = 60       # "an hour", when the words named no span

# --- self-authored orders (the intentions epic) ---------------------------
SELF_MAX_MINUTES = 480     # a soul may give herself half a waking day
DEFAULT_SELF_MINUTES = 60  # an unmeasured resolve is an hour
DAILY_SELF_MIN = 240       # ...but no more than four hours of it in one day
ATTENDANT_MAX_DWELL = 30   # an attendant whose lord is awake keeps it short
MIN_SELF_ORDERS = 3        # the floor for MAX_SELF_ORDERS in a tiny household
QUEUE_DELAY_MIN = 30       # a busy keep makes a resolve wait, never drops it
# PLAYTEST SWITCH (user, 2026-10-17): the keep-wide cap on souls away on
# their own word at once. Off: every resolve walks at once, and only the
# per-soul limits restrain it (DAILY_SELF_MIN, ATTENDANT_MAX_DWELL). The cap
# was always 3 in play - no caller passed `household` until 2026-10-17 - and
# a queued word the player had just watched her decide read as broken.
CAP_SELF_ORDERS = False

SELF_AVOID_MINUTES = 60    # how long a soul keeps out of the room she withdrew from
_AVOID_PREFIX = "avoid:"   # blob key of a soul's own avoidance (see above)

# THE LEAF LOCK. Never acquire anything else while holding it.
_LOCK = threading.RLock()


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_order_engine"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD orders_state STRING DEFAULT ''")
        print("Added GameState.orders_state column.")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_order_engine"] = True


def _load(conn):
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.orders_state")
        raw = row[0] if row else ""
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def _save(conn, blob):
    try:
        conn.execute("MATCH (g:GameState) SET g.orders_state = $s",
                     {"s": json.dumps(blob) if blob else ""})
    except Exception:
        ensure_schema(conn)
        conn.execute("MATCH (g:GameState) SET g.orders_state = $s",
                     {"s": json.dumps(blob) if blob else ""})


def give_order(conn, cid, kind, room_id, room_name, minutes, now_min,
               by_cid=None, origin=""):
    """Record an accepted order. kind: 'avoid' (keep out of room) or
    'goto' (be there and stay). One order per soul — latest wins.

    `origin` names what kind of word it was when it was not the lord's or the
    council's: 'sent_out' (send_out.py — a noble sent a servant out of a
    private hour). Stored only when given; obedience_decision words the
    chronicle line off it."""
    if not cid or not room_id or kind not in ("avoid", "goto"):
        return None
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = DEFAULT_MINUTES
    minutes = max(MIN_MINUTES, min(MAX_MINUTES, minutes))
    # THE ORDER OUTRANKS THE QUEUE (scene queue, 2026-10-17): a soul waiting
    # for the keep's scene to free who is bidden anywhere by any hand but her
    # own is no longer waiting - what she meant to say is not resumed behind
    # the order. (Her OWN word is set_self_order, a different door.)
    if (by_cid or "") != cid:
        try:
            from db import idle_engine as _ie_q
            _ie_q.cancel_pending(cid, "an order was given")
        except Exception as exc:
            print(f"[order] queued-scene cancel skipped for {cid}: {exc}")
    ensure_schema(conn)
    with _LOCK:
        blob = _load(conn)
        rec = {"kind": kind, "room": room_id, "room_name": room_name or "",
               "until": int(now_min) + minutes, "since": int(now_min),
               "by": by_cid or ""}
        if origin:
            rec["origin"] = origin
        # The SAME word again (same kind, same room) never SHORTENS one that
        # still stands: the lord said "leave us" for an hour, a sister in the
        # talk echoed it with ten minutes, and the echo used to replace his
        # hour - Nesta Potter was back in the room ten minutes later.
        prev = blob.get(cid) or {}
        if (prev.get("kind") == kind and prev.get("room") == room_id
                and int(prev.get("until") or 0) > rec["until"]):
            rec["until"] = int(prev["until"])
            rec["by"] = prev.get("by") or rec["by"]
        blob[cid] = rec
        # An order from any other hand - the lord's, the council's - outranks
        # her private avoidance of a room (set_self_avoid): the filter would
        # otherwise turn her away from the very room she was just sent to.
        blob.pop(_AVOID_PREFIX + cid, None)
        _save(conn, blob)
    # ...and a GO order ends the attendant's respite from the valet shadow:
    # whoever bids her somewhere has summoned her (valet_engine.grant_respite).
    # An AVOID order is the opposite of a summons - it used to end the respite
    # too, so "leave us" handed her straight back to the shadow.
    # Only her OWN lord (or an unattributed order) calls her back: another
    # noble sending the lord's page somewhere does not undo his dismissal.
    if kind == "goto":
        try:
            from db import valet_engine as _ve
            _lord = _ve.serves_pairs(conn).get(cid)
            if not by_cid or not _lord or by_cid == _lord:
                _ve.end_respite(conn, cid)
        except Exception:
            pass
    return rec


def clear(conn, cid, *, keep_avoid=False):
    """Drop her standing order and (unless `keep_avoid`) her own room-
    avoidance. keep_avoid: the lord's spent word on leave (L504) ends only
    his order, not her private wish to keep out of a room."""
    with _LOCK:
        blob = _load(conn)
        dirty = False
        for key in ((cid,) if keep_avoid else (cid, _AVOID_PREFIX + cid)):
            if key in blob:
                del blob[key]
                dirty = True
        if dirty:
            _save(conn, blob)


def forget_player(conn, old_pid=None, new_pid=None):
    """Clear every order authored by the dead lord (`by == old_pid`) and any
    order or self-avoidance steering the heir (`new_pid`) or the dead man as
    an NPC."""
    if conn is None:
        return
    with _LOCK:
        blob = _load(conn)
        if not blob:
            return
        dirty = False
        for key, rec in list(blob.items()):
            rec = rec if isinstance(rec, dict) else {}
            drop = False
            if old_pid and (key == old_pid
                            or key == _AVOID_PREFIX + old_pid
                            or rec.get("by") == old_pid
                            or rec.get("owner") == old_pid):
                drop = True
            if new_pid and (key == new_pid
                            or key == _AVOID_PREFIX + new_pid
                            or rec.get("owner") == new_pid):
                drop = True
            if drop:
                blob.pop(key, None)
                dirty = True
        if dirty:
            _save(conn, blob)


def active_order(conn, cid, now_min):
    """This soul's standing order, or None. Expiry is lazy — an expired
    record is dropped on the next full-pass prune, not here (single-soul
    reads must stay write-free: the decide pump calls this a lot)."""
    rec = _load(conn).get(cid)
    if not rec:
        return None
    try:
        if int(rec.get("until") or 0) <= int(now_min):
            return None
    except (TypeError, ValueError):
        return None
    return rec


def _ripe(rec, now_min):
    """Is this record's span running YET? A queued self-order (one written
    while the keep already had its fill of wandering souls, or one meant for
    after the night) sits in the blob with `not_before` in the future: it is
    a real intention, it is simply not moving anyone yet."""
    nb = rec.get("not_before")
    if nb is None:
        return True
    try:
        return int(nb) <= int(now_min)
    except (TypeError, ValueError):
        return True


def orders_for_pass(conn, now_min, night=False):
    """({cid: room} for 'goto', {cid: room} for 'avoid') — live orders
    only; expired records are pruned and saved here, once per pass.

    `night` drops SELF-authored gotos from the override dict without
    deleting them: a soul's own resolve does not fight her bed, so the pass
    falls through to the rota's "a soul's own bed is always theirs at
    night" rule and the record resumes at dawn. A LORD'S word still stands
    through the night — being sent to keep a vigil is exactly the sort of
    thing a lord does.

    A record that has not ripened (`not_before` in the future) moves nobody
    and is NOT pruned; only `until` retires a record.
    """
    with _LOCK:
        blob = _load(conn)
        if not blob:
            return {}, {}
        goto, avoid, dead = {}, {}, []
        player_room = None
        for key, rec in blob.items():
            try:
                live = int(rec.get("until") or 0) > int(now_min)
            except (TypeError, ValueError):
                live = False
            if not live or not rec.get("room"):
                dead.append(key)
                continue
            if not _ripe(rec, now_min):
                continue          # a real intention, not yet in motion
            # A soul's own avoidance (set_self_avoid) is filed under
            # `avoid:<cid>`; `owner` is the soul it binds.
            cid = rec.get("owner") or key
            if night and (rec.get("by") or "") == cid \
                    and rec.get("kind") == "goto":
                # her own resolve yields to her own bed - a GOTO only: her
                # own avoid of his room holds at night, or a favourite who
                # withdrew is back in his bed at nightfall (L3993)
                continue
            if rec.get("while_player_in") and not night:
                # (at night her avoid holds wherever he stands: he walks up
                # to bed after she is placed - L3993)
                # She is keeping out of the room HE is in. Once he has walked
                # off, the room is hers again (her post may be in it) - the
                # record stays, dormant, in case he comes back before it ends.
                if player_room is None:
                    player_room = _player_room() or ""
                if player_room and player_room != rec["room"]:
                    continue
            (goto if rec.get("kind") == "goto" else avoid)[cid] = rec["room"]
        if dead:
            for cid in dead:
                del blob[cid]
            _save(conn, blob)
    return goto, avoid


def obedience_decision(ctx, rec):
    """The idle turn of a soul under orders: keep the order. Shaped like a
    _decide_understudy result; the castle pass owns their feet, so this
    only has to NOT wander off (brood carries no movement).

    Reached ONLY for someone else's order — a soul keeping her own word
    still gets a real turn (see idle_engine's pump), because she must be
    able to revise, renew or abandon it."""
    place = rec.get("room_name") or "where they were bidden"
    # Every room is named as a proper noun ("The Council Hall") and these
    # sentences put "the" in front of it: "in the The Council Hall" (the same
    # slip council_session.the() exists for).
    if place[:4].lower() == "the ":
        place = place[4:]
    # WHOSE WORD IT IS. A record with no author (`by` empty) is not the lord's:
    # council_session.summon writes the goto and clear_the_hall the avoid, and
    # the idle log used to credit both to him - "Morag of Merecombe keeps to
    # the lord's word - attending in the Council Hall" while the lord had said
    # the opposite in the room she was standing in (10-05 log). Fixed
    # narration/UI text, not a voice line.
    by_lord = bool(rec.get("by"))
    if rec.get("origin") == "sent_out":
        # A noble sent her out of a private hour (send_out.py): it is not the
        # lord's word she keeps. ORCHESTRATOR TEXT — placeholder, fixed
        # narration for the chronicle, not a voice line.
        doing = f"{ctx['name']} waits in the {place}, sent out for the hour."
    elif rec.get("kind") == "goto":
        if by_lord:
            doing = (f"{ctx['name']} keeps to the lord's word — attending "
                     f"in the {place}.")
        else:
            doing = (f"{ctx['name']} answers the summons to the council — "
                     f"attending in the {place}.")
    else:
        if by_lord:
            doing = (f"{ctx['name']} keeps to the lord's word — staying "
                     f"clear of the {place}.")
        else:
            doing = (f"{ctx['name']} waits out the sitting — staying "
                     f"clear of the {place}.")
    # `obedience` marks this as a kept order, not a chosen brood: the needs
    # ledger must not charge a soul ease and stress for standing where she
    # was bidden (the first live smoke did, five times over an afternoon).
    return {"intent": "brood", "target": None, "doing": doing,
            "opening": None, "note_to_self": None, "why": "under orders",
            "obedience": True, "again_min": 45}


# ---------------------------------------------------------------------------
# A soul's own word (the intentions epic)
# ---------------------------------------------------------------------------
# Everything below is ONE door: set_self_order. Nothing else in the codebase
# may write a self-authored record, because every refusal that keeps a castle
# standing lives inside it, and a refusal that can be routed around is not a
# law — it is a suggestion.


def _day_key(now_min):
    try:
        from db import drama_engine as _de
        return _de.date_of_abs(int(now_min)).isoformat()
    except Exception:
        return str(int(now_min) // 1440)


def self_order(conn, cid, now_min):
    """This soul's OWN standing word, or None. Write-free (the decide pump
    reads it every turn); ripeness is not checked — a queued resolve is
    still hers, and she should be told so."""
    rec = active_order(conn, cid, now_min)
    if rec and (rec.get("by") or "") == cid:
        return rec
    return None


def _role_headcount_guard(conn, cid, now_min):
    """True when pulling this soul off her post would leave her office
    UNMANNED this hour. Most castle offices have a headcount of one, so
    this is the difference between 'the cook slipped out' and 'nobody has
    cooked since Tuesday'."""
    try:
        from db import idle_engine as _ie
        from db.household_generator import role_key_of
        from db.roster import fort_roster
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": cid})
        key = role_key_of(list(row[0] or [])) if row else None
        if not key:
            return False          # no office to leave empty
        # ONLY WHILE THE OFFICE IS MANNED BY THE ROTA (2026-09-27). Most
        # offices have a headcount of one, so without this a sole cook, groom
        # or chambermaid could resolve nothing at any hour of any day — the
        # playtest refused four staffers' every word as last_at_the_post. Off
        # her shift (a meal, the evening, the night) nobody is short-handed.
        # (Matching the plan's ONE activity string was too strict: a steward's
        # rounds read "Inspecting the stores", not "At the ledgers". So: inside
        # the shift window, and not at a meal, a break, or abed. A guard's
        # window is the whole day, so off-watch ease counts as off too.)
        from db.schedule_model import (castle_activity, CASTLE_DAY,
                                       CASTLE_MEAL_HOURS, CASTLE_SECOND_SITTING)
        plan = CASTLE_DAY.get(key)
        if plan:
            hour = (int(now_min) % 1440) // 60
            _role, act = castle_activity(key, cid, _day_key(now_min), hour)
            off_acts = (set(CASTLE_MEAL_HOURS.values())
                        | set(CASTLE_SECOND_SITTING.values())
                        | {"Asleep", "Resting", "At the hearth",
                           "At ease in the yard"})
            if not (plan[0] <= hour < plan[1]) or act in off_acts:
                return False      # off shift: the post needs no one now
        loc = _one(conn,
                   "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l) "
                   "RETURN l.id", {"id": cid})
        fort_id = _ie.fort_of_room(conn, loc[0]) if loc else None
        if not fort_id:
            return False
        peers = 0
        for m in fort_roster(conn, fort_id, exclude_player=True):
            if m["id"] == cid:
                continue
            if role_key_of(list(m.get("roles") or [])) == key:
                peers += 1
        return peers == 0
    except Exception:
        return False              # the guard fails OPEN: freedom, not a stall


def _attendant_of_a_waking_lord(conn, cid, now_min):
    """Her lord is up and under this roof, and she is his hands."""
    try:
        from db import valet_engine as _ve
        pairs = _ve.serves_pairs(conn)
    except Exception:
        return False
    lord = None
    for attendant, master in (pairs or {}).items():
        if attendant == cid:
            lord = master
            break
    if not lord:
        return False
    try:
        from db import idle_engine as _ie
        hour = (int(now_min) % 1440) // 60
        return not _ie._is_asleep({"cid": lord, "role_key": None}, hour,
                                  _day_key(now_min))
    except Exception:
        return True               # cannot tell: keep the leash short


def set_self_order(conn, cid, room_id, room_name, minutes, now_min, *,
                   why="", origin="decided", not_before=None, held=False,
                   live_self_orders=None, household=None):
    """THE one door for a soul's own resolve.

    Returns the written record, or a REFUSAL STRING naming what stopped it.
    The refusal is not swallowed: §3.3 feeds it back into the next prompt,
    which is the only honest substitute for the consequence layer this epic
    deliberately does not build — a rule a soul can HEAR is one she can plan
    around, a silent one is indistinguishable from a bug.
    """
    if not cid or not room_id:
        return "no_such_place"
    if held:
        return "held"
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = DEFAULT_SELF_MINUTES
    minutes = max(MIN_MINUTES, min(SELF_MAX_MINUTES, minutes))
    now_min = int(now_min)
    ensure_schema(conn)

    # Sleep and physics outrank self-will — for a soul the SCHEDULE says is
    # abed. A resolve SPOKEN in a live conversation comes from a soul who is
    # plainly awake: the 2026-09-26 playtest refused Tofa's "I shall retire
    # to my chamber shortly" five times as `asleep` while she was talking,
    # at the very hour when going to bed is the sensible thing to resolve.
    # The static bedtime check stays for the idle actor's own decisions.
    if origin != "spoke":
        try:
            from db import idle_engine as _ie
            hour = (now_min % 1440) // 60
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                       {"id": cid})
            from db.household_generator import role_key_of
            rkey = role_key_of(list(row[0] or [])) if row else None
            if _ie._is_asleep({"cid": cid, "role_key": rkey}, hour,
                              _day_key(now_min)):
                return "asleep"
        except Exception:
            pass

    if _role_headcount_guard(conn, cid, now_min):
        return "last_at_the_post"

    day = _day_key(now_min)
    with _LOCK:
        blob = _load(conn)
        prior = blob.get(cid) or {}

        # The lord's word stands. Hers waits.
        if prior and (prior.get("by") or "") != cid:
            try:
                if int(prior.get("until") or 0) > now_min:
                    return "under_orders"
            except (TypeError, ValueError):
                pass

        # Four hours of self-direction a day, and no more. Carried on the
        # record itself so it survives the overwrite that replaces it.
        spent = 0
        if prior.get("day_key") == day:
            try:
                spent = int(prior.get("spent_today") or 0)
            except (TypeError, ValueError):
                spent = 0
        if spent >= DAILY_SELF_MIN:
            return "spent_today"
        minutes = min(minutes, DAILY_SELF_MIN - spent)

        # An attendant whose lord is awake keeps it short — she is not
        # refused her own mind, only her whole afternoon.
        if _attendant_of_a_waking_lord(conn, cid, now_min):
            minutes = min(minutes, ATTENDANT_MAX_DWELL)

        # A keep can only spare so many wandering souls at once. Over the
        # line the resolve is QUEUED, never dropped: the intention survives,
        # the feet wait their turn.
        cap = MIN_SELF_ORDERS
        try:
            cap = max(MIN_SELF_ORDERS, int(household or 0) // 8)
        except (TypeError, ValueError):
            pass
        if live_self_orders is None:
            live_self_orders = sum(
                1 for c, r in blob.items()
                if c != cid and (r.get("by") or "") == c
                and int(r.get("until") or 0) > now_min and _ripe(r, now_min))
        if (CAP_SELF_ORDERS and not_before is None
                and live_self_orders >= cap):
            not_before = now_min + QUEUE_DELAY_MIN

        start = int(not_before) if not_before is not None else now_min
        rec = {"kind": "goto", "room": room_id, "room_name": room_name or "",
               "since": now_min, "until": start + minutes,
               "by": cid,
               "dwell": minutes,
               "arrived_min": None,
               "not_before": (int(not_before)
                              if not_before is not None else None),
               "origin": origin or "decided",
               "why": (why or "")[:60],
               "day_key": day,
               "spent_today": spent + minutes}
        blob[cid] = rec
        _save(conn, blob)
    return rec


def clear_self(conn, cid):
    """Drop this soul's OWN word. Never touches a lord's order — 'as you
    were' is the lord's to say, and a page told to wait does not get to
    un-tell herself."""
    with _LOCK:
        blob = _load(conn)
        rec = blob.get(cid)
        if rec and (rec.get("by") or "") == cid:
            del blob[cid]
            _save(conn, blob)
            return True
    return False


def _player_room():
    """The room the lord stands in right now (None when it cannot be told)."""
    try:
        import move_engine
        pid = move_engine.player_id()
        return move_engine._get_locations().get(pid) if pid else None
    except Exception:
        return None


def in_players_parley(cid):
    """THE ONE TEST for "is this soul standing in the PLAYER's open parley".

    Main's `active_parley_members` - the set `_admit_to_parley` fills and
    `_clear_parley_state` empties, and the same one tick_engine's `in_parley`
    skip, idle_engine._parley_members and parley_session.player_parley_busy
    all read. THE PLAYER'S PARLEY TAKES PRIORITY OVER SCHEDULE (user, 10-06):
    anything that moves a soul on the strength of a calendar, a rota or a
    summons from nobody in particular asks this first. The lord's OWN live
    command inside the talk does not - that is him, not the schedule.
    Headless (no live main): False."""
    if not cid:
        return False
    try:
        import mainref
        m = mainref.live_main()
        if m is None:
            return False
        return cid in set(getattr(m, "active_parley_members", None) or ())
    except Exception:
        return False


def set_self_avoid(conn, cid, room_id, room_name, minutes, now_min, *,
                   why="withdrew", while_player_in=True):
    """A soul's OWN avoidance of a room - she walked out on the lord with
    `withdraw` and does not mean to be put back in front of him.

    Written beside her goto slot, not over it (see the module note). `by` is
    her own cid, so the record reads as hers everywhere a self-authored order
    does. With `while_player_in` (the default) it bites only while the lord is
    actually standing in that room: a room is not barred to her for an hour
    because he once stood in it.

    The lord's word stands: refused (returns a reason string) while a live
    order from another hand is on her slot - an avoid filter would otherwise
    override the very room he, or the council, sent her to.
    """
    if not cid or not room_id:
        return "no_such_place"
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        minutes = SELF_AVOID_MINUTES
    minutes = max(MIN_MINUTES, min(SELF_MAX_MINUTES, minutes))
    now_min = int(now_min)
    ensure_schema(conn)
    with _LOCK:
        blob = _load(conn)
        prior = blob.get(cid) or {}
        if prior and (prior.get("by") or "") != cid:
            try:
                if int(prior.get("until") or 0) > now_min:
                    return "under_orders"
            except (TypeError, ValueError):
                pass
        rec = {"kind": "avoid", "room": room_id, "room_name": room_name or "",
               "since": now_min, "until": now_min + minutes,
               "by": cid, "owner": cid, "origin": "withdrew",
               "why": (why or "")[:60],
               "while_player_in": bool(while_player_in)}
        blob[_AVOID_PREFIX + cid] = rec
        _save(conn, blob)
    return rec


def clear_self_avoid(conn, cid):
    """Drop this soul's OWN avoidance - the lord rang for her."""
    with _LOCK:
        blob = _load(conn)
        if _AVOID_PREFIX + cid in blob:
            del blob[_AVOID_PREFIX + cid]
            _save(conn, blob)
            return True
    return False


def self_avoid(conn, cid, now_min):
    """This soul's own live avoidance, or None. Write-free."""
    rec = _load(conn).get(_AVOID_PREFIX + cid)
    if not rec:
        return None
    try:
        if int(rec.get("until") or 0) <= int(now_min):
            return None
    except (TypeError, ValueError):
        return None
    return rec


def note_own_departure(conn, cid, room_id, room_name, now_min, *,
                       withdrew=False):
    """A soul has left the lord's presence of her OWN will (not sent, not on
    an errand): remember it so the world does not undo it by the next pass.

      * an ATTENDANT of the lord's gets a respite from the valet shadow
        (valet_engine.grant_respite) - the shadow stands her at his elbow on
        every pass, which is how Nesta Potter was back by the map table
        fifteen minutes after she had walked out of it;
      * a soul who WITHDREW (avoidance, not merely an errand elsewhere) also
        keeps out of the room he stands in for SELF_AVOID_MINUTES
        (set_self_avoid), so the castle pass does not route her back in.

    Returns {"respite": bool, "avoid": bool} - what was actually recorded."""
    out = {"respite": False, "avoid": False}
    try:
        from db import valet_engine as _ve
        out["respite"] = bool(_ve.grant_respite(conn, cid, now_min))
    except Exception as exc:
        print(f"[order] respite skipped for {cid}: {exc}")
    if withdrew and room_id:
        try:
            got = set_self_avoid(conn, cid, room_id, room_name,
                                 SELF_AVOID_MINUTES, now_min)
            out["avoid"] = isinstance(got, dict)
        except Exception as exc:
            print(f"[order] self-avoid skipped for {cid}: {exc}")
    return out


def mark_arrived(conn, cid, now_min):
    """Her feet got there. The dwell is measured from THIS moment, not from
    the moment she resolved — a soul who meant to sit an hour in the gallery
    should get her hour in the gallery, not an hour minus the walk.

    `until` only ever grows here: it is the ledger's hard outer bound and a
    walk must never shorten a lord's overlapping span."""
    with _LOCK:
        blob = _load(conn)
        rec = blob.get(cid)
        if not rec or (rec.get("by") or "") != cid:
            return None
        if rec.get("arrived_min") is not None:
            return rec            # idempotent: a lane may report twice
        try:
            dwell = int(rec.get("dwell") or DEFAULT_SELF_MINUTES)
        except (TypeError, ValueError):
            dwell = DEFAULT_SELF_MINUTES
        rec["arrived_min"] = int(now_min)
        rec["until"] = max(int(rec.get("until") or 0), int(now_min) + dwell)
        blob[cid] = rec
        _save(conn, blob)
        return rec


def activity_line(conn, cid, now_min=None):
    """What this soul is TRULY doing, when a standing order has taken her
    off the rota — or None when the rota still speaks for her.

    Without this the world lies about her twice over: /api/room hands the
    client her scheduled duty (so a cook biding in the chapel mimes turning
    a spit), and the dialogue prompt states that duty to whoever is talking
    to her. Both read this first."""
    try:
        blob = _load(conn)
        rec = blob.get(cid)
        if not rec or rec.get("kind") != "goto":
            return None
        if now_min is not None:
            if int(rec.get("until") or 0) <= int(now_min):
                return None
            if not _ripe(rec, now_min):
                return None
        place = rec.get("room_name") or "elsewhere"
        if (rec.get("by") or "") == cid:
            return f"Biding in the {place}"
        return f"Attending in the {place}, as bidden"
    except Exception:
        return None


def duty_defiance_events(conn, since_min=0):
    """D1'S HOOK, AND NOTHING MORE.

    Every soul who has set her own word AGAINST her duty, derived at query
    time from records that already exist — there is no stored copy of a
    thing the rota recomputes every pass. A consequence epic will read this
    to decide who the steward notices. NOTHING IN THE BACKEND READS IT YET,
    and the probe asserts exactly that."""
    out = []
    try:
        for cid, rec in (_load(conn) or {}).items():
            if (rec.get("by") or "") != cid:
                continue
            if rec.get("origin") != "skip_duty":
                continue
            if int(rec.get("since") or 0) < int(since_min):
                continue
            out.append({"cid": cid, "since": rec.get("since"),
                        "until": rec.get("until"), "room": rec.get("room"),
                        "why": rec.get("why") or ""})
    except Exception:
        return []
    return out


# "Elfgifu's lodgings", "the steward's chamber", "my solar" — a place named
# by its OCCUPANT or by relation to the speaker, the way people actually talk.
# Resolved to where that person sleeps or owns; a servant knows the rooms of
# the house they work in.
_POSSESSIVE = re.compile(
    r"^(?:the\s+)?(.+?)(?:'s|s')\s+"
    r"(?:lodgings?|chambers?|quarters?|rooms?|bed-?chamber|solar|bower)$")
_MY_POSSESSIVE = re.compile(
    r"^(?:my|our)\s+(?:lodgings?|chambers?|quarters?|rooms?|bed-?chamber|solar|bower)$")
_YOUR_POSSESSIVE = re.compile(
    r"^(?:your|thy)\s+(?:lodgings?|chambers?|quarters?|rooms?|bed-?chamber|solar|bower)$")


def _room_of_person(conn, owner, fort_id):
    """The fort room where the named soul sleeps or owns -> (room_id, room_name),
    or (None, None). Fuzzy on the name — spoken orders carry misspellings
    ('Elfgihu' for Elfgifu), and honorifics are not names."""
    sleepers = []
    try:
        res = conn.execute(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
            "(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
            "WHERE r.type = 'Room' AND coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.name, r.id, r.name", {"f": fort_id})
        while res.has_next():
            sleepers.append(res.get_next())
    except Exception:
        return None, None
    want = owner.strip().lower()
    try:
        from db.name_knowledge import _HONORIFICS
    except Exception:
        _HONORIFICS = set()
    if all(t in _HONORIFICS for t in want.split()):
        return None, None  # "the Lady's chamber" names nobody — which lady?
    fuzz_pool = {}
    for cname, rid, rname in sleepers:
        cl = (cname or "").lower()
        if not cl:
            continue
        if cl == want or want in cl:
            return rid, rname
        for tok in cl.split():
            if len(tok) >= 3:
                fuzz_pool.setdefault(tok, (rid, rname))
    try:
        import difflib
        pool = {t: v for t, v in fuzz_pool.items() if t not in _HONORIFICS}
        hit = difflib.get_close_matches(want, list(pool), n=1, cutoff=0.75)
        if hit:
            return pool[hit[0]]
    except Exception:
        pass

    # Fallback to rooms named after the soul (e.g. "Ketil's Solar")
    try:
        res_rn = conn.execute(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN DISTINCT r.id, r.name", {"f": fort_id})
        while res_rn.has_next():
            _rid, _rname = res_rn.get_next()
            _rlow = (_rname or "").lower()
            if want in _rlow and any(w in _rlow for w in ("solar", "chamber", "lodging", "room", "bower")):
                return _rid, _rname
    except Exception:
        pass
    return None, None


def resolve_person(conn, spoken, fort_id, speaker_cid=None):
    """A person the model named -> (cid, name), fuzzy the same way
    _room_of_person is ('Jorunn', 'the seamstress Jorunn', a misspelled
    given name). Fort souls only — you cannot send for someone who is
    not of this keep. Bare honorifics name nobody."""
    want = (spoken or "").strip().lower().strip(".")
    if not want or not fort_id:
        return None, None
    try:
        from db.name_knowledge import _HONORIFICS
    except Exception:
        _HONORIFICS = set()
    if all(t in _HONORIFICS for t in want.split()):
        return None, None
    # A PRONOUN NAMES NOBODY. "Fetch her", "bring him to me" carry no name at
    # all — the referent lives in the conversation, not in this lookup.
    if want in ("he", "she", "it", "they", "them", "him", "her", "us", "me",
                "you", "someone", "anyone", "somebody"):
        return None, None

    # Kinship resolution: if speaker_cid is supplied and kinship terms are in want ("my sister, Sarra")
    kin_terms = {"sister", "brother", "sibling", "father", "mother", "parent",
                 "daughter", "son", "child", "wife", "husband", "spouse"}
    found_kin_terms = {t for t in kin_terms if re.search(rf"\b{t}\b", want)}
    if speaker_cid and found_kin_terms:
        try:
            from db.death_narrative import _kin_of
            kin_list = _kin_of(conn, speaker_cid)
            # Find kin matching the specific relationship and name
            kin_matches = []
            for rel, k_cid, k_gender in kin_list:
                # Get full character details
                k_row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles", {"id": k_cid})
                if not k_row:
                    continue
                k_name = k_row[0] or ""
                kn_lower = k_name.lower()
                rel_word = ""
                if rel == "sibling":
                    rel_word = "sister" if k_gender == "Female" else "brother"
                elif rel == "parent":
                    rel_word = "father" if k_gender == "Male" else "mother"
                elif rel == "child":
                    rel_word = "son" if k_gender == "Male" else "daughter"
                elif rel == "spouse":
                    rel_word = "husband" if k_gender == "Male" else "wife"

                if rel_word in found_kin_terms or rel in found_kin_terms:
                    # Match given name if present in want
                    name_tokens = [tok for tok in kn_lower.split() if len(tok) >= 3 and tok not in _HONORIFICS]
                    if any(re.search(rf"\b{re.escape(tok)}\b", want) for tok in name_tokens) or not any(t not in kin_terms and t not in _HONORIFICS and t not in ("my", "our", "the") for t in want.split()):
                        kin_matches.append((k_cid, k_name))

            if len(kin_matches) == 1:
                return kin_matches[0]
        except Exception as kex:
            print(f"[order_engine] Kinship resolution skipped: {kex}")

    souls = []
    try:
        for q in ("MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
                  "(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN DISTINCT c.id, c.name, c.roles",
                  "MATCH (c:Character)-[:LOCATED_IN]->"
                  "(f:LocationNode {id: $f}) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN DISTINCT c.id, c.name, c.roles",
                  "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
                  "(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN DISTINCT c.id, c.name, c.roles"):
            res = conn.execute(q, {"f": fort_id})
            while res.has_next():
                souls.append(res.get_next())
    except Exception:
        return None, None
    # Dedupe, keeping the first sighting of each soul.
    _seen_ids, _uniq = set(), []
    for _row in souls:
        if _row[0] in _seen_ids:
            continue
        _seen_ids.add(_row[0])
        _uniq.append(_row)
    souls = _uniq
    fuzz_pool = {}
    by_office = {}
    exact_name_matches = []
    # What the SPEAKER said, tokenised once. This is a property of the words,
    # not of any candidate, and it is read again after the loop — computed
    # per-soul it would be whatever the last iteration happened to leave
    # behind, which is the exact shape of bug this lane just spent a day on.
    want_toks = [tok for tok in want.split()
                 if len(tok) >= 3 and tok not in _HONORIFICS
                 and tok not in kin_terms and tok not in ("my", "our", "the")]
    from db import lieges as _lieges
    _tiers = _lieges.top_tiers_of(conn, [_s[0] for _s in souls])
    for cid, cname, croles in souls:
        cl = (cname or "").lower()
        try:
            from db.masked_presence import station_role as _sr
            _office = (_sr(croles or [], title_tier=_tiers.get(cid)) or "").strip().lower()
            if _office:
                by_office.setdefault(_office, (cid, cname))
        except Exception:
            pass
        if not cl or (len(cl) == 36 and cl.count("-") == 4):
            continue  # a UUID placeholder answers to no spoken name

        # Extract given name tokens
        name_toks = [tok for tok in cl.split() if len(tok) >= 3 and tok not in _HONORIFICS]

        # HOW WELL, NOT WHETHER.
        #
        # This was `any(...)`: ONE token hitting anywhere qualified a soul
        # exactly as much as one matching every token, and `cl == want` was
        # OR'd into the same boolean so a perfect full-name match did not
        # outrank a bare given-name hit. With two Eadrics under one roof,
        # "Duke Eadric de Valerius" — fully specified, unambiguous to any
        # human ear — matched both on "eadric", tied, and resolved to NOBODY.
        # The surname that settles it was computed on the line above and
        # thrown away.
        #
        # Score instead: one point per want-token found, a point for carrying
        # every token the speaker said, and a decisive bonus for the whole
        # name matching outright. The best score wins; the picker is for a
        # genuine TIE at the top, which is what "two Sarras" actually is.
        _hits = sum(1 for wt in want_toks
                    if re.search(rf"\b{re.escape(wt)}\b", cl))
        if _hits or cl == want:
            _score = _hits
            if want_toks and _hits == len(want_toks):
                _score += 1          # said every word, and every word landed
            if cl == want:
                _score += 3          # the whole name, exactly
            else:
                # Honorific-blind equality: "Duke Eadric de Valerius" IS
                # "Eadric de Valerius" to everyone but a herald.
                _bare = " ".join(t for t in want.split()
                                 if t not in _HONORIFICS)
                if _bare and _bare == " ".join(
                        t for t in cl.split() if t not in _HONORIFICS):
                    _score += 3
            exact_name_matches.append((_score, cid, cname))

        for tok in name_toks:
            fuzz_pool.setdefault(tok, (cid, cname))

    if exact_name_matches:
        _best = max(s for s, _c, _n in exact_name_matches)
        _top = [(c, n) for s, c, n in exact_name_matches if s == _best]
        # A NAME SAID IN FULL AND MATCHED IN PART IS NOT A MATCH.
        #
        # "Fetch Duke Eadric de Valerius" in a keep that holds no Valerius
        # used to bind to Eadric UNDERHILL — one token of two, unopposed, and
        # therefore "unambiguous". The speaker named a particular man; if this
        # house holds nobody by that name, the honest answer is that it holds
        # nobody ("I know no one of that name in this house", the plan note
        # the fetch lane already writes), never a different soul who happens
        # to share a given name.
        #
        # One token spoken is a different case: "fetch Eadric", one Eadric
        # here, is exactly what the speaker meant.
        if len(want_toks) > 1 and _best < len(want_toks):
            print(f"[order_engine] '{want}' matches nobody fully here "
                  f"(best {_best}/{len(want_toks)}: "
                  f"{', '.join(n for _c, n in _top[:3])})")
            return None, None
        if len(_top) == 1:
            return _top[0]
        # A real tie: two souls the spoken words cannot tell apart. Naming
        # one of them would be a coin-flip dressed as an answer — the picker
        # asks instead.
        print(f"[order_engine] Ambiguous spoken name '{want}': "
              f"{len(_top)} candidates tied at {_best} "
              f"({', '.join(n for _c, n in _top[:4])})")
        return None, None

    # Offices, after exact/substring name hits but before fuzzy given names:
    # "the steward" should find the steward, not a maid called Stewarda.
    #
    # Honorific tokens are stripped FIRST and an empty remainder bails out:
    # without that, "my lady" survived the bare-honorific guard at the top of
    # this function (because "my" is not itself an honorific), reduced to
    # "lady", and then substring-matched any office with "lady" in it — so
    # "fetch my lady" sent a page after somebody at random.
    _want_office = " ".join(
        t for t in want.replace(",", " ").split()
        if t not in _HONORIFICS and t not in ("the", "my", "our", "your"))
    if len(_want_office) < 4:
        return None, None
    if _want_office in by_office:
        return by_office[_want_office]
    # Whole-token containment only — "steward" matches "Steward" and "Lord
    # Steward", but a four-letter fragment can no longer claim an office it
    # merely appears inside.
    _want_toks = set(_want_office.split())
    for _office, _hit in by_office.items():
        _off_toks = set(_office.split())
        if _off_toks and (_want_toks <= _off_toks or _off_toks <= _want_toks):
            return _hit

    try:
        import difflib
        hit = difflib.get_close_matches(want.removeprefix("the ").strip(),
                                        list(fuzz_pool), n=1, cutoff=0.75)
        if hit:
            return fuzz_pool[hit[0]]
        # The office pool gets the same courtesy for a misspelling.
        hit = difflib.get_close_matches(_want_office, list(by_office),
                                        n=1, cutoff=0.8)
        if hit:
            return by_office[hit[0]]
    except Exception:
        pass
    return None, None


def _nearest_place(conn, candidates, current_room):
    """When several rooms match the spoken name at the same precedence tier,
    choose the one nearest to the speaker by door-graph distance.
    Unreachable rooms come back UNREACHABLE and lose to every reachable one."""
    if not candidates:
        return None, None
    if len(candidates) == 1 or not current_room:
        return candidates[0]
    try:
        from db import idle_engine as _ie
        return min(candidates,
                   key=lambda c: _ie._hops(conn, current_room, c[0]))
    except Exception:
        return candidates[0]


def resolve_place(conn, spoken, current_room, fort_id, speaker_cid=None, menu=None):
    """A place the model named -> (room_id, room_name). 'this room' /
    'here' / empty means the room the speaker stands in; \"X's lodgings\"
    or \"my solar\" means the room of that person; otherwise matching
    first against the OFFERED menu (if provided) and then the fort's rooms —
    exact, then substring, then close-spelling match with nearest-first
    distance tie-breaking."""
    text = (spoken or "").strip().lower().strip(".")
    if text in ("", "here", "this room", "the room", "this place"):
        if not current_room:
            return None, None
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                   {"id": current_room})
        return current_room, (row[0] if row else "")
    if text in ("outside", "without", "without the door", "outside the door", "out"):
        if not current_room:
            return None, None
        try:
            from db import sneak_state
            neigh = sorted(sneak_state._adjacent_rooms(conn, current_room) or [])
        except Exception:
            neigh = []
        if neigh:
            row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                       {"id": neigh[0]})
            return neigh[0], (row[0] if row else "") or "without the door"
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                   {"id": current_room})
        return current_room, (row[0] if row else "") or "without the door"
    if not fort_id:
        return None, None

    # First-person possessive: "my solar", "my chamber", "my room"
    if _MY_POSSESSIVE.match(text):
        if menu:
            for d in menu:
                dn = (d.get("name") if isinstance(d, dict) else d[1]) or ""
                dlow = dn.lower()
                if "solar" in text and "solar" in dlow:
                    return (d["id"] if isinstance(d, dict) else d[0]), dn
                if any(w in text for w in ("chamber", "room", "lodging", "quarter")) and any(w in dlow for w in ("chamber", "room", "lodging", "quarter", "bedchamber")):
                    return (d["id"] if isinstance(d, dict) else d[0]), dn

        _tgt_cid = speaker_cid
        if not _tgt_cid:
            p_row = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id LIMIT 1")
            _tgt_cid = p_row[0] if p_row else None
        if _tgt_cid:
            if "solar" in text:
                sol_row = _one(
                    conn,
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(r:LocationNode) "
                    "WHERE r.type = 'Room' AND r.name =~ '.*[Ss]olar.*' "
                    "RETURN r.id, r.name LIMIT 1", {"f": fort_id})
                if sol_row and sol_row[0]:
                    return sol_row[0], sol_row[1]
            bed_row = _one(
                conn,
                "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode) "
                "RETURN r.id, r.name LIMIT 1", {"cid": _tgt_cid})
            if bed_row and bed_row[0]:
                return bed_row[0], bed_row[1]

    # Third-person possessive: "Elfgifu's lodgings", "Ketil's Solar"
    pm = _POSSESSIVE.match(text)
    if pm:
        rid_p, rname_p = _room_of_person(conn, pm.group(1), fort_id)
        if rid_p:
            return rid_p, rname_p

    # MENU-FIRST RESOLUTION:
    # A room never offered should not beat one that was. If the soul was shown
    # a vocabulary (_destinations_for), match against that menu first before
    # scanning the whole keep.
    norm = text.removeprefix("the ").strip()
    if menu:
        menu_items = []
        for d in menu:
            if isinstance(d, dict):
                menu_items.append((d.get("id"), d.get("name") or ""))
            elif isinstance(d, (list, tuple)) and len(d) >= 2:
                menu_items.append((d[0], d[1]))
        m_exact = []
        m_sub = []
        for rid, rname in menu_items:
            rl = (rname or "").lower()
            if not rl:
                continue
            if rl == text or rl == norm:
                m_exact.append((rid, rname))
            elif norm and (norm in rl or rl in norm):
                m_sub.append((rid, rname))
        if m_exact:
            return _nearest_place(conn, m_exact, current_room)
        if m_sub:
            return _nearest_place(conn, m_sub, current_room)

    rooms = []
    try:
        res = conn.execute(
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->"
            "(r:LocationNode) WHERE r.type = 'Room' "
            "RETURN DISTINCT r.id, r.name", {"f": fort_id})
        while res.has_next():
            rooms.append(res.get_next())
    except Exception:
        return None, None

    # NEAREST-FIRST TIE BREAKING.
    #
    # A keep has garderobes on several floors. When the lord asked his page to
    # take him to "the Garderobe", resolve_place returned the very first row
    # Kuzu yielded — arbitrary insertion order. The page led him up three
    # flights of stairs when a garderobe sat on his own floor.
    #
    # Match in precedence tiers (exact name -> normalised name -> substring ->
    # fuzzy), collecting ALL candidates in the winning tier and picking the
    # nearest to current_room by door-graph hops. Proximity breaks ties within
    # a tier without promoting a weak substring hit over an exact match.
    exact_matches = []
    sub_matches = []
    for rid, rname in rooms:
        rl = (rname or "").lower()
        if not rl:
            continue
        if rl == text or rl == norm:
            exact_matches.append((rid, rname))
        elif norm and (norm in rl or rl in norm):
            sub_matches.append((rid, rname))

    if exact_matches:
        return _nearest_place(conn, exact_matches, current_room)
    if sub_matches:
        return _nearest_place(conn, sub_matches, current_room)

    try:
        import difflib
        by_low = {}
        for ri, rn in rooms:
            if rn:
                by_low.setdefault(rn.lower(), []).append((ri, rn))
        hit = difflib.get_close_matches(norm, list(by_low), n=1, cutoff=0.8)
        if hit:
            return _nearest_place(conn, by_low[hit[0]], current_room)
    except Exception:
        pass
    return None, None
