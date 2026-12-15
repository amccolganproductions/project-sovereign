"""
knights_make.py — How a knight is made (Knights epic, Phase P2).

Owns:
  - dub(conn, lord_id, cid, day, how='ceremony'|'field', witnesses=()) -> dict
      The one dubbing door: prefixes 'Sir ' to c.name if absent; adds
      'Household Knight' to c.roles and removes 'Squire'/'Page' (clearing
      serves_cid and calling household_roles.reassign when he was a squire);
      sets c.is_noble=True and c.home_id to the lord's keep/fort; assigns a
      sleeping bed via knights.assign_bed_for and syncs the retinue via
      knights.sync; records the 'knighting' deed via deeds.record (actor=cid
      as 'knight', roles={lord_id: 'lord'}, witnesses); shifts esteem via
      virtues.judge and warms opinion/trust; proclaims via herald.proclaim when
      the lord has a herald; resolves any active ceremony EventNode, closes
      ceremony guests via guests.close, and schedules a same-day hall feast
      (feast_revel at hour 16) when how == 'ceremony'.

  - schedule_ceremony(conn, lord_id, cid, day_ord, hour, guest_ids) -> dict
      Creates an EventNode of type 'knighting' in the lord's Great Hall at
      day_ord * 1440 + hour * 60 (duration 60 min, grace 120 min), refusing a
      duplicate active ceremony via ceremony_for(conn, cid), enforcing
      day_ord - today >= max(1, guests.min_lead_days(conn, seat_fort, guest_ids)),
      and dispatching guest invitations via guests.invite.

  - ceremony_for(conn, cid) -> event_id | None
      Returns the event_id of an active ('scheduled', 'gathering', 'open')
      knighting ceremony for `cid`, or None.

  - ceremony_tick(conn, abs_minute)
      Calls guests.tick(conn, abs_minute); cancels ceremonies whose candidate
      died, was captured, marched to war, or departed (releasing any vigil
      hold, calling guests.close, matters.bump_epoch, word.send_word); holds
      the candidate in the seat's chapel (or great hall) from 21:00 the night
      before to 06:00 on the ceremony day via order_engine.give_order +
      idle_engine._begin_goto (re-issuing on reload mid-vigil, Edge Guard 9);
      and advances gathering / 2-hour grace lapse via appointment_engine.

  - let_go(conn, lord_id, cid, day)
      Passes on dubbing a squire who turned 21 (or dismisses a worthy/lapsed
      card, or lets go a sworn hall knight when set_retinue lowers the count).

  - raise_worthy(conn, lord_id, cid, day) & on_player_battle(conn, war_id, rode_cids, day)
      Raises a non-knight household man who proved himself in battle into a
      knight_raise:{cid} matter card and sends marshal word.

  - hedge_knight_offer(conn, lord_id, day) -> dict
      Mints a dubbed hedge knight at the gatehouse, lodges him for 3 days via
      guests.lodge(..., 'hedge_knight', day + 3, ref_id=f'knight_offer:{cid}'),
      sends word, and opens the knight_offer:{cid} matter card.
"""

import datetime
import json
import zlib


# ---------------------------------------------------------------------------
# Low-level DB helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _now_abs(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn) or 0)
    except Exception:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if row and row[0]:
            return int(row[0].toordinal()) * 1440 + int(row[1] or 0)
        return 0


def _today_ord(conn):
    n = _now_abs(conn)
    if n > 0:
        return n // 1440
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        return int(row[0].toordinal())
    return datetime.date(1066, 1, 1).toordinal()


def _game_date(conn, day_ord=None):
    if day_ord is not None and int(day_ord or 0) > 0:
        try:
            return datetime.date.fromordinal(int(day_ord))
        except Exception:
            pass
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0]:
        return row[0]
    return datetime.date(1066, 1, 1)


def _name_of(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _alive(conn, cid):
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def _imprisoned(conn, cid):
    if not cid:
        return False
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid) is not None:
            return True
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (:Character {id: $c})-[r:PRISONER_OF]->() "
                         "RETURN r.since_day ORDER BY r.since_day LIMIT 1",
                   {"c": cid})
        if row is not None:
            return True
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.gaoled_until_day, 0)", {"c": cid})
        if row and int(row[0] or 0) > _today_ord(conn):
            return True
    except Exception:
        pass
    return False


def _in_war_field(conn, cid):
    """True when `cid` is away with a war host (`war_engine.away_cids` or a
    live `HostNode`)."""
    if not cid:
        return False
    try:
        from db import war_engine
        if cid in war_engine.away_cids(conn):
            return True
    except Exception:
        pass
    try:
        for cmd, kn_raw, lv_raw in _rows(
            conn,
            "MATCH (h:HostNode) WHERE h.state <> 'disbanded' "
            "RETURN coalesce(h.commander_cid, ''), coalesce(h.knights, ''), coalesce(h.levy, '')",
        ):
            if cmd == cid:
                return True
            for raw in (kn_raw, lv_raw):
                if raw:
                    try:
                        if cid in json.loads(raw):
                            return True
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    return False


def _is_household_knight(conn, cid):
    """True when `cid` serves a hall as a sworn `Household Knight` - unlike
    _is_knight, a roaming hedge knight (spurs, no hall) is NOT one."""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    return bool(row) and "Household Knight" in list(row[0] or [])


def _is_knight(conn, cid):
    """True when `cid` already holds knightly spurs (`Household Knight` or
    `Knight` in roles)."""
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    if not row:
        return False
    roles = list(row[0] or [])
    return ("Household Knight" in roles) or ("Knight" in roles)


def _age_of(conn, cid, today=None):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})
    dob = row[0] if row else None
    if not dob:
        return None
    if isinstance(dob, str):
        try:
            dob = datetime.date.fromisoformat(dob[:10])
        except Exception:
            pass
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if not isinstance(dob, datetime.date):
        return None
    g = today if isinstance(today, datetime.date) else _game_date(conn, today)
    return g.year - dob.year - ((g.month, g.day) < (dob.month, dob.day))


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _cx(ctx, key, compute):
    """Request-scoped reuse (menus-perf P5): `ctx` is a plain dict made by one caller for ONE request
    (offer_eligibility.eligible / one) and dropped with it; None = compute every time, as ever. Never
    store a ctx anywhere that outlives the request: nothing here is invalidated by a write."""
    if ctx is None:
        return compute()
    if key not in ctx:
        ctx[key] = compute()
    return ctx[key]


def _lord_top_title(conn, lord_id, ctx=None):
    if not lord_id:
        return None
    return _cx(ctx, ("top", lord_id), lambda: _lord_top_title_raw(conn, lord_id))


def _lord_top_title_raw(conn, lord_id):
    try:
        from db import lieges
        tid = lieges.top_title(conn, lord_id)
        if tid:
            return tid
    except Exception:
        pass
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id ORDER BY t.id LIMIT 1",
        {"c": lord_id},
    )
    return row[0] if row else None


def _lord_seat_fort(conn, lord_id, ctx=None):
    """Resolve the seat Fortification id for `lord_id` (a Character id or a
    TitleNode id)."""
    if not lord_id:
        return ""
    return _cx(ctx, ("seat", lord_id), lambda: _lord_seat_fort_raw(conn, lord_id, ctx))


def _lord_seat_fort_raw(conn, lord_id, ctx=None):
    from db import knights
    top_tid = _lord_top_title(conn, lord_id, ctx)
    if top_tid:
        f = knights.seat_fort_of(conn, top_tid, holder_cid=lord_id)
        if f:
            return f
    f = knights.seat_fort_of(conn, lord_id, holder_cid=lord_id)
    if f:
        return f
    try:
        from db.household_generator import _fort_around
        return _fort_around(conn, lord_id) or ""
    except Exception:
        return ""


def _sync_lord_knights(conn, lord_id):
    """Sync the military cache for `lord_id`'s titles."""
    from db import knights
    top_tid = _lord_top_title(conn, lord_id)
    if top_tid:
        knights.sync(conn, None, top_tid)
    knights.sync_player_titles(conn)


def _shift_edge(conn, a_id, b_id, rel_table, delta):
    """Safely shift OPINION_OF or TRUST_OF from `a_id` to `b_id` by `delta`."""
    if not a_id or not b_id or a_id == b_id or not delta:
        return
    try:
        row = _one(conn, f"MATCH (a:Character {{id: $a}})-[r:{rel_table}]->"
                         f"(b:Character {{id: $b}}) RETURN r.score",
                   {"a": a_id, "b": b_id})
        if row is not None:
            ns = max(-100, min(100, int(row[0] or 0) + int(delta)))
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{rel_table}]->"
                         f"(b:Character {{id: $b}}) SET r.score = $s",
                         {"a": a_id, "b": b_id, "s": ns})
        else:
            ns = max(-100, min(100, int(delta)))
            conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                         f"CREATE (a)-[:{rel_table} {{score: $s}}]->(b)",
                         {"a": a_id, "b": b_id, "s": ns})
    except Exception as exc:
        print(f"[knights_make] edge shift {rel_table} skipped: {exc}")


HORSE_AND_HARNESS_COST = 240  # 240d = £1 for a raised guard's horse and harness
HEDGE_KNIGHT_FEE = 60         # 60d = 5s hiring fee for a hedge knight at the gate

_GUARD_ROLES_TO_STRIP = (
    "Guard",
    "Gate Guard",
    "Guard Sergeant",
    "Watch Sergeant",
    "Watchman",
    "Man-at-Arms",
    "Soldier",
)

_COUNCIL_OFFICE_ROLES = {
    "marshal",
    "steward",
    "chancellor",
    "spymaster",
    "chaplain",
    "court chaplain",
    "captain of the guard",
}


def _kin_ids(conn, cid):
    """Living close kin (parents, children, spouses, siblings via shared parent)."""
    if not cid:
        return []
    out = set()
    for (k,) in _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false RETURN k.id ORDER BY k.id",
        {"c": cid},
    ):
        if k and k != cid:
            out.add(k)
    for (sib,) in _rows(
        conn,
        "MATCH (c:Character {id: $c})<-[:IS_PARENT_OF]-(p:Character)-[:IS_PARENT_OF]->(s:Character) "
        "WHERE coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id",
        {"c": cid},
    ):
        if sib and sib != cid:
            out.add(sib)
    return sorted(out)


def _check_retinue_cap(conn, lord_id, exclude_cid=None):
    """Return `(has_room, count, cap)` for `lord_id`'s sworn knight roster.
    The player's knights have no cap (K1): `has_room` is always `True` and
    `cap` is `None`."""
    from db import finance_engine as fe
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    top_tid = _lord_top_title(conn, lord_id) if lord_id else None
    if not top_tid:
        return True, 0, None
    st = fe._load_state(conn)
    knights.migrate_player(conn, st, top_tid)
    knights.sync(conn, st, top_tid)
    ros = knights.roster(conn, top_tid, state=st)
    count = sum(
        1 for k in ros
        if k.get("duty") != "captive" and k.get("cid") and k.get("cid") != exclude_cid
    )
    return True, count, None


def _spend_coin(conn, lord_id, pence, dst, why, day_ord=None):
    """Charge `pence` through `purse.transfer`, drawing from the lord's top
    TitleNode chest first and falling back to the lord's personal purse.
    Returns `(ok, paid_pence)`."""
    from db import purse

    pence = int(pence or 0)
    if pence <= 0:
        return True, 0
    lord_id = str(lord_id or _player_id(conn) or "")
    top_tid = _lord_top_title(conn, lord_id) if lord_id else None
    title_ep = (purse.TITLE, top_tid) if top_tid else None
    char_ep = (purse.CHAR, lord_id) if lord_id else None

    title_bal = purse.balance(conn, title_ep) if title_ep else 0
    char_bal = purse.balance(conn, char_ep) if char_ep else 0
    if title_bal + char_bal < pence:
        return False, 0

    paid = 0
    if title_ep and title_bal > 0:
        take_t = min(pence, title_bal)
        paid += int(purse.transfer(conn, title_ep, dst, take_t, why, day_ord=day_ord) or 0)
    rem = pence - paid
    if rem > 0 and char_ep:
        paid += int(purse.transfer(conn, char_ep, dst, rem, why, day_ord=day_ord) or 0)
    return paid >= pence, paid


WORTHY_MIN_MARTIAL = 9


def _faith_for_knighting(conn, lord_id, cid):
    """Resolve the faith id governing whether women may take spurs for `cid`
    at `lord_id`'s court."""
    from db import religion_catalog as _rc

    c_rel = None
    if cid:
        r = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(rel:ReligionNode) "
            "RETURN rel.id, rel.name ORDER BY rel.id LIMIT 1",
            {"c": str(cid)},
        )
        if r:
            c_rel = str(r[0]) if r[0] else (_rc.id_for_name(str(r[1])) if r[1] else None)

    l_rel = None
    if lord_id:
        for q in (
            "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(rel:ReligionNode) "
            "RETURN rel.id, rel.name ORDER BY rel.id LIMIT 1",
            "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode)"
            "-[:STATE_RELIGION]->(rel:ReligionNode) "
            "RETURN rel.id, rel.name ORDER BY rel.id LIMIT 1",
        ):
            r = _one(conn, q, {"c": str(lord_id)})
            if r:
                l_rel = str(r[0]) if r[0] else (_rc.id_for_name(str(r[1])) if r[1] else None)
                if l_rel:
                    break
        if not l_rel:
            sf = _lord_seat_fort(conn, lord_id)
            if sf:
                try:
                    from db.household_generator import _fort_religion_id
                    l_rel = _fort_religion_id(conn, sf)
                except Exception:
                    pass

    if c_rel and (not l_rel or c_rel == l_rel or l_rel == "rel_catholic"):
        return c_rel
    return l_rel or c_rel or "rel_catholic"


def _faith_allows_female_knights(conn, lord_id, cid):
    """True when a woman `cid` passes the per-soul faith roll for taking spurs:
    `h01(f"knight_sex|{faith_id}|{cid}") < religion_catalog.female_officer_share(faith_id)`."""
    from db import religion_catalog as _rc
    from db.religion import h01 as _rel_h01

    faith_id = _faith_for_knighting(conn, lord_id, cid)
    share = float(_rc.female_officer_share(faith_id))
    return _rel_h01(f"knight_sex|{faith_id}|{cid}") < share


def _commended_cids(conn, make_st=None, ctx=None):
    """Return the set of candidate cids commended by the Marshal in make-state ('commended')."""
    if make_st is None and ctx is not None:
        return _cx(ctx, ("commended",), lambda: _commended_cids(conn))
    if make_st is None:
        _data, make_st = _load_make_state(conn)
    raw = (make_st or {}).get("commended")
    if not raw:
        return set()
    if isinstance(raw, dict):
        out = set()
        for k, v in raw.items():
            if not k:
                continue
            if isinstance(v, dict):
                if v.get("state", "open") not in ("let_go", "lapsed", "declined", "dubbed", "closed", "cancelled"):
                    out.add(str(k))
            elif v:
                out.add(str(k))
        return out
    if isinstance(raw, (list, set, tuple)):
        return {str(x) for x in raw if x}
    return set()


def _add_commended_cid(conn, cid):
    """Add `cid` to make-state `commended` (idempotent)."""
    if not cid:
        return
    data, make = _load_make_state(conn)
    raw = make.get("commended")
    if isinstance(raw, dict):
        raw[str(cid)] = {"state": "open"}
    elif isinstance(raw, list):
        if str(cid) not in raw:
            raw.append(str(cid))
    elif isinstance(raw, (set, tuple)):
        s = set(str(x) for x in raw if x)
        s.add(str(cid))
        make["commended"] = sorted(s)
    else:
        make["commended"] = [str(cid)]
    _save_make_state(conn, data)


def _remove_commended_cid(conn, cid):
    """Remove `cid` from make-state `commended` (rollback helper)."""
    if not cid:
        return
    data, make = _load_make_state(conn)
    raw = make.get("commended")
    if isinstance(raw, dict):
        raw.pop(str(cid), None)
    elif isinstance(raw, list):
        make["commended"] = [str(x) for x in raw if str(x) != str(cid)]
    elif isinstance(raw, (set, tuple)):
        make["commended"] = sorted(str(x) for x in raw if x and str(x) != str(cid))
    _save_make_state(conn, data)


def marshal_judgement(conn, marshal_cid, cid):
    """`(word, band_index)` for how `marshal_cid` judges `cid`'s martial - a
    thin alias over the ONE rule, skills.marshal_judgement (K8; one store, not
    two systems). The index (0..4 on skills.BAND_SLUGS) is what this module's
    callers compare (b_idx >= 2 = seasoned or better)."""
    from db import skills as skills_mod

    if not marshal_cid:
        val = int(skills_mod.skill_of(conn, str(cid or ""), "martial")) if cid else 0
        slug = skills_mod.band_slug(val)
        return (skills_mod.skill_word("martial", val),
                skills_mod.BAND_SLUGS.index(slug))
    word, slug = skills_mod.marshal_judgement(conn, marshal_cid, cid)
    idx = skills_mod.BAND_SLUGS.index(slug) if slug in skills_mod.BAND_SLUGS else 0
    return (word, idx)


def _is_clergy_roles(roles):
    """True if `roles` holds any clergy title or the chaplain role key."""
    from db import household_generator as hg
    from db import religion_catalog as _rc

    rlist = [str(r) for r in (roles or []) if r]
    if hg.role_key_of(rlist) == "chaplain":
        return True
    clergy_set = set(_rc.all_clergy_titles()) | {
        "Chaplain", "Priest", "Monk", "Nun", "Bishop", "Archbishop",
        "Abbot", "Abbess", "Imam", "Rabbi", "Court Chaplain",
    }
    return any(r in clergy_set for r in rlist)


def guard_role_label(roles):
    """If `roles` belongs to the Captain of the Guard or a household guard,
    return the display role label; else None."""
    from db import household_generator as hg

    rlist = [str(r) for r in (roles or []) if r]
    rlower = {r.strip().lower(): r.strip() for r in rlist}
    if "captain of the guard" in rlower:
        return "Captain of the Guard"
    if "guard sergeant" in rlower:
        return "Guard Sergeant"
    rk = hg.role_key_of(rlist)
    if rk == "guard_sergeant":
        return "Captain of the Guard"
    if "guard" in rlower or "gate guard" in rlower or rk == "guard":
        return rlower.get("guard") or rlower.get("gate guard") or "Guard"
    return None


_guard_role_label = guard_role_label


def _arms_role_label(roles):
    """If `roles` is an arms role (Captain of the Guard, Guard, or Squire),
    return its display label; else None."""
    from db import household_generator as hg

    g_lbl = guard_role_label(roles)
    if g_lbl:
        return g_lbl
    rlist = [str(r) for r in (roles or []) if r]
    rlower = {r.strip().lower() for r in rlist}
    if "squire" in rlower or hg.role_key_of(rlist) == "squire":
        return "Squire"
    return None


def _in_lord_household(conn, lord_id, cid, roles=None, home_id=None, serves_cid=None, council_of=None, ctx=None):
    """True when `cid` belongs to `lord_id`'s household at their seat fort."""
    if not lord_id or not cid:
        return False
    return _cx(ctx, ("inhh", lord_id, cid),
               lambda: _in_lord_household_raw(conn, lord_id, cid, roles, home_id, serves_cid, council_of, ctx))


def _in_lord_household_raw(conn, lord_id, cid, roles, home_id, serves_cid, council_of, ctx):
    from db import household_generator as hg
    from db import knights

    if roles is None or home_id is None or serves_cid is None or council_of is None:
        r = _one(
            conn,
            "MATCH (c:Character {id: $c}) "
            "RETURN c.roles, coalesce(c.home_id, ''), coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
            {"c": str(cid)},
        )
        if not r:
            return False
        roles = list(r[0] or [])
        home_id = str(r[1] or "")
        serves_cid = str(r[2] or "")
        council_of = str(r[3] or "")

    seat_fort = _lord_seat_fort(conn, lord_id, ctx)
    if council_of and council_of == lord_id:
        if not seat_fort or not _candidate_departed_or_invalid(conn, seat_fort, cid):
            return True

    homes = _cx(ctx, ("homes", seat_fort), lambda: set(knights.seat_homes(conn, seat_fort))) if seat_fort else set()
    residents = _cx(ctx, ("res", seat_fort), lambda: _fort_resident_cids(conn, seat_fort)) if seat_fort else set()
    if home_id and home_id in homes:
        return True
    if serves_cid:
        if serves_cid == lord_id or serves_cid in residents:
            return True
        top_tid = _lord_top_title(conn, lord_id, ctx)
        if top_tid:
            for k in _cx(ctx, ("roster", top_tid), lambda: knights.roster(conn, top_tid)) or ():
                if isinstance(k, dict) and k.get("cid") == serves_cid:
                    return True
    if cid in residents:
        rlist = [str(r) for r in (roles or []) if r]
        if (
            "Household" in rlist
            or "Resident" in rlist
            or hg.role_key_of(rlist) is not None
            or cid in _commended_cids(conn, ctx=ctx)
        ):
            return True
    return False


