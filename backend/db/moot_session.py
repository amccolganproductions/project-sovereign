"""
moot_session.py — the lord's weekly moot sits (Crimes & Punishment C5a).

WHAT THIS IS
------------
`justice_engine` holds the law (court_for, the docket, the one judging die);
this module is the INSTITUTION, built from the council's blocks the way
`council_session` is: a calendar slot, a deterministic EventNode, a cast, a
summons that makes them WALK, a hall that is turned out for the sitting, a
rise that releases it again. It imports the council's helpers rather than
copying them (summon, clear_the_hall, release_the_hall, chair_of, attendees).

THE SHAPE
---------
  * It sits ONCE a week (council_session.MOOT_DAYS), at nine, in the GREAT
    HALL of the county seat, for two hours. The council sits on other days,
    so the formal register (parley_session's singleton) never has two users.
  * The CHANCELLOR chairs (council_session.CHAIR_ORDER). The RULER judges -
    or the JUSTICE he appoints (Character.justice_of).
  * The docket is justice_engine.moot_docket: the 2-3 most severe cases are
    HEARD before the judge; the Chancellor dooms the rest at the same sitting
    ("read out"). Hall cases are doomed ONLY here - never between sittings.
  * THE PLAYER IS NEVER CAST (the law religion_ceremonies and the council
    keep): he is DETECTED. If he is the judge and does not come within half
    an hour, the moot sits without him (sit_without_judge); if a justice
    judges, it sits at the hour.
  * An NPC lord's moot is ARITHMETIC: the same keyed die, run from
    justice_engine's daily pass on the moot day (npc_moots). N daily passes
    == one N-day jump, because the pass IS the day loop.

WHAT IT DOES NOT DO
-------------------
The hearing itself (the court parley: the case queue, the judge's chips, the
accused's replies) is parley machinery in main.py / parley_session /
parley_turn. This module hands that machinery the cast (cast_of), the call
(call_the_moot) and the two ends of a sitting (read_out at the convene, rise
at the close).

THE HALL-CLEARING HAZARD. clear_the_hall writes 'avoid' orders and summon
writes 'goto' orders that outlive the meeting unless release_the_hall runs.
EVERY way a moot ends calls it: sit_without_judge, rise, and the NPC pass
(which never calls the cast at all). The moot_probe asserts it.
"""
import datetime
import json
import zlib

from db import council_session as cs
from db import drama_engine as de
from db import justice_engine as je
from db import justice_model as jm

EVENT_TYPE = "moot_sitting"
MOOT_HOUR = jm.MOOT_HOUR
MOOT_DURATION_MIN = jm.MOOT_DURATION_MIN
# Summoned / turned out on the council's own clock (one calendar of manners).
CALL_LEAD_MIN = cs.CALL_LEAD_MIN
CLEAR_LEAD_MIN = cs.CLEAR_LEAD_MIN
# A moot whose judge never comes sits without him after this long (the
# council's cutoff: "cutoff after the hour").
ABSENT_CUTOFF_MIN = cs.ABSENT_CUTOFF_MIN
# An unattended moot is TOLD only while it is recent.
ABSENT_TELL_WINDOW_MIN = cs.ABSENT_TELL_WINDOW_MIN
# Most witnesses called to one case (the accuser is one of them).
WITNESS_CAP = 6
TRIAL_BY_COMBAT_DEMANDED = False  # session-level flag the player's chip can set


def demand_trial_by_combat(case_id="*", flag=True):
    """Set or clear the session-level trial-by-combat flag for `case_id`."""
    global TRIAL_BY_COMBAT_DEMANDED
    TRIAL_BY_COMBAT_DEMANDED = bool(flag)
    try:
        from db import fight_law
        fight_law.demand_trial_by_combat(case_id, bool(flag))
    except Exception:
        pass


def _player_trial_demanded(conn, case) -> bool:
    """True when the player is a party to `case` and demanded trial by combat."""
    if not isinstance(case, dict) or conn is None:
        return False
    accused = case.get("accused_id") or ""
    accuser = case.get("accuser_id") or case.get("victim_id") or ""
    if not (je._is_player_cid(conn, accused) or (accuser and je._is_player_cid(conn, accuser))):
        return False
    if TRIAL_BY_COMBAT_DEMANDED or bool((case.get("detail_obj") or {}).get("trial_by_combat_demanded")):
        return True
    try:
        from db import fight_law
        return bool(fight_law.is_trial_demanded(case.get("id") or ""))
    except Exception:
        return False


def trial_by_combat_for_case(conn, case, now_min, locations=None,
                             court_room=None):
    """When a knight/noble's case is heard in hall and the accuser is a living
    noble present, the accused may demand trial by combat (NPC by nature:
    Brave/Wrathful/Proud with martial >= accuser's; Player via session flag).
    Settles the case through the court's own verdict path (`acquitted` or
    `guilty`) and returns the verdict dict, or None."""
    global TRIAL_BY_COMBAT_DEMANDED
    try:
        from db import fight_law
    except Exception:
        return None
    if isinstance(case, str):
        case = je.case_of(conn, case)
    if not case:
        return None
    if TRIAL_BY_COMBAT_DEMANDED:
        fight_law.demand_trial_by_combat(case["id"], True)
        TRIAL_BY_COMBAT_DEMANDED = False
    if not fight_law.should_trial_by_combat(conn, case, locations=locations,
                                            court_room=court_room):
        return None
    return fight_law.trial_by_combat(conn, case["id"], int(now_min))


# ---------------------------------------------------------------------------
# small helpers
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


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id")
    return row[0] if row else None


def _names(conn, cids):
    cids = [c for c in dict.fromkeys(cids or []) if c]
    if not cids:
        return {}
    return {r[0]: r[1] or "" for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name",
        {"ids": cids})}


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) "
                     "RETURN coalesce(c.is_dead, false)", {"id": cid})
    return bool(row) and not bool(row[0])


def _locations():
    try:
        import tick_engine
        return tick_engine._get_locations() or {}
    except Exception:
        return {}


def event_id(fort_id, d_ord):
    return f"ev_moot_{fort_id}_{int(d_ord)}"


def ensure_schema(conn):
    """The justice_of column on a world that predates it (also declared in
    schema.POST_BIRTH_MIGRATIONS). DDL: never call it inside a transaction."""
    if conn.__dict__.get("_sov_ddl_moot_session"):
        return
    try:
        conn.execute("ALTER TABLE Character ADD justice_of STRING DEFAULT ''")
    except Exception:
        pass  # already there
    conn.__dict__["_sov_ddl_moot_session"] = True


# ---------------------------------------------------------------------------
# whose moot, and where
# ---------------------------------------------------------------------------

def seat_fort_of_county(conn, county_id):
    """The fort a county's moot sits in: the county's own fortification
    (the lowest id when there are several, deterministically), or None."""
    if not county_id:
        return None
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(f:LocationNode) WHERE f.type = 'Fortification' "
                     "RETURN f.id ORDER BY f.id LIMIT 1", {"c": county_id})
    if row:
        return row[0]
    row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                     "(:LocationNode)-[:CONTAINS]->(f:LocationNode) "
                     "WHERE f.type = 'Fortification' "
                     "RETURN f.id ORDER BY f.id LIMIT 1", {"c": county_id})
    return row[0] if row else None


def seat_of(conn, fort_id):
    """{county_id, ruler_id, title_id, is_player} when this fort is the seat
    of a county with a lord (the moot sits here), else None."""
    county = je.county_of(conn, fort_id)
    if not county or seat_fort_of_county(conn, county) != fort_id:
        return None
    lord, title, is_player, _liege = je._county_lord(conn, county)
    if not lord:
        return None
    return {"county_id": county, "ruler_id": lord, "title_id": title,
            "is_player": bool(is_player)}


def moot_room(conn, fort_id):
    """(room_id, name) of the fort's GREAT HALL, or the council room when it
    has none, or None. ORDER BY: a deep castle plan can hold more than one
    hall, and without it the sitting opened in whichever Kuzu inserted
    first, per world."""
    row = _one(conn,
               "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
               "(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
               "WHERE r.type = 'Room' AND r.name =~ '.*[Gg]reat [Hh]all.*' "
               "RETURN r.id, r.name ORDER BY r.id LIMIT 1", {"f": fort_id})
    if row:
        return row[0], row[1]
    return cs.council_room(conn, fort_id)


# ---------------------------------------------------------------------------
# the judge: the ruler, or the justice he appoints
# ---------------------------------------------------------------------------

def justice_of_ruler(conn, ruler_id):
    """The living justice a ruler has appointed, or None."""
    if not ruler_id:
        return None
    try:
        row = _one(conn,
                   "MATCH (c:Character) WHERE c.justice_of = $r "
                   "AND coalesce(c.is_dead, false) = false "
                   "RETURN c.id ORDER BY c.id LIMIT 1", {"r": ruler_id})
    except Exception:
        return None            # a world without the column: no justice
    return row[0] if row else None


def judge_of(conn, fort_id):
    """Who judges this fort's moot: the justice if one is appointed and
    alive, else the regent when under regency, else the ruler of the county.
    None when the fort is no seat."""
    seat = seat_of(conn, fort_id)
    if not seat:
        return None
    ruler = seat["ruler_id"]
    justice = justice_of_ruler(conn, ruler)
    if justice:
        return justice
    try:
        from db import regency
        reg = regency.regent_of(conn, ruler)
        if reg and reg.get("regent_cid"):
            return reg["regent_cid"]
        regency.end_if_over(conn, ruler)
    except Exception:
        pass
    # The lord is away from his seat (visits D2/R5): his stand-in sits his moot at HOME. Only
    # the routine cases (sit_without_judge defers the big ones to him - regency.big_case).
    if seat.get("is_player"):
        try:
            from db import regency, word
            if word.seat_of(conn, ruler) == fort_id:
                sub = regency.away_stand_in(conn, ruler)
                if sub:
                    return sub["cid"]
        except Exception as exc:
            print(f"[moot] stand-in judge skipped: {exc}")
    return ruler


