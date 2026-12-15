"""outings.py - the half-day: castle servants go down to their kin (Living Towns WP-O, 2026-11-11).

The user: a holy day a week by the soul's own faith; "the household serves on a half rota so each
has half the day"; "the same day fills the church and is when castle servants walk down to their
kin". Townsfolk's day of rest is db/holy_day.py (WP-H). This module owns the castle household's
half of it: the ONE rule of who is off, which half, and where she goes. Everything below is the
ORACLE, side-effect free and memoised per (fort, date); the movers (castle_tick, town_tick,
seed_visitors) and the readers (schedule_model, needs, errands, the muster) ask it.

THE RULE (Carbon's plan review, every decision adopted):
- WHO: an ALLOWLIST of servant role keys (OUTING_SERVANT_KEYS), never "everyone except...": not a
  noble, not bound to a master (`serves_cid` empty: a lord's page, a knight's squire), at least
  MIN_OUTING_AGE, of an OPEN faith whose holy day is today with a FULL rest and no secret office
  (`holy_day.day_of`: `rest == "full" and not secret`), not held by the law (gaol, stocks), not
  sick abed. Time-varying holds (on a journey, mustered for the lord's trip, already away to the
  shire) are asked at away_now time, never memoised for the day. A talk with the lord does NOT
  cancel the day (it only holds the walking out, see castle_tick).
- WHICH HALF: `half_of(cid, date)`, a stable hash: am = 08:00-13:00, pm = 13:00-18:00.
- WHERE: her CLOSE kin (spouse, child, parent, sibling - NOT `kin.close_kin`, which has no spouses,
  holds her own grandchildren and herself) living, anchored in a Structure of a Settlement or
  Village within OUTING_WALK_BOUND_UNITS of the keep. The nearest town's house wins; a spouse or
  child in a house outranks a parent or sibling there. Kin in the keep, in an unraised village (no
  house yet), or beyond the bound: no outing - she spends her half off duty in the keep.
- Her LOCATED_IN is never touched: the keep stays her home, the town only places her in
  `character_locations` (the shire_session.kin_tick / render_day pattern).

SECOND SLICE (Living Towns, night run 2026-11-12), all on the same oracle and the same ticks:
- NO KIN, STILL OUT: a servant on her half-day with no kin the walk reaches goes to the nearest
  town's MARKET (on its market day) or its TAVERN (else): `dest_kind` "market" / "tavern", placed
  by town_tick in the Market Ground / the Taproom exactly as a kin visit is placed in a house. At
  her half's end she pays for a loaf / a cup out of her OWN purse to the house's till
  (lodging.pay_till, strict: never burnt); she is fed (and stamped) only if she paid.
- FEAST DAYS: holy_day.day_of answers a feast of her faith as a full rest, so the same half-day
  falls on it (no code of its own here; the probe pins it).
- OFFICE-ONLY FAITHS: a servant whose faith keeps only the office (rest "office": the Sunni Friday
  noon, the Norse and Slavic evening rite, the Sisters' night rite) is excused for the office's
  hour to the keep's chapel: `office_overrides` is the castle pass's override, `office_now` the
  schedule's question.
- THE ATTENDANTS' COVERED HALF-DAY: a page or handmaid bound to a noble (not to the lord: his
  attendant is the command surface of the errand lane) gets a half-day only when another of her
  kind in the household is on duty that half to cover; the group is paired by a keyed rule
  (`_pair_halves`): neighbours in a date-keyed order take opposite halves.

Nothing here writes a node, a column or a prompt. The schedule labels are the only new strings
a model may read.
"""
import datetime
import hashlib

from db import holy_day

# The two halves of the day (minutes of the day, end exclusive).
HALF_START = 8 * 60
HALF_MID = 13 * 60
HALF_END = 18 * 60
HALVES = {"am": (HALF_START, HALF_MID), "pm": (HALF_MID, HALF_END)}

MIN_OUTING_AGE = 8          # a kitchen boy is minted at 8..15; nobody younger is sent out alone
# 1 map unit = 500 m (venue_life.WALK_BOUND_UNITS). The seat county's towns lie 12-20 units from a
# keep, so the review's ~10 would have kept every servant home; 16 units is 8 km, about two hours'
# walk, which a five-hour half-day still pays for.
OUTING_WALK_BOUND_UNITS = 16.0

# The household's servants who may be given a half-day: domestic, kitchen, hall, craft, yard and
# stable. NOT the guards, the gate, the gaol and the watch, the council, the clergy, nobles,
# knights, courtiers, physicians, tutors or ladies-in-waiting, and not the nursemaid or wet-nurse (she keeps the
# charge she minds). The page, handmaid and squire are listed but only count with `serves_cid`
# empty (a page bound to a lord has no half-day of his own).
OUTING_SERVANT_KEYS = frozenset({
    "cook", "under_cook", "kitchen_boy", "butler", "pantler", "baker", "brewer",
    "chambermaid", "laundress", "keeper_of_linen", "hall_servant",
    "groom", "stablemaster", "kennelman", "huntsman", "falconer", "courier",
    "jester", "musician", "page", "handmaid",
})

# kin kinds, best first: a spouse or a child outranks a parent or a sibling in one house.
_KIND_RANK = {"spouse": 0, "child": 1, "parent": 2, "sibling": 3}

ACT_HALF_DAY = "half-day"      # posture.ACTIVITY_STANCES reads this word

# THE ATTENDANTS (second slice): the bound personal servants who may take a covered half-day.
ATTENDANT_KEYS = frozenset({"page", "handmaid"})

# Where a servant with no kin goes, and what she buys there at her half's end (from her own purse).
DEST_KIN, DEST_MARKET, DEST_TAVERN = "kin", "market", "tavern"
MARKET_GOOD = "loaf"          # trade_catalog.SHOP_STOCK["Market"] key
TAVERN_GOOD = "ale_cup"       # venue_menu.DRINKS key
VENUE_MEAL_HUNGER = 90        # a loaf or a cup and a seat is not a table's supper (town_pass's post bread)
VENUE_MEAL_SOCIAL = 20


def label(gender, town_name=None, dest_kind=DEST_KIN):
    """The schedule labels. The pronoun follows the soul's sex as other labels do. Every label of a
    soul who is OUT carries 'half-day, ' (is_visit_label); the off-duty one is bare."""
    her = "her" if str(gender or "").lower().startswith("f") else "his"
    if town_name:
        if dest_kind == DEST_MARKET:
            return f"On {her} half-day, at the market in {town_name}"
        if dest_kind == DEST_TAVERN:
            return f"On {her} half-day, at the tavern in {town_name}"
        return f"On {her} half-day, with {her} kin in {town_name}"
    return f"On {her} half-day"


# ----------------------------------------------------------------------------- memo
# {(fort_id, ordinal): {cid: info}} - the household's day-level table, built once a date.
_TABLES = {}
# {ordinal: {cid: fort_id}} - which fort's household a soul belongs to (the day's table keys).
_FORT_OF = {}
# {(fort_id, ordinal, minute): set(dead kin ids)} - the kin-still-living look, once a game minute.
_DEAD = {"key": None, "dead": frozenset()}
# {(fort_id, ordinal): {cid: office info}} - the office-only faiths' servants, built with the table.
_OFFICES = {}
# {(fort_id, ordinal): option | None} - the town venue a servant with no kin walks to that day.
_VENUE = {}
# {fort_id: chapel room id | None}
_CHAPEL = {}


