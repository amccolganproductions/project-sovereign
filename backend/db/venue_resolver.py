"""venue_resolver.py - ONE answer to "where does this soul eat / drink / find
company / work / sleep HERE" (Towns - the missing pieces, B3, 2026-11-12).

    venue_for(conn, cid, need, here_sid, ctx) -> room id | None

`need` is one of NEEDS. `here_sid` is the bubble the soul's turn is taken in:
a Fortification (the castle pass's `fort_id`) or a Settlement / Village (the
town pump's `sid`). `ctx` is a plain dict: {"locations": the live room map,
"now_min": the absolute game minute, "company": is she of the lord's company
in this town}. Nothing here writes; nothing here raises (a read that fails is
no venue).

IN A FORT the answers are EXACTLY the rooms the idle engine's own branches
used to find (castle probes pin them; this is the same code, moved here):
  eat      her own room when its name is a food room (EAT_ROOM_WORDS), else
           the first such room of the fort's structures by name, then id
  drink    the same with DRINK_ROOM_WORDS (the old inline tuple)
  company  idle_engine._company_room (the busiest gathering room not hers)
  sleep    her SLEEPS_AT bed (the first by id)
  work     None - she works at her post where she stands, as she always did
and None in a fort means what it always meant: do it where she stands.

IN A TOWN None means there is NOWHERE: the caller broods (never the need met
on the open street - the bug idle_engine's town gate records). The answers are
only ever rooms that EXIST (a structure of this town with its rooms
materialised) or the street itself (the settlement node) - nobody is sent to a
building the town lacks:
  eat      her own hearth when her home is in this town and it is a meal hour
           (needs.TOWN_BOARD_HOURS, the supper hour); else the board of a house
           she can pay a bowl of pottage at: the one she stands in, the one she
           is lodged at, then the town's houses best first
           (lodging.venue_structures - the one deterministic order)
  drink    the board of a house she can pay a cup of ale at, in that order
  company  the busiest gathering place where people stand now that is not her
           own room: by day the street, a market's rooms and the boards; in the
           evening the boards
  sleep    her own bed in this town, else the room the lord's booking holds
           for her here (lodging.booked_room_of)
  work     her own house or workshop in this town (her LOCATED_IN home): the
           room she stands in when she is in it, else its door room; never for
           the lord's company (they have no duty away from home)
The coin is the caller's: SERVICE names what the house charges for the need
(venue_menu.charge), and a hearth of her own charges nothing.
"""
from db import purse

NEEDS = ("eat", "drink", "company", "work", "sleep")

# The rooms a body goes to in a CASTLE for the things it cannot do without,
# matched on the room NAME (moved here from idle_engine, unchanged).
EAT_ROOM_WORDS = ("kitchen", "great hall", "pantry", "buttery")
DRINK_ROOM_WORDS = ("tavern", "inn", "great hall", "kitchen")
COMPANY_ROOM_WORDS = ("kitchen", "great hall", "hall", "yard", "bailey",
                      "courtyard")

# What the house charges for the need, in a town (trade_catalog.SERVICES keys;
# venue_menu prices them by place, grade and the gentry mark).
SERVICE = {"eat": "pottage", "drink": "ale_cup"}

# A board's room, by name (the house's taproom first), and a home's hearth.
_BOARD_WORDS = ("taproom", "tavern", "common room", "alehouse", "hall")
_HEARTH_WORDS = ("kitchen", "hearth", "hall", "main room")
# The charter subcategories that are a town's market (holy_day.KEEPER_SUBCATS).
MARKET_SUBCATS = ("Market", "Fish Market")
# When the town gathers where (game hours, [from, to)).
DAY_GATHER = (7, 18)          # the street, the market, the boards
EVENING_GATHER = (18, 23)     # the boards only


def _rows(conn, query, params=None):
    out = []
    try:
        res = conn.execute(query, params or {})
        while res.has_next():
            out.append(res.get_next())
    except Exception as exc:
        print(f"[venue] read skipped: {exc}")
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def is_town(conn, here_sid):
    """Is the bubble a Settlement or Village (never a Fortification)?"""
    try:
        from db import idle_engine as _ie
        return bool(_ie._is_town_id(conn, here_sid))
    except Exception:
        return False