def appoint_justice(conn, ruler_id, cid):
    """Appoint `cid` the ruler's justice (one at a time - the last appointed
    replaces the old). NEVER council_engine._appoint_officer: that writes
    council_of, the council's seat, a different office."""
    ensure_schema(conn)
    if not cid or cid == ruler_id:
        return {"ok": False, "reason": "a ruler cannot be his own justice"}
    if not _alive(conn, cid):
        return {"ok": False, "reason": "no living soul by that name"}
    conn.execute("MATCH (c:Character) WHERE c.justice_of = $r "
                 "SET c.justice_of = ''", {"r": ruler_id})
    conn.execute("MATCH (c:Character {id: $id}) SET c.justice_of = $r",
                 {"id": cid, "r": ruler_id})
    return {"ok": True, "justice": cid}


def dismiss_justice(conn, ruler_id):
    """Take the justice's chair away; the ruler judges again."""
    had = justice_of_ruler(conn, ruler_id)
    try:
        conn.execute("MATCH (c:Character) WHERE c.justice_of = $r "
                     "SET c.justice_of = ''", {"r": ruler_id})
    except Exception:
        return {"ok": False, "reason": "no justice was ever appointed"}
    return {"ok": True, "dismissed": had}


def chair_of(conn, fort_id):
    """The Chancellor's chair (council_session.CHAIR_ORDER): builds the
    seated list the council would seat and takes council_session.chair_of
    of it. The judge never chairs his own court. Returns a roster member
    dict ({'cid','name',...}) or None."""
    seat = seat_of(conn, fort_id)
    if not seat:
        return None
    try:
        seated, _excused = cs.attendees(conn, fort_id, seat["ruler_id"])
    except Exception as exc:
        print(f"[moot] the table is unreadable: {exc}")
        return None
    judge = judge_of(conn, fort_id)
    seated = [m for m in seated if m.get("cid") != judge]
    return cs._order_chair_of(seated)


# ---------------------------------------------------------------------------
# the calendar: the sitting as an EventNode
# ---------------------------------------------------------------------------

def _as_sitting(conn, ev_id, row):
    eid, fort_id, abs_min, dur, rid, rname, state, detail = row
    try:
        det = json.loads(detail or "{}")
    except (TypeError, ValueError):
        det = {}
    if not isinstance(det, dict):
        det = {}
    if det.get("regent_stamp") and det.get("ruler_id"):
        try:
            from db import regency
            ruler_id = det["ruler_id"]
            reg = regency.regent_of(conn, ruler_id)
            if reg and reg.get("regent_cid"):
                if not justice_of_ruler(conn, ruler_id):
                    det["judge_id"] = reg["regent_cid"]
            else:
                regency.end_if_over(conn, ruler_id)
                det["judge_id"] = justice_of_ruler(conn, ruler_id) or ruler_id
                det.pop("regent_stamp", None)
                if state == "scheduled":
                    _save_detail(conn, eid, det)
        except Exception:
            pass
    return {"id": eid, "fort_id": fort_id, "abs_minute": int(abs_min),
            "duration": int(dur or 0),
            "ends_abs": int(abs_min) + int(dur or 0),
            "room_id": rid or "", "room_name": rname or "",
            "state": state, "detail": det}


_COLS = ("e.id, e.fort_id, e.abs_minute, e.duration_min, e.room_id, "
         "e.room_name, e.state, e.detail")


def sitting_of(conn, ev_id):
    """One sitting by its event id, or None."""
    row = _one(conn, f"MATCH (e:EventNode {{id: $id}}) "
                     f"WHERE e.type = '{EVENT_TYPE}' RETURN {_COLS}",
               {"id": ev_id})
    return _as_sitting(conn, ev_id, row) if row else None


def sittings(conn, fort_id=None, state="scheduled"):
    """The moot sittings in a state (default: scheduled), oldest first."""
    where = f"e.type = '{EVENT_TYPE}' AND e.state = $s"
    params = {"s": state}
    if fort_id:
        where += " AND e.fort_id = $f"
        params["f"] = fort_id
    return [_as_sitting(conn, r[0], r) for r in _rows(
        conn, f"MATCH (e:EventNode) WHERE {where} RETURN {_COLS} "
              f"ORDER BY e.abs_minute, e.id", params)]


def gathering(conn, fort_id, now_min):
    """The sitting the world is walking towards, or None - true from the
    summons (CALL_LEAD_MIN before the hour) to the end of the window."""
    for s in sittings(conn, fort_id):
        if s["abs_minute"] - CALL_LEAD_MIN <= now_min < s["ends_abs"]:
            return dict(s, open=now_min >= s["abs_minute"])
    return None


def live_sitting(conn, fort_id, now_min):
    """The sitting whose window contains `now_min`, or None."""
    for s in sittings(conn, fort_id):
        if s["abs_minute"] <= now_min < s["ends_abs"]:
            return s
    return None


def upcoming(conn, fort_id, now_min, within_min=cs.UPCOMING_TELL_MIN):
    """The next sitting worth telling the lord of: already gathering, or one
    opening within `within_min`."""
    g = gathering(conn, fort_id, now_min)
    if g:
        return dict(g, gathering=True,
                    minutes_away=max(0, g["abs_minute"] - now_min))
    best = None
    for s in sittings(conn, fort_id):
        away = s["abs_minute"] - now_min
        if 0 < away <= within_min and (best is None
                                       or away < best["minutes_away"]):
            best = dict(s, open=False, gathering=False, minutes_away=away)
    return best


def _save_detail(conn, ev_id, det):
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                 {"id": ev_id, "d": json.dumps(det)})


def lord_judges(conn, fort_id):
    """Does the RULER himself judge this fort's moot (no Justice, no regent, no stand-in)?"""
    seat = seat_of(conn, fort_id)
    if not seat:
        return False
    try:
        from db import regency
        if regency.under_regency(conn, seat["ruler_id"]):
            return False
    except Exception:
        pass
    return judge_of(conn, fort_id) == seat["ruler_id"]


def sitting_justice(conn, fort_id):
    """CASES C5i: the lord's appointed JUSTICE (living, free - not gaoled) when HE presides this fort's
    moot (the lord not under regency), else None. The only judge whose moot the lord may attend as an
    onlooker (a regent's or a stand-in's he may not)."""
    seat = seat_of(conn, fort_id)
    if not seat or lord_judges(conn, fort_id):
        return None
    try:
        from db import regency
        if regency.under_regency(conn, seat["ruler_id"]):
            return None
    except Exception:
        pass
    j = justice_of_ruler(conn, seat["ruler_id"])
    if not j or judge_of(conn, fort_id) != j:
        return None
    try:
        from db import dungeon
        if dungeon.held(conn, j):
            return None
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": j})
        if row and int(row[0] or 0) > int(de.now_abs(conn)) // 1440:
            return None
    except Exception as exc:
        print(f"[moot] the Justice's freedom unread: {exc}")
    return j


def split_docket(conn, county_id, before_minute=None, lord_view=True):
    """(heard_ids, read_ids) from the county's docket right now. In the
    player's county only the cases he has been told of (2026-10-19): the
    rest wait for word to reach him (je.moot_docket lord_view). `lord_view`
    False (CASES C5i): a JUSTICE's moot hears its whole caseload, as
    sit_without_judge does."""
    heard, read = je.moot_split(je.moot_docket(conn, county_id,
                                               before_minute=before_minute,
                                               lord_view=lord_view))
    return [c["id"] for c in heard], [c["id"] for c in read]


def seed_day(conn, fort_id, day, ruler_cid=None):
    """The hook drama_engine.ensure_seeded calls beside the council's: on a
    MOOT_DAYS date, at a fort that is a lord's county seat, mint the sitting.
    `day` is a datetime.date or an ordinal. Idempotent by event id.

    An NPC lord's sitting is minted too (a visitor may find the moot
    gathering) but it is RESOLVED by the daily pass (npc_moots); one for a
    day the pass has already run is not minted at all. A sitting is minted
    even when the fort has no hall to sit in (room ''): the player's moot
    must still sit - arithmetically - or the docket would never clear."""
    d_ord = day.toordinal() if hasattr(day, "toordinal") else int(day)
    if not jm.is_moot_day(d_ord):
        return None
    seat = seat_of(conn, fort_id)
    if not seat:
        return None
    ev_id = event_id(fort_id, d_ord)
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    if not seat["is_player"]:
        cursor = int(je._load_state(conn).get("day") or 0)
        if cursor >= d_ord:
            return None        # the daily pass has already held that moot
    at_abs = d_ord * 1440 + MOOT_HOUR * 60
    room = moot_room(conn, fort_id)
    rid, rname = room if room else ("", "")
    heard, read = split_docket(conn, seat["county_id"],
                               before_minute=at_abs + MOOT_DURATION_MIN,
                               lord_view=lord_judges(conn, fort_id))
    judge = judge_of(conn, fort_id) or seat["ruler_id"]
    try:
        chair = chair_of(conn, fort_id) or {}
    except Exception:
        chair = {}
    detail = {
        "county_id": seat["county_id"], "ruler_id": seat["ruler_id"],
        "judge_id": judge, "chair_id": chair.get("cid") or "",
        "chair_name": chair.get("name") or "",
        "heard": heard, "read": read,
        "npc": not seat["is_player"],
        "flags": {"moot": True},
    }
    if judge != seat["ruler_id"] and not justice_of_ruler(conn, seat["ruler_id"]):
        detail["regent_stamp"] = True
    if seat["is_player"] and lord_judges(conn, fort_id):
        lord_hears_own_cause(conn, fort_id, detail)     # WP-JUSTICE: he hears his own-cause read cases
        heard, read = detail["heard"], detail["read"]
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: $type, "
        "fort_id: $f, room_id: $r, room_name: $rn, subject_id: $subj, "
        "target_id: '', thread_id: '', template_key: 'moot_sitting', "
        "state: 'scheduled', juiciness: 4, is_public: true, abs_minute: $abs, "
        "duration_min: $dur, created_date: $day, rumor_t0: 0, "
        "detail: $detail})",
        {"id": ev_id, "type": EVENT_TYPE,
         "d": f"The lord's moot sits in the {cs.the(rname) or 'hall'}.",
         "f": fort_id, "r": rid, "rn": rname,
         "subj": chair.get("cid") or "", "abs": int(at_abs),
         "dur": MOOT_DURATION_MIN,
         "day": datetime.date.fromordinal(d_ord),
         "detail": json.dumps(detail)})
    print(f"[moot] {datetime.date.fromordinal(d_ord).isoformat()} "
          f"{MOOT_HOUR:02d}:00 - the moot of {seat['county_id']}: "
          f"{len(heard)} to be heard, {len(read)} to be read out"
          f"{'' if not detail['npc'] else ' (an NPC lord - arithmetic)'}")
    return ev_id


