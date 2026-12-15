"""town_fair.py - the feast, the fair and the market day of a town, made visible
(Living Towns, night run 2026-11-12, plan section 9).

"festivals (feasts) do not change what folk do" was the open item. This module owns the RULES; the
schedule (schedule_model), the street (street_crowd, move_engine.seed_street, world_api.life), the
Market's counter (trade_engine), the tavern (venue_life) and the calendar (calendar_view) read them.
Nothing here keeps a table of its own: every answer is a keyed function of (town, date) - the same on
every tick, surface and restart - memoised per (town, day) only to spare the queries.

A FEAST OF THE TOWN'S FAITH (the place's faith rule, holy_day.place_faith): the town keeps it as a
holiday. The office as on a day of rest, then the PROCESSION (holy_day.ACT_PROCESSION: the faithful
walk from their house of worship to the square for an hour; the street places them along the road
route, street_crowd.StreetPlan.procession_point), then in the afternoon AN ALE ON THE GREEN
(ACT_GREEN: a share of the town stands in the square from 14:00 to 17:00, the taverns are fuller by
venue_life's own feast multiplier). The street budget is a quarter larger.

THE FAIR, once a year for a town that holds the FAIR CHARTER (db/town_liberties.py: a Town or a City
by old custom, a village only if the lord has granted it one): three days in summer, the first a hash of the town's id (fair_dates). The street budget is raised to FAIR_BOOST
(no ceiling: the town's own people bound it), the market-day extra at the Market's counter is doubled, taverns count the
fair as a market day, and the square holds:
  - STRANGERS: thin souls of the county's OTHER places, drawn to the square 09:00-18:00 by the same
    seeding the town's own people take (move_engine._seed_town_street), their day "Visiting the
    fair" (VISITING below is the one place that says so; resolve_schedule asks it first, so the
    street sweep does not send them home before closing),
  - PERFORMERS: a musician or a juggler at the green, picked by the tavern's own performer picker
    (venue_life.pick_performer, with a daytime window) from the town's people; three at the fair, one
    on a market day or a feast at most,
  - A CONTEST-KEEPER: the richest ordinary soul of the town, if his purse can stand a stake, keeps the
    contests at the green. There is NO contest system here: the keeper is a soul with a purse, the
    lord's "arm-wrestle" chip and the keeper's own arm_wrestle act (deed_menu) are the existing offer
    machinery with its existing stakes (loser pays winner, both purses must cover it). The purse is
    the keeper's own coin: nothing is minted or burnt.
A MARKET DAY gets one performer at most (p 0.75) and the warden "Overseeing the market" it already had.

Memoised per (town, ordinal); `reset_memo` is called with holy_day.reset_memo on a world switch.
"""
import datetime
import zlib

FAIR_DAYS = 3
FAIR_EARLIEST = (6, 10)            # (month, day) the earliest a fair can open
FAIR_SPREAD_DAYS = 56              # ... up to this many days later (to the first days of August)
FAIR_OPEN_MIN = 9 * 60
FAIR_CLOSE_MIN = 18 * 60
GREEN_FROM_HOUR, GREEN_TO_HOUR = 14, 17      # the ale on the green
SQUARE_FROM_MIN, SQUARE_TO_MIN = 10 * 60, 16 * 60   # performers and the contest-keeper

FEAST_BOOST = 1.25                 # the street budget on a feast day
FAIR_BOOST = 1.75                  # ... and on a day of the fair
STRANGER_SHARE = 0.35              # at most this share of the fair's street budget is visitors
STRANGERS_MAX = 40                 # ... and the day's roll of them never longer than this
# THE VILLAGE FOLK COME IN TO MARKET (review 2026-11-12): on a town's plain weekly market day the
# county's other places send their thin folk to the square (the cutpurse's strangers), in the
# market's own hours; fewer than the fair draws. The pool is the real villages, no number but the
# street's own budget share.
MARKET_STRANGER_SHARE = 0.2
MARKET_STRANGERS_MAX = 14
MARKET_VISIT_OPEN = 10 * 60
MARKET_VISIT_CLOSE = 15 * 60 + 30  # schedule_model.MARKET_CLOSE_MIN

