"""
city_life.py - A CITY'S LIFE ABOVE A TOWN'S (Living Towns, night run 2026-11-12, plan P8 / section 8:
"the same at both ends of the scale: guilds, cathedral and quarters"; "Guildhall: the masters sit;
craftsmen hired for works; liberties asked").

A CITY is a Settlement whose kind is City (blob.kind, else "City" in an old world's name:
clergy_gen._kind); a Mayor heads it (reeves.style_of). Everything here is DERIVED from the city's own
buildings and people each day - nothing is stamped or stored (the liege law: an office read from the
facts cannot drift from them) - and memoised per (city, day).

1. THE GUILDS. The city's crafts are organised in guilds, one per craft present among its shops
   (GUILDS: the smiths, the bakers, the cloth guild of weavers, tailors, drapers and mercers, ...).
   A guild's MASTER is, by rule, the richest keeper of that craft in the city (a shop's keeper is
   trade_engine._master_of's rule: the lowest-id living soul holding the trade's title in the shop or
   its rooms); a tie is the eldest, then the id; a child never. The masters are NOTABLES of the city
   (reeves.town_notables); the Michaelmas choosing of a MAYOR draws from them FIRST
   (reeve_choosing.candidates). They SIT, one day a week (sitting_weekday: a stable weekday of
   Monday to Thursday that is not the place faith's own weekly day), 14:00-17:00, in the Guildhall
   (else the City Hall; a city with neither has no sitting): schedule_model's commoner branch asks
   guild_post, the activity "Sitting with the guild masters" at the hall's node.
   THE LORD AND THE WORKS: the labour of a work the lord raises in a county with a city is hired of
   the guilds' masters. finance_works._weeks_needed asks works_factor: each BUILDING guild (the
   carpenters and coopers, the masons, the smiths) with a living master in the county's city shortens
   every work by GUILD_WORK_SOONER (the hands are organised and to be had by one word to the master).
   The instalments still go to the county's folk, as before: no coin moves for this.

2. THE CATHEDRAL. Every city has one (settlement_charter). Its office on the day of rest is the
   city's: holy_day.house_of already prefers the Cathedral to the Church for the city's faith (its
   _HOUSE_ORDER). great_church puts the BISHOP there for his weekly office, and every cleric of the
   place's faith at the head of a FEAST's procession, so it sets out from the Cathedral.

3. THE QUARTERS. The layout's districts (Commercial, Temple, Industrial, Port, Residential) are the
   city's quarters, named for the lord (QUARTER_NAMES); a guild stands in the quarter most of its shops
   do (the cached layout's slot for the shop, else the generator's own table, DISTRICT_OF). book_entry
   is the Towns book's line for a city: its quarters, their guilds and masters (a master's name only
   when the lord knows it: the book is not omniscient), the Cathedral and its bishop, and the masters'
   day.

Reads only. No coin moves, nothing is minted, no text a soul speaks is written here.
"""
import datetime
import json
import zlib
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

# --------------------------------------------------------------------------- the guilds
# (key, name, singular noun, the shop subcategories it organises, builds)
# `builds` marks the guilds whose hands raise the lord's works (finance_works).
GUILDS = (
    ("smiths", "Smiths", ("Blacksmith",), True),
    ("woodworkers", "Carpenters and Coopers", ("Carpenter", "Cooper"), True),
    ("masons", "Masons", ("Masonry", "Stonecutter"), True),
    ("bakers", "Bakers", ("Bakery",), False),
    ("brewers", "Brewers", ("Brewery",), False),
    ("cloth", "Clothworkers", ("Weaver", "Tailor", "Draper", "Mercer"), False),
    ("tanners", "Tanners", ("Tanner",), False),
    ("potters", "Potters and Glassblowers", ("Potter", "Glassblower"), False),
    ("goldsmiths", "Goldsmiths", ("Jeweler",), False),
    ("scribes", "Scribes", ("Scribe",), False),
    ("surgeons", "Barber-Surgeons", ("Barber-Surgeon",), False),
    ("apothecaries", "Apothecaries", ("Alchemist",), False),
    ("bowyers", "Bowyers and Fletchers", ("Fletcher",), False),
    ("shipwrights", "Shipwrights", ("Dockyard",), False),
)
GUILD_OF_SUB = {sub: g for g in GUILDS for sub in g[2]}

