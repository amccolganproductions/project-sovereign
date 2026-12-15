"""ONE PRESENCE PAYLOAD (epic on-foot P1.1): who stands with the lord, and how, said the same way
indoors and out.

The store was always one (idle_engine's follow notes and _held_poses, pose_book); the payloads were
two. GET /api/room grew every companion, service and bearing field while the street's
/api/world/settlement/{id}/life kept a thinner row from three inline builders and no `player`
block, so a wife walked out of the keep on the lord's arm and the street could not say so.

POST-MASKING (plan amendment R13): every function here runs AFTER the caller's sight and identity
masks (main._mask_sight / _mask_identity) and after its crowd is assembled. It reads the masks
off the rows and never undoes them: an unidentified shape gets no service flags, a silhouette no
bearing and no posture line, and top_role keeps main._room_top_roles' own mask.

  enrich_presence_rows  every row: the companion keys, service, bearing, top role, known vampire,
                        and (given a heard set) in_earshot
  apply_truths          the body truth onto the rows: pose, the stance kind, the posture line
  life_truths           /life's body truth: per live node, READ-ONLY (R6)
  build_player_block    the lord's own block: pose, holds, pair, posture, vampire
"""

_ASK = object()

import re

# Coarse visually-observable tags preserved when `met` is False so 3D market,
# sleep, street, watch and crowd placement keeps working without leaking private intents.
_VISUAL_ACTIVITIES = frozenset({
    # Market, cookshop, trade & town streets
    "At the market", "Dinner at the market", "Overseeing the market",
    "At a cookshop", "About the streets", "About the lane",
    "At their labours", "In the fields", "Taking the evening air",
    "Taking the air", "Tending their trade", "About the town's business",
    "Walking the bounds", "about their business",
    # Watch & outdoor posts
    "On watch", "On patrol", "Walking the watch",
    "Keeping the gate", "Walking the walls", "At the butts", "Walking the works",
    # Town errands (street_crowd.ERRAND_KINDS)
    "Fetching water", "At the well", "Fetching bread", "At the baker's",
    "Carrying grain to the mill", "At the mill",
    "Delivering wares", "Handing over wares",
    # Fair, feast processions & holy-day exterior gathering
    "At the ale on the green", "Visiting the fair", "Come in to market",
    "Keeping the contests at the green", "Calling the market",
    "In the procession", "Leading the procession", "In the funeral procession",
    "Gathering for the office", "After the office",
    # Village green & manor court
    "Playing on the green", "Playing in the lane",
    "Holding the manor court", "Before the manor court", "At the manor court",
    # Public justice
    "In the stocks", "In the stocks on the green", "Brought to the lash on the green",
    "Watching the stocks on the green", "Watching the flogging on the green",
    "Watching the hanging on the green",
    # Directly observable company / walking with the lord
    "in your company", "walking with you", "leading the way", "waiting at the muster",
})
_VISUAL_ACT_RX = re.compile(
    r"asleep|abed|\b(drill|drilling|sparring|at arms practice)\b| in the square$", re.I)


def visible_activity(activity, met):
    """Mask private schedule/intent strings for unmet strangers (#23)."""
    if met:
        return activity
    if not activity:
        return None
    s = str(activity).strip()
    if s in _VISUAL_ACTIVITIES or _VISUAL_ACT_RX.search(s):
        return s
    return None

# The wire pose of a body nobody has placed (GET /api/room's `_FREE`).
FREE = {"station_id": None, "asset_id": None, "slot": None, "kind": None, "verb": None,
        "furniture_name": None, "source": "free", "sharing": []}