def reset_tables():
    """Forget the day's tables and the house room lists (what a kin edge made or a town raised
    mid-day changes - generate_on_demand._forget_holy calls this one): the souls this process has
    already placed in a house (_VISITORS) are LIVE state and stay, or the half's-end eviction
    would never find them."""
    _TABLES.clear()
    _OFFICES.clear()
    _VENUE.clear()
    _CHAPEL.clear()
    _FORT_OF.clear()
    _DEAD["key"] = None
    _DEAD["dead"] = frozenset()
    _ROOMS.clear()          # a cached [] from before a town's interiors existed, or another world's ids
    try:
        from db import keep_errands as _ke_rt
        _ke_rt.reset_memo()
    except Exception:
        pass


def reset_memo():
    """Forget everything. Called by tick_engine.configure on a world switch or a restore, and by a
    probe that makes a kin edge or raises a town after the day's table was built. The visitors go
    too (review 2026-11-11): a stale record runs the half's-end eviction against a soul who is on
    no outing in the world just loaded."""
    reset_tables()
    _VISITORS.clear()


def half_of(cid, g_date):
    """'am' | 'pm': a stable hash of (cid, date) halves the household."""
    ordinal = g_date.toordinal() if hasattr(g_date, "toordinal") else int(g_date)
    # a real digest, not crc32: crc32's low bit is LINEAR in the message, so one date change
    # would flip every soul of equal-length ids the same way
    digest = hashlib.md5(f"{cid}|{ordinal}|half".encode()).digest()
    return "am" if digest[0] % 2 == 0 else "pm"


def half_span(half):
    return HALVES["am"] if half == "am" else HALVES["pm"]


# ----------------------------------------------------------------------------- reads
def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _date_of(g_date):
    if g_date is None:
        return None
    if isinstance(g_date, datetime.datetime):
        return g_date.date()
    return g_date


def _age_on(dob, when):
    if not dob or not when:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    try:
        return when.year - dob.year - ((when.month, when.day) < (dob.month, dob.day))
    except Exception:
        return None


def _fort_xy(conn, fort_id):
    rows = _rows(conn, "MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y", {"f": fort_id})
    if rows and rows[0][0] is not None and rows[0][1] is not None:
        return float(rows[0][0]), float(rows[0][1])
    return None


def _close_kin(conn, cids):
    """{cid: {kin_id: kind}}: each soul's living CLOSE kin with the relationship kind - spouse
    (MARRIED_TO), child, parent, sibling. Both edge directions of the parent/child pair are read
    (the world holds IS_PARENT_OF and IS_CHILD_OF both, as kin.py does); grandchildren and the
    soul herself are never in it. A handful of bulk queries whatever the headcount."""
    ids = sorted({c for c in cids if c})
    out = {c: {} for c in ids}
    if not ids:
        return out

    def add(cid, kin, kind):
        if kin and kin != cid and cid in out:
            cur = out[cid].get(kin)
            if cur is None or _KIND_RANK[kind] < _KIND_RANK[cur]:
                out[cid][kin] = kind

    alive = " AND coalesce(k.is_dead, false) = false"
    for cid, kin in _rows(
            conn, "MATCH (c:Character)-[:MARRIED_TO]-(k:Character) WHERE c.id IN $ids"
            + alive + " RETURN DISTINCT c.id, k.id", {"ids": ids}):
        add(cid, kin, "spouse")
    for q in ("MATCH (c:Character)-[:IS_PARENT_OF]->(k:Character) WHERE c.id IN $ids" + alive
              + " RETURN DISTINCT c.id, k.id",
              "MATCH (k:Character)-[:IS_CHILD_OF]->(c:Character) WHERE c.id IN $ids" + alive
              + " RETURN DISTINCT c.id, k.id"):
        for cid, kin in _rows(conn, q, {"ids": ids}):
            add(cid, kin, "child")
    parents = {c: set() for c in ids}          # every parent, living or not (siblings need them)
    for q in ("MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) WHERE c.id IN $ids"
              " RETURN DISTINCT c.id, p.id, coalesce(p.is_dead, false)",
              "MATCH (c:Character)-[:IS_CHILD_OF]->(p:Character) WHERE c.id IN $ids"
              " RETURN DISTINCT c.id, p.id, coalesce(p.is_dead, false)"):
        for cid, pid, dead in _rows(conn, q, {"ids": ids}):
            parents[cid].add(pid)
            if not dead:
                add(cid, pid, "parent")
    all_parents = sorted({p for ps in parents.values() for p in ps})
    if all_parents:
        by_parent = {}
        for q in ("MATCH (p:Character)-[:IS_PARENT_OF]->(k:Character) WHERE p.id IN $ids"
                  + alive + " RETURN DISTINCT p.id, k.id",
                  "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character) WHERE p.id IN $ids"
                  + alive + " RETURN DISTINCT p.id, k.id"):
            for pid, kid in _rows(conn, q, {"ids": all_parents}):
                by_parent.setdefault(pid, set()).add(kid)
        for cid in ids:
            for pid in parents[cid]:
                for sib in by_parent.get(pid, ()):
                    add(cid, sib, "sibling")
    return out


def _kin_houses(conn, fort_id, cids):
    """{cid: {"house","house_name","town","town_name","kind","kin"}} for the ones of `cids` who
    have close kin in a Structure of a Settlement, Village or Hamlet within OUTING_WALK_BOUND_UNITS
    of `fort_id`. The nearest town's house; ties by structure id; in one house the best kind. A soul
    with no such kin is simply absent."""
    import math
    xy = _fort_xy(conn, fort_id)
    if not xy or not cids:
        return {}
    kin_of = _close_kin(conn, cids)
    every = sorted({k for ks in kin_of.values() for k in ks})
    if not every:
        return {}
    where = {}                      # kin id -> (structure id, structure name, town id, town name, dist)
    nodes = {}                      # structure id -> its schedule node dict
    for kid, bid, bname, bx, by, sid, sname, sx, sy in _rows(
            conn,
            "MATCH (k:Character)-[:LOCATED_IN]->(b:LocationNode)<-[:CONTAINS]-(s:LocationNode) "
            "WHERE k.id IN $ids AND b.type = 'Structure' "
            "AND s.type IN ['Settlement', 'Village', 'Hamlet'] "
            "RETURN k.id, b.id, b.name, b.x, b.y, s.id, s.name, s.x, s.y ORDER BY k.id, b.id",
            {"ids": every}):
        if sx is None or sy is None:
            continue
        d = math.hypot(float(sx) - xy[0], float(sy) - xy[1])
        if d <= OUTING_WALK_BOUND_UNITS:
            where.setdefault(kid, (bid, bname, sid, sname, d))
            nodes[bid] = {"id": bid, "name": bname, "type": "Structure", "x": bx, "y": by}
    out = {}
    for cid in sorted(kin_of):
        houses = {}                 # structure id -> [dist, name, town, town name, best rank, kin]
        for kin, kind in kin_of[cid].items():
            w = where.get(kin)
            if not w:
                continue
            bid, bname, sid, sname, d = w
            rec = houses.setdefault(bid, [round(d, 4), bname, sid, sname, 9, []])
            rec[4] = min(rec[4], _KIND_RANK[kind])
            rec[5].append(kin)
        if not houses:
            continue
        bid = min(houses, key=lambda h: (houses[h][0], houses[h][4], h))
        d, bname, sid, sname, rank, kins = houses[bid]
        kind = [k for k, r in _KIND_RANK.items() if r == rank][0]
        out[cid] = {"house": bid, "house_name": bname, "town": sid, "town_name": sname,
                    "kind": kind, "kin": sorted(kins), "node": nodes.get(bid)}
    return out