ACT_SITTING = "Sitting with the guild masters"
SIT_FROM_MIN, SIT_TO_MIN = 14 * 60, 17 * 60
SIT_WEEKDAYS = (0, 1, 2, 3)           # Monday to Thursday: never the weekend, rarely a faith's day
HALL_SUBCATS = ("Guildhall", "City Hall", "Town Hall")      # the first is the masters' own
ADULT_YEARS = 18
GUILD_NOTABLES_MAX = 6                 # masters put among reeves.town_notables (the choosing reads all)
GUILD_WORK_SOONER = 0.05               # each building guild's share off a work's weeks
GUILD_WORK_FLOOR = 0.80                # ... and no more than this much off however many guilds

# the layout districts, named for the lord
QUARTER_ORDER = ("Commercial", "Temple", "Industrial", "Port", "Residential")
QUARTER_NAMES = {
    "Commercial": "the Market Quarter",
    "Temple": "the Temple Quarter",
    "Industrial": "the Craft Quarter",
    "Port": "the Wharf Quarter",
    "Residential": "the Old Streets",
}
# MIRROR of test_tier3_voronoi.DISTRICT_BUILDINGS (the generator's table), for a city whose layout
# is not cached or whose shop has no lot yet: the district a shop kind belongs to
DISTRICT_OF = {
    "Tavern": "Commercial", "Inn": "Commercial", "Bakery": "Commercial", "Jeweler": "Commercial",
    "Tailor": "Commercial", "Draper": "Commercial", "Mercer": "Commercial",
    "Barber-Surgeon": "Commercial", "Bank": "Commercial", "Guildhall": "Commercial",
    "City Hall": "Commercial", "Market": "Commercial",
    "Scribe": "Temple", "Alchemist": "Temple", "Infirmary": "Temple", "Church": "Temple",
    "Cathedral": "Temple", "Chapel": "Temple", "Monastery": "Temple", "Shrine": "Temple",
    "Blacksmith": "Industrial", "Tanner": "Industrial", "Weaver": "Industrial",
    "Cooper": "Industrial", "Carpenter": "Industrial", "Brewery": "Industrial",
    "Potter": "Industrial", "Glassblower": "Industrial", "Fletcher": "Industrial",
    "Masonry": "Industrial", "Stonecutter": "Industrial",
    "Dockyard": "Port",
}

_MEMO_MAX = 400
_KIND = {}              # sid -> bool (a city)
_DAY = {}               # (sid, ordinal) -> {"guilds": [...], "hall": node | None, "masters": [...]}
_SITDAY = {}            # sid -> weekday
_WORKS = {}             # (county id, ordinal) -> (factor, [guild names])
_HOLY = {}              # structure id -> is it a house of worship


def reset_memo():
    for d in (_KIND, _DAY, _SITDAY, _WORKS, _HOLY):
        d.clear()


def forget(sid=None):
    """Drop what is remembered of one city's buildings (None: all): a shop or hall raised after the
    first ask is found (holy_day.forget is called where a town's lots are linked)."""
    if sid is None:
        _DAY.clear()
        _WORKS.clear()
        return
    for k in [k for k in _DAY if k[0] == sid]:
        del _DAY[k]
    _WORKS.clear()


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
    return zlib.crc32(str(s).encode("utf-8")) & 0xFFFFFFFF


def _blob(raw):
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _ord(day):
    if day is None:
        return None
    if isinstance(day, int):
        return day
    try:
        return day.toordinal()
    except Exception:
        return None


def _date(day):
    if isinstance(day, datetime.datetime):
        return day.date()
    if isinstance(day, datetime.date):
        return day
    if isinstance(day, int):
        try:
            return datetime.date.fromordinal(day)
        except Exception:
            return None
    return None


def _today(conn):
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        if rows and rows[0][0]:
            return _date(rows[0][0])
    except Exception:
        pass
    return datetime.date(1066, 1, 1)