def company_fields(cid, tails, leaders, *, conn=None, outdoor=False):
    """The companion keys of one soul, from the one store (idle_engine)."""
    from db import idle_engine as _ie_r
    return {
        "following_you": cid in tails,
        "following_cid": _ie_r.following_target(cid),
        # Arm-in-arm: same tail, staged at the side, not the heel.
        "abreast": _ie_r.abreast_of(cid),
        # A held joint pose (the pose epic): the client sets the
        # posture and holds the pair together until it breaks.
        "pose_with": _ie_r.pose_of(cid),
        # The WALKING hold she is in, either side ('arm' |
        # 'hold_hands' | null; idle_engine.WALKING_HOLDS) - the
        # client's hold lock reads this, not pose_with (plans/
        # walk-together.md P1).
        "hold": _ie_r.walking_hold_verb(cid),
        "leading_you": cid in leaders,
        "lead": _ie_r.lead_info(cid, conn=conn, outdoor=outdoor),
    }


def enrich_presence_rows(conn, pid, rows, *, silhouettes=frozenset(), heard=None,
                         sneaking_ids=None, page_cid=_ASK, M=None, outdoor=False):
    """Every presence row (GET /api/room's roster, /life's people, the travel column's riders)
    gains the same keys, read the same way. `heard`: the in_earshot set (earshot.heard_now), or
    None to leave in_earshot to a later mark_earshot. `sneaking_ids`: set `sneaking` from it
    (/life; /api/room keeps its fort-scoped read). `M`: the live main (top_role).
    `outdoor=True`: resolve a live lead's destination Room id to its Structure id (/life)."""
    from db import idle_engine as _ie_r
    try:
        tails, leaders = set(_ie_r.player_tails()), set(_ie_r.player_leaders())
    except Exception:
        tails, leaders = set(), set()
    for r in rows:
        r.update(company_fields(r["id"], tails, leaders, conn=conn, outdoor=outdoor))
        if sneaking_ids is not None:
            r["sneaking"] = r["id"] in sneaking_ids
    if heard is not None:
        mark_earshot(rows, heard)

    # Your bound servant answers to you alone (travel epic M5): the
    # client's page menu keys off this flag. The valet epic adds the
    # duty state (menu wording, HUD chip) and marks ANY attendant
    # standing in their lord's room, so the client corner-places the
    # shadows instead of parking them at hearths and benches.
    # (on-foot P1.1: after the masks now - a soul he cannot put a name to
    # keeps the identity mask's blank flags, code review B2.)
    if page_cid is _ASK:
        try:
            from db.household_generator import page_of as _page_of
            page_cid = _page_of(conn, pid)
        except Exception:
            page_cid = None
    try:
        from db import valet_engine as _ve
        _sv_pairs = _ve.serves_pairs(conn)
        if _sv_pairs:
            _v_now = _ve._now_abs(conn)
            # The page's waking service for this DATE (room lighting).
            if _ve.duty_hour_at(_v_now):
                _here = {rn["id"] for rn in rows}
                _here.add(pid)
                for _n in rows:
                    _v_lord = _sv_pairs.get(_n["id"])
                    if _v_lord and _v_lord in _here and not _n.get("unidentified"):
                        _n["in_attendance"] = True
    except Exception:
        pass
    if page_cid:
        for _n in rows:
            if _n["id"] == page_cid and not _n.get("unidentified"):
                _n["serves_you"] = True
                try:
                    from db import valet_engine as _ve2
                    _n["page_state"] = _ve2.page_state_word(conn, page_cid)
                except Exception:
                    pass

    # BEARING (parley-ui): the temporary states a watcher can see on a
    # body today (Drunk, Tipsy, Wounded...), for the folio's cast cards.
    # The dossier's gate (player_api: `cid == pid or seen_now or (close
    # and tier >= 1)`): everyone on this roster shares the lord's room,
    # so seen_now holds — EXCEPT a shape in the dark, which is not seen,
    # and whose bearing would say which shape it is. Read through the
    # one reader of the temp_traits column (it carries expiries).
    try:
        from db import temp_traits_engine as _tte_room
        from db import drama_engine as _de_bear_room
        _now_bear_room = _de_bear_room.now_abs(conn)
        _bear_ids = [_e["id"] for _e in rows
                     if _e.get("id") and _e["id"] not in silhouettes and _e["id"] != pid]
        _bear_map = (_tte_room.get_active_temp_traits_bulk(
            conn, _bear_ids, _now_bear_room) if _bear_ids else {})
        for _e in rows:
            if _e["id"] in silhouettes or _e["id"] == pid:
                _e["bearing"] = []
                continue
            _e["bearing"] = sorted({
                str(_t.get("trait")) for _t in
                _bear_map.get(_e["id"], ())
                if _t.get("trait")})
    except Exception as _bbx:
        print(f"[room] bearing skipped: {_bbx}")

    # TOP ROLE (parley-ui): the cast card's one role line ("Wife",
    # "Steward", "Page"), read AFTER the dark masks above so a shape or
    # an unidentified soul carries none. Batched and fail-soft.
    if M is not None and hasattr(M, "_room_top_roles"):
        M._room_top_roles(conn, pid, rows)

    # VAMPIRES (R6): `known_vampire` on a soul the lord KNOWS to be one
    # (handshake.knows_vampire — a learned fact or the secret's known_to),
    # so the talk's "Offer your throat" can show. Only vampires are asked
    # (one read), and the key rides only when true: a mortal's row, and a
    # vampire he does not know, carry nothing.
    try:
        _rn_ids = [rn.get("id") for rn in rows if rn.get("id")]
        if _rn_ids:
            from db import handshake as _hs_kv
            from db import vampire as _vamp_kv
            _kv_res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, c.hidden_traits ORDER BY c.id",
                {"ids": _rn_ids})
            _kv_vamps = set()
            while _kv_res.has_next():
                _kv_c, _kv_h = _kv_res.get_next()
                if _vamp_kv.is_vampire(_kv_h):
                    _kv_vamps.add(_kv_c)
            for rn in rows:
                if rn.get("id") in _kv_vamps and _hs_kv.knows_vampire(
                        conn, pid, rn["id"]):
                    rn["known_vampire"] = True
    except Exception as _kvx:
        print(f"[room] known_vampire skipped: {_kvx}")
    return rows


