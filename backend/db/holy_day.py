"""holy_day.py — a townsman's weekly day, by his own faith (Living Towns WP-H, 2026-11-10).

The user: "days off matter". Until this module a town worked seven days and only its priest
knew it was Sunday (schedule_model's clergy branch, the TODO there). This module owns the RULE;
schedule_model, the street, the town pass and the shop counter read it.

- A soul's day is by its OPEN faith (FOLLOWS_RELIGION, one per hearth). A SECRET faith keeps no
  visible day: that is what a secret is. A faith that is itself `commonly_secret` (the Bogomils)
  keeps its office behind shut doors, so nothing about it is drawn.
- `religion_catalog` holy_days: `weekly_day` / `service_hour` (religion_calendar.service_slot),
  and `rest`: "full" (no labour from waking until evening: Catholic, Orthodox, Jewish) or, absent,
  "office" (only the office is kept; the day is a working day: Sunni Friday noon, the Norse and
  Slavic evening rite, the Sisters' night rite). Tengri and atheism keep no weekly day.
- A FEAST of a faith (religion_calendar festivals) is its day too (Living Towns, 2026-11-12): a full rest,
  the office, then a PROCESSION instead of the after-talk (see FEAST_DEFAULT_HOUR; db/town_fair.py).
- THE OFFICE WINDOW (minutes of the day): the faithful gather at the door from half an hour
  before the hour, are inside for the hour, and talk at the door for half an hour after.

Pure except `house_of` / `manned_home` (ONE structures read per settlement, memoised for the
world; cleared by `reset_memo`, called from tick_engine.configure on a world switch, and by
`forget(settlement)` where generate_on_demand raises a town or links a lot) and `confined_among`.
"""
import json
import time

from db import religion_calendar
from db import religion_catalog

GATHER_MIN = 30          # at the door before the hour
OFFICE_MIN = 60          # inside
AFTER_MIN = 30           # at the door after

# A FEAST DAY OF THE FAITH (Living Towns, night run 2026-11-12): the town keeps it as a holiday.
# The office as on a day of rest (at the faith's service hour when that is a daytime hour, else at
# FEAST_DEFAULT_HOUR), then the PROCESSION (the faithful walk from the house of worship to the
# square for an hour; no after-talk at the door), then, in the afternoon, an ale on the green
# (schedule_model, db/town_fair.py). A feast is always a full day's rest.
FEAST_DEFAULT_HOUR = 10
FEAST_HOUR_LO, FEAST_HOUR_HI = 8, 13
PROCESSION_MIN = 60

# New Year's Day (1 Jan) is kept as a secular feast by every faith and none:
# full day of rest, ale on the green, tavern boost, hall revel — no religious office or procession.
NEW_YEAR_FEAST = {
    "key": "new_year",
    "name": "New Year's Day",
    "tier": "major",
    "secular": True,
}


def is_new_year(g_date):
    """Is `g_date` the 1st of January?"""
    if g_date is None:
        return False
    if hasattr(g_date, "date"):
        g_date = g_date.date()
    try:
        return int(g_date.month) == 1 and int(g_date.day) == 1
    except Exception:
        return False


def _is_secular(day):
    return bool(day and ((day.get("feast") or {}).get("secular") or day.get("hour") is None))

# The schedule labels (schedule_model returns them; the street, the town pass, posture and
# move_engine._INDOOR_AT_HOME read them). Chosen against posture.ACTIVITY_STANCES' regexes:
# nothing here may contain "resting"/"lying"/"abed" (that is a BED), and the office's own
# label must seat its congregation ("holy office" is added to the seat row).
ACT_GATHER = "Gathering for the office"
ACT_OFFICE = "At the holy office"
ACT_AFTER = "After the office"
ACT_PRAYER = "At prayer"                         # his office hour, no house of his faith in town
ACT_KEEPING = "Keeping the day at the hearth"    # a full day's rest at home ("hearth": warm)
ACT_PROCESSION = "In the procession"             # a feast day: from the house of worship to the square
DOOR_ACTS = frozenset({ACT_GATHER, ACT_AFTER})
HOLY_ACTS = frozenset({ACT_GATHER, ACT_OFFICE, ACT_AFTER, ACT_PRAYER, ACT_KEEPING, ACT_PROCESSION})

