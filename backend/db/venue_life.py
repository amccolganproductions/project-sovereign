"""Who drinks where tonight — the one tavern habit (Living Inn epic, C1-C3 + E).

THE ONE FUNCTION. Before this module two rates disagreed and both were far
too high (the user, 2026-10-04): the town pass re-rolled `rng.random() < 0.35`
on EVERY tick from 17 to 21 for every resident, children included, and sent
the losers home — people flickered and a third of the town sat in the
alehouse — while schedule_model.resolve_schedule gave a separate 30-35%
"evening cup" by hash. Both now read tavern_habit(): ONE keyed roll per soul
per evening (crc32 on the soul id and the date ordinal, never per tick). A
soul who goes gets a keyed arrival minute and a keyed leaving minute and STAYS
for that span.

PATRONS ALREADY LIVE THERE. Nobody is minted. A town's taverns draw on the
town's own residents; a county roadside inn draws on the settlements within an
evening's walk that have no nearer tavern. An inn in empty country is quiet,
and that is honest. (Real NPC travellers are deferred to Coin & Trade.)

THE KING'S ROAD DRAW (user, 2026-10-04: "build nearby + share"). A settlement
that DOES keep a tavern of its own still sends INN_SHARE of its tavern-goers to
the nearest county inn within an evening's walk: one keyed roll per soul per
evening (goes_to_inn), taken AFTER the habit says they drink. The town's own
count drops by the very souls the inn takes (one soul, one house, one night);
a goer the inn has no seat for stays home (the town does not re-seat them: its
answer must not wait on the inn's). A tavernless settlement still sends ALL its
goers, and the nearer-tavern-keeping-settlement rule for it is untouched. The
inn's catchment is built in the background when the lord books or walks into
the inn (db/inn_catchment), so there is somebody to send.

THIN RESIDENTS ARE PATRONS TOO, BY PLACEMENT ONLY. Almost every townsman is a
placeholder (a test world's town: 0 sheets, ~500 placeholders). A patron who
is thin is put in the taproom through the live position map and nothing else:
no LLM, no HAS_MET or KNOWS_NAME, no enrichment. The ordinary hail paths
promote them like any other placeholder.

NOTHING HERE SPEAKS. No feed line, no narration, no audio (the user's
no-notifications law, 2026-09-03). The performer is purely visual: a field on
/api/room the client poses.

Pure where possible: tavern_habit, seat_patrons, pick_performer and
instrument_for are pure; tonight_for_venue batches its reads (four queries per
evening per catchment, cached per venue per day).
"""
import datetime
import math
import zlib
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

# ---------------------------------------------------------------------------
# The habit's numbers
# ---------------------------------------------------------------------------

# An ordinary evening sends this share of the grown to a tavern.
TAVERN_BASE_P = 0.08
# The midday dinner custom is a smaller, independent roll off the same rate.
TAVERN_NOON_SHARE = 0.35
# No evening sends anyone with more than this chance (a Drunkard on a feast
# night on a market day would otherwise pass 1.0).
TAVERN_P_CAP = 0.5

# traits.json "visible_personality" (the mutually exclusive groups
# ["Temperate", "Drunkard", "Gluttonous"] and ["Gregarious", "Shy"]): all four
# names exist exactly as written here.
TRAIT_MULT = {"Drunkard": 3.0, "Gregarious": 1.5, "Temperate": 0.3, "Shy": 0.5}

# Elders keep to the hearth. needs.py's age band says elder at 55
# (needs._age_key: `if age >= 55: return "age:elder"`), so this does too.
ELDER_AGE = 55
ELDER_MULT = 0.5
CLERGY_MULT = 0.2
MARKET_MULT = 1.5
FEAST_MULT = 2.0
SERVICE_EVE_MULT = 1.3

# The noon dinner span, minutes of the day.
NOON_ARRIVE_LO, NOON_ARRIVE_HI = 12 * 60, 13 * 60
NOON_STAY_LO, NOON_STAY_HI = 30, 75
NOON_LATEST_LEAVE = 14 * 60 + 30

# The evening's span, minutes of the day.
ARRIVE_LO, ARRIVE_HI = 17 * 60, 19 * 60
LEAVE_LO, LEAVE_HI = 19 * 60, 22 * 60
DRUNK_LEAVE_LO, DRUNK_LEAVE_HI = 20 * 60, 23 * 60 + 30
MIN_STAY = 45
# Nobody is at a tavern before ARRIVE_LO or after this minute.
LATEST_LEAVE = DRUNK_LEAVE_HI

# Seats left for the house's own people: a taproom is a room like any other
# and holds at most tick_engine.ROOM_CAP souls.
STAFF_RESERVE = 2

# AN EVENING'S WALK. 1 map unit = 500 m. 45 minutes on foot at a plain
# 5 km/h is 3.75 km = 7.5 units, straight line. Lanes wind, so a settlement
# 7.5 units off is a little more than 45 minutes' walk: the bound keeps a
# two-hour round trip out, and it is generous rather than strict on purpose
# (a roadside inn with nobody within reach is quiet either way).
WALK_BOUND_UNITS = 7.5

# THE KING'S ROAD DRAW: the share of a tavern-keeping settlement's goers who
# walk to a county inn within the bound instead of drinking at home.
INN_SHARE = 0.25

# Performer nights (E).
PERFORMER_START = 18 * 60 + 30
PERFORMER_END = 22 * 60
PERFORMER_MIN_SET = 60
PERFORMER_BOOST = 1.5
PERFORMER_P_CAP = 0.9
INSTRUMENTS = ("lute", "fiddle", "pipe", "tabor")

TAPROOM = "Taproom"
SETTLEMENT_TYPES = ("Settlement", "Village", "Hamlet")
INN_POI_TYPE = "Traveler's Inn"


def h01(key):
    """0..1, crc32-keyed — the same shape trade_engine/religion use."""
    return (zlib.crc32(str(key).encode()) % 100_000) / 100_000.0


def _crc(key):
    return zlib.crc32(str(key).encode())


def _ord(day):
    return day.toordinal()


def _age_on(dob, day):
    if not dob or not day:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if isinstance(day, datetime.datetime):
        day = day.date()
    try:
        return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
    except Exception:
        return None


def _as_date(day):
    if isinstance(day, datetime.datetime):
        return day.date()
    if isinstance(day, datetime.date):
        return day
    try:
        return datetime.date.fromisoformat(str(day)[:10])
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Who may go at all
# ---------------------------------------------------------------------------

def _venue_staff_roles():
    from db import venues
    out = set()
    for prof in venues.PROFILES.values():
        out.update(prof.get("staff_roles") or ())
    return out


