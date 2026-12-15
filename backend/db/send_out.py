"""Sending out — attendants and servants leave a private hour, and the ones
who stay may see it (plan: idle_prompt_v2.md, "Sending out", bug 9).

Seen in the 10-05 playtest: a date in a dark chamber with the lady's handmaid
standing in it. A noble's own people do not stay for the private hour; they
are SENT OUT, and what they know of it is only that they were sent.

Three lanes call `send_out` (a courtship DATE opening, a PROPOSITION scene
opening, a soul's own PRIVATE HOUR), and the fourth thing here, `witnesses`,
is the private hour's other half: whoever is still awake in the room when it
begins rolls to SEE it.

WHO CAN SEND WHOM (every test is the engine's own source, none new)
-------------------------------------------------------------------
(Who is whose - the attendant, the household servant and "never a noble" -
is `commands`: ONE pure rule, shared with the idle prompt's person lines so
"yours to command" there and who actually leaves here can never disagree.
The remaining NEVERs are `_send_out`'s own situational skips.)
  * a commander's ATTENDANT — the noble attendant law, `c.serves_cid`, read
    through `valet_engine.serves_pairs` (the one map: page for a lord,
    handmaid for a lady). Only her OWN commander sends her: an attendant
    bound to somebody else stays.
  * a HOUSEHOLD SERVANT of the fort — when the commander is noble and of the
    fort's household (housed under its roof: `roster.fort_roster`), a soul of
    that household whose catalogued role (`household_generator.ROLE_CATALOG`
    rank) is a servant's — 'low' or 'skilled' — and who is not bound to
    another noble.
  * NEVER the player; never a noble; never a soul the LORD (or the council)
    has put under a standing order to be where she is
    (`order_engine.active_order`, a live 'goto' from another hand); never a
    soul asleep by the schedule oracle (`idle_engine._is_asleep`); never a
    soul whose feet or tongue another engine holds (a parley, a live scene,
    a hunt, a tail, a lead, a pose, an errand, a walk of her own).

WHAT HAPPENS TO A SOUL SENT OUT
-------------------------------
She walks out through the existing goto machinery (`idle_engine._begin_goto`)
to the first neighbouring room (the door graph, no locked or barred door),
and she takes that one step AT ONCE, the way `depart_after_parley` does: the
scene opens a moment later and reads the room's other ears from `locations`,
so a maid still standing in the doorway is a maid who heard it. The goto ends
on the spot; what keeps her outside is a standing order from her commander
(`order_engine.give_order`, origin 'sent_out'), which the castle pass honours
every pass and the idle pump keeps with no LLM turn, plus her note's
`next_after`. Each gets a first-person memory: whom her master was left alone
with, where, and that she was sent. She does not know what happened.

THE SIGHT ROLL
--------------
`sight_chance` reads the room's light level (`sneak_state.room_level_for`,
which is `light_state.room_light`) and takes the table's own number
(`sneak_state.SIGHT_BY_LEVEL`) as the odds. NOT `sneak_state.sight_chance`:
its base (0.08 a bucket, 0.22 at a door) is a SNEAKER's chance of being
spotted, and a soul who does this in a room with someone awake in it is not
hiding. The roll is deterministic (`drama_engine.h01`), like every dice roll
in the engine, and a sleeper never sees.
"""
import re

# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# What a soul who was sent out remembers (first person, plain). {master} is
# the commander's name, {place} the room with its article, {other} whom the
# commander was left alone with.
SENT_OUT_MEMORY = ("{master} sent {name} out of {place} and was left alone "
                   "there with {other}.")
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# ...when the commander was left alone by herself (a private hour).
SENT_OUT_MEMORY_ALONE = "{master} sent {name} out of {place} and was left alone there."
# ORCHESTRATOR TEXT (reviewed 2026-10-06; named in the house's word, TELL IT STRAIGHT).
# What a witness remembers of a private hour she saw (first person).
WITNESS_MEMORY = "{witness} saw {name} pleasuring themselves in {place}."
# ORCHESTRATOR TEXT (reviewed 2026-10-06).
# What the soul remembers of having been seen at it (first person).
SEEN_MEMORY = "{seers} saw {name} pleasuring themselves in {place}."
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# The chronicle's line for a private hour, naming the room it was taken in.
PRIVATE_HOUR_DOING = "{name} takes a private hour in {place}."
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# ...and for the walk to the place she named first.
PRIVATE_HOUR_WALK_DOING = "{name} goes to {place} to be private for an hour."
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# What she remembers of the walk, once it has ended there.
PRIVATE_HOUR_ARRIVAL_MEMORY = "{name} went to {place} and took a private hour."
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# The why of the mood her private hour gives her (affect.feel's `why`).
PRIVATE_HOUR_FEEL_WHY = "took a private hour in {place}"
# ORCHESTRATOR TEXT — placeholder, the orchestrator rewords.
# The feed line when the lord is standing in the room and watches a soul go.
WITHDRAWS_LINE = "{name} withdraws from {place}."

# How long a sent-out soul is held outside: the private hour (a date's scene
# and a private release both fit inside it).
SEND_OUT_MIN = 60

# Household ranks (household_generator.ROLE_CATALOG) that are SERVANTS: the
# rest are the family, the officers, the courtiers and the garrison.
SERVANT_RANKS = ("low", "skilled")

# THE ONE GATE THE ORCHESTRATOR MAY WANT: the plan sends out a noble's
# household servants from ANY room. A date or a private hour in the Great Hall
# at supper would then send the hall's servants out for an hour, and a date in
# the kitchen its cook. True restricts the HOUSEHOLD-SERVANT lane (never the
# attendants: they are the commander's own) to private rooms
# (door_locks.BARRED_KINDS), so servants in a public room stay and, being
# awake, may SEE (the sight roll). Orchestrator, 2026-10-06: True — a date in
# the hall must not empty the hall, nor a date in the kitchen send the cook out.
SERVANTS_ONLY_IN_PRIVATE_ROOMS = True

# When the room's light cannot be told: dim, the middle of the table.
SIGHT_UNKNOWN = 0.75


def the(place):
    """A room name with its article, for a sentence: "the Great Hall". Every
    room is named as a proper noun, so `The Council Hall` already wears one
    (kept, lower-cased: never "the The Council Hall" — council_session.the's
    slip), and a possessive name ("Angharad's Chamber") takes none."""
    place = str(place or "").strip() or "the room"
    if place[:4].lower() == "the ":
        return "the " + place[4:]
    if re.search(r"'s\s", place):
        return place
    return f"the {place}"


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _player_of(conn, player_id=None):
    """The player's cid: the caller's, else move_engine's, else the graph's."""
    if player_id:
        return player_id
    try:
        import move_engine
        pid = move_engine.player_id()
        if pid:
            return pid
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.id ORDER BY c.id LIMIT 1")
        return row[0] if row else None
    except Exception:
        return None


def _facts(conn, cids):
    """{cid: {"name", "roles", "noble", "dead"}} for everyone asked, one read."""
    ids = sorted({c for c in (cids or ()) if c})
    out = {}
    if not ids:
        return out
    res = conn.execute(
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, c.name, c.roles, coalesce(c.is_noble, false), "
        "coalesce(c.is_dead, false) ORDER BY c.id", {"ids": ids})
    while res.has_next():
        cid, name, roles, noble, dead = res.get_next()
        out[cid] = {"name": name or "someone", "roles": list(roles or []),
                    "noble": bool(noble), "dead": bool(dead)}
    return out


def _held_cids():
    """Everyone whose feet or tongue another engine holds right now — the
    same sets the castle pass skips, plus the player's parley and the live
    scene. Each source fails soft (an unreadable one holds nobody)."""
    held = set()
    try:
        from db import idle_engine as ie
        for fn in (ie._parley_members, ie.spoken_for_cids,
                   ie.active_searchers, ie.active_followers,
                   ie.active_leaders, ie.active_posers, ie.walking_cids):
            try:
                held |= set(fn() or ())
            except Exception:
                pass
    except Exception:
        pass
    try:
        from db import npc_scene
        sc = npc_scene.live()
        if sc:
            held |= set(npc_scene.member_cids(sc))
    except Exception:
        pass
    try:
        from db import errand_engine
        held |= set(errand_engine.active_actor_cids() or ())
    except Exception:
        pass
    return held