def is_city(conn, sid):
    """Is `sid` a City? The rule that styles its head a Mayor (reeves.style_of: a Settlement whose
    blob.kind, else an old world's name, says City: clergy_gen._kind). Static per world: memoised."""
    if not sid:
        return False
    got = _KIND.get(sid)
    if got is None:
        try:
            from db import clergy_gen
            rows = _rows(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.name, s.blob", {"id": sid})
            got = bool(rows) and rows[0][0] == "Settlement" \
                and clergy_gen._kind(rows[0][1], _blob(rows[0][2])) == "City"
        except Exception:
            got = False
        _trim(_KIND)
        _KIND[sid] = got
    return got


# --------------------------------------------------------------------------- the shops and their masters

def _title_of(sub):
    from db.placeholder_generator import OCCUPATIONS
    return OCCUPATIONS.get(sub, ("Keeper", 1))[0].lower()


def _shop_masters(conn, shops):
    """{structure id: (cid, gold, dob)} the keeper of each shop in `shops` ({id: subcategory}): the
    lowest-id LIVING soul holding the trade's title, via WORKS_AT first then in the shop or its
    rooms (trade_engine._master_of's rule, bulk reads for the whole city)."""
    out = {}
    if not shops:
        return out
    ids = sorted(shops)
    if _wp is not None and _wp.has_table(conn):
        for bid, cid, roles, gold, dob in _rows(
                conn,
                "MATCH (b:LocationNode)<-[:WORKS_AT]-(c:Character) WHERE b.id IN $ids "
                "AND coalesce(c.is_dead, false) = false "
                "RETURN b.id, c.id, c.roles, coalesce(c.gold, 0), c.dob ORDER BY b.id, c.id",
                {"ids": ids}):
            if bid in out:
                continue
            title = _title_of(shops.get(bid, ""))
            if title in {str(x).strip().lower() for x in (roles or [])}:
                out[bid] = (cid, int(gold or 0), dob)
    rem = [i for i in ids if i not in out]
    if not rem:
        return out
    queries = (
        "MATCH (b:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.id IN $ids "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN b.id, c.id, c.roles, coalesce(c.gold, 0), c.dob ORDER BY b.id, c.id",
        "MATCH (b:LocationNode)-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE b.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN b.id, c.id, c.roles, coalesce(c.gold, 0), c.dob ORDER BY b.id, c.id",
        "MATCH (b:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) WHERE b.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN b.id, c.id, c.roles, coalesce(c.gold, 0), c.dob ORDER BY b.id, c.id",
    )
    for q in queries:                    # the shop itself before its rooms, as _master_of does
        for bid, cid, roles, gold, dob in _rows(conn, q, {"ids": rem}):
            if bid in out:
                continue
            title = _title_of(shops.get(bid, ""))
            if title in {str(x).strip().lower() for x in (roles or [])}:
                out[bid] = (cid, int(gold or 0), dob)
    return out


def _adult(dob, today):
    d = _date(dob)
    if d is None or today is None:
        return True
    years = today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    return years >= ADULT_YEARS


def _age_key(dob):
    d = _date(dob)
    return d.toordinal() if d is not None else 10 ** 9      # eldest first; unknown last


def _read_day(conn, sid, d_ord):
    """The city's guilds, hall and masters on `d_ord` (see day())."""
    today = _date(d_ord) or _today(conn)
    shops, halls, quarter_of = {}, {}, {}
    for bid, raw in _rows(
            conn,
            "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id", {"id": sid}):
        sub = str(_blob(raw).get("charter_subcategory") or "").strip()
        if sub in GUILD_OF_SUB:
            shops[bid] = sub
        elif sub in HALL_SUBCATS:
            halls.setdefault(sub, []).append(bid)
    keepers = _shop_masters(conn, shops)
    guilds = []
    for key, name, subs, builds in GUILDS:
        mine = [b for b in sorted(shops) if shops[b] in subs]
        if not mine:
            continue
        cands = []
        for b in mine:
            k = keepers.get(b)
            if k and _adult(k[2], today):
                cands.append((-k[1], _age_key(k[2]), k[0], b))
        cands.sort()
        master, master_shop, gold = "", "", 0
        if cands:
            gold, _a, master, master_shop = -cands[0][0], cands[0][1], cands[0][2], cands[0][3]
        guilds.append({"key": key, "name": name, "subcats": list(subs), "builds": bool(builds),
                       "shops": mine, "master": master, "master_shop": master_shop,
                       "master_gold": gold})
    hall = None
    for sub in HALL_SUBCATS:
        if halls.get(sub):
            row = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                        {"id": halls[sub][0]})
            if row:
                r = row[0]
                hall = {"id": r[0], "name": r[1], "type": r[2], "x": r[3], "y": r[4], "sub": sub}
                break
    masters = sorted((g for g in guilds if g["master"]), key=lambda g: (-g["master_gold"], g["master"]))
    return {"guilds": guilds, "hall": hall, "shops": shops,
            "masters": [(g["master"], g["name"], g["master_shop"]) for g in masters]}


