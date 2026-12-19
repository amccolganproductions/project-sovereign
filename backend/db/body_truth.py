"""Body truth — ONE answer to "where is this body, and how is it held?".

Before this module the answer was assembled in three places that each read a
different subset of the stores:

  main._body_of            the prompt's YOUR BODY / BODIES AROUND YOU lines:
                           the pose book, but MASKED by a mid-scene stance,
                           then the scene's acted pose, then the player's
                           persisted station, then the schedule
  /api/room npc/player     the pose book alone (resolve_room, write=True)
  the parley turn `pose`   the act lane's own echo, with a BARE asset id —
                           no bench/bed slot — so the client re-guessed the
                           slot and always landed on `:a`

So the text could say "standing" over a wisp still lying on the bed, and a
soul booked onto a bed's far half was drawn on the near half (playtest
2026-09-26). All three now read this resolver. Its precedence is `_body_of`'s,
moved here unchanged except for one clarification: a floor hold
(pose_book.hold_floor — a soul who CHOSE to stand or kneel) is a binding like
any other, so the schedule cannot sit her back down.

The stores it reads (it writes none of them):

  pose_book            the furniture binding, durable, slot-qualified
  stances / poses      the conversation's in-memory maps (sess.stances,
                       sess.poses; main.parley_* for the player's parley,
                       the background NpcParley's for a scene without him)
  idle_engine.pose_of  a held joint pose (embrace, dance, arm-in-arm)

THE RETURN SHAPE (one dict per soul):

  posture / kind   the stance: seat | rest | stand | kneel | warm | gaze |
                   work (posture.py's vocabulary, the client's StationKind)
  verb             the act verb she CHOSE (sit/lie/kneel/stand/...), or None
                   when the server sat her there
  station_id       slot-qualified (`loc_x:b`) — exactly what the client's
                   SpotManager.claimById takes — or None
  asset_id, slot   the same, split
  furniture_name   the furnishing's name (also `furniture`)
  ground           "ground" | "floor" when the body sits, kneels or lies on
                   the bare ground or floor (pose_book.hold_floor's noun),
                   else None — the client draws it at floor height
  source           bound | assigned | free (pose_book's own words), act (the
                   scene's acted pose), stance (a mid-scene move_to),
                   player_pose, schedule
  pair             idle_engine.pose_of: {"verb", "partners", "variant",
                   "variant_by", "moved_by", "on", "nature", "intimate"} or None
  sharing          cids of the OTHER souls on the same furnishing (the other
                   half of the bed, the rest of the bench)
  state            the prompt's body dict: {stance, furniture, at_table,
                   meal, drink, phrase} — posture.py's own phrasing

THE BIND FIELDS (db/bind_rules, db/bind_gate — the orchestrator words them):

  facing           "away" | "toward" | None — the `face` act's turn, off the
                   body's own book record (pose_book.set_facing)
  facing_to        the cid it turned from / toward, or None
  place            "front" | "behind" | "beside" | None - where the body
                   stands or lies in relation to another's (the Pose tab,
                   db/bind_gate.place; pose_book.set_place) - read only while
                   the soul it points at is in the same room
  place_to         that other soul's cid, or None
  place_lying      True when the pair lie together (one bed, or the floor)
  variant         the hold's SHAPE (bind_rules.ALL_VARIANTS) or None
  nature           tender | intimate | coupling, or None when unheld
  on               the cid whose body THIS one sits on (a lap, astride) —
                   such a body claims no furnishing and reads `seat`
  bind_role        this body's role in the shape (bind_rules.VARIANT_ROLES:
                   lap_host / on_lap, kneeling_before / seated, astride /
                   beneath, on_top, held_from_behind...) or None. A body in a kneeling
                   role (bind_rules.KNEELING_ROLES) reads posture = kind =
                   "kneel", whatever the book holds
  bind             None, or {"verb", "partners", "nature", "intimate",
                   "variant", "variant_by", "moved_by", "role", "on", "facing",
                   "partner": {"cid", "posture", "facing", "role", "on"},
                   "partner_bodies": [that, one per partner]}
"""
import re

from db import pose_book, posture