def on_duty(roles):
    """Works the evening: a tavern's own keepers (they serve, they do not
    drink), and any household role whose castle day runs past 18:00 (the
    schedule_model.CASTLE_DAY table: cooks to 20, the porter to 22, the watch
    round the clock). A role that knocks off earlier is free for the evening."""
    rs = set(roles or [])
    if rs & _venue_staff_roles():
        return True
    try:
        from db.household_generator import role_key_of
        from db.schedule_model import CASTLE_DAY
        key = role_key_of(roles or [])
    except Exception:
        return False
    if not key or key not in CASTLE_DAY:
        return False
    if key == "chaplain":
        # role_key_of maps every priest, bishop, abbot, imam and rabbi to the
        # castle chaplain (7-19); a parish priest is no castle servant, and
        # clergy keep their own rule (CLERGY_MULT).
        return False
    _start, end, _room, _act = CASTLE_DAY[key]
    return end > 18


def _is_clergy(roles):
    try:
        from db.schedule_model import CLERGY_ROLES
    except Exception:
        return False
    return bool(set(roles or []) & CLERGY_ROLES)


def _feast_today(faith, day):
    try:
        from db import holy_day
        if holy_day.is_new_year(day):
            return True
    except Exception:
        pass
    if not faith:
        return False
    try:
        from db import religion_calendar
        return bool(religion_calendar.feasts_for(faith, day))
    except Exception:
        return False


def _service_eve(faith, day):
    """Tonight is the eve of the soul's faith's weekly office."""
    if not faith:
        return False
    try:
        from db import religion_calendar
        slot = religion_calendar.service_slot(faith)
    except Exception:
        return False
    if not slot:
        return False
    return (day + datetime.timedelta(days=1)).weekday() == slot[0]


def habit_p(soul, day, *, market_day=False, noon=False):
    """The chance this soul goes to a tavern this evening (or, with `noon`,
    the base rate before TAVERN_NOON_SHARE, where Drunkard adds no pull). Pure.

    `soul` is a dict: id, age, traits (visible), roles, faith (a religion id or
    None), noble, titled, staff (lives in a venue: on duty there). 0.0 for a
    minor or an unknown age (adults only — db.ages.ADULT_AGE), for gentlefolk
    (nobles and title-holders never kept the alehouse bench in the old code
    either), and for anyone on duty."""
    from db.ages import ADULT_AGE
    age = soul.get("age")
    if age is None or age < ADULT_AGE:
        return 0.0
    if soul.get("noble") or soul.get("titled") or soul.get("staff"):
        return 0.0
    roles = soul.get("roles") or []
    if on_duty(roles):
        return 0.0
    p = TAVERN_BASE_P
    for t in soul.get("traits") or ():
        if noon and t == "Drunkard":
            continue
        p *= TRAIT_MULT.get(t, 1.0)
    if age >= ELDER_AGE:
        p *= ELDER_MULT
    if _is_clergy(roles):
        p *= CLERGY_MULT
    if market_day:
        p *= MARKET_MULT
    faith = soul.get("faith")
    if _feast_today(faith, day):
        p *= FEAST_MULT
    if _service_eve(faith, day):
        p *= SERVICE_EVE_MULT
    return min(TAVERN_P_CAP, p)


def evening_arrival_bounds(day):
    """Dusk-anchored evening tavern arrival span (lo, hi) in minutes of day.
    Winter dusk pulls arrivals earlier so townsfolk filter from closing
    squares into warm taverns; summer caps at ARRIVE_LO..ARRIVE_HI."""
    d = _as_date(day)
    if d is None:
        return ARRIVE_LO, ARRIVE_HI
    import world_clock
    dusk = int(world_clock.sun_times(d)["civil_dusk"])
    lo = min(ARRIVE_LO, dusk - 20)
    hi = max(lo + 45, min(ARRIVE_HI, dusk + 90))
    return lo, hi


def tavern_habit(soul, day, *, market_day=False):
    """THE tavern habit: None, or {"arrive", "leave", "p"} (minutes of the
    day) for this soul this evening. One keyed roll per soul per date — the
    same answer on every tick, every surface and every restart."""
    day = _as_date(day)
    if day is None or not soul.get("id"):
        return None
    p = habit_p(soul, day, market_day=market_day)
    if p <= 0.0:
        return None
    key = f"{soul['id']}|{_ord(day)}"
    if h01(f"tavern|{key}") >= p:
        return None
    arr_lo, arr_hi = evening_arrival_bounds(day)
    arrive = arr_lo + _crc(f"tavern-in|{key}") % (arr_hi - arr_lo + 1)
    if "Drunkard" in (soul.get("traits") or ()):
        lo, hi = DRUNK_LEAVE_LO, DRUNK_LEAVE_HI
    else:
        lo, hi = LEAVE_LO, LEAVE_HI
    leave = lo + _crc(f"tavern-out|{key}") % (hi - lo + 1)
    leave = min(LATEST_LEAVE, max(leave, arrive + MIN_STAY))
    return {"arrive": int(arrive), "leave": int(leave), "p": p}


def noon_posted(roles):
    """A calling whose midday is its post, not the taproom: the town's head (Reeve / Mayor holds
    the Market and, from 13:00, the Hall's complaints bench), the Sheriff at the Town Hall, the
    council, the clergy and the fighting men (schedule_model gives each their own noon). The
    dinner-hour custom is the commoner's; the evening's rule is the same for the head
    (schedule_model bars his cup before 19:00). Souls with a post of the day (a performer, a
    guild master, the manor court, the stocks) are kept out by resolve_schedule's own order, and
    the tick reads the schedule's answer for every written soul (tick_engine._schedule_pass)."""
    rs = set(roles or [])
    if not rs:
        return False
    try:
        from db import schedule_model as _sm
        if (rs & set(_sm.REEVE_ROLE_NAMES) or _sm.SHERIFF_ROLE_NAME in rs
                or _sm.CLERK_ROLE_NAME in rs):     # the reeve's clerk keeps the hall's rolls to 17:00
            return True
        if rs & _sm.COUNCIL_ROLES or rs & _sm.CLERGY_ROLES:
            return True
        from db import outfit_store
        return bool(outfit_store.is_martial(list(rs)))
    except Exception:
        return False


def noon_habit(soul, day, *, market_day=False):
    """The midday dinner custom: None, or {"arrive", "leave", "p"} (minutes of
    the day) for this soul at noon. Independent keyed rolls from tavern_habit,
    so the evening custom is unchanged."""
    day = _as_date(day)
    if day is None or not soul.get("id"):
        return None
    if noon_posted(soul.get("roles")):
        return None
    p = habit_p(soul, day, market_day=market_day, noon=True) * TAVERN_NOON_SHARE
    if p <= 0.0:
        return None
    key = f"{soul['id']}|{_ord(day)}"
    if h01(f"tavern-noon|{key}") >= p:
        return None
    arrive = NOON_ARRIVE_LO + _crc(f"tavern-noon-in|{key}") % (NOON_ARRIVE_HI - NOON_ARRIVE_LO + 1)
    stay = NOON_STAY_LO + _crc(f"tavern-noon-out|{key}") % (NOON_STAY_HI - NOON_STAY_LO + 1)
    leave = min(NOON_LATEST_LEAVE, arrive + stay)
    return {"arrive": int(arrive), "leave": int(leave), "p": p}