def is_worthy(conn, lord_id, cid, today=None, ctx=None):
    """The ONE worthiness rule (K6): True iff `cid` is a man (or woman by the
    faith rule) of `lord_id`'s household, alive, free, not clergy, not already
    a knight, adult (>= 16), whose TRUE martial (`war_engine.martial_of`) is
    seasoned or better (>= 9); the Captain of the Guard, squires of age, and
    men commended by the Marshal (`make['commended']`) are worthy at any band."""
    from db import household_generator as hg
    from db import lieges
    from db import war_engine as we

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    if not lord_id or not cid or cid == lord_id:
        return False
    if not _alive(conn, cid) or _imprisoned(conn, cid) or _is_knight(conn, cid):
        return False

    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.name, c.gender, c.roles, coalesce(c.home_id, ''), "
        "coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
        {"c": cid},
    )
    if not row:
        return False
    cname = str(row[0] or "").strip()
    gender = str(row[1] or "")
    roles = [str(r) for r in (row[2] or []) if r]
    home_id = str(row[3] or "")
    serves_cid = str(row[4] or "")
    council_of = str(row[5] or "")

    if not cname or cname.lower().startswith("a ") or cname.lower().startswith("an "):
        return False
    if "Player" in roles or lieges.is_ruler(conn, cid):
        return False
    if _is_clergy_roles(roles):
        return False

    if gender != "Male":
        if gender != "Female" or not _faith_allows_female_knights(conn, lord_id, cid):
            return False

    day = int(today if today is not None else _today_ord(conn))
    age = _age_of(conn, cid, day)
    if age is not None and age < 16:
        return False

    if not _in_lord_household(
        conn, lord_id, cid, roles=roles, home_id=home_id,
        serves_cid=serves_cid, council_of=council_of, ctx=ctx,
    ):
        return False

    rk = hg.role_key_of(roles)
    is_cap = ("Captain of the Guard" in roles) or ("Guard Sergeant" in roles) or (rk == "guard_sergeant")
    if is_cap:
        return True

    is_squire = ("Squire" in roles) or (rk == "squire")
    if is_squire:
        return True

    if cid in _commended_cids(conn, ctx=ctx):
        return True

    # Four ways to be worthy, an OR: the captain test (a whole fort's residents) is the dearest, so it
    # is asked last - the answer is the same in any order (menus-perf P5).
    m_val = _cx(ctx, ("martial", cid), lambda: int(we.martial_of(conn, cid)))
    if m_val >= WORTHY_MIN_MARTIAL:
        return True
    return _is_fort_captain(conn, lord_id, cid, ctx)


def _is_fort_captain(conn, lord_id, cid, ctx=None):
    """True when `cid` is the seat fort's Captain of the Guard by `captain.captain_of`."""
    seat_fort = _lord_seat_fort(conn, lord_id, ctx)
    if seat_fort:
        try:
            from db import captain as cap_mod
            if _cx(ctx, ("capof", seat_fort), lambda: cap_mod.captain_of(conn, seat_fort)) == cid:
                return True
        except Exception:
            pass
    return False


is_worthy_guard = is_worthy


def worthy_candidates(conn, lord_id=None, seat_fort=None, today=None):
    """Military book worthy list (K6): shows only arms roles (guards, the
    Captain of the Guard, squires of age) plus Marshal-commended men who pass
    `is_worthy` — never every seasoned cook in the household."""
    from db import household_generator as hg
    from db import knights
    from db import skills as skills_mod
    from db import war_engine as we

    lord_id = str(lord_id or _player_id(conn) or "")
    if not lord_id:
        return []
    day = int(today if today is not None else _today_ord(conn))
    seat_fort = str(seat_fort or _lord_seat_fort(conn, lord_id) or "")
    _data, make_st = _load_make_state(conn)
    worthy_map = make_st.get("worthy") or {}
    commended_set = _commended_cids(conn, make_st)

    cand_ids = set(commended_set)
    if seat_fort:
        cand_ids |= set(_fort_resident_cids(conn, seat_fort))
        for h_id in knights.seat_homes(conn, seat_fort):
            for (hcid,) in _rows(
                conn,
                "MATCH (c:Character) WHERE c.home_id = $h "
                "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                {"h": h_id},
            ):
                if hcid:
                    cand_ids.add(hcid)
    for (ccid,) in _rows(
        conn,
        "MATCH (c:Character) WHERE c.council_of = $p "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"p": lord_id},
    ):
        if ccid:
            cand_ids.add(ccid)

    if not cand_ids:
        return []

    out = []
    for cid, cname, roles in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "RETURN c.id, c.name, c.roles ORDER BY c.id",
        {"ids": sorted(cand_ids)},
    ):
        if not cid or (worthy_map.get(cid) or {}).get("state") in ("open", "scheduled", "dubbed"):
            continue
        if ceremony_for(conn, cid):
            continue
        arms_label = _arms_role_label(roles)
        if arms_label is None and cid not in commended_set:
            continue
        if not is_worthy(conn, lord_id, cid, today=day):
            continue
        if arms_label:
            role_label = arms_label
        else:
            rk = hg.role_key_of(roles or [])
            role_label = ((hg.ROLE_CATALOG.get(rk) or {}).get("title") if rk else None) or "Household"
        m_val = int(we.martial_of(conn, cid))
        band = we.knight_martial_band(m_val)
        out.append({
            "cid": cid,
            "name": cname or "",
            "role": role_label,
            "band": band,
            "band_label": skills_mod.skill_word("martial", m_val),
        })
    return out


# ---------------------------------------------------------------------------
# Persistent state inside GameState.knights_make_state
# ---------------------------------------------------------------------------

def _ensure_make_schema(conn):
    if conn is None or conn.__dict__.get("_sov_ddl_knights_make"):
        return
    try:
        res = conn.execute("CALL table_info('GameState') RETURN *")
        while res.has_next():
            if "knights_make_state" in [str(v) for v in res.get_next()]:
                conn.__dict__["_sov_ddl_knights_make"] = True
                return
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE GameState ADD knights_make_state STRING DEFAULT ''")
    except Exception:
        pass
    conn.__dict__["_sov_ddl_knights_make"] = True


def _load_make_state(conn):
    _ensure_make_schema(conn)
    data = {}
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.knights_make_state, '')")
        raw = row[0] if row and row[0] else ""
        if raw:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                data = parsed
    except Exception:
        data = {}
    make = data.get("make")
    if not isinstance(make, dict):
        make = {}
        data["make"] = make
    for k in (
        "squires",
        "worthy",
        "offers",
        "lapsed_ceremonies",
        "marshal_suggestions",
        "marshal_cooldown",
        "marshal_roll_day",
    ):
        if not isinstance(make.get(k), dict):
            make[k] = {}
    return data, make


def _save_make_state(conn, data):
    _ensure_make_schema(conn)
    try:
        make = data.get("make") if isinstance(data, dict) else None
        if isinstance(make, dict) and isinstance(make.get("commended"), set):
            make["commended"] = sorted(make["commended"])
        conn.execute(
            "MATCH (g:GameState) SET g.knights_make_state = $s",
            {"s": json.dumps(data, separators=(",", ":"), sort_keys=True)},
        )
    except Exception as exc:
        print(f"[knights_make] state save skipped: {exc}")


def _bump_matters():
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Room & Fort lookups (no *0.. variable-length paths)
# ---------------------------------------------------------------------------

def _find_room_by_role(conn, fort_id, target_role, fallback_name_substr):
    """Find a room at `fort_id` whose JSON blob has room_role/plan_key == target_role,
    or whose name matches fallback_name_substr."""
    if not fort_id:
        return None, None
    for q in (
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' "
        "RETURN r.id, r.name, r.blob ORDER BY r.id",
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' "
        "RETURN r.id, r.name, r.blob ORDER BY r.id",
    ):
        rows = _rows(conn, q, {"f": fort_id})
        # 1. Match by room_role / plan_key in blob
        for rid, rname, rblob in rows:
            b = {}
            if rblob:
                try:
                    b = json.loads(rblob) if isinstance(rblob, str) else (rblob or {})
                except Exception:
                    b = {}
            if not isinstance(b, dict):
                b = {}
            if b.get("room_role") == target_role or b.get("plan_key") == target_role:
                return rid, (rname or fallback_name_substr)
        # 2. Fallback to room name substring
        if fallback_name_substr:
            sub = fallback_name_substr.lower()
            for rid, rname, _ in rows:
                if rname and sub in rname.lower():
                    return rid, rname
    return None, None


def _find_great_hall(conn, fort_id):
    """(room_id, room_name) of the Great Hall at `fort_id`, or (None, None)."""
    return _find_room_by_role(conn, fort_id, "great_hall", "Great Hall")


def _find_chapel(conn, fort_id):
    """(room_id, room_name) of the Chapel at `fort_id` (falling back to the
    Great Hall when the keep has no chapel), or (None, None)."""
    rid, name = _find_room_by_role(conn, fort_id, "chapel", "Chapel")
    if rid:
        return rid, name
    return _find_great_hall(conn, fort_id)


def _fort_resident_cids(conn, fort_id):
    """Set of living character ids anchored at `fort_id` or its structures/rooms."""
    if not fort_id:
        return set()
    out = set()
    try:
        from db import knights
        homes = knights.seat_homes(conn, fort_id)
        if homes:
            for (cid,) in _rows(
                conn,
                "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.home_id IN $h RETURN c.id",
                {"h": homes},
            ):
                if cid:
                    out.add(cid)
            for (cid,) in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE coalesce(c.is_dead, false) = false AND l.id IN $h RETURN c.id",
                {"h": homes},
            ):
                if cid:
                    out.add(cid)
    except Exception:
        pass
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id",
    ):
        for (cid,) in _rows(conn, q, {"f": fort_id}):
            if cid:
                out.add(cid)
    return out


def _ceremony_officers_at_fort(conn, fort_id):
    """Return [cid, ...] for the fort's Chaplain and Herald (if living and at fort)."""
    if not fort_id:
        return []
    out = []
    try:
        from db.household_generator import role_key_of
        res_cids = sorted(_fort_resident_cids(conn, fort_id))
        if res_cids:
            for cid, roles in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles ORDER BY c.id",
                {"ids": res_cids},
            ):
                rlist = list(roles or [])
                rk = role_key_of(rlist)
                if rk == "chaplain" or "Herald" in rlist:
                    if cid not in out:
                        out.append(cid)
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Active ceremony lookup (Edge Guard 1)
# ---------------------------------------------------------------------------

def ceremony_for(conn, cid):
    """Return the event_id of an active ('scheduled', 'gathering', 'open')
    knighting ceremony for candidate `cid`, or None."""
    if not cid:
        return None
    cid = str(cid)
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'knighting' "
        "AND e.state IN ['scheduled', 'gathering', 'open'] "
        "AND (e.subject_id = $cid OR e.target_id = $cid) "
        "RETURN e.id ORDER BY e.abs_minute, e.id LIMIT 1",
        {"cid": cid},
    )
    if rows:
        return rows[0][0]
    for eid, raw_det in _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'knighting' "
        "AND e.state IN ['scheduled', 'gathering', 'open'] "
        "RETURN e.id, e.detail ORDER BY e.abs_minute, e.id",
    ):
        try:
            det = json.loads(raw_det) if raw_det else {}
        except Exception:
            det = {}
        if isinstance(det, dict) and det.get("candidate_cid") == cid:
            return eid
    return None


# ---------------------------------------------------------------------------
# Schedule Ceremony
# ---------------------------------------------------------------------------