GREEN_P_FEAST = 0.45               # the share of the town (by a stable die) at the green on a feast
GREEN_P_FAIR = 0.5
PERFORMERS_FAIR = 3
KEEPER_PURSE_MIN = 240             # pence a soul must hold to keep the contests (one pound)

ACT_GREEN = "At the ale on the green"
ACT_FAIR = "Visiting the fair"
ACT_MARKET_VISIT = "Come in to market"
ACT_KEEPER = "Keeping the contests at the green"
ACT_CRIER = "Calling the market"
_SQUARE_TAIL = " in the square"
ACT_JUGGLE = "Juggling" + _SQUARE_TAIL
ACT_PLAY = "Playing the {} in the square"      # a venue_life.INSTRUMENTS name

PROCESSION_ACTS = ("In the procession", "Leading the procession")
ACT_LEADING = "Leading the procession"

_MEMO_MAX = 600
_KIND_OF = {}          # sid -> "Village" | "Town" | "City" | None (a chartered town has a kind)
_DAY = {}              # (sid, ordinal) -> {"fair": idx | None, "feast": day_of | None, "market": bool}
_CAST = {}             # (sid, ordinal) -> {"performers": [...], "keeper": {...} | None}
_VISITORS = {}         # (sid, ordinal) -> [cid, ...]
_NODE = {}             # sid -> the settlement node dict
VISITING = {}          # cid -> {"sid", "ord", "node"}  who is at a town's fair from elsewhere


def reset_memo():
    for d in (_KIND_OF, _DAY, _CAST, _VISITORS, _NODE, VISITING):
        d.clear()


def _trim(d):
    if len(d) > _MEMO_MAX:
        d.clear()


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _h(s):
    return zlib.crc32(s.encode())


def _h01(s):
    return (_h(s) % 100_000) / 100_000.0


def _ord(day):
    try:
        return day.toordinal()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# what kind of a place, and what kind of a day
# ---------------------------------------------------------------------------

def chartered_kind(conn, sid):
    """'Town' | 'City' for a chartered settlement (the place that has a fair), else None (a village,
    a castle, an unknown id). Static per world: memoised."""
    if sid in _KIND_OF:
        return _KIND_OF[sid]
    kind = None
    try:
        from db import street_crowd as sc
        if sc.node_type(conn, sid) == "Settlement":
            k = sc.place_kind(conn, sid)
            kind = k if k in ("Town", "City") else None
    except Exception:
        kind = None
    _trim(_KIND_OF)
    _KIND_OF[sid] = kind
    return kind


def fair_start(sid, year):
    """The first day of the town's fair in `year`: a stable hash of the town's id, a day in the
    stretch from the 10th of June to the early days of August. Pure."""
    base = datetime.date(int(year), FAIR_EARLIEST[0], FAIR_EARLIEST[1])
    return base + datetime.timedelta(days=_h(f"fair|{sid}") % FAIR_SPREAD_DAYS)


def fair_held(conn, sid):
    """Does the place hold the FAIR CHARTER (db/town_liberties.py)? An undealt place keeps the old
    rule (a Town or a City has one, a village none); a dealt one holds it only if chartered - a
    village may be granted one."""
    from db import town_liberties
    town_liberties.ensure_synced(conn)
    return town_liberties.held(conn, sid, "fair")


def fair_dates(conn, sid, year):
    """[date] x FAIR_DAYS of the town's fair in `year`, [] for a place that has none."""
    if not fair_held(conn, sid):
        return []
    s = fair_start(sid, year)
    return [s + datetime.timedelta(days=i) for i in range(FAIR_DAYS)]


def fair_index(conn, sid, g_date):
    """0..FAIR_DAYS-1 when `g_date` is a day of the town's fair, else None."""
    if g_date is None or not sid:
        return None
    try:
        d = (g_date - fair_start(sid, g_date.year)).days
    except Exception:
        return None
    if not (0 <= d < FAIR_DAYS) or not fair_held(conn, sid):
        return None
    return d