def _pair_halves(conn, members, ordinal):
    """{cid: "am" | "pm"} for the BOUND ATTENDANTS (a page or handmaid serving a noble): a half-day
    is covered, so it is given only where another of her kind in the household is on duty that
    half. The household's attendants of one kind are put in a date-keyed order and NEIGHBOURS take
    opposite halves (the first of each pair by the pair's own keyed die): every half has someone
    on duty, and the pair changes with the date. A kind with a single attendant has no cover and
    no half-day; a sick one (abed) is out of the order altogether, she covers nobody."""
    out = {}
    by_kind = {}
    for cid, m in members.items():
        by_kind.setdefault(m["key"], []).append(cid)
    for key in sorted(by_kind):
        group = sorted(by_kind[key],
                       key=lambda c: (hashlib.md5(f"{c}|{ordinal}|pairorder".encode()).digest(), c))
        if len(group) < 2:
            continue
        for i, cid in enumerate(group):
            lead = group[i - (i % 2)]               # the first of her pair
            first = "am" if hashlib.md5(f"{lead}|{ordinal}|pairhalf".encode()).digest()[0] % 2 == 0 \
                else "pm"
            out[cid] = first if i % 2 == 0 else ("pm" if first == "am" else "am")
    return out


def _build(conn, fort_id, ordinal):
    """The household's day-level table: {cid: info} for the souls of `fort_id` who are given a
    half-day on date `ordinal`. {} on a day no faith keeps (the cheap, common answer). Side
    product: `_OFFICES[(fort, ordinal)]`, the office-only faiths' servants excused to the chapel."""
    g_date = datetime.date.fromordinal(ordinal)
    table = {}
    offices = _OFFICES[(fort_id, ordinal)] = {}
    if not holy_day.any_day_on(g_date):
        return table
    from db.household_generator import role_key_of
    try:
        from db import lieges
        player = lieges.player_id(conn)
    except Exception:
        player = None
    members = {}
    attendants = {}
    for cid, roles, noble, serves, dob, gender, sick in _rows(
            conn,
            "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
            "(c:Character) WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.serves_cid, ''), "
            "c.dob, c.gender, coalesce(c.sick_until_day, 0) ORDER BY c.id",
            {"f": fort_id}):
        _FORT_OF.setdefault(ordinal, {})[cid] = fort_id
        roles = list(roles or [])
        if "Player" in roles or noble:
            continue
        key = role_key_of(roles)
        if serves:
            # a bound attendant (page, handmaid) of a noble who is NOT the lord: a covered half-day
            # (the lord's own attendant is his errand lane's: never given one)
            if key not in ATTENDANT_KEYS or serves == player:
                continue
        elif key not in OUTING_SERVANT_KEYS:
            continue
        age = _age_on(dob, g_date)
        if age is None or age < MIN_OUTING_AGE:
            continue
        if int(sick or 0) > ordinal:
            continue                                # sick abed: no outing
        rec = {"key": key, "gender": gender or ""}
        if serves:
            attendants[cid] = rec
        else:
            members[cid] = rec
    if not members and not attendants:
        return table
    ids = sorted(set(members) | set(attendants))
    # the faith: OPEN only (a secret faith is not kept openly); its holy day today, full rest,
    # no secret office (a commonly-secret faith keeps its office behind shut doors)
    faith = {}
    for cid, rid in _rows(
            conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
            "WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id", {"ids": ids}):
        faith.setdefault(cid, rid)
    keepers = []
    office_of = {}
    for cid in ids:
        hd = holy_day.day_of(faith.get(cid), g_date)
        if hd and hd["rest"] == "full" and not hd["secret"]:
            keepers.append(cid)
        elif (hd and hd["rest"] != "full" and not hd["secret"]
              and not (hd.get("feast") or {}).get("secular")
              and hd.get("hour") is not None and cid in members):
            office_of[cid] = hd
    if not keepers and not office_of:
        return table
    held = holy_day.confined_among(conn, keepers + sorted(office_of) + sorted(attendants))
    keepers = [c for c in keepers if c not in held]
    import world_clock
    dk = str(g_date)
    # THE OFFICE-ONLY FAITHS: the office's exact liturgical hour at the keep's chapel
    for cid, hd in sorted(office_of.items()):
        if cid in held or (hd.get("feast") or {}).get("secular") or hd.get("hour") is None:
            continue
        o_in = hd["hour"] * 60
        o_out = hd["hour"] * 60 + holy_day.OFFICE_MIN
        offices[cid] = {"cid": cid, "fort": fort_id, "rid": faith.get(cid),
                        "start": o_in, "end": o_out}
    # THE COVERED HALF-DAY: the attendants are paired among ALL the household's attendants of the
    # kind (a partner of another faith is on duty all day, and covers); only the ones whose own
    # faith keeps the day go off, and only in the half the pairing gives them
    # A COVER IS AN ATTENDANT WHO IS THERE (late review 11-12): one in gaol or the stocks, or away
    # on a road journey / mustered / at shire, covers nobody - two handmaids of whom one is held
    # are one, and a lone handmaid has no half-day.
    away_now = _held_now(conn) if attendants else set()
    cover = {c: r for c, r in attendants.items() if c not in held and c not in away_now}
    pair_half = _pair_halves(conn, cover, ordinal) if cover else {}
    keepers = [c for c in keepers if c in members or c in pair_half]
    houses = _kin_houses(conn, fort_id, keepers)
    venue = None
    if any(c not in houses for c in keepers):
        venue = _venue_option(conn, fort_id, g_date)
    for cid in keepers:
        rec = members.get(cid) or attendants[cid]
        half = pair_half.get(cid) or half_of(cid, g_date)
        start, end = half_span(half)
        start += world_clock.phase_jitter(cid, dk, "out_in", -8, 12)
        end += world_clock.phase_jitter(cid, dk, "out_out", -12, 8)
        h = houses.get(cid) or {}
        dest = {"dest_kind": None, "dest_house": None, "dest_room": None}
        town, town_name, node = h.get("town"), h.get("town_name"), h.get("node")
        if h:
            dest = {"dest_kind": DEST_KIN, "dest_house": h.get("house"), "dest_room": None}
        elif venue:
            # the stalls pack up at schedule_model.MARKET_CLOSE_MIN (15:30): the AFTERNOON half
            # goes to a tavern where the town has one, not to stand in a shut market ground
            if venue["market"] and not (half == "pm" and venue["taverns"]):
                place = venue["market"]
            else:
                place = venue["taverns"][
                    int.from_bytes(hashlib.md5(f"{cid}|{ordinal}|venue".encode()).digest()[:4], "big")
                    % len(venue["taverns"])]
            dest = {"dest_kind": place["kind"], "dest_house": place["house"],
                    "dest_room": place["room"]}
            town, town_name, node = venue["town"], venue["town_name"], place["node"]
        table[cid] = {
            "cid": cid, "fort": fort_id, "role_key": rec["key"],
            "gender": rec["gender"], "rid": faith.get(cid),
            "half": half, "start": start, "end": end,
            "attendant": cid in attendants,
            "kin_house": h.get("house"), "house_name": h.get("house_name"),
            "town": town, "town_name": town_name,
            "kin_kind": h.get("kind"), "kin_ids": list(h.get("kin") or ()),
            "house_node": node,
            **dest,
        }
    return table