# WHO KEEPS THE DAY (review 2026-11-10). A soul whose HOME is an always-manned house keeps
# its door: the innkeeper and his staff, the market's wardens, the fishmonger, and the town's
# gaol and watch posts (a counter, a cell, a tower never shut for a Sunday). The watch are
# also told by their role (a Watchman and a Jailer are not `outfit_store.is_martial`).
KEEPER_SUBCATS = frozenset({"Market", "Fish Market", "Inn", "Tavern", "Prison", "County Gaol",
                            "Gaol", "Barracks", "Watchtower", "Gatehouse"})
WATCH_ROLE_WORDS = ("watch", "jailer", "gaoler")

# House preference when a town has more than one of a faith's houses.
_HOUSE_ORDER = ("Cathedral", "Church", "Chapel", "Monastery", "Shrine")

# settlement id -> {"houses": {rid: node}, "manned": frozenset(structure ids), "stamp": None | key}
# A record with stamp None is FINAL (the town's charter is built, or it has a house of worship:
# what it has now is what it has). A record with a stamp is the answer for ONE caller key (a
# game minute) of a town that is not built yet (no charter, no religious building): asked again
# the next minute, never per soul.
_HOUSE_MEMO = {}
_DAYS_ON = {}            # {"set": frozenset of weekdays, "feasts": frozenset of (month, day)}
_DATE_DAYS = {}          # {"date": g_date, "days": [day_of answers of every faith that keeps one that date]}


def reset_memo():
    _HOUSE_MEMO.clear()
    _DATE_DAYS.clear()
    try:
        from db import town_fair
        town_fair.reset_memo()
    except Exception:
        pass
    try:
        from db import village_life
        village_life.reset_memo()
    except Exception:
        pass
    try:
        from db import city_life
        city_life.reset_memo()
    except Exception:
        pass


def forget(settlement_id=None):
    """Drop what is remembered of one settlement's buildings (None: every one). Called where
    generate_on_demand raises a town or links a lot: a church raised after the first ask is found."""
    if settlement_id is None:
        _HOUSE_MEMO.clear()
    else:
        _HOUSE_MEMO.pop(settlement_id, None)
    try:
        from db import city_life
        city_life.forget(settlement_id)
    except Exception:
        pass


def _weekdays_on():
    got = _DAYS_ON.get("set")
    if got is None:
        days = set()
        for rid in sorted(religion_catalog.CATALOG):
            try:
                slot = religion_calendar.service_slot(rid)
                secret = "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ())
            except Exception:
                continue
            if slot and not secret:
                days.add(int(slot[0]))
        got = _DAYS_ON["set"] = frozenset(days)
    return got


def _feast_dates():
    """{(month, day)} of every visible (not commonly_secret) faith's festival: the catalog is static."""
    got = _DAYS_ON.get("feasts")
    if got is None:
        dates = set()
        for rid in sorted(religion_catalog.CATALOG):
            try:
                entry = religion_catalog.CATALOG[rid]
                if entry["legacy"] and entry["secret_only"]:
                    continue
                if "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ()):
                    continue
                for f in (entry.get("holy_days") or {}).get("festivals", []):
                    dates.add((int(f["month"]), int(f["day"])))
            except Exception:
                continue
        got = _DAYS_ON["feasts"] = frozenset(dates)
    return got


def any_day_on(g_date):
    """Does ANY faith with a visible weekly slot hold its day on `g_date`, or keep a feast
    (including New Year's Day)? Pure and cheap: when False (a Tuesday, a Wednesday, and no
    feast) nobody keeps a day and the schedule hook is skipped whole."""
    if g_date is None:
        return False
    try:
        return (is_new_year(g_date)
                or g_date.weekday() in _weekdays_on()
                or (g_date.month, g_date.day) in _feast_dates())
    except Exception:
        return False