# ---------------------------------------------------------------------------
# the cast
# ---------------------------------------------------------------------------

def next_open_sitting_day(conn, fort_id, now_min):
    """The day of the next REGULAR sitting of this fort's moot a case pressed
    now can still be heard at (bug inbox 10-30: the council's carried motion
    names it). Today only when it is a moot day, its window has not closed,
    and its sitting has neither sat nor been called (the docket is read at the
    call - a case pressed after it waits a week); else the next moot day. No
    extraordinary sittings: the council's days and the formal register's one
    user forbid them (module docstring)."""
    now = int(now_min)
    today = now // 1440
    if jm.is_moot_day(today):
        ends = today * 1440 + MOOT_HOUR * 60 + MOOT_DURATION_MIN
        s = sitting_of(conn, event_id(fort_id, today)) if fort_id else None
        if now < ends and (s is None or (s["state"] == "scheduled"
                                         and not s["detail"].get("called"))):
            return today
    return jm.next_moot_day(today + 1)


def _case_witnesses(case):
    """The witnesses the lord's press laid on the case (detail['witnesses'],
    closest to the deed first - matters.press_witnesses): their cids."""
    out = []
    for w in (case.get("detail_obj") or {}).get("witnesses") or []:
        cid = w.get("cid") if isinstance(w, dict) else w
        if cid and cid not in out:
            out.append(cid)
    return out


def _witnesses_of(conn, case, cap=None):
    """Up to `cap` (default WITNESS_CAP) souls the court calls on a case: the witnesses the
    press named (the word that reached the lord, closest to the deed first -
    bug inbox 10-30: a teller he heard it from is summoned too), then whoever
    SAW the deed (deeds.seen_by), de-duplicated, never the accuser (he stands
    as himself), the accused, the dead, or the player."""
    out = []
    pid = _player_id(conn)
    accused = case.get("accused_id")
    # FR11 N9: only witnesses ON THE CASE - never raw deeds.seen_by (an eyewitness the lord never
    # found would be summoned for a true deed and never for a tale, and would point past a wrong
    # suspect). The case's own findings name the witnesses its inquiry turned up.
    # FR13 N1: a witness finding is {k, c:[doer], r:witness} - the witness is `r` (reading `c`
    # summoned the true doer); only findings whose report REACHED the lord (matters._delivered_found),
    # an origin finding by its teller as matters.press_witnesses reads it.
    seen = []
    try:
        from db import matters as _mt
        for f in _mt._delivered_found(conn, pid, case):
            w = ((f.get("r") or "") if f.get("k") in ("witness", "witness_unknown")
                 else next(iter(f.get("c") or ()), ""))
            if w and w not in seen:
                seen.append(w)
    except Exception as exc:
        print(f"[moot] case findings for witnesses skipped: {exc}")
    cracked = set((case.get("detail_obj") or {}).get("cracked") or ())   # C5h: a broken witness is not called
    sworn = [s.get("cid") for s in (case.get("detail_obj") or {}).get("sworn") or ()
             if isinstance(s, dict)]        # cases C5g-2a: the lord's sworn witnesses stand first
    for cid in sworn + _case_witnesses(case) + seen + [case.get("accuser_id") or ""]:
        if (not cid or cid in out or cid == accused or cid == pid
                or cid == case.get("accuser_id") or cid in cracked):
            continue
        if _alive(conn, cid):
            out.append(cid)
        if len(out) >= (WITNESS_CAP if cap is None else cap):
            break
    return out


def case_cast(conn, case, cap=None):
    """{accuser, accused, witnesses[]} for one case (present-or-not: the
    caller decides who is in the hall). The accuser also stands as a
    witness only through his own role."""
    pid = _player_id(conn)
    acc = case.get("accuser_id") or ""
    return {
        "accuser": acc if (acc and acc != pid and _alive(conn, acc)) else "",
        "accused": (case.get("accused_id") or ""
                    if _alive(conn, case.get("accused_id") or "") else ""),
        "witnesses": _witnesses_of(conn, case, cap),
    }


def cast_of(conn, sitting):
    """The souls the call summons: the chair, the judge (when he is not the
    player - the player is detected, never cast), and per HEARD case the
    accuser, the accused and up to six witnesses; de-duplicated, in order.
    A list of {'cid','name','role'} - role is the FIRST part the soul plays.
    Never includes the player."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return []
    det = sitting["detail"]
    pid = _player_id(conn)
    order = []                                   # [(cid, role)]
    accused_in = set()                           # the accused of ANY heard case (C6c review)

    def add(cid, role):
        if cid and cid != pid and all(cid != c for c, _r in order):
            order.append((cid, role))

    add(det.get("chair_id"), "chair")
    add(det.get("judge_id"), "judge")            # a justice sits in person;
                                                 # the player is never cast
    for case_id in det.get("heard") or []:
        case = je.case_of(conn, case_id)
        if not case or case["state"] not in je.DOCKET_STATES:
            continue
        cc = case_cast(conn, case)
        # WP-JUSTICE: the officer the lord gave this one case to is sent for, to judge it in the hall
        _sub = (case.get("detail_obj") or {}).get("judge_for_case") or ""
        add(_sub if _sub and stand_in_ok(conn, case, _sub) else "", "judge")
        add(cc["accuser"], "accuser")
        # The court cannot SUMMON a face: a case pressed by face alone calls
        # its accused to nothing - the witness must find him in the hall.
        # (once the witness has named him under the roof - face_identified -
        # he is summoned like any accused: summon_identified)
        fd = case.get("detail_obj") or {}
        if not fd.get("by_face") or fd.get("face_identified"):
            add(cc["accused"], "accused")
            if cc["accused"]:
                accused_in.add(cc["accused"])
        for w in cc["witnesses"]:
            add(w, "witness")
    # a soul listed first as witness / accuser in one case and accused in another IS accused
    # (bring_up_prisoners fetches an accused from the cells by his role)
    order = [(c, "accused" if c in accused_in and r in ("accuser", "witness") else r) for c, r in order]
    names = _names(conn, [c for c, _r in order])
    return [{"cid": c, "name": names.get(c, ""), "role": r}
            for c, r in order]


def gate_room(conn, hall_room_id):
    """(room_id, name): where outsiders are set down - the threshold of the
    hall's own building, else its entrance room."""
    if not hall_room_id:
        return None, ""
    gate = None
    try:
        from db import idle_engine as ie
        struct = ie._room_struct(conn, hall_room_id)
        if struct:
            gate = ie._nearest_threshold(conn, struct, hall_room_id)
    except Exception as exc:
        print(f"[moot] no threshold for {hall_room_id}: {exc}")
    if not gate:
        try:
            import move_engine
            struct = move_engine.structure_of(hall_room_id)
            if struct:
                gate = move_engine.entrance_room_of(struct)
        except Exception as exc:
            print(f"[moot] no entrance for {hall_room_id}: {exc}")
    if not gate:
        return None, ""
    row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name",
               {"r": gate})
    return gate, (row[0] if row else "") or ""


def place_outsiders(conn, fort_id, cast, hall_room_id, now_min,
                    locations=None):
    """Set down at the GATE every called soul who is not under this roof,
    so the summons has someone to walk. Returns {cid: the room they were in
    ('' if they stood on no map)} - the record the rise sends them home by.

    KEPT PLACEMENT. This is a placement, not a walk: a witness from the next
    village has no body in the keep's bubble to walk with, and a moot that
    waited for her to ride in would never sit. It is the one honest
    exception, as council 'council_late' is: it is RECORDED in the sitting's
    detail ('outsiders'), announced in the log, and UNDONE at the rise
    (send_home) - nobody is left standing at the gate for ever."""
    locations = _locations() if locations is None else locations
    gate, gate_name = gate_room(conn, hall_room_id)
    if not gate:
        return {}
    try:
        from db import idle_engine as ie
    except Exception as exc:
        print(f"[moot] outsiders cannot be placed: {exc}")
        return {}
    placed = {}
    for m in cast:
        cid = m["cid"]
        here = locations.get(cid)
        if here and ie.fort_of_room(conn, here) == fort_id:
            continue                              # already under this roof
        try:
            res = ie.send_to(conn, fort_id, cid, m.get("name") or "", gate,
                             gate_name, locations, now_min,
                             why="moot_summoned")
        except Exception as exc:
            print(f"[moot] {m.get('name') or cid} could not be set at the "
                  f"gate: {exc}")
            continue
        if res in ("placed", "already"):
            placed[cid] = here or ""
            print(f"[moot] {m.get('name') or cid} was PLACED at the gate - "
                  f"called from beyond the walls")
    return placed