def _venue_option(conn, fort_id, g_date):
    """Where a servant with no kin walks on her half-day: the NEAREST place (Settlement, Village or
    Hamlet, within OUTING_WALK_BOUND_UNITS of the keep) that has either a market keeping its market
    day today (the market's ground) or a drinking house (its taproom). {"town", "town_name", "market":
    place | None, "taverns": [place]} with place = {"kind", "house", "house_name", "room", "node"};
    None when no such town lies in reach. Memoised per (keep, date)."""
    import math
    key = (fort_id, g_date.toordinal())
    if key in _VENUE:
        return _VENUE[key]
    got = None
    xy = _fort_xy(conn, fort_id)
    if xy:
        from db import venue_life
        from db.schedule_model import _is_market_day
        wv = venue_life.world_venues(conn)
        towns = []
        for sid, sname, sx, sy in _rows(
                conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village', 'Hamlet'] "
                "RETURN s.id, s.name, s.x, s.y ORDER BY s.id"):
            if sx is None or sy is None:
                continue
            d = math.hypot(float(sx) - xy[0], float(sy) - xy[1])
            if d <= OUTING_WALK_BOUND_UNITS:
                towns.append((round(d, 4), sid, sname))
        for _d, sid, sname in sorted(towns):
            taverns = [{"kind": DEST_TAVERN, "house": v["sid"], "house_name": v["name"],
                        "room": v["taproom"],
                        "node": {"id": v["sid"], "name": v["name"], "type": "Structure",
                                 "x": v["x"], "y": v["y"]}}
                       for v in sorted(wv["by_settlement"].get(sid, ()), key=lambda v: v["sid"])]
            market = None
            if _is_market_day(sid, g_date):
                market = _market_place(conn, sid)
            if market or taverns:
                got = {"town": sid, "town_name": sname, "market": market, "taverns": taverns}
                break
    _VENUE[key] = got
    return got


def _market_place(conn, settlement_id):
    """The town's Market structure as a place (its 'Market Ground' room), or None."""
    import json
    for bid, bname, bx, by, blob in _rows(
            conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' RETURN b.id, b.name, b.x, b.y, b.blob ORDER BY b.id",
            {"s": settlement_id}):
        try:
            sub = (json.loads(blob) if blob else {}).get("charter_subcategory")
        except (TypeError, ValueError):
            sub = None
        if sub != "Market":
            continue
        rooms = _rows(conn, "MATCH (b:LocationNode {id: $b})-[:CONTAINS]->(r:LocationNode) "
                      "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"b": bid})
        if not rooms:
            continue
        room = next((r[0] for r in rooms if r[1] == "Market Ground"), rooms[0][0])
        return {"kind": DEST_MARKET, "house": bid, "house_name": bname, "room": room,
                "node": {"id": bid, "name": bname, "type": "Structure", "x": bx, "y": by}}
    return None


def _table(conn, fort_id, g_date):
    key = (fort_id, g_date.toordinal())
    tab = _TABLES.get(key)
    if tab is None:
        if len(_TABLES) > 64:
            _TABLES.clear()
            _OFFICES.clear()
            _VENUE.clear()
        tab = _TABLES[key] = _build(conn, fort_id, g_date.toordinal())
    return tab


def _fort_of_cid(conn, cid, g_date):
    """The Fortification whose household `cid` belongs to (LOCATED_IN a Structure of a fort), or
    None. Remembered for the day by the tables."""
    ordinal = g_date.toordinal()
    got = _FORT_OF.get(ordinal, {}).get(cid)
    if got:
        return got
    rows = _rows(
        conn,
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character {id: $c}) "
        "WHERE b.type = 'Structure' AND f.type = 'Fortification' RETURN f.id ORDER BY f.id",
        {"c": cid})
    return rows[0][0] if rows else None


def kin_house(conn, cid, fort_id=None):
    """Where her close kin live, whatever the day: {"house", "house_name", "town", "town_name",
    "kind", "kin"} or None (no living close kin in a Settlement or Village house within the walk
    bound of her keep). Not memoised: the day's table is (day_off)."""
    if fort_id is None:
        rows = _rows(
            conn,
            "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-"
            "(c:Character {id: $c}) WHERE b.type = 'Structure' AND f.type = 'Fortification' "
            "RETURN f.id ORDER BY f.id", {"c": cid})
        fort_id = rows[0][0] if rows else None
    if not fort_id:
        return None
    return _kin_houses(conn, fort_id, [cid]).get(cid)


# ----------------------------------------------------------------------------- the oracle
def day_off(conn, cid, g_date, fort_id=None):
    """Her half-day today, or None: {"half", "start", "end", "kin_house", "house_name", "town",
    "town_name", "kin_kind", "kin_ids", "gender", "rid", "fort", "role_key", "cid"}. Day-level
    only: it does not look at the minute, a talk, or a road - those are away_now's and the
    movers'. `kin_house` is None for a servant with no kin the walk reaches (she spends her half
    off duty in the keep). Memoised per (fort, date); `reset_memo` clears it."""
    g_date = _date_of(g_date)
    if g_date is None or not cid or not holy_day.any_day_on(g_date):
        return None
    fort_id = fort_id or _fort_of_cid(conn, cid, g_date)
    if not fort_id:
        return None
    return _table(conn, fort_id, g_date).get(cid)


def _dead_kin(conn, fort_id, g_date, minute, tab):
    """The ids among the day's matched kin who have died - asked once a game minute, so a kin
    who dies since the morning no longer draws her down (and no meal is credited at his
    table)."""
    key = (fort_id, g_date.toordinal(), int(minute))
    if _DEAD["key"] == key:
        return _DEAD["dead"]
    ids = sorted({k for i in tab.values() if i["kin_house"] for k in i["kin_ids"]})
    dead = frozenset()
    if ids:
        dead = frozenset(r[0] for r in _rows(
            conn, "MATCH (k:Character) WHERE k.id IN $ids "
            "AND coalesce(k.is_dead, false) = true RETURN k.id", {"ids": ids}))
    _DEAD["key"] = key
    _DEAD["dead"] = dead
    return dead