def commands(commander, other, *, other_serves, other_rank, other_noble,
             commander_noble, commander_housed, other_housed,
             servants_here=True):
    """THE ONE RULE for "is `other` YOURS TO COMMAND" (idle v2, 2026-10-06):
    (True, why) or (False, None). The sending-out mechanic (`_send_out`) asks
    it to pick whom to send out, and the idle prompt's person line asks it
    (db/snapshot_facts) to say "yours to command" - so what the model is told
    and what the world then does always agree. `why` is the person line's own
    word: "your attendant" or "a servant of your household".

    It is the RELATIONSHIP only. Whether she is awake, held by another engine,
    under the lord's standing order or has a door to step through are the
    mechanic's own situational skips (`_send_out`), not part of who is whose.

      * never a noble, whoever she serves, and never the player (the callers
        never ask about him);
      * an ATTENDANT (`other_serves`: the cid she is bound to, the noble
        attendant law, `valet_engine.serves_pairs`) is her OWN commander's and
        nobody else's - an attendant bound to somebody else is not yours;
      * a HOUSEHOLD SERVANT (an unbound soul housed under the fort's roof
        whose catalogued rank is `SERVANT_RANKS`) is any NOBLE commander's of
        the same household - but only where `servants_here` (a private room;
        `servants_leave_room`, `SERVANTS_ONLY_IN_PRIVATE_ROOMS`).

    Pure: every fact is a parameter, so the prompt side (which holds no
    connection here) and the mechanic call the very same code."""
    if other_noble or not other or other == commander:
        return False, None
    if other_serves:
        return ((True, "your attendant") if other_serves == commander
                else (False, None))
    if (other_rank in SERVANT_RANKS and other_housed and servants_here
            and commander_noble and commander_housed):
        return True, "a servant of your household"
    return False, None


def servants_leave_room(conn, room_id):
    """True when household servants in this room are sent out with their
    master: always, unless `SERVANTS_ONLY_IN_PRIVATE_ROOMS` limits it to the
    rooms the door law bars (`door_locks.BARRED_KINDS`). Unreadable = no."""
    if not SERVANTS_ONLY_IN_PRIVATE_ROOMS:
        return True
    try:
        from db import door_locks
        return _room_role(conn, room_id) in set(door_locks.BARRED_KINDS)
    except Exception:
        return False


def _under_a_standing_order(conn, cid, now_min):
    """True when someone else's live standing order puts this soul where she
    is (order_engine: a 'goto' whose author is not herself — the lord's word,
    the council's summons). Her OWN resolve does not count: her master's word
    outranks it."""
    try:
        from db import order_engine
        rec = order_engine.active_order(conn, cid, now_min)
    except Exception:
        return False
    return bool(rec and rec.get("kind") == "goto"
                and (rec.get("by") or "") != cid)