def schedule_ceremony(conn, lord_id, cid, day_ord, hour=11, guest_ids=()):
    """Schedule a Great Hall knighting ceremony for `cid` on `day_ord` at `hour`.
    Returns {"ok": True, "event_id": ..., ...} or {"ok": False, "error": ..., "reason": ...}.
    """
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    if not lord_id or not cid:
        return {"ok": False, "error": "missing_ids", "reason": "Name who is to be knighted."}

    if not _alive(conn, cid):
        return {"ok": False, "error": "candidate_dead", "reason": "No longer among the living."}
    if _imprisoned(conn, cid):
        return {"ok": False, "error": "candidate_imprisoned", "reason": "Lying in bonds."}
    if _is_knight(conn, cid):
        return {"ok": False, "error": "already_knighted", "reason": "The spurs are already won."}
    if _in_war_field(conn, cid):
        return {"ok": False, "error": "in_field", "reason": "Riding with the host, and cannot keep vigil."}

    # Edge Guard 1: refuse a second active ceremony for the same candidate
    existing_ev = ceremony_for(conn, cid)
    if existing_ev:
        return {
            "ok": False,
            "error": "already_scheduled",
            "event_id": existing_ev,
            "reason": "A dubbing is already appointed.",
        }

    today_ord = _today_ord(conn)
    now_min = _now_abs(conn) or (today_ord * 1440 + 9 * 60)

    g_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender, c.roles", {"c": cid})
    cand_gender = str(g_row[0] or "Male") if g_row else "Male"
    cand_roles = [str(r) for r in (g_row[1] or []) if r] if g_row else []
    if cand_gender != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
        return {
            "ok": False,
            "error": "gender",
            "reason": "The custom of the faith does not suffer her to take knight's spurs.",
        }
    age = _age_of(conn, cid, today_ord)
    if age is not None and age < 16:
        return {"ok": False, "error": "underage", "reason": "Too young to bear knight's spurs."}

    try:
        day_ord = int(day_ord)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_day", "reason": "Name a day after today."}
    if day_ord <= today_ord:
        return {"ok": False, "error": "past_day", "reason": "A dubbing must be set for tomorrow or later."}

    try:
        hour = int(hour) if hour is not None else 11
    except (TypeError, ValueError):
        hour = 11
    if not (6 <= hour <= 20):
        return {
            "ok": False,
            "error": "bad_hour",
            "reason": "Name an hour between 6:00 and 20:00.",
        }

    seat_fort = _lord_seat_fort(conn, lord_id)
    if not seat_fort:
        return {"ok": False, "error": "no_seat", "reason": "You have no castle hall in which to hold a dubbing."}
    if _candidate_departed_or_invalid(conn, seat_fort, cid):
        return {
            "ok": False,
            "error": "not_in_household",
            "reason": "Not at hand in your household to keep vigil.",
        }
    if not is_worthy(conn, lord_id, cid, today=today_ord):
        return {
            "ok": False,
            "error": "not_worthy",
            "reason": "Only a worthy soul of your household may receive knight's spurs.",
        }
    hall_id, hall_name = _find_great_hall(conn, seat_fort)
    if not hall_id:
        return {"ok": False, "error": "no_hall", "reason": "Your seat has no Great Hall."}

    raw_guests = [
        str(g) for g in dict.fromkeys(guest_ids or ())
        if g and str(g) not in (lord_id, cid)
    ]

    # Lead-time check: day_ord - today_ord >= max(1, guests.min_lead_days(conn, seat_fort, raw_guests))
    min_lead = 1
    if raw_guests:
        try:
            from db import guests
            min_lead = max(1, int(guests.min_lead_days(conn, seat_fort, raw_guests) or 0))
        except Exception as exc:
            print(f"[knights_make] min_lead_days check skipped: {exc}")
    if (day_ord - today_ord) < min_lead:
        return {
            "ok": False,
            "error": "lead_time",
            "min_lead_days": min_lead,
            "reason": (
                f"Your guests need at least {min_lead} days' notice to receive "
                f"word and ride in."
            ),
        }

    at_min = day_ord * 1440 + hour * 60
    dur = 60
    clash_row = _one(
        conn,
        "MATCH (e:EventNode) WHERE e.type IN ['appointment', 'knighting'] "
        "AND e.subject_id = $p AND e.state IN ['scheduled', 'gathering', 'open'] "
        "AND e.abs_minute < $hi AND (e.abs_minute + e.duration_min) > $lo "
        "RETURN e.id, e.room_name ORDER BY e.abs_minute, e.id LIMIT 1",
        {"p": lord_id, "lo": at_min, "hi": at_min + dur},
    )
    if clash_row:
        return {
            "ok": False,
            "error": "slot_clash",
            "reason": f"You already have a gathering set for that hour ({clash_row[1] or 'the hall'}).",
        }

    cand_name = _name_of(conn, cid) or "the squire"
    from db import household_generator as hg
    is_squire = ("Squire" in cand_roles) or (hg.role_key_of(cand_roles) == "squire")
    _s_data, _s_make = _load_make_state(conn)
    _w_rec = (_s_make.get("worthy") or {}).get(cid) or {}
    already_paid_harness = bool(_w_rec.get("paid_harness") or _w_rec.get("harness_paid"))
    paid_cost_d = 0
    if not is_squire and not already_paid_harness:
        ok_coin, paid_cost_d = _spend_coin(
            conn,
            lord_id,
            HORSE_AND_HARNESS_COST,
            None,
            f"Horse and harness for {cand_name}",
            day_ord=today_ord,
        )
        if not ok_coin:
            return {
                "ok": False,
                "error": "short_coin",
                "reason": "Your treasury cannot cover the horse and harness (1l).",
            }
        if cid in _s_make["worthy"] and isinstance(_s_make["worthy"][cid], dict):
            _s_make["worthy"][cid]["paid_harness"] = True
            _s_make["worthy"][cid]["harness_paid"] = True
        else:
            _s_make["worthy"][cid] = {
                "lord_id": lord_id,
                "cid": cid,
                "raised_day": today_ord,
                "war_id": "",
                "paid_harness": True,
                "harness_paid": True,
                "state": "scheduled",
            }
        _save_make_state(conn, _s_data)
    clean_guests = [g for g in raw_guests if _alive(conn, g)]
    officers = [
        o for o in _ceremony_officers_at_fort(conn, seat_fort)
        if o not in (lord_id, cid) and o not in clean_guests
    ]
    attendees = [cid] + clean_guests + officers
    obeys = [cid] + officers
    same_fort_guests = []
    if clean_guests and seat_fort:
        try:
            from db import guests as _guests_mod
            for g in clean_guests:
                if int(_guests_mod.road_days(conn, g, seat_fort) or 0) == 0:
                    same_fort_guests.append(g)
        except Exception:
            pass
    initial_yes = list(dict.fromkeys(obeys + same_fort_guests))
    names_map = {c: _name_of(conn, c) or "someone" for c in attendees}
    keep_id = knights.keep_of_fort(conn, seat_fort) or ""

    chapel_id, chapel_name = _find_chapel(conn, seat_fort)
    vigil_start = (day_ord - 1) * 1440 + 21 * 60
    vigil_end = day_ord * 1440 + 6 * 60

    purpose = f"the dubbing of {cand_name}"
    detail = {
        "v": 1,
        "purpose": purpose,
        "door": "page",
        "candidate_cid": cid,
        "invitees": attendees,
        "attendees": attendees,
        "guest_ids": clean_guests,
        "obeys": list(obeys),
        "names": names_map,
        "answers": {c: "yes" for c in initial_yes},
        "answered_at": {c: int(now_min) for c in initial_yes},
        "answer_lines": {},
        "word_at": {c: int(now_min) for c in initial_yes},
        "arrived": {},
        "called": {},
        "skipped": {},
        "absent": {},
        "venue": {
            "id": hall_id,
            "name": hall_name or "Great Hall",
            "structure": keep_id,
            "structure_name": "Keep",
            "kind": "great_hall",
        },
        "created_at": int(now_min),
        "outcome": "",
        "dubbed": False,
        "vigil_started": False,
        "vigil_done": False,
    }
    if chapel_id:
        detail["vigil"] = {
            "cid": cid,
            "room": chapel_id,
            "room_name": chapel_name or "Chapel",
            "start": vigil_start,
            "until": vigil_end,
        }

    base_ev_id = f"knt_{seat_fort}_{day_ord}_{hour:02d}_{zlib.crc32(cid.encode()) & 0xFFFF:04x}"
    ev_id = base_ev_id
    seq = 1
    while _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        seq += 1
        ev_id = f"{base_ev_id}_{seq}"

    descr = f"The dubbing of {cand_name}"[:240]
    today_date = _game_date(conn, today_ord)

    # Kuzu Law 10: every STRING column explicitly populated (never NULL).
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr,
            type: 'knighting', fort_id: $fort, room_id: $room,
            room_name: $rn, subject_id: $pid, target_id: $cid, thread_id: '',
            template_key: 'knighting', state: 'scheduled', juiciness: 3,
            is_public: true, abs_minute: $at, duration_min: $dur,
            created_date: $today, rumor_t0: -1, detail: $detail})
        """,
        {
            "id": ev_id,
            "descr": descr,
            "fort": seat_fort,
            "room": hall_id,
            "rn": hall_name or "Great Hall",
            "pid": lord_id,
            "cid": cid,
            "at": int(at_min),
            "dur": int(dur),
            "today": today_date,
            "detail": json.dumps(detail),
        },
    )

    # Invite guests via guests.invite (overland guests remain unanswered until their reply arrives)
    invite_results = []
    if raw_guests:
        try:
            from db import guests
            invite_results = guests.invite(
                conn, lord_id, ev_id, raw_guests, day_ord, today_ord
            )
            same_fort_set = set(same_fort_guests)
            refused_local = [
                r.get("cid") for r in (invite_results or ())
                if r.get("cid") in same_fort_set and r.get("status") == "refused"
            ]
            if refused_local:
                erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
                cur_det = json.loads(erow[0]) if erow and erow[0] else detail
                cur_det.setdefault("answers", {})
                for gcid in refused_local:
                    cur_det["answers"][gcid] = "no"
                conn.execute(
                    "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                    {"id": ev_id, "d": json.dumps(cur_det)},
                )
        except Exception as exc:
            print(f"[knights_make] guests.invite skipped: {exc}")

    # Close any lapsed ceremony card for the same candidate
    _data, make = _load_make_state(conn)
    changed_state = False
    for _old_ev, rec in list(make["lapsed_ceremonies"].items()):
        if isinstance(rec, dict) and rec.get("cid") == cid and rec.get("state") == "open":
            rec["state"] = "rescheduled"
            rec["rescheduled_to"] = ev_id
            changed_state = True
    if changed_state:
        _save_make_state(conn, _data)

    _bump_matters()
    return {
        "ok": True,
        "event_id": ev_id,
        "day_ord": day_ord,
        "hour": hour,
        "abs_minute": at_min,
        "fort_id": seat_fort,
        "room_id": hall_id,
        "room_name": hall_name,
        "candidate_cid": cid,
        "attendees": attendees,
        "guest_ids": clean_guests,
        "guest_invites": invite_results,
        "cost_d": paid_cost_d,
    }


# ---------------------------------------------------------------------------
# The One Dubbing Door: dub()
# ---------------------------------------------------------------------------

def _schedule_dubbing_feast(conn, fort_id, lord_id, knight_cid, day_ord):
    """Mint a same-day hall feast (feast_revel at hour 16) for a ceremony dubbing."""
    if not fort_id:
        return None
    try:
        from db import drama_engine as de
        from db import religion, religion_catalog as catalog
        from db.schedule_model import build_castle_pools

        pools = build_castle_pools(conn, fort_id)
        if not pools or not pools[0]:
            return None
        day_date = _game_date(conn, day_ord)
        ev_id = f"evh_{fort_id}_{int(day_ord)}_feast_revel"
        if de._event_exists(conn, ev_id):
            return ev_id
        k_name = _name_of(conn, knight_cid) or "the new knight"
        l_name = _name_of(conn, lord_id) or "the lord"
        made = de._create_beat_event(
            conn,
            fort_id,
            ev_id,
            "feast_revel",
            {"cid": knight_cid, "name": k_name},
            {"cid": lord_id, "name": l_name},
            day_date,
            pools,
            at_abs=int(day_ord) * 1440 + 16 * 60,
        )
        if not made:
            return None
        roster = de._load_roster(conn, fort_id)
        faith_id = religion.fort_faith(conn, fort_id) or "rel_catholic"
        entry = catalog.get(faith_id)
        cong = [
            m["cid"] for m in roster[:10]
            if m.get("cid") and m["cid"] not in (knight_cid, lord_id)
        ]
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": made})
        det = json.loads(row[0] or "{}") if row and row[0] else {}
        det.update({
            "congregation": cong,
            "faith": faith_id,
            "rite_style": entry["adjective"].lower() if entry and entry.get("adjective") else "solemn",
            "feast_name": f"The Dubbing Feast of {k_name}",
            "feast_key": "knighting_feast",
        })
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
            {"id": made, "d": json.dumps(det)},
        )
        return made
    except Exception as exc:
        print(f"[knights_make] dubbing feast skipped: {exc}")
        return None


# THE KNEEL OF THE DUBBING (user 11-29: "There is now a kneel 'homage'. You can
# use that one."). A ceremony dub in the lord's presence puts the knight-to-be
# down on one knee before him - the swearing's homage kneel (pose_book
# KNEEL_MANNERS), turned toward him - for a short floor hold; the client rises
# him after the beat (/api/pose/rise), and the hold's own end stands him if it
# never does (the clock moves only when the lord acts). Dubbed from afar (the
# docket, another room) or in the field, no body moves.
DUB_KNEEL_MIN = 10
DUB_KNEEL_RISE_MS = 4500


def _dub_kneel(conn, lord_id, cid, locs, now_min):
    """Book the homage kneel of a ceremony dub. -> the client's cue
    {cid, manner, toward, rise_ms} or None (not both in one live room, or the
    candidate is in a held pose - the hold owns his body). Never raises."""
    try:
        room = (locs or {}).get(cid)
        if not room or (locs or {}).get(lord_id) != room:
            return None
        from db import bind_gate, idle_engine, pose_book
        if idle_engine.pose_of(cid) or bind_gate.bound_pose(cid):
            return None
        if not pose_book.hold_floor(conn, cid, room, "kneel", now_min,
                                    minutes=DUB_KNEEL_MIN, src="act",
                                    manner="homage"):
            return None
        pose_book.set_facing(conn, cid, "toward", room, now_min, to=lord_id)
        # a talk's acted pose for him would seat him back where he was
        pose_book.drop_parley_pose(cid)
        return {"cid": cid, "manner": "homage", "toward": lord_id,
                "rise_ms": DUB_KNEEL_RISE_MS}
    except Exception as exc:
        print(f"[knights_make] dubbing kneel skipped: {exc}")
        return None


def dub(conn, lord_id, cid, day, how="ceremony", witnesses=()):
    """Dub `cid` a knight of `lord_id` on `day` (`how` = 'ceremony' | 'field').
    Returns {"ok": True, "cid": cid, "name": new_name, "deed_id": ..., ...}
    or {"ok": False, "error": ..., "reason": ...}.
    """
    from db import knights
    from db import deeds
    from db import virtues
    from db import herald

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    how = "field" if str(how or "") == "field" else "ceremony"
    day = int(day if day is not None else _today_ord(conn))

    if not lord_id or not cid or lord_id == cid:
        return {"ok": False, "error": "invalid_target", "reason": "No candidate named."}

    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN c.name, c.roles, coalesce(c.serves_cid, ''), "
        "coalesce(c.is_dead, false), c.gender",
        {"c": cid},
    )
    if not row:
        return {"ok": False, "error": "unknown", "reason": "No such soul exists."}
    old_name, old_roles_raw, old_serves, is_dead, gender = (
        row[0] or "",
        list(row[1] or []),
        row[2] or "",
        bool(row[3]),
        row[4] or "Male",
    )
    if is_dead:
        return {"ok": False, "error": "dead", "reason": "Dead."}
    if _imprisoned(conn, cid):
        return {"ok": False, "error": "imprisoned", "reason": "Lying in prison."}
    if _is_knight(conn, cid):
        return {"ok": False, "error": "already_knighted", "reason": "The spurs are already won."}
    if gender != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
        return {
            "ok": False,
            "error": "gender",
            "reason": "The custom of the faith does not suffer her to take knight's spurs.",
        }

    age = _age_of(conn, cid, day)
    if age is not None and age < 16:
        return {"ok": False, "error": "underage", "reason": "Too young to bear knight's spurs."}

    from db import household_generator as hg
    from db import skills as skills_mod
    from db import war_engine as we

    # 1. Name prefix ('Dame ' for women, 'Sir ' for men) & role transition
    prefix = "Dame " if gender == "Female" else "Sir "
    if old_name.startswith(("Sir ", "Dame ")):
        new_name = old_name
    else:
        new_name = f"{prefix}{old_name}"

    old_rk = hg.role_key_of(old_roles_raw)
    seat_fort = _lord_seat_fort(conn, lord_id)
    is_captain = ("Captain of the Guard" in old_roles_raw) or ("Guard Sergeant" in old_roles_raw) or (old_rk == "guard_sergeant")
    if not is_captain and seat_fort:
        try:
            from db import captain as cap_mod
            if cap_mod.captain_of(conn, seat_fort) == cid:
                is_captain = True
                old_rk = "guard_sergeant"
        except Exception:
            pass

    was_squire = ("Squire" in old_roles_raw) or (old_rk == "squire")
    prev_knight_cid = old_serves if was_squire else ""

    _pre_data, _pre_make = _load_make_state(conn)
    _w_pre = (_pre_make.get("worthy", {}).get(cid) or {})
    already_paid_harness = bool(_w_pre.get("paid_harness") or _w_pre.get("harness_paid"))
    paid_cost_d = 0
    if not was_squire and not already_paid_harness:
        ok_coin, paid_cost_d = _spend_coin(
            conn,
            lord_id,
            HORSE_AND_HARNESS_COST,
            None,
            f"Horse and harness for {new_name}",
            day_ord=day,
        )
        if not ok_coin:
            return {
                "ok": False,
                "error": "short_coin",
                "reason": "Your treasury cannot cover the horse and harness (1l).",
            }

    # K6: materialise martial_of BEFORE changing roles, then add
    # role_mod("martial", new_roles) - role_mod("martial", old_roles) to c.martial
    # (clamped 0..20) in one place below. A later phase (K7) moves this onto a growth door.
    old_martial = int(we.martial_of(conn, cid))

    if is_captain:
        try:
            from db import captain as cap_mod
            base_roles = cap_mod._promote_to_captain_roles(
                [r for r in old_roles_raw if r not in ("Squire", "Page", "Knight", "Household Knight")]
            )
        except Exception:
            base_roles = [
                r for r in old_roles_raw
                if r not in ("Squire", "Page", "Knight", "Household Knight")
                and r not in _GUARD_ROLES_TO_STRIP
            ]
            if "Resident" not in base_roles:
                base_roles.insert(0, "Resident")
            if "Household" not in base_roles:
                base_roles.insert(1 if base_roles and base_roles[0] == "Resident" else 0, "Household")
            if "Captain of the Guard" not in base_roles:
                base_roles.append("Captain of the Guard")
        new_roles = list(base_roles)
        if "Household Knight" not in new_roles:
            new_roles.append("Household Knight")
    else:
        strip_titles = {"Squire", "Page", "Knight", "Courtier"} | set(_GUARD_ROLES_TO_STRIP)
        if old_rk and old_rk not in ("household_knight", "marshal", "steward", "chancellor", "spymaster", "chaplain"):
            cat_title = (hg.ROLE_CATALOG.get(old_rk) or {}).get("title")
            if cat_title:
                strip_titles.add(cat_title)
            for r in old_roles_raw:
                if hg.ROLE_SYNONYMS.get(str(r).strip().lower()) == old_rk:
                    strip_titles.add(r)
        new_roles = [r for r in old_roles_raw if r not in strip_titles]
        for must_role in ("Resident", "Household", "Household Knight"):
            if must_role not in new_roles:
                new_roles.append(must_role)

    mod_delta = int(skills_mod.role_mod("martial", new_roles)) - int(skills_mod.role_mod("martial", old_roles_raw))
    new_martial = max(0, min(20, old_martial + mod_delta))

    try:
        hg._ensure_serves_column(conn)
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.name = $n, c.roles = $r, c.is_noble = true, c.serves_cid = '', c.martial = $m",
            {"c": cid, "n": new_name, "r": new_roles, "m": int(new_martial)},
        )
    except Exception:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.name = $n, c.roles = $r, c.is_noble = true, c.martial = $m",
            {"c": cid, "n": new_name, "r": new_roles, "m": int(new_martial)},
        )

    try:
        crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": cid})
        rlow = {str(r).strip().lower() for r in new_roles if r}
        if crow and crow[0] == lord_id and not (rlow & _COUNCIL_OFFICE_ROLES):
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cid})
    except Exception:
        pass

    # Free any Page/Handmaid bound to `cid` (unless ruler or holds a council seat)
    try:
        hg.free_knight_pages(conn, knight_cid=cid)
    except Exception as exc:
        print(f"[knights_make] free_knight_pages skipped: {exc}")

    refill_rk = None
    if not is_captain and old_rk and old_rk not in (
        "household_knight", "squire", "page", "handmaid", "companion",
        "keeper_of_linen", "marshal", "steward", "chancellor", "spymaster", "chaplain",
    ):
        spec = hg.ROLE_CATALOG.get(old_rk)
        if spec and any(spec.get("counts") or ()):
            refill_rk = old_rk

    if refill_rk and seat_fort:
        try:
            from db import drama_engine as de
            blob = de._fort_blob(conn, seat_fort)
            queue = blob.setdefault("pending_hire_queue", [])
            due_iso = (_game_date(conn, day) + datetime.timedelta(days=1)).isoformat()
            entry_seed = f"{seat_fort}|hire|{cid}|dubbed_{day}"
            if not any(isinstance(it, dict) and it.get("seed") == entry_seed for it in queue):
                queue.append({"role": refill_rk, "day": due_iso, "seed": entry_seed})
                counts = blob.setdefault("pending_hires", {})
                counts[refill_rk] = int(counts.get(refill_rk, 0) or 0) + 1
                de._write_fort_blob(conn, seat_fort, blob)
        except Exception as exc:
            print(f"[knights_make] {refill_rk} replacement queue skipped: {exc}")

    # Reassign any squires/dependents if he was a squire freeing a slot
    if was_squire and prev_knight_cid:
        try:
            from db import household_roles as hr
            hr.reassign(conn, prev_knight_cid, fort_id=seat_fort)
            if seat_fort:
                hr.ensure_fort_household_roles(conn, seat_fort, is_doctor=True)
        except Exception as exc:
            print(f"[knights_make] squire reassign skipped: {exc}")

    # 2. Ensure home_id, keep anchor, sleeping bed, and retinue roster sync
    if seat_fort:
        keep_id = knights.keep_of_fort(conn, seat_fort)
        target_home = keep_id or seat_fort
        knights._ensure_home_col(conn)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": target_home},
        )
        if how == "ceremony" and keep_id:
            loc_row = _one(
                conn,
                "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id, l.type ORDER BY l.id LIMIT 1",
                {"c": cid},
            )
            if not loc_row or loc_row[0] == seat_fort:
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                    {"c": cid},
                )
                conn.execute(
                    "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) "
                    "CREATE (c)-[:LOCATED_IN]->(k)",
                    {"c": cid, "k": keep_id},
                )
        knights.assign_bed_for(conn, cid, keep_id or seat_fort)

    _sync_lord_knights(conn, lord_id)
    try:
        from db import household_generator as _hg
        _hg._mark_acquainted(conn, cid, lord_id)
    except Exception as exc:
        print(f"[knights_make] acquaint dubbed knight {cid} skipped: {exc}")

    # 3. Resolve any active ceremony EventNode for `cid` and gather hall witnesses
    now_min = _now_abs(conn) or (day * 1440 + 11 * 60)

    # Unconditionally arm the newly dubbed knight in harness (blade + armour + helm)
    try:
        from db import arms as _arms_mod
        _arms_mod.arm_knight(conn, cid, int(now_min))
    except Exception as exc:
        print(f"[arms] arm_knight for {cid} skipped: {exc}")
    ev_id = ceremony_for(conn, cid)
    ceremony_room = ""
    ceremony_witnesses = []

    locs = {}
    try:
        from db import appointment_engine as ap
        locs = ap._locations() or {}
    except Exception:
        locs = {}

    if ev_id:
        erow = _one(
            conn,
            "MATCH (e:EventNode {id: $id}) RETURN e.room_id, e.detail",
            {"id": ev_id},
        )
        edet = {}
        if erow:
            ceremony_room = erow[0] or ""
            try:
                edet = json.loads(erow[1]) if erow[1] else {}
            except Exception:
                edet = {}
            if not isinstance(edet, dict):
                edet = {}

        hall_room = (
            ceremony_room
            or (_find_great_hall(conn, seat_fort)[0] if seat_fort and how == "ceremony" else "")
            or ""
        )
        present_in_hall = set()
        if hall_room:
            for w_cid, r_id in locs.items():
                if r_id == hall_room and w_cid:
                    present_in_hall.add(w_cid)
            for (w_cid,) in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $r}) "
                "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                {"r": hall_room},
            ):
                if w_cid and locs.get(w_cid, hall_room) == hall_room:
                    present_in_hall.add(w_cid)
            for att in (edet.get("arrived") or {}).keys():
                if att and locs.get(att, hall_room) == hall_room:
                    present_in_hall.add(att)
        ceremony_witnesses = [
            w for w in sorted(present_in_hall)
            if w and w not in (cid, lord_id)
        ]

        try:
            from db import appointment_engine as ap
            node = ap._node(conn, ev_id)
        except Exception:
            node = None
        if node and isinstance(node.get("detail"), dict):
            ndet = node["detail"]
            ndet["dubbed"] = True
            ndet["dubbed_day"] = day
            ndet["outcome"] = "held"
            ndet["settled_at"] = now_min
            if "vigil" in ndet and isinstance(ndet["vigil"], dict):
                ndet["vigil"]["until"] = 0
            try:
                ap._finish(conn, node, "resolved", now_min, locs)
            except Exception:
                conn.execute(
                    "MATCH (e:EventNode {id: $id}) SET e.state = 'resolved', e.detail = $d",
                    {"id": ev_id, "d": json.dumps(ndet)},
                )
        else:
            edet["dubbed"] = True
            edet["dubbed_day"] = day
            edet["outcome"] = "held"
            edet["settled_at"] = now_min
            if "vigil" in edet and isinstance(edet["vigil"], dict):
                edet["vigil"]["until"] = 0
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.state = 'resolved', e.detail = $d",
                {"id": ev_id, "d": json.dumps(edet)},
            )
        try:
            from db import guests
            guests.close(conn, ev_id, day, why="dubbed")
        except Exception as exc:
            print(f"[knights_make] guests.close({ev_id}) skipped: {exc}")
    elif how == "ceremony" and seat_fort:
        hall_room = _find_great_hall(conn, seat_fort)[0] or ""
        if hall_room:
            present_in_hall = {
                w_cid for w_cid, r_id in locs.items()
                if r_id == hall_room and w_cid
            }
            for (w_cid,) in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode {id: $r}) "
                "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                {"r": hall_room},
            ):
                if w_cid and locs.get(w_cid, hall_room) == hall_room:
                    present_in_hall.add(w_cid)
            ceremony_witnesses = [
                w for w in sorted(present_in_hall)
                if w and w not in (cid, lord_id)
            ]

    # Release any active chapel/ceremony order on `cid`
    _release_vigil_hold(conn, cid, now_min=now_min)

    # 4. Record the 'knighting' deed (actor=cid -> 'knight', roles={lord_id: 'lord'})
    wit_list = []
    for w in list(witnesses or ()) + ceremony_witnesses:
        if w and w not in (cid, lord_id) and w not in wit_list and _alive(conn, w):
            wit_list.append(w)

    place_id = (
        ceremony_room
        or (_find_great_hall(conn, seat_fort)[0] if seat_fort and how == "ceremony" else seat_fort)
        or ""
    )
    deed_id = deeds.record(
        conn,
        "knighting",
        cid,
        roles={lord_id: "lord"},
        place_id=place_id,
        fort_id=seat_fort or "",
        minute=now_min,
        origin="play",
        witnesses=wit_list,
        crime_key="",
    )
    if deed_id:
        try:
            deeds.learn(conn, lord_id, deed_id, "did", now_min)
        except Exception:
            pass

    # 5. Esteem (virtues.judge) and loyalty/opinion shifts
    try:
        virtues.judge(
            conn, cid, lord_id,
            ("Brave", "Generous", "Just"), (),
            virtues.W_FIRSTHAND, why="dubbed knight", deed_id=deed_id or "", graced=True,
        )
        for w in wit_list:
            virtues.judge(
                conn, w, cid,
                ("Brave", "Loyal"), (),
                virtues.W_FIRSTHAND, why="witnessed dubbing", deed_id=deed_id or "",
            )
    except Exception as exc:
        print(f"[knights_make] virtues.judge skipped: {exc}")

    _shift_edge(conn, cid, lord_id, "OPINION_OF", 20)
    _shift_edge(conn, cid, lord_id, "TRUST_OF", 15)
    for k_cid in _kin_ids(conn, cid):
        if k_cid != lord_id:
            _shift_edge(conn, k_cid, lord_id, "OPINION_OF", 10)

    # 6. Herald proclamation
    proclaimed = False
    if deed_id:
        try:
            h_cid = herald.herald_of(conn, lord_id)
            if h_cid:
                res_proc = herald.proclaim(
                    conn, h_cid, deed_id, seat_fort or place_id, now_min=now_min
                )
                proclaimed = bool(isinstance(res_proc, dict) and res_proc.get("ok"))
        except Exception as exc:
            print(f"[knights_make] herald proclaim skipped: {exc}")

    # 7. Same-day hall feast (feast_revel at hour 16) when how == 'ceremony'
    feast_ev_id = None
    if how == "ceremony" and seat_fort:
        feast_ev_id = _schedule_dubbing_feast(conn, seat_fort, lord_id, cid, day)

    # 8. Mark any open make-matters for `cid` as dubbed
    data, make = _load_make_state(conn)
    dirty = False
    if cid in make["squires"] and make["squires"][cid].get("state") == "open":
        make["squires"][cid]["state"] = "dubbed"
        dirty = True
    if cid in make["worthy"] and make["worthy"][cid].get("state") in ("open", "scheduled"):
        make["worthy"][cid]["state"] = "dubbed"
        dirty = True
    comm = make.get("commended")
    if isinstance(comm, dict) and cid in comm:
        if isinstance(comm[cid], dict):
            comm[cid]["state"] = "dubbed"
        else:
            comm.pop(cid, None)
        dirty = True
    elif isinstance(comm, list) and cid in comm:
        make["commended"] = [x for x in comm if x != cid]
        dirty = True
    elif isinstance(comm, set) and cid in comm:
        comm.discard(cid)
        dirty = True
    for _old_ev, rec in list(make["lapsed_ceremonies"].items()):
        if isinstance(rec, dict) and rec.get("cid") == cid and rec.get("state") == "open":
            rec["state"] = "dubbed"
            dirty = True
    if dirty:
        _save_make_state(conn, data)

    # 9. The kneel of the dubbing: only a ceremony, lord and knight in one room
    kneel = _dub_kneel(conn, lord_id, cid, locs, now_min) if how == "ceremony" else None

    _bump_matters()
    return {
        "kneel": kneel,
        "ok": True,
        "cid": cid,
        "name": new_name,
        "how": how,
        "cost_d": paid_cost_d,
        "deed_id": deed_id,
        "event_id": ev_id,
        "feast_event_id": feast_ev_id,
        "proclaimed": proclaimed,
    }


# ---------------------------------------------------------------------------
# Lapse & Tick (ceremony_tick)
# ---------------------------------------------------------------------------

def _release_vigil_hold(conn, cid, vigil_room=None, now_min=None):
    """Release any chapel/vigil HOLD order and walk on `cid`."""
    if not cid:
        return
    try:
        from db import order_engine as oe
        if vigil_room and now_min is not None:
            rec = oe.active_order(conn, cid, now_min)
            if rec and rec.get("room") == vigil_room:
                oe.clear(conn, cid)
        else:
            oe.clear(conn, cid)
    except Exception:
        pass
    try:
        from db import idle_engine as ie
        g = (ie._notes.get(cid) or {}).get("goto")
        if g and (not vigil_room or vigil_room in (g.get("dest"), g.get("final"))):
            ie._notes[cid].pop("goto", None)
    except Exception:
        pass


def on_ceremony_lapsed(conn, node_or_id, now_min=None):
    """Called when a 'knighting' ceremony passes its 2-hour grace window without
    the candidate being dubbed. Records the lapsed ceremony for the docket,
    closes ceremony guests, and bumps the matters epoch."""
    ev_id = node_or_id.get("id") if isinstance(node_or_id, dict) else str(node_or_id or "")
    if not ev_id:
        return
    row = _one(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.subject_id, e.target_id, e.abs_minute, e.detail, e.state",
        {"id": ev_id},
    )
    if not row:
        return
    lord_id, target_id, abs_min, raw_det, state = (
        row[0] or "",
        row[1] or "",
        int(row[2] or 0),
        row[3] or "",
        row[4] or "",
    )
    try:
        det = json.loads(raw_det) if raw_det else {}
    except Exception:
        det = {}
    if not isinstance(det, dict):
        det = {}
    if det.get("dubbed"):
        return
    cid = target_id or det.get("candidate_cid") or ""
    now_min = int(now_min if now_min is not None else _now_abs(conn))
    if state != "lapsed":
        det["outcome"] = "missed"
        det["settled_at"] = now_min
        if "vigil" in det and isinstance(det["vigil"], dict):
            det["vigil"]["until"] = 0
        conn.execute(
            "MATCH (e:EventNode {id: $id}) SET e.state = 'lapsed', e.detail = $d",
            {"id": ev_id, "d": json.dumps(det)},
        )
    if cid:
        _release_vigil_hold(conn, cid, now_min=now_min)
    try:
        from db import guests
        guests.close(conn, ev_id, max(1, now_min // 1440), why="lapsed")
    except Exception:
        pass
    if cid and lord_id:
        data, make = _load_make_state(conn)
        if ev_id not in make["lapsed_ceremonies"]:
            make["lapsed_ceremonies"][ev_id] = {
                "event_id": ev_id,
                "lord_id": lord_id,
                "cid": cid,
                "guest_ids": list(det.get("guest_ids") or ()),
                "lapsed_day": max(1, now_min // 1440),
                "ceremony_day": max(1, abs_min // 1440),
                "state": "open",
            }
            _save_make_state(conn, data)
    _bump_matters()


def _candidate_departed_or_invalid(conn, fort_id, cid):
    """True when `cid` is dead, imprisoned/captive, away at war, already a
    knight, or has departed the household (Edge Guard 2)."""
    if (
        not _alive(conn, cid)
        or _imprisoned(conn, cid)
        or _in_war_field(conn, cid)
        or _is_knight(conn, cid)
    ):
        return True
    row = _one(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id, coalesce(c.home_id, ''), coalesce(c.serves_cid, '') ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    if not row or not row[0]:
        return True
    if not fort_id:
        return False
    residents = _fort_resident_cids(conn, fort_id)
    if cid in residents:
        return False
    home_id = str(row[1] or "")
    serves_cid = str(row[2] or "")
    try:
        from db import knights
        homes = set(knights.seat_homes(conn, fort_id))
        if home_id and home_id in homes:
            return False
        if serves_cid:
            pid = _player_id(conn)
            if serves_cid == pid or serves_cid in residents:
                return False
            top_tid = _lord_top_title(conn, pid) if pid else None
            if top_tid:
                for k in knights.roster(conn, top_tid) or ():
                    if isinstance(k, dict) and k.get("cid") == serves_cid:
                        return False
    except Exception:
        pass
    return True


def ceremony_tick(conn, abs_minute=None):
    """Advance knighting ceremonies, chapel vigils, guest stays, and hedge-knight
    offers at `abs_minute`."""
    now = int(abs_minute if abs_minute is not None else _now_abs(conn))
    today_ord = now // 1440 if now > 0 else _today_ord(conn)

    # 1. Advance guest stays (P2v guests.tick)
    try:
        from db import guests
        guests.tick(conn, now)
    except Exception as exc:
        print(f"[knights_make] guests.tick skipped: {exc}")
    # A visit's guest who is 'leaving' rides at the evening bell (db/visits.py).
    try:
        from db import visits
        visits.tick(conn, now)
    except Exception as exc:
        print(f"[knights_make] visits.tick skipped: {exc}")

    # 2. Expire any 3-day hedge-knight offers and 2-day battle-worthy offers whose due_day has passed
    data, make = _load_make_state(conn)
    dirty_offers = False
    for ocid, orec in list(make["offers"].items()):
        if not isinstance(orec, dict) or orec.get("state") != "open":
            continue
        due_day = int(orec.get("due_day") or 0)
        if not _alive(conn, ocid) or (due_day and today_ord > due_day):
            orec["state"] = "lapsed"
            dirty_offers = True
            _depart_hedge_knight_to_county(
                conn,
                ocid,
                orec.get("fort_id") or "",
                today_ord,
                ref_id=f"knight_offer:{ocid}",
                why="offer_lapsed",
            )
            ms_key = f"knight_hedge:{ocid}"
            srec = (make.get("marshal_suggestions") or {}).get(ms_key)
            if isinstance(srec, dict) and srec.get("state") == "open":
                srec["state"] = "lapsed"
                lid = str(srec.get("lord_id") or orec.get("lord_id") or _player_id(conn) or "")
                if lid:
                    make.setdefault("marshal_cooldown", {})[lid] = (
                        today_ord + _marshal_cooldown_days(lid, ms_key, today_ord)
                    )
    for ms_id, srec in list((make.get("marshal_suggestions") or {}).items()):
        if not isinstance(srec, dict) or srec.get("state") != "open":
            continue
        if srec.get("kind") == "knight_hedge":
            hcid = str(srec.get("cid") or "")
            due_day = int(srec.get("due_day") or 0)
            if not hcid or not _alive(conn, hcid) or (due_day and today_ord > due_day):
                srec["state"] = "lapsed"
                if hcid in make["offers"] and isinstance(make["offers"][hcid], dict):
                    make["offers"][hcid]["state"] = "lapsed"
                dirty_offers = True
                _depart_hedge_knight_to_county(
                    conn,
                    hcid,
                    srec.get("fort_id") or "",
                    today_ord,
                    ref_id=ms_id,
                    why="offer_lapsed",
                )
                lid = str(srec.get("lord_id") or _player_id(conn) or "")
                if lid:
                    make.setdefault("marshal_cooldown", {})[lid] = (
                        today_ord + _marshal_cooldown_days(lid, ms_id, today_ord)
                    )
    for wcid, wrec in list(make["worthy"].items()):
        if not isinstance(wrec, dict) or wrec.get("state") != "open":
            continue
        raised_day = int(wrec.get("raised_day") or today_ord)
        if not _alive(conn, wcid) or _is_knight(conn, wcid) or today_ord > raised_day + 2:
            wrec["state"] = "lapsed"
            dirty_offers = True
    if dirty_offers:
        _save_make_state(conn, data)
        _bump_matters()

    # 3. Inspect live 'knighting' EventNodes for Edge Guard 2 & Chapel Vigil
    rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'knighting' "
        "AND e.state IN ['scheduled', 'gathering', 'open'] "
        "RETURN e.id, e.fort_id, e.room_id, e.subject_id, e.target_id, "
        "e.state, e.abs_minute, e.detail ORDER BY e.abs_minute, e.id",
    )
    for ev_id, fort_id, _room_id, lord_id, target_id, _state, at_min, raw_det in rows:
        at_min = int(at_min or 0)
        try:
            det = json.loads(raw_det) if raw_det else {}
        except Exception:
            det = {}
        if not isinstance(det, dict):
            det = {}
        cid = target_id or det.get("candidate_cid") or ""
        vigil_room = (det.get("vigil") or {}).get("room") if isinstance(det.get("vigil"), dict) else None

        # Edge Guard 2: candidate died, imprisoned, marched to war, or departed
        if not cid or _candidate_departed_or_invalid(conn, fort_id, cid):
            _release_vigil_hold(conn, cid, vigil_room=vigil_room, now_min=now)
            det["outcome"] = "cancelled"
            det["settled_at"] = now
            if "vigil" in det and isinstance(det["vigil"], dict):
                det["vigil"]["until"] = 0
            finished_via_ap = False
            try:
                from db import appointment_engine as ap
                node = ap._node(conn, ev_id)
                if node and isinstance(node.get("detail"), dict):
                    node["detail"].update(det)
                    ap._finish(conn, node, "cancelled", now, ap._locations())
                    finished_via_ap = True
            except Exception:
                finished_via_ap = False
            if not finished_via_ap:
                conn.execute(
                    "MATCH (e:EventNode {id: $id}) SET e.state = 'cancelled', e.detail = $d",
                    {"id": ev_id, "d": json.dumps(det)},
                )
            try:
                from db import guests
                guests.close(conn, ev_id, today_ord, why="candidate_unavailable")
            except Exception:
                pass
            if cid and lord_id:
                try:
                    from db import word
                    word.send_word(
                        conn,
                        facts=[f"The dubbing of {word.tok(cid)} cannot go forward, for the candidate is no longer at hand."],
                        subjects=[cid],
                        origin_id=fort_id or "",
                        scope="household",
                        kind="knighting_cancelled",
                        at_minute=now,
                    )
                except Exception:
                    pass
            _bump_matters()
            continue

        # Chapel vigil (Edge Guard 9): 21:00 on (ceremony_day - 1) until 06:00 on ceremony_day
        ceremony_day = at_min // 1440
        vigil_start = (ceremony_day - 1) * 1440 + 21 * 60
        vigil_end = ceremony_day * 1440 + 6 * 60
        chapel_id = vigil_room
        chapel_name = (det.get("vigil") or {}).get("room_name") if isinstance(det.get("vigil"), dict) else None
        if not chapel_id and fort_id:
            chapel_id, chapel_name = _find_chapel(conn, fort_id)

        if vigil_start <= now < vigil_end and chapel_id:
            if not det.get("vigil_started"):
                det["vigil_started"] = True
                det["vigil"] = {
                    "cid": cid,
                    "room": chapel_id,
                    "room_name": chapel_name or "Chapel",
                    "start": vigil_start,
                    "until": vigil_end,
                }
                conn.execute(
                    "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                    {"id": ev_id, "d": json.dumps(det)},
                )
            # Council two-halves pattern: order_engine.give_order (HOLD) +
            # idle_engine._begin_goto (LEGS). Re-issued on reload mid-vigil (Guard 9).
            try:
                from db import order_engine as oe
                rem_min = max(10, int(vigil_end - now))
                rec = oe.active_order(conn, cid, now)
                if not rec or rec.get("room") != chapel_id or rec.get("kind") != "goto":
                    oe.give_order(
                        conn, cid, "goto", chapel_id, chapel_name or "Chapel",
                        rem_min, now, by_cid=lord_id,
                    )
            except Exception as exc:
                print(f"[knights_make] vigil order skipped for {cid}: {exc}")
            locs = {}
            try:
                import tick_engine
                if callable(getattr(tick_engine, "_get_locations", None)):
                    _gl = tick_engine._get_locations()
                    if isinstance(_gl, dict):
                        locs = _gl
            except Exception:
                pass
            goto_res = None
            try:
                from db import idle_engine as ie
                ie.consume_pending_approach(conn, cid)
                goto_res = ie._begin_goto(
                    conn, fort_id, cid, _name_of(conn, cid) or "the squire",
                    chapel_id, chapel_name or "Chapel",
                    locs, now,
                )
            except Exception:
                goto_res = None
            if isinstance(locs, dict) and cid not in locs and goto_res != "goto:begin":
                locs[cid] = chapel_id

        if now >= vigil_end and det.get("vigil_started") and not det.get("vigil_done"):
            _release_vigil_hold(conn, cid, vigil_room=chapel_id, now_min=now)
            det["vigil_done"] = True
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                {"id": ev_id, "d": json.dumps(det)},
            )
            try:
                from db import religion
                religion.grant_piety(conn, cid, 5, reason="knighting_vigil")
            except Exception:
                pass
            try:
                srow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.stress, 0)", {"c": cid})
                if srow is not None:
                    new_s = max(0, int(srow[0] or 0) - 5)
                    conn.execute("MATCH (c:Character {id: $c}) SET c.stress = $s", {"c": cid, "s": new_s})
            except Exception:
                pass

    # 4. Drive the shared appointment_engine tick (gathering at T-30, lapse at T+120)
    try:
        from db import appointment_engine as ap
        ap.call_due(conn, now)
    except Exception as exc:
        print(f"[knights_make] appointment tick skipped: {exc}")

    # 5. Discover due squires and Marshal suggestions (once a day)
    pid_cur = _player_id(conn)
    if pid_cur:
        _discover_due_squires(conn, pid_cur, today_ord)
        data_d, make_d = _load_make_state(conn)
        roll_days = make_d.get("marshal_roll_day")
        if not isinstance(roll_days, dict):
            roll_days = {}
            make_d["marshal_roll_day"] = roll_days
        if int(roll_days.get(pid_cur, 0) or 0) != today_ord:
            roll_days[pid_cur] = int(today_ord)
            _save_make_state(conn, data_d)
            _discover_marshal_suggestions(conn, pid_cur, today_ord, check_find_roll=True)


# ---------------------------------------------------------------------------
# Squires at 21 (let_go), Field / Battle Worthy (raise_worthy, on_player_battle)
# ---------------------------------------------------------------------------

def let_go(conn, lord_id, cid, day):
    """Let go `cid`:
      - When `cid` is a sworn Household Knight (e.g. `set_retinue` downward),
        parts ways via `knights.desert_one` / `knights.on_leave`, shifts
        opinion/esteem, and syncs the lord's military cache.
      - When `cid` is a squire who turned 21 (or a battle-worthy / lapsed
        ceremony candidate), clears 'Squire' and `serves_cid`, calls
        `household_roles.reassign`, records a mild esteem/opinion hit via
        `virtues.judge`, and departs him cleanly without queueing a
        `household_knight` replacement.
    """
    from db import deeds
    from db import finance_engine as fe
    from db import finance_military as fm
    from db import knights
    from db import purse
    from db import virtues

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    day = int(day if day is not None else _today_ord(conn))
    if not cid:
        return {"ok": False, "reason": "No soul named."}

    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')",
        {"c": cid},
    )
    roles = list(row[0] or []) if row else []
    old_serves = (row[1] or "") if row else ""
    seat_fort = _lord_seat_fort(conn, lord_id) if lord_id else ""
    top_tid = _lord_top_title(conn, lord_id) if lord_id else None

    if "Household Knight" in roles or "Knight" in roles:
        st = fe._load_state(conn)
        k_entry = None
        if top_tid:
            knights.migrate_player(conn, st, top_tid)
            knights.sync(conn, st, top_tid)
            ros = knights.roster(conn, top_tid, state=st)
            k_entry = next((k for k in ros if k.get("cid") == cid), None)
        duty = k_entry.get("duty") if k_entry else None
        if duty != "hall":
            return {
                "ok": False,
                "error": "not_in_hall",
                "reason": "Only a knight free in the hall may be let go.",
            }

        wage = int(knights.lance_wage(conn, cid) or fm.RETINUE_WAGE)
        wrec = (
            (st.get("wage_arrears") or {}).get(cid)
            if isinstance(st.get("wage_arrears"), dict)
            else None
        )
        arrears_owed = 0
        if isinstance(wrec, dict) and (not wrec.get("by") or wrec.get("by") == lord_id):
            arrears_owed = max(0, int(wrec.get("owed") or 0))
        if arrears_owed <= 0 and top_tid:
            arr_m = int((st.get("arrears") or {}).get(top_tid, 0) or 0)
            if arr_m > 0:
                arrears_owed = arr_m * int(knights.lance_wage(conn, cid) or wage)

        total_due = arrears_owed + wage
        moved = 0
        if top_tid:
            moved = int(
                purse.transfer(
                    conn,
                    (purse.TITLE, top_tid),
                    (purse.CHAR, cid),
                    total_due,
                    "Dismissed knight's month",
                    partial=True,
                    day_ord=day,
                )
                or 0
            )
        owed_d = int(total_due - moved)
        if arrears_owed > 0 and owed_d <= 0:
            if isinstance(st.get("wage_arrears"), dict):
                st["wage_arrears"].pop(cid, None)
                fe._save_state(conn, st)
        elif owed_d > 0:
            # The title holds less than what is owed: the knight is paid what it holds and the
            # rest is ARREARS he is owed - never coin made from nothing (scarcity v2.15 A; was a
            # direct credit of the shortfall to his purse).
            try:
                from db import wages_pay
                mkey_lg = fe._month_key(datetime.date.fromordinal(day))
                if arrears_owed > 0 and isinstance(st.get("wage_arrears"), dict) and cid in st["wage_arrears"]:
                    st["wage_arrears"][cid]["owed"] = int(owed_d)
                    st["wage_arrears"][cid]["last"] = mkey_lg
                else:
                    wages_pay.add_arrears(st, cid, lord_id, owed_d, mkey_lg)
                fe._save_state(conn, st)
            except Exception as exc:
                print(f"[knights_make] dismissal arrears skipped: {exc}")

        if arrears_owed > 0 and owed_d > 0:
            # Letting a knight go while owing him arrears without paying the arrears owed plus the
            # month counts as left_unpaid — no dodging the name the day before the account (K1b).
            if top_tid:
                knights.leave_unpaid(conn, top_tid, cid=cid, state=st, day_ord=day)
            else:
                knights.on_leave(conn, cid, strip_roles=True, fort_id=seat_fort or None)
            cdict = getattr(conn, "__dict__", None)
            deed_id = cdict.get("_sov_last_left_unpaid_deed") if isinstance(cdict, dict) else None
            if lord_id:
                for k_cid in _kin_ids(conn, cid):
                    if k_cid != lord_id:
                        _shift_edge(conn, k_cid, lord_id, "OPINION_OF", -8)
            _release_vigil_hold(conn, cid)
            _sync_lord_knights(conn, lord_id)
            _bump_matters()
            return {
                "ok": True,
                "cid": cid,
                "deed_id": deed_id,
                "left_unpaid": True,
                "paid_d": int(moved),
                "owed_d": owed_d,
            }

        if top_tid:
            knights.desert_one(conn, top_tid, cid=cid)
        else:
            knights.on_leave(conn, cid, strip_roles=True, fort_id=seat_fort or None)

        deed_id = None
        if lord_id:
            try:
                deed_id = deeds.record(
                    conn,
                    "officer_dismissed",
                    lord_id,
                    victim_id=cid,
                    place_id=seat_fort or "",
                    fort_id=seat_fort or "",
                    minute=_now_abs(conn),
                    facts=["household_knight"],
                    text="dismissed from the hall's household knights",
                    origin="play",
                    ref_id=cid,
                    crime_key="",
                )
            except Exception as exc:
                print(f"[knights_make] let_go deed skipped: {exc}")
            try:
                virtues.judge(
                    conn, cid, lord_id,
                    (), ("Generous", "Loyal"),
                    virtues.W_FIRSTHAND, why="dismissed knight", deed_id=deed_id or "",
                )
            except Exception:
                pass
            _shift_edge(conn, cid, lord_id, "OPINION_OF", -15)
            for k_cid in _kin_ids(conn, cid):
                if k_cid != lord_id:
                    _shift_edge(conn, k_cid, lord_id, "OPINION_OF", -8)
        _release_vigil_hold(conn, cid)
        _sync_lord_knights(conn, lord_id)
        _bump_matters()
        return {"ok": True, "cid": cid, "deed_id": deed_id, "paid_d": int(moved), "owed_d": owed_d}

    is_squire = ("Squire" in roles) or bool(old_serves)
    if is_squire and row:
        keep_roles = [r for r in roles if r not in ("Squire", "Page", "Household")]
        if not keep_roles:
            keep_roles = ["Resident"]
        try:
            from db.household_generator import _ensure_serves_column
            _ensure_serves_column(conn)
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.roles = $r, c.serves_cid = ''",
                {"c": cid, "r": keep_roles},
            )
        except Exception:
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.roles = $r",
                {"c": cid, "r": keep_roles},
            )

        # Depart him from the castle structures/beds into the county settlement if one exists
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        dest_sett = ""
        if seat_fort:
            town = _one(
                conn,
                "MATCH (cnty:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}), "
                "(cnty)-[:CONTAINS]->(s:LocationNode) "
                "WHERE cnty.type = 'County' AND s.type IN ['Settlement', 'Village'] "
                "RETURN s.id ORDER BY s.id LIMIT 1",
                {"f": seat_fort},
            )
            if town and town[0]:
                dest_sett = town[0]
            if not dest_sett:
                try:
                    dest_sett = knights._fallback_settlement_outside_fort(conn, seat_fort) or ""
                except Exception:
                    dest_sett = ""
            if dest_sett:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                    "CREATE (c)-[:LOCATED_IN]->(s)",
                    {"c": cid, "s": dest_sett},
                )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": dest_sett or ""},
        )
        knights.on_leave(conn, cid, new_home=dest_sett or None, strip_roles=False, fort_id=seat_fort or None, was_knight=True)

        if old_serves:
            try:
                from db import household_roles as hr
                hr.reassign(conn, old_serves, fort_id=seat_fort)
                if seat_fort:
                    hr.ensure_fort_household_roles(conn, seat_fort, is_doctor=True)
            except Exception as exc:
                print(f"[knights_make] let_go reassign skipped: {exc}")

        if lord_id:
            try:
                virtues.judge(
                    conn, cid, lord_id,
                    (), ("Generous", "Just"),
                    virtues.W_FIRSTHAND, why="dismissed candidate",
                )
            except Exception:
                pass
            _shift_edge(conn, cid, lord_id, "OPINION_OF", -10)
            for k_cid in _kin_ids(conn, cid):
                if k_cid != lord_id:
                    _shift_edge(conn, k_cid, lord_id, "OPINION_OF", -5)

    # Release any active vigil hold and cancel any active ceremony for `cid`
    now_min = _now_abs(conn)
    _release_vigil_hold(conn, cid, now_min=now_min)
    ev_id = ceremony_for(conn, cid)
    if ev_id:
        finished_via_ap = False
        try:
            from db import appointment_engine as ap
            node = ap._node(conn, ev_id)
            if node and isinstance(node.get("detail"), dict):
                node["detail"]["outcome"] = "cancelled"
                node["detail"]["settled_at"] = now_min
                if "vigil" in node["detail"] and isinstance(node["detail"]["vigil"], dict):
                    node["detail"]["vigil"]["until"] = 0
                ap._finish(conn, node, "cancelled", now_min, ap._locations())
                finished_via_ap = True
        except Exception:
            finished_via_ap = False
        if not finished_via_ap:
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.state = 'cancelled'",
                {"id": ev_id},
            )
        try:
            from db import guests
            guests.close(conn, ev_id, day, why="let_go")
        except Exception:
            pass

    data, make = _load_make_state(conn)
    make["squires"][cid] = {
        "lord_id": lord_id,
        "cid": cid,
        "raised_day": (make["squires"].get(cid) or {}).get("raised_day", day),
        "state": "let_go",
    }
    if cid in make["worthy"]:
        make["worthy"][cid]["state"] = "let_go"
    for _old_ev, rec in list(make["lapsed_ceremonies"].items()):
        if isinstance(rec, dict) and rec.get("cid") == cid and rec.get("state") == "open":
            rec["state"] = "let_go"
    _save_make_state(conn, data)
    _bump_matters()
    return {"ok": True, "cid": cid}


def raise_worthy(conn, lord_id, cid, day, war_id="", charge=True):
    """Mark non-knight household soul `cid` as worthy of spurs, charge horse
    and harness through `purse.transfer` (when raising a non-squire), send word
    from the marshal, and open the `knight_raise:{cid}` matter card."""
    from db import household_generator as hg
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    day = int(day if day is not None else _today_ord(conn))
    if not lord_id or not cid or lord_id == cid:
        return {"ok": False, "reason": "Invalid candidate."}
    if not _alive(conn, cid) or _imprisoned(conn, cid) or _is_knight(conn, cid):
        return {"ok": False, "reason": "Candidate is not eligible."}

    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, c.gender", {"c": cid})
    if not crow:
        return {"ok": False, "reason": "Candidate is not eligible."}
    roles = list(crow[0] or [])
    gender = str(crow[1] or "")
    age = _age_of(conn, cid, day)
    if age is not None and age < 16:
        return {"ok": False, "reason": "Only adults of sixteen or older may be raised."}
    if gender != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
        return {"ok": False, "reason": "The custom of the faith does not grant spurs to women."}

    is_squire = ("Squire" in roles) or (hg.role_key_of(roles) == "squire")
    if not is_worthy(conn, lord_id, cid, today=day):
        return {
            "ok": False,
            "reason": "Only a worthy soul of your household may be raised.",
        }

    if knights.paymaster_refuses(conn, lord_id, cid):
        cand_name = _name_of(conn, cid) or "The candidate"
        return {
            "ok": False,
            "error": "paymaster_refused",
            "reason": f"{cand_name} declines your offer of spurs while word of unpaid wages follows your hall.",
        }

    paid_harness = False
    paid_cost_d = 0
    # The lord raising a man from his book pays here; the field-dub OFFER after a
    # battle (charge=False) moves no coin mid-battle - dub() collects on the day.
    if not is_squire and charge:
        cand_name = _name_of(conn, cid) or "worthy guard"
        ok_coin, paid_cost_d = _spend_coin(
            conn,
            lord_id,
            HORSE_AND_HARNESS_COST,
            None,
            f"Horse and harness for {cand_name}",
            day_ord=day,
        )
        if not ok_coin:
            return {
                "ok": False,
                "reason": "Your treasury cannot cover the horse and harness (1l).",
            }
        paid_harness = True

    data, make = _load_make_state(conn)
    make["worthy"][cid] = {
        "lord_id": lord_id,
        "cid": cid,
        "raised_day": day,
        "war_id": str(war_id or ""),
        "paid_harness": paid_harness,
        "harness_paid": paid_harness,
        "state": "open",
    }
    _save_make_state(conn, data)

    seat_fort = _lord_seat_fort(conn, lord_id)
    marshal_cid = None
    if seat_fort:
        try:
            from db.household_generator import role_key_of
            for mcid, mroles in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles ORDER BY c.id",
                {"ids": sorted(_fort_resident_cids(conn, seat_fort))},
            ):
                if role_key_of(mroles or []) == "marshal":
                    marshal_cid = mcid
                    break
        except Exception:
            pass

    try:
        from db import word
        fact_line = (
            f"{word.tok(cid)} fought well and may be worthy of spurs."
            if war_id
            else f"{word.tok(cid)} has proved skill at arms and been commended for the spurs."
        )
        word.send_word(
            conn,
            facts=[fact_line],
            subjects=[cid],
            origin_id=seat_fort or "",
            scope="auto",
            kind="knight_worthy",
            bearer=marshal_cid,
        )
    except Exception as exc:
        print(f"[knights_make] raise_worthy word skipped: {exc}")

    _bump_matters()
    return {"ok": True, "cid": cid, "matter_id": f"knight_raise:{cid}", "cost_d": paid_cost_d}


def on_player_battle(conn, war_id, rode_cids, day):
    """After a player battle, pick at most one non-knight household man who rode
    in the battle (only when the player fought on the winning side) by
    deterministic roll and call raise_worthy."""
    lord_id = _player_id(conn)
    if not lord_id:
        return None
    day = int(day if day is not None else _today_ord(conn))

    # If `war_id` is a WarNode in DB, verify the player fought and won the field.
    if war_id:
        wrow = _one(
            conn,
            "MATCH (w:WarNode {id: $id}) RETURN w.detail ORDER BY w.id LIMIT 1",
            {"id": str(war_id)},
        )
        if wrow is not None:
            try:
                wdet = json.loads(wrow[0] or "{}") if wrow[0] else {}
            except Exception:
                wdet = {}
            if not isinstance(wdet, dict):
                wdet = {}
            p_titles = {
                r[0] for r in _rows(
                    conn,
                    "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id",
                    {"c": lord_id},
                )
                if r and r[0]
            }
            hrows = _rows(
                conn,
                "MATCH (h:HostNode) WHERE h.war_id = $w AND h.state <> 'disbanded' "
                "RETURN h.id, h.side, h.owner_title, coalesce(h.commander_cid, ''), coalesce(h.contributions, '') "
                "ORDER BY h.id",
                {"w": str(war_id)},
            )
            if hrows:
                phost_side = ""
                phost_cmd = ""
                for _hid, hside, howner, hcmd, hcon_raw in hrows:
                    try:
                        hcon = json.loads(hcon_raw or "{}") if hcon_raw else {}
                    except Exception:
                        hcon = {}
                    if howner in p_titles or any(t in p_titles and int(hcon.get(t, 0)) > 0 for t in hcon):
                        phost_side = hside or ""
                        phost_cmd = hcmd or ""
                        break
                if not phost_side:
                    summ = wdet.get("summons") or {}
                    if summ.get("answer") == "answer_call" and summ.get("side") in ("attacker", "defender"):
                        for _hid, hside, _howner, hcmd, _hcon_raw in hrows:
                            if hside == summ.get("side"):
                                phost_side = hside or ""
                                phost_cmd = hcmd or ""
                                break
                if not phost_side:
                    return None
                rep = wdet.get("battle")
                if isinstance(rep, dict):
                    step = int(rep.get("step") or 0)
                    rep_winner = rep.get("winner") or (
                        "attacker" if step > 0 else ("defender" if step < 0 else "")
                    )
                    if not rep_winner or rep_winner != phost_side:
                        return None
                pres = wdet.get("present") or {}
                p_present = int(pres.get("day") or -1) == day
                if phost_cmd != lord_id and not p_present and lord_id not in (rode_cids or ()):
                    return None

    _data, make = _load_make_state(conn)

    def _eligible_man(c):
        if not c or c == lord_id or not _alive(conn, c) or _imprisoned(conn, c):
            return False
        if _is_knight(conn, c):
            return False
        if (make["worthy"].get(c) or {}).get("state") == "open":
            return False
        return is_worthy(conn, lord_id, c, today=day)

    candidates = [str(c) for c in dict.fromkeys(rode_cids or ()) if _eligible_man(str(c))]
    if not candidates:
        return None

    candidates.sort(
        key=lambda c: (
            zlib.crc32(f"battle_worthy|{war_id}|{day}|{c}".encode()) & 0xFFFFFFFF,
            c,
        )
    )
    chosen = candidates[0]
    res = raise_worthy(conn, lord_id, chosen, day, war_id=war_id, charge=False)
    if not res.get("ok"):
        return None
    return chosen


# ---------------------------------------------------------------------------
# Hedge Knight Offer (hedge_knight_offer, take_service, send_off)
# ---------------------------------------------------------------------------

def _hedge_band_mult(martial_val):
    """Fee multiplier for a hedge knight by his martial band (K6):
    green (<= 8) -> 0.5x, seasoned (9..12) -> 1.0x, veteran (13..16) -> 1.5x,
    master (17+) -> 2.0x."""
    m = int(martial_val)
    if m <= 8:
        return 0.5
    if m <= 12:
        return 1.0
    if m <= 16:
        return 1.5
    return 2.0


def hedge_knight_fee_for(conn, lord_id, cid):
    """Hiring fee for hedge knight `cid`: HEDGE_KNIGHT_FEE scaled by his
    martial band and `knights.paymaster_fee_mult(conn, lord_id)`."""
    from db import knights
    from db import war_engine as we

    m_val = int(we.martial_of(conn, cid)) if cid else 9
    b_mult = _hedge_band_mult(m_val)
    pm_mult = float(knights.paymaster_fee_mult(conn, lord_id)) if lord_id else 1.0
    return int(round(HEDGE_KNIGHT_FEE * b_mult * pm_mult))


def _county_settlement_for_fort(conn, fort_id):
    """Return a settlement or village LocationNode id in `fort_id`'s county
    (falling back to `knights._fallback_settlement_outside_fort` or `fort_id`)."""
    from db import knights

    if not fort_id:
        fort_id = _lord_seat_fort(conn, _player_id(conn)) or ""
    if fort_id:
        town = _one(
            conn,
            "MATCH (cnty:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}), "
            "(cnty)-[:CONTAINS]->(s:LocationNode) "
            "WHERE cnty.type = 'County' AND s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id LIMIT 1",
            {"f": fort_id},
        )
        if town and town[0]:
            return town[0]
        try:
            fb = knights._fallback_settlement_outside_fort(conn, fort_id)
            if fb:
                return fb
        except Exception:
            pass
    any_sett = _one(
        conn,
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id LIMIT 1",
    )
    if any_sett and any_sett[0]:
        return any_sett[0]
    return fort_id or ""


def _depart_hedge_knight_to_county(conn, cid, fort_id, today_ord, ref_id="", why="offer_lapsed"):
    """Close any gatehouse guest lodging for hedge knight `cid`, clear any bed
    in the keep, and place him in a county settlement (`LOCATED_IN` + `home_id`)
    so no unplaced soul or leaked guest lodging remains."""
    from db import knights

    if not cid:
        return ""
    for r_id in dict.fromkeys([f"knight_offer:{cid}", f"knight_hedge:{cid}", str(ref_id or "")]):
        if not r_id:
            continue
        try:
            from db import guests
            guests.close(conn, r_id, int(today_ord or _today_ord(conn)), why=why)
        except Exception:
            pass

    if not _alive(conn, cid) or _is_household_knight(conn, cid):
        return ""

    dest_sett = _county_settlement_for_fort(conn, fort_id)
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    if dest_sett:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
            "CREATE (c)-[:LOCATED_IN]->(s)",
            {"c": cid, "s": dest_sett},
        )
    try:
        knights._ensure_home_col(conn)
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.home_id = $h",
            {"c": cid, "h": dest_sett or ""},
        )
    except Exception:
        pass
    try:
        import tick_engine
        if getattr(tick_engine, "_conn", None) is conn:
            locs = tick_engine._get_locations()
            if isinstance(locs, dict):
                if dest_sett:
                    locs[cid] = dest_sett
                else:
                    locs.pop(cid, None)
    except Exception:
        pass
    return dest_sett


def _find_roaming_hedge_knight(conn, fort_id, make_st=None, marshal_cid=""):
    """Find a living, unattached roaming hedge knight (`'Knight' IN c.roles` and
    not `'Household Knight'`), preferring one in `fort_id`'s county who has not
    yet had an offer and whom the Marshal judges worthy, before minting a new
    soul."""
    if make_st is None:
        _d, make_st = _load_make_state(conn)
    offers = (make_st or {}).get("offers") or {}
    msugs = (make_st or {}).get("marshal_suggestions") or {}
    open_cids = {
        ocid for ocid, orec in offers.items()
        if isinstance(orec, dict) and orec.get("state") == "open"
    }
    for _ms_id, srec in msugs.items():
        if isinstance(srec, dict) and srec.get("state") == "open" and srec.get("cid"):
            open_cids.add(str(srec.get("cid")))

    county_nodes = set()
    if fort_id:
        crow = _one(
            conn,
            "MATCH (cnty:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $f}) "
            "WHERE cnty.type = 'County' RETURN cnty.id ORDER BY cnty.id LIMIT 1",
            {"f": fort_id},
        )
        if crow and crow[0]:
            county_id = crow[0]
            county_nodes.add(county_id)
            for (nid,) in _rows(
                conn,
                "MATCH (cnty:LocationNode {id: $c})-[:CONTAINS]->(n:LocationNode) RETURN n.id",
                {"c": county_id},
            ):
                if nid:
                    county_nodes.add(nid)

    titled_cids = {
        r[0] for r in _rows(
            conn,
            "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id",
        )
        if r and r[0]
    }

    rows = _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "  AND 'Knight' IN c.roles "
        "  AND NOT 'Household Knight' IN c.roles "
        "  AND NOT 'Player' IN c.roles "
        "  AND coalesce(c.council_of, '') = '' "
        "RETURN c.id, coalesce(c.home_id, '') ORDER BY c.id",
    )
    candidates = []
    for cid, home_id in rows:
        if not cid or cid in open_cids or cid in titled_cids:
            continue
        if _imprisoned(conn, cid):
            continue
        lrow = _one(
            conn,
            "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id LIMIT 1",
            {"c": cid},
        )
        loc_id = (lrow[0] if lrow and lrow[0] else "") or ""
        in_county = bool(
            not county_nodes
            or (loc_id and loc_id in county_nodes)
            or (home_id and home_id in county_nodes)
        )
        prior_offer = 1 if cid in offers else 0
        worthy_rank = 0
        b_idx = 0
        if marshal_cid:
            _w, b_idx = marshal_judgement(conn, marshal_cid, cid)
            worthy_rank = 0 if b_idx >= 2 else 1
        candidates.append((prior_offer, 0 if in_county else 1, worthy_rank, -b_idx, cid))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][4]


def hedge_knight_offer(conn, lord_id, day, seed=None):
    """Mint (or reuse a roaming unattached) dubbed hedge knight at the lord's
    gatehouse, lodge him for 3 days via guests.lodge, send word, and open the
    `knight_offer:{cid}` matter card."""
    from db import household_generator as hg
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    day = int(day if day is not None else _today_ord(conn))
    if not lord_id:
        return {"ok": False, "reason": "No lord."}

    seat_fort = _lord_seat_fort(conn, lord_id)
    if not seat_fort:
        return {"ok": False, "reason": "No seat fort."}

    seed_key = str(seed) if seed is not None else f"hedge_knight|{seat_fort}|{day}"
    if knights.paymaster_refuses(conn, lord_id, seed_key) or (
        seed is None and knights.paymaster_refuses(conn, lord_id, str(day))
    ):
        return {
            "ok": False,
            "error": "paymaster_refused",
            "reason": "The Marshal reports that no hedge knight will ride to your gate while word of unpaid wages follows your name.",
        }

    data, make = _load_make_state(conn)
    cid = _find_roaming_hedge_knight(conn, seat_fort, make_st=make) if seed is None else None
    reused = bool(cid)
    if not cid:
        cid = hg.mint_hedge_knight(conn, seat_fort, seed_key, current_date=_game_date(conn, day))
    if not cid:
        return {"ok": False, "reason": "Could not mint hedge knight."}

    fee = hedge_knight_fee_for(conn, lord_id, cid)
    ref_id = f"knight_offer:{cid}"
    due_day = day + 3
    try:
        from db import guests
        guests.lodge(conn, seat_fort, cid, "hedge_knight", due_day, ref_id=ref_id)
    except Exception as exc:
        print(f"[knights_make] guests.lodge hedge_knight skipped: {exc}")

    data, make = _load_make_state(conn)
    make["offers"][cid] = {
        "lord_id": lord_id,
        "cid": cid,
        "fort_id": seat_fort,
        "raised_day": day,
        "due_day": due_day,
        "fee": fee,
        "kind": "knight_offer",
        "reused": reused,
        "state": "open",
    }
    _save_make_state(conn, data)

    try:
        from db import word
        word.send_word(
            conn,
            facts=[f"A knight-errant at the gate, {word.tok(cid)}, asks to enter your service."],
            subjects=[cid],
            origin_id=seat_fort,
            scope="household",
            kind="hedge_knight_offer",
            until=due_day * 1440,
        )
    except Exception as exc:
        print(f"[knights_make] hedge_knight word skipped: {exc}")

    _bump_matters()
    return {
        "ok": True,
        "cid": cid,
        "name": _name_of(conn, cid),
        "fee": fee,
        "matter_id": ref_id,
        "due_day": due_day,
        "reused": reused,
    }


def sync_seeker_offer(conn, lord_id, cid, today=None, fin_state=None):
    """Synchronize `make['offers'][cid]` for a knight seeker lodged at `lord_id`'s court, locking
    `fee` once computed so a change-of-mind re-offer under guest-right keeps the exact same fee."""
    from db import finance_engine as fe
    from db import seekers

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    if not lord_id or not cid:
        return None
    v = seekers.seek_row(conn, cid)
    st = fin_state if isinstance(fin_state, dict) else fe._load_state(conn)
    rec = ((st or {}).get(seekers.STORE_KEY) or {}).get(cid)
    soul = seekers._soul(conn, cid)
    if (
        not v
        or str(v.get("host") or "") != lord_id
        or not soul
        or soul.get("dead")
        or (isinstance(rec, dict) and seekers._done(rec))
        or not seekers._is_knight(rec or {}, soul)
    ):
        close_seeker_offer(conn, cid, "closed")
        return None

    today_i = int(today if today is not None else _today_ord(conn))
    data, make = _load_make_state(conn)
    existing_orec = (make.get("offers") or {}).get(cid)
    if not isinstance(existing_orec, dict):
        existing_orec = {}

    prev_fee = int(existing_orec.get("fee") or 0)
    fee = prev_fee if prev_fee > 0 else int(hedge_knight_fee_for(conn, lord_id, cid))

    rec_d = rec if isinstance(rec, dict) else {}
    offer_state = str(rec_d.get("offer_state") or "")
    arrive_day = int(rec_d.get("lodged_day") or v.get("arrive_day") or today_i)
    told_or_arrive = int(rec_d.get("told_day") or arrive_day)

    if offer_state == "guest_right":
        due_day = int(rec_d.get("guest_right_until_day") or (today_i + seekers.GUEST_RIGHT_DAYS))
    elif offer_state == "asking_guest_right":
        due_day = int(rec_d.get("refused_day") or today_i) + seekers.GUEST_RIGHT_ASK_DAYS
    elif rec_d.get("lord_told"):
        due_day = told_or_arrive + seekers.PLAYER_SEEKER_WAIT_DAYS
    else:
        due_day = arrive_day + seekers.SEASON_DAYS

    if offer_state == "guest_right" and existing_orec.get("state") == "declined_under_guest_right":
        state_val = "declined_under_guest_right"
    elif offer_state == "asking_guest_right":
        state_val = "asking_guest_right"
    elif offer_state in ("", "guest_right"):
        state_val = "open"
    else:
        state_val = "closed"

    entry = {
        "cid": cid,
        "lord_id": lord_id,
        "fort_id": str(v.get("dest") or rec_d.get("fort") or ""),
        "raised_day": arrive_day,
        "due_day": due_day,
        "fee": fee,
        "seeker": True,
        "guest_right": offer_state == "guest_right",
        "plea": str(rec_d.get("guest_right_plea") or ""),
        "lord_told": bool(rec_d.get("lord_told")),
        "state": state_val,
    }
    if make["offers"].get(cid) != entry:
        make["offers"][cid] = entry
        _save_make_state(conn, data)
    return entry


def close_seeker_offer(conn, cid, state="taken"):
    """Close any seeker-backed `make['offers'][cid]` record."""
    if not cid:
        return False
    cid = str(cid)
    data, make = _load_make_state(conn)
    orec = (make.get("offers") or {}).get(cid)
    if isinstance(orec, dict) and orec.get("seeker") and orec.get("state") != str(state):
        orec["state"] = str(state)
        _save_make_state(conn, data)
        _bump_matters()
        return True
    return False


def take_hedge_knight(conn, lord_id, cid, day):
    """Accept a hedge knight into household service (`take_service` verb)."""
    from db import knights
    from db import purse

    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    day = int(day if day is not None else _today_ord(conn))
    if not lord_id or not cid or not _alive(conn, cid):
        return {"ok": False, "reason": "No longer at your gate."}

    _data_pre, make_pre = _load_make_state(conn)
    orec_pre = (make_pre.get("offers") or {}).get(cid) or {}
    locked_fee = int(orec_pre.get("fee") or 0) if isinstance(orec_pre, dict) else 0
    fee = locked_fee if locked_fee > 0 else hedge_knight_fee_for(conn, lord_id, cid)
    if fee > 0:
        k_name = _name_of(conn, cid) or "hedge knight"
        ok_coin, _paid = _spend_coin(
            conn,
            lord_id,
            fee,
            (purse.CHAR, cid),
            f"Hiring fee for {k_name}",
            day_ord=day,
        )
        if not ok_coin:
            return {
                "ok": False,
                "reason": "Your treasury cannot cover the hiring fee.",
            }

    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles = [r for r in (row[0] or []) if r != "Knight"] if row else []
    for must_role in ("Resident", "Household", "Household Knight"):
        if must_role not in roles:
            roles.append(must_role)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = true",
        {"c": cid, "r": roles},
    )

    for r_id in (f"knight_offer:{cid}", f"knight_hedge:{cid}"):
        try:
            from db import guests
            guests.close(conn, r_id, day, why="taken_into_service")
        except Exception:
            pass

    seat_fort = _lord_seat_fort(conn, lord_id)
    if seat_fort:
        keep_id = knights.keep_of_fort(conn, seat_fort) or seat_fort
        knights._ensure_home_col(conn)
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
            {"c": cid, "k": keep_id},
        )
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $k", {"c": cid, "k": keep_id})
        knights.assign_bed_for(conn, cid, keep_id)
        try:
            from db.household_generator import ensure_station_relations
            ensure_station_relations(conn, seat_fort, only_cid=cid)
        except Exception:
            pass
    try:
        from db import household_generator as _hg
        _hg._mark_acquainted(conn, cid, lord_id)
    except Exception as exc:
        print(f"[knights_make] acquaint hired knight {cid} skipped: {exc}")

    data, make = _load_make_state(conn)
    if cid in make["offers"]:
        make["offers"][cid]["state"] = "taken"
    ms_key = f"knight_hedge:{cid}"
    if ms_key in (make.get("marshal_suggestions") or {}):
        srec = make["marshal_suggestions"][ms_key]
        if isinstance(srec, dict) and srec.get("state") == "open":
            srec["state"] = "accepted"
            make.setdefault("marshal_cooldown", {})[lord_id] = (
                day + _marshal_cooldown_days(lord_id, ms_key, day)
            )
    _save_make_state(conn, data)
    _sync_lord_knights(conn, lord_id)
    try:
        from db import seekers
        seekers.on_hired_into_household(conn, lord_id, cid, day)
    except Exception as exc:
        print(f"[knights_make] seeker close on take_hedge_knight skipped: {exc}")
    _bump_matters()
    return {"ok": True, "cid": cid, "name": _name_of(conn, cid), "fee": fee}


def send_off_hedge_knight(conn, lord_id, cid, day):
    """Turn away a hedge knight at the gate (`send_off` verb)."""
    lord_id = str(lord_id or _player_id(conn) or "")
    cid = str(cid or "")
    day = int(day if day is not None else _today_ord(conn))
    seat_fort = _lord_seat_fort(conn, lord_id) if lord_id else ""
    data, make = _load_make_state(conn)
    orec = (make.get("offers") or {}).get(cid) or {}

    try:
        from db import seekers
        s_row = seekers.seek_row(conn, cid)
    except Exception:
        seekers = None
        s_row = None

    if seekers is not None and (orec.get("seeker") or (s_row and str(s_row.get("host") or "") == lord_id)):
        s_info = seekers.seeking_service_info(conn, cid)
        if s_info is not None and s_info.get("host") == lord_id:
            ostate = str(s_info.get("offer_state") or "")
            if ostate == "guest_right":
                if cid in make["offers"]:
                    make["offers"][cid]["state"] = "declined_under_guest_right"
                else:
                    make["offers"][cid] = {
                        "cid": cid,
                        "lord_id": lord_id,
                        "fort_id": str(s_info.get("fort_id") or seat_fort or ""),
                        "seeker": True,
                        "guest_right": True,
                        "state": "declined_under_guest_right",
                    }
                _save_make_state(conn, data)
                _bump_matters()
                return {
                    "ok": True,
                    "cid": cid,
                    "name": _name_of(conn, cid),
                    "under_guest_right": True,
                }
            if ostate in ("", "asking_guest_right"):
                res = seekers.refuse_seeker(conn, lord_id, cid, day)
                if not res.get("ok"):
                    return res
                _bump_matters()
                return {
                    "ok": True,
                    "cid": cid,
                    "name": _name_of(conn, cid),
                    "asking_guest_right": True,
                    "plea": res.get("plea", ""),
                    "narration": res.get("narration", ""),
                }

    fort_id = str(orec.get("fort_id") or seat_fort or "")
    _depart_hedge_knight_to_county(
        conn, cid, fort_id, day, ref_id=f"knight_offer:{cid}", why="sent_off"
    )
    dirty = False
    if cid in make["offers"]:
        make["offers"][cid]["state"] = "sent_off"
        dirty = True
    ms_key = f"knight_hedge:{cid}"
    if ms_key in (make.get("marshal_suggestions") or {}):
        srec = make["marshal_suggestions"][ms_key]
        if isinstance(srec, dict) and srec.get("state") == "open":
            srec["state"] = "declined"
            if lord_id:
                make.setdefault("marshal_cooldown", {})[lord_id] = (
                    day + _marshal_cooldown_days(lord_id, ms_key, day)
                )
            dirty = True
    if dirty:
        _save_make_state(conn, data)
    _bump_matters()
    return {"ok": True, "cid": cid, "name": _name_of(conn, cid)}


# ---------------------------------------------------------------------------
# Retire Honourably (K5m)
# ---------------------------------------------------------------------------

def retire_honourably(conn, lord_cid, cid, day=None):
    """Stand an old or long-serving household knight down with honour:
      - leaves the hall's service WITHOUT `officer_dismissed` and without a
        betrayal judgement;
      - paid out his month (and any owed arrears);
      - keeps his regard of the lord and gains a little;
      - records deed kind `'knight_retired'` (shows Generous & Loyal via
        `virtues.judge()`);
      - stays a noble soul (keeps `'Sir'`/`'Dame'`), his `'Household Knight'`
        role goes, and his `home_id` stays where it is."""
    from db import deeds
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import knights
    from db import purse
    from db import virtues

    lord_id = str(lord_cid or _player_id(conn) or "")
    cid = str(cid or "")
    day = int(day if day is not None else _today_ord(conn))
    if not lord_id or not cid or not _alive(conn, cid):
        return {"ok": False, "reason": "No such knight stands in your hall."}

    knights._ensure_home_col(conn)
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.name, c.roles, coalesce(c.home_id, '')",
        {"c": cid},
    )
    if not row:
        return {"ok": False, "reason": "No such knight stands in your hall."}
    k_name = str(row[0] or _name_of(conn, cid) or "the knight")
    roles = list(row[1] or [])
    old_home = str(row[2] or "")
    if "Household Knight" not in roles and "Knight" not in roles:
        return {"ok": False, "reason": "That soul is not a household knight of your hall."}

    seat_fort = _lord_seat_fort(conn, lord_id) or ""
    top_tid = _lord_top_title(conn, lord_id)
    st = fe._load_state(conn)
    k_entry = None
    if top_tid:
        knights.migrate_player(conn, st, top_tid)
        knights.sync(conn, st, top_tid)
        ros = knights.roster(conn, top_tid, state=st)
        k_entry = next((k for k in ros if k.get("cid") == cid), None)
    if k_entry and k_entry.get("duty") != "hall":
        return {
            "ok": False,
            "error": "not_in_hall",
            "reason": "Only a knight at home in the hall may be stood down.",
        }

    # his whole lance is paid out, not a flat knight's wage (Knights II K1b)
    from db import council_engine
    from db import knights as _kn_ret
    council_engine.leave_court(conn, cid)
    st = fe._load_state(conn)
    wage = int(_kn_ret.lance_wage(conn, cid))
    wrec = (
        (st.get("wage_arrears") or {}).get(cid)
        if isinstance(st.get("wage_arrears"), dict)
        else None
    )
    arrears_owed = 0
    if isinstance(wrec, dict) and (not wrec.get("by") or wrec.get("by") == lord_id):
        arrears_owed = max(0, int(wrec.get("owed") or 0))
    if arrears_owed <= 0 and top_tid:
        arr_m = int((st.get("arrears") or {}).get(top_tid, 0) or 0)
        if arr_m > 0:
            arrears_owed = arr_m * int(knights.lance_wage(conn, cid) or wage)

    total_due = arrears_owed + wage
    moved = 0
    if top_tid and total_due > 0:
        moved = int(
            purse.transfer(
                conn,
                (purse.TITLE, top_tid),
                (purse.CHAR, cid),
                total_due,
                f"Retired knight's month for {k_name}",
                partial=True,
                day_ord=day,
            )
            or 0
        )
    owed_d = max(0, int(total_due - moved))
    if isinstance(st.get("wage_arrears"), dict) and owed_d <= 0:
        st["wage_arrears"].pop(cid, None)

    # Strip 'Household Knight' and 'Captain of the Guard' while keeping him a noble Resident at his home.
    r_after = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    cur_roles = list(r_after[0] or []) if r_after else roles
    _strip_retire = {"household knight", "captain of the guard", "guard sergeant", "watch sergeant"}
    new_roles = [r for r in cur_roles if str(r).strip().lower() not in _strip_retire]
    if "Resident" not in new_roles:
        new_roles.insert(0, "Resident")
    kept_home = old_home or (knights.keep_of_fort(conn, seat_fort) if seat_fort else "") or seat_fort
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.roles = $r, c.is_noble = true, c.home_id = $h, c.council_of = ''",
        {"c": cid, "r": new_roles, "h": kept_home},
    )

    knights.release_squire_of(conn, cid)
    mil_map = st.get("military") or {}
    for _tid, m_book in list(mil_map.items()):
        if not isinstance(m_book, dict):
            continue
        for key in ("patrol_cids", "escort_cids"):
            lst = m_book.get(key)
            if isinstance(lst, list) and cid in lst:
                m_book[key] = [x for x in lst if x != cid]
    knights.sync_player_titles(conn, state=st)
    fe._save_state(conn, st)

    now_min = day * 1440 if day > 0 else _now_abs(conn)
    deed_id = None
    try:
        deed_id = deeds.record(
            conn,
            "knight_retired",
            lord_id,
            partner_ids=(cid,),
            roles={cid: "knight"},
            place_id=seat_fort or "",
            fort_id=seat_fort or "",
            minute=now_min,
            facts=["household_knight"],
            text=f"stood {k_name} down with honour",
            origin="play",
            ref_id=cid,
            crime_key="",
        )
    except Exception as exc:
        print(f"[knights_make] retire_honourably deed skipped: {exc}")

    try:
        virtues.judge(
            conn,
            cid,
            lord_id,
            ("Generous", "Loyal"),
            (),
            virtues.W_FIRSTHAND,
            why="knight_retired",
            deed_id=deed_id or "",
            graced=True,
        )
    except Exception as exc:
        print(f"[knights_make] retire_honourably virtues.judge skipped: {exc}")

    _shift_edge(conn, cid, lord_id, "OPINION_OF", 10)
    _shift_edge(conn, cid, lord_id, "TRUST_OF", 5)
    for k_cid in _kin_ids(conn, cid):
        if k_cid != lord_id:
            _shift_edge(conn, k_cid, lord_id, "OPINION_OF", 5)

    data, make = _load_make_state(conn)
    ms_key = f"knight_retire:{cid}"
    if ms_key in (make.get("marshal_suggestions") or {}):
        srec = make["marshal_suggestions"][ms_key]
        if isinstance(srec, dict) and srec.get("state") == "open":
            srec["state"] = "accepted"
            make.setdefault("marshal_cooldown", {})[lord_id] = (
                day + _marshal_cooldown_days(lord_id, ms_key, day)
            )
            _save_make_state(conn, data)

    _release_vigil_hold(conn, cid)
    _sync_lord_knights(conn, lord_id)
    _bump_matters()
    return {
        "ok": True,
        "cid": cid,
        "name": k_name,
        "deed_id": deed_id,
        "paid_d": int(moved),
        "owed_d": owed_d,
    }


# ---------------------------------------------------------------------------
# Marshal Suggestions (K5m)
# ---------------------------------------------------------------------------

def _seated_marshal(conn, lord_id):
    """Return the seated Marshal's cid for `lord_id` via `officer_missions.seat_holder`."""
    if not lord_id:
        return ""
    try:
        from db import officer_missions as om
        mcid = om.seat_holder(conn, lord_id, "marshal")
        if mcid and _alive(conn, mcid) and not _imprisoned(conn, mcid):
            return str(mcid)
    except Exception:
        pass
    return ""