def _held_now(conn):
    """The household souls another engine has away or committed this minute: on a journey, in the
    standing party mustered for the lord's trip, summoned to the shire, in render day's hall."""
    held = set()
    try:
        import tick_engine
        from db import journey_runtime
        held |= set(journey_runtime.travelling_cids(tick_engine._load_journeys()))
    except Exception:
        pass
    try:
        import travel_api
        p = travel_api._load_pending()
        if p:
            party = ((p.get("row") or {}).get("party")) or {}
            held |= set(party.get("companions") or ())
            held |= set(party.get("knights") or ())
            held |= set(party.get("guards") or ())
    except Exception:
        pass
    try:
        from db import shire_session
        held |= set(shire_session.away_cids(conn))
    except Exception:
        pass
    try:
        from db import render_day
        held |= set(render_day.away_cids(conn))
    except Exception:
        pass
    return held


def _in_half(info, minute):
    return info["start"] <= int(minute) < info["end"]


def away_cids(conn, fort_id, g_date, minute, overrides=None):
    """The household souls of `fort_id` who are OUT of the keep at `minute` of `g_date`: those
    with a half-day today, in their half, with living kin in a town the walk reaches. The cheap
    answer is the common one (no faith's day today, or outside 08:00-18:00): a set and no query."""
    g_date = _date_of(g_date)
    if g_date is None or not fort_id:
        return set()
    minute = int(minute)
    if not (HALF_START - 10 <= minute < HALF_END + 10) or not holy_day.any_day_on(g_date):
        return set()
    tab = _table(conn, fort_id, g_date)
    cand = {c for c, i in tab.items() if i["dest_house"] and _in_half(i, minute)}
    if not cand:
        return set()
    try:
        from db import conditions as _c
        d_ord = g_date.toordinal()
        if _c.besieged_at_safe(conn, fort_id, d_ord) or any(_c.besieged_at_safe(conn, t, d_ord) for t in {tab[c]["town"] for c in cand if tab[c].get("town")}):
            cand = {c for c in cand if not _c.crosses_siege(conn, fort_id, tab[c].get("town") or tab[c]["dest_house"], d_ord)}
            if not cand: return set()
    except Exception:
        pass
    dead = _dead_kin(conn, fort_id, g_date, minute, tab)
    # a kin visit is dropped when every kin she was bound for has died; a market or tavern has no kin
    cand = {c for c in cand if tab[c]["dest_kind"] != DEST_KIN
            or any(k not in dead for k in tab[c]["kin_ids"])}
    if cand:
        cand -= _held_now(conn)
    if cand:
        # calm-tide: a soul the story holds this minute (in the gaol, staged at a beat, abed
        # gravely ill) is not out at her kin's. Exposed when New Year made 1 Jan a rest day
        # (door_law_probe: a gaoled servant walked out on her half-day); true of any feast.
        if overrides is not None:
            cand -= set(overrides)
        else:
            try:
                from db import drama_engine as _de_ho
                cand -= set(_de_ho.live_overrides(conn, fort_id))
            except Exception:
                pass
    return cand


def off_duty_cids(conn, fort_id, g_date, minute):
    """The household souls in their half-day who stay in the keep (no kin the walk reaches, or
    kin gone): off duty at the castle's own off-duty places. A set."""
    g_date = _date_of(g_date)
    if g_date is None or not fort_id:
        return set()
    minute = int(minute)
    if not (HALF_START - 10 <= minute < HALF_END + 10) or not holy_day.any_day_on(g_date):
        return set()
    tab = _table(conn, fort_id, g_date)
    in_half = {c for c, i in tab.items() if _in_half(i, minute)}
    if not in_half:
        return set()
    away = away_cids(conn, fort_id, g_date, minute)
    return {c for c in in_half if c not in away} - _held_now(conn)


def away_now(conn, cid, g_date, minute, fort_id=None):
    """Her day_off record when she is OUT of the keep at `minute` (day_off AND in her half AND kin
    to go to), else None. Only these souls leave."""
    g_date = _date_of(g_date)
    info = day_off(conn, cid, g_date, fort_id)
    if not info or not info["dest_house"] or not _in_half(info, minute):
        return None
    if cid in away_cids(conn, info["fort"], g_date, minute):
        return info
    return None


def status_now(conn, cid, g_date, minute, fort_id=None):
    """('away' | 'off', info) for a soul in her half-day right now, or None: 'away' is on her way
    to or at her kin's, 'off' is off duty in the keep. The schedule's one question."""
    g_date = _date_of(g_date)
    info = day_off(conn, cid, g_date, fort_id)
    if not info or not _in_half(info, minute):
        return None
    away = away_cids(conn, info["fort"], g_date, minute)
    if cid in away:
        return "away", info
    if cid in _held_now(conn):
        return None
    return "off", info


def activity_now(conn, cid, g_date, minute, fort_id=None):
    """The schedule label for her half-day right now, or None."""
    st = status_now(conn, cid, g_date, minute, fort_id)
    if not st:
        return None
    kind, info = st
    return label(info["gender"], info["town_name"] if kind == "away" else None,
                 info["dest_kind"] or DEST_KIN)


def _now_split(conn):
    try:
        from db import drama_engine
        now = int(drama_engine.now_abs(conn))
    except Exception:
        return None
    if now < 1440:
        return None
    d_ord, minute = divmod(now, 1440)
    return datetime.date.fromordinal(d_ord), minute


def away_now_cids(conn, fort_id, overrides=None):
    """away_cids for the clock as it stands now (the callers that have no date at hand)."""
    got = _now_split(conn)
    return away_cids(conn, fort_id, got[0], got[1], overrides=overrides) if got else set()


def sets_at(conn, fort_id, now_abs):
    """(away, off_duty) at the absolute minute `now_abs`: no clock read, and no query on a day
    that is not a holy day or an hour outside 08:00-18:00."""
    now_abs = int(now_abs)
    if now_abs < 1440:
        return set(), set()
    d_ord, minute = divmod(now_abs, 1440)
    g_date = datetime.date.fromordinal(d_ord)
    return (away_cids(conn, fort_id, g_date, minute),
            off_duty_cids(conn, fort_id, g_date, minute))


def now_sets(conn, fort_id):
    """(away, off_duty) for the clock as it stands now, one clock read: the castle pass's pair."""
    got = _now_split(conn)
    if not got:
        return set(), set()
    return (away_cids(conn, fort_id, got[0], got[1]),
            off_duty_cids(conn, fort_id, got[0], got[1]))


def off_duty_now_cids(conn, fort_id):
    """off_duty_cids for the clock as it stands now."""
    got = _now_split(conn)
    return off_duty_cids(conn, fort_id, got[0], got[1]) if got else set()


# ----------------------------------------------------------------------------- the office's hour
# A servant of an OFFICE-ONLY faith (the day is a working day: only the office is kept) is excused
# for the office's hour to the keep's chapel. The castle pass takes it as a low override (below a
# lord's word, the valet shadow and the story), so the usual room cap, avoid orders and door law
# still govern her walk; the schedule says "At the holy office" meanwhile.
def chapel_of(conn, fort_id):
    """The keep's chapel room (the grounds chapel's sanctuary, else the keep's own chapel room), or
    None when this keep has none. Memoised for the process (the buildings do not move)."""
    if fort_id in _CHAPEL:
        return _CHAPEL[fort_id]
    room = None
    try:
        from db import bodies
        room = bodies._chapel_only_for_fort(conn, fort_id)
    except Exception:
        room = None
    if room:                       # a keep with no chapel YET is asked again (a lot materialised later)
        _CHAPEL[fort_id] = room
    return room