def _outdoor_exit(conn, cid, room_id):
    """(on-foot P1.2b, S2.3 / S3.10) Where a soul standing on an outdoor node
    (town/village street, castle grounds) withdraws to when leaving a talk or a
    PDA/nudity scene: her schedule's or home's Structure (as _street_home_sweep
    takes town folk home), else a linked outdoor place, else a Structure of
    this place. Never returns a Room via CONNECTS_TO, and never crosses to a
    remote settlement/keep."""
    from db import location_chain as _lc

    def _lift(nid):
        if not nid or nid == room_id:
            return None, None
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) "
                         "RETURN l.id, l.name, l.type", {"id": str(nid)})
        if not row:
            return None, None
        lid, lname, ltype = row[0], row[1] or "", row[2] or ""
        if ltype == "Room":
            srow = _one(conn,
                        "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                        "WHERE s.type = 'Structure' RETURN s.id, s.name "
                        "ORDER BY s.id LIMIT 1", {"r": lid})
            if not srow:
                return None, None
            lid, lname = srow[0], srow[1] or ""
        if not lid or lid == room_id:
            return None, None
        if not _lc.with_each_other(conn, lid, room_id):
            return None, None
        return lid, lname or lid

    try:
        from db.schedule_model import resolve_schedule
        sched = resolve_schedule(conn, cid) or {}
        nid = (sched.get("node") or {}).get("id")
        got = _lift(nid)
        if got[0]:
            return got
    except Exception:
        pass
    for q in (
        "MATCH (c:Character {id: $cid})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        "MATCH (c:Character {id: $cid}) RETURN c.home_id",
        "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
    ):
        try:
            r = _one(conn, q, {"cid": cid})
            got = _lift(r[0] if r else None)
            if got[0]:
                return got
        except Exception:
            pass
    try:
        from db import generate_on_demand as _god
        link = _god.castle_link(conn, room_id)
        if isinstance(link, dict):
            for k in ("town_id", "fort_id"):
                got = _lift(link.get(k))
                if got[0]:
                    return got
    except Exception:
        pass
    try:
        import json as _json_ex
        import scene_context as _sc_ex
        from db import deed_menu as _dm_ex
        sres = conn.execute(
            "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob "
            "ORDER BY s.id", {"p": room_id})
        first_ok = None
        while sres.has_next():
            sid, snm, sblob = sres.get_next()
            if not sid or sid == room_id:
                continue
            try:
                sb = _json_ex.loads(sblob) if isinstance(sblob, str) and sblob else {}
            except (TypeError, ValueError):
                sb = {}
            if not isinstance(sb, dict):
                sb = {}
            if str(sb.get("plot_state") or "").lower() in _dm_ex._NO_DOOR_PLOT_STATES:
                continue
            probe = f"{snm or ''} {sb.get('charter_subcategory') or ''}"
            if (_sc_ex.PUBLIC_BUILDING_RE.search(probe)
                    or _dm_ex._OUTDOOR_PUBLIC_EXTRA_RE.search(probe)):
                return sid, snm or sid
            if first_ok is None:
                first_ok = (sid, snm or sid)
        if first_ok is not None:
            return first_ok
    except Exception:
        pass
    try:
        pl_id = _lc.place_of_location(conn, room_id)
        if pl_id and pl_id != room_id:
            got = _lift(pl_id)
            if got[0]:
                return got
    except Exception:
        pass
    return None, None


def _exit_room(conn, cid, room_id, now_min, locations):
    """The first neighbouring room this soul may step into, by the door graph
    the engine walks (sneak_state's CONNECTS_TO adjacency): a room that is
    not somebody's private chamber first, then any other; never through a
    door the door law refuses her. Outdoors (deed_menu.place_of): withdraws to
    her home/schedule Structure or a place of this ground, never into a keep
    Room via CONNECTS_TO (on-foot P1.2b, S2.3 / S3.10). (room_id, name) or
    (None, None)."""
    try:
        from db import deed_menu as _dm_ex
        if _dm_ex.place_of(conn, room_id)["outdoor_node"]:
            return _outdoor_exit(conn, cid, room_id)
    except Exception:
        pass
    from db import idle_engine as ie
    from db import sneak_state
    try:
        from db import door_locks
        barred = set(getattr(door_locks, "BARRED_KINDS", ()) or ())
    except Exception:
        barred = set()
    cands = []
    for nb in sorted(sneak_state._adjacent_rooms(conn, room_id) or ()):
        if not nb or nb == room_id:
            continue
        if ie._first_step(conn, room_id, nb) != nb:
            continue
        if not ie._door_allows(conn, cid, nb, now_min, locations):
            continue
        name, role = sneak_state._room_facts(conn, nb)
        cands.append((1 if role in barred else 0, nb, name or ""))
    if not cands:
        return None, None
    cands.sort()
    return cands[0][1], cands[0][2]


def _room_role(conn, room_id):
    """The room's role (`blob.room_role`: 'family_chamber', 'great_hall'...)."""
    from db import sneak_state
    return sneak_state._room_facts(conn, room_id)[1]