def day(conn, sid, when=None):
    """The city's guilds on `when` (a date or an ordinal; None: the world's today):
    {"guilds": [{key, name, subcats, builds, shops, master, master_shop, master_gold}],
     "hall": the masters' hall as a schedule node dict (+ "sub") or None,
     "shops": {structure id: subcategory},
     "masters": [(cid, guild name, shop id)] the richest master first}.
    Empty for a place that is not a city. Memoised per (city, day)."""
    empty = {"guilds": [], "hall": None, "shops": {}, "masters": []}
    if not is_city(conn, sid):
        return empty
    d_ord = _ord(when)
    if d_ord is None:
        d_ord = _today(conn).toordinal()
    k = (sid, d_ord)
    got = _DAY.get(k)
    if got is None:
        try:
            got = _read_day(conn, sid, d_ord)
        except Exception as exc:
            print(f"[city-life] guilds of {sid} unread: {exc}")
            return empty
        _trim(_DAY)
        _DAY[k] = got
    return got


def masters(conn, sid, when=None):
    """[(cid, 'master of the <guild>', shop id)] the city's guild masters, the richest first."""
    return [(cid, f"master of the {gname.lower()}", shop)
            for cid, gname, shop in day(conn, sid, when)["masters"]]


def guild_of(conn, sid, cid, when=None):
    """The guild `cid` is master of in city `sid`, or None."""
    for g in day(conn, sid, when)["guilds"]:
        if g["master"] == cid:
            return g
    return None


# --------------------------------------------------------------------------- the sitting

def sitting_weekday(conn, sid):
    """The weekday (Monday 0) the city's masters sit: a stable pick of SIT_WEEKDAYS that is not the
    place faith's own weekly day (holy_day.weekly_day), so the hall is not asked on a day of rest."""
    got = _SITDAY.get(sid)
    if got is None:
        rest = None
        try:
            from db import holy_day
            wd = holy_day.weekly_day(holy_day.place_faith(conn, sid))
            rest = int(wd["weekday"]) if wd else None
        except Exception:
            rest = None
        days = [d for d in SIT_WEEKDAYS if d != rest] or list(SIT_WEEKDAYS)
        got = days[_h(f"guildday|{sid}") % len(days)]
        _trim(_SITDAY)
        _SITDAY[sid] = got
    return got


def sitting_on(conn, sid, g_date, minute):
    """Are the masters of city `sid` in session at `minute` of the day on `g_date`?"""
    d = _date(g_date)
    if d is None or not (SIT_FROM_MIN <= int(minute or 0) < SIT_TO_MIN):
        return False
    return d.weekday() == sitting_weekday(conn, sid)