def mark_earshot(rows, heard):
    """`in_earshot` on every row (R7): may the lord's talk be heard by her now."""
    heard = set(heard or ())
    for r in rows:
        r["in_earshot"] = r["id"] in heard


def apply_truths(conn, rows, truths, pid, silhouettes=frozenset()):
    """The body truth (body_truth.resolve_room) onto the rows -> (player_pose, player_posture).
    Moved from GET /api/room's binding; /life passes life_truths'."""
    from db import body_truth as _body_truth
    for _e in rows:
        if _e.get("held"):
            # THE HELD BODY IS THE SENTENCE'S, NOT THE BOOK'S (on-foot P2.1b, R-W2 #6):
            # a prisoner in the stocks or kneeling for the lash is never booked (R1: /life
            # writes nothing); keep dress_street's posture with a FREE wire pose so
            # reconcileBook agrees across polls until hold_hi passes.
            _hp = _e.get("posture")
            _e["pose"] = {
                **FREE,
                "kind": _hp,
                "ground": "ground" if _hp in ("seat", "rest", "kneel") else None,
                "sharing": [],
            }
        else:
            _e["pose"] = (_body_truth.wire_pose(truths.get(_e["id"])) or FREE)
    player_pose = (_body_truth.wire_pose(truths.get(pid)) or FREE)
    # His floor spot rides along (pose_store keeps x/z only) for
    # the client's reload; additive.
    try:
        from db import pose_store as _ps_pp
        _fp = _ps_pp.get_pose(conn, pid) or {}
        player_pose = {**player_pose, "x": _fp.get("x"),
                       "z": _fp.get("z"), "floor_ref": _fp.get("ref")}
    except Exception:
        pass
    # THE FOLIO'S POSTURE LINE (parley-ui): the body truth's own
    # phrase ("seated on the stool", "lying on the bed,
    # resting") — the same words the dialogue prompt states, so
    # the cast card and the talk cannot disagree. A shape in the
    # dark has no line: the card shows a shape, not a body.
    # `posture` stays the stance KIND the wisps are placed by.
    for _e in rows:
        if _e.get("held"):
            _e["posture_line"] = None
            continue
        _tr = truths.get(_e["id"]) or {}
        # ...and the stance KIND agrees with the body truth: the
        # schedule's word ("seat" at leisure) with no seat free is
        # a body pose_book stood up (bug inbox 10-31: the client
        # read "seat" and perched him on a bed's foot). Only a
        # stance the schedule named is corrected; None stays None.
        if _e.get("posture") and _tr.get("posture"):
            _e["posture"] = _tr["posture"]
        _e["posture_line"] = (
            None if _e["id"] in silhouettes
            else ((_tr.get("state") or {}).get("phrase") or None))
    _ptr = truths.get(pid) or {}
    player_posture = {
        "posture": _ptr.get("posture") or "stand",
        "posture_line": ((_ptr.get("state") or {}).get("phrase") or None),
    }
    return player_pose, player_posture