def _write_memory(conn, cid, text, now_min, kind, long_term=False,
                  importance=5):
    """One memory (plain third-person facts), in the shape every idle writer uses
    (`idle_engine._write_act_memory`: a MemoryNode with every STRING column
    written, and a HAS_MEMORY edge). Its OWN id (`mem_<kind>_...`, one per
    soul per minute): `_write_act_memory`'s `mem_will_<cid>_<day>_<minute>` is
    one per soul per MINUTE, so a memory written here would swallow — or be
    swallowed by — the soul's own act line of that minute; and main.py's
    dialogue reader files `mem_will_` lines under the idle chore lines it
    trims first, where a maid asked where her lady is must read this one."""
    from db import drama_engine as de
    day = de.date_of_abs(now_min)
    mem_id = f"mem_{kind}_{cid}_{day.toordinal()}_{now_min % 1440}"
    if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
            {"id": mem_id}):
        return False
    conn.execute(
        "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
        "memory_type: $mt, current_date: $d, current_time: $t, "
        "importance: $imp, emotional_resonance: 4, moments: '', deed_id: ''})",
        {"id": mem_id, "s": (text or "").replace('"', "'")[:220],
         "mt": "long_term" if long_term else "short_term",
         "d": day, "t": now_min % 1440, "imp": int(importance)})
    conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                 "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mem_id})
    return True


def _other_of(why_with, commander):
    """Whom this commander was left alone with, or None. `why_with` is a
    {commander_cid: name} map, one name for everyone, or None."""
    if isinstance(why_with, dict):
        return why_with.get(commander) or None
    return why_with or None


def send_out(conn, fort_id, room_id, commanders, locations, now_min,
             player_id, why_with=None, events=None):
    """Send out of `room_id` everyone awake there who is theirs to command,
    for any of `commanders` (cids). Returns [{"cid", "name"}] of the souls
    actually sent. Moves `locations` (the live room map) for each; never
    raises (a failed send leaves that soul where she stands).

    `why_with`: whom each commander is left alone with — {commander_cid:
    name}, one name for all, or None for a commander left alone — which the
    sent soul remembers. `events`: the feed, to which a line is added for
    each soul who goes when the PLAYER stands in the room and watches her
    go. The player himself is never moved, sent or touched."""
    sent = []
    try:
        return _send_out(conn, fort_id, room_id, commanders, locations,
                         now_min, player_id, why_with, events)
    except Exception as exc:
        print(f"[send_out] skipped: {exc}")
        return sent