def days_on(g_date):
    """[day_of answers] of every visible faith that keeps a day on `g_date` (its weekly day or a
    feast), in faith-id order. Memoised for the last date asked: office_on_now and boundary_between
    run on every street sweep."""
    if g_date is None or not any_day_on(g_date):
        return []
    if _DATE_DAYS.get("date") == g_date:
        return _DATE_DAYS["days"]
    out = []
    for rid in sorted(religion_catalog.CATALOG):
        try:
            d = day_of(rid, g_date)
        except Exception:
            d = None
        if d and not d["secret"]:
            out.append(d)
    _DATE_DAYS["date"] = g_date
    _DATE_DAYS["days"] = out
    return out


def watch_role(roles):
    """The watch and the gaol's own: told by role (they are not outfit_store.is_martial)."""
    for r in roles or ():
        low = str(r).lower()
        if any(w in low for w in WATCH_ROLE_WORDS):
            return True
    return False


def feast_hour(slot):
    """The hour a feast's office is held: the faith's service hour when that is a daytime hour, else
    FEAST_DEFAULT_HOUR (a night rite or an evening one does not carry a feast's procession)."""
    if slot and FEAST_HOUR_LO <= int(slot[1]) <= FEAST_HOUR_HI:
        return int(slot[1])
    return FEAST_DEFAULT_HOUR


def day_of(rid, g_date):
    """Today's holy day for faith `rid`, or None.
    {"rid", "rest": "full"|"office", "hour": int, "secret": bool, "feast": feast_def | None}.
    A FEAST of the faith on this date is its day (a full rest, the office at feast_hour, then the
    procession); else its weekly day. On 1 January, a faith's own feast or weekly office wins (with
    `new_year: True`); when the faith has nothing that day (or `rid` is None), returns the secular
    New Year feast shape (`rest: "full"`, `secret: False`, `feast.secular: True`, no `hour`)."""
    if g_date is None:
        return None
    if hasattr(g_date, "date"):
        g_date = g_date.date()
    ny = is_new_year(g_date)
    if not rid:
        if ny:
            return {"rid": None, "rest": "full", "secret": False,
                    "feast": dict(NEW_YEAR_FEAST), "new_year": True}
        return None
    try:
        resolved = religion_catalog.resolve_id(rid)
    except Exception:
        resolved = rid
    try:
        slot = religion_calendar.service_slot(rid)
    except Exception:
        slot = None
    try:
        got = religion_calendar.feasts_for(rid, g_date)
        feast = got[0] if got else None
    except Exception:
        feast = None
    try:
        secret = "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ())
    except Exception:
        secret = False
    if feast:
        out = {
            "rid": resolved,
            "rest": "full",
            "hour": feast_hour(slot),
            "secret": secret,
            "feast": feast,
        }
        if ny:
            out["new_year"] = True
        return out
    if slot and g_date.weekday() == slot[0]:
        try:
            hd = (religion_catalog.get(rid).get("holy_days") or {})
        except Exception:
            hd = {}
        if ny and secret:
            # a secret office stays behind shut doors; the open day is the secular New Year
            return {"rid": resolved, "rest": "full", "secret": False,
                    "feast": dict(NEW_YEAR_FEAST), "new_year": True}
        out = {
            "rid": resolved,
            # New Year is a rest day for every soul: an office-only faith keeps its hour AND rests
            "rest": "full" if (ny or hd.get("rest") == "full") else "office",
            "hour": int(slot[1]),
            "secret": secret,
            "feast": None,
        }
        if ny:
            out["new_year"] = True
        return out
    if ny:
        return {
            "rid": resolved,
            "rest": "full",
            "secret": False,
            "feast": dict(NEW_YEAR_FEAST),
            "new_year": True,
        }
    return None


def _tail_min(day):
    """What follows the office: the after-talk at the door, or on a feast the procession."""
    return PROCESSION_MIN if (day or {}).get("feast") else AFTER_MIN


def office_window(day):
    """(start, end) minutes of the day (end exclusive) of today's office for a day_of answer:
    the gathering at the door to the end of the after-talk (on a feast, of the procession).
    None for a secular feast (no office hour)."""
    if not day or _is_secular(day):
        return None
    start = day["hour"] * 60
    return start - GATHER_MIN, start + OFFICE_MIN + _tail_min(day)