def send_home(conn, fort_id, outsiders, now_min, locations=None):
    """Undo place_outsiders at the rise: each one goes back where they stood
    (their old room), or off the map when they stood on none."""
    locations = _locations() if locations is None else locations
    if not outsiders:
        return 0
    try:
        from db import idle_engine as ie
    except Exception:
        return 0
    names = _names(conn, list(outsiders))
    sent = 0
    for cid, home in outsiders.items():
        if cid not in locations:
            continue
        try:
            res = ie.send_to(conn, fort_id, cid, names.get(cid, ""),
                             home or None, "", locations, now_min,
                             why="moot_rose")
            if res in ("placed", "walk", "already"):
                sent += 1
        except Exception as exc:
            print(f"[moot] {names.get(cid) or cid} was not sent home: {exc}")
    return sent


def _warm_cast(conn, cids):
    """Write the thin souls of the cast on the ambient background slot, so
    they can speak when called. materialize_cast lives in main.py (the way
    enrichment_warm reaches it) and is a model job: never on the tick."""
    try:
        import mainref
        m = mainref.live_main()
        if m is None or not hasattr(m, "materialize_cast"):
            return False
        thin = [r[0] for r in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids "
                  "AND coalesce(c.is_placeholder, false) = true "
                  "RETURN c.id ORDER BY c.id", {"ids": list(cids)})]
        if not thin:
            return False
        import tick_engine
        return bool(tick_engine.queue_background(
            lambda _evs: m.materialize_cast(conn, thin, reason="the moot")))
    except Exception as exc:
        print(f"[moot] the cast was not warmed: {exc}")
        return False


# ---------------------------------------------------------------------------
# the call - the calendar's own summons
# ---------------------------------------------------------------------------

def _held_prisoner(conn, cid):
    """CASES C6c-1: a PRISONER_OF hold (the dungeon's), as distinct from a gaol term. Fail-soft False."""
    try:
        from db import dungeon
        return bool(dungeon.edge_of(conn, cid))
    except Exception:
        return False


def bring_up_prisoners(conn, fort_id, cast, now_min, locations):
    """THE GAOLER BRINGS THE ACCUSED UP. A commoner held in a castle cell
    (Character.gaoled_until_day > today, behind the cell's locked door) cannot
    answer the call on his own legs: the lock is turned on him, so the
    summons' walk never started and the court heard him "in absence" (live
    test 2026-10-11). Before the summons, door_locks.let_out - the gaoler's
    own escort, the same door the term-served release uses - takes him
    through the locked door into the room beyond; cs.summon then WALKS him to
    the hall like anyone else (walk-only law: nobody is placed here; a prisoner
    held in a gaol in ANOTHER structure is off this map, and place_outsiders
    sets him down at the threshold exactly as the escort to the cell does).

    Returns {cid: {'cell': the room he was held in, 'name': ...}} - the record
    return_prisoners undoes at the rise, only for those still held then."""
    out = {}
    if not locations or not cast:
        return out
    try:
        from db import door_locks
        from db import crime_actions as ca
        from db import idle_engine as ie
    except Exception as exc:
        print(f"[moot] prisoners cannot be brought up: {exc}")
        return out
    d_ord = int(now_min) // 1440
    for m in cast:
        cid = m["cid"]
        here = locations.get(cid)
        if not here:
            continue
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.gaoled_until_day, 0)", {"id": cid})
        # CASES C6c-1: a PRISONER_OF soul who is the ACCUSED of a heard case is brought up as well
        if not row or (int(row[0] or 0) <= d_ord and not (
                m.get("role") == "accused" and _held_prisoner(conn, cid))):
            continue
        fort = ie.fort_of_room(conn, here) or fort_id
        if here not in {r for r, _n in ca._cell_rooms(conn, fort)}:
            continue
        try:
            room = door_locks.let_out(conn, cid, now_min, locations,
                                      by="gaoler")
        except Exception as exc:
            print(f"[moot] {m.get('name') or cid} was not let out: {exc}")
            continue
        out[cid] = {"cell": here, "name": m.get("name") or "",
                    "let_out": room or ""}
        print(f"[moot] the gaoler brings {m.get('name') or cid} up from "
              f"the cells for the sitting")
    return out


def return_prisoners(conn, fort_id, prisoners, now_min, locations=None):
    """At the rise, take back to the cell each prisoner brought up who is
    STILL HELD (a gaol doom, or the matter left undoomed): apply_doom clears
    the hold for every other doom, and that soul stays free. Walk-only: the
    keeper's grant is written and the soul goes through send_to, exactly the
    escort to the cells. Returns the cids sent back."""
    sent = []
    if not prisoners:
        return sent
    locations = _locations() if locations is None else locations
    try:
        from db import door_locks
        from db import idle_engine as ie
        from db import order_engine as oe
        from db import crime_actions as ca
    except Exception as exc:
        print(f"[moot] prisoners cannot be taken back: {exc}")
        return sent
    d_ord = int(now_min) // 1440
    names = _names(conn, list(prisoners))
    for cid, rec in prisoners.items():
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.gaoled_until_day, 0), "
                         "coalesce(c.is_dead, false)", {"id": cid})
        if not row or (int(row[0] or 0) <= d_ord and not _held_prisoner(conn, cid)) \
                or row[1] or cid not in locations:
            continue
        cell = (rec or {}).get("cell")
        if not cell:
            continue
        name = names.get(cid, "") or (rec or {}).get("name") or ""
        try:
            # the cell and, for a cell of the cell block, the gaol passage
            # before it: two locked doors in from the guard room
            ca.grant_way_in(conn, cid, cell, now_min)
            fort = ie.fort_of_room(conn, cell) or fort_id or ""
            how = ie.send_to(conn, fort, cid, name, cell, "", locations,
                             now_min, why="escorted to the cells")
            if how in ("walk", "placed", "already"):
                oe.give_order(conn, cid, "goto", cell, "", ca.GAOL_HOLD_MIN,
                              now_min, by_cid=None, origin="gaoled")
                sent.append(cid)
        except Exception as exc:
            print(f"[moot] {name or cid} was not taken back to the cell: {exc}")
    return sent


def _lord_in_fort(conn, fort_id, locations=None):
    """Is the player under this fort's roof now? (CASES C5i; fail-soft False.)"""
    try:
        from db import idle_engine as ie
        locs = _locations() if locations is None else locations
        room = (locs or {}).get(_player_id(conn))
        return bool(room) and ie.fort_of_room(conn, room) == fort_id
    except Exception:
        return False


def call_the_moot(conn, fort_id, now_min, locations=None):
    """CALL_LEAD_MIN before the hour the moot's cast is sent for, so they
    WALK there (the clock only turns while the lord crosses his keep).

    Only a moot the PLAYER judges is called: with a justice in the chair it
    sits at the hour, unseen, and nobody is marched about for it. Once per
    sitting, flagged in its own detail so a replay does not re-call a court
    that already sat. The docket is refreshed at the call, so the cast is
    today's heard cases. Returns None or {'ev_id', 'room_id', ...summon}."""
    seat = seat_of(conn, fort_id)
    if not seat or not seat["is_player"]:
        return None
    for s in sittings(conn, fort_id):
        if not (s["abs_minute"] - CALL_LEAD_MIN <= now_min < s["ends_abs"]):
            continue
        det = s["detail"]
        if det.get("called"):
            return None
        try:
            from db import regency as _reg_cm
            _under_reg = _reg_cm.under_regency(conn, seat["ruler_id"])
        except Exception:
            _under_reg = False
        # CASES C5i: a JUSTICE's moot is summoned too when the lord is in the fort (he may walk in and
        # watch it); a regent's, or a Justice's with the lord away, sits unseen as before.
        _lord_judge = lord_judges(conn, fort_id) and not _under_reg
        if not _lord_judge and (_under_reg or sitting_justice(conn, fort_id) is None
                                or not _lord_in_fort(conn, fort_id, locations)):
            return None
        det["heard"], det["read"] = split_docket(
            conn, det.get("county_id") or seat["county_id"],
            before_minute=s["ends_abs"], lord_view=_lord_judge)
        if _lord_judge:     # WP-JUSTICE: his own-cause read cases are heard - their cast is sent for now
            lord_hears_own_cause(conn, fort_id, det)
        if not det["heard"] or not s["room_id"]:
            # nothing to hear, or nowhere to sit: no summons - the moot will
            # rise on its own at the cutoff, dooming what the docket holds.
            # NOT stamped called (2026-10-19): a case whose word reaches the
            # lord later this morning (db/daily_word.py) must still let the
            # next tick, or his own convene, call the court.
            _save_detail(conn, s["id"], det)
            return None
        det["called"] = int(now_min)
        try:
            # the court hears these - and reads the rest into the minutes: their
            # cards join the lord's docket (db/bearer.py)
            from db import bearer
            bearer.release_many(conn, [f"case:{cid}" for cid in
                                       list(det["heard"]) + list(det.get("read") or [])])
        except Exception as exc:
            print(f"[moot] delivery holds not released: {exc}")
        locations = _locations() if locations is None else locations
        try:
            det["chair_id"] = (chair_of(conn, fort_id) or {}).get("cid") \
                or det.get("chair_id") or ""
        except Exception:
            pass
        # CASES C5i: the Justice is SEATED, as the chair is: the call sends for him with the rest
        det["judge_id"] = judge_of(conn, fort_id) or det.get("judge_id") or ""
        s["detail"] = det
        cast = cast_of(conn, s)
        det["prisoners"] = bring_up_prisoners(conn, fort_id, cast, now_min,
                                              locations)
        det["outsiders"] = place_outsiders(conn, fort_id, cast,
                                           s["room_id"], now_min, locations)
        out = cs.summon(conn, fort_id, cast, s["room_id"], s["room_name"],
                        now_min, locations=locations,
                        minutes=max(cs.MIN_SUMMON_MIN,
                                    s["ends_abs"] - int(now_min)))
        if out.get("deferred"):
            names = {m["cid"]: m.get("name") or "" for m in cast}
            det["deferred"] = [{"cid": c, "name": names.get(c, "")}
                               for c in out["deferred"]]
        det["cast"] = [m["cid"] for m in cast]
        _save_detail(conn, s["id"], det)
        _warm_cast(conn, det["cast"])
        print(f"[moot] the court is called: {len(det['heard'])} to be "
              f"heard, {len(det['read'])} to be read out, {len(cast)} sent for")
        return dict(out, ev_id=s["id"], room_id=s["room_id"],
                    room_name=s["room_name"], opens_abs=s["abs_minute"])
    return None