def fair_on(conn, sid, g_date):
    return fair_index(conn, sid, g_date) is not None


def green_bounds(g_date, cid=None):
    """(start_min, end_min) for ale on the green, clamped ahead of winter dusk
    with per-soul arrival/departure jitter so crowds filter out naturally."""
    import world_clock
    dusk = int(world_clock.sun_times(g_date)["civil_dusk"])
    lo = GREEN_FROM_HOUR * 60
    hi = min(GREEN_TO_HOUR * 60, dusk - 10)
    if cid:
        dk = str(g_date or "")
        lo += world_clock.phase_jitter(cid, dk, "green_in", -15, 15)
        hi += world_clock.phase_jitter(cid, dk, "green_out", -25, 5)
    return lo, max(lo + 30, hi)


def fair_open(conn, sid, g_date, minute, cid=None):
    """Is the town's fair open (seasonal daylight fair hours) at this minute?"""
    if not fair_on(conn, sid, g_date):
        return False
    import world_clock
    op, cl = world_clock.market_hours(g_date, is_fair=True)
    lo = max(op, FAIR_OPEN_MIN)
    hi = cl
    if cid:
        dk = str(g_date or "")
        lo += world_clock.phase_jitter(cid, dk, "fair_in", -15, 20)
        hi += world_clock.phase_jitter(cid, dk, "fair_out", -20, 10)
    return lo <= int(minute) % 1440 < hi


def market_visit_open(conn, sid, g_date, minute, cid=None):
    """Is it a plain market day (no fair) with village folk in town?"""
    if fair_on(conn, sid, g_date) or not day_kind(conn, sid, g_date)["market"]:
        return False
    import world_clock
    op, cl = world_clock.market_hours(g_date, is_fair=False)
    lo = max(op + 30, MARKET_VISIT_OPEN)
    hi = cl
    if cid:
        dk = str(g_date or "")
        lo += world_clock.phase_jitter(cid, dk, "mv_in", -15, 20)
        hi += world_clock.phase_jitter(cid, dk, "mv_out", -25, 0)
    return lo <= int(minute) % 1440 < hi


def strangers_open(conn, sid, g_date, minute, cid=None):
    """Strangers stand in the square now: the fair is open, or the village folk are in to market."""
    return fair_open(conn, sid, g_date, minute, cid=cid) or market_visit_open(conn, sid, g_date, minute, cid=cid)


def day_kind(conn, sid, g_date):
    """What this date is to the town: {"fair": 0..2 | None, "feast": holy_day.day_of answer of the
    PLACE's faith when it keeps a visible feast today | None, "market": bool}. Memoised per (town,
    date); the cheap gate of every other function here."""
    key = (sid, _ord(g_date))
    got = _DAY.get(key)
    if got is not None:
        return got
    try:
        from db import town_liberties
        town_liberties.ensure_synced(conn)      # the charters: _is_market_day asks them (no conn there)
    except Exception:
        pass
    feast = None
    market = False
    try:
        from db import holy_day
        from db.schedule_model import _is_market_day
        market = bool(_is_market_day(sid, g_date))
        if holy_day.any_day_on(g_date):
            # the cheap date test first: only a date some faith feasts on (or New Year) pays the county-faith read
            from db import religion_calendar
            ny = holy_day.is_new_year(g_date)
            if ny or religion_calendar.feasts_on(g_date):
                rid = holy_day.place_faith(conn, sid)
                d = holy_day.day_of(rid, g_date)
                if d and d.get("feast") and not d["secret"]:
                    feast = d
                elif ny:
                    feast = holy_day.day_of(None, g_date)
    except Exception:
        feast, market = None, bool(market)
    out = {"fair": fair_index(conn, sid, g_date), "feast": feast, "market": market}
    _trim(_DAY)
    _DAY[key] = out
    return out