def goes_to_inn(cid, day):
    """The King's Road draw: of a soul who drinks tonight in a settlement with a
    tavern of its own and a county inn within an evening's walk, does the road
    win? ONE keyed roll per soul per evening (crc32 on the soul and the date,
    never per tick or per surface), taken after tavern_habit says they go, so
    the town's pass and the inn's pass read the SAME answer and a soul is in
    exactly one house. Pure."""
    day = _as_date(day)
    if day is None or not cid:
        return False
    return h01(f"innshare|{cid}|{_ord(day)}") < INN_SHARE


def seat_patrons(goers, seats):
    """Capacity: seat goers first come, first seated, while the taproom has
    room at the moment each arrives (someone who has left frees a seat).
    `goers` is {cid: {"arrive", "leave", ...}}; returns the seated subset.
    Deterministic: ordered by (arrive, cid). Overflow stays home."""
    seated = {}
    leaving = []
    for cid in sorted(goers, key=lambda c: (goers[c]["arrive"], c)):
        g = goers[cid]
        leaving = [lv for lv in leaving if lv > g["arrive"]]
        if len(leaving) >= seats:
            continue
        seated[cid] = g
        leaving.append(g["leave"])
    return seated


def instrument_for(key):
    return INSTRUMENTS[_crc(f"instrument|{key}") % len(INSTRUMENTS)]


def performer_p(base_p, *, market_day=False, feast=False):
    p = float(base_p or 0.0)
    if market_day or feast:
        p *= PERFORMER_BOOST
    return min(PERFORMER_P_CAP, p)


def pick_performer(structure_id, day, patrons, base_p, *, market_day=False, feast=False,
                   window=None):
    """Tonight's performer at this venue, or None. Pure.

    `window` (start, end) minutes replaces the evening set (PERFORMER_START..END): db/town_fair.py
    asks for a performer of the SQUARE by day, through this same keyed picker.

    The night rolls `h01("performer|<structure>|<ordinal>") < performer_p`
    (the profile's performer_p, x1.5 on a market day or the place's main faith
    feast, capped at 0.9). On a hit ONE patron present that evening is chosen,
    keyed, among those who will be in the house for an hour of the set; their
    set runs from max(arrival, 18:30) to min(leaving, 22:00)."""
    day = _as_date(day)
    if day is None or not patrons:
        return None
    p = performer_p(base_p, market_day=market_day, feast=feast)
    if h01(f"performer|{structure_id}|{_ord(day)}") >= p:
        return None
    able = []
    w0, w1 = window if window else (PERFORMER_START, PERFORMER_END)
    for cid in sorted(patrons):
        g = patrons[cid]
        start = max(g["arrive"], w0)
        end = min(g["leave"], w1)
        if end - start >= PERFORMER_MIN_SET:
            able.append((cid, start, end))
    if not able:
        return None
    cid, start, end = able[_crc(f"performer-pick|{structure_id}|{_ord(day)}") % len(able)]
    return {"cid": cid, "instrument": instrument_for(f"{cid}|{_ord(day)}"),
            "start": start, "end": end}


# ---------------------------------------------------------------------------
# The world's drinking houses (cached; one scan per change in the taproom count)
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _json(raw):
    import json
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def _venue_kind_of(name, blob):
    """The kind a structure keeps, read-only (venues.venue_of WRITES an old
    inn's grade; this path never does): the stored grade, else the exact
    subcategory lookup, else None when the structure is no drinking house.
    A "Skinner" has a room named Taproom (the generic shop branch tests
    `"inn" in sub_lower`), so the name alone never makes a venue — only the
    whole-word test on a structure whose subcategory is unknown."""
    from db import venues
    kind = blob.get("venue_kind")
    if kind in venues.PROFILES:
        return kind
    sub = blob.get("charter_subcategory")
    k = venues.kind_for_subcategory(sub)
    if k:
        return k
    if sub:
        return None
    if venues.is_venue_name(name):
        return venues.kind_for_subcategory(
            venues._SEQ_SUFFIX_RE.sub("", str(name)).strip()) or "inn"
    return None


_VENUES = {"sig": None, "checked": 0.0, "by_sid": {}, "by_settlement": {}, "inns": []}
_SETTLEMENTS = {"rows": None}
# How long a world_venues() answer stands before the taproom count is read
# again. world_clock fires one schedule pass per game minute, so a 30-minute
# walk would otherwise pay 30 count scans for nothing; a town materialising
# shows up within this many wall-clock seconds.
_RECHECK_S = 2.0


def reset_caches():
    """Forget every cached answer (probes switch worlds, clocks and rosters)."""
    _VENUES.update({"sig": None, "checked": 0.0, "by_sid": {}, "by_settlement": {},
                    "inns": []})
    _SETTLEMENTS["rows"] = None
    _TONIGHT.clear()
    _HOUSE.clear()