def summon_identified(conn, ev_id, cid, now_min, locations=None):
    """A by-face doer the witness has named under the roof is SENT FOR like
    any accused: filed in the sitting's cast (so keep_the_hall_clear does not
    turn him out) and walked to the hall by the ordinary summons (walk-only:
    never placed here). The hearing then waits for him as for any accused
    still walking. Returns cs.summon's result, or None when there is no
    sitting to file him in."""
    # THE LORD'S TOWN COURT (db/town_court.py) is a sitting of its own type, with a blank fort
    # (the town has no castle roof): its by-face doer is filed and sent for the same way.
    from db import town_court as _tc
    town = bool(ev_id) and _tc.is_town_ev(ev_id)
    s = (_tc.sitting_of(conn, ev_id) if town else sitting_of(conn, ev_id)) if ev_id else None
    if not s or not cid:
        return None
    det = s["detail"]
    cast = [c for c in (det.get("cast") or []) if c]
    if cid not in cast:
        cast.append(cid)
        det["cast"] = cast
        (_tc._save_detail if town else _save_detail)(conn, s["id"], det)
    if not s["room_id"]:
        return None
    locations = _locations() if locations is None else locations
    names = _names(conn, [cid])
    out = cs.summon(conn, "" if town else s["fort_id"], [{"cid": cid,
                                           "name": names.get(cid, "")}],
                    s["room_id"], s["room_name"], now_min,
                    locations=locations,
                    minutes=max(cs.MIN_SUMMON_MIN,
                                s["ends_abs"] - int(now_min)),
                    respect_parley=False)
    if town and cid in (out.get("stuck") or []):
        # The council's legs walk Room to Room inside one building and never
        # cross a town street: a townsman outside the Hall is 'stuck'. Send him
        # the town's way (on foot where the lord can see, else placed).
        try:
            from db import idle_engine as _ie_t
            _ie_t.send_to(conn, (s.get("detail") or {}).get("settlement_id")
                          or s["fort_id"], cid, names.get(cid, ""),
                          s["room_id"], s["room_name"], locations,
                          int(now_min), why="town_court_summon")
        except Exception as exc:
            print(f"[moot] the town court's by-face summons failed: {exc}")
    return out


def settle_deferred(conn, fort_id, now_min, locations=None):
    """Send off the cast whose summons waited on the lord's talk, the moment
    the talk lets them go (the council's settle_deferred, for the moot)."""
    sent = []
    for s in sittings(conn, fort_id):
        det = s["detail"]
        filed = det.get("deferred") or []
        if not filed or now_min >= s["ends_abs"]:
            continue
        go, keep = [], []
        for rec in filed:
            (keep if cs.in_the_lords_talk((rec or {}).get("cid"))
             else go).append(rec)
        if go:
            out = cs.summon(conn, fort_id, go, s["room_id"], s["room_name"],
                            now_min,
                            minutes=max(cs.MIN_SUMMON_MIN,
                                        s["ends_abs"] - now_min),
                            locations=locations)
            sent.extend(out.get("called") or [])
            sent.extend(out.get("already") or [])
        if keep != filed:
            if keep:
                det["deferred"] = keep
            else:
                det.pop("deferred", None)
            _save_detail(conn, s["id"], det)
    return sent


def keep_the_hall_clear(conn, fort_id, now_min, locations=None):
    """Turn the hall out CLEAR_LEAD_MIN before the hour for a called moot
    that has not yet been convened (once the lord convenes, the council's
    keep_the_hall_clear holds the door off the formal register)."""
    try:
        import parley_session
        if parley_session.formal_live():
            return None
    except Exception:
        pass
    for s in sittings(conn, fort_id):
        det = s["detail"]
        if (not det.get("called") or not s["room_id"]
                or not (s["abs_minute"] - CLEAR_LEAD_MIN <= now_min
                        < s["ends_abs"])):
            continue
        keep = {c for c in (det.get("cast") or []) if c}
        pid = _player_id(conn)
        if pid:
            keep.add(pid)
        span = s["ends_abs"] - int(now_min)
        return cs.clear_the_hall(conn, fort_id, s["room_id"], keep, now_min,
                                 locations=locations,
                                 minutes=span if span >= 1
                                 else MOOT_DURATION_MIN)
    return None


# ---------------------------------------------------------------------------
# closing a sitting
# ---------------------------------------------------------------------------

def close(conn, ev_id, outcome=None, now_min=None, close_register=False):
    """End a sitting: state 'resolved', the resolution and the minute it
    rose in its detail. `close_register` also drops parley_session's formal
    register (a hearing ending); an arithmetic sitting never touches it."""
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
               {"id": ev_id})
    try:
        det = json.loads((row or ["{}"])[0] or "{}")
    except (TypeError, ValueError):
        det = {}
    if outcome:
        det["resolution"] = outcome
    if now_min is not None:
        det["closed_abs"] = int(now_min)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'resolved', "
                 "e.detail = $d", {"id": ev_id, "d": json.dumps(det)})
    if close_register:
        try:
            import parley_session
            parley_session.set_formal(False)
        except Exception:
            pass
    return det


_DOOM_PHRASE = {
    "acquitted": "cleared of it",
    "acquitted_by_oath": "sworn clear",
    "ordeal_clean": "cleared by the iron",
    "guilty": "bot to the wronged and a wite to the lord",
    "guilty_wergild": "the blood-price to the kin",
    "bot": "bot to the wronged",
    "wite": "a wite to the lord",
    "gaol": "the cells",
    "wergild": "the blood-price to the kin",
    "bind_over": "bound over to the shire",
    "executed": "the rope",
    "condemned": "the cells, held for the rope",
    "outlawed": "the wolf's head",
    "pardon": "pardoned before the hall",
    "pardoned": "pardoned before the hall",
    "penance": "penance",
    "public_penance": "public penance",
    "excommunicated": "excommunication",
    "no_fault": "closed, no fault found",
    # C9, punishments that mark
    "stocks": "a day in the stocks",
    "flog": "the lash",
    "brand": "the brand",
    "banish": "banishment from the county",
    "moot": "set aside, the accused being beyond the doom of men",
}


_DOOM_PHRASE_ALTS = {
    "acquitted": ("cleared of it", "held blameless", "set free of the charge"),
    "acquitted_by_oath": ("sworn clear", "cleared upon oath", "oath-sworn blameless"),
    "guilty": ("bot to the wronged and a wite to the lord",
               "amends to the wronged and a fine to the hall",
               "bot and wite adjudged"),
    "bot": ("bot to the wronged", "amends paid to the wronged", "recompense to the wronged"),
    "wite": ("a wite to the lord", "a fine to the lord's chest", "wite adjudged to the hall"),
    "gaol": ("the cells", "kept in the cells", "bound to the gaol"),
    "bind_over": ("bound over to the shire", "remitted to the shire court", "held over for the shire"),
    "stocks": ("a day in the stocks", "set in the stocks on the green", "the stocks for the day"),
    "flog": ("the lash", "scourged at the post", "the whip upon the green"),
    "no_fault": ("closed, no fault found", "dismissed, no wrong shown", "set aside for want of fault"),
}
_MOOT_HELD_TMPLS = (
    "The moot sat without the lord and has risen; {count} {was_were} doomed in his absence: {said}.",
    "The hall moot closed its sitting in the lord's absence, passing doom on {count}: {said}.",
    "Without the lord present, the moot heard its docket and settled {count}: {said}.",
)
_READ_OUT_TMPLS = (
    "{chair} reads the lesser matters from the roll: {dooms}.",
    "{chair} calls out the minor dooms before the bar: {dooms}.",
    "From the docket roll, {chair} pronounces the lesser dooms: {dooms}.",
)


def doom_phrase(doom, key=None):
    """The doom, said plainly - for the read-out narration and the word to
    the lord (fixed narration; no one speaks it). Deterministic keyed variants
    when `key` is supplied; canonical phrase when `key` is None."""
    kind = (doom or {}).get("kind") or ""
    alts = _DOOM_PHRASE_ALTS.get(kind) if key else None
    if alts:
        text = alts[(zlib.crc32(f"doom|{kind}|{key}".encode("utf-8")) & 0xFFFFFFFF) % len(alts)]
    else:
        text = _DOOM_PHRASE.get(kind, "the matter settled")
    if kind in ("guilty", "guilty_wergild") and int((doom or {}).get("days") or 0):
        text += ", and the cells besides"
    return text