def venue_for(conn, cid, need, here_sid, ctx=None):
    """The room this soul goes to for `need` here, or None (see the module
    doc for what None means in a fort and in a town). Never raises."""
    ctx = ctx or {}
    if need not in NEEDS or not cid:
        return None
    try:
        if here_sid and is_town(conn, here_sid):
            return _town_venue(conn, cid, need, here_sid, ctx)
        return _fort_venue(conn, cid, need, here_sid, ctx)
    except Exception as exc:
        print(f"[venue] {need} for {cid} unread: {exc}")
        return None


def place_name(conn, room_id, here_sid=None):
    """What the walk is to, for the plain narration: the room's name, or "street"
    when the place is the settlement node itself."""
    if not room_id:
        return ""
    if here_sid and room_id == here_sid:
        return "street"
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
               {"id": room_id})
    return (row[0] if row and row[0] else "") or ""


# ---------------------------------------------------------------------------
# the castle (today's answers, moved here unchanged)
# ---------------------------------------------------------------------------

def _fort_room_by_words(conn, fort_id, my_room, words, *, cid=None,
                        locations=None, now_min=None):
    if my_room:
        r_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                     {"id": my_room})
        if r_row and r_row[0]:
            r_name = str(r_row[0]).lower()
            if any(k in r_name for k in words):
                return my_room
    clause = " OR ".join(f"lower(rm.name) CONTAINS '{w}'" for w in words)
    rows = _rows(conn,
                 "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->"
                 "(b:LocationNode)-[:CONTAINS]->(rm:LocationNode) "
                 "WHERE b.type = 'Structure' AND rm.type = 'Room' "
                 f"  AND ({clause}) "
                 "RETURN rm.id, rm.name, rm.blob "
                 "ORDER BY rm.name, rm.id",
                 {"fid": fort_id})
    if not rows:
        return None
    # Hall-overflow fix (2026-11-15): never start a walk into a room that is
    # already full (present occupants + armed gotos >= cap) or cooling down
    # from an overflow eviction for `cid`; take the next matching room instead
    # (Buttery / Kitchen / Pantry), or None to eat/drink where she stands.
    import tick_engine as _te
    for rid, _rname, rblob in rows:
        if _te.room_is_full_for(conn, fort_id, cid, rid, locations, now_min,
                                room_blob=rblob):
            continue
        return rid
    return None


def _fort_venue(conn, cid, need, fort_id, ctx):
    locations = ctx.get("locations") or {}
    now_min = ctx.get("now_min")
    my_room = locations.get(cid)
    if need == "eat":
        return _fort_room_by_words(conn, fort_id, my_room, EAT_ROOM_WORDS,
                                   cid=cid, locations=locations,
                                   now_min=now_min)
    if need == "drink":
        return _fort_room_by_words(conn, fort_id, my_room, DRINK_ROOM_WORDS,
                                   cid=cid, locations=locations,
                                   now_min=now_min)
    if need == "sleep":
        bed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                         "(r:LocationNode) RETURN r.id, r.name "
                         "ORDER BY r.id LIMIT 1", {"id": cid})
        return bed[0] if bed else None
    if need == "company":
        from db import idle_engine as _ie
        dest = _ie._company_room(conn, fort_id, cid, locations,
                                 ctx.get("now_min"))
        return dest[0] if dest else None
    return None          # work: at her post, where she stands


# ---------------------------------------------------------------------------
# the town
# ---------------------------------------------------------------------------

def _outdoor_root(conn, node_id, memo=None):
    from db.schedule_model import _outdoor_root as _or
    return _or(conn, node_id, memo)


def _rooms_of(conn, struct_id):
    """[(room id, name)] of a structure, by id."""
    return [(r, n or "") for r, n in _rows(
        conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id",
        {"s": struct_id})]


def _struct_of(conn, node_id):
    """The Structure a node is (itself) or stands in (a Room's parent)."""
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
               {"id": node_id})
    if not row:
        return None
    if row[0] == "Structure":
        return node_id
    if row[0] == "Room":
        p = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(l:LocationNode "
                       "{id: $id}) WHERE s.type = 'Structure' RETURN s.id "
                       "ORDER BY s.id LIMIT 1", {"id": node_id})
        return p[0] if p else None
    return None


def _door_room(conn, struct_id, rooms=None):
    """The room one comes in at: a threshold room (a door to the street), else
    the first room by id. None when the house has no rooms."""
    rooms = rooms if rooms is not None else _rooms_of(conn, struct_id)
    if not rooms:
        return None
    try:
        from db import idle_engine as _ie
        thr = sorted(_ie.threshold_rooms(conn, struct_id) or ())
    except Exception:
        thr = []
    ids = {r for r, _n in rooms}
    for t in thr:
        if t in ids:
            return t
    return rooms[0][0]