def guild_post(conn, sid, cid, g_date, minute):
    """The schedule answer {"activity", "node"} for a guild master of city `sid` in session, else
    None. Masters filter into and out of the Guildhall softly around SIT_FROM_MIN..SIT_TO_MIN."""
    d_obj = _date(g_date)
    m = int(minute or 0)
    if not sid or not cid or d_obj is None or d_obj.weekday() not in SIT_WEEKDAYS:
        return None
    if not (SIT_FROM_MIN - 10 <= m < SIT_TO_MIN + 10):
        return None
    import world_clock
    dk = str(d_obj)
    lo = SIT_FROM_MIN + world_clock.phase_jitter(cid, dk, "guild_in", -10, 10)
    hi = SIT_TO_MIN + world_clock.phase_jitter(cid, dk, "guild_out", -10, 10)
    if not (lo <= m < hi) or not is_city(conn, sid) or d_obj.weekday() != sitting_weekday(conn, sid):
        return None
    d = day(conn, sid, g_date)
    hall = d["hall"]
    if not hall or not any(ms[0] == cid for ms in d["masters"]):
        return None
    return {"activity": ACT_SITTING, "node": {k: hall[k] for k in ("id", "name", "type", "x", "y")}}


def sitting_on_hours(g_date, minute):
    d = _date(g_date)
    return d is not None and d.weekday() in SIT_WEEKDAYS and SIT_FROM_MIN <= int(minute or 0) < SIT_TO_MIN


# --------------------------------------------------------------------------- the cathedral

def cathedral_node(conn, sid):
    """The city's Cathedral as a schedule node dict {id, name, type, x, y}, or None."""
    if not is_city(conn, sid):
        return None
    try:
        from db import clergy_gen
        ids = clergy_gen._structures_of(conn, sid).get("Cathedral") or []
        if not ids:
            return None
        row = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y",
                    {"id": ids[0]})
        if row:
            r = row[0]
            return {"id": r[0], "name": r[1], "type": r[2], "x": r[3], "y": r[4]}
    except Exception:
        pass
    return None


def _is_holy_house(conn, struct_id):
    """Is the structure a house of worship (a Church, Chapel, Cathedral, Monastery, Shrine)? Static."""
    got = _HOLY.get(struct_id)
    if got is None:
        try:
            from db import religion
            rows = _rows(conn, "MATCH (b:LocationNode {id: $id}) RETURN b.blob", {"id": struct_id})
            got = bool(rows) and _blob(rows[0][0]).get("charter_subcategory") in religion.RELIGIOUS_SUBCATS
        except Exception:
            return False
        _trim(_HOLY)
        _HOLY[struct_id] = got
    return got


def great_church(conn, settlement, role_set, rid, church, feast=False, home=None):
    """Where a cleric of a CITY keeps his office: the BISHOP always at the Cathedral; on a FEAST every
    cleric of the place's faith at the house holy_day.house_of names for his faith (the Cathedral,
    when it is his faith's), so the procession sets out from it; any other day a parish priest at his
    own house (his `home`, when that is a house of worship - a city has several, and the first the
    schedule's name search found was any of them). A town, or a city with no Cathedral built:
    `church` as it was."""
    try:
        if not settlement or settlement.get("type") != "Settlement":
            return church
        sid = settlement.get("id")
        if not is_city(conn, sid):
            return church
        if "Bishop" in role_set:
            return cathedral_node(conn, sid) or church
        if feast and rid:
            from db import holy_day
            return holy_day.house_of(conn, sid, rid) or church
        if not feast and home and home.get("type") == "Structure" and _is_holy_house(conn, home.get("id")):
            return home
    except Exception:
        pass
    return church


# --------------------------------------------------------------------------- the works

def works_factor(conn, county_id, when=None):
    """(factor, [guild names]) the guilds of the county's cities put on a work's weeks: each BUILDING
    guild with a living master in a city of the county takes GUILD_WORK_SOONER off, once however many
    cities have it, the factor never below GUILD_WORK_FLOOR. (1.0, []) for a county without a city."""
    if not county_id:
        return 1.0, []
    d_ord = _ord(when)
    if d_ord is None:
        d_ord = _today(conn).toordinal()
    k = (county_id, d_ord)
    got = _WORKS.get(k)
    if got is not None:
        return got
    names = []
    try:
        from db import clergy_gen
        for sid, name, stype, raw in _rows(
                conn, "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                      "WHERE s.type = 'Settlement' RETURN s.id, s.name, s.type, s.blob ORDER BY s.id",
                {"id": county_id}):
            if clergy_gen._kind(name, _blob(raw)) != "City":
                continue
            for g in day(conn, sid, d_ord)["guilds"]:
                if g["builds"] and g["master"] and g["name"] not in names:
                    names.append(g["name"])
    except Exception as exc:
        print(f"[city-life] works factor of {county_id} unread: {exc}")
        names = []
    factor = max(GUILD_WORK_FLOOR, 1.0 - GUILD_WORK_SOONER * len(names))
    got = (factor, names)
    _trim(_WORKS)
    _WORKS[k] = got
    return got