def format_read_out(chair_name, dooms_text, key=""):
    """Deterministic keyed framing for a moot read-out line (pure narration, never LLM prompt)."""
    chair = chair_name or "The chancellor"
    idx = (zlib.crc32(f"read_out|{key}".encode("utf-8")) & 0xFFFFFFFF) % len(_READ_OUT_TMPLS)
    return _READ_OUT_TMPLS[idx].format(chair=chair, dooms=dooms_text)


def _acting_judge(conn, fort_id, det):
    """Who the keyed die reads the regard of when no judge speaks: a
    justice or regent, else the Chancellor in the chair, else the ruler."""
    det = det if isinstance(det, dict) else {}
    ruler = det.get("ruler_id") or ""
    if not ruler and fort_id:
        seat = seat_of(conn, fort_id)
        ruler = (seat or {}).get("ruler_id") or ""
    reg_cid = None
    if ruler:
        try:
            from db import regency
            reg = regency.regent_of(conn, ruler)
            if reg and reg.get("regent_cid"):
                reg_cid = reg["regent_cid"]
            else:
                regency.end_if_over(conn, ruler)
        except Exception:
            reg_cid = None
    det_judge = None if (not reg_cid and det.get("regent_stamp")) else det.get("judge_id")
    judge = judge_of(conn, fort_id) or det_judge or ""
    if judge and judge != ruler:
        return judge                       # the justice or regent dooms
    if reg_cid:
        return reg_cid
    return det.get("chair_id") or judge or ruler or None


def _own_cause(case, actor_cid):
    """True when `actor_cid` is non-empty and equals `case.get('accused_id')`."""
    return bool(actor_cid) and isinstance(case, dict) and actor_cid == case.get("accused_id")


def _hold_own_cause(conn, case, actor_cid):
    """NO MAN IS JUDGE IN HIS OWN CAUSE. True when `actor_cid` (the chancellor, justice or regent about
    to doom) is this case's accused: the case is then NOT doomed here. It is marked `hear_next` so it
    comes before the lord himself, and the first time that happens the lord is sent word that it waits
    on him (justice_engine.word_own_cause; once, kept on the case as `own_cause_told`). Never when the
    acting judge is the player: the lord may hear a case against himself as he always could."""
    pid = _player_id(conn)
    if not _own_cause(case, actor_cid) or actor_cid == pid:
        return False
    try:        # under a REGENCY the lord cannot sit (and cannot dismiss his regent): holding the case for
        # him would freeze it until his majority, so the rule stands down (Carbon, 11-26; OPEN_ITEMS)
        from db import regency
        if pid and regency.under_regency(conn, pid):
            return False
    except Exception as exc:
        print(f"[moot] regency test skipped: {exc}")
    cdet = dict(case.get("detail_obj") or {})
    first = not cdet.get("own_cause_told")
    if first or not cdet.get("hear_next"):
        cdet["hear_next"] = True
        cdet["own_cause_told"] = 1
        case["detail_obj"] = cdet
        je.save_case_detail(conn, case["id"], cdet)
        print(f"[moot] {case['id']}: the judge is the accused; held for the lord")
    if first:
        try:
            je.word_own_cause(conn, case, actor_cid)
        except Exception as exc:
            print(f"[moot] own-cause word skipped: {exc}")
    return True


def lord_hears_own_cause(conn, fort_id, det):
    """WP-JUSTICE: the LORD presides, so a READ case whose doomer (the chair, or the stand-in the lord
    gave it to) is its accused is not held over: it moves into this sitting's HEARD list, in `det`
    (the caller saves it). Run where the docket is split for a lord-judged sitting (seed_day,
    call_the_moot, the convene), so the 'nothing to hear' gate, cast_of, the summons and the hall's
    clearing all see it; read_out keeps the same move for a chair changed after the call.
    `hear_next` is left as it is: an adjourned one is held again at the rise. -> True when moved."""
    pid = _player_id(conn)
    judge = _acting_judge(conn, fort_id, det)
    heard = list(det.get("heard") or [])
    moved = set()
    for case_id in det.get("read") or []:
        case = je.case_of(conn, case_id)
        if not case or case["state"] not in je.DOCKET_STATES:
            continue
        _jc = judge_for_case(conn, case, judge)
        if _own_cause(case, _jc) and _jc != pid:
            moved.add(case_id)
            if case_id not in heard:
                heard.append(case_id)
    if not moved:
        return False
    det["heard"] = heard
    det["read"] = [c for c in det.get("read") or [] if c not in moved]
    print(f"[moot] {len(moved)} read case(s) whose doomer is the accused: the lord hears them")
    return True


# WP-JUSTICE (11-29): the lord may GIVE ONE CASE to another of his officers to judge in his stead
# (detail.judge_for_case), as a lord named another for a cause his justice could not hear - without
# dismissing that justice. The seats he may name, in the order offered:
STAND_IN_SEATS = ("chancellor", "marshal", "steward")


def stand_in_seats(conn, ruler):
    """[(cid, seat)]: the living holders of STAND_IN_SEATS on `ruler`'s council, then his justice."""
    from db import officer_missions as om
    out = []
    for seat in STAND_IN_SEATS:
        cid = om.seat_holder(conn, ruler, seat)
        if cid and all(cid != c for c, _s in out):
            out.append((cid, seat))
    jus = justice_of_ruler(conn, ruler)
    if jus and all(jus != c for c, _s in out):
        out.append((jus, "justice"))
    return out


def _party_ids(conn, case, ruler=None):
    """Everyone the case's deed names (deeds.cast_of: tale parties too), with its accused, accuser, victim.
    FIX-A / FR11 N15: of the deed, only the doers the lord's own holding shows (matters._shown_doers),
    never a hidden role - else the "Give this case to" list, by leaving a man out, names a hidden culprit or
    a hidden beneficiary the lord never knew of."""
    # FR13 N6: an unfaced by-face case's accused_id is the true actor - the player-facing list never reads it
    ids = {je.accused_shown(case)} | {case.get(k) or "" for k in ("accuser_id", "victim_id")}
    try:
        did = case.get("deed_id") or je._deed_id_of(conn, case)
        # FR11 N15: the deed's doers as the LORD's own holding shows them (matters._shown_doers),
        # never charge_names_doer (the accuser's via over the true cast): who is left off the
        # stand-in list must not name a hidden accomplice, nor tell a right charge from a wrong one
        ruler = ruler or _player_id(conn)
        if did and ruler:
            from db import matters as _mt
            ids |= set(_mt._shown_doers(conn, ruler, did))
    except Exception as exc:
        print(f"[moot] the deed's parties unread: {exc}")
    return {c for c in ids if c}


def stand_in_ok(conn, case, cid, ruler=None):
    """May `cid` judge this one case for the lord? A living officer of his (stand_in_seats) - never the
    lord himself, never the accused or any party to the deed - and never under a regency (there the
    own-cause rule stands down: _hold_own_cause). Read again at every sitting, so a stand-in who has
    died, been dismissed or become a party since is no longer one."""
    ruler = ruler or _player_id(conn)
    if not cid or not ruler or cid == ruler or not isinstance(case, dict):
        return False
    try:
        from db import regency
        if regency.under_regency(conn, ruler):
            return False
    except Exception:
        pass
    if cid not in {c for c, _s in stand_in_seats(conn, ruler)} or not _alive(conn, cid):
        return False
    return cid not in _party_ids(conn, case, ruler)


def judge_for_case(conn, case, default_judge):
    """WHO DOOMS THIS CASE: the lord's named stand-in (detail.judge_for_case) while he may still judge it
    (stand_in_ok), else `default_judge`. A stand-in no longer fit is CLEARED here (said in the log), so
    the case falls back to the sitting's judge and, if that judge is its accused, _hold_own_cause holds
    it for the lord again."""
    cdet = (case or {}).get("detail_obj") or {}
    sub = cdet.get("judge_for_case") or ""
    if not sub:
        return default_judge
    if stand_in_ok(conn, case, sub):
        return sub
    cdet = dict(cdet)
    cdet.pop("judge_for_case", None)
    case["detail_obj"] = cdet
    je.save_case_detail(conn, case["id"], cdet)
    print(f"[moot] {case['id']}: the stand-in {sub} may no longer judge it; cleared")
    return default_judge


def _doom_key_of(doom):
    """Canonical doom key from a doom_at_sitting / trial_by_combat result dict."""
    k = (doom or {}).get("kind") or ""
    if k == "guilty" and int((doom or {}).get("days") or 0) \
            and not ((doom or {}).get("bot_paid") or (doom or {}).get("wite_paid")):
        return "gaol"
    return k


def _witness_doom(conn, sitting, case, doom, actor_id, now_min, locations):
    """Record the sitting's `judgement` deed and teach the hall (deeds-book P7, WP-B)."""
    if not sitting or not case or not actor_id or not (doom or {}).get("kind"):
        return
    try:
        from db import town_court as tc
        locs = _locations() if locations is None else locations
        tc.witness_judgement(conn, sitting.get("id"), case, _doom_key_of(doom),
                             actor_id, int(now_min), locs, sitting.get("room_id") or "")
    except Exception as exc:
        print(f"[moot] judgement not witnessed ({case.get('id')}): {exc}")