def _named_room(conn, struct_id, words):
    rooms = _rooms_of(conn, struct_id)
    for w in words:
        for rid, nm in rooms:
            if w in nm.lower():
                return rid
    return _door_room(conn, struct_id, rooms)


def board_room(conn, struct_id):
    """Where a house serves: its Taproom (venue_life.TAPROOM), else a room
    whose name says so, else its door room. None when it has no rooms."""
    return _named_room(conn, struct_id, _BOARD_WORDS)


def _venue_houses(conn, sid):
    """The town's taverns and inns, best first (lodging.venue_structures)."""
    from db import lodging
    return [s for s, _n in lodging.venue_structures(conn, sid)]


def _market_houses(conn, sid):
    from db import clergy_gen
    by_sub = clergy_gen._structures_of(conn, sid)
    out = []
    for sub in MARKET_SUBCATS:
        out.extend(by_sub.get(sub) or ())
    return out


def _home_struct(conn, cid, sid, hearth=False):
    """Her home in THIS town: the house of her LOCATED_IN home, else of her
    bed - when it stands in `sid`. None for a soul whose home is elsewhere (the
    lord's company keeps its home edge at the keep).

    `hearth`: asked as the HEARTH she eats at free. A VISITING MERCHANT has
    none (review FIXES-1 F1.3): merchant_stay.begin re-anchors his LOCATED_IN
    to the inn or the Market of the town he stays in, but that is where he
    LODGES, not his hearth - he pays for his bowl like any guest, and the
    market floor is no kitchen of his. (His work there stands: `hearth` False.)"""
    if hearth:
        try:
            from db import merchant_stay as _ms
            _r = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                      {"id": cid})
            if _r and _ms.is_visiting(_r[0]):
                return None
        except Exception:
            pass
    memo = {}
    for q in ("MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
              "RETURN l.id ORDER BY l.id LIMIT 1",
              "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(b:LocationNode) "
              "RETURN b.id ORDER BY b.id LIMIT 1"):
        row = _one(conn, q, {"id": cid})
        if not row or not row[0]:
            continue
        st = _struct_of(conn, row[0])
        if st and _outdoor_root(conn, st, memo) == sid:
            return st
    return None


def _meal_hour(hour):
    from db import needs
    return hour in needs.TOWN_BOARD_HOURS or hour in needs.TOWN_MEAL_HOURS


def _price_at(conn, struct_id, key):
    from db import venue_menu
    return int(venue_menu.unit_price(conn, struct_id, key))


def _affordable_board(conn, cid, sid, my_room, key, now_min):
    """The board of the first house she can pay `key` at: the house she
    stands in, the house she is lodged at, then the town's own best first."""
    from db import lodging
    houses = _venue_houses(conn, sid)
    if not houses:
        return None
    order = []
    here_s = _struct_of(conn, my_room) if my_room else None
    if here_s in houses:
        order.append(here_s)
    try:
        bk = lodging.booked_room_of(conn, cid, now_min)
    except Exception:
        bk = None
    if bk and bk[0] in houses and bk[0] not in order:
        order.append(bk[0])
    order += [h for h in houses if h not in order]
    coin = purse.balance(conn, (purse.CHAR, cid))
    if coin <= 0:
        return None                  # (every price is at least a penny)
    for h in order:
        if coin < _price_at(conn, h, key):
            continue
        room = board_room(conn, h)
        if room:                     # a house with no rooms is none to go to
            return room
    return None


def _bed_in_town(conn, cid, sid, now_min):
    memo = {}
    for (bed,) in _rows(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->"
                              "(b:LocationNode) RETURN b.id ORDER BY b.id",
                        {"id": cid}):
        if bed and _outdoor_root(conn, bed, memo) == sid:
            return bed
    from db import lodging
    bk = lodging.booked_room_of(conn, cid, now_min)
    if bk:
        rid = lodging.room_id_of(conn, bk[0], bk[1])
        if rid and _outdoor_root(conn, rid, memo) == sid:
            return rid
    return None