def _send_out(conn, fort_id, room_id, commanders, locations, now_min,
              player_id, why_with, events):
    if not room_id or not locations:
        return []
    pid = _player_of(conn, player_id)
    cmds = []
    for c in commanders or ():
        if c and c != pid and c not in cmds:
            cmds.append(c)
    if not cmds:
        return []
    here = sorted(c for c, r in locations.items()
                  if r == room_id and c != pid and c not in cmds)
    if not here:
        return []
    facts = _facts(conn, list(here) + cmds)
    try:
        from db import valet_engine
        serves = dict(valet_engine.serves_pairs(conn) or {})
    except Exception:
        serves = {}
    household = set()
    if fort_id:
        try:
            from db.roster import fort_roster
            household = {r["id"] for r in fort_roster(
                conn, fort_id, exclude_player=True)}
        except Exception:
            household = set()
    held = _held_cids()
    servants_here = servants_leave_room(conn, room_id)

    from db import drama_engine as de
    from db import idle_engine as ie
    from db.household_generator import ROLE_CATALOG, role_key_of
    hour = (now_min % 1440) // 60
    day_key = de.date_of_abs(now_min).isoformat()
    place = the(ie._room_name_str(conn, room_id))
    watched = bool(pid) and locations.get(pid) == room_id

    sent = []
    for cid in here:
        f = facts.get(cid)
        if not f or f["dead"] or f["noble"] or cid in held:
            continue
        key = role_key_of(f["roles"])
        if ie._is_asleep({"cid": cid, "role_key": key}, hour, day_key):
            continue
        if ie._is_infant_cid(conn, cid, now_min):
            continue
        # Whose is she? `commands` is THE rule (the idle prompt's "yours to
        # command" asks the same function): her own commander's attendant;
        # failing that, a household servant of a noble commander of the same
        # household.
        bound = serves.get(cid)
        rank = (ROLE_CATALOG.get(key) or {}).get("rank") if key else None
        master = next(
            (c for c in cmds
             if commands(c, cid, other_serves=bound, other_rank=rank,
                         other_noble=f["noble"],
                         commander_noble=(facts.get(c) or {}).get("noble",
                                                                 False),
                         commander_housed=c in household,
                         other_housed=cid in household,
                         servants_here=servants_here)[0]), None)
        if master is None:
            continue
        if _under_a_standing_order(conn, cid, now_min):
            continue
        dest, dest_name = _exit_room(conn, cid, room_id, now_min, locations)
        if not dest:
            continue
        began = ie._begin_goto(conn, fort_id, cid, f["name"], dest,
                               dest_name, locations, now_min)
        if began != "goto:begin":
            continue
        # The step out of the doorway, at once (see the module note), then
        # the walk is over: she is where she was bidden.
        # One step out through the door (walk-only design: a single legal
        # step stays a placement); private scenes check the room is clear
        # immediately after.
        g = ie._note(cid).get("goto")
        if g is not None:
            g["purpose"] = "sent_out"
        ie._set_room(conn, locations, cid, dest)
        ie.mark_moved()
        ie._end_goto(conn, cid, now_min, arrived=True)
        try:
            from db import order_engine
            order_engine.give_order(conn, cid, "goto", dest, dest_name,
                                    SEND_OUT_MIN, now_min, by_cid=master,
                                    origin="sent_out")
        except Exception as exc:
            print(f"[send_out] hold skipped for {cid}: {exc}")
        n = ie._note(cid)
        n["next_after"] = max(int(n.get("next_after") or 0),
                              now_min + SEND_OUT_MIN)
        master_name = (facts.get(master) or {}).get("name") or "my master"
        other = _other_of(why_with, master)
        try:
            _write_memory(
                conn, cid,
                (SENT_OUT_MEMORY.format(master=master_name, place=place,
                                        other=other, name=f["name"])
                 if other else
                 SENT_OUT_MEMORY_ALONE.format(master=master_name,
                                              place=place, name=f["name"])),
                now_min, "sentout")
        except Exception as exc:
            print(f"[send_out] memory skipped for {cid}: {exc}")
        if watched and events is not None:
            events.append(WITHDRAWS_LINE.format(name=f["name"], place=place))
        sent.append({"cid": cid, "name": f["name"]})
        print(f"[send_out] {f['name']} is sent out of {place} by "
              f"{master_name}")
    return sent


# ---------------------------------------------------------------------------
# The sight roll
# ---------------------------------------------------------------------------

def sight_chance(conn, room_id, now_min, observer_state=None,
                 observer_cid=None):
    """The odds an awake soul sees what is done in plain view in this room, by
    its LIGHT: the room's level (light_state.room_light, with the observer's
    own presence light — a guard on watch carries a torch) read through
    sneak_state.SIGHT_BY_LEVEL. A sleeper sees nothing."""
    from db import sneak_state
    if observer_state and observer_state.get("asleep"):
        return 0.0
    level = sneak_state.room_level_for(conn, room_id, now_min,
                                       observer_state, observer_cid)
    return sneak_state.SIGHT_BY_LEVEL.get(level, SIGHT_UNKNOWN)