def _marshal_at_home(conn, lord_id, today=None):
    """Return the Marshal's cid if and only if he is seated on `lord_id`'s
    council and at home (not on a mission, not riding in a host or journey,
    and not located outside the seat fort)."""
    mcid = _seated_marshal(conn, lord_id)
    if not mcid:
        return ""
    today_ord = int(today if today is not None else _today_ord(conn))
    try:
        from db import finance_engine as fe
        from db import officer_missions as om
        st = fe._load_state(conn)
        if not om.on_duty(st, mcid, today_ord):
            return ""
    except Exception:
        pass
    try:
        from db import knights
        if mcid in knights._riding_cids(conn) or mcid in knights._with_lord_cids(conn):
            return ""
        seat_fort = _lord_seat_fort(conn, lord_id)
        if seat_fort:
            lrow = _one(
                conn,
                "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id LIMIT 1",
                {"c": mcid},
            )
            if lrow and lrow[0]:
                loc_fort = knights.fort_of_node(conn, lrow[0])
                if loc_fort != seat_fort:
                    return ""
    except Exception:
        pass
    try:
        from db import noble_travel
        if mcid in noble_travel.away_cids():
            return ""
    except Exception:
        pass
    return mcid


def _marshal_cooldown_days(lord_id, matter_id, day):
    """Keyed 15..30 day cooldown after a Marshal suggestion closes."""
    h = zlib.crc32(f"marshal_cd|{lord_id}|{matter_id}|{int(day)}".encode("utf-8")) & 0xFFFFFFFF
    return 15 + (h % 16)