def read_out(conn, sitting, d_ord, events=None, lord_presides=False):
    """The READ cases of a sitting, doomed by the Chancellor in one beat
    (the convene calls this once). Returns [{'case_id','crime','word',
    'accused_id','accused_name','kind','phrase'}] in docket order - the
    caller narrates it in ONE fixed line; nobody speaks.
    `lord_presides` (WP-JUSTICE): the lord sits himself, so a read case whose doomer is its accused is
    not held for a later sitting - it joins this sitting's HEARD cases and he hears it now."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return []
    det = sitting["detail"]
    judge = _acting_judge(conn, sitting["fort_id"], det)
    at_ro = de.now_abs(conn) or (int(d_ord) * 1440 + MOOT_HOUR * 60)
    pid = _player_id(conn)
    out = []
    for case_id in det.get("read") or []:
        case = je.case_of(conn, case_id)
        if not case or case["state"] not in je.DOCKET_STATES:
            continue
        _jc = judge_for_case(conn, case, judge)     # the lord's named stand-in for this one case
        if lord_presides and _own_cause(case, _jc) and _jc != pid:
            heard = det.setdefault("heard", [])
            if case_id not in heard:
                heard.append(case_id)
            cdet = dict(case.get("detail_obj") or {})
            if cdet.pop("hear_next", None) is not None:      # heard now; an adjourned one is held again at the rise
                je.save_case_detail(conn, case_id, cdet)
            print(f"[moot] {case_id}: its doomer is its accused; the lord hears it at this sitting")
            continue
        if _hold_own_cause(conn, case, _jc):
            continue
        doom = je.doom_at_sitting(conn, case, _jc, d_ord, events, "hall")
        if not doom.get("kind"):
            continue
        _witness_doom(conn, sitting, case, doom, _jc, at_ro, None)
        out.append({"case_id": case_id, "crime": case["crime"],
                    "word": jm.case_word(case["crime"]),
                    "accused_id": case["accused_id"],
                    "accused_name": _names(conn, [case["accused_id"]])
                    .get(case["accused_id"], ""),
                    "kind": doom["kind"], "phrase": doom_phrase(doom, key=case_id)})
    det["read_done"] = [o["case_id"] for o in out]
    if lord_presides:       # a read case moved to the heard is in one list only (the rise walks both)
        det["read"] = [c for c in det.get("read") or [] if c not in set(det.get("heard") or [])]
    _save_detail(conn, sitting["id"], det)
    return out


def _tell_moot_held(conn, fort_id, d_ord, doomed):
    """The steward's word of what the moot doomed in the lord's absence (the Moot Roll keeps the record;
    he comes to tell the lord what was done in his name). `doomed` = [{accused_id, crime, phrase}]."""
    try:
        from db import word as _word
        said = "; ".join(
            f"{_word.tok(d['accused_id']) if d['accused_id'] else 'one'}"
            f" - the {jm.case_word(d['crime'])}: {d['phrase']}"
            for d in doomed[:6])
        n = len(doomed)
        count = f"{n} matter" if n == 1 else f"{n} matters"
        was_were = "was" if n == 1 else "were"
        tmpl = _MOOT_HELD_TMPLS[(zlib.crc32(f"moot_held|{fort_id}|{d_ord}".encode("utf-8")) & 0xFFFFFFFF) % len(_MOOT_HELD_TMPLS)]
        je._home_word(
            conn, fort_id, d_ord,
            tmpl.format(count=count, was_were=was_were, said=said),
            [d["accused_id"] for d in doomed if d["accused_id"]],
            "moot_held", steward=True)
    except Exception as exc:
        print(f"[moot] the lord was not sent word: {exc}")


def sit_without_judge(conn, sitting, d_ord, now_min=None, events=None,
                      locations=None):
    """THE MOOT SITS WITHOUT ITS JUDGE: every case on the docket - heard AND
    read - is doomed by doom_at_sitting with the justice (or, failing one,
    the Chancellor) in the chair; the lord is told; the sitting is resolved
    and the hall released. Used at hour+ABSENT_CUTOFF_MIN when the lord who
    judges has not convened, or at the hour when a justice judges.

    Returns {'ev_id', 'doomed': [{case_id, kind, ...}], 'released': n}."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return {"ev_id": "", "doomed": [], "released": 0}
    det = sitting["detail"]
    fort_id = sitting["fort_id"]
    now_min = sitting["ends_abs"] if now_min is None else int(now_min)
    judge = _acting_judge(conn, fort_id, det)
    county = det.get("county_id") or ""
    # The lord who judges his own moot and did not come: his chancellor
    # dooms only what the lord has been told of, or what has waited past
    # UNTOLD_GRACE_MIN (2026-10-19) - never a fresh charge behind his back.
    # A justice who sits in his stead hears everything brought to the court.
    ruler_id = det.get("ruler_id") or ""
    try:
        from db import regency as _reg_swj
        _under_reg = bool(ruler_id and _reg_swj.under_regency(conn, ruler_id))
    except Exception:
        _under_reg = False
    own = (judge_of(conn, fort_id) == ruler_id) and not _under_reg
    docket = je.moot_docket(conn, county, before_minute=sitting["ends_abs"],
                            lord_view=own, grace_min=je.UNTOLD_GRACE_MIN,
                            now_min=now_min)
    # The lord's STAND-IN judges (he is away from his seat): routine cases only. A big case
    # (severe, or against a noble, his kin, a councillor or a prisoner) is neither doomed nor
    # dropped - it stays on the docket for him, whose prisoner's fate and death sentences these
    # are (visits D2/R5; same shape as the untold-case rule above).
    _stand_in = None
    if ruler_id and judge and judge != ruler_id:
        try:
            from db import regency as _reg_si
            _sub = _reg_si.away_stand_in(conn, ruler_id)
            if _sub and _sub["cid"] == judge:
                _stand_in = judge
        except Exception as exc:
            print(f"[moot] stand-in read skipped: {exc}")
    doomed = []
    for case in docket:
        if _player_trial_demanded(conn, case):
            continue
        if _stand_in and _reg_si.big_case(conn, case, ruler_id):
            print(f"[moot] {case['id']} is for the lord: the stand-in defers it")
            continue
        tbc = trial_by_combat_for_case(conn, case, now_min, locations=locations,
                                       court_room=sitting.get("room_id") or None)
        if tbc and tbc.get("trial_pending"):
            continue
        _jc = judge_for_case(conn, case, judge)     # the lord's named stand-in for this one case
        if tbc and tbc.get("ok"):
            doom = tbc.get("doom") or {}
        else:
            if _hold_own_cause(conn, case, _jc):
                continue
            doom = je.doom_at_sitting(conn, case, _jc, d_ord, events, "hall")
        if doom.get("kind"):
            _witness_doom(conn, sitting, case, doom, _jc, now_min, locations)
            doomed.append({"case_id": case["id"], "crime": case["crime"],
                           "accused_id": case["accused_id"],
                           "kind": doom["kind"],
                           "phrase": doom_phrase(doom, key=case["id"])})
            if _stand_in:
                _reg_si.record_decision(
                    conn, _stand_in,
                    f"the moot doomed {_names(conn, [case['accused_id']]).get(case['accused_id'], 'one')}"
                    f" for the {jm.case_word(case['crime'])}: {doom_phrase(doom)}")
    outcome = {"in_absentia": True, "doomed": doomed,
               "closed_abs": int(now_min),
               "account": (f"The moot sat without its judge and doomed "
                           f"{len(doomed)} matter(s)." if doomed
                           else "The moot sat; the docket was empty.")}
    close(conn, sitting["id"], outcome, now_min, close_register=False)
    released = cs.release_the_hall(conn, sitting["room_id"]) \
        if sitting["room_id"] else 0
    send_home(conn, fort_id, det.get("outsiders"), now_min, locations)
    return_prisoners(conn, fort_id, det.get("prisoners"), now_min, locations)
    # By the steward's own mouth (the word door): the Moot Roll keeps the
    # record; he comes to tell the lord what was done in his name - only
    # while it is recent news.
    if doomed and sitting["abs_minute"] + MOOT_DURATION_MIN \
            + ABSENT_TELL_WINDOW_MIN > int(now_min):
        _tell_moot_held(conn, fort_id, d_ord, doomed)
    print(f"[moot] {sitting['id']} sat without its judge: "
          f"{len(doomed)} doomed, {released} orders spent")
    return {"ev_id": sitting["id"], "doomed": doomed, "released": released}