def world_venues(conn):
    """{"by_sid": {sid: venue}, "by_settlement": {settlement_id: [venue...]},
    "inns": [venue...]}. A venue: {sid, name, taproom, kind, seats,
    performer_p, parent, ptype, x, y, county_inn}. Cached; rebuilt when the
    world's count of Taproom rooms changes (a town materialising, an inn
    raised on first approach)."""
    import time
    now = time.monotonic()
    if _VENUES["sig"] is not None and now - _VENUES["checked"] < _RECHECK_S:
        return _VENUES
    sig_rows = _rows(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' "
                           "AND r.name = $n RETURN count(r)", {"n": TAPROOM})
    sig = sig_rows[0][0] if sig_rows else 0
    _VENUES["checked"] = now
    if sig == _VENUES["sig"]:
        return _VENUES
    from db import venues
    rows = _rows(conn, """
        MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode)
        WHERE b.type = 'Structure' AND r.type = 'Room' AND r.name = $n
        RETURN b.id, b.name, b.blob, b.x, b.y, r.id ORDER BY b.id, r.id""",
                 {"n": TAPROOM})
    found = {}
    for bid, bname, bblob, bx, by, rid in rows:
        if bid in found:
            continue
        kind = _venue_kind_of(bname, _json(bblob))
        if not kind:
            continue
        prof = venues.PROFILES[kind]
        found[bid] = {"sid": bid, "name": bname, "taproom": rid, "kind": kind,
                      "seats": int(prof["taproom_seats"]),
                      "performer_p": float(prof["performer_p"]),
                      "parent": None, "ptype": None,
                      "x": float(bx or 0.0), "y": float(by or 0.0)}
    if found:
        for bid, pid, ptype, px, py in _rows(conn, """
                MATCH (p:LocationNode)-[:CONTAINS]->(b:LocationNode)
                WHERE b.id IN $ids RETURN b.id, p.id, p.type, p.x, p.y
                ORDER BY b.id, p.id""", {"ids": sorted(found)}):
            v = found[bid]
            if v["parent"] is None:
                v["parent"], v["ptype"] = pid, ptype
                if px is not None and py is not None:
                    v["x"], v["y"] = float(px), float(py)
    by_settlement, inns = {}, []
    for bid in sorted(found):
        v = found[bid]
        # A county inn: under a Traveler's Inn POI, or (an old world) under
        # nothing at all — a venue with no settlement around it.
        v["county_inn"] = v["ptype"] not in SETTLEMENT_TYPES + ("Fortification",)
        if v["county_inn"]:
            inns.append(v)
        elif v["ptype"] in SETTLEMENT_TYPES:
            by_settlement.setdefault(v["parent"], []).append(v)
    _VENUES.update({"sig": sig, "by_sid": found, "by_settlement": by_settlement,
                    "inns": inns})
    return _VENUES


def _settlement_points(conn):
    """[(id, x, y)] of every Settlement and Village. Positions never move."""
    if _SETTLEMENTS["rows"] is None:
        _SETTLEMENTS["rows"] = [
            (sid, float(x or 0.0), float(y or 0.0)) for sid, x, y in _rows(
                conn, "MATCH (s:LocationNode) WHERE s.type IN $t "
                      "RETURN s.id, s.x, s.y ORDER BY s.id",
                {"t": list(SETTLEMENT_TYPES)})]
    return _SETTLEMENTS["rows"]


def _nearest_inn(wv, here):
    """(inn, distance) of the nearest county inn within an evening's walk of
    the point `here`, ties broken by structure id; (None, None) when none.
    Pure."""
    best, best_d = None, None
    if here is None:
        return None, None
    for inn in wv["inns"]:
        d = math.hypot(inn["x"] - here[0], inn["y"] - here[1])
        if d > WALK_BOUND_UNITS:
            continue
        if best_d is None or d < best_d or (d == best_d and inn["sid"] < best["sid"]):
            best, best_d = inn, d
    return best, best_d


def _candidates(wv, pts, settlement_id):
    """candidate_venues over already-read maps. Pure."""
    own = wv["by_settlement"].get(settlement_id)
    if own:
        return list(own)
    here = pts.get(settlement_id)
    if here is None or not wv["inns"]:
        return []
    best, best_d = _nearest_inn(wv, here)
    if best is None:
        return []
    for sid in wv["by_settlement"]:
        p = pts.get(sid)
        if p is not None and math.hypot(p[0] - here[0], p[1] - here[1]) < best_d:
            return []    # a tavern of their own lies nearer
    return [best]


def _points(conn):
    return {sid: (x, y) for sid, x, y in _settlement_points(conn)}


def candidate_venues(conn, settlement_id):
    """The drinking houses this settlement's people walk to: its own, sorted;
    else the nearest county inn within an evening's walk, unless a settlement
    with a tavern of its own lies nearer still; else none."""
    return _candidates(world_venues(conn), _points(conn), settlement_id)


def catchment(conn, inn_sid):
    """The settlements whose people walk to this county inn of an evening."""
    wv = world_venues(conn)
    pts = _points(conn)
    out = []
    for sid in sorted(pts):
        cands = _candidates(wv, pts, sid)
        if len(cands) == 1 and cands[0]["sid"] == inn_sid:
            out.append(sid)
    return out


def _share_inn(wv, pts, settlement_id):
    """The county inn a settlement WITH a tavern of its own sends INN_SHARE of
    its goers to — the nearest inn within an evening's walk — or None (no
    tavern of its own, or no inn in reach). Pure."""
    if not wv["by_settlement"].get(settlement_id):
        return None
    return _nearest_inn(wv, pts.get(settlement_id))[0]


def share_inn(conn, settlement_id):
    """The venue dict of the county inn this tavern-keeping settlement shares
    its goers with, or None."""
    return _share_inn(world_venues(conn), _points(conn), settlement_id)


def sharers(conn, inn_sid):
    """The tavern-keeping settlements that send a share of their goers to this
    county inn (the King's Road draw). Sorted. Disjoint from catchment()."""
    wv = world_venues(conn)
    pts = _points(conn)
    return sorted(sid for sid in wv["by_settlement"]
                  if (_share_inn(wv, pts, sid) or {}).get("sid") == inn_sid)


def walk_venues(conn, settlement_id):
    """Every house this settlement's people may be drinking at tonight:
    candidate_venues (its own, or the inn it has no tavern of its own to
    replace) plus, for a settlement with taverns, the inn its goers share."""
    wv = world_venues(conn)
    pts = _points(conn)
    out = _candidates(wv, pts, settlement_id)
    inn = _share_inn(wv, pts, settlement_id)
    if inn is not None:
        out.append(inn)
    return out


# ---------------------------------------------------------------------------
# Tonight (cached per venue per day)
# ---------------------------------------------------------------------------

_TONIGHT = {}   # (venue_sid, ordinal) -> {"sig", "patrons", "performer", ...}


def _souls_of(conn, settlement_ids, exclude=()):
    """Everyone living in these settlements, as tavern_habit souls — in a
    structure there or anchored on the settlement node itself, thin and
    sheeted alike. Four queries whatever the headcount."""
    if not settlement_ids:
        return []
    sids = sorted(settlement_ids)
    raw = {}
    for cid, sid, home, dob, roles, traits, noble, thin in _rows(conn, """
            MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE s.id IN $s AND b.type = 'Structure'
                  AND coalesce(c.is_dead, false) = false
            RETURN c.id, s.id, b.id, c.dob, c.roles, c.visible_traits,
                   coalesce(c.is_noble, false), coalesce(c.is_placeholder, false)
            ORDER BY c.id""", {"s": sids}):
        raw.setdefault(cid, {"id": cid, "settlement": sid, "home": home, "dob": dob,
                             "roles": list(roles or []), "traits": list(traits or []),
                             "noble": bool(noble), "thin": bool(thin)})
    for cid, sid, dob, roles, traits, noble, thin in _rows(conn, """
            MATCH (s:LocationNode)<-[:LOCATED_IN]-(c:Character)
            WHERE s.id IN $s AND coalesce(c.is_dead, false) = false
            RETURN c.id, s.id, c.dob, c.roles, c.visible_traits,
                   coalesce(c.is_noble, false), coalesce(c.is_placeholder, false)
            ORDER BY c.id""", {"s": sids}):
        raw.setdefault(cid, {"id": cid, "settlement": sid, "home": sid, "dob": dob,
                             "roles": list(roles or []), "traits": list(traits or []),
                             "noble": bool(noble), "thin": bool(thin)})
    for cid in list(raw):
        if cid in exclude or "Player" in raw[cid]["roles"]:
            raw.pop(cid)
    if not raw:
        return []
    ids = sorted(raw)
    faith = {}
    for cid, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                                "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id",
                          {"ids": ids}):
        faith.setdefault(cid, rid)
    titled = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                        "WHERE c.id IN $ids RETURN DISTINCT c.id",
                                  {"ids": ids})}
    out = []
    for cid in ids:
        s = raw[cid]
        s["faith"] = faith.get(cid)
        s["titled"] = cid in titled
        out.append(s)
    return out