def live_maps(sess=None, M=None):
    """(stances, poses) in force for a body.

    With a `sess`, that conversation's own maps (the player's parley wrapper
    reads main's globals through the same attributes). Without one — the room
    payload, which serves every conversation at once — the player's parley
    globals over the live background scene's: a soul is in at most one."""
    if sess is not None:
        return (getattr(sess, "stances", None) or {},
                getattr(sess, "poses", None) or {})
    stances, poses = {}, {}
    try:
        import parley_session
        bg = parley_session.background_parley()
        if bg is not None:
            stances.update(getattr(bg, "stances", None) or {})
            poses.update(getattr(bg, "poses", None) or {})
    except Exception:
        pass
    if M is not None:
        stances.update(getattr(M, "parley_stances", None) or {})
        poses.update(getattr(M, "parley_poses", None) or {})
    return stances, poses


def _pair_of(cid):
    try:
        from db import idle_engine
        return idle_engine.pose_of(cid)
    except Exception:
        return None


def _truth(conn, cid, rec, *, stance, acted, is_player, activity,
           schedule_activity, objects, allow_meal=True, compact_meal=False,
           dish=None):
    """One soul, by `_body_of`'s precedence:

      1. the book (bound or assigned) — unless a mid-scene stance is newer
      2. the scene's acted pose (sess.poses)
      3. the player: his persisted station, else standing
      4. an NPC: the schedule, with the stance as a move override
    """
    base = {"cid": cid, "verb": None, "station_id": None, "asset_id": None,
            "slot": None, "furniture_name": None, "ground": None,
            # A kneel's hands (pose_book.KNEEL_MANNERS): None | pray | homage.
            # The phrase other souls read says it (posture.with_kneel_manner);
            # whom a homage faces is the facing line's to tell.
            "manner": None}
    if rec and not stance and (
            rec.get("furniture_name")
            or (rec.get("source") == "bound"
                and rec.get("verb") in pose_book.FLOOR_VERBS)):
        state = posture.state_for_pose(
            rec, activity, allow_meal=allow_meal, compact_meal=compact_meal,
            dish=dish, objects=objects)
        return {**base,
                "verb": rec.get("verb"),
                "station_id": rec.get("station_id"),
                "asset_id": rec.get("asset_id"),
                "slot": rec.get("slot"),
                "furniture_name": rec.get("furniture_name"),
                "ground": (rec.get("ground")
                           if not rec.get("furniture_name") else None),
                "manner": rec.get("manner"),
                "source": rec.get("source") or "bound",
                "state": posture.with_kneel_manner(state, rec.get("manner"))}
    if acted:
        state = posture.state_for_act(acted.get("verb"),
                                      acted.get("asset_name"))
        _gnd = (acted.get("ground") if not acted.get("asset_name")
                else None)
        _gp = posture.ground_phrase(state.get("stance"), _gnd)
        if _gp:
            state = {**state, "phrase": _gp}
        sid = acted.get("station_id") or acted.get("asset_id")
        a_id, a_slot = pose_book.split_slot(sid)
        return {**base, "verb": acted.get("verb"), "station_id": sid,
                "asset_id": a_id, "slot": a_slot,
                "furniture_name": acted.get("asset_name") or None,
                "ground": _gnd if _gp else None,
                "manner": acted.get("manner"),
                "source": "act",
                "state": posture.with_kneel_manner(state, acted.get("manner"))}
    if is_player:
        return {**base, "source": "free",
                "state": posture.physical_state(None, objects, allow_meal=False)}
    act = None
    try:
        act = (schedule_activity(cid) if schedule_activity is not None
               else activity)
    except Exception:
        act = None
    state = posture.physical_state(
        act, objects, move_override=stance, allow_meal=allow_meal,
        compact_meal=compact_meal, dish=dish)
    return {**base, "source": ("stance" if stance
                               else (rec or {}).get("source") or "schedule"),
            "state": state}


def _finish(truth, sharing_of, book=None, room_id=None, present=None,
            locations=None, now_min=None):
    st = truth["state"]
    truth["posture"] = st.get("stance") or "stand"
    truth["kind"] = truth["posture"]
    truth["furniture"] = truth.get("furniture_name")
    truth["pair"] = _pair_of(truth["cid"])
    aid = truth.get("asset_id")
    truth["sharing"] = sorted(c for c in sharing_of.get(aid, ())
                              if c != truth["cid"]) if aid else []
    _bind_fields(truth, book)
    _place_fields(truth, book, room_id, present, locations, now_min)
    return truth