def procession_span(day):
    """(start, end) minutes of the day of a feast's procession for a holy_day.day_of feast answer.
    None for a secular feast."""
    if not day or (day.get("feast") or {}).get("secular") or day.get("hour") is None:
        return None
    from db import holy_day
    start = day["hour"] * 60 + holy_day.OFFICE_MIN
    return start, start + holy_day.PROCESSION_MIN


def budget_boost(conn, sid, g_date):
    """(factor, ceiling) the fair or the feast gives the street budget beyond the market day's (the
    ceiling is always None since the two-layer crowd, Towns M1: the street budget has none);
    (1.0, None) on an ordinary day."""
    dk = day_kind(conn, sid, g_date)
    if dk["fair"] is not None:
        return FAIR_BOOST, None
    if dk["feast"]:
        return FEAST_BOOST, None
    return 1.0, None


def green_p(conn, sid, g_date):
    """The share of the town at the green in the afternoon: a feast of the place's faith, or the fair."""
    dk = day_kind(conn, sid, g_date)
    if dk["fair"] is not None:
        return GREEN_P_FAIR
    if dk["feast"]:
        return GREEN_P_FEAST
    return 0.0


# ---------------------------------------------------------------------------
# the square's people: performers and the keeper (residents), strangers (the county's others)
# ---------------------------------------------------------------------------

def _benign(roles, noble):
    """An ordinary townsman or woman: not a noble, not a ruler, councillor, clergyman, reeve, sheriff,
    fighting man, the spymaster's web, nor a merchant staying in the town."""
    if noble:
        return False
    try:
        from db import schedule_model as sm
        from db import outfit_store
        rs = set(roles or [])
        if rs & (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES
                 | {sm.SHERIFF_ROLE_NAME, "Visiting", "Shadow", "Contact"}
                 | set(sm.REEVE_ROLE_NAMES)):
            return False
        if outfit_store.is_martial(list(roles or [])):
            return False
    except Exception:
        return False
    return True


def _adult(dob, g_date):
    try:
        from db.ages import ADULT_AGE
        from db.memory_gen import _age_on
        return dob is not None and _age_on(dob, g_date) >= ADULT_AGE
    except Exception:
        return False


def _residents(conn, sid, g_date):
    """[(cid, gold)] of the town's living adult ordinary people (the street node itself and one
    CONTAINS hop below, as the street's own pool), id order."""
    out = {}
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob, coalesce(c.gold, 0) ORDER BY c.id",
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob, coalesce(c.gold, 0) ORDER BY c.id",
    ):
        for cid, roles, noble, dob, gold in _rows(conn, q, {"sid": sid}):
            if cid in out or not _benign(roles, noble) or not _adult(dob, g_date):
                continue
            out[cid] = int(gold or 0)
    return sorted(out.items())