def _structure_sig(conn, settlement_ids):
    """How many structures stand in these settlements: a town materialising
    changes it, and with it who lives there."""
    if not settlement_ids:
        return 0
    r = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                    "WHERE s.id IN $s AND b.type = 'Structure' RETURN count(b)",
              {"s": sorted(settlement_ids)})
    return r[0][0] if r else 0


def _main_faith(conn, location_id):
    try:
        from db import religion
        return religion.county_faith(conn, location_id)
    except Exception:
        return None


def _is_market(settlement_id, day):
    try:
        from db.schedule_model import _is_market_day
        return bool(_is_market_day(settlement_id, day))
    except Exception:
        return False


def _is_fair(conn, settlement_id, day):
    """A day of the town's yearly fair counts as a market day for its taverns (fuller houses,
    more performers): db/town_fair.py."""
    try:
        from db import town_fair
        return town_fair.fair_on(conn, settlement_id, day)
    except Exception:
        return False


def _clip_to_office(soul, hab, day, min_stay=MIN_STAY):
    """THE TAVERN DURING A RITE (WP-H review): a soul does not sit in the taproom inside her own
    faith's open office window (the gathering at the church door, the office, the after-talk).
    A habit whose span is clear of the window, or a soul with no day today (the six days in
    seven, a secret office, a faith with no weekly slot), comes back untouched: no draw is taken
    here, so every other answer is the old one. A span that overlaps is cut to the part before
    the gathering, else the part after the after-talk (each must hold `min_stay`), else dropped.
    Applied where the habit is built, so the schedule's cup, the tick's seat and the thin
    townsfolk's placement all read the one clipped answer."""
    try:
        from db import holy_day
        d = holy_day.day_of(soul.get("faith"), day)
        if not d or d["secret"] or (d.get("feast") or {}).get("secular"):
            return hab
        span = holy_day.clip_span(d, hab["arrive"], hab["leave"], min_stay)
    except Exception:
        return hab
    if span is None:
        return None
    if span == (hab["arrive"], hab["leave"]):
        return hab
    out = dict(hab)
    out["arrive"], out["leave"] = int(span[0]), int(span[1])
    return out


def _compute_group(conn, group, settlement_ids, day, staff_homes, *,
                   divert=frozenset(), only_shared=frozenset(), meal="evening"):
    """Tonight (or noon, when `meal="noon"`) for a group of venues sharing one
    population (a town's taverns, or one county inn and its catchment): each
    goer's tavern is keyed per day among the group, then each venue seats its
    own.

    THE KING'S ROAD DRAW, one keyed answer read from both ends (goes_to_inn):
    `divert` names the settlements (a tavern-keeping town's own group) whose
    goers who take the road are NOT counted here — the inn counts them;
    `only_shared` names the settlements (a county inn's group) counted ONLY
    for the goers who take the road. A tavernless catchment settlement is in
    neither set: all its goers count at the inn."""
    if meal not in ("evening", "noon"):
        raise ValueError(f"unknown meal: {meal!r}")
    is_noon = meal == "noon"
    habit_fn = noon_habit if is_noon else tavern_habit
    min_stay = NOON_STAY_LO if is_noon else MIN_STAY
    souls = _souls_of(conn, settlement_ids)
    wp_map = _wp.bulk_workplaces(conn, [s["id"] for s in souls]) if (_wp is not None and souls) else {}
    ordn = _ord(day)
    goers = {v["sid"]: {} for v in group}
    markets = {sid: _is_market(sid, day) or _is_fair(conn, sid, day) for sid in settlement_ids}
    for s in souls:
        s["age"] = _age_on(s["dob"], day)
        s["staff"] = s["home"] in staff_homes or wp_map.get(s["id"]) in staff_homes
        hab = habit_fn(s, day, market_day=markets.get(s["settlement"], False))
        if not hab:
            continue
        hab = _clip_to_office(s, hab, day, min_stay=min_stay)
        if not hab:
            continue
        if s["settlement"] in divert and goes_to_inn(s["id"], day):
            continue
        if s["settlement"] in only_shared and not goes_to_inn(s["id"], day):
            continue
        v = group[_crc(f"tavernpick|{s['id']}|{ordn}") % len(group)] if len(group) > 1 else group[0]
        goers[v["sid"]][s["id"]] = {"arrive": hab["arrive"], "leave": hab["leave"],
                                    "home": s["home"], "settlement": s["settlement"],
                                    "thin": s["thin"], "taproom": v["taproom"],
                                    "venue": v["sid"]}
    out = {}
    for v in group:
        seats = max(0, min(v["seats"], _room_cap() - STAFF_RESERVE))
        patrons = seat_patrons(goers[v["sid"]], seats)
        if is_noon:
            perf = None
        else:
            place = v["parent"] if v["ptype"] in SETTLEMENT_TYPES else None
            market = (_is_market(place, day) or _is_fair(conn, place, day)) if place else False
            faith = _main_faith(conn, v["parent"] or v["sid"])
            perf = pick_performer(v["sid"], day, patrons, v["performer_p"],
                                  market_day=market, feast=_feast_today(faith, day))
        out[v["sid"]] = {"venue": v["sid"], "taproom": v["taproom"],
                         "patrons": patrons, "performer": perf}
    return out


def _room_cap():
    try:
        from tick_engine import ROOM_CAP
        return int(ROOM_CAP)
    except Exception:
        return 20


def _cache_key(venue_sid, ordn, meal):
    return (venue_sid, ordn) if meal == "evening" else (venue_sid, ordn, meal)