def _place_fields(truth, book, room_id, present, locations, now_min):
    """The PLACEMENT fields (db/bind_gate.place): `place` (front | behind |
    beside), `place_to` (the cid it is placed against) and `place_lying`,
    off the body's own book record (pose_book.set_place) - and ONLY while
    the soul it points at is in the same room. A placement aimed at someone
    who has gone is no placement: it reads as none (the book drops it too,
    pose_book._drop_pointing, but the read must not wait on that)."""
    cid = truth["cid"]
    rec = (book or {}).get(cid) or {}
    place, place_to, lying = pose_book.place_of(rec)
    ok = bool(place and place_to)
    if ok:
        here = room_id or rec.get("room")
        if locations and locations.get(place_to) is not None:
            ok = locations.get(place_to) == here
        else:
            trec = (book or {}).get(place_to) or {}
            until = trec.get("until")
            alive = trec and (until is None or now_min is None
                              or until > now_min)
            ok = (place_to in (present or ())) \
                or bool(alive and trec.get("room") == here)
    truth["place"] = place if ok else None
    truth["place_to"] = place_to if ok else None
    truth["place_lying"] = lying if ok else False


def _bind_fields(truth, book):
    """The bind fields (see the module docstring). A body sitting ON another
    (a lap, astride) claims no furnishing: it reads `seat` here, with its
    own phrase (bind_rules.on_phrase — orchestrator's wording)."""
    from db import bind_rules
    cid = truth["cid"]
    rec = (book or {}).get(cid) or {}
    facing, facing_to = pose_book.facing_of(rec)
    truth["facing"] = facing
    truth["facing_to"] = facing_to
    pair = truth.get("pair") or None
    truth["variant"] = (pair or {}).get("variant")
    truth["nature"] = (pair or {}).get("nature") if pair else None
    truth["on"] = (pair or {}).get("on")
    truth["bind_role"] = (bind_rules.role_of(pair.get("variant"),
                                             pair.get("variant_by"), cid)
                          if pair else None)
    if truth["on"]:
        truth["posture"] = truth["kind"] = "seat"
        for k in ("station_id", "asset_id", "slot", "furniture_name",
                  "furniture"):
            truth[k] = None
        truth["sharing"] = []
        st = dict(truth.get("state") or {})
        st["stance"] = "seat"
        st["phrase"] = bind_rules.on_phrase(truth["variant"])
        truth["state"] = st
    elif truth["bind_role"] in bind_rules.KNEELING_ROLES:
        # A body in a kneeling shape (waist, before, together, on all fours,
        # close behind) KNEELS: the book may still hold her standing (the
        # shape is the hold's, not a posture act), and the prompt's body line
        # must not say "standing" over a soul on her knees.
        truth["posture"] = truth["kind"] = "kneel"
        st = dict(truth.get("state") or {})
        if st.get("stance") != "kneel":
            st["stance"] = "kneel"
            st["phrase"] = bind_rules.kneel_phrase()
        truth["state"] = st
    truth["bind"] = None
    if pair:
        truth["bind"] = {
            "verb": pair.get("verb"),
            "partners": list(pair.get("partners") or []),
            "nature": pair.get("nature") or "tender",
            "intimate": bool(pair.get("intimate")),
            "variant": pair.get("variant"),
            "variant_by": pair.get("variant_by"),
            "moved_by": pair.get("moved_by"),
            "role": truth["bind_role"],
            "on": truth["on"],
            "facing": facing,
            "partner": None,
            "partner_bodies": [],
        }


def _link_partners(truths, conn=None, now_min=None):
    """Each bind block learns its partners' bodies: posture, facing, role,
    `on` — from the resolved roster, else the bind gate's own reading."""
    for t in truths.values():
        b = t.get("bind")
        if not b:
            continue
        bodies = []
        for pc in b["partners"]:
            pt = truths.get(pc)
            if pt is not None:
                bodies.append({"cid": pc, "posture": pt.get("posture"),
                               "facing": pt.get("facing"),
                               "role": pt.get("bind_role"),
                               "on": pt.get("on")})
                continue
            post = None
            try:
                from db import bind_gate
                if conn is not None:
                    post = bind_gate.posture_now(conn, pc, now_min)
            except Exception:
                post = None
            from db import bind_rules
            bodies.append({"cid": pc, "posture": post, "facing": None,
                           "role": bind_rules.role_of(
                               b.get("variant"), b.get("variant_by"), pc),
                           "on": None})
        b["partner_bodies"] = bodies
        b["partner"] = bodies[0] if bodies else None