def doom_one_case(conn, case, judge_id, now_min, events=None, locations=None, court_room=None, quiet=True):
    """THE ONE CASE of sit_without_judge's loop (CASES C5i: a Justice dooms a case the lord watches):
    the same trial-by-combat gates, then doom_at_sitting's one keyed die (proof, oaths, the judge's
    regard) - never new odds. -> the doom dict, or {} when the case is held back (a trial demanded or
    pending) or not before the court. A stand-in the lord named for this case dooms it (judge_for_case)."""
    judge_id = judge_for_case(conn, case, judge_id)
    if _hold_own_cause(conn, case, judge_id):
        # a Justice who is the accused does not doom it, even with the lord watching
        return {}
    if _player_trial_demanded(conn, case):
        return {}
    tbc = trial_by_combat_for_case(conn, case, now_min, locations=locations,
                                   court_room=court_room or None)
    if tbc and tbc.get("trial_pending"):
        return {}
    if tbc and tbc.get("ok"):
        return tbc.get("doom") or {}
    # `quiet`: the lord watched it done, so no steward's word of it follows
    return je.doom_at_sitting(conn, case, judge_id, int(now_min) // 1440, events, "hall", quiet=quiet)


def sit_overdue(conn, fort_id, now_min, locations=None, events=None):
    """The per-tick sweep for the PLAYER's moots: every scheduled sitting
    whose time has come and whose judge is not before it sits without him.
      * a justice judges: at the hour;
      * the lord judges: ABSENT_CUTOFF_MIN after the hour - unless a hearing
        is live (the formal register) or the lord stands in the hall (he may
        be about to convene; the notice's 'open the sitting' still stands).
    NPC lords' sittings are the daily pass's. Returns the ids closed."""
    seat = seat_of(conn, fort_id)
    if not seat or not seat["is_player"]:
        return []
    try:
        import parley_session
        if parley_session.formal_live():
            return []
    except Exception:
        pass
    pending = [s for s in sittings(conn, fort_id)
               if s["abs_minute"] <= now_min]
    if not pending:
        return []
    locations = _locations() if locations is None else locations
    try:
        from db import regency as _reg_so
        _under_reg = _reg_so.under_regency(conn, seat["ruler_id"])
    except Exception:
        _under_reg = False
    justice = judge_of(conn, fort_id) != seat["ruler_id"] or _under_reg
    pid = _player_id(conn)
    lord_at = (locations or {}).get(pid) if pid else None
    closed = []
    for s in pending:
        if not justice:
            if now_min < s["abs_minute"] + ABSENT_CUTOFF_MIN:
                continue
            if lord_at and s["room_id"] and lord_at == s["room_id"]:
                continue
        elif (lord_at and s["room_id"] and lord_at == s["room_id"]
              and (s["detail"] or {}).get("called") and now_min < s["ends_abs"]):
            continue        # CASES C5i: the lord is in the hall his Justice's moot was called to: he may attend
        elif (not _under_reg and (s["detail"] or {}).get("called")
              and now_min < s["abs_minute"] + ABSENT_CUTOFF_MIN
              and _lord_in_fort(conn, fort_id, locations)):
            continue        # CASES C5i: nothing is doomed behind his back while he is walking to the hall
        d_ord = s["abs_minute"] // 1440
        try:
            sit_without_judge(conn, s, d_ord, now_min, events, locations)
            closed.append(s["id"])
        except Exception as exc:
            print(f"[moot] {s['id']} could not be closed: {exc}")
    return closed


def rise(conn, sitting, now_min, locations=None, events=None,
         close_register=True, judge_id=None, lord_left=False):
    """THE MOOT RISES after a hearing. The Chancellor dooms every case the
    judge left undoomed (a heard case he did not doom by chip; any read case
    the convene missed) - except one marked 'hear it next week' - the
    sitting is resolved, the hall is RELEASED (it must run: the hall stays
    empty otherwise), and the called-in outsiders go home.
    CASES C5i: `judge_id` = the acting judge, read ONCE by the caller (the formal register's judge); a
    dead one falls back as _acting_judge does; an away STAND-IN defers the big cases to the lord exactly
    as sit_without_judge does. `lord_left`: the lord (an onlooker) walked out, so what is doomed after
    he left is made quiet and the steward tells him of it in one word (moot_held)."""
    sitting = sitting if isinstance(sitting, dict) else sitting_of(conn, sitting)
    if not sitting:
        return {"ev_id": "", "doomed": [], "released": 0}
    det = sitting["detail"]
    fort_id = sitting["fort_id"]
    d_ord = int(now_min) // 1440
    chair = det.get("chair_id") or None
    _rl = det.get("ruler_id") or ""
    _jj = judge_id if judge_id is not None else judge_of(conn, fort_id)
    if _jj and not _alive(conn, _jj):
        _jj = _acting_judge(conn, fort_id, det)
    _stand_in = None
    if _rl and _jj and _jj != _rl:
        try:
            from db import regency as _reg_ri
            _sub = _reg_ri.away_stand_in(conn, _rl)
            if _sub and _sub["cid"] == _jj:
                _stand_in = _jj
        except Exception as exc:
            print(f"[moot] stand-in read skipped: {exc}")
    doomed = []
    for case_id in (det.get("heard") or []) + (det.get("read") or []):
        case = je.case_of(conn, case_id)
        if not case or case["state"] not in je.DOCKET_STATES:
            continue
        if (case.get("detail_obj") or {}).get("hear_next"):
            continue
        if _player_trial_demanded(conn, case):
            continue
        if _stand_in and _reg_ri.big_case(conn, case, _rl):
            print(f"[moot] {case['id']} is for the lord: the stand-in defers it")
            continue
        tbc = (trial_by_combat_for_case(conn, case, now_min, locations=locations,
                                        court_room=sitting.get("room_id") or None)
               if case_id in (det.get("heard") or []) else None)
        if tbc and tbc.get("trial_pending"):
            continue
        _actor_r = _jj if (_jj and _rl and _jj != _rl) else (chair or det.get("judge_id"))
        _actor_r = judge_for_case(conn, case, _actor_r)     # the lord's named stand-in for this one case
        if tbc and tbc.get("ok"):
            doom = tbc.get("doom") or {}
        else:
            if _hold_own_cause(conn, case, _actor_r):
                continue
            # CASES C5i: a Justice who presided (the lord watched) dooms what is left, not the chair
            doom = je.doom_at_sitting(
                conn, case, _actor_r, d_ord, events, "hall", quiet=bool(lord_left))
        if doom.get("kind"):
            _witness_doom(conn, sitting, case, doom, _actor_r, now_min, locations)
            doomed.append({"case_id": case_id, "kind": doom["kind"],
                           "phrase": doom_phrase(doom, key=case_id), "crime": case["crime"],
                           "accused_id": case["accused_id"]})
            if _stand_in:
                _reg_ri.record_decision(
                    conn, _stand_in,
                    f"the moot doomed {_names(conn, [case['accused_id']]).get(case['accused_id'], 'one')}"
                    f" for the {jm.case_word(case['crime'])}: {doom_phrase(doom)}")
    close(conn, sitting["id"],
          {"doomed_at_rise": doomed, "closed_abs": int(now_min),
           "account": "The moot rose."}, now_min,
          close_register=close_register)
    released = cs.release_the_hall(conn, sitting["room_id"]) \
        if sitting["room_id"] else 0
    send_home(conn, fort_id, det.get("outsiders"), now_min, locations)
    return_prisoners(conn, fort_id, det.get("prisoners"), now_min, locations)
    if lord_left and doomed:
        _tell_moot_held(conn, fort_id, d_ord, doomed)
    print(f"[moot] {sitting['id']} rose: {len(doomed)} doomed by the chair, "
          f"{released} orders spent")
    return {"ev_id": sitting["id"], "doomed": doomed, "released": released}


# ---------------------------------------------------------------------------
# the tick hook and the NPC lords' arithmetic
# ---------------------------------------------------------------------------

def on_tick(conn, fort_id, locations=None):
    """The per-tick hook, called from drama_engine.on_tick beside the
    council's. Order matters: an unattended moot is closed (its hall
    released) BEFORE the hall is kept clear, so it is not refreshed."""
    if not sittings(conn, fort_id):
        return None          # nothing on the calendar: one query a tick
    now = de.now_abs(conn)
    try:
        sit_overdue(conn, fort_id, now, locations)
    except Exception as exc:
        print(f"[moot] the unattended moot was not closed: {exc}")
    try:
        settle_deferred(conn, fort_id, now, locations)
    except Exception as exc:
        print(f"[moot] deferred summonses not settled: {exc}")
    try:
        keep_the_hall_clear(conn, fort_id, now, locations)
    except Exception as exc:
        print(f"[moot] the hall was not kept clear: {exc}")
    try:
        return call_the_moot(conn, fort_id, now, locations)
    except Exception as exc:
        print(f"[moot] the court was not called: {exc}")
        return None


def npc_moots(conn, d_ord, events=None):
    """Every NPC lord's moot that sits on `d_ord`, as ARITHMETIC: the county's
    docket (cases minted before the hour) doomed by doom_at_sitting, the
    lord (or his justice) judging. The player's own counties are his
    sittings'. Pure of (world-now, d_ord): N daily passes == one N-day jump.
    Also resolves the NPC sittings the calendar minted for that day.
    Returns the number of cases doomed."""
    if not jm.is_moot_day(d_ord):
        return 0
    at_abs = d_ord * 1440 + MOOT_HOUR * 60
    doomed = 0
    # the docket is what stood at the HOUR: a matter minted after it waits
    # for next week's sitting (a pure function of (world-now, d_ord))
    counties = [r[0] for r in _rows(
        conn, "MATCH (k:CaseNode) WHERE k.court = 'hall' "
              "AND k.accused_id <> '' AND k.county_id <> '' "
              "AND k.state IN $states "
              "AND k.minted_minute < $before "
              "RETURN DISTINCT k.county_id ORDER BY k.county_id",
        {"before": at_abs, "states": list(je.DOCKET_STATES)})]
    for county in counties:
        lord, _title, is_player, _liege = je._county_lord(conn, county)
        if is_player:
            continue                    # his sitting's, not the pass's
        judge = lord
        seat_fort = seat_fort_of_county(conn, county)
        if seat_fort and lord:
            judge = justice_of_ruler(conn, lord) or lord
        for case in je.moot_docket(conn, county, before_minute=at_abs):
            # no man is judge in his own cause: an accused justice's case is the lord's own to doom
            # (an NPC lord's docket still clears; nothing waits on a sitting nobody plays)
            _j = lord if (_own_cause(case, judge) and lord and lord != judge) else judge
            doom = je.doom_at_sitting(conn, case, _j, d_ord, events,
                                      "hall")
            if doom.get("kind"):
                doomed += 1
    # the NPC sittings the calendar minted for today (or earlier): spent
    for s in sittings(conn):
        if s["abs_minute"] // 1440 > d_ord or not s["detail"].get("npc"):
            continue
        try:
            close(conn, s["id"], {"arithmetic": True,
                                  "closed_abs": s["ends_abs"]},
                  s["ends_abs"], close_register=False)
        except Exception as exc:
            print(f"[moot] NPC sitting {s['id']} not closed: {exc}")
    return doomed