def tonight_for_venue(conn, venue_sid, day, meal="evening"):
    """{"venue", "taproom", "patrons": {cid: {arrive, leave, home, settlement,
    thin, taproom, venue}}, "performer": {cid, instrument, start, end} | None}
    for this drinking house on this date in `meal` ("evening" | "noon"), or
    None when it is no venue."""
    import time
    if meal not in ("evening", "noon"):
        raise ValueError(f"unknown meal: {meal!r}")
    day = _as_date(day)
    if day is None:
        return None
    ordn = _ord(day)
    key = _cache_key(venue_sid, ordn, meal)
    hit = _TONIGHT.get(key)
    now = time.monotonic()
    if hit is not None and now - hit["checked"] < _RECHECK_S:
        return hit
    wv = world_venues(conn)
    v = wv["by_sid"].get(venue_sid)
    if v is None:
        return None
    divert, only_shared = frozenset(), frozenset()
    if v["county_inn"]:
        group = [v]
        free = catchment(conn, venue_sid)
        shared = sharers(conn, venue_sid)
        settlements = sorted(set(free) | set(shared))
        only_shared = frozenset(shared)
    elif v["ptype"] in SETTLEMENT_TYPES:
        group = list(wv["by_settlement"].get(v["parent"]) or [v])
        settlements = [v["parent"]]
        if _share_inn(wv, _points(conn), v["parent"]) is not None:
            divert = frozenset(settlements)
    else:
        # A tavern inside a castle's walls: nobody's evening walk, yet.
        return {"venue": venue_sid, "taproom": v["taproom"], "patrons": {},
                "performer": None, "checked": now}
    sig = (wv["sig"], _structure_sig(conn, settlements), tuple(settlements))
    if hit is not None and hit["sig"] == sig:
        for g in group:
            t = _TONIGHT.get(_cache_key(g["sid"], ordn, meal))
            if t is not None:
                t["checked"] = now
        return hit
    staff_homes = set(wv["by_sid"])
    res = _compute_group(conn, group, settlements, day, staff_homes,
                         divert=divert, only_shared=only_shared, meal=meal)
    # Keep tonight and yesterday only.
    for k in [k for k in _TONIGHT if k[1] < ordn - 1]:
        _TONIGHT.pop(k, None)
    for sid, t in res.items():
        t["sig"] = sig
        t["checked"] = now
        _TONIGHT[_cache_key(sid, ordn, meal)] = t
    return _TONIGHT[key]


def tonight_for_settlement(conn, settlement_id, day, meal="evening"):
    """{cid: patron entry} for everyone of this settlement at the tavern in
    `meal` ("evening" | "noon"), whichever house they keyed (its own, or the
    county inn they walk to) — the tick's one lookup."""
    out = {}
    for v in walk_venues(conn, settlement_id):
        t = tonight_for_venue(conn, v["sid"], day, meal=meal)
        for cid, e in ((t or {}).get("patrons") or {}).items():
            if e.get("settlement") == settlement_id:
                out[cid] = e
    return out


def in_window(entry, minute_of_day):
    return bool(entry) and entry["arrive"] <= int(minute_of_day) < entry["leave"]


_UNREAD = object()


def _entry_of(meal, conn, cid, home, day, ctx, settlement):
    """(venue row, patron entry) for this soul in `meal` today, whatever the minute; None when she
    keeps no such custom in her settlement's drinking houses."""
    if not home:
        return None
    day = _as_date(day)
    if day is None:
        return None
    if settlement is _UNREAD:
        if ctx is not None:
            settlement = ctx.settlement_of(home)
        else:
            from db.schedule_model import _settlement_of
            settlement = _settlement_of(conn, home)
    if not settlement or settlement.get("type") not in SETTLEMENT_TYPES:
        return None
    for v in walk_venues(conn, settlement["id"]):
        t = tonight_for_venue(conn, v["sid"], day, meal=meal)
        e = ((t or {}).get("patrons") or {}).get(cid)
        if e:
            return v, e
    return None


def _node_of(v):
    return {"id": v["sid"], "name": v["name"], "type": "Structure", "x": v["x"], "y": v["y"]}


def evening_cup(conn, cid, home, day, minute_of_day, ctx=None, settlement=_UNREAD):
    """resolve_schedule's evening cup: the venue node dict ({id, name, type,
    x, y}) this soul is drinking at this minute, or None. The same keyed
    answer the tick places them by. `settlement` (the node dict around
    `home`) saves the walk when the caller already made it."""
    arr_lo = evening_arrival_bounds(day)[0] if day is not None else ARRIVE_LO
    if day is None or not (arr_lo <= int(minute_of_day) < LATEST_LEAVE) or not home:
        return None
    got = _entry_of("evening", conn, cid, home, day, ctx, settlement)
    if got and in_window(got[1], minute_of_day):
        return _node_of(got[0])
    return None


def noon_dinner(conn, cid, home, day, minute_of_day, ctx=None, settlement=_UNREAD):
    """resolve_schedule's dinner at the tavern (the noon custom, 12:00-14:30), as
    (node dict | None, keeps_it): the venue node when she is AT TABLE there this minute; None
    with True when she keeps the custom today but is not in her window (her dinner is the
    tavern's, so the staggered dinner at home is not hers today); (None, False) when she keeps
    none. The SAME keyed answer the tick places them by (tonight_for_venue meal="noon"), so the
    schedule, the street seeding, the room roster and the tick cannot disagree about who is at
    table."""
    if day is None or not home:
        return None, False
    got = _entry_of("noon", conn, cid, home, day, ctx, settlement)
    if not got:
        return None, False
    if in_window(got[1], minute_of_day):
        return _node_of(got[0]), True
    return None, True


# ---------------------------------------------------------------------------
# Placement — the live position map only
# ---------------------------------------------------------------------------

def _get_conn(conn=None):
    if conn is not None:
        return conn
    try:
        import world_manager
        if callable(world_manager.get_handles):
            return world_manager.get_handles()[1]
    except Exception:
        pass
    return None


# cid -> {"room": taproom, "prior": the room they stood in before (or None),
#         "until": absolute minute they leave}. Live-only, like the map itself.
_PLACED = {}


def patron_in(cid, room_id):
    """Is this soul a patron this module seated in `room_id`? Memory only —
    masked_presence asks it for every placeholder in the room."""
    rec = _PLACED.get(cid)
    return bool(rec) and rec.get("room") == room_id