def resolve_room(conn, room_id, cids, now_min=None, *, sess=None, M=None,
                 activity_of=None, schedule_activity=None, objects=None,
                 assets=None, write=False, player_ids=(), stances=None,
                 poses=None, attending=None, locations=None, speaker_id=None,
                 compact_others=False):
    """Everyone in one room, at once — the batch form, and the authoritative
    one: the book's server-side assignment (pass 2 of pose_book.resolve_room)
    depends on who else is present, so a room is resolved as a room.

    -> (truths, bound): {cid: truth} and pose_book's raw map (masked-presence
    phrasing still reads the raw map).

    `write` is pose_book's: /api/room persists a settling assignment, a
    prompt build never mutates the world.

    `attending`: pages in attendance on their lord here (attending_of) - on
    their feet in his corner, never sat by the hour, like a soul on a walking
    lane (body authority P4: the client corner-places them; the book now
    agrees). None (the default) works it out as /api/room marks it
    (default_attending), so the room-entry preload and the dialogue prompt
    agree with the room's read; pass a set to override (() for none).
    `locations`: the live soul->room map (default: M's).
    """
    if now_min is None:
        from db import drama_engine
        now_min = drama_engine.now_abs(conn)
    if stances is None or poses is None:
        _st, _po = live_maps(sess, M)
        stances = _st if stances is None else stances
        poses = _po if poses is None else poses
    cids = list(dict.fromkeys(c for c in cids if c))
    if attending is None:
        attending = default_attending(conn, cids, activity_of, player_ids,
                                      now_min)
    # Souls a walking lane owns (a tail, a lead, a walking hold): never sat
    # by the hour, here or in the book (pose_book._on_the_move; bug inbox
    # 20261115-121655 - "it says she sat on a chair, but she has not").
    moving = pose_book._on_the_move(cids) | (set(attending or ()) & set(cids))
    bound, room_assets, allow_meal = {}, assets, True
    if room_id:
        if room_assets is None:
            try: import act_engine; room_assets = act_engine.affordances_for(conn, room_id)["assets"]
            except Exception: room_assets = None
        if conn is not None:
            try: from db import keep_table as _kt_bt; allow_meal = _kt_bt.room_allows_meal(conn, room_id)
            except Exception: pass
        try: bound = pose_book.resolve_room(conn, room_id, cids, now_min, assets=room_assets, activity_of=activity_of, write=write, moving=moving)
        except Exception as exc: print(f"[body_truth] binding skipped: {exc}")
    assets_by_id = {a["id"]: a for a in (room_assets or ()) if a.get("id")}
    objs_eff = objects if objects is not None else [a.get("name") for a in (room_assets or ()) if a.get("name")]
    # Who shares each furnishing: the resolved room, plus anyone the book
    # holds there who was not in this roster (a soul out of the prompt's
    # scene still occupies her half of the bed).
    sharing_of = {}
    for c, r in bound.items():
        if r.get("asset_id"):
            sharing_of.setdefault(r["asset_id"], set()).add(c)
    if room_id:
        try:
            for aid, pairs in pose_book.occupants(conn, room_id,
                                                  now_min).items():
                sharing_of.setdefault(aid, set()).update(c for c, _s in pairs)
        except Exception:
            pass
    players = set(player_ids or ())
    try:
        book = pose_book._load(conn)
    except Exception:
        book = {}
    # Where souls are RIGHT NOW (a placement is read only while its target
    # is in the same room): the live main's map when there is one.
    _locs = locations or None
    if _locs is None and M is not None:
        _locs = getattr(M, "character_locations", None) or None
    truths = {}
    for cid in cids:
        _mv = cid in moving
        _cmp = bool(compact_others and speaker_id and cid != speaker_id)
        t = _truth(conn, cid, bound.get(cid),
                   stance=stances.get(cid), acted=poses.get(cid),
                   is_player=cid in players,
                   activity=None if _mv else (activity_of or {}).get(cid),
                   schedule_activity=((lambda _c: None) if _mv
                                      else schedule_activity),
                   objects=objs_eff or [],
                   allow_meal=allow_meal, compact_meal=_cmp)
        fin = _finish(t, sharing_of, book, room_id=room_id,
                      present=set(cids), locations=_locs,
                      now_min=now_min)
        fin["pos"] = posture.seat_xy(fin, assets_by_id, book.get(cid))
        fin["compact_phrase"] = posture.compact_meal_phrase((fin.get("state") or {}).get("phrase") or "")
        truths[cid] = fin
    _link_partners(truths, conn, now_min)
    return truths, bound