def life_truths(conn, pid, rows, locations, M=None, near=None):
    """(R6) The street's body truth: one body_truth.resolve_room per LIVE node the rows stand on
    (the street, the drawn bailey, the hamlet; the lord's own node too), READ-ONLY - a poll
    never writes the pose book (write=False; pose_book.resolve_room's read-only look).
    `near`: resolve only the nodes where one of these stands (his earshot, his company): a
    castle's grounds are a dozen bailey rooms at ~10 ms a room, polled every few seconds, and a
    card beyond earshot is never shown. A row on a node left out is absent from the result."""
    from db import body_truth as _bt
    from db import drama_engine as _de
    now = _de.now_abs(conn)
    acts = {r["id"]: r.get("activity") for r in rows}
    acts[pid] = None
    attending = _bt.attending_of(rows)
    by_node = {}
    for r in rows:
        by_node.setdefault(locations.get(r["id"]), []).append(r["id"])
    if pid and locations.get(pid):
        by_node.setdefault(locations.get(pid), []).append(pid)
    want = None if near is None else {locations.get(c) for c in set(near) | {pid}}
    truths = {}
    for node, cids in by_node.items():
        if not node or (want is not None and node not in want):
            continue
        try:
            got, _bound = _bt.resolve_room(conn, node, cids, now, M=M, activity_of=acts,
                                           write=False, player_ids=[pid] if pid else [],
                                           attending=attending, locations=locations)
            truths.update(got)
        except Exception as exc:
            print(f"[life] the body truth skipped for {node}: {exc}")
    return truths


def player_of(conn, pid):
    """The lord as build_player_block reads him where no roster fetched him (/life, the column)."""
    res = conn.execute("MATCH (c:Character {id: $id}) RETURN c.hidden_traits", {"id": pid})
    return {"id": pid, "hidden_traits": res.get_next()[0] if res.has_next() else None}


def player_stealth_wardrobe(conn, pid, M=None):
    """Player hood, stain, and light-exposure fields shared by /api/player/hud
    and /api/room player payloads."""
    out = {"has_hood": False, "hood_up": False, "stained_worn": [],
           "stained_carried": [], "light_level": None, "carrying_light": False}
    if conn is None or not pid:
        return out
    try:
        from db import outfit_store as _os_sw
        rec = _os_sw.load_outfit(conn, pid)
        if rec:
            out["has_hood"] = bool(rec.get("has_hood"))
            out["hood_up"] = bool(rec.get("hood_up"))
    except Exception:
        pass
    try:
        from db import wardrobe as _wd_sw
        out["stained_worn"] = _wd_sw.worn_stains(conn, pid)
        out["stained_carried"] = _wd_sw.carried_stains(conn, pid)
    except Exception:
        pass
    try:
        _lm = M
        if _lm is None:
            import mainref
            _lm = mainref.live_main()
        if _lm is not None and hasattr(_lm, "player_light_level"):
            out["light_level"] = _lm.player_light_level(pid)
    except Exception:
        pass
    try:
        from db import light_kit as _lk_sw
        out["carrying_light"] = bool(_lk_sw.carried_light(conn, pid))
    except Exception:
        pass
    return out