def office_phase(day, minute_of_day, cid=None, day_key=""):
    """'gather' | 'office' | 'after' | 'procession' | None for minute `minute_of_day` (0..1439) of
    `day` (a day_of answer). On a feast the hour after the office is the 'procession', not 'after'.
    When `cid` is given, arrival/entry/dispersal edges filter softly via world_clock.phase_jitter
    while preserving the core service window."""
    if not day or _is_secular(day):
        return None
    start = day["hour"] * 60
    end_off = start + OFFICE_MIN
    g_lo = start - GATHER_MIN
    t_hi = end_off + _tail_min(day)
    if cid:
        import world_clock
        g_lo += world_clock.phase_jitter(cid, day_key, "hd_g", -4, 12)
        start += world_clock.phase_jitter(cid, day_key, "hd_in", -4, 3)
        end_off += world_clock.phase_jitter(cid, day_key, "hd_out", -2, 5)
        t_hi += world_clock.phase_jitter(cid, day_key, "hd_end", -12, 8)
    m = int(minute_of_day)
    if g_lo <= m < start:
        return "gather"
    if start <= m < end_off:
        return "office"
    if end_off <= m < t_hi:
        return "procession" if day.get("feast") else "after"
    return None


def office_on_now(g_date, minute_of_day):
    """Is ANY faith's visible office inside its hour (the 'office' phase, not the gathering or the
    after-talk) at this minute? Pure; the cheap gate before anyone is asked who is at church."""
    try:
        for d in days_on(g_date):
            if _is_secular(d):
                continue
            if d["hour"] * 60 <= int(minute_of_day) < d["hour"] * 60 + OFFICE_MIN:
                return True
    except Exception:
        return False
    return False


def boundary_between(g_date, lo_min, hi_min):
    """Did a phase boundary of ANY faith's office today (the gathering, the hour, the after-talk or
    the procession, its end) fall in the minutes (lo_min, hi_min] of the day? The town's street sweep
    runs then whatever its own period says, so the street empties at the gathering's end and refills."""
    if g_date is None or hi_min <= lo_min:
        return False
    try:
        for d in days_on(g_date):
            if _is_secular(d):
                continue
            start = d["hour"] * 60
            for b in (start - GATHER_MIN, start, start + OFFICE_MIN,
                      start + OFFICE_MIN + _tail_min(d)):
                if lo_min < b <= hi_min:
                    return True
    except Exception:
        return False
    return False


def clip_span(day, arrive, leave, min_stay):
    """A habit's span (minutes of the day) kept out of the office window of `day` (a day_of
    answer). A span clear of the window, or no day, or a secret/secular day: (arrive, leave) as it
    was. Else the part BEFORE the gathering when it holds `min_stay`, else the part after the
    after-talk when it does, else None: a soul at her office does not sit in the tavern."""
    if not day or day.get("secret") or _is_secular(day):
        return (arrive, leave)
    win = office_window(day)
    if not win:
        return (arrive, leave)
    w0, w1 = win
    if leave <= w0 or arrive >= w1:
        return (arrive, leave)
    if w0 - arrive >= min_stay:
        return (arrive, w0)
    if leave - w1 >= min_stay:
        return (w1, leave)
    return None


def place_faith(conn, settlement_id):
    """The faith a PLACE keeps its day by: the state faith of its county (religion.county_faith).
    A town of two faiths keeps its county's faith for the lord's book and calendar; each soul
    still keeps his own (day_of by his open faith). None on a failed read."""
    try:
        from db import religion
        return religion.county_faith(conn, settlement_id)
    except Exception:
        return None


def weekly_day(rid):
    """The faith's weekly day as a custom: {"weekday": 0..6, "hour", "rest": "full"|"office",
    "secret": bool}, or None when the faith keeps no weekly day (Tengri, none)."""
    if not rid:
        return None
    try:
        slot = religion_calendar.service_slot(rid)
    except Exception:
        return None
    if not slot:
        return None
    hd = religion_catalog.get(rid).get("holy_days") or {}
    return {
        "weekday": int(slot[0]),
        "hour": int(slot[1]),
        "rest": "full" if hd.get("rest") == "full" else "office",
        "secret": "commonly_secret" in (religion_catalog.doctrine(rid, "special", []) or ()),
    }