def proximity_cues(truths, viewer_cid):
    me = (truths or {}).get(viewer_cid)
    if not me: return {}
    my_pos, my_aid, my_tbl = me.get("pos"), me.get("asset_id"), (me.get("state") or {}).get("at_table")
    my_close = set((me.get("pair") or {}).get("partners") or ()) | set(me.get("sharing") or ())
    return {
        cid: posture.proximity_cue(
            my_pos, t.get("pos"), same_asset=bool(my_aid and t.get("asset_id") == my_aid),
            same_table=bool(my_tbl and (t.get("state") or {}).get("at_table")),
            placed_close=(t.get("place_to") == viewer_cid or me.get("place_to") == cid or cid in my_close))
        for cid, t in truths.items() if cid != viewer_cid
    }


def ensure_whisper_proximity(conn, room_id, speaker_cid, target_cids, now_min=None, *, sess=None, locations=None, assets=None):
    """Auto-step speaker beside target if far apart in room; return False if whisper cannot reach."""
    tgts = [c for c in (target_cids or ()) if c and c != speaker_cid and (not locations or locations.get(c) in (None, room_id))]
    if not conn or not room_id or not speaker_cid or not tgts: return True
    try:
        if now_min is None:
            from db import drama_engine as _de_wp
            now_min = _de_wp.now_abs(conn)
        truths, _ = resolve_room(conn, room_id, [speaker_cid] + tgts, now_min, sess=sess, locations=locations, assets=assets, write=False)
        if any(proximity_cues(truths, speaker_cid).get(tc) in ("beside you", "") for tc in tgts): return True
        if (truths.get(speaker_cid) or {}).get("asset_id"):
            pose_book.hold_floor(conn, speaker_cid, room_id, "stand", now_min, src="act")
        if not pose_book.set_place(conn, speaker_cid, "beside", room_id, now_min, tgts[0]): return False
        if sess is not None: sess.stances.pop(speaker_cid, None); sess.poses.pop(speaker_cid, None)
        return True
    except Exception: return True


def room_meal_header(conn, room_id, truths=None, *, now_min=None, fort_id=None):
    try:
        from db import keep_table as _kt_mh
        return _kt_mh.room_meal_header(conn, room_id, truths, now_min=now_min, fort_id=fort_id)
    except Exception: return ""


_ASLEEP_RE = re.compile(r"asleep|abed", re.I)
_ATTENDING_RE = re.compile(r"^Attending (his lord|her lady)$")


def attending_of(entries):
    """The pages in attendance among /api/room's roster entries: the SERVER
    twin of the client's isAttendingPage (InteriorTier.ts) - keep the two in
    step. A sleeper takes his pallet as ever; the lord's own page only while
    attending or waiting; anyone else's on `in_attendance` or his hour's
    words."""
    out = set()
    for e in entries or ():
        act = e.get("activity") or ""
        if _ASLEEP_RE.search(act):
            continue
        if e.get("serves_you"):
            if (e.get("page_state") or "attending") in ("attending", "waiting"):
                out.add(e.get("id"))
        elif e.get("in_attendance") or _ATTENDING_RE.match(act):
            out.add(e.get("id"))
    out.discard(None)
    return out