def build_player_block(conn, player, rows, *, pose=None, posture=None, sneaking=False, M=None):
    """The lord's own block (moved from GET /api/room's return, which adds his name, role, rank,
    figure and body): his pose, his holds, his pair as THESE rows name its partners, his stance
    and its line, and his vampire flags. `M`: the live main (its pair and vampire readers)."""
    from db import idle_engine as _ie_r
    # The lord's own held pair for the state strip, with the partners'
    # names AS THIS ROSTER SHOWS THEM (masked strangers stay masked).
    player_pair = None
    try:
        from db import bind_gate as _bg_r
        from db import handshake as _hs_r
        _pw = _bg_r.bound_pose(player["id"]) or _ie_r.pose_of(player["id"])
        if _pw:
            _shown = {rn["id"]: rn.get("name") for rn in rows}
            player_pair = {
                "verb": _pw.get("verb"),
                "partners": list(_pw.get("partners") or []),
                "names": [_shown.get(c) or "someone"
                          for c in (_pw.get("partners") or [])],
                # THE BIND (db/bind_rules): the hold's shape and whose
                # change made it, who sits on whom, its nature, the
                # positions a `shift` may take now, and whether the lord
                # is the MAN of a coupling (his let-go is a choice:
                # withdraw | finish; anyone else's is a plain end).
                "variant": _pw.get("variant"),
                "variant_by": _pw.get("variant_by"),
                "moved_by": _pw.get("moved_by"),
                # who-moves audit 2026-10-12: who OFFERED the hold.
                "approach_by": _pw.get("approach_by"),
                "on": _pw.get("on"),
                "nature": _pw.get("nature") or "tender",
                "shift_dos": _bg_r.shift_options(conn, player["id"]),
                # which positions those are (standing / lap / lying /
                # kneeling): the wheel and the folio label them by it (BG-b)
                "shift_ctx": _bg_r.shift_context_now(conn, player["id"]),
                "finish_choice": _bg_r.chooses_finish(conn, player["id"]),
                # THE CHILD DEED'S GATE (handshake.lie_together_open):
                # the Offer drawer shows Lie together while this is true
                # (an intimate hold; under fade, any hold he shares).
                # bf1107 same_sex_intercourse: and only for a man and a
                # woman (the Intercourse tile stays shut for two of one sex).
                "lie_together_open": bool(
                    _hs_r.lie_together_open(_pw, M.read_intimacy_setting())
                    and any(_hs_r.opposite_sex(conn, player["id"], _c)
                            for _c in (_pw.get("partners") or []))),
                # The partners' sex as a body shows it (the strip says
                # "on his lap"): the graph's gender, one per partner.
                "genders": [M._gender_of(conn, c)
                            for c in (_pw.get("partners") or [])],
            }
    except Exception as _ppx:
        print(f"[room] player pair skipped: {_ppx}")
    posture = posture or {"posture": None, "posture_line": None}
    _vamp = getattr(M, "_player_is_vampire", None)
    _bite = getattr(M, "_player_bite_barred_hours", None)
    return {
        "id": player["id"],
        "sneaking": sneaking,
        # The player shipped no posture at all before this — which is
        # why their own wisp was the one body the client could not
        # reconcile against the server.
        "pose": pose,
        # The player's held joint pose — the client's reconcile must
        # NOT stand a hugging player back up on a roster refresh.
        "pose_with": _ie_r.pose_of(player["id"]),
        # Every soul the lord walks with (arm AND hand) - the
        # client's approach/hold-lock reads it (who-moves audit
        # 2026-10-12).
        "walking_partners": list(_ie_r.walking_hold_partners(player["id"])),
        # The folio's state strip (parley-ui): his stance kind and the
        # body truth's own phrase for it, and his held pair with the
        # partners' names as this roster shows them.
        "posture": posture["posture"],
        "posture_line": posture["posture_line"],
        "pair": player_pair,
        # VAMPIRES (R7): the right-click "Feed on them" reads this.
        # Hidden traits reach the client only for the PLAYER's own
        # soul — a bool about him, never an NPC's.
        "is_vampire": bool(_vamp(player)) if _vamp else False,
        # V9: hours left on his failed-bite cooldown (0 = free) —
        # the menu entry and the Bite tile show it barred.
        "bite_barred_hours": int(_bite(player)) if _bite else 0,
        **player_stealth_wardrobe(conn, player["id"], M=M),
    }