def witnesses(conn, room_id, subject_cid, locations, now_min, player_id,
              exclude=()):
    """Who, awake and still in the room, SEES what `subject_cid` does there.
    Everyone standing in `room_id` but the subject and `exclude` (the souls
    just sent out) rolls once against `sight_chance`, seeded
    deterministically per (observer, subject, minute). Asleep never sees; a
    minor (or a soul of unknown age) is not made a witness to a private hour.
    THE PLAYER rolls like anyone (the room's light decides whether the lord
    sees; he is never 'asleep' - he is the one at the screen) and comes back
    flagged {"player": True}: he gets no MemoryNode (record_witnessing), his
    record is the deed he KNOWS. Returns [{"cid", "name"}]."""
    if not room_id or not locations:
        return []
    pid = _player_of(conn, player_id)
    skip = set(exclude or ()) | {subject_cid}
    ids = sorted(c for c, r in locations.items()
                 if r == room_id and c not in skip)
    if not ids:
        return []
    from db import drama_engine as de
    from db import idle_engine as ie
    from db import sneak_state
    from db import contact_engine as ce
    from db import ages
    from db.household_generator import role_key_of
    facts = _facts(conn, ids)
    ages_of = ce.ages_of(conn, ids)
    hour = (now_min % 1440) // 60
    day_key = de.date_of_abs(now_min).isoformat()
    seen = []
    for cid in ids:
        f = facts.get(cid)
        if not f or f["dead"]:
            continue
        a = ages_of.get(cid)
        if a is None or a < ages.ADULT_AGE:
            continue
        member = {"cid": cid, "role_key": role_key_of(f["roles"]),
                  "traits": set()}
        if cid == pid:
            state = {"asleep": False, "on_watch": False, "traits": set()}
        else:
            # Asleep is the engine's one oracle (idle_engine._is_asleep, the
            # same test the send-out used); sneak_state's observer state only
            # supplies on-watch and traits to the light.
            if ie._is_asleep(member, hour, day_key):
                continue
            state = sneak_state._observer_state(member, hour, day_key)
            state["asleep"] = False
        p = sight_chance(conn, room_id, now_min, state, cid)
        if de.h01(f"privsee|{cid}|{subject_cid}|{now_min}") < p:
            row = {"cid": cid, "name": f["name"]}
            if cid == pid:
                row["player"] = True
            seen.append(row)
    return seen


def record_witnessing(conn, room_id, subject_cid, subject_name, seers,
                      now_min):
    """The two memories a private hour that was SEEN leaves: each witness's
    first-hand one, and the soul's own that she was seen. Long-term: gossip is
    shut, so these are knowledge only they hold."""
    if not seers:
        return
    from db import idle_engine as ie
    place = the(ie._room_name_str(conn, room_id))
    # The private hour is a DEED (D5 R13): a solo self_pleasure, secret, the
    # seers its witnesses - the lord among them when he saw. Minted first, so
    # the memories below are the souls' own words about a thing on record.
    try:
        from db import deeds
        deeds.record(conn, "self_pleasure", subject_cid, place_id=room_id,
                     minute=now_min, origin="play",
                     witnesses=[w["cid"] for w in seers])
    except Exception as exc:
        print(f"[send_out] private-hour deed skipped for {subject_cid}: {exc}")
    for w in seers:
        if w.get("player"):
            continue            # the lord writes no MemoryNode
        try:
            _write_memory(conn, w["cid"],
                          WITNESS_MEMORY.format(witness=w["name"],
                                                name=subject_name,
                                                place=place),
                          now_min, "sawprivate", long_term=True,
                          importance=6)
        except Exception as exc:
            print(f"[send_out] witness memory skipped for {w['cid']}: {exc}")
    names = [w["name"] for w in seers]
    seers_txt = (names[0] if len(names) == 1
                 else ", ".join(names[:-1]) + " and " + names[-1])
    try:
        _write_memory(conn, subject_cid,
                      SEEN_MEMORY.format(seers=seers_txt, name=subject_name,
                                         place=place),
                      now_min, "wasseen", long_term=True, importance=6)
    except Exception as exc:
        print(f"[send_out] seen memory skipped for {subject_cid}: {exc}")


def send_out_pair(conn, fort_id, room_id, a_cid, a_name, b_cid, b_name,
                  locations, now_min, player_id=None, events=None):
    """send_out for a PAIR (a date, a proposition): both are commanders, and
    each one's people remember whom their master was left alone with — the
    other of the pair."""
    return send_out(conn, fort_id, room_id, [a_cid, b_cid], locations,
                    now_min, player_id,
                    why_with={a_cid: b_name, b_cid: a_name}, events=events)