def office_info(conn, cid, g_date, minute, fort_id=None):
    """Her office record ({"cid", "fort", "rid", "start", "end"}) when `minute` is inside the hour
    of her faith's office today and she is of an office-only faith, else None. Cheap gate first."""
    g_date = _date_of(g_date)
    if g_date is None or not cid or not holy_day.any_day_on(g_date):
        return None
    fort_id = fort_id or _fort_of_cid(conn, cid, g_date)
    if not fort_id:
        return None
    _table(conn, fort_id, g_date)
    rec = _OFFICES.get((fort_id, g_date.toordinal()), {}).get(cid)
    if rec and rec["start"] <= int(minute) < rec["end"]:
        return rec
    return None


def office_now(conn, cid, g_date, minute, fort_id=None):
    """office_info, less the ones another engine holds this minute (on a journey, mustered, in the
    shire) and the ones the keep has no chapel to send."""
    rec = office_info(conn, cid, g_date, minute, fort_id)
    if not rec or cid in _held_now(conn) or not chapel_of(conn, rec["fort"]):
        return None
    return rec


def office_overrides(conn, fort_id, g_date, hour):
    """{cid: chapel room} for the keep's servants whose faith's office hour is `hour` of `g_date`:
    the castle pass's override for the hour (it works at hour granularity, as castle_room_target
    does). {} on the common day, and for a keep with no chapel."""
    g_date = _date_of(g_date)
    if g_date is None or not fort_id or not holy_day.any_day_on(g_date):
        return {}
    _table(conn, fort_id, g_date)
    offices = _OFFICES.get((fort_id, g_date.toordinal()))
    if not offices:
        return {}
    cand = [c for c, r in offices.items() if r["start"] <= int(hour) * 60 < r["end"]]
    if not cand:
        return {}
    room = chapel_of(conn, fort_id)
    if not room:
        return {}
    held = _held_now(conn)
    return {c: room for c in sorted(cand) if c not in held}


def active_in_window(conn, fort_id, g_date, start_min, end_min):
    """Household cids of `fort_id` whose half-day or office overlaps `[start_min, end_min)` on
    `g_date` (outings takes priority over keep_errands when a market day falls on a holy day)."""
    g_date = _date_of(g_date)
    if g_date is None or not fort_id or not holy_day.any_day_on(g_date):
        return set()
    tab = _table(conn, fort_id, g_date)
    lo, hi = int(start_min), int(end_min)
    out = {c for c, i in tab.items() if i["start"] < hi and i["end"] > lo}
    for c, r in (_OFFICES.get((fort_id, g_date.toordinal())) or {}).items():
        if r["start"] < hi and r["end"] > lo:
            out.add(c)
    return out


# ----------------------------------------------------------------------------- the castle lets them go
# Leaving is STATELESS: the oracle says who is away this minute, and castle_tick walks out whoever
# the map still shows in the keep (the shire_session.kin_tick / render_day.on_tick pattern:
# send_to(..., None, ...) - on foot where the lord can see, at once where he cannot - never a skip
# set alone, which would leave her standing in the kitchen on the map). Coming back is the castle
# pass's own: she is in the roster, no longer in the away set, and is placed on the rota.
def _under_fort(conn, loc, fort_id):
    if not loc:
        return False
    if loc == fort_id:
        return True
    from db import idle_engine as ie
    return ie.fort_of_room(conn, loc) == fort_id


def _names(conn, cids):
    cids = sorted({c for c in cids if c})
    if not cids:
        return {}
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": cids})}


def _feet_held():
    """Whose feet another engine owns this minute (the parley, an errand, a search, a tail), less
    the ones merely WALKING (a rota walk is replaced by the way out; one already on the way out is
    left to finish)."""
    try:
        import tick_engine
        from db import idle_engine as ie
        return set(tick_engine._feet_held()) - set(ie.walking_cids())
    except Exception:
        return set()


def _in_lords_talk(cid):
    try:
        from db import council_session as cs
        return bool(cs.in_the_lords_talk(cid))
    except Exception:
        return False


def castle_tick(conn, fort_id, now_abs, locations):
    """Walk out the household souls of `fort_id` whose half-day has begun and who still stand in
    the keep on the map. Held while the lord is talking with her (the talk comes first, she goes
    when it ends). Never raises. Returns {'out': [cids]}."""
    done = {"out": []}
    try:
        if not fort_id or locations is None or int(now_abs) < 1440:
            return done
        d_ord, minute = divmod(int(now_abs), 1440)
        if not (HALF_START <= minute < HALF_END):
            return done
        g_date = datetime.date.fromordinal(d_ord)
        if not holy_day.any_day_on(g_date):
            return done
        away = away_cids(conn, fort_id, g_date, minute)
        stand = sorted(c for c in away if locations.get(c))
        if not stand:
            return done
        from db import idle_engine as ie
        held = _feet_held()
        names = _names(conn, stand)
        for cid in stand:
            if not _under_fort(conn, locations.get(cid), fort_id):
                continue                       # already out of the keep (a town house, the road)
            if cid in held or _in_lords_talk(cid):
                continue                       # the talk, the errand, the search come first
            res = ie.send_to(conn, fort_id, cid, names.get(cid, ""), None, "", locations,
                             now_abs, why="outing")
            if res in ("walk", "placed"):
                done["out"].append(cid)
    except Exception as exc:
        print(f"[outings] castle tick skipped: {exc}")
    return done


def _forts_in_play(conn, locations):
    """The keeps whose households the half-day concerns this minute: the lord's seat, the keep he
    stands in when it is another's, and any keep whose table today's passes have already built."""
    from db import moot_session as ms
    from db import word
    forts = []
    pid = ms._player_id(conn)
    if pid:
        seat = word.seat_of(conn, pid)
        if seat:
            forts.append(seat)
        here_loc = (locations or {}).get(pid)
        if here_loc:
            from db import idle_engine as ie
            here = ie.fort_of_room(conn, here_loc)
            if here and here not in forts:
                forts.append(here)
    # ...and any keep whose table today's passes have already built (the docstring's third
    # clause, which was never written - review 2026-11-11): a neighbouring keep whose servants
    # the lord watched walk out at 08:30 does not drop out of the half-day when he rides on to
    # the town they are walking to. Empty tables (no servant has a half-day) add nothing.
    got = _now_split(conn)
    if got:
        today = got[0].toordinal()
        for (fort_id, ordinal), tab in sorted(_TABLES.items()):
            if ordinal == today and tab and fort_id not in forts:
                forts.append(fort_id)
    return forts