def marshal_cooldown_until(conn, lord_id=None):
    """Return the day ordinal until which the Marshal's suggestion slot is on
    cooldown for `lord_id` (0 if none)."""
    lord_id = str(lord_id or _player_id(conn) or "")
    _d, make = _load_make_state(conn)
    return int((make.get("marshal_cooldown") or {}).get(lord_id, 0) or 0)


def marshal_find_chance(conn, marshal_cid):
    """How often the Marshal finds a candidate on a pass rides on his own
    martial (`skills.skill_of(conn, marshal_cid, 'martial')`): a poor Marshal
    finds fewer."""
    from db import skills
    if not marshal_cid:
        return 0.0
    m_val = int(skills.skill_of(conn, marshal_cid, "martial"))
    return round(min(0.85, max(0.08, 0.08 + 0.04 * m_val)), 4)


def _marshal_finds_today(conn, lord_id, marshal_cid, day):
    """Keyed roll for whether the Marshal finds someone on `day`."""
    p = marshal_find_chance(conn, marshal_cid)
    if p <= 0.0:
        return False
    roll = (zlib.crc32(f"marshal_find|{lord_id}|{marshal_cid}|{int(day)}".encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0
    return roll < p


def _close_marshal_suggestion(conn, lord_id, matter_id, new_state, today):
    """Mark Marshal suggestion `matter_id` as `new_state` and set the 15..30 day
    keyed cooldown on `make['marshal_cooldown'][lord_id]`."""
    lord_id = str(lord_id or _player_id(conn) or "")
    today = int(today if today is not None else _today_ord(conn))
    data, make = _load_make_state(conn)
    msugs = make.setdefault("marshal_suggestions", {})
    srec = msugs.get(matter_id)
    cd_days = _marshal_cooldown_days(lord_id, matter_id, today)
    if isinstance(srec, dict):
        srec["state"] = str(new_state or "closed")
        srec["closed_day"] = today
    else:
        msugs[matter_id] = {
            "id": matter_id,
            "lord_id": lord_id,
            "state": str(new_state or "closed"),
            "closed_day": today,
        }
    if lord_id:
        make.setdefault("marshal_cooldown", {})[lord_id] = today + cd_days
    _save_make_state(conn, data)
    _bump_matters()
    return today + cd_days


def _open_marshal_suggestion(conn, lord_id, today=None):
    """Validate and return the single open Marshal suggestion dict for `lord_id`
    (or None if none is open). Lapses any open suggestion whose target soul is
    no longer eligible or whose due_day has passed."""
    lord_id = str(lord_id or _player_id(conn) or "")
    today = int(today if today is not None else _today_ord(conn))
    data, make = _load_make_state(conn)
    msugs = make.setdefault("marshal_suggestions", {})
    dirty = False
    found_open = None

    for ms_id, srec in sorted(msugs.items()):
        if not isinstance(srec, dict) or srec.get("state") != "open":
            continue
        if srec.get("lord_id") and srec["lord_id"] != lord_id:
            continue
        kind = str(srec.get("kind") or "")
        cid = str(srec.get("cid") or "")
        due_day = int(srec.get("due_day") or 0)

        valid = bool(cid and _alive(conn, cid) and not _imprisoned(conn, cid))
        if valid and due_day and today > due_day:
            valid = False
        if valid and kind == "knight_commend":
            if _is_knight(conn, cid) or ceremony_for(conn, cid):
                valid = False
        elif valid and kind == "knight_hedge":
            if _is_household_knight(conn, cid):
                valid = False
        elif valid and kind in ("knight_post", "knight_retire"):
            from db import knights
            top_tid = _lord_top_title(conn, lord_id)
            ros = knights.roster(conn, top_tid) if top_tid else []
            k_ent = next((k for k in ros if k.get("cid") == cid), None)
            if not k_ent or k_ent.get("duty") != "hall":
                valid = False

        if not valid:
            srec["state"] = "lapsed"
            dirty = True
            if kind == "knight_hedge" and cid:
                if cid in make["offers"] and isinstance(make["offers"][cid], dict):
                    make["offers"][cid]["state"] = "lapsed"
                _depart_hedge_knight_to_county(
                    conn, cid, srec.get("fort_id") or "", today, ref_id=ms_id, why="offer_lapsed"
                )
            make.setdefault("marshal_cooldown", {})[lord_id] = (
                today + _marshal_cooldown_days(lord_id, ms_id, today)
            )
            continue

        if found_open is None:
            found_open = srec
        else:
            # Enforce at most one open suggestion at a time
            srec["state"] = "superseded"
            dirty = True

    if dirty:
        _save_make_state(conn, data)
    return found_open


def marshal_suggest(conn, lord_id, kind, cid="", duty="", day=None, ignore_cooldown=False):
    """Table a Marshal suggestion (`knight_commend`, `knight_hedge`,
    `knight_post`, or `knight_retire`) if a Marshal is seated at home, no other
    Marshal suggestion is open, and cooldown has expired."""
    from db import household_generator as hg
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    today = int(day if day is not None else _today_ord(conn))
    if not lord_id:
        return {"ok": False, "reason": "No lord."}

    marshal_cid = _marshal_at_home(conn, lord_id, today)
    if not marshal_cid:
        return {
            "ok": False,
            "error": "no_marshal_at_home",
            "reason": "No Marshal is seated and at home in your hall.",
        }

    open_sug = _open_marshal_suggestion(conn, lord_id, today)
    if open_sug is not None:
        return {
            "ok": False,
            "error": "already_open",
            "reason": "The Marshal already has an open suggestion before you.",
            "open_id": open_sug.get("id", ""),
        }

    data, make = _load_make_state(conn)
    cd_until = int((make.get("marshal_cooldown") or {}).get(lord_id, 0) or 0)
    if not ignore_cooldown and today < cd_until:
        return {
            "ok": False,
            "error": "cooldown",
            "reason": "The Marshal has no new matter to bring so soon.",
            "cooldown_until": cd_until,
        }

    seat_fort = _lord_seat_fort(conn, lord_id) or ""
    if kind == "knight_commend":
        cid = str(cid or "")
        if not cid or not _alive(conn, cid) or _is_knight(conn, cid):
            return {"ok": False, "reason": "Invalid candidate to commend."}
        word_str, band_idx = marshal_judgement(conn, marshal_cid, cid)
        ms_id = f"knight_commend:{cid}"
        srec = {
            "id": ms_id,
            "kind": "knight_commend",
            "lord_id": lord_id,
            "proposer_cid": marshal_cid,
            "cid": cid,
            "fort_id": seat_fort,
            "word": word_str,
            "band_index": band_idx,
            "raised_day": today,
            "due_day": today + 14,
            "state": "open",
        }
        make.setdefault("marshal_suggestions", {})[ms_id] = srec
        _save_make_state(conn, data)
        _bump_matters()
        return {"ok": True, "id": ms_id, "cid": cid, "proposer_cid": marshal_cid, "word": word_str, "band_index": band_idx}

    if kind == "knight_hedge":
        reused = False
        if not cid:
            cid = _find_roaming_hedge_knight(conn, seat_fort, make_st=make, marshal_cid=marshal_cid) or ""
            reused = bool(cid)
        if not cid:
            seed_key = f"knight_hedge|{seat_fort}|{today}"
            if knights.paymaster_refuses(conn, lord_id, seed_key):
                return {
                    "ok": False,
                    "error": "paymaster_refused",
                    "reason": "No hedge knight of good name will enter your hall while word of unpaid wages follows you.",
                }
            cid = hg.mint_hedge_knight(conn, seat_fort, seed_key, current_date=_game_date(conn, today)) or ""
            if cid:
                _w0, b0 = marshal_judgement(conn, marshal_cid, cid)
                if b0 < 2:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 10", {"c": cid})
        if not cid or not _alive(conn, cid):
            return {"ok": False, "reason": "No hedge knight found in the county."}
        word_str, band_idx = marshal_judgement(conn, marshal_cid, cid)
        fee = hedge_knight_fee_for(conn, lord_id, cid)
        due_day = today + 3
        ms_id = f"knight_hedge:{cid}"
        try:
            from db import guests
            guests.lodge(conn, seat_fort, cid, "hedge_knight", due_day, ref_id=ms_id)
        except Exception as exc:
            print(f"[knights_make] guests.lodge knight_hedge skipped: {exc}")

        data, make = _load_make_state(conn)
        make["offers"][cid] = {
            "lord_id": lord_id,
            "cid": cid,
            "fort_id": seat_fort,
            "raised_day": today,
            "due_day": due_day,
            "fee": fee,
            "kind": "knight_hedge",
            "proposer_cid": marshal_cid,
            "reused": reused,
            "state": "open",
        }
        srec = {
            "id": ms_id,
            "kind": "knight_hedge",
            "lord_id": lord_id,
            "proposer_cid": marshal_cid,
            "cid": cid,
            "fort_id": seat_fort,
            "word": word_str,
            "band_index": band_idx,
            "fee": fee,
            "reused": reused,
            "raised_day": today,
            "due_day": due_day,
            "state": "open",
        }
        make.setdefault("marshal_suggestions", {})[ms_id] = srec
        _save_make_state(conn, data)
        _bump_matters()
        return {
            "ok": True,
            "id": ms_id,
            "cid": cid,
            "proposer_cid": marshal_cid,
            "word": word_str,
            "band_index": band_idx,
            "fee": fee,
            "reused": reused,
        }

    if kind == "knight_post":
        cid = str(cid or "")
        duty = str(duty or "send_on_patrol")
        if duty not in ("send_on_patrol", "assign_escort"):
            return {"ok": False, "reason": "Unknown knight posting duty."}
        if not cid or not _alive(conn, cid):
            return {"ok": False, "reason": "No knight named for posting."}
        word_str, band_idx = marshal_judgement(conn, marshal_cid, cid)
        ms_id = f"knight_post:{cid}:{duty}"
        srec = {
            "id": ms_id,
            "kind": "knight_post",
            "duty": duty,
            "lord_id": lord_id,
            "proposer_cid": marshal_cid,
            "cid": cid,
            "fort_id": seat_fort,
            "word": word_str,
            "band_index": band_idx,
            "raised_day": today,
            "due_day": today + 7,
            "state": "open",
        }
        make.setdefault("marshal_suggestions", {})[ms_id] = srec
        _save_make_state(conn, data)
        _bump_matters()
        return {
            "ok": True,
            "id": ms_id,
            "cid": cid,
            "duty": duty,
            "proposer_cid": marshal_cid,
            "word": word_str,
            "band_index": band_idx,
        }

    if kind == "knight_retire":
        cid = str(cid or "")
        if not cid or not _alive(conn, cid):
            return {"ok": False, "reason": "No knight named to stand down."}
        word_str, band_idx = marshal_judgement(conn, marshal_cid, cid)
        ms_id = f"knight_retire:{cid}"
        srec = {
            "id": ms_id,
            "kind": "knight_retire",
            "lord_id": lord_id,
            "proposer_cid": marshal_cid,
            "cid": cid,
            "fort_id": seat_fort,
            "word": word_str,
            "band_index": band_idx,
            "raised_day": today,
            "due_day": today + 14,
            "state": "open",
        }
        make.setdefault("marshal_suggestions", {})[ms_id] = srec
        _save_make_state(conn, data)
        _bump_matters()
        return {
            "ok": True,
            "id": ms_id,
            "cid": cid,
            "proposer_cid": marshal_cid,
            "word": word_str,
            "band_index": band_idx,
        }

    return {"ok": False, "reason": "Unknown Marshal suggestion kind."}


def _discover_marshal_suggestions(conn, lord_id, today=None, force=False, check_find_roll=False):
    """Discover and table at most one Marshal suggestion when a Marshal is
    seated and at home, no suggestion is currently open, and the 15..30 day
    cooldown has passed. Runs beside `_discover_due_squires`."""
    from db import finance_engine as fe
    from db import knights

    lord_id = str(lord_id or _player_id(conn) or "")
    if not lord_id:
        return None
    today = int(today if today is not None else _today_ord(conn))

    marshal_cid = _marshal_at_home(conn, lord_id, today)
    if not marshal_cid:
        return None

    open_sug = _open_marshal_suggestion(conn, lord_id, today)
    if open_sug is not None:
        return open_sug

    _data, make = _load_make_state(conn)
    cd_until = int((make.get("marshal_cooldown") or {}).get(lord_id, 0) or 0)
    if today < cd_until:
        return None

    if check_find_roll and not _marshal_finds_today(conn, lord_id, marshal_cid, today):
        return None

    seat_fort = _lord_seat_fort(conn, lord_id)
    if not seat_fort:
        return None

    msugs = make.get("marshal_suggestions") or {}
    comm_set = _commended_cids(conn)
    res_cids = [
        c for c in _fort_resident_cids(conn, seat_fort)
        if c and c not in (lord_id, marshal_cid)
    ]

    # 1. Non-arms household men (e.g. a seasoned cook, groom, smith) whom the Marshal judges worthy (band >= 2)
    if res_cids:
        from db import lieges
        from db import skills
        commend_cands = []
        for cid, roles, gender in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "AND coalesce(c.council_of, '') = '' "
            "RETURN c.id, c.roles, c.gender ORDER BY c.id",
            {"ids": res_cids},
        ):
            rlist = list(roles or [])
            if "Household" not in rlist or "Squire" in rlist or "Page" in rlist or "Player" in rlist:
                continue
            if _is_knight(conn, cid) or _arms_role_label(rlist) is not None or _is_clergy_roles(rlist):
                continue
            if cid in comm_set or ceremony_for(conn, cid):
                continue
            if f"knight_commend:{cid}" in msugs:
                continue
            if _imprisoned(conn, cid) or _in_war_field(conn, cid) or lieges.is_ruler(conn, cid):
                continue
            if _candidate_departed_or_invalid(conn, seat_fort, cid) or not _in_lord_household(conn, lord_id, cid):
                continue
            age = _age_of(conn, cid, today)
            if age is not None and age < 16:
                continue
            if (gender or "Male") != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
                continue
            _word, b_idx = marshal_judgement(conn, marshal_cid, cid)
            if b_idx >= 2:
                m_true = int(skills.skill_of(conn, cid, "martial"))
                commend_cands.append((-b_idx, -m_true, cid))
        commend_cands.sort()
        for _nb, _nm, cid in commend_cands:
            res = marshal_suggest(conn, lord_id, "knight_commend", cid=cid, day=today)
            if res.get("ok"):
                return _open_marshal_suggestion(conn, lord_id, today)

    # 2. Old household knights in the hall (age >= 60) -> knight_retire:{cid}
    top_tid = _lord_top_title(conn, lord_id)
    st = fe._load_state(conn)
    ros = knights.roster(conn, top_tid, state=st) if top_tid else []
    hall_knights = [
        k["cid"] for k in ros
        if isinstance(k, dict) and k.get("duty") == "hall" and k.get("cid") and k.get("cid") != marshal_cid
    ]
    retire_cands = []
    for kcid in hall_knights:
        if f"knight_retire:{kcid}" in msugs:
            continue
        age = _age_of(conn, kcid, today)
        if age is not None and age >= 60:
            retire_cands.append((-int(age), kcid))
    retire_cands.sort()
    for _nage, kcid in retire_cands:
        res = marshal_suggest(conn, lord_id, "knight_retire", cid=kcid, day=today)
        if res.get("ok"):
            return _open_marshal_suggestion(conn, lord_id, today)

    # 3. Posting advice (`knight_post:{cid}:{duty}`) when a county's roads are bad or a train wants an escort
    if hall_knights and top_tid:
        m_book = (st.get("military") or {}).get(top_tid) or {}
        patrol_cids = list(m_book.get("patrol_cids") or [])
        escort_cids = list(m_book.get("escort_cids") or [])
        bad_roads = False
        if not patrol_cids:
            for (b_str,) in _rows(
                conn,
                "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)"
                "-[:CAPITAL_LOCATION]->(f:LocationNode)<-[:CONTAINS]-(cnty:LocationNode) "
                "WHERE cnty.type = 'County' RETURN cnty.blob ORDER BY cnty.id",
                {"p": lord_id},
            ):
                if not b_str:
                    continue
                try:
                    cblob = json.loads(b_str)
                except Exception:
                    cblob = {}
                if isinstance(cblob, dict) and int(cblob.get("banditry", 0) or 0) >= 35:
                    bad_roads = True
                    break
        if bad_roads:
            for kcid in hall_knights:
                ms_id = f"knight_post:{kcid}:send_on_patrol"
                if ms_id not in msugs:
                    res = marshal_suggest(
                        conn, lord_id, "knight_post", cid=kcid, duty="send_on_patrol", day=today
                    )
                    if res.get("ok"):
                        return _open_marshal_suggestion(conn, lord_id, today)

        wants_escort = False
        if not escort_cids:
            trains = st.get("trains") or []
            if isinstance(trains, dict):
                trains = list(trains.values())
            for tr in (trains if isinstance(trains, list) else []):
                if (
                    isinstance(tr, dict)
                    and tr.get("owner_pid") in (lord_id, "")
                    and tr.get("state") in ("preparing", "active", "on_road", "running")
                    and not tr.get("escorted")
                ):
                    wants_escort = True
                    break
        if wants_escort:
            for kcid in hall_knights:
                ms_id = f"knight_post:{kcid}:assign_escort"
                if ms_id not in msugs:
                    res = marshal_suggest(
                        conn, lord_id, "knight_post", cid=kcid, duty="assign_escort", day=today
                    )
                    if res.get("ok"):
                        return _open_marshal_suggestion(conn, lord_id, today)

    # 4. Unattached roaming hedge knight in the county who has not yet been offered
    roaming_cid = _find_roaming_hedge_knight(conn, seat_fort, make_st=make, marshal_cid=marshal_cid)
    if roaming_cid and roaming_cid not in (make.get("offers") or {}) and f"knight_hedge:{roaming_cid}" not in msugs:
        _w_hk, b_hk = marshal_judgement(conn, marshal_cid, roaming_cid)
        if b_hk >= 2 or force:
            res = marshal_suggest(conn, lord_id, "knight_hedge", cid=roaming_cid, day=today)
            if res.get("ok"):
                return _open_marshal_suggestion(conn, lord_id, today)

    # 5. When forced (or explicit discovery pass), also check arms household men or mint/reuse a hedge knight
    if force:
        if res_cids:
            for cid, roles, gender in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $ids "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.roles, c.gender ORDER BY c.id",
                {"ids": res_cids},
            ):
                rlist = list(roles or [])
                if "Household" not in rlist or "Squire" in rlist or "Page" in rlist or _is_knight(conn, cid):
                    continue
                if cid in comm_set or ceremony_for(conn, cid) or f"knight_commend:{cid}" in msugs:
                    continue
                if (gender or "Male") != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
                    continue
                _w, b_idx = marshal_judgement(conn, marshal_cid, cid)
                if b_idx >= 2:
                    res = marshal_suggest(conn, lord_id, "knight_commend", cid=cid, day=today)
                    if res.get("ok"):
                        return _open_marshal_suggestion(conn, lord_id, today)
        res = marshal_suggest(conn, lord_id, "knight_hedge", day=today)
        if res.get("ok"):
            return _open_marshal_suggestion(conn, lord_id, today)

    return None