def cast(conn, sid, g_date):
    """The square's day: {"performers": [{"cid", "activity", "start", "end"}], "keeper": {"cid",
    "purse"} | None}. Empty unless the date is a market day, a feast or a fair day of this town."""
    dk = day_kind(conn, sid, g_date)
    if not (dk["market"] or dk["feast"] or dk["fair"] is not None):
        return _EMPTY
    key = (sid, _ord(g_date))
    got = _CAST.get(key)
    if got is not None:
        return got
    out = {"performers": [], "keeper": None, "criers": []}
    try:
        from db import venue_life
        pool = _residents(conn, sid, g_date)
        n = PERFORMERS_FAIR if dk["fair"] is not None else 1
        base_p = 0.9 if dk["fair"] is not None else 0.5
        patrons = {cid: {"arrive": SQUARE_FROM_MIN, "leave": SQUARE_TO_MIN} for cid, _g in pool}
        for k in range(n):
            pick = venue_life.pick_performer(
                f"{sid}|square{k}", g_date, patrons, base_p,
                market_day=dk["market"] or dk["fair"] is not None, feast=bool(dk["feast"]),
                window=(SQUARE_FROM_MIN, SQUARE_TO_MIN))
            if not pick:
                continue
            patrons.pop(pick["cid"], None)
            juggler = dk["fair"] is not None and _h01(f"juggler|{sid}|{pick['cid']}|{_ord(g_date)}") < 0.4
            act = ACT_JUGGLE if juggler else ACT_PLAY.format(pick["instrument"])
            # the fair's three take the day in turns; a lone performer plays the whole stretch
            start = SQUARE_FROM_MIN + k * 90 if n > 1 else pick["start"]
            end = min(SQUARE_TO_MIN, start + 240) if n > 1 else pick["end"]
            out["performers"].append({"cid": pick["cid"], "activity": act, "start": start, "end": end})
        taken = {p["cid"] for p in out["performers"]}
        if dk["fair"] is not None:
            rich = sorted(((g, cid) for cid, g in pool if g >= KEEPER_PURSE_MIN and cid not in taken),
                          key=lambda t: (-t[0], t[1]))
            if rich:
                out["keeper"] = {"cid": rich[0][1], "purse": rich[0][0]}
                taken.add(rich[0][1])
        if dk["market"] or dk["fair"] is not None:
            n_criers = 2 if dk["fair"] is not None else 1
            free = sorted((cid for cid, _g in pool if cid not in taken),
                          key=lambda c: (_h01(f"crier|{sid}|{c}|{_ord(g_date)}"), c))
            out["criers"] = free[:n_criers]
    except Exception as exc:
        print(f"[town_fair] the square's cast unread for {sid}: {exc}")
    _trim(_CAST)
    _CAST[key] = out
    return out


_EMPTY = {"performers": [], "keeper": None, "criers": []}


def square_post(conn, sid, cid, g_date, minute):
    """The activity of a performer, contest-keeper, or market-day crier at this minute, or None."""
    c = cast(conn, sid, g_date)
    if c is _EMPTY:
        return None
    import world_clock
    m = int(minute) % 1440
    dk = str(g_date or "")
    is_fair = fair_on(conn, sid, g_date)
    op, cl = world_clock.market_hours(g_date, is_fair=is_fair)
    for p in c["performers"]:
        if p["cid"] == cid:
            lo = p["start"] + world_clock.phase_jitter(cid, dk, "sq_in", -10, 10)
            hi = min(p["end"], cl) + world_clock.phase_jitter(cid, dk, "sq_out", -10, 10)
            if lo <= m < hi:
                return p["activity"]
    k = c["keeper"]
    if k and k["cid"] == cid:
        lo = SQUARE_FROM_MIN + world_clock.phase_jitter(cid, dk, "sq_in", -10, 10)
        hi = min(SQUARE_TO_MIN, cl) + world_clock.phase_jitter(cid, dk, "sq_out", -10, 10)
        if lo <= m < hi:
            return ACT_KEEPER
    if cid in (c.get("criers") or ()):
        lo = op + world_clock.phase_jitter(cid, dk, "crier_in", -5, 15)
        hi = cl + world_clock.phase_jitter(cid, dk, "crier_out", -20, 0)
        if lo <= m < hi:
            return ACT_CRIER
    return None


def crier_cids(conn, sid, g_date):
    """The cids of today's market-day / fair-day criers."""
    return set(cast(conn, sid, g_date).get("criers") or ())


def cast_ids(conn, sid, g_date):
    """The cids of today's performers, keeper, and criers: the street seeds them first."""
    c = cast(conn, sid, g_date)
    if c is _EMPTY:
        return set()
    return ({p["cid"] for p in c["performers"]}
            | ({c["keeper"]["cid"]} if c["keeper"] else set())
            | set(c.get("criers") or ()))