def place_patron(cid, entry, locations, now_abs, minute_of_day, conn=None):
    """Seat one patron (an extra: thin, or living outside the bubble's own
    resident loop) for the rest of their span. Returns 1 if they moved."""
    room = entry["taproom"]
    if locations.get(cid) == room:
        rec = _PLACED.get(cid)
        if rec:
            rec["until"] = now_abs + (entry["leave"] - int(minute_of_day))
        return 0
    rec = _PLACED.get(cid)
    prior = rec["prior"] if rec else locations.get(cid)
    conn = _get_conn(conn)
    if conn is None:
        _PLACED[cid] = {"room": room, "prior": prior,
                        "until": now_abs + (entry["leave"] - int(minute_of_day))}
        locations[cid] = room
        return 1
    from db import idle_engine
    fort_id = idle_engine.fort_of_room(conn, room)
    # The one door (walk-only epic): patrons walk in from the threshold room
    # when on-stage, or are placed door-checked when off-stage.
    res = idle_engine.send_to(
        conn, fort_id, cid, "", room, "the taproom", locations, now_abs,
        why="venue_patron")
    if res in ("placed", "walk"):
        _PLACED[cid] = {"room": room, "prior": prior,
                        "until": now_abs + (entry["leave"] - int(minute_of_day))}
        return 1 if res == "placed" else 0
    if res == "already":
        rec = _PLACED.get(cid)
        if rec:
            rec["until"] = now_abs + (entry["leave"] - int(minute_of_day))
        else:
            _PLACED[cid] = {"room": room, "prior": prior,
                            "until": now_abs + (entry["leave"] - int(minute_of_day))}
        return 0
    return 0


def sweep(locations, now_abs, held=(), conn=None):
    """Send home every patron whose evening is over: back where they stood
    before, or off the map if they stood nowhere. Only a soul STILL in the
    taproom we put them in is touched — one who walked off since is somebody
    else's business. Absolute minutes, so a night slept through still ends
    the evening. Memory only."""
    moved = 0
    conn = _get_conn(conn)
    for cid in list(_PLACED):
        rec = _PLACED[cid]
        if rec["until"] > now_abs:
            continue
        if cid in held:
            continue
        if locations.get(cid) != rec["room"]:
            _PLACED.pop(cid, None)
            continue
        target = rec["prior"] if (rec["prior"] and rec["prior"] != rec["room"]) else None
        if conn is None:
            _PLACED.pop(cid, None)
            if target:
                locations[cid] = target
            else:
                locations.pop(cid, None)
            moved += 1
            continue
        from db import idle_engine
        fort_id = idle_engine.fort_of_room(conn, rec["room"])
        # The one door (walk-only epic): patrons walk out towards the threshold
        # room when on-stage, or are placed door-checked when off-stage.
        res = idle_engine.send_to(
            conn, fort_id, cid, "", target, "",
            locations, now_abs, why="patron_departure")
        if res in ("placed", "already"):
            _PLACED.pop(cid, None)
            if not target:
                idle_engine._pop_room(conn, locations, cid)
            if res == "placed":
                moved += 1
        elif res == "walk":
            # The soul is walking out toward the threshold room; the goto lane
            # owns their feet now. Clean up the patron record.
            _PLACED.pop(cid, None)
        elif res == "held":
            # The way out is barred or unreachable; the soul stays where they are
            # and remains in _PLACED to retry departure next sweep.
            pass
    return moved


def noon_by_schedule(conn, patrons, day, minute_of_day, *, ctx=None):
    """THE NOON CUSTOM FOLLOWS THE SCHEDULE (late review 11-12; tick_engine's resident loop gates its
    noon seat the same way): of a town's NOON patrons, keep only those whose own resolve_schedule
    answer puts them at the tavern now - not the soul a rite, the stocks, a manor court, the
    square's post or the guild bench holds. A patron not in her window is left to the caller
    (place_extras places only the in-window). -> the kept dict."""
    day = _as_date(day)
    out = {}
    for cid, e in patrons.items():
        if not e or not in_window(e, minute_of_day):
            out[cid] = e
            continue
        try:
            from db.schedule_model import resolve_schedule
            sc = (resolve_schedule(conn, cid, ctx=ctx) if ctx is not None
                  else resolve_schedule(conn, cid)) or {}
            if (sc.get("node") or {}).get("id") == e.get("venue"):
                out[cid] = e
        except Exception:
            out[cid] = e                # unread: the old behaviour, never a lost patron
    return out


def noon_post_holds(conn, cid, day, minute_of_day):
    """True when a POST of the day holds this soul at noon (the same posts resolve_schedule returns
    ahead of the noon custom: the stocks / lash, a rite of the town, the manor court, the square's
    post, the guild bench). The county inn's catchment patrons are never in a settlement tavern's roll,
    so their schedule can never name the inn: a county inn asks only whether a post holds them."""
    day = _as_date(day)
    if day is None or not cid:
        return False
    try:
        from db import schedule_model as sm
        mins = int(minute_of_day)
        if sm._public_justice_held(conn, cid, day, mins, None):
            return True
        from db import town_rites
        if town_rites.schedule_for(conn, cid, day, mins):
            return True
        home = sm._home_of(conn, cid)
        settlement = sm._settlement_of(conn, home) if home else None
        if not settlement:
            return False
        if settlement.get("type") == "Village":
            from db import village_life
            if village_life.schedule_for(conn, cid, settlement, day, mins):
                return True
        from db import town_fair
        if town_fair.square_post(conn, settlement["id"], cid, day, mins):
            return True
        if settlement.get("type") == "Settlement":
            from db import city_life
            if city_life.guild_post(conn, settlement["id"], cid, day, mins):
                return True
    except Exception:
        return False
    return False


def place_extras(tonight, skip, locations, now_abs, minute_of_day, conn=None):
    """Seat tonight's patrons who are in their window and not `skip`ped.
    The out-of-window half is sweep()'s."""
    moved = 0
    for cid in sorted(tonight):
        if cid in skip:
            continue
        e = tonight[cid]
        if in_window(e, minute_of_day):
            moved += place_patron(cid, e, locations, now_abs, minute_of_day, conn=conn)
    return moved


# ---------------------------------------------------------------------------
# The venue bubble (a county inn the player stands in)
# ---------------------------------------------------------------------------

_HOUSE = {}   # structure_id -> {"rooms": [(id, name)], "staff": [...], "day": ordinal}


def player_venue(conn, player_room):
    """The venue Structure around the player's room, or None. Only asked when
    the player stands in no settlement/fort bubble (tick_engine), so a hit is
    a county inn (or an old world's parentless one)."""
    if not player_room:
        return None
    rows = _rows(conn, "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                       "WHERE b.type = 'Structure' AND r.type = 'Room' "
                       "RETURN b.id ORDER BY b.id", {"r": player_room})
    if not rows:
        return None
    sid = rows[0][0]
    return sid if sid in world_venues(conn)["by_sid"] else None