# ---------------------------------------------------------------------------
# Matters Integration (matter_cards & act_matter)
# ---------------------------------------------------------------------------

def _discover_due_squires(conn, lord_id, today):
    """Ensure any living squire >= 21 at the lord's seat fort has a record in
    `make['squires']` so `knight_squire:{cid}` appears on the docket."""
    seat_fort = _lord_seat_fort(conn, lord_id)
    if not seat_fort:
        return
    res_cids = set(_fort_resident_cids(conn, seat_fort))
    try:
        from db import knights
        top_tid = _lord_top_title(conn, lord_id)
        ret = knights.roster(conn, top_tid) if top_tid else []
        knight_cids = [k["cid"] for k in ret if isinstance(k, dict) and k.get("cid")] + [lord_id]
        if knight_cids:
            for (cid,) in _rows(
                conn,
                "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.serves_cid IN $kc RETURN c.id",
                {"kc": knight_cids},
            ):
                if cid:
                    res_cids.add(cid)
    except Exception:
        pass
    if not res_cids:
        return
    data, make = _load_make_state(conn)
    dirty = False
    for cid, _roles, _dob, _gender in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND 'Squire' IN c.roles "
        "RETURN c.id, c.roles, c.dob, c.gender ORDER BY c.id",
        {"ids": sorted(res_cids)},
    ):
        if _is_knight(conn, cid):
            continue
        if (_gender or "Male") != "Male" and not _faith_allows_female_knights(conn, lord_id, cid):
            continue
        age = _age_of(conn, cid, today)
        if age is None or age < 21:
            continue
        if cid not in make["squires"]:
            make["squires"][cid] = {
                "lord_id": lord_id,
                "cid": cid,
                "raised_day": int(today),
                "state": "open",
            }
            dirty = True
    if dirty:
        _save_make_state(conn, data)
        _bump_matters()