def _crossing(prev_abs, now_abs):
    """The half-ends (13:00, 18:00) that fall in the interval (prev_abs, now_abs]: [(day ordinal,
    minute of the day, absolute minute)]."""
    out = []
    if now_abs <= prev_abs:
        return out
    for d_ord in range(max(1, int(prev_abs) // 1440), int(now_abs) // 1440 + 1):
        for m in (HALF_MID, HALF_END):
            if prev_abs < d_ord * 1440 + m <= now_abs:
                out.append((d_ord, m, d_ord * 1440 + m))
    return out


# What a meal at her kin's table gives her at the half's end: company (a servant eats among her
# own) and, where the kin is her spouse or child, love; the board's hunger (100). A child's love
# bar is not a bar (needs.fill leaves it alone).
KIN_MEAL_SOCIAL = 20
KIN_MEAL_LOVE = 10


def venue_price(conn, info):
    """(price in pence, good key) of what a servant buys at her market or tavern, or (0, None) when
    the house keeps no counter / no price. The market's loaf is the shelf's list price
    (trade_engine), the tavern's cup the house's price (venue_menu: place and quality, not gentry)."""
    house = info["dest_house"]
    if info["dest_kind"] == DEST_MARKET:
        from db import trade_engine as te
        ctxt = te.shop_of(conn, house)
        if not ctxt or ctxt.get("frozen"):
            return 0, None
        price = int(te._retail_list_price(ctxt, MARKET_GOOD))
        del ctxt              # a held shop_of context must never straddle a till write (purse.py)
        return price, MARKET_GOOD
    if info["dest_kind"] == DEST_TAVERN:
        from db import venue_menu
        return int(venue_menu.unit_price(conn, house, TAVERN_GOOD)), TAVERN_GOOD
    return 0, None


def _pay_venue(conn, cid, info):
    """She pays for her loaf or cup: from her own purse to the house's till (lodging.pay_till,
    strict: a house with no till pays its keeper's purse, with neither nothing moves - coin is
    never burnt). True when she paid. No coin, no cup."""
    try:
        price, good = venue_price(conn, info)
        if price <= 0:
            return False
        from db import lodging
        what = "a loaf at the market" if good == MARKET_GOOD else "a cup at the tavern"
        paid = lodging.pay_till(conn, cid, info["dest_house"], price,
                                f"{what}, on her half-day", strict=True)
        return paid >= price
    except Exception as exc:
        print(f"[outings] {cid}'s purchase skipped: {exc}")
        return False


def credit_kin_meals(conn, prev_abs, now_abs, forts):
    """The half's END, on the CLOCK, wherever the lord is: each soul who spent her half at her kin's
    ate there (at the market or the tavern: only if she paid for it, `_pay_venue`). Credited on the interval crossing prev < end <= now, for LIVE souls only
    (needs.set_level writes even a dark soul), stamped last_meal_min = the exact boundary so the
    castle's 18:00 second sitting does not feed her a second supper at her return. Idempotent
    (a soul stamped at or after the boundary is skipped). Returns [cids]."""
    credited = []
    prev_i, now_i = int(prev_abs), int(now_abs)
    if now_i <= prev_i:
        return credited
    for d_ord in range(max(1, prev_i // 1440), now_i // 1440 + 1):
        g_date = datetime.date.fromordinal(d_ord)
        if not holy_day.any_day_on(g_date):
            continue
        for fort in forts:
            tab = _table(conn, fort, g_date)
            if not tab:
                continue
            by_end = {}
            for _c, _rec in tab.items():
                _em = int(_rec.get("end") or 0)
                if prev_i < d_ord * 1440 + _em <= now_i:
                    by_end.setdefault(_em, []).append(_c)
            for end_min in sorted(by_end):
                end_abs = d_ord * 1440 + end_min
                away_at_end = away_cids(conn, fort, g_date, end_min - 1)
                went = [c for c in sorted(by_end[end_min]) if c in away_at_end]
                if not went:
                    continue
                from db import needs
                live = needs._live_map(conn, went)
                # BANKED SOULS EAT TOO (review 2026-11-11): the castle pump's league keeps a servant
                # on her half-day out of the keep, so her bars are banked when her half begins (the
                # clock path strips her from the roster, and priority_queue now holds her out on
                # the pulse path as well) - a table that fed only the LIVE would feed nobody. A
                # banked soul's banked values take the meal; one never switched on (bars anchored
                # at 0, a placeholder) is nobody's to feed.
                banked = needs._banked_map(conn, [c for c in went if c not in live])
                # A servant the castle league never switched on (bars anchored at 0) still spent the
                # half at the market or the tavern and PAID there (late review 11-12): her purchase
                # and her last_meal stamp are real whether or not her bars are; only the bar write is
                # skipped for her.
                loose = {}
                for _cid, _lm in _rows(
                        conn, "MATCH (c:Character) WHERE c.id IN $ids "
                              "RETURN c.id, coalesce(c.last_meal_min, 0)",
                        {"ids": [c for c in went if c not in live and c not in banked]}):
                    loose[_cid] = int(_lm or 0)
                for cid in went:
                    if cid in live:
                        last_meal = live[cid]
                    elif cid in banked:
                        last_meal = banked[cid]
                    elif cid in loose and tab[cid]["dest_kind"] in (DEST_MARKET, DEST_TAVERN):
                        last_meal = loose[cid]
                    else:
                        continue          # a kin's table feeds nobody whose bars were never switched on
                    if last_meal >= end_abs:
                        continue
                    info = tab[cid]
                    hunger, social, love, why = 100, KIN_MEAL_SOCIAL, 0, "a meal with her kin"
                    if info["dest_kind"] == DEST_KIN:
                        love = KIN_MEAL_LOVE if info["kin_kind"] in ("spouse", "child") else 0
                    else:
                        # A MARKET OR A TAVERN: she eats only if she PAID, out of her own purse, to the
                        # house's till (the table, the till and the coin are real: never minted)
                        if not _pay_venue(conn, cid, info):
                            continue
                        hunger, social = VENUE_MEAL_HUNGER, VENUE_MEAL_SOCIAL
                        why = "a loaf at the market" if info["dest_kind"] == DEST_MARKET \
                            else "a cup at the tavern"
                        # a loaf never LOWERS a bar that is already fuller than it
                        try:
                            if cid in live:
                                hunger = max(hunger, int((needs.read(conn, cid, end_abs) or {})
                                                         .get("hunger") or 0))
                            elif cid in banked:
                                _hr = _rows(conn, "MATCH (c:Character {id: $id}) "
                                                  "RETURN coalesce(c.need_hunger, 70)", {"id": cid})
                                hunger = max(hunger, int(_hr[0][0] or 0)) if _hr else hunger
                        except Exception as exc:
                            print(f"[outings] {cid}'s hunger unread: {exc}")
                    if cid not in live and cid not in banked:
                        pass             # un-anchored bars: nothing to write but the meal stamp below
                    elif cid in live:
                        needs.set_level(conn, cid, end_abs, hunger=hunger)
                        needs.fill(conn, cid, end_abs, why=why, social=social, love=love)
                    else:
                        needs.credit_banked(conn, cid, end_abs, hunger=hunger,
                                            social=social, love=love)
                    conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = $t",
                                 {"id": cid, "t": end_abs})
                    credited.append(cid)
    return credited


def on_tick(conn, now_abs, locations, minutes=0):
    """The schedule pass's hook, wherever the lord stands: walk out the souls whose half has begun
    (the keep he sleeps in, and the one he is standing in when it is another's) and credit the
    kin meals of the halves that ended across this stride."""
    out = {"out": [], "fed": []}
    try:
        now_abs = int(now_abs)
        if now_abs < 1440 or locations is None:
            return out
        minute = now_abs % 1440
        prev_abs = now_abs - max(0, int(minutes or 0))
        in_window = (HALF_START - 12) <= minute < (HALF_END + 12)
        holy_days = [d for d in range(max(1, prev_abs // 1440), now_abs // 1440 + 1)
                     if holy_day.any_day_on(datetime.date.fromordinal(d))]
        ends = any(
            now_abs > prev_abs and prev_abs < d * 1440 + m + 16 and now_abs >= d * 1440 + m - 16
            for d in holy_days for m in (HALF_MID, HALF_END))
        if (not in_window and not ends) or not holy_days:
            return out
        forts = _forts_in_play(conn, locations)
        if in_window and (now_abs // 1440) in holy_days:
            for fort in forts:
                out["out"] += castle_tick(conn, fort, now_abs, locations)["out"]
        if ends:
            out["fed"] = credit_kin_meals(conn, prev_abs, now_abs, forts)
    except Exception as exc:
        print(f"[outings] tick skipped: {exc}")
    return out


# ----------------------------------------------------------------------------- the town receives them
# Only while the lord is in that town (a town not in play is not simulated): the visitor is placed
# in `character_locations` in her kin's house - written or thin alike, the house's entrance room,
# ROOM_CAP honoured - and NEVER re-anchored (her LOCATED_IN stays the keep). At her half's end she
# leaves the map again (the castle pass takes her back when the lord is in the keep). The town
# pass's own `residents` list and its rng are untouched (venue_life_probe pins them).
_VISITORS = {}          # cid -> {"house", "town", "fort"}: who this process placed in a house
_ROOMS = {}             # house id -> [room ids]


def _house_rooms(conn, house_id):
    got = _ROOMS.get(house_id)
    if got is None:
        got = _ROOMS[house_id] = [r[0] for r in _rows(
            conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": house_id})]
    return got


def _visitor_infos(conn, locations, now_abs):
    """{cid: info} for every household soul of the keeps in play who is out of her keep right now."""
    d_ord, minute = divmod(int(now_abs), 1440)
    if d_ord < 1:
        return {}
    g_date = datetime.date.fromordinal(d_ord)
    if not (HALF_START <= minute < HALF_END) or not holy_day.any_day_on(g_date):
        return {}
    out = {}
    for fort in _forts_in_play(conn, locations):
        tab = _table(conn, fort, g_date)
        for cid in away_cids(conn, fort, g_date, minute):
            out[cid] = tab[cid]
    return out


def _place_visitor(conn, cid, info, locations, now_abs, held):
    """Put one visiting soul in her kin's house (its entrance room, else the first with space).
    True when she stands in the house afterwards."""
    house = info["dest_house"]
    rooms = _house_rooms(conn, house)
    if not rooms:
        return False
    cur = locations.get(cid)
    if cur in rooms:
        _VISITORS[cid] = {"house": house, "town": info["town"], "fort": info["fort"]}
        return True
    if cid in held or _in_lords_talk(cid):
        return False
    import move_engine
    from tick_engine import ROOM_CAP
    # a kin's house: its entrance room; a market's ground / a tavern's taproom: that room
    target = info.get("dest_room")
    if target not in rooms:
        target = move_engine.entrance_room_of(house)
    if target not in rooms:
        target = rooms[0]
    counts = {}
    for loc in locations.values():
        counts[loc] = counts.get(loc, 0) + 1
    if counts.get(target, 0) >= ROOM_CAP:
        spare = [r for r in rooms if counts.get(r, 0) < ROOM_CAP]
        if not spare:
            return False                    # the house is full: she waits outside the map
        target = spare[0]
    from db import idle_engine as ie
    res = ie.send_to(conn, info["fort"], cid, _names(conn, [cid]).get(cid, ""), target, "",
                     locations, now_abs, why="outing_in")
    if res in ("placed", "walk", "already"):
        _VISITORS[cid] = {"house": house, "town": info["town"], "fort": info["fort"]}
        return True
    return False


def town_tick(conn, settlement_id, now_abs, locations):
    """The town side, while the lord stands in `settlement_id`: place the souls whose kin's house is
    here (placeholders too), and at their half's end walk them off the map again - held while the
    lord is talking with them. Never raises. Returns {'in': [...], 'out': [...]}."""
    done = {"in": [], "out": []}
    try:
        if locations is None or not settlement_id:
            return done
        now_abs = int(now_abs)
        if not _VISITORS and not (HALF_START <= now_abs % 1440 < HALF_END):
            return done
        infos = _visitor_infos(conn, locations, now_abs)
        here = {c: i for c, i in infos.items() if i["town"] == settlement_id}
        held = _feet_held() if (here or _VISITORS) else set()
        for cid in sorted(here):
            if _place_visitor(conn, cid, here[cid], locations, now_abs, held):
                done["in"].append(cid)
        # the half's end: the ones this process placed here who are no longer due
        for cid, rec in sorted(_VISITORS.items()):
            if rec["town"] != settlement_id or cid in here:
                continue
            rooms = _house_rooms(conn, rec["house"])
            cur = locations.get(cid)
            if cur not in rooms:
                _VISITORS.pop(cid, None)    # she has gone from the house another way
                continue
            if cid in held or _in_lords_talk(cid):
                continue                    # the talk first: she leaves when it ends
            from db import idle_engine as ie
            ie.send_to(conn, rec["fort"], cid, _names(conn, [cid]).get(cid, ""), None, "",
                       locations, now_abs, why="outing_back")
            done["out"].append(cid)
            if not locations.get(cid):
                _VISITORS.pop(cid, None)
                # she is off the map (her LOCATED_IN is still the keep): bank her bars now, not
                # at the next pulse - a lord who Waits or sleeps first would leave them running
                # with no pass feeding or bedding a soul who is nowhere (review 2026-11-11)
                try:
                    from db import needs as _needs_tt
                    _needs_tt.deactivate(conn, cid, now_abs)
                except Exception as exc:
                    print(f"[outings] bars of {cid} not banked: {exc}")
    except Exception as exc:
        print(f"[outings] town tick skipped: {exc}")
    return done


def seed_visitors(conn, house_id, locations, parley_members=()):
    """Stand this house's visiting servants in it NOW - the door's own question (a knock right
    after the lord rides in, before a town tick has run; a room entered on a reload). Returns the
    number placed."""
    moved = 0
    try:
        if not house_id or locations is None:
            return 0
        from db import drama_engine
        now_abs = int(drama_engine.now_abs(conn))
        infos = _visitor_infos(conn, locations, now_abs)
        mine = {c: i for c, i in infos.items() if i["dest_house"] == house_id}
        for cid in sorted(mine):
            if cid in (parley_members or ()):
                continue
            if _place_visitor(conn, cid, mine[cid], locations, now_abs, set()):
                moved += 1
    except Exception as exc:
        print(f"[outings] visitors not seeded: {exc}")
    return moved


def is_visit_label(activity):
    """Is this schedule activity the half-day label of a soul at her kin's? (For the readers that
    must not fall back to the castle oracle for her.)"""
    a = str(activity or "")
    return a.startswith("On ") and "half-day, " in a