def _age_years(dob, today) -> int:
    if dob and today:
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return 30


def look_fields(conn, cid, pid, lod=2, met=False, *,
                phys=None, gender=None, age=None, ptraits=None,
                today=None, include_body=True):
    """ONE look builder (on-foot P2.1a, G#33): `{figure, body}` from
    `physique.figure_of` + `body_bake.body_for`. Pre-fetched `(phys, gender,
    age, ptraits)` skip extra Kuzu reads on hot loops; omitting them reads
    the Character row once. `include_body=False` computes `figure` only."""
    from db import body_bake
    from db import physique as physique_mod

    if phys is None and gender is None and age is None and ptraits is None and conn is not None and cid:
        if today is None:
            try:
                _gr = conn.execute("MATCH (g:GameState) RETURN g.current_date")
                today = _gr.get_next()[0] if _gr.has_next() else None
            except Exception:
                today = None
        _cr = conn.execute(
            "MATCH (c:Character {id: $cid}) RETURN c.dob, c.gender, "
            "c.physical_traits, coalesce(c.physique, '')",
            {"cid": str(cid)},
        )
        if _cr.has_next():
            _dob, gender, ptraits, phys = _cr.get_next()
            age = _age_years(_dob, today)

    # Every soul is a body (bug inbox 10-20: an unmet child was drawn
    # adult-sized with no figure); figure_of leaks only age_bucket.
    p_dict = phys if isinstance(phys, dict) else physique_mod.get_physique(phys)
    fig = physique_mod.figure_of(
        p_dict, gender, 30 if age is None else age, list(ptraits or []),
    )
    want_body = bool(include_body and (met or (pid and str(cid) == str(pid))))
    body = body_bake.body_for(conn, cid, lod) if (want_body and conn is not None) else None
    return {"figure": fig, "body": body}