def _house(conn, structure_id, day):
    h = _HOUSE.get(structure_id)
    if h is not None and h["day"] == _ord(day):
        return h
    rooms = [(r[0], r[1]) for r in _rows(
        conn, "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"b": structure_id})]
    staff = []
    beds = {}
    srows = []
    seen = set()
    if _wp is not None:
        wids = [w["id"] for w in _wp.workers_at(conn, structure_id)]
        if wids:
            for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                 "AND coalesce(c.is_dead, false) = false "
                                 "RETURN c.id, c.dob, c.roles ORDER BY c.id", {"ids": wids}):
                srows.append(r)
                seen.add(r[0])
    for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                         "WHERE coalesce(c.is_dead, false) = false "
                         "RETURN c.id, c.dob, c.roles ORDER BY c.id", {"b": structure_id}):
        if r[0] not in seen:
            srows.append(r)
            seen.add(r[0])
    ids = [r[0] for r in srows]
    if ids:
        for cid, rid in _rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                                    "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id",
                              {"ids": ids}):
            beds.setdefault(cid, rid)
    from db.ages import is_infant
    for cid, dob, roles in srows:
        if is_infant(_age_on(dob, day)):
            continue  # a babe goes where she is carried (presence_seed)
        if "Player" in (roles or []):
            continue
        staff.append({"cid": cid, "bed": beds.get(cid)})
    h = {"rooms": rooms, "staff": staff, "day": _ord(day)}
    _HOUSE[structure_id] = h
    return h


def venue_pass(conn, structure_id, day, minute_of_day, locations, events, *,
               now_abs, held=(), player_id=None):
    """One step of a county inn's bubble, positions only (the town pattern):
    the house's people at their stations by the hour, tonight's patrons in and
    out by their keyed minutes. No pump, no league, no LLM — those assume a
    fort roster and drop strangers (df415cf). Returns how many moved."""
    import world_clock
    day = _as_date(day)
    if day is None:
        return 0
    mod = int(minute_of_day) % 1440
    meal = "noon" if NOON_ARRIVE_LO <= mod <= NOON_LATEST_LEAVE else "evening"
    t = tonight_for_venue(conn, structure_id, day, meal=meal) or {}
    patrons = t.get("patrons") or {}
    taproom = t.get("taproom")
    house = _house(conn, structure_id, day)
    rooms = house["rooms"]
    by_name = {}
    for rid, name in rooms:
        by_name.setdefault(name, rid)
    kitchen = by_name.get("Kitchen") or by_name.get("Kitchen & Storeroom")
    skip = set(held)
    if player_id:
        skip.add(player_id)
    moved = 0

    # A soul a post of the day holds (a rite, the stocks, the manor court, the square, the guild
    # bench) is not at the roadside inn's noon table (late review 11-12).
    if meal == "noon":
        patrons = {c: e for c, e in patrons.items()
                   if not (in_window(e, minute_of_day) and noon_post_holds(conn, c, day, minute_of_day))}
    # Tonight's patrons first, so the house knows whether anyone is drinking.
    moved += place_extras(patrons, skip | {s["cid"] for s in house["staff"]},
                          locations, now_abs, minute_of_day, conn=conn)
    drinking = any(in_window(e, minute_of_day) for e in patrons.values())

    hour = (int(minute_of_day) // 60) % 24
    night = world_clock.household_night_hour(day, hour)
    open_house = (not night) or drinking
    for i, s in enumerate(house["staff"]):
        cid = s["cid"]
        if cid in skip:
            continue
        if open_house and taproom:
            target = taproom if (i == 0 or not kitchen) else kitchen
        else:
            target = s["bed"] or by_name.get("Keeper's Chamber") or (rooms[0][0] if rooms else None)
        if target and locations.get(cid) != target:
            from db import idle_engine
            fort_id = idle_engine.fort_of_room(conn, target)
            res = idle_engine.send_to(
                conn, fort_id, cid, "", target, "",
                locations, now_abs, why="venue_staff_rota")
            if res == "placed":
                moved += 1
    return moved


# ---------------------------------------------------------------------------
# /api/room: who is playing in this room
# ---------------------------------------------------------------------------

def room_performer(conn, room_id, locations, *, seat=False):
    """{cid, instrument} for the soul performing in `room_id` right now, or
    None. A venue's performer of the night while they are in the taproom and
    inside their set; or a castle's household musician at the strings in the
    room his day puts him in (instrument keyed per soul). With `seat`, a venue
    performer not already on a Stage Stool is booked onto one through the pose
    book (the ONE writer), for the rest of the set."""
    if not room_id:
        return None
    clock = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not clock:
        return None
    g_date, g_min = clock[0]
    day = _as_date(g_date)
    minute = int(g_min if g_min is not None else 480) % 1440
    if day is None:
        return None
    here = [cid for cid, rm in list(locations.items()) if rm == room_id]
    if not here:
        return None
    rrow = _rows(conn, "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                       "RETURN r.name, b.id ORDER BY b.id", {"r": room_id})
    if rrow and rrow[0][0] == TAPROOM:
        t = tonight_for_venue(conn, rrow[0][1], day)
        perf = (t or {}).get("performer")
        if perf and perf["cid"] in here and perf["start"] <= minute < perf["end"]:
            if seat:
                _seat_on_stool(conn, perf["cid"], room_id, day, minute, perf["end"])
            return {"cid": perf["cid"], "instrument": perf["instrument"]}
    # The castle's own musician (schedule_model CASTLE_DAY "musician").
    try:
        from db.household_generator import role_key_of
        from db.schedule_model import castle_activity, CASTLE_DAY
    except Exception:
        return None
    _s, _e, room_role, act_word = CASTLE_DAY.get("musician", (0, 0, None, None))
    for cid, roles in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                  "AND coalesce(c.is_dead, false) = false "
                                  "RETURN c.id, c.roles ORDER BY c.id", {"ids": here}):
        if role_key_of(roles or []) != "musician":
            continue
        try:
            target, act = castle_activity("musician", cid, str(day), (minute // 60) % 24)
        except Exception:
            continue
        if target == room_role and act == act_word:
            return {"cid": cid, "instrument": instrument_for(cid)}
    return None


def _seat_on_stool(conn, cid, room_id, day, minute, end_minute):
    try:
        from db import pose_book
        from db import drama_engine
        now_abs = drama_engine.abs_of(day, minute)
        rec = pose_book.get(conn, cid, now_abs, room_id=room_id)
        if rec and rec.get("room") == room_id and "Stage Stool" in str(rec.get("name") or ""):
            return
        import act_engine
        assets = act_engine.affordances_for(conn, room_id)["assets"]
        stools = sorted((a for a in assets if a.get("name") == "Stage Stool"),
                        key=lambda a: str(a.get("id")))
        for a in stools:
            r = pose_book.claim(conn, cid, room_id, a, None, now_abs,
                                minutes=max(1, int(end_minute) - int(minute)),
                                src="assigned", assets=assets)
            if r.get("ok"):
                return
    except Exception as exc:
        print(f"[venue] stage stool skipped: {exc}")