def company_at(cid, locations, rooms, riders=None):
    """WHO IS COMPANY HERE, IN A TOWN - the ONE rule (review FIXES-1 F1.1):
    {room: [cids]} for each of `rooms`: everyone standing in it but `cid`
    herself and a soul on the road (idle_engine._journey_riders), written or
    thin - a taproom's patrons, the street's folk, the souls of a house the
    lord is not in. The resolver picks the busiest place by it and
    idle_engine._advance_gotos asks it again when she arrives, so a walk sent
    where the people are finds the people it was sent to. Awake by being
    there: a town's gathering places (the street, a market's rooms, a board)
    are where nobody lies abed - the town's night takes its sleepers to their
    beds (tick_engine's Settlement branch), and a castle rota's bedtime is no
    reading of a taproom at nine. (Before: the resolver counted every soul in
    the room and the arrival only the roster's - in a town, the written souls
    of the lord's own building - so a walk to a busy taproom found "none was
    there" and went on to the next.)"""
    want = {r: [] for r in (rooms or ()) if r}
    if not want:
        return want
    if riders is None:
        try:
            from db import idle_engine as _ie
            riders = _ie._journey_riders()
        except Exception:
            riders = set()
    for other, room in (locations or {}).items():
        if room in want and other != cid and other not in riders:
            want[room].append(other)
    return want


def own_hearth(conn, cid, room_id):
    """Is `room_id` a room of her OWN house in its town (_home_struct: her
    LOCATED_IN home, else her bed's house)? The innkeeper, the tapster, the
    live-in family and servants of a tavern or inn eat at their own hearth,
    and a hearth of her own charges nothing (review FIXES-1 F1.3). A visiting
    merchant lodged there is a guest (_home_struct answers None for him)."""
    if not cid or not room_id:
        return False
    try:
        st = _struct_of(conn, room_id)
        if not st:
            return False
        sid = _outdoor_root(conn, st, {})
        return bool(sid) and _home_struct(conn, cid, sid, hearth=True) == st
    except Exception as exc:
        print(f"[venue] own hearth of {cid} unread: {exc}")
        return False


def _gathering_place(conn, cid, sid, locations, now_min, hour):
    """The busiest place of the town's gathering where someone stands now,
    never her own room, nor the room she last left for company and found
    empty (idle_engine's company_avoid note)."""
    if hour is None:
        return None
    places = []
    if EVENING_GATHER[0] <= hour < EVENING_GATHER[1]:
        places = [board_room(conn, h) for h in _venue_houses(conn, sid)]
    elif DAY_GATHER[0] <= hour < DAY_GATHER[1]:
        places = [sid]
        for m in _market_houses(conn, sid):
            places.extend(r for r, _n in _rooms_of(conn, m))
        places += [board_room(conn, h) for h in _venue_houses(conn, sid)]
    places = [p for p in dict.fromkeys(places) if p]
    if not places:
        return None
    my_room = (locations or {}).get(cid)
    avoid_room = None
    try:
        from db import idle_engine as _ie
        avoid = (_ie._notes.get(cid) or {}).get("company_avoid") or {}
        if now_min is not None and now_min < int(avoid.get("until") or 0):
            avoid_room = avoid.get("room")
    except Exception:
        avoid_room = None
    present = company_at(cid, locations, places)
    counts = {p: len(v) for p, v in present.items()}
    best = None
    for p in places:
        if p == my_room or p == avoid_room:
            continue
        n = counts.get(p, 0)
        if n > 0 and (best is None or n > best[0]):
            best = (n, p)
    return best[1] if best else None


def _town_venue(conn, cid, need, sid, ctx):
    locations = ctx.get("locations") or {}
    my_room = locations.get(cid)
    now_min = ctx.get("now_min")
    if now_min is None:
        from db import drama_engine as de
        now_min = de.now_abs(conn)
    now_min = int(now_min)
    hour = (now_min % 1440) // 60
    company = bool(ctx.get("company"))
    if need == "eat":
        home = _home_struct(conn, cid, sid, hearth=True)
        if home and _meal_hour(hour):
            mine = _struct_of(conn, my_room) if my_room else None
            room = my_room if mine == home else _named_room(conn, home,
                                                            _HEARTH_WORDS)
            if room:
                return room
        return _affordable_board(conn, cid, sid, my_room, SERVICE["eat"],
                                 now_min)
    if need == "drink":
        return _affordable_board(conn, cid, sid, my_room, SERVICE["drink"],
                                 now_min)
    if need == "sleep":
        return _bed_in_town(conn, cid, sid, now_min)
    if need == "company":
        return _gathering_place(conn, cid, sid, locations, now_min, hour)
    if need == "work":
        if company:
            return None
        home = _home_struct(conn, cid, sid)
        if not home:
            return None
        if my_room and _struct_of(conn, my_room) == home:
            return my_room
        return _door_room(conn, home)
    return None