def visitors(conn, sid, g_date):
    """The day's roll of STRANGERS for the town's fair (or, on a plain market day, the village folk
    come in to market): thin adult ordinary souls of the county's OTHER places, in a keyed order,
    at most STRANGERS_MAX (MARKET_STRANGERS_MAX). [] on any other day."""
    fair = fair_on(conn, sid, g_date)
    if not fair and not day_kind(conn, sid, g_date)["market"]:
        return []
    key = (sid, _ord(g_date), fair)
    got = _VISITORS.get(key)
    if got is not None:
        return got
    ranked = []
    try:
        county = None
        for cid, ctype in _rows(
                conn, "MATCH (co:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $sid}) "
                      "RETURN co.id, co.type ORDER BY co.id", {"sid": sid}):
            if ctype == "County":
                county = cid
                break
        if county:
            seen = set()
            for cid, roles, noble, dob in _rows(
                    conn,
                    "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(p:LocationNode)"
                    "-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                    "WHERE p.type IN ['Settlement', 'Village', 'Hamlet'] AND p.id <> $sid "
                    "AND b.type = 'Structure' AND coalesce(c.is_placeholder, false) = true "
                    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                    "RETURN c.id, c.roles, coalesce(c.is_noble, false), c.dob ORDER BY c.id LIMIT 3000",
                    {"co": county, "sid": sid}):
                if cid in seen or not _benign(roles, noble) or not _adult(dob, g_date):
                    continue
                seen.add(cid)
                ranked.append((_h(f"{'fairvis' if fair else 'mktvis'}|{sid}|{_ord(g_date)}|{cid}"), cid))
            ranked.sort()
    except Exception as exc:
        print(f"[town_fair] the fair's strangers unread for {sid}: {exc}")
    out = [cid for _k, cid in ranked[:(STRANGERS_MAX if fair else MARKET_STRANGERS_MAX)]]
    _trim(_VISITORS)
    _VISITORS[key] = out
    return out


def stranger_room(conn, sid, g_date, budget):
    """How many strangers the street may carry now: STRANGER_SHARE of the day's budget."""
    share = STRANGER_SHARE if fair_on(conn, sid, g_date) else MARKET_STRANGER_SHARE
    return max(0, int(budget * share))


def node_of(conn, sid):
    """The settlement as a schedule node dict {id, name, type, x, y} (memoised)."""
    got = _NODE.get(sid)
    if got is None:
        rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                     {"id": sid})
        if not rows:
            return None
        r = rows[0]
        got = _NODE[sid] = {"id": r[0], "name": r[1], "type": r[2], "x": r[3], "y": r[4]}
    return got


def note_visiting(conn, cid, sid, g_date):
    """Mark `cid` as a stranger at the fair of town `sid` today (move_engine's seeding)."""
    node = node_of(conn, sid)
    if node is None:
        return False
    _trim(VISITING)
    VISITING[cid] = {"sid": sid, "ord": _ord(g_date), "node": node,
                     "market": not fair_on(conn, sid, g_date)}
    return True


def visiting_now(cid, g_date, minute):
    """resolve_schedule's first question: is this soul a stranger at a fair/market today, within
    seasonal daylight hours (with per-soul filtering jitter)? -> {"activity", "node"} or None."""
    if not VISITING:
        return None
    v = VISITING.get(cid)
    if not v:
        return None
    import world_clock
    is_fair = not v.get("market")
    op, cl = world_clock.market_hours(g_date, is_fair=is_fair)
    dk = str(g_date or "")
    if is_fair:
        lo = max(op, FAIR_OPEN_MIN) + world_clock.phase_jitter(cid, dk, "fair_in", -15, 20)
        hi = cl + world_clock.phase_jitter(cid, dk, "fair_out", -20, 10)
    else:
        lo = max(op + 30, MARKET_VISIT_OPEN) + world_clock.phase_jitter(cid, dk, "mv_in", -15, 20)
        hi = cl + world_clock.phase_jitter(cid, dk, "mv_out", -25, 0)
    if v["ord"] != _ord(g_date) or not (lo <= int(minute) % 1440 < hi):
        VISITING.pop(cid, None)
        return None
    return {"activity": ACT_MARKET_VISIT if v.get("market") else ACT_FAIR, "node": v["node"]}