def bodies_payload(conn, node_id, pid):
    """ONE bodies payload (on-foot P2.1a / Epic 2.5 B2): unburied bodies on
    `node_id` (one node id or an iterable of node ids) with `{cid, name, state,
    since_min, figure, body, station, is_noble, x?, z?}`. Read-only (R1): writes
    nothing. Met/kin/player dead emit `body` for 3D rendering; unmet strangers
    stay bodiless ghosts (`body: None`) per fog-of-war."""
    _room_bodies = []
    try:
        from db import bodies as _bodies_room
        _room_bodies = list(_bodies_room.bodies_in(conn, node_id) or [])
    except Exception:
        return []
    # THE BODY'S LOOK (Epic B, B6-ui): the client lays each body as the
    # same ghost figure a roster entry draws, so it needs the same
    # `figure` bundle, read from the dead Character. A stranger's body is
    # named by its station, as the living stranger was (never the name
    # the lord never learned). Guarded per body: a bad row loses its look
    # and keeps its place.
    if not _room_bodies:
        return _room_bodies
    _bd_today = None
    try:
        _bd_g = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        _bd_today = _bd_g.get_next()[0] if _bd_g.has_next() else None
    except Exception:
        _bd_today = None
    _cids = [b["cid"] for b in _room_bodies if b.get("cid")]
    _char_map = {}
    _met_ids = set()
    _named_ids = set()
    _kin_ids = set()
    _has_kn = False
    _pid_s = str(pid) if pid else ""
    if _cids:
        try:
            _res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, c.dob, c.gender, c.physical_traits, "
                "coalesce(c.physique, ''), c.roles, coalesce(c.is_noble, false)",
                {"ids": _cids},
            )
            while _res.has_next():
                _row = _res.get_next()
                _char_map[_row[0]] = _row[1:]
        except Exception as _bqx:
            print(f"[body] room look batch skipped: {_bqx}")
        if _pid_s:
            try:
                _mres = conn.execute(
                    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(c:Character) "
                    "WHERE c.id IN $ids RETURN DISTINCT c.id",
                    {"pid": _pid_s, "ids": _cids},
                )
                while _mres.has_next():
                    _met_ids.add(_mres.get_next()[0])
            except Exception as _bmx:
                print(f"[body] room met batch skipped: {_bmx}")
            try:
                from db import outfit_store as _os_bd
                if _os_bd.has_table(conn, "KNOWS_NAME"):
                    _nres = conn.execute(
                        "MATCH (p:Character {id: $pid})-[:KNOWS_NAME]->(c:Character) "
                        "WHERE c.id IN $ids RETURN DISTINCT c.id",
                        {"pid": _pid_s, "ids": _cids},
                    )
                    while _nres.has_next():
                        _named_ids.add(_nres.get_next()[0])
                    from db import name_knowledge as _nk_bd
                    if _nk_bd._MASKS:
                        _named_ids -= {s for (v, s) in _nk_bd._MASKS if v == _pid_s}
                    _has_kn = True
            except Exception as _bnx:
                print(f"[body] room name batch skipped: {_bnx}")
            try:
                _kres = conn.execute(
                    "MATCH (p:Character {id: $pid})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(c:Character) "
                    "WHERE c.id IN $ids RETURN DISTINCT c.id",
                    {"pid": _pid_s, "ids": _cids},
                )
                while _kres.has_next():
                    _kin_ids.add(_kres.get_next()[0])
                from db import outfit_store as _os_kw
                if _os_kw.has_table(conn, "WIDOW_OF"):
                    _wres = conn.execute(
                        "MATCH (p:Character {id: $pid})-[:WIDOW_OF]-(c:Character) "
                        "WHERE c.id IN $ids RETURN DISTINCT c.id",
                        {"pid": _pid_s, "ids": _cids},
                    )
                    while _wres.has_next():
                        _kin_ids.add(_wres.get_next()[0])
            except Exception as _bkx:
                print(f"[body] room kin batch skipped: {_bkx}")
    from db import outfit_store as _os_bd_st
    from db.name_knowledge import stranger_descriptor as _bd_sdesc
    for _bd in _room_bodies:
        try:
            _info = _char_map.get(_bd["cid"])
            if _info is None:
                continue
            _dob, _gender, _ptr, _phys, _broles, _bnoble = _info
            _bage = _age_years(_dob, _bd_today)
            if _bd.get("state") == "bier":
                _bd["on_bier"] = True
            _cid_b = _bd["cid"]
            _met_body = bool(
                _pid_s and (
                    _cid_b == _pid_s
                    or _cid_b in _kin_ids
                    or _cid_b in _met_ids
                )
            )
            _look = look_fields(
                conn, _cid_b, pid, 2, _met_body,
                phys=_phys, gender=_gender, age=_bage, ptraits=_ptr,
                include_body=_met_body,
            )
            _bd["figure"] = _look["figure"]
            _bd["body"] = _look["body"]
            _bd["is_noble"] = bool(_bnoble)
            _bd["station"] = _os_bd_st.station_kind(bool(_bnoble), list(_broles or []), None)
            _known_body = bool(
                _pid_s and (
                    _cid_b == _pid_s
                    or _cid_b in _kin_ids
                    or (_cid_b in _met_ids and (not _has_kn or _cid_b in _named_ids))
                )
            )
            if not _known_body:
                _bd["name"] = _bd_sdesc(
                    list(_broles or []), _gender, _bage, is_noble=bool(_bnoble))
        except Exception as _bd_exc:
            print(f"[body] room look skipped for {_bd.get('cid')}: {_bd_exc}")
    return _room_bodies


def graves_payload(conn, node_id, pid):
    """Read-only buried graves payload for `/api/room` (crypt/chapel) and `/life`
    (churchyard): `[{cid, name, born, died, cause, age, place, epitaph, is_noble, x?, z?}]`."""
    try:
        from db import graves as _graves
        return _graves.list_graves(conn, node_id, pid=pid)
    except Exception as _gexc:
        print(f"[graves] payload skipped for {node_id}: {_gexc}")
        return []