def _pronouns(conn, cid):
    """Return `(subj, obj, poss, refl)` for `cid` based on `c.gender`."""
    if cid:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
        if row and str(row[0] or "") == "Female":
            return "she", "her", "her", "herself"
    return "he", "him", "his", "himself"


def ceremony_effective_state(conn, ev_id, state, at_min, *, in_hall=False, now_min=None):
    """Sync/compute effective knighting ceremony state against the clock.
    Past the 2-hour grace window, lapses the EventNode via on_ceremony_lapsed.
    Within [at_min, at_min + 120) while the lord stands in the hall, returns
    'open' even if EventNode.state is still 'gathering' or 'scheduled'."""
    now = int(now_min if now_min is not None else _now_abs(conn))
    at_val = int(at_min or 0)
    st = str(state or "")
    if st in ("scheduled", "gathering", "open") and at_val > 0:
        if now >= at_val + 120:
            on_ceremony_lapsed(conn, ev_id, now_min=now)
            return "lapsed"
        if in_hall and at_val <= now < at_val + 120:
            return "open"
    return st


def matter_cards(conn, pid=None, today=None, player_in_room_fn=None):
    """Build raw card dicts for `_adapt_knights` in `matters.py`:
      - knight_ceremony:{event_id}
      - knight_squire:{cid}
      - knight_raise:{cid}
      - knight_offer:{cid}
      - knight_guest_right:{cid}
      - Marshal suggestions (K5m):
          knight_commend:{cid}
          knight_hedge:{cid}
          knight_post:{cid}:{duty}
          knight_retire:{cid}
    """
    pid = str(pid or _player_id(conn) or "")
    if not pid:
        return []
    today = int(today if today is not None else _today_ord(conn))
    try:
        from db import seekers
        seekers.sync_player_knight_seekers(conn, pid, today)
    except Exception as exc:
        print(f"[knights_make] sync_player_knight_seekers skipped: {exc}")
    _data, make = _load_make_state(conn)
    marshal_cid = _marshal_at_home(conn, pid, today) or _seated_marshal(conn, pid)

    cards = []
    ceremony_cids = set()

    # 1. Active or lapsed knighting ceremonies (`knight_ceremony:{event_id}`)
    ev_rows = _rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type = 'knighting' AND e.subject_id = $p "
        "AND e.state IN ['scheduled', 'gathering', 'open', 'lapsed'] "
        "RETURN e.id, e.fort_id, e.room_id, e.room_name, e.target_id, "
        "e.state, e.abs_minute, e.detail ORDER BY e.abs_minute, e.id",
        {"p": pid},
    )
    for ev_id, fort_id, room_id, room_name, target_id, state, at_min, raw_det in ev_rows:
        try:
            det = json.loads(raw_det) if raw_det else {}
        except Exception:
            det = {}
        if not isinstance(det, dict) or det.get("dubbed"):
            continue
        cid = target_id or det.get("candidate_cid") or ""
        if not cid or not _alive(conn, cid) or _is_knight(conn, cid):
            continue
        cand_name = _name_of(conn, cid) or "the squire"
        day_ord = int(at_min or 0) // 1440
        hour = (int(at_min or 0) % 1440) // 60
        in_hall = bool(player_in_room_fn(conn, pid, room_id)) if player_in_room_fn else False
        state = ceremony_effective_state(conn, ev_id, state, at_min, in_hall=in_hall)

        if state == "lapsed":
            lrec = make["lapsed_ceremonies"].get(ev_id)
            if isinstance(lrec, dict) and lrec.get("state") in ("let_go", "rescheduled", "dubbed"):
                continue
            ceremony_cids.add(cid)
            cards.append({
                "id": f"knight_ceremony:{ev_id}",
                "kind": "knight_ceremony",
                "line": f"The missed dubbing of {cand_name}",
                "lede": f"The vigil was kept for {cand_name}, but the hour in the {room_name or 'Great Hall'} passed without the accolade.",
                "about": [cid],
                "raised_day": day_ord or today,
                "due_day": today + 7,
                "cost": "Set a new day or let the matter go.",
                "ref": {
                    "event_id": ev_id,
                    "cid": cid,
                    "fort_id": fort_id or "",
                    "room_id": room_id or "",
                    "room_name": room_name or "Great Hall",
                    "state": "lapsed",
                    "lapsed": True,
                },
                "extra_verbs": [
                    ("reschedule", True, "", {}),
                    ("let_it_go", True, "", {"armed": True}),
                ],
            })
        else:
            ceremony_cids.add(cid)
            dub_ok = (state == "open") and in_hall
            _subj_c, obj_c, _poss_c, _refl_c = _pronouns(conn, cid)
            if state != "open":
                why_not = f"Enter the {room_name or 'Great Hall'} at the appointed hour to dub {obj_c}."
            elif not in_hall:
                why_not = f"Stand in the {room_name or 'Great Hall'} to dub {obj_c}."
            else:
                why_not = ""
            cards.append({
                "id": f"knight_ceremony:{ev_id}",
                "kind": "knight_ceremony",
                "line": f"The dubbing of {cand_name}",
                "lede": f"The dubbing of {cand_name} is set for {room_name or 'the Great Hall'}.",
                "about": [cid],
                "raised_day": today,
                "due_day": day_ord,
                "cost": "After two hours past the hour, the gathering disperses.",
                "ref": {
                    "event_id": ev_id,
                    "cid": cid,
                    "fort_id": fort_id or "",
                    "room_id": room_id or "",
                    "room_name": room_name or "Great Hall",
                    "state": state,
                    "day_ord": day_ord,
                    "hour": hour,
                },
                "extra_verbs": [
                    ("dub", dub_ok, why_not, {"armed": True}),
                ],
            })

    # 2. Squires at 21 (`knight_squire:{cid}`) — carries Marshal as proposer_cid
    for cid, srec in sorted(make["squires"].items()):
        if not isinstance(srec, dict) or srec.get("state") != "open":
            continue
        if srec.get("lord_id") and srec["lord_id"] != pid:
            continue
        if cid in ceremony_cids or not _alive(conn, cid) or _is_knight(conn, cid):
            continue
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        if not row or "Squire" not in (row[0] or []):
            continue
        cand_name = _name_of(conn, cid) or "the squire"
        _subj_sq, _obj_sq, poss_sq, _refl_sq = _pronouns(conn, cid)
        raised = int(srec.get("raised_day") or today)
        sq_ref = {"cid": cid, "kind": "squire"}
        if marshal_cid:
            sq_ref["proposer_cid"] = marshal_cid
        cards.append({
            "id": f"knight_squire:{cid}",
            "kind": "knight_squire",
            "line": f"{cand_name} has come of age for {poss_sq} spurs",
            "lede": f"{cand_name} has served {poss_sq} years as squire and is of age to be dubbed a knight or let go.",
            "about": [cid],
            "proposer_cid": marshal_cid,
            "raised_day": raised,
            "due_day": raised + 14,
            "cost": "",
            "ref": sq_ref,
            "extra_verbs": [
                ("reschedule", True, "", {}),
                ("let_it_go", True, "", {"armed": True}),
            ],
        })

    # the lord's answers riding in a letter (db/matter_post.py): a window does
    # not close under the rider - his word is given, on the road
    try:
        from db import matter_post
        riding = matter_post.riding_ids(conn)
    except Exception as exc:
        print(f"[knights_make] riding answers unread: {exc}")
        riding = set()

    # 3. Battle-worthy candidates (`knight_raise:{cid}`)
    dirty_worthy = False
    for cid, wrec in sorted(make["worthy"].items()):
        if not isinstance(wrec, dict) or wrec.get("state") != "open":
            continue
        if wrec.get("lord_id") and wrec["lord_id"] != pid:
            continue
        raised = int(wrec.get("raised_day") or today)
        if today > raised + 2 and f"knight_raise:{cid}" not in riding:
            wrec["state"] = "lapsed"
            dirty_worthy = True
            continue
        if cid in ceremony_cids or not _alive(conn, cid) or _is_knight(conn, cid):
            continue
        cand_name = _name_of(conn, cid) or "the man-at-arms"
        _subj_w, _obj_w, _poss_w, refl_w = _pronouns(conn, cid)
        cards.append({
            "id": f"knight_raise:{cid}",
            "kind": "knight_raise",
            "line": f"{cand_name} proved worthy of spurs",
            "lede": f"{cand_name} bore {refl_w} well in the fight and has been commended for knighthood.",
            "about": [cid],
            "raised_day": raised,
            "due_day": raised + 2,
            "cost": "",
            "ref": {"cid": cid, "kind": "worthy", "war_id": wrec.get("war_id", "")},
            "extra_verbs": [
                ("dub", True, "", {"armed": True, "how": "field"}),
                ("reschedule", True, "", {}),
                ("let_it_go", True, "", {"armed": True}),
            ],
        })
    if dirty_worthy:
        _save_make_state(conn, _data)

    # 4. Hedge-knight & seeker-knight offers at the gate (`knight_offer:{cid}`, `knight_guest_right:{cid}`)
    for cid, orec in sorted(make["offers"].items()):
        if not isinstance(orec, dict):
            continue
        if orec.get("kind") == "knight_hedge":
            continue
        if orec.get("lord_id") and orec["lord_id"] != pid:
            continue
        is_seeker_offer = bool(orec.get("seeker"))
        ostate = str(orec.get("state") or "")
        if is_seeker_offer:
            if ostate not in ("open", "asking_guest_right"):
                continue
            try:
                from db import seekers
                if not seekers.lord_knows_seeker_at_court(conn, pid, cid, today=today):
                    continue
            except Exception:
                continue
        else:
            if ostate != "open":
                continue

        due = int(orec.get("due_day") or 0)
        _rides = (f"knight_offer:{cid}" in riding or f"knight_guest_right:{cid}" in riding)
        if not _alive(conn, cid) or (due and today > due and not _rides):
            continue
        k_name = _name_of(conn, cid) or "a hedge knight"
        if is_seeker_offer:
            try:
                from db import name_knowledge as _nk
                if not _nk.knows_name(conn, pid, cid):
                    from db import deeds as _dd_nm
                    k_name = _dd_nm.viewer_namer(conn, pid)(cid) or "a knight-errant"
            except Exception:
                pass
        subj_o, obj_o, _poss_o, _refl_o = _pronouns(conn, cid)
        raised = int(orec.get("raised_day") or today)

        if is_seeker_offer and ostate == "asking_guest_right":
            from db import seekers
            plea_s = str(orec.get("plea") or "").strip()
            lede_s = (
                plea_s
                if plea_s
                else f"Refused service, {k_name} asks roof and board for {seekers.GUEST_RIGHT_DAYS} nights before riding on."
            )
            cards.append({
                "id": f"knight_guest_right:{cid}",
                "kind": "knight_guest_right",
                "line": f"{k_name} asks guest-right for a night or two",
                "lede": lede_s,
                "about": [cid],
                "raised_day": raised,
                "due_day": due,
                "cost": (
                    f"Grant: a guest chamber and {seekers.GUEST_RIGHT_DAYS} nights' board "
                    f"({seekers.GUEST_RIGHT_FOOD_UNITS:g} food from store, or {seekers.GUEST_RIGHT_BOARD_D}d). "
                    f"Refuse: turned from the gate."
                ),
                "ref": {
                    "cid": cid,
                    "fort_id": orec.get("fort_id", ""),
                    "kind": "knight_guest_right",
                    "seeker": True,
                },
                "extra_verbs": [
                    ("grant", True, "", {"armed": True}),
                    ("refuse", True, "", {"armed": True}),
                ],
            })
            continue

        if is_seeker_offer:
            from db import finance_model as fm
            fee = int(orec.get("fee") or hedge_knight_fee_for(conn, pid, cid))
            under_gr = bool(orec.get("guest_right"))
            if under_gr:
                line_s = f"{k_name} still lodges under your guest-right"
                lede_s = (
                    f"{k_name} lodges in your guest chamber before riding on; you may still take "
                    f"{obj_o} into your household on the same terms."
                )
            else:
                line_s = f"{k_name} seeks service at your hall"
                lede_s = f"{k_name}, a knight seeking a hall, awaits your word on household service."
            cards.append({
                "id": f"knight_offer:{cid}",
                "kind": "knight_offer",
                "line": line_s,
                "lede": lede_s,
                "about": [cid],
                "raised_day": raised,
                "due_day": due,
                "fee": fee,
                "cost": f"{fee}d signing fee ({fm.fmt_lsd(fee)}).",
                "ref": {
                    "cid": cid,
                    "fort_id": orec.get("fort_id", ""),
                    "fee": fee,
                    "seeker": True,
                    "guest_right": under_gr,
                },
                "extra_verbs": [
                    ("take_service", True, "", {"armed": True}),
                    ("send_off", True, "", {"armed": True}),
                ],
            })
            continue

        cards.append({
            "id": f"knight_offer:{cid}",
            "kind": "knight_offer",
            "line": f"{k_name} asks for service at your gate",
            "lede": f"{k_name}, a knight-errant at the gatehouse, waits three days for your word.",
            "about": [cid],
            "raised_day": raised,
            "due_day": due,
            "cost": f"Unanswered after three days, {subj_o} rides on.",
            "ref": {"cid": cid, "fort_id": orec.get("fort_id", "")},
            "extra_verbs": [
                ("take_service", True, "", {"armed": True}),
                ("send_off", True, "", {"armed": True}),
            ],
        })

    # 5. The Marshal's suggestion (at most one open at a time, only while Marshal is seated & at home)
    marshal_home = _marshal_at_home(conn, pid, today)
    open_sug = _open_marshal_suggestion(conn, pid, today) if marshal_home else None
    if open_sug is not None and marshal_home:
        skind = str(open_sug.get("kind") or "")
        scid = str(open_sug.get("cid") or "")
        prop_cid = str(open_sug.get("proposer_cid") or marshal_home)
        if prop_cid != marshal_home:
            prop_cid = marshal_home
        s_subj, s_obj, s_poss, _s_refl = _pronouns(conn, scid)
        m_name = _name_of(conn, prop_cid) or "The Marshal"
        s_name = _name_of(conn, scid) or ("the woman" if s_subj == "she" else "the man")
        word_str, band_idx = marshal_judgement(conn, prop_cid, scid)
        raised = int(open_sug.get("raised_day") or today)
        due = int(open_sug.get("due_day") or (raised + 14))

        if skind == "knight_commend" and scid not in ceremony_cids:
            cards.append({
                "id": f"knight_commend:{scid}",
                "kind": "knight_commend",
                "line": f"The Marshal commends {s_name} for spurs",
                "lede": f"{m_name} judges {s_name} {word_str} and commends {s_obj} for knighthood.",
                "about": [scid],
                "proposer_cid": prop_cid,
                "raised_day": raised,
                "due_day": due,
                "cost": f"{HORSE_AND_HARNESS_COST}d for horse and harness on acceptance.",
                "ref": {
                    "cid": scid,
                    "kind": "knight_commend",
                    "proposer_cid": prop_cid,
                    "word": word_str,
                    "band_index": band_idx,
                    "cost_d": HORSE_AND_HARNESS_COST,
                },
                "extra_verbs": [
                    ("reschedule", True, "", {}),
                    ("let_it_go", True, "", {"armed": True}),
                ],
            })
        elif skind == "knight_hedge":
            fee = int(open_sug.get("fee") or hedge_knight_fee_for(conn, pid, scid))
            cards.append({
                "id": f"knight_hedge:{scid}",
                "kind": "knight_hedge",
                "line": f"The Marshal brings word of {s_name}",
                "lede": f"{m_name} reports that {s_name}, {word_str}, is in the county and willing to enter your service.",
                "about": [scid],
                "proposer_cid": prop_cid,
                "raised_day": raised,
                "due_day": due,
                "cost": f"{fee}d hiring fee. Unanswered after three days, {s_subj} rides on.",
                "ref": {
                    "cid": scid,
                    "kind": "knight_hedge",
                    "proposer_cid": prop_cid,
                    "fort_id": open_sug.get("fort_id", ""),
                    "word": word_str,
                    "band_index": band_idx,
                    "fee": fee,
                },
                "extra_verbs": [
                    ("take_service", True, "", {"armed": True}),
                    ("send_off", True, "", {"armed": True}),
                ],
            })
        elif skind == "knight_post":
            duty = str(open_sug.get("duty") or "send_on_patrol")
            if duty == "assign_escort":
                line_s = f"The Marshal advises assigning {s_name} to guard a trade train"
                lede_s = f"A trade train wants a guard; {m_name} advises assigning {s_name} ({word_str}) to guard it."
                cost_s = "While guarding a trade train, the knight is away from the hall."
                verb_s = "assign_escort"
            else:
                duty = "send_on_patrol"
                line_s = f"The Marshal advises sending {s_name} on patrol"
                lede_s = f"The roads are troubled; {m_name} advises sending {s_name} ({word_str}) out on patrol."
                cost_s = f"While on patrol, {s_subj} is away from the hall."
                verb_s = "send_on_patrol"
            cards.append({
                "id": f"knight_post:{scid}:{duty}",
                "kind": "knight_post",
                "line": line_s,
                "lede": lede_s,
                "about": [scid],
                "proposer_cid": prop_cid,
                "raised_day": raised,
                "due_day": due,
                "cost": cost_s,
                "ref": {
                    "cid": scid,
                    "duty": duty,
                    "kind": "knight_post",
                    "proposer_cid": prop_cid,
                    "word": word_str,
                    "band_index": band_idx,
                },
                "extra_verbs": [
                    (verb_s, True, "", {"armed": True}),
                    ("let_it_go", True, "", {"armed": True}),
                ],
            })
        elif skind == "knight_retire":
            from db import knights as _kn_card
            wage_d = int(_kn_card.lance_wage(conn, scid))
            cards.append({
                "id": f"knight_retire:{scid}",
                "kind": "knight_retire",
                "line": f"The Marshal advises standing {s_name} down with honour",
                "lede": f"{m_name} counsels that {s_name} ({word_str}) has grown old in your service and should be stood down with honour.",
                "about": [scid],
                "proposer_cid": prop_cid,
                "raised_day": raised,
                "due_day": due,
                "cost": f"{wage_d}d for {s_poss} month's pay on standing down.",
                "ref": {
                    "cid": scid,
                    "kind": "knight_retire",
                    "proposer_cid": prop_cid,
                    "word": word_str,
                    "band_index": band_idx,
                    "cost_d": wage_d,
                },
                "extra_verbs": [
                    ("retire_honourably", True, "", {"armed": True}),
                    ("let_it_go", True, "", {"armed": True}),
                ],
            })

    return cards