def _wall_stamp():
    return int(time.monotonic() // 5)


def _town_of(conn, settlement_id, stamp=None):
    """The settlement's remembered buildings record (see _HOUSE_MEMO)."""
    rec = _HOUSE_MEMO.get(settlement_id)
    if stamp is None:
        stamp = _wall_stamp()
    if rec is not None and (rec["stamp"] is None or rec["stamp"] == stamp):
        return rec
    houses, manned, built = _read_town(conn, settlement_id)
    final = bool(built or houses)
    rec = {"houses": houses, "manned": manned, "stamp": None if final else stamp}
    _HOUSE_MEMO[settlement_id] = rec
    return rec


def house_of(conn, settlement_id, rid, stamp=None):
    """The settlement's house of worship of faith `rid` as a schedule node dict
    {"id", "name", "type", "x", "y"}, or None when the town has none of his faith (he never walks
    into another faith's house) or is not built yet (asked again the next minute, `stamp` being
    the caller's minute key, and never once per soul). A structure's faith is its blob's `faith`,
    else the county's (the seat county's buildings are raised at world-gen with no `faith`)."""
    if not conn or not settlement_id or not rid:
        return None
    return _town_of(conn, settlement_id, stamp)["houses"].get(religion_catalog.resolve_id(rid))


def manned_home(conn, settlement_id, home_id, stamp=None, workplace_id=None):
    """Is `workplace_id` or `home_id` an always-manned house of this town (KEEPER_SUBCATS)?
    From the same single read as house_of."""
    if not conn or not settlement_id or not (home_id or workplace_id):
        return False
    manned = _town_of(conn, settlement_id, stamp)["manned"]
    return bool((workplace_id and workplace_id in manned) or (home_id and home_id in manned))


def confined_among(conn, cids):
    """The ones of `cids` the law holds: in a gaol under a sentence, in the stocks (the test
    journey_runtime.company_at_liberty already makes of the lord's company), or a prisoner of
    a title (dungeon.prisoner_cids). A set; a few queries whatever the headcount."""
    ids = sorted({c for c in (cids or ()) if c})
    if not ids:
        return set()
    out = set()
    try:
        from db.journey_runtime import company_at_liberty
        out |= set(ids) - set(company_at_liberty(conn, ids))
    except Exception:
        pass
    try:
        from db import dungeon
        out |= set(dungeon.prisoner_cids(conn, ids))
    except Exception:
        pass
    return out


def _read_town(conn, settlement_id):
    """(houses {rid: node}, manned frozenset of structure ids, built bool) from ONE read of the
    settlement's structures. A read that fails, or a town with no structure, is ({}, empty, False)."""
    from db import religion
    try:
        res = conn.execute(
            "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' "
            "RETURN b.id, b.name, b.type, b.x, b.y, b.blob ORDER BY b.id",
            {"sid": settlement_id})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception:
        return {}, frozenset(), False
    if not rows:
        return {}, frozenset(), False
    county_rid = None
    best = {}                 # rid -> (rank, node)
    manned = set()
    for bid, name, btype, bx, by, blob in rows:
        try:
            b = json.loads(blob) if blob else {}
        except (TypeError, ValueError):
            b = {}
        sub = b.get("charter_subcategory")
        if sub in KEEPER_SUBCATS:
            manned.add(bid)
        if sub not in religion.RELIGIOUS_SUBCATS:
            continue
        faith = b.get("faith")
        if not faith:
            if county_rid is None:
                try:
                    county_rid = religion.county_faith(conn, settlement_id)
                except Exception:
                    county_rid = "rel_catholic"
            faith = county_rid
        faith = religion_catalog.resolve_id(faith)
        rank = _HOUSE_ORDER.index(sub) if sub in _HOUSE_ORDER else len(_HOUSE_ORDER)
        node = {"id": bid, "name": name, "type": btype, "x": bx, "y": by}
        if faith not in best or rank < best[faith][0]:
            best[faith] = (rank, node)      # rows come in id order: the lowest id wins a tie
    try:
        from db.generate_on_demand import _charter_built
        built = _charter_built([{"name": r[1]} for r in rows])
    except Exception:
        built = True
    return {f: n for f, (_r, n) in best.items()}, frozenset(manned), bool(built)