def default_attending(conn, cids, activity_of, player_ids, now_min,
                      masked=()):
    """attending_of over entries marked as /api/room marks its roster (main's
    valet block): `in_attendance` for a bound servant whose lord is here in
    the waking service, `serves_you` + `page_state` for the lord's own page.
    `masked`: souls the room reduces to an unidentified shape (/api/room
    clears their flags, so they are never attending). Fail-soft."""
    players = set(player_ids or ())
    here = set(cids or ()) | players
    _ve, sv, duty = None, {}, False
    try:
        from db import valet_engine as _ve
        sv = _ve.serves_pairs(conn) or {}
        duty = bool(sv) and bool(_ve.duty_hour_at(now_min))
    except Exception:
        sv, duty = {}, False
    my_page = None
    if players:
        try:
            from db.household_generator import page_of
            my_page = page_of(conn, sorted(players)[0])
        except Exception:
            my_page = None
    entries = []
    for c in cids or ():
        if c in players or c in (masked or ()):
            continue
        e = {"id": c, "activity": (activity_of or {}).get(c)}
        if duty and sv.get(c) in here:
            e["in_attendance"] = True
        if my_page and c == my_page:
            e["serves_you"] = True
            try:
                e["page_state"] = _ve.page_state_word(conn, c)
            except Exception:
                pass
        entries.append(e)
    return attending_of(entries)


_CRADLE_RE = re.compile(r"cradle", re.I)   # MIRROR: SpotManager STATION_KINDS
# Bedding the client stows by day (InteriorTier stowBedding hides its mesh and
# pick box) - MIRROR: specKeyFor's 'bedroll' / 'trundlebed'.
_STOWED_RE = re.compile(r"trundle\s*bed|bed\s*roll", re.I)
INFANT_HOLD_MIN = 240   # renewed by /api/room while she lies there


def infant_places(conn, room_id, infants, truths, now_min, assets=None,
                  write=False):
    """WHERE A BABE IS LAID (body authority P4): {infant cid: station_id or
    None} for /api/room's `infants`, after the grown room is resolved. A free
    cradle first; else a free bed only in the room she sleeps at (her
    SLEEPS_AT is a room, so "her bed" can only mean a bed there); else None -
    in arms, or laid on the floor - which the client draws on the floor
    (never a babe left undrawn). A furnishing any body holds (this read's
    truths, or the book) is never hers - a babe takes a WHOLE bed, never the
    half beside a sleeper - nor is bedding that is not out: a rolled pallet,
    or a trundle or bedroll stowed by day. Deterministic: sorted ids; a babe
    keeps the place she was laid in while it serves.

    `write` (/api/room): the babe is BOOKED where she lies (pose_book src
    INFANT_SRC, holding the whole furnishing), so no grown body is assigned
    it or may claim it over her; a babe with no place loses her booking."""
    if not infants or not room_id:
        return {}
    if assets is None:
        import act_engine
        assets = act_engine.affordances_for(conn, room_id)["assets"]
    babes = {b.get("id") for b in infants}
    # Held FURNISHINGS (bare asset ids): one slot taken holds the whole.
    held = {pose_book.split_slot(t.get("station_id"))[0]
            for t in (truths or {}).values() if t.get("station_id")}
    book = {}
    try:
        book = pose_book._load(conn)
        for aid, pairs in pose_book.occupants(conn, room_id, now_min,
                                              book=book).items():
            if any(c not in babes for c, _s in pairs):
                held.add(aid)
    except Exception:
        pass
    by_id = sorted(assets or [], key=lambda a: str(a.get("id")))
    night = []

    def _laid_out(a):
        if a.get("rolled") is True:
            return False
        if _STOWED_RE.search(a.get("name") or ""):
            if not night:
                try:
                    import world_clock
                    night.append(bool(world_clock.household_night_now(conn)))
                except Exception:
                    night.append(True)
            return night[0]
        return True

    cradles = [a for a in by_id if _CRADLE_RE.search(a.get("name") or "")]
    beds = [a for a in by_id
            if posture.furniture_kind(a.get("name")) == "rest"
            and not _CRADLE_RE.search(a.get("name") or "") and _laid_out(a)]
    carried_map = {}
    try:
        from db import infant_care as _ic_bt
        carried_map = _ic_bt.all_carried(conn)
    except Exception:
        _ic_bt = None
    has_stowed_bed = any(
        posture.furniture_kind(a.get("name")) == "rest"
        and _STOWED_RE.search(a.get("name") or "") and not _laid_out(a)
        for a in by_id
    )
    busy_carers = set(carried_map.values())
    out = {}
    for babe in sorted(infants, key=lambda b: str(b.get("id"))):
        bid = babe["id"]
        rec = book.get(bid) or {}
        if bid in carried_map:
            babe["carrier_id"] = carried_map[bid]
            out[bid] = None
            if write:
                _book_infant(conn, bid, room_id, None, None, rec, now_min, by_id)
            continue
        pool = cradles + (beds if babe.get("sleeps_at") == room_id else [])
        free = [a for a in pool if a.get("id") not in held]
        mine = (pose_book.split_slot(rec.get("station"))[0]
                if rec.get("room") == room_id else None)
        pick = next((a for a in free if a.get("id") == mine),
                    free[0] if free else None)
        # OI-426: camp bedroll / trundle stowed by day with no cradle — hold in arms instead of bare floor.
        if pick is None and has_stowed_bed and _ic_bt is not None:
            mom = babe.get("mother_id")
            carer = (mom if (mom and mom in (truths or {}) and mom not in busy_carers) else None)
            if carer is None:
                cands = _ic_bt.eligible_carers_in_room(conn, bid, room_id)
                carer = next((c["id"] for c in cands if c["id"] in (truths or {})
                              and c["id"] not in busy_carers), None)
            if carer:
                if not write or _ic_bt.pick_up(conn, carer, bid, room_id).get("ok"):
                    babe["carrier_id"] = carer
                    busy_carers.add(carer)
                    out[bid] = None
                    if write:
                        _book_infant(conn, bid, room_id, None, None, rec, now_min, by_id)
                    continue
        slot = (posture.slots_for(pick.get("name")) or [None])[0] if pick else None
        out[bid] = (f"{pick['id']}:{slot}" if slot else pick["id"]) if pick else None
        if pick:
            held.add(pick["id"])
        if write:
            _book_infant(conn, bid, room_id, pick, slot, rec, now_min,
                         by_id)
    return out