knight_matters = matter_cards


def act_matter(conn, pid, m, verb, args, today):
    """Execute a knights docket/talk verb: `dub`, `reschedule`, `let_it_go`,
    `take_service`, `send_off`, `grant`, `refuse`, `send_on_patrol`,
    `assign_escort`, `retire_honourably`."""
    if not isinstance(m, dict):
        return {"ok": False, "reason": "No such matter.", "lines": []}
    args = dict(args or {})
    ref = dict(m.get("ref") or {})
    mkind = str(m.get("kind") or ref.get("kind") or "")
    mid = str(m.get("id") or "")
    cid = str(ref.get("cid") or (m.get("about") or [""])[0] or "")
    today = int(today if today is not None else _today_ord(conn))
    subj_p, obj_p, poss_p, _refl_p = _pronouns(conn, cid)
    Subj_p = subj_p.capitalize()

    if mkind == "knight_guest_right" and verb in ("grant", "refuse"):
        from db import seekers
        r = seekers.answer_guest_right(conn, pid, cid, grant=(verb == "grant"), day=today)
        if not r.get("ok"):
            return {
                "ok": False,
                "reason": r.get("reason") or "That seeker has already moved on.",
                "lines": [],
            }
        return {"ok": True, "reason": "", "lines": [r["narration"]]}

    if verb == "dub":
        how = "field" if ref.get("kind") == "worthy" or args.get("how") == "field" else "ceremony"
        r = dub(conn, pid, cid, today, how=how)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or f"{Subj_p} cannot be dubbed now.", "lines": []}
        return {"ok": True, "reason": "", "lines": [f"You dub {r['name']} a knight of your household."],
                **({"kneel": r["kneel"]} if r.get("kneel") else {})}

    if verb == "reschedule":
        hour = int(args.get("hour") or 11)
        guest_ids = args.get("guest_ids")
        if guest_ids is None:
            ev_id = str(ref.get("event_id") or "")
            if ev_id:
                erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
                try:
                    edet = json.loads(erow[0] or "{}") if erow and erow[0] else {}
                except Exception:
                    edet = {}
                if isinstance(edet, dict) and edet.get("guest_ids"):
                    guest_ids = list(edet.get("guest_ids") or ())
                else:
                    _d, make_st = _load_make_state(conn)
                    lrec = (make_st.get("lapsed_ceremonies") or {}).get(ev_id) or {}
                    guest_ids = list(lrec.get("guest_ids") or ())
            else:
                guest_ids = ()
        else:
            guest_ids = list(guest_ids or ())

        if args.get("day_ord"):
            day_ord = int(args.get("day_ord"))
        else:
            min_lead = 1
            if guest_ids:
                try:
                    from db import guests
                    seat_fort = _lord_seat_fort(conn, pid)
                    if seat_fort:
                        min_lead = max(1, int(guests.min_lead_days(conn, seat_fort, guest_ids) or 1))
                except Exception:
                    min_lead = 1
            day_ord = today + min_lead

        if mkind == "knight_commend":
            from db import knights
            if knights.paymaster_refuses(conn, pid, cid):
                cand_name = _name_of(conn, cid) or "The candidate"
                return {
                    "ok": False,
                    "reason": f"{cand_name} declines your offer of spurs while word of unpaid wages follows your hall.",
                    "lines": [],
                }
            was_commended = cid in _commended_cids(conn)
            _add_commended_cid(conn, cid)
            r = schedule_ceremony(conn, pid, cid, day_ord, hour, guest_ids)
            if not r.get("ok"):
                if not was_commended:
                    _remove_commended_cid(conn, cid)
                return {"ok": False, "reason": r.get("reason") or "Could not set the dubbing day.", "lines": []}
            _close_marshal_suggestion(conn, pid, mid or f"knight_commend:{cid}", "accepted", today)
            cand_name = _name_of(conn, cid) or obj_p
            return {
                "ok": True,
                "reason": "",
                "lines": [f"You accept the Marshal's word and appoint the dubbing of {cand_name}."],
                "event_id": r["event_id"],
            }

        r = schedule_ceremony(conn, pid, cid, day_ord, hour, guest_ids)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or "Could not set the dubbing day.", "lines": []}
        cand_name = _name_of(conn, cid) or obj_p
        return {"ok": True, "reason": "", "lines": [f"The dubbing of {cand_name} is appointed."], "event_id": r["event_id"]}

    if verb == "let_it_go":
        if mkind in ("knight_commend", "knight_post", "knight_retire"):
            if mkind == "knight_commend":
                _remove_commended_cid(conn, cid)
            _close_marshal_suggestion(conn, pid, mid, "declined", today)
            cand_name = _name_of(conn, cid) or obj_p
            return {"ok": True, "reason": "", "lines": [f"You set aside the Marshal's counsel regarding {cand_name}."]}
        r = let_go(conn, pid, cid, today)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or "Could not let the matter go.", "lines": []}
        cand_name = _name_of(conn, cid) or obj_p
        return {"ok": True, "reason": "", "lines": [f"You let the matter of {cand_name}'s spurs go."]}

    if verb == "take_service":
        r = take_hedge_knight(conn, pid, cid, today)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or f"{Subj_p} is no longer at your gate.", "lines": []}
        return {"ok": True, "reason": "", "lines": [f"{r['name']} swears {poss_p} sword to your household."]}

    if verb == "send_off":
        r = send_off_hedge_knight(conn, pid, cid, today)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or f"{Subj_p} has already ridden on.", "lines": []}
        if r.get("asking_guest_right"):
            return {"ok": True, "reason": "", "lines": [r.get("plea") or r.get("narration") or ""]}
        if r.get("under_guest_right"):
            return {
                "ok": True,
                "reason": "",
                "lines": [
                    f"You set aside {r['name']}'s offer of service; {subj_p} keeps {poss_p} guest-right until departure."
                ],
            }
        return {"ok": True, "reason": "", "lines": [f"You send {r['name']} on {poss_p} way."]}

    if verb in ("send_on_patrol", "assign_escort"):
        from db import finance_engine as fe
        from db import finance_military as fmil
        from db import knights

        top_tid = _lord_top_title(conn, pid)
        if not top_tid:
            return {"ok": False, "reason": "You hold no seal to post knights.", "lines": []}
        st = fe._load_state(conn)
        knights.migrate_player(conn, st, top_tid)
        knights.sync(conn, st, top_tid)
        ros = knights.roster(conn, top_tid, state=st)
        k_ent = next((k for k in ros if k.get("cid") == cid), None)
        if not k_ent or k_ent.get("duty") != "hall":
            return {"ok": False, "reason": f"{Subj_p} is no longer free in the hall to send.", "lines": []}
        m_book = (st.get("military") or {}).get(top_tid) or {}
        cur_p = [c for c in (m_book.get("patrol_cids") or []) if c]
        cur_e = [c for c in (m_book.get("escort_cids") or []) if c]
        if verb == "send_on_patrol":
            new_p = cur_p + ([cid] if cid not in cur_p else [])
            new_e = [c for c in cur_e if c != cid]
        else:
            new_p = [c for c in cur_p if c != cid]
            new_e = cur_e + ([cid] if cid not in cur_e else [])
        r = fmil.assign(
            conn,
            pid,
            top_tid,
            len(new_p),
            len(new_e),
            patrol_cids=new_p,
            escort_cids=new_e,
        )
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("error") or f"Could not assign {obj_p} to that duty.", "lines": []}
        _close_marshal_suggestion(conn, pid, mid or f"knight_post:{cid}:{verb}", "accepted", today)
        k_name = _name_of(conn, cid) or "the knight"
        line = (
            f"You send {k_name} out to patrol the roads."
            if verb == "send_on_patrol"
            else f"You assign {k_name} to guard the trade train."
        )
        return {"ok": True, "reason": "", "lines": [line]}

    if verb == "retire_honourably":
        r = retire_honourably(conn, pid, cid, today)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or f"{Subj_p} cannot be stood down now.", "lines": []}
        _close_marshal_suggestion(conn, pid, mid or f"knight_retire:{cid}", "accepted", today)
        return {"ok": True, "reason": "", "lines": [f"You stand {r['name']} down from service with honour."]}

    return {"ok": False, "reason": "That cannot be done with this matter.", "lines": []}