# --------------------------------------------------------------------------- the quarters and the book

def _layout_districts(sid):
    """({structure id: district}, [districts in the layout]) from the cached layout, or ({}, [])."""
    try:
        from db.generate_on_demand import load_cached_layout
        lay = load_cached_layout(sid) or {}
    except Exception:
        return {}, []
    by, seen = {}, []
    for b in lay.get("buildings") or []:
        dist = str(b.get("district") or "")
        if not dist:
            continue
        if b.get("structure_id"):
            by[b["structure_id"]] = dist
        if dist not in seen:
            seen.append(dist)
    return by, seen


def quarter_of(sub, struct_id, by_struct):
    """The quarter (layout district name) a building stands in: its lot's, else the generator's table."""
    return by_struct.get(struct_id) or DISTRICT_OF.get(sub) or "Residential"


def book_entry(conn, sid, pid, when=None):
    """The Towns book's line for city `sid`, or None for a place that is not a city:
    {"quarters": [{"key", "name", "guilds": [{"key", "name", "shops", "master": {cid, name, known} | None}]}],
     "cathedral": {"name", "bishop": {cid, name, known} | None} | None,
     "sits": {"weekday_s", "hall"} | None}
    A name crosses only when the lord knows it (towns_book._known_set); else the client shows the
    office alone."""
    if not is_city(conn, sid):
        return None
    d = day(conn, sid, when)
    by_struct, layout_seen = _layout_districts(sid)
    q_guilds = {}
    for g in d["guilds"]:
        votes = {}
        for b in g["shops"]:
            qk = quarter_of(d["shops"].get(b, ""), b, by_struct)
            votes[qk] = votes.get(qk, 0) + 1
        qk = sorted(votes, key=lambda x: (-votes[x], QUARTER_ORDER.index(x) if x in QUARTER_ORDER else 9, x))[0]
        q_guilds.setdefault(qk, []).append(g)
    cath = cathedral_node(conn, sid)
    bishop = ""
    try:
        from db import clergy_gen
        bishop = clergy_gen.bishop_of(conn, sid) or ""
    except Exception:
        bishop = ""
    keys = list(q_guilds) + [x for x in layout_seen if x not in q_guilds]
    if cath and "Temple" not in keys:
        keys.append("Temple")
    keys = sorted(set(keys), key=lambda x: (QUARTER_ORDER.index(x) if x in QUARTER_ORDER else 9, x))
    cids = [g["master"] for g in d["guilds"] if g["master"]] + ([bishop] if bishop else [])
    known, names = set(), {}
    if cids and pid:
        try:
            from db import towns_book
            known = towns_book._known_set(conn, pid, cids)
        except Exception:
            known = set()
    if known:
        for cid, nm in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name ORDER BY c.id",
                             {"ids": sorted(known)}):
            names[cid] = nm or ""

    def person(cid):
        if not cid:
            return None
        return {"cid": cid, "name": names.get(cid, "") if cid in known else "", "known": cid in known}

    quarters = []
    for qk in keys:
        quarters.append({"key": qk, "name": QUARTER_NAMES.get(qk, qk),
                         "guilds": [{"key": g["key"], "name": g["name"], "shops": len(g["shops"]),
                                     "master": person(g["master"])} for g in q_guilds.get(qk, [])]})
    sits = None
    if d["hall"] and d["masters"]:
        wd = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[sitting_weekday(conn, sid)]
        sits = {"weekday_s": wd, "hall": d["hall"]["name"] or "the hall"}
    return {"quarters": quarters,
            "cathedral": ({"name": cath["name"] or "the Cathedral", "bishop": person(bishop)} if cath else None),
            "sits": sits}