def _book_infant(conn, cid, room_id, asset, slot, rec, now_min, assets):
    """Keep the babe's booking where infant_places laid her - renewed only
    when under an hour is left, so a look does not write the book every
    time - or drop it when she has no place. Fail-soft."""
    try:
        mine = rec.get("src") == pose_book.INFANT_SRC
        if asset is None:
            if mine:
                pose_book.release(conn, cid)
            return
        if (mine and rec.get("room") == room_id
                and pose_book.split_slot(rec.get("station"))[0] == asset["id"]
                and int(rec.get("until") or 0) > now_min + 60):
            return
        pose_book.claim(conn, cid, room_id, asset, "lie", now_min,
                        minutes=INFANT_HOLD_MIN, slot=slot,
                        src=pose_book.INFANT_SRC, assets=assets)
    except Exception as exc:
        print(f"[body_truth] infant booking skipped for {cid}: {exc}")


def body_truth(conn, cid, sess=None, *, room_id=None, now_min=None, M=None,
               activity=None, schedule_activity=None, objects=None,
               assets=None, is_player=None, locations=None):
    """One soul, read-only: her truth dict (see the module docstring).

    Resolved alone, so a SERVER-SIDE assignment (an unbound soul the book
    would seat by her schedule) may differ from the whole room's, where a
    higher station can take the seat first — use resolve_room for a roster.
    A soul who took a furnishing herself is bound, and reads identically
    either way; that is the case the parley turn asks about."""
    if M is None:
        try:
            import mainref
            M = mainref.live_main()
        except Exception:
            M = None
    if locations is None and M is not None:
        locations = getattr(M, "character_locations", None) or {}
    if room_id is None:
        room_id = (locations or {}).get(cid)
    if is_player is None:
        is_player = False
        try:
            res = conn.execute(
                "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
            if res.has_next():
                is_player = "Player" in (res.get_next()[0] or [])
        except Exception:
            pass
    truths, _bound = resolve_room(
        conn, room_id, [cid], now_min, sess=sess, M=M,
        activity_of={cid: activity} if activity else None,
        schedule_activity=(schedule_activity if schedule_activity is not None
                           else (lambda _c: activity)),
        objects=objects, assets=assets, write=False,
        player_ids=[cid] if is_player else [])
    return truths.get(cid)


_WIRE_SKIP = frozenset({"state", "pos", "compact_phrase"})


def wire_pose(truth):
    """The payload shape (/api/room `pose`, the parley turn's `pose`): the
    truth without the prompt's phrase dict or internal spatial fields."""
    if not truth:
        return None
    return {k: v for k, v in truth.items() if k not in _WIRE_SKIP}


_KEEP = object()


def _end_floor(conn, cid, room_id, now_min):
    """At a hold's END a body that holds no furnishing in the book stands on
    the floor (a floor hold), so the next resolve_room does not re-seat her by
    her schedule an instant later; one still booked to a station keeps it.
    Souls not placed in a room, and the player,
    are left alone. Fail-soft."""
    try:
        if not room_id:
            return
        rec = pose_book.peek(conn, cid, now_min)
        if rec:
            # A furnishing binding stays; so does a floor hold (a soul who
            # chose the floor, or turned away - facing lives on it).
            return
        res = conn.execute(
            "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
        if res.has_next() and "Player" in (res.get_next()[0] or []):
            return
        pose_book.hold_floor(conn, cid, room_id, "stand", now_min,
                             src="bracket")
    except Exception as exc:
        print(f"[body_truth] hold-end floor skipped: {exc}")


def end_floors(conn, cids, now_min=None):
    """_end_floor for each of `cids` in the live map's rooms: the teardown
    paths that never build a wire block (a parley closing mid-embrace, a
    pulse break) stand their unbooked partners too. Fail-soft."""
    try:
        import mainref
        locs = getattr(mainref.live_main(), "character_locations", None) or {}
        if now_min is None:
            from db import drama_engine
            now_min = drama_engine.now_abs(conn)
        for c in cids:
            _end_floor(conn, c, locs.get(c), now_min)
    except Exception as exc:
        print(f"[body_truth] end_floors skipped: {exc}")


def broken_dict(conn, rel, why, nature=_KEEP, *, partners=None,
                now_min=None, sess=None):
    """The wire's `pose_broken` block for a hold that just ENDED: {verb,
    partners, why, nature, [finish], bodies}. `rel` is whatever the ender
    returned (verb / partners / nature / finish); `finish` rides only when
    `rel` has the key, `nature` defaults to rel's or "tender" (pass it to
    state it - even None). `bodies` {cid: wire_pose} is each partner's pose
    AFTER the hold - the client applies it instead of guessing who stands
    (see _end_floor). Never raises; `bodies` is {} when unreadable."""
    plist = list(partners if partners is not None
                 else (rel.get("partners") or []))
    out = {"verb": rel.get("verb"), "partners": plist, "why": why,
           "nature": (rel.get("nature") or "tender") if nature is _KEEP
           else nature}
    if "finish" in rel:
        out["finish"] = rel.get("finish")
    bodies = {}
    try:
        import mainref
        M = mainref.live_main()
        locs = getattr(M, "character_locations", None) or {}
        if now_min is None:
            from db import drama_engine
            now_min = drama_engine.now_abs(conn)
        for c in plist:
            _end_floor(conn, c, locs.get(c), now_min)
        for c in plist:
            bodies[c] = wire_pose(body_truth(
                conn, c, sess, room_id=locs.get(c), now_min=now_min, M=M))
    except Exception as exc:
        print(f"[body_truth] broken bodies skipped: {exc}")
    out["bodies"] = bodies
    # In the request's ordered churn (db/pose_churn), where it happened.
    from db import pose_churn
    return pose_churn.note("broken", out)


def post_bodies(conn, cids, now_min=None, sess=None):
    """The body state AFTER a request (db/pose_churn.seal): {cid: {"pose":
    wire_pose, "pose_with": idle_engine.pose_of}} for each cid - the same
    two fields /api/room sends per soul, read when the request is done.
    A body that cannot be read is left out. Never raises."""
    out = {}
    try:
        import mainref
        from db import idle_engine
        M = mainref.live_main()
        locs = getattr(M, "character_locations", None) or {}
        if now_min is None:
            from db import drama_engine
            now_min = drama_engine.now_abs(conn)
        for c in dict.fromkeys(cids or []):
            try:
                out[c] = {"pose": wire_pose(body_truth(
                              conn, c, sess, room_id=locs.get(c),
                              now_min=now_min, M=M)),
                          "pose_with": idle_engine.pose_of(c)}
            except Exception as exc:
                print(f"[body_truth] post body skipped for {c}: {exc}")
    except Exception as exc:
        print(f"[body_truth] post bodies skipped: {exc}")
    return out
