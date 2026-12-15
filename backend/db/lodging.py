"""
lodging.py — who holds which bed of which inn tonight (Living Inn epic, phase G).

THE LEDGER lives in GameState.lodging (JSON), the door_state / pose_store
pattern, and NOT on the structure's blob: trade_engine rewrites a structure's
WHOLE blob from the copy shop_of loaded, so a booking written there would be
clobbered by the next sale. A booking is keyed on the structure id plus the
room's NAME — never a room uuid, because interior resets DETACH-DELETE every
Room and re-mint ids (door_state's rule):

    {id, structure_id, room_name, renter_cid, party:[cid..], from_min,
     until_min, price, lodging}

`from_min` / `until_min` are ABSOLUTE game minutes (day ordinal x 1440 + the
clock, drama_engine.now_abs). A lease runs from the minute it is taken to the
next noon at least LEASE_MIN_MIN away (a night's lease is "to 12:00 tomorrow"; a
lease taken in the small hours is "to 12:00 today"). A private chamber has ONE
holder at a time; the Common Loft is a commons (any number of parties).

THE FOUR LODGINGS (what a party can ask for):
    loft          everyone in the Common Loft, a bed (`bed_loft`) a head
    lord_private  the lord in a private chamber (`room_private`), the rest in
                  the loft            <- THE DEFAULT
    all_private   a chamber per two heads (as many as are free), the rest in
                  the loft
    best          the lord in the best chamber (`room_best`, only a house that
                  keeps one), the rest in the loft
A choice the house cannot give (no free chamber, no best room) degrades one
step down — best -> lord_private -> loft — and the result says so.

PRICES are trade_catalog.price_of: the anchor price x the county's local
factor x the house's grade (venues.PROFILES grade_mult), and x GENTRY_MULT for
a guest the keeper takes for gentry (the user, 2026-10-04: "going plainly").
Every price function takes an optional `gentry` flag, False = the common price
(the planner's pre-arrival view quotes that, never knowing who the keeper will
take him for). The two places a keeper meets the lord set it themselves, from
recognition.sees_lord(keeper, lord): the counter rental (rent_at_counter) and
booking on arrival (lodge_party_at_halt). A booking remembers the flag
(`gentry` on the ledger record and on the stop's `lodged` record) so the dusk
vignette and the change-of-lodging refund rule price against the same footing
as the coin already paid. Supper stays at the common price (travel_api prices
it; supper_cost / pay_supper take the flag for when that call is wired). Coin
goes to the
innkeeper's TILL (purse.pay(..., to=("till", structure_id))): the shop is
opened FIRST (trade_engine.shop_of seeds the till) and the context is dropped
before the till is written — see purse.py's docstring on why a shop_of ctxt is
never held across a till write.

Store functions take `conn=` (default: the connection configure() was given),
so a prompt builder with no connection in hand can still ask
`held_rooms(structure_id, None)`.
"""
import datetime
import json
import math

from db import finance_model as fm
from db import purse
from db import trade_catalog as tc
from db import venues
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

LOFT, LORD_PRIVATE, ALL_PRIVATE, BEST = "loft", "lord_private", "all_private", "best"
LODGINGS = (LOFT, LORD_PRIVATE, ALL_PRIVATE, BEST)
DEFAULT_LODGING = LORD_PRIVATE      # today's "beds for all" bought the lord a chamber too
LABELS = {
    LOFT: "Loft for all",
    LORD_PRIVATE: "A chamber for you",
    ALL_PRIVATE: "Chambers for all",
    BEST: "The best chamber",
}
KIND_LABELS = {
    "alehouse": "Alehouse", "inn": "Inn", "coaching_inn": "Coaching inn",
    "great_tavern": "Great tavern",
}

# The room names venues.plan_inn gives (the literals live there).
LOFT_NAME = "Common Loft"
BEST_NAME = "Best Chamber"
GUEST_ROLE = "guest_chamber"

HEADS_PER_CHAMBER = 2
NOON = 12 * 60
LEASE_MIN_MIN = 3 * 60          # a lease is never shorter than this
_MAX_BOOKINGS = 400

# What each choice falls back to when the house cannot give it.
_FALLBACK = {BEST: (BEST, LORD_PRIVATE, LOFT),
             ALL_PRIVATE: (ALL_PRIVATE, LORD_PRIVATE, LOFT),
             LORD_PRIVATE: (LORD_PRIVATE, LOFT),
             LOFT: (LOFT,)}

_conn = None


def configure(conn):
    """The default connection for callers that have none (prompt builders)."""
    global _conn
    _conn = conn


def _c(conn):
    c = conn if conn is not None else _conn
    if c is None:
        raise RuntimeError("lodging: no connection (configure() or pass conn=)")
    return c


# ---------------------------------------------------------------------------
# small readers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _json(raw):
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        v = {}
    return v if isinstance(v, dict) else {}


def now_abs(conn=None):
    """The absolute game minute (day ordinal x 1440 + clock)."""
    conn = _c(conn)
    try:
        from db import drama_engine
        return int(drama_engine.now_abs(conn))
    except Exception:
        return 0


def lease_end(now_min):
    """The noon a lease taken at `now_min` runs to: the first 12:00 at least
    LEASE_MIN_MIN away."""
    now_min = int(now_min)
    noon = (now_min // 1440) * 1440 + NOON
    while noon - now_min < LEASE_MIN_MIN:
        noon += 1440
    return noon


def _today(conn):
    rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = rows[0][0] if rows and rows[0][0] else datetime.date(1066, 1, 1)
    return d.date() if hasattr(d, "date") else d


def money(pence):
    return fm.fmt_lsd(int(pence))


# ---------------------------------------------------------------------------
# the ledger
# ---------------------------------------------------------------------------

def _load(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.lodging")
        if res.has_next():
            raw = res.get_next()[0]
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict) and isinstance(data.get("bookings"), list):
                    return data
    except Exception:
        pass
    return {"bookings": []}


def _save(conn, store):
    """True when the ledger was written."""
    try:
        conn.execute("MATCH (g:GameState) SET g.lodging = $s", {"s": json.dumps(store)})
        # A booking engages an inn chamber's lock (door_locks.lock_engaged): the
        # door law's memos must not keep reading the old ledger.
        try:
            from db import keys as _k
            _k.forget_memos()
        except Exception:
            pass
        return True
    except Exception as exc:
        print(f"[lodging] save failed: {exc}")
        return False


def sync_keys(conn, structure_id, at_min=None, *, locations=None):
    """Cut the keys tonight's live bookings at this house call for
    (db/keys.issue_for_bookings: one per booked guest chamber, to the guest
    who sleeps in it; idempotent — a key already out is re-dated, a key to the
    same door held by an earlier guest still in town comes back). Every public
    booking path ends here (counter, halt, dusk change, the town hall).
    Called with NO live booking too (FX-A): a room given up, a party moved to
    the Common Loft or every booking cancelled must still bring back the keys
    no booking holds now (keys.revoke_unbooked, inside issue_for_bookings)."""
    try:
        from db import keys
        recs = bookings_for(structure_id, at_min, conn=conn)
        keys.issue_for_bookings(conn, structure_id, recs, at_min, locations=locations)
    except Exception as exc:
        print(f"[lodging] keys not cut for {structure_id}: {exc}")


def _live(b, at_min):
    return int(b.get("from_min", 0)) <= at_min < int(b.get("until_min", 0))


def _overlaps(b, from_min, until_min):
    return int(b.get("from_min", 0)) < until_min and from_min < int(b.get("until_min", 0))


def release_expired(now_min, *, conn=None):
    """Drop every booking whose lease has run out. Returns how many went.
    (Reads never depend on this — a lapsed booking is simply not live — it only
    keeps the ledger small.)"""
    conn = _c(conn)
    store = _load(conn)
    keep = [b for b in store["bookings"] if int(b.get("until_min", 0)) > int(now_min)]
    gone = len(store["bookings"]) - len(keep)
    if gone:
        store["bookings"] = keep
        _save(conn, store)
    return gone


def book(structure_id, room_name, renter_cid, party, from_min, until_min,
         price=0, *, lodging=None, conn=None, gentry=False):
    """Write one booking. Returns the booking, or None when the room is held
    by someone else for any of that time (the Common Loft never is: it is a
    commons) or the ledger cannot be written. The renter's own overlapping
    booking of the same room is returned as it stands (idempotent: a poll that
    re-enters must not double-book). `gentry` marks a booking priced for a
    guest the keeper took for gentry (the key is written only when true)."""
    conn = _c(conn)
    from_min, until_min = int(from_min), int(until_min)
    store = _load(conn)
    # a lapsed lease is dead weight; drop it as we pass
    store["bookings"] = [b for b in store["bookings"] if int(b.get("until_min", 0)) > from_min]
    for b in store["bookings"]:
        if b.get("structure_id") == structure_id and b.get("room_name") == room_name \
                and _overlaps(b, from_min, until_min):
            if b.get("renter_cid") == renter_cid:
                return b
            if room_name != LOFT_NAME:
                return None
    # `party` is everyone HOUSED by this booking; the renter is only the payer
    # (the lord pays for the loft his retinue sleeps in and does not sleep there)
    heads = list(dict.fromkeys(c for c in (party or []) if c)) or [renter_cid]
    rec = {"id": f"bk|{structure_id}|{room_name}|{from_min}|{renter_cid}",
           "structure_id": structure_id, "room_name": room_name,
           "renter_cid": renter_cid, "party": heads,
           "from_min": from_min, "until_min": until_min,
           "price": int(price or 0), "lodging": lodging}
    if gentry:
        rec["gentry"] = True
    store["bookings"].append(rec)
    if len(store["bookings"]) > _MAX_BOOKINGS:
        store["bookings"] = store["bookings"][-_MAX_BOOKINGS:]
    return rec if _save(conn, store) else None


def cancel(booking_ids, *, conn=None):
    """Strike bookings by id. Returns how many went."""
    conn = _c(conn)
    ids = set(booking_ids or ())
    if not ids:
        return 0
    store = _load(conn)
    keep = [b for b in store["bookings"] if b.get("id") not in ids]
    gone = len(store["bookings"]) - len(keep)
    if gone:
        store["bookings"] = keep
        _save(conn, store)
    return gone


def bookings_for(structure_id, at_min=None, *, conn=None):
    """Every booking of this house live at `at_min` (default: now)."""
    conn = _c(conn)
    at = now_abs(conn) if at_min is None else int(at_min)
    return [b for b in _load(conn)["bookings"]
            if b.get("structure_id") == structure_id and _live(b, at)]


def held_rooms(structure_id, night=None, *, conn=None):
    """The NAMES of this house's rooms held at `night` (an absolute minute;
    None = now). The Common Loft is listed when anyone holds a bed in it."""
    return sorted({b["room_name"] for b in bookings_for(structure_id, night, conn=conn)})


def renter_of(structure_id, room_name, at_min=None, *, conn=None):
    """The cid who holds this room right now (the payer), or None."""
    for b in bookings_for(structure_id, at_min, conn=conn):
        if b.get("room_name") == room_name:
            return b.get("renter_cid")
    return None


def occupants_of(structure_id, room_name, at_min=None, *, conn=None):
    """Everyone the booking of this room HOUSES (its party — the renter is the
    payer and is in it only when he sleeps there). The door law's owners."""
    out = []
    for b in bookings_for(structure_id, at_min, conn=conn):
        if b.get("room_name") == room_name:
            for c in list(b.get("party") or []) or [b.get("renter_cid")]:
                if c and c not in out:
                    out.append(c)
    return out


def stays_of(structure_id, cid, at_min=None, *, conn=None):
    """The live bookings that house `cid` (he is in the party)."""
    return [b for b in bookings_for(structure_id, at_min, conn=conn)
            if cid in (b.get("party") or [b.get("renter_cid")])]


def booked_room_of(conn, cid, at_min=None):
    """(structure_id, room_name) of the live booking that holds `cid` in its
    `party` at `at_min` (default: now), else None."""
    if not cid:
        return None
    conn = _c(conn)
    at = now_abs(conn) if at_min is None else int(at_min)
    # (review 2026-11-10) The LATEST booking wins: a lord who took the loft and
    # then moved up to a chamber is in both parties until noon, and sleeps in
    # the room he asked for last. Ties fall to the later entry in the store.
    seen = set()
    best = None
    order = 0
    for b in _load(conn)["bookings"]:
        sid = b.get("structure_id")
        if not sid or sid in seen or not _live(b, at):
            continue
        seen.add(sid)
        for live in bookings_for(sid, at, conn=conn):
            if cid in (live.get("party") or []):
                order += 1
                key = (int(live.get("from_min") or 0), order)
                if best is None or key >= best[0]:
                    best = (key, (sid, live["room_name"]))
    return best[1] if best else None


def any_live(conn, at_min):
    """Cheap pre-check for hot paths (the door law): is any lease live at all?"""
    return any(_live(b, int(at_min)) for b in _load(conn)["bookings"])


# ---------------------------------------------------------------------------
# the house: its rooms, its prices
# ---------------------------------------------------------------------------

def _rooms_of(conn, structure_id):
    """{loft, best, private:[names]} — the REAL rooms (a plan degrades with
    its footprint, so the profile's guest_count is only an upper bound)."""
    loft, best, private = None, None, []
    for name, raw in _rows(
            conn,
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.name, r.blob ORDER BY r.name, r.id",
            {"s": structure_id}):
        role = _json(raw).get("room_role")
        if name == LOFT_NAME:
            loft = name
        elif role == GUEST_ROLE:
            if name == BEST_NAME:
                best = name
            elif name not in private:
                private.append(name)
    return {"loft": loft, "best": best, "private": sorted(private)}


def _county_wealth(conn, county_id):
    if not county_id:
        return 1.0
    rows = _rows(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.blob", {"c": county_id})
    try:
        return float(_json(rows[0][0]).get("wealth_mult") or 1.0) if rows else 1.0
    except (TypeError, ValueError):
        return 1.0


def price_context(conn, place_id):
    """(county id, wealth_mult, quarter key) of a place — read-only. The same
    answer for a structure and for the settlement or inn POI it stands in."""
    county = None
    try:
        from db import rider_fog
        county = rider_fog._county_of_place(conn, place_id)
    except Exception:
        county = None
    return (county or place_id), _county_wealth(conn, county), \
        tc.price_quarter_key(_today(conn))


def unit_prices(conn, place_id, grade_mult, gentry=False):
    """What this house asks, in pence, for each thing a stay is made of
    (`gentry`: of a guest the keeper takes for gentry — price_of rounds once)."""
    county, wealth, qk = price_context(conn, place_id)
    return {k: tc.price_of(k, county, qk, wealth, grade_mult, bool(gentry))
            for k in ("bed_loft", "room_private", "room_best", "supper")}


def split(lodging, n, free_private, best_free):
    """What a choice buys for `n` heads: {applied, best, rooms, loft}. A choice
    the house cannot give degrades (best -> lord_private -> loft)."""
    n = max(1, int(n))
    free_private = max(0, int(free_private or 0))
    applied = lodging if lodging in LODGINGS else DEFAULT_LODGING
    if applied == BEST and not best_free:
        applied = LORD_PRIVATE
    if applied in (LORD_PRIVATE, ALL_PRIVATE) and free_private < 1:
        applied = LOFT
    if applied == LOFT:
        return {"applied": LOFT, "best": 0, "rooms": 0, "loft": n}
    if applied == BEST:
        return {"applied": BEST, "best": 1, "rooms": 0, "loft": n - 1}
    if applied == LORD_PRIVATE:
        return {"applied": LORD_PRIVATE, "best": 0, "rooms": 1, "loft": n - 1}
    k = min(int(math.ceil(n / float(HEADS_PER_CHAMBER))), free_private)
    return {"applied": ALL_PRIVATE, "best": 0, "rooms": k,
            "loft": max(0, n - HEADS_PER_CHAMBER * k)}


def _total(unit, sp):
    return (sp["best"] * unit["room_best"] + sp["rooms"] * unit["room_private"]
            + sp["loft"] * unit["bed_loft"])


def inn_facts(conn, structure_id, at_min=None, *, ignore_ids=()):
    """The house as a guest meets it: profile, real rooms, which are free at
    `at_min` (default now). `ignore_ids`: bookings to treat as already gone (a
    re-book frees its own rooms first). None when the structure is no venue."""
    prof = venues.venue_of(conn, structure_id)
    if not prof:
        return None
    rooms = _rooms_of(conn, structure_id)
    at = now_abs(conn) if at_min is None else int(at_min)
    skip = set(ignore_ids or ())
    held = {b["room_name"] for b in _load(conn)["bookings"]
            if b.get("structure_id") == structure_id and _live(b, at)
            and b.get("id") not in skip}
    free = [n for n in rooms["private"] if n not in held]
    return {
        "structure_id": structure_id, "prof": prof, "kind": prof["kind"],
        "sign_name": prof.get("sign_name"), "grade_mult": float(prof.get("grade_mult") or 1.0),
        "rooms": rooms, "held": sorted(held),
        "private_total": len(rooms["private"]), "private_free": free,
        "best_room": rooms["best"] is not None,
        "best_free": rooms["best"] is not None and rooms["best"] not in held,
    }


def _quote_from(unit, lodging, n, free_private, best_free):
    sp = split(lodging, n, free_private, best_free)
    return {"requested": lodging, "lodging": sp["applied"], "label": LABELS[sp["applied"]],
            "total": _total(unit, sp), "rooms": sp["rooms"], "best": sp["best"],
            "loft_heads": sp["loft"], "unit": unit, "available": sp["applied"] == lodging}


def _placed_quote(conn, facts, unit, lodging, n, party, hints=None):
    """_quote_from for a NAMED party: the price of the rooms _allocate would
    book for them (servants and guards in the loft, nobles in chambers), so a
    quote equals what the halt or the counter takes. Heads beyond the names
    (unnamed guards) are loft beds. Falls back to the head-count split with no
    names."""
    party = [c for c in dict.fromkeys(party or []) if c][:max(1, int(n))]
    if not party:
        return _quote_from(unit, lodging, n, len(facts["private_free"]), facts["best_free"])
    applied, allocs = _allocate(facts, unit, lodging, party, conn=conn, hints=hints)
    unnamed = max(0, int(n) - len(party))
    total = sum(a["price"] for a in allocs)
    rooms = sum(1 for a in allocs if a["service"] == "room_private")
    best = sum(1 for a in allocs if a["service"] == "room_best")
    loft = sum(len(a["heads"]) for a in allocs if a["service"] == "bed_loft")
    # unnamed guards: loft beds, except under ALL_PRIVATE where they take chambers
    # (two to a chamber) while free ones remain, as lodge_party_at_halt will book
    if applied == ALL_PRIVATE and unnamed:
        used = {a["room_name"] for a in allocs}
        free_left = len([r for r in facts["private_free"] if r not in used])
        extra = min(free_left, -(-unnamed // HEADS_PER_CHAMBER))
        total += extra * unit["room_private"]
        rooms += extra
        unnamed -= min(unnamed, extra * HEADS_PER_CHAMBER)
    total += unnamed * unit["bed_loft"]
    loft += unnamed
    return {"requested": lodging, "lodging": applied, "label": LABELS[applied],
            "total": total, "rooms": rooms, "best": best, "loft_heads": loft,
            "unit": unit, "available": applied == lodging}


def price_quote(conn, structure_id, lodging, party_size, *, at_min=None, ignore_ids=(),
                gentry=False, party=None, hints=None):
    """The party's price for one lodging at a built house, tonight's free rooms
    taken into account. None when the structure is no venue. `gentry`: the
    price to a guest the keeper takes for gentry (x GENTRY_MULT per unit)."""
    facts = inn_facts(conn, structure_id, at_min, ignore_ids=ignore_ids)
    if not facts:
        return None
    unit = unit_prices(conn, structure_id, facts["grade_mult"], gentry)
    if party:
        return _placed_quote(conn, facts, unit, lodging, party_size, party, hints)
    return _quote_from(unit, lodging, party_size, len(facts["private_free"]), facts["best_free"])


def _options(unit, party_size, free_private, best_free, best_room, quote=None):
    """`quote`: key -> quote dict (a placed quote for a named party); default
    the head-count split."""
    out = []
    for key in LODGINGS:
        q = quote(key) if quote else _quote_from(unit, key, party_size, free_private, best_free)
        if key == BEST and not best_room:
            q["available"] = False
        out.append({"key": key, "label": LABELS[key], "price": q["total"],
                    "available": bool(q["available"]), "rooms": q["rooms"],
                    "loft_heads": q["loft_heads"]})
    return out


# ---------------------------------------------------------------------------
# which inn a halt sleeps at
# ---------------------------------------------------------------------------

def _has_rooms(conn, structure_id):
    rows = _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                       "WHERE r.type = 'Room' RETURN count(r)", {"s": structure_id})
    return bool(rows and int(rows[0][0] or 0) > 0)


def venue_structures(conn, parent_id):
    """The tavern/inn structures standing in a settlement (or under an inn
    POI), best grade first, then by name, then id — ONE deterministic order, so
    the seating and the booking always pick the same house. [(id, name)].
    A v2 town's inn standing on a fallen or burnt plot (db/town_plots) is no inn: never offered
    (fix round L4); a v1 place has no plot states and is read as it always was."""
    ranked = []
    try:
        from db import town_plots
        closed = town_plots.closed_structures(conn, parent_id)
    except Exception as exc:
        print(f"[lodging] plot states of {parent_id} unread: {exc}")
        closed = set()
    for sid, name, raw in _rows(
            conn,
            "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob ORDER BY s.id",
            {"p": parent_id}):
        if sid in closed:
            continue
        blob = _json(raw)
        kind = blob.get("venue_kind")
        if kind not in venues.PROFILES:
            kind = venues.kind_for_subcategory(blob.get("charter_subcategory"))
        if kind is None and not venues.is_venue_name(name):
            continue
        rank = venues.KINDS.index(kind) if kind in venues.KINDS else -1
        ranked.append((-rank, name or "", sid))
    ranked.sort()
    return [(sid, name) for _r, name, sid in ranked]


def halt_structure(conn, stop, *, build=False):
    """The structure a night's halt sleeps in: an inn halt's POI building, a
    settlement halt's best tavern or inn. None when the party camps. With
    `build`, a Traveler's Inn that has no building yet is raised (what the
    evening's seating does anyway); a settlement lot is NEVER raised here — that
    is materialise_halt's job, at confirm, under the generation lock."""
    typ, poi = stop.get("type"), stop.get("poi_id")
    if not poi:
        return None
    if typ == "inn":
        rows = _rows(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                           "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"p": poi})
        if not rows and build:
            from db.generate_on_demand import ensure_poi_structures
            made = ensure_poi_structures(conn, poi)
            rows = [(m["id"],) for m in made]
        for (sid,) in rows:
            if _has_rooms(conn, sid):
                return sid
        return None
    if typ == "settlement":
        for sid, _name in venue_structures(conn, poi):
            if _has_rooms(conn, sid):
                return sid
    return None


def _lot_kinds(conn, settlement_id):
    """[(lot index, name, kind)] of the tavern/inn lots of a settlement's cached
    layout (read-only), or None when no layout is cached."""
    try:
        from db import generate_on_demand as god
        layout = god.load_cached_layout(settlement_id)
    except Exception:
        return None
    if layout is None:
        return None
    stype, mult = venues.settlement_context(conn, settlement_id)
    out = []
    for i, slot in enumerate(layout.get("buildings", [])):
        name = slot.get("name")
        if venues.kind_for_subcategory(name) is None \
                or slot.get("shape") in god.NON_ENTERABLE_SHAPES:
            continue
        if not god.town_layout.has_door(slot):
            continue  # a v2 town's fallen or burnt inn (db/town_plots): no bed to be had there
        kind = venues.grade_for_town(stype, mult, name) or venues.kind_for_subcategory(name)
        out.append((i, name, kind))
    return out


def materialise_halt(conn, stop):
    """Raise the inn a settlement halt will sleep at (idempotent) and return its
    structure id, or None when the settlement keeps no tavern or inn. For a
    Traveler's Inn, raise its building. THE CALLER HOLDS world_api._generation_lock
    (materialize_single_lot's contract). ~0.1s for a lot, +~0.5s the first time a
    settlement's layout geometry is made."""
    typ, poi = stop.get("type"), stop.get("poi_id")
    if not poi:
        return None
    have = halt_structure(conn, stop, build=(typ == "inn"))
    if have or typ != "settlement":
        return have
    from db import generate_on_demand as god
    god.ensure_layout_geometry(conn, poi)
    lots = _lot_kinds(conn, poi)
    if not lots:
        return None
    best = min(lots, key=lambda t: (-venues.KINDS.index(t[2]) if t[2] in venues.KINDS else 1, t[0]))
    god.materialize_single_lot(conn, poi, best[0])
    return halt_structure(conn, stop)


def _settlement_kind_estimate(conn, settlement_id):
    """The kind of inn a settlement halt WOULD sleep at, from metadata alone
    (the cached layout's lots, else the charter's own default for the settlement's
    size). None when its layout is cached and has no tavern or inn."""
    lots = _lot_kinds(conn, settlement_id)
    if lots is not None:
        if not lots:
            return None
        return max((k for _i, _n, k in lots), key=lambda k: venues.KINDS.index(k)
                   if k in venues.KINDS else -1)
    stype, mult = venues.settlement_context(conn, settlement_id)
    archetype = {"Village": "Village Tavern", "Town": "Tavern", "City": "Merchant's Inn"}[stype]
    return venues.grade_for_town(stype, mult, archetype)


# ---------------------------------------------------------------------------
# the planner's view of a night
# ---------------------------------------------------------------------------

def _player_cid(conn):
    try:
        from db import passage
        pid = passage.player_id(conn)
        if pid:
            return pid
        rows = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                           "RETURN c.id ORDER BY c.id LIMIT 1")
        return rows[0][0] if rows else None
    except Exception:
        return None


def _inn_kind_word(kind):
    """Plain kind phrase ('the inn', 'the alehouse', 'the coaching inn',
    'the great tavern') when a strange town's sign has not been learned yet."""
    label = KIND_LABELS.get(str(kind or "").strip())
    return f"the {label.lower()}" if label else "the inn"


def sign_known(conn, player_cid=None, structure_id=None, settlement_id=None):
    """True when this inn's sign may be named to `player_cid`: always True in
    the lord's own realm (known_places.knows_all), on castle grounds, and for a
    roadside inn standing outside any Settlement/Village; in a strange town or
    village, True only once that inn's lot is in known_places.known_lots."""
    try:
        if conn is None:
            return True
        from db import known_places
        pid = player_cid or _player_cid(conn)
        town_id = _inn_town(conn, structure_id) if structure_id else None
        if not town_id and settlement_id:
            trow = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                         {"id": settlement_id})
            if trow and trow[0][0] in ("Settlement", "Village"):
                town_id = settlement_id
        if not town_id:
            return True
        if not pid:
            return False
        if known_places.knows_all(conn, pid, town_id):
            return True
        klots = set(known_places.known_lots(conn, pid, town_id))
        if not klots:
            return False
        if structure_id:
            lot = known_places.lot_of_structure(conn, town_id, structure_id)
            return lot in klots if lot is not None else False
        lots = _lot_kinds(conn, town_id)
        if not lots:
            return False
        best = min(lots, key=lambda t: (-venues.KINDS.index(t[2]) if t[2] in venues.KINDS else 1, t[0]))
        return best[0] in klots
    except Exception as exc:
        print(f"[lodging] sign_known skipped: {exc}")
        return False


def stop_view(conn, stop, party_size, *, at_min=None, gentry=False, party=None, hints=None):
    """What the route planner shows for one night's halt: the house (sign,
    grade), each lodging's price for the party, the rooms free, and the supper.
    Read-only — a settlement whose inn is not yet raised is quoted from
    metadata (`built: False`), never raised here. None for a camp, and for a
    halt that cannot be roofed. Fail-soft: any error is None, never a broken
    plan. The planner quotes the COMMON price (`gentry` False): it cannot know
    who the keeper will take the party for until it rides in. `party`: the
    named cids riding (leader first) — a BUILT house is then quoted for the
    rooms the company would really be placed in (default_placement), so the
    quote is what the halt books; an unbuilt one stays a head-count estimate."""
    try:
        typ, poi = stop.get("type"), stop.get("poi_id")
        if typ not in ("inn", "settlement") or not poi:
            return None
        n = max(1, int(party_size))
        choice = stop.get("lodging") if stop.get("lodging") in LODGINGS else DEFAULT_LODGING
        sid = halt_structure(conn, stop)
        facts = inn_facts(conn, sid, at_min) if sid else None
        if facts:
            unit = unit_prices(conn, sid, facts["grade_mult"], gentry)
            free, best_free = len(facts["private_free"]), facts["best_free"]
            best_room, total_rooms = facts["best_room"], facts["private_total"]
            kind, sign, built = facts["kind"], facts["sign_name"], True
        else:
            if typ == "inn":
                kind = venues.county_inn_kind(conn, poi)
            else:
                kind = _settlement_kind_estimate(conn, poi)
                if kind is None:
                    return None
            prof = venues.PROFILES[kind]
            unit = unit_prices(conn, poi, prof["grade_mult"], gentry)
            # the number of chambers is keyed to a structure that does not exist
            # yet: the profile's floor is the honest estimate
            free = total_rooms = prof["guest_rooms"][0]
            best_free = best_room = bool(prof["best_room"])
            sign, built = None, False
        if facts and party:
            def quote(key):
                return _placed_quote(conn, facts, unit, key, n, party, hints)
            options = _options(unit, n, free, best_free, best_room, quote)
            q = quote(choice)
        else:
            options = _options(unit, n, free, best_free, best_room)
            q = _quote_from(unit, choice, n, free, best_free)
        supper_each = unit["supper"]
        leader_cid = (party[0] if party else None) or _player_cid(conn)
        sk = sign_known(conn, leader_cid, structure_id=sid,
                        settlement_id=(poi if typ == "settlement" else None))
        return {
            "structure_id": sid, "built": built, "sign_name": sign,
            "sign_known": bool(sk),
            "kind": kind, "grade": kind, "grade_label": KIND_LABELS.get(kind, kind),
            "choice": choice, "applied": q["lodging"], "options": options,
            "rooms_free": free, "rooms_total": total_rooms,
            "best_room": bool(best_room), "best_free": bool(best_free),
            "beds": q["total"], "supper_each": supper_each,
            "supper": supper_each * n, "total": q["total"] + supper_each * n,
        }
    except Exception as exc:
        print(f"[lodging] stop view skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# taking beds
# ---------------------------------------------------------------------------

def _open_shop(conn, structure_id):
    """Open the house's counter (seeds the till) and DROP the context at once."""
    try:
        from db import trade_engine as te
        te.shop_of(conn, structure_id)
    except Exception as exc:
        print(f"[lodging] shop not opened for {structure_id}: {exc}")


def pay_till(conn, payer_cid, structure_id, pence, why, *, strict=False):
    """Pay the house. The coin goes to its till; a house with no counter pays its
    keeper's purse; a house with neither takes the coin out of the world (lenient callers).
    Returns the pence paid (0 when the purse is short).

    `strict` (the town's board, needs.town_pass): coin is NEVER burnt. A house
    with no counter pays its keeper's purse instead; with no keeper either,
    nothing moves and 0 is returned - the meal is refused, not paid to nobody."""
    pence = int(pence)
    if pence <= 0:
        return 0
    if purse.balance(conn, (purse.CHAR, payer_cid)) < pence:
        return 0
    _open_shop(conn, structure_id)
    moved = purse.pay(conn, payer_cid, pence, to=(purse.TILL, structure_id), why=why)
    if moved <= 0 and purse.balance(conn, (purse.CHAR, payer_cid)) >= pence:
        # No counter took it: the keeper's purse does, strict or not (a city's Great Tavern kept
        # no till and room rent was burnt to nobody, review B-A3). Only a house with NO keeper
        # and a lenient caller still lets the coin go out of the world; strict refuses.
        keeper = keeper_of(conn, structure_id)
        if keeper and keeper != payer_cid:
            return purse.pay(conn, payer_cid, pence,
                             to=(purse.CHAR, keeper), why=why)
        if strict:
            return 0
        # Lenient, keeperless: the county's common folk take it (OPEN_ITEMS L1005), never nobody.
        try:
            from db import rider_fog
            county = rider_fog._county_of_place(conn, structure_id)
        except Exception:
            county = None
        moved = purse.pay(conn, payer_cid, pence, to=(purse.FOLK, county),
                          why=why) if county else 0
        if moved <= 0 and purse.balance(conn, (purse.CHAR, payer_cid)) >= pence:
            moved = purse.pay(conn, payer_cid, pence, to=None, why=why)
    return moved


# ---------------------------------------------------------------------------
# who sleeps where (the inn-arrival epic, W1)
# ---------------------------------------------------------------------------

_KIND_RANK = {"spouse": 0, "lover": 1, "kin": 2, "noble": 3, "knight": 4,
              "guard": 5, "servant": 6}


def member_kinds(conn, lord_cid, cids, hints=None):
    """{cid: kind} for the company of `lord_cid`: spouse | lover | kin | knight |
    noble | guard | servant. Read from the graph (MARRIED_TO, IS_LOVER, the
    family of household_roles._lord_family_ids), then the soul's own roles:
    a knight, a martial soul (outfit_store.is_martial) is a guard, a menial
    (noble_lodging._is_servant_or_guard_roles) a servant (a placeholder guard
    is martial, so a guard); the rest are 'noble' only when the soul is noble, a courtier or gentle-born,
    else a servant. `hints` {cid: 'knight'|'guard'} carries the journey's own
    party keys (a halt has no last_trip yet) and wins over the roles."""
    cids = [c for c in dict.fromkeys(cids or []) if c and c != lord_cid]
    out = {}
    if not cids:
        return out
    hints = hints or {}
    from db import household_roles as hr
    from db import noble_lodging as nl
    from db import outfit_store
    cmap = hr._char_map(conn, cids)
    spouses = set(hr._spouses_of(conn, lord_cid))
    fam = set(hr._lord_family_ids(conn, lord_cid)) - {lord_cid} - spouses
    lovers = {r[0] for r in _rows(
        conn, "MATCH (a:Character {id: $id})-[:IS_LOVER]-(b:Character) RETURN DISTINCT b.id",
        {"id": lord_cid})}
    for cid in cids:
        ch = cmap.get(cid) or {}
        roles = list(ch.get("roles") or [])
        low = " ".join(str(r) for r in roles).lower()
        hint = hints.get(cid)
        if cid in spouses:
            out[cid] = "spouse"
        elif cid in lovers:
            out[cid] = "lover"
        elif cid in fam:
            out[cid] = "kin"
        elif hint == "knight" or "knight" in low:
            out[cid] = "knight"
        elif hint == "guard" or outfit_store.is_martial(roles):
            out[cid] = "guard"
        elif nl._is_servant_or_guard_roles(roles):
            out[cid] = "servant"
        elif ch.get("is_noble") or nl.is_noble_lodger(conn, cid) or hr.is_gentle_born(conn, cid):
            out[cid] = "noble"
        else:
            out[cid] = "servant"
    return out


def default_placement(conn, structure_id, lord_cid, company_cids, *, lord_room=None,
                      lodging=None, fixed=None, facts=None, hints=None):
    """{cid: room_name} for the lord and his company at this house.

    Servants and guards go to the Common Loft; the spouse (and a lover he
    travels with only when no spouse rides with him) to the lord's own room;
    every other noble (kin, then companions of rank, then knights) to the
    cheapest FREE guest chamber, two to a chamber in that rank order, falling
    back to a free head in the lord's room, else the loft. `lord_room`: the
    room he chose (default: the first free chamber, or the loft when there is
    none); `lodging`: LOFT puts everyone in the loft, BEST puts him in the best
    chamber, ALL_PRIVATE gives the servants chambers too (after the nobles);
    `fixed` {cid: room}: souls already placed (a booking, his explicit
    choice), kept as they are and counted in their room's heads. `hints`:
    see member_kinds. A room held tonight by anyone (facts['held']) is never
    offered as a free chamber."""
    conn = _c(conn)
    facts = facts or inn_facts(conn, structure_id)
    if not facts:
        return {}
    rooms = facts["rooms"]
    best_name = rooms["best"]
    fixed = {c: r for c, r in (fixed or {}).items() if c and r}
    comp = [c for c in dict.fromkeys(company_cids or []) if c and c != lord_cid]
    kinds = member_kinds(conn, lord_cid, comp, hints)
    place = dict(fixed)
    heads = {}
    for r in place.values():
        heads[r] = heads.get(r, 0) + 1
    held = set(facts["held"])
    free = [n for n in rooms["private"] if n not in held and n not in heads]
    if lord_cid in place:
        lroom = place[lord_cid]
    else:
        if lord_room:
            lroom = lord_room
        elif lodging == LOFT:
            lroom = LOFT_NAME
        elif lodging == BEST and facts["best_free"] and best_name:
            lroom = best_name
        elif free:
            lroom = free[0]
        else:
            lroom = LOFT_NAME
        place[lord_cid] = lroom
        heads[lroom] = heads.get(lroom, 0) + 1
    if lroom in free:
        free.remove(lroom)
    todo = sorted((c for c in comp if c not in place),
                  key=lambda c: (_KIND_RANK.get(kinds.get(c), 6), comp.index(c)))
    spouse_rides = any(k == "spouse" for k in kinds.values())
    # chambers already open with a head to spare (not the lord's, not the loft)
    open_rooms = [r for r in heads if r not in (LOFT_NAME, lroom) and heads[r] < HEADS_PER_CHAMBER]

    def lord_room_has_space():
        return lroom != LOFT_NAME and heads.get(lroom, 0) < HEADS_PER_CHAMBER

    def noble_room():
        # (review 2026-11-12) ALL_PRIVATE never fills the lord's own bed with a
        # companion or servant ahead of a free chamber: "chambers for all" must
        # cost at least what "a chamber for you" does. His room takes only the
        # spouse/lover (below) or what is left once the free chambers run out.
        for r in open_rooms:
            if heads.get(r, 0) < HEADS_PER_CHAMBER:
                return r
        if free:
            r = free.pop(0)
            open_rooms.append(r)
            return r
        if lord_room_has_space():
            return lroom
        return LOFT_NAME

    for c in todo:
        k = kinds.get(c, "servant")
        if lodging == LOFT:
            r = LOFT_NAME
        elif k == "spouse" or (k == "lover" and not spouse_rides):
            r = lroom if lord_room_has_space() else noble_room()
        elif k in ("lover", "kin", "noble", "knight"):
            r = noble_room()
        elif lodging == ALL_PRIVATE:
            r = noble_room()
        else:
            r = LOFT_NAME
        place[c] = r
        heads[r] = heads.get(r, 0) + 1
    return place


def _party_hints(j):
    """{cid: 'knight'|'guard'} from a journey's own party keys."""
    party = (j or {}).get("party") or {}
    out = {}
    for c in party.get("knights") or []:
        out[c] = "knight"
    for c in party.get("guards") or []:
        out[c] = "guard"
    return out


def _allocs_from_placement(facts, unit, placement, order):
    """[{room_name, service, heads, price}] for a {cid: room} placement: the
    best chamber first, chambers next, the loft last; a chamber is priced per
    room, the loft per head."""
    best = facts["rooms"]["best"]
    by_room = {}
    for cid in order:
        if cid in placement:
            by_room.setdefault(placement[cid], []).append(cid)
    allocs = []
    for name, heads in by_room.items():
        if name == LOFT_NAME:
            allocs.append((2, {"room_name": name, "service": "bed_loft", "heads": heads,
                               "price": unit["bed_loft"] * len(heads)}))
        elif name == best:
            allocs.append((0, {"room_name": name, "service": "room_best", "heads": heads,
                               "price": unit["room_best"]}))
        else:
            allocs.append((1, {"room_name": name, "service": "room_private", "heads": heads,
                               "price": unit["room_private"]}))
    allocs.sort(key=lambda t: t[0])
    return [a for _, a in allocs]


def _allocate(facts, unit, lodging, party, conn=None, hints=None):
    """The rooms a party gets: [{room_name, service, heads, price}]. `lodging`
    is already degraded by split() against the same facts. With a `conn` the
    company is placed by rank (default_placement): servants and guards in the
    loft, nobles in chambers; without one, the old head-count split."""
    heads = list(party)
    sp = split(lodging, len(heads), len(facts["private_free"]), facts["best_free"])
    if conn is not None and heads:
        placement = default_placement(conn, facts["structure_id"], heads[0], heads[1:],
                                      lodging=sp["applied"], facts=facts, hints=hints)
        return sp["applied"], _allocs_from_placement(facts, unit, placement, heads)
    allocs = []
    if sp["best"]:
        allocs.append({"room_name": facts["rooms"]["best"], "service": "room_best",
                       "heads": [heads.pop(0)], "price": unit["room_best"]})
    if sp["rooms"]:
        per = 1 if sp["applied"] == LORD_PRIVATE else HEADS_PER_CHAMBER
        for name in facts["private_free"][:sp["rooms"]]:
            take, heads = heads[:per], heads[per:]
            allocs.append({"room_name": name, "service": "room_private",
                           "heads": take, "price": unit["room_private"]})
    if heads:
        allocs.append({"room_name": LOFT_NAME, "service": "bed_loft", "heads": heads,
                       "price": unit["bed_loft"] * len(heads)})
    return sp["applied"], allocs


def _label_of(applied, rooms):
    if applied == LOFT:
        return "a place in the loft"
    if applied == BEST:
        return "the best chamber"
    if applied == LORD_PRIVATE:
        return "a chamber"
    return f"{len(rooms)} chamber{'s' if len(rooms) != 1 else ''}"


def book_stay(conn, structure_id, lodging, party, from_min, until_min=None, *,
              why="a night's lodging", ignore_ids=(), gentry=False, hints=None):
    """Take beds for `party` (leader first; the leader pays) at a built house.
    `gentry`: the keeper takes the leader for gentry, and the whole stay is
    priced so (the leader is the one who pays).

    Tries `lodging`, then each cheaper fallback (best -> lord_private -> loft),
    and takes the first the purse can meet. The ledger is written BEFORE the
    coin moves and struck again if the coin does not (neither write is
    transactional on the shared connection). If even the loft is beyond the
    purse, nothing is booked and the party is told it beds down on the taproom
    floor. Returns {ok, requested, applied, paid, rooms, booking_ids, slept,
    notes, from_min, until_min}."""
    party = [c for c in dict.fromkeys(party or []) if c]
    out = {"ok": False, "requested": lodging, "applied": None, "paid": 0, "rooms": [],
           "booking_ids": [], "slept": "taproom", "notes": [], "from_min": int(from_min),
           "until_min": None, "party_size": len(party), "gentry": bool(gentry)}
    if not party:
        return out
    facts = inn_facts(conn, structure_id, from_min, ignore_ids=ignore_ids)
    if not facts:
        out["notes"].append("There is no inn here.")
        return out
    until = int(until_min) if until_min is not None else lease_end(from_min)
    out["until_min"] = until
    unit = unit_prices(conn, structure_id, facts["grade_mult"], gentry)
    payer = party[0]
    have = purse.balance(conn, (purse.CHAR, payer))
    tried = set()
    for step in _FALLBACK.get(lodging if lodging in LODGINGS else DEFAULT_LODGING,
                              (DEFAULT_LODGING, LOFT)):
        applied, allocs = _allocate(facts, unit, step, party, conn=conn, hints=hints)
        if applied in tried:
            continue
        tried.add(applied)
        total = sum(a["price"] for a in allocs)
        if total > have:
            continue
        made = []
        for a in allocs:
            rec = book(structure_id, a["room_name"], payer, a["heads"], from_min, until,
                       a["price"], lodging=applied, conn=conn, gentry=gentry)
            if rec is None:
                break
            made.append(rec)
        if len(made) != len(allocs):
            cancel([m["id"] for m in made], conn=conn)
            continue
        paid = pay_till(conn, payer, structure_id, total, why)
        if paid < total:
            # pay_till moves all of it or none of it
            cancel([m["id"] for m in made], conn=conn)
            continue
        out.update({"ok": True, "applied": applied, "paid": paid, "slept": "beds",
                    "rooms": [a["room_name"] for a in allocs],
                    "booking_ids": [m["id"] for m in made]})
        if applied != out["requested"]:
            out["notes"].append(
                f"The house could not give {LABELS.get(out['requested'], 'that').lower()}; "
                f"{_label_of(applied, out['rooms'])} it is.")
        return out
    out["notes"].append("The purse cannot meet the house's price for a bed; "
                        "the party beds down on the taproom floor.")
    return out


def lodged_record(conn, structure_id, stay, party_size, *, lord_cid=None):
    """The summary kept on the halt's stop dict (`stop["lodged"]`): small, and
    safe to ride in the journey row."""
    prof = venues.venue_of(conn, structure_id) or {}
    pid = lord_cid or _player_cid(conn)
    sk = sign_known(conn, pid, structure_id=structure_id)
    out = {"structure_id": structure_id, "sign_name": prof.get("sign_name"),
           "sign_known": bool(sk),
           "kind": prof.get("kind"), "requested": stay["requested"],
           "applied": stay["applied"], "label": LABELS.get(stay["applied"] or "", None),
           "paid": int(stay["paid"]), "rooms": list(stay["rooms"]),
           "booking_ids": list(stay["booking_ids"]), "slept": stay["slept"],
           "from_min": stay["from_min"], "until_min": stay["until_min"],
           "party_size": int(party_size), "gentry": bool(stay.get("gentry"))}
    if pid:
        out["lord_cid"] = pid
    return out


def halt_line(lodged, *, conn=None, lord_cid=None):
    """The one line the arrival narrates. Names a town inn by its sign only
    when this lord knows that place (known_places); otherwise by its kind."""
    c = conn if conn is not None else _conn
    sid = lodged.get("structure_id")
    sk = None
    if c is not None and sid:
        try:
            sk = sign_known(c, lord_cid or lodged.get("lord_cid"), structure_id=sid)
        except Exception:
            sk = None
    if sk is None:
        sk = bool(lodged.get("sign_known", True))
    if sk:
        place = lodged.get("sign_name") or (
            _inn_kind_word(lodged.get("kind")) if lodged.get("kind") else "the house"
        )
    else:
        place = _inn_kind_word(lodged.get("kind"))
    if lodged.get("slept") == "beds":
        return (f"The party takes {_label_of(lodged.get('applied'), lodged.get('rooms') or [])}"
                f" at {place}: {money(lodged.get('paid') or 0)}.")
    return f"The purse cannot meet {place}'s price for a bed; the party beds down on the taproom floor."


_KEEPER_WORDS = ("keeper", "alewife")


def keeper_of(conn, structure_id):
    """The cid of the soul who keeps this house: staff (WORKS_AT first, fallback
    LOCATED_IN the structure) whose role is the keeper's — Innkeeper, Tavern Keeper,
    Keeper, an alewife; never an apprentice or a hand. Lowest id first. None when
    nobody keeps it (a house with no staff minted yet)."""
    try:
        rows = ([(w["id"], w.get("roles")) for w in _wp.workers_or_located(conn, structure_id)]
                if _wp is not None else
                _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $b}) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "RETURN c.id, c.roles ORDER BY c.id", {"b": structure_id}))
        for cid, roles in rows:
            low = [str(r).lower() for r in (roles or [])]
            if any(w in r for r in low for w in _KEEPER_WORDS) \
                    and not any("apprentice" in r for r in low):
                return cid
    except Exception as exc:
        print(f"[lodging] keeper read skipped for {structure_id}: {exc}")
    return None


def gentry_for(conn, structure_id, lord_cid, *, party=None, locations=None):
    """Does this house's keeper take the lord for gentry? recognition.sees_lord
    (keeper, lord) — met, rank in his clothes, a train of two or more, or a
    local who knows their lord by sight. False when nobody keeps the house, and
    on any failure (the common price is the safe one). `party`: the cids riding
    in with him (booking on arrival); `locations`: the live room map."""
    try:
        keeper = keeper_of(conn, structure_id)
        if not keeper or keeper == lord_cid:
            return False
        from db import recognition
        room = (locations or {}).get(lord_cid) if locations else None
        return bool(recognition.sees_lord(conn, keeper, lord_cid, room_id=room,
                                          party=party, locations=locations))
    except Exception as exc:
        print(f"[lodging] gentry read skipped for {structure_id}: {exc}")
        return False


def lodge_party_at_halt(conn, j, stop, from_min):
    """BOOKING ON ARRIVAL. Idempotent per night — the marker is stop["lodged"],
    which rides in the journey row — so a poll that re-enters can neither
    double-book nor double-charge (and the ledger itself refuses a second
    booking of the same room by the same renter). MUTATES `stop`; the caller
    persists the journey. Returns the lodged record, or None for a halt that is
    not a roof (a camp).

    THE PRICE is the house's price to the lord it takes him for: the keeper's
    sees_lord (recognition), with the whole party counted as the train that
    rides in with him. The flag rides on the lodged record."""
    if stop.get("lodged") is not None:
        return stop["lodged"]
    if stop.get("type") not in ("inn", "settlement"):
        return None
    from db.journey_runtime import party_cids
    party = party_cids(j)
    sid = halt_structure(conn, stop, build=True)
    if not sid:
        stop["lodged"] = {"structure_id": None, "sign_known": False, "slept": "camp", "paid": 0,
                          "rooms": [], "booking_ids": [], "party_size": len(party)}
        return stop["lodged"]
    # the same renter already holds a bed here tonight (a counter booking, a
    # re-entered poll whose marker was lost): that IS the lodging, no new charge
    held = stays_of(sid, party[0], from_min, conn=conn)
    if held:
        stay = {"requested": stop.get("lodging"), "applied": held[0].get("lodging"),
                "paid": sum(int(b.get("price") or 0) for b in held), "slept": "beds",
                "rooms": [b["room_name"] for b in held], "booking_ids": [b["id"] for b in held],
                "from_min": min(int(b["from_min"]) for b in held),
                "until_min": max(int(b["until_min"]) for b in held),
                "gentry": any(b.get("gentry") for b in held)}
        stop["lodged"] = lodged_record(conn, sid, stay, len(party), lord_cid=party[0])
        return stop["lodged"]
    lodging = stop.get("lodging") if stop.get("lodging") in LODGINGS else DEFAULT_LODGING
    gentry = gentry_for(conn, sid, party[0], party=party)
    prof_here = venues.venue_of(conn, sid) or {}
    sk = sign_known(conn, party[0], structure_id=sid)
    house_why = (prof_here.get("sign_name") if sk else None) or _inn_kind_word(prof_here.get("kind"))
    stay = book_stay(conn, sid, lodging, party, from_min,
                     why=f"lodging at {house_why}",
                     gentry=gentry, hints=_party_hints(j))
    rec = lodged_record(conn, sid, stay, len(party), lord_cid=party[0])
    rec["notes"] = list(stay["notes"])
    stop["lodged"] = rec
    sync_keys(conn, sid)
    return rec


def change_stay(conn, stop, new_lodging, party, now_min, hints=None):
    """Re-book tonight's lodging from the dusk vignette. THE REFUND RULE: the
    new stay is priced against the coin already paid — a DEARER lodging costs
    the difference only; a CHEAPER one is refunded the difference, out of the
    house's till (what it holds, if less). Nothing is touched unless the whole
    change can be made: the old rooms are freed for the new plan to take, and a
    purse that cannot meet the difference leaves the old booking as it was.
    Returns {ok, reason?, lodged?, diff}."""
    lodged = stop.get("lodged") or {}
    sid = lodged.get("structure_id") or halt_structure(conn, stop)
    if not sid:
        return {"ok": False, "reason": "There is no inn to change a booking at.", "diff": 0}
    if new_lodging not in LODGINGS:
        return {"ok": False, "reason": "That is not a lodging the house keeps.", "diff": 0}
    party = [c for c in dict.fromkeys(party or []) if c]
    if not party:
        return {"ok": False, "reason": "Nobody is lodging.", "diff": 0}
    old_ids = list(lodged.get("booking_ids") or [])
    paid_before = int(lodged.get("paid") or 0)
    facts = inn_facts(conn, sid, now_min, ignore_ids=old_ids)
    if not facts:
        return {"ok": False, "reason": "There is no inn to change a booking at.", "diff": 0}
    # the same footing as the coin already paid: a stay taken at the gentry
    # price is changed at the gentry price, or the refund rule would refund the
    # surcharge as if it were a cheaper room
    gentry = bool(lodged.get("gentry"))
    unit = unit_prices(conn, sid, facts["grade_mult"], gentry)
    applied, allocs = _allocate(facts, unit, new_lodging, party, conn=conn, hints=hints)
    total = sum(a["price"] for a in allocs)
    diff = total - paid_before
    payer = party[0]
    if diff > 0 and purse.balance(conn, (purse.CHAR, payer)) < diff:
        return {"ok": False, "diff": diff,
                "reason": f"The purse cannot meet the {money(diff)} difference."}
    from_min = int(lodged.get("from_min") or now_min)
    until = int(lodged.get("until_min") or lease_end(from_min))
    snapshot = json.loads(json.dumps(_load(conn)))   # a failed change puts the night back
    cancel(old_ids, conn=conn)
    made = []
    for a in allocs:
        rec = book(sid, a["room_name"], payer, a["heads"], from_min, until, a["price"],
                   lodging=applied, conn=conn, gentry=gentry)
        if rec is None:
            break
        made.append(rec)
    if len(made) != len(allocs):
        _save(conn, snapshot)
        return {"ok": False, "diff": diff,
                "reason": "The house cannot give that lodging tonight."}
    moved = 0                       # signed from the purse's side: + paid, - refunded
    if diff > 0:
        moved = pay_till(conn, payer, sid, diff, "lodging changed")
        if moved < diff:
            _save(conn, snapshot)
            return {"ok": False, "diff": diff,
                    "reason": f"The purse cannot meet the {money(diff)} difference."}
    elif diff < 0:
        moved = -purse.transfer(conn, (purse.TILL, sid), (purse.CHAR, payer), -diff,
                                "lodging changed", partial=True)
    stay = {"requested": new_lodging, "applied": applied, "paid": paid_before + moved,
            "slept": "beds", "rooms": [a["room_name"] for a in allocs],
            "booking_ids": [m["id"] for m in made], "from_min": from_min, "until_min": until,
            "gentry": gentry}
    rec = lodged_record(conn, sid, stay, len(party), lord_cid=party[0])
    stop["lodged"] = rec
    sync_keys(conn, sid)
    return {"ok": True, "lodged": rec, "diff": diff, "moved": moved}


def supper_cost(conn, structure_id, size, gentry=False):
    """(total, each) pence for the house's supper for `size` heads, or (0, 0)
    when the structure is no venue. `gentry`: at the price to a guest the keeper
    takes for gentry (False — the common price — is what travel_api asks)."""
    prof = venues.venue_of(conn, structure_id)
    if not prof:
        return 0, 0
    each = unit_prices(conn, structure_id, float(prof.get("grade_mult") or 1.0),
                       gentry)["supper"]
    return each * int(size), each


def pay_supper(conn, payer_cid, structure_id, size, gentry=False, *,
               strict=False):
    """The house's supper for `size`, paid to its till. Returns (paid, cost).
    `strict`: see pay_till (never burns the coin)."""
    cost, _each = supper_cost(conn, structure_id, size, gentry)
    if cost <= 0:
        return 0, 0
    return pay_till(conn, payer_cid, structure_id, cost, "supper at the inn",
                    strict=strict), cost


def dinner_cost(conn, structure_id, size, gentry=False):
    """(total, each) pence for the house's noon dinner - a bowl of pottage - for
    `size` heads, or (0, 0) when the structure is no venue. Its own function,
    not a key of unit_prices: lodging_probe and recognition_probe iterate that
    dict, and a stay is not made of dinners."""
    prof = venues.venue_of(conn, structure_id)
    if not prof:
        return 0, 0
    county, wealth, qk = price_context(conn, structure_id)
    each = tc.price_of("pottage", county, qk, wealth,
                       float(prof.get("grade_mult") or 1.0), bool(gentry))
    return each * int(size), each


def pay_dinner(conn, payer_cid, structure_id, size, gentry=False, *,
               strict=False):
    """The house's noon dinner for `size`, paid to its till. (paid, cost)."""
    cost, _each = dinner_cost(conn, structure_id, size, gentry)
    if cost <= 0:
        return 0, 0
    return pay_till(conn, payer_cid, structure_id, cost, "dinner at the inn",
                    strict=strict), cost


def vignette_view(conn, j, stop, now_min=None):
    """The dusk vignette's lodging card: what is booked, what each other lodging
    would cost the party AS A CHANGE (the difference against what is paid), and
    the supper. None for a camp."""
    lodged = stop.get("lodged")
    if not lodged or not lodged.get("structure_id"):
        return None
    sid = lodged["structure_id"]
    from db.journey_runtime import party_cids
    party = party_cids(j)
    n = len(party)
    old_ids = list(lodged.get("booking_ids") or [])
    facts = inn_facts(conn, sid, now_min, ignore_ids=old_ids)
    if not facts:
        return None
    # priced on the footing the night was booked on (see change_stay)
    unit = unit_prices(conn, sid, facts["grade_mult"], bool(lodged.get("gentry")))
    options = _options(unit, n, len(facts["private_free"]), facts["best_free"], facts["best_room"],
                       lambda key: _placed_quote(conn, facts, unit, key, n, party, _party_hints(j)))
    paid = int(lodged.get("paid") or 0)
    for o in options:
        o["diff"] = o["price"] - paid
        o["current"] = lodged.get("applied") == o["key"] and lodged.get("slept") == "beds"
    total, each = supper_cost(conn, sid, n)
    sk = sign_known(conn, party[0] if party else None, structure_id=sid)
    return {"structure_id": sid, "sign_name": lodged.get("sign_name"),
            "sign_known": bool(sk),
            "kind": lodged.get("kind"), "grade_label": KIND_LABELS.get(lodged.get("kind") or "", None),
            "slept": lodged.get("slept"), "applied": lodged.get("applied"),
            "label": lodged.get("label"), "paid": paid, "rooms": lodged.get("rooms") or [],
            "options": options, "supper": total, "supper_each": each, "party_size": n,
            "notes": lodged.get("notes") or []}


# ---------------------------------------------------------------------------
# on foot, at the counter
# ---------------------------------------------------------------------------

def structure_of_room(conn, room_id):
    """The Structure that holds a room, or the id itself when it IS a
    structure (an NPC or the player is anchored at the building, not a room)."""
    if not room_id:
        return None
    rows = _rows(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.type", {"r": room_id})
    if not rows:
        return None
    if rows[0][0] == "Structure":
        return room_id
    up = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) "
                     "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"r": room_id})
    return up[0][0] if up else None


def player_inside(conn, player_cid, structure_id, locations=None):
    """Does the player stand inside this structure? The live room map first (it
    knows the room), the LOCATED_IN edge as the fallback."""
    room = (locations or {}).get(player_cid) if locations else None
    if room:
        return structure_of_room(conn, room) == structure_id
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                       "RETURN l.id ORDER BY l.id", {"c": player_cid})
    return any(structure_of_room(conn, r[0]) == structure_id for r in rows)


def room_id_of(conn, structure_id, room_name):
    rows = _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                       "WHERE r.type = 'Room' AND r.name = $n RETURN r.id ORDER BY r.id",
                 {"s": structure_id, "n": room_name})
    return rows[0][0] if rows else None


def _inn_place(conn, structure_id):
    """The LocationNode ids of this inn's own place: the structure, its rooms,
    and the Settlement or Village node that CONTAINS it (none for an inn
    standing alone in a county)."""
    if not structure_id:
        return set()
    place = {structure_id}
    for (rid,) in _rows(
            conn,
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
            {"s": structure_id}):
        place.add(rid)
    cur, seen = structure_id, set()
    for _ in range(4):
        if not cur or cur in seen:
            break
        seen.add(cur)
        up = _rows(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id, p.type ORDER BY p.id LIMIT 1",
            {"id": cur})
        if not up:
            break
        pid, ptype = up[0]
        if ptype in ("Settlement", "Village"):
            place.add(pid)
            break
        if ptype in ("County", "Region", "Fortification"):
            break
        cur = pid
    return place


def _town_of(conn, node_id):
    """The Settlement / Village node that holds `node_id` (itself included), or
    None: move_engine.outdoor_of on this connection, for a town's streets and
    every building and room in it."""
    cur, seen = node_id, set()
    for _ in range(8):
        if not cur or cur in seen:
            return None
        seen.add(cur)
        row = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": cur})
        if not row:
            return None
        if row[0][0] in ("Settlement", "Village"):
            return cur
        if row[0][0] in ("County", "Region", "Fortification"):
            return None
        up = _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                         "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0][0] if up else None
    return None


def _inn_town(conn, structure_id):
    return _town_of(conn, structure_id) if structure_id else None


def company_here(conn, player_cid, structure_id):
    """The cids of the lord's company who are alive and stand in the inn's own
    place (the inn structure, a room of it, or the Settlement / Village node
    that CONTAINS the inn; for an inn standing alone in a county, its own
    subtree only): his last-trip company when that trip ended here, PLUS any
    on-site walking company (`idle_engine.player_company_cids`). Ordered:
    companions first, then knights, then guards, each group sorted by id."""
    conn = _c(conn)
    from db.journey_runtime import last_trip_company
    to_id, cids = last_trip_company(conn)
    place = _inn_place(conn, structure_id)
    town = _inn_town(conn, structure_id)
    lt_ok = False
    if to_id and cids:
        lt_ok = to_id in place
        if not lt_ok and town:
            try:
                from db import location_chain as _lc_lg
                lt_ok = bool(_lc_lg.one_ground(to_id, town))
            except Exception:
                lt_ok = False
    lt_cands = {c for c in cids if c and c != player_cid} if lt_ok else set()
    walk_cands = set()
    try:
        from db import idle_engine as _ie_lg
        walk_cands = {c for c in (_ie_lg.player_company_cids(player_cid) or ())
                      if c and c != player_cid}
    except Exception:
        walk_cands = set()
    cand = sorted(lt_cands | walk_cands)
    if not cand:
        return []
    located = _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, l.id ORDER BY c.id",
        {"ids": cand})
    locs = {}
    away = set()
    try:
        import tick_engine
        locs = (tick_engine._get_locations() or {}) if tick_engine._get_locations else {}
        from db.journey_runtime import travelling_cids
        if getattr(tick_engine, "_conn", None) is conn:
            away = travelling_cids(tick_engine._load_journeys())
        else:
            jrow = _rows(conn, "MATCH (g:GameState) RETURN g.journeys")
            jlist = json.loads(jrow[0][0]) if (jrow and jrow[0] and jrow[0][0]) else []
            away = travelling_cids(jlist if isinstance(jlist, list) else [])
    except Exception:
        locs = {}
        away = set()
    # (review 2026-11-12) a companion who stepped into a shop or the church of
    # the inn's own town is still here to the house (move_engine.outdoor_of's
    # definition of standing on the town's grounds): the panel, the counter and
    # the ledger must agree on who is of his company
    _town_cache = {}

    def _on_site(loc):
        if not loc:
            return False
        if loc in place:
            return True
        if town:
            if loc not in _town_cache:
                ok = (_town_of(conn, loc) == town)
                if not ok:
                    try:
                        from db import location_chain as _lc_site
                        ok = bool(_lc_site.with_each_other(conn, loc, town))
                    except Exception:
                        ok = False
                _town_cache[loc] = ok
            return _town_cache[loc]
        return False

    here = set()
    for cid, lid in located:
        if cid in away:
            continue
        if cid in lt_cands:
            if _on_site(lid) or _on_site(locs.get(cid)):
                here.add(cid)
        else:
            live = locs.get(cid)
            if _on_site(live if live is not None else lid):
                here.add(cid)
    # (review 2026-11-10) one the town's law holds (gaol, stocks) is not housed
    try:
        from db.journey_runtime import company_at_liberty
        here = set(company_at_liberty(conn, sorted(here)))
    except Exception:
        pass
    if not here:
        return []
    raw = _rows(conn, "MATCH (g:GameState) RETURN g.last_trip")
    lt = _json(raw[0][0]) if raw else {}
    kn_set = {c for c in (lt.get("knights") or []) if lt_ok and c in here}
    gd_set = {c for c in (lt.get("guards") or []) if lt_ok and c in here} - kn_set
    # Companions first (last-trip companions + walking company), then knights, then guards.
    comp_set = ({c for c in (lt.get("companions") or []) if lt_ok and c in here}
                | (here - kn_set - gd_set))
    kn_set -= comp_set
    gd_set -= comp_set
    return sorted(comp_set) + sorted(kn_set) + sorted(gd_set)


def _renter_party(conn, structure_id, renter_cid, at_min, fallback=None):
    out = []
    for b in bookings_for(structure_id, at_min, conn=conn):
        if b.get("renter_cid") == renter_cid:
            for c in b.get("party") or []:
                if c and c not in out:
                    out.append(c)
    return out or list(fallback or [renter_cid])


def _known_room(facts, name):
    rooms = facts["rooms"]
    return bool((name == LOFT_NAME and rooms["loft"]) or (name == BEST_NAME and rooms["best"])
                or name in rooms["private"])


def _room_price(unit, facts, name, heads):
    if name == LOFT_NAME:
        return unit["bed_loft"] * heads
    if name == facts["rooms"]["best"]:
        return unit["room_best"]
    return unit["room_private"]


def _fail(code, reason):
    return {"ok": False, "code": code, "reason": reason}


def place_company(conn, player_cid, structure_id, facts, party, placement, *, now, until,
                  lodging=None, gentry=False, why="a bed", lord_room=None):
    """Seat the lord and his company in the rooms of `placement` ({cid: room}
    for the ones he chose; everyone else keeps the room he already has here
    tonight, else the rank default) and settle the price.

    THE LEDGER IS REWRITTEN: every live booking the lord holds at this house is
    re-cut so each room's party equals the final placement (a moved member
    leaves her old room; an emptied booking is dropped; a kept room keeps its
    booking id and hours). THE PRICE is the delta: max(0, the new total - what
    he has paid tonight), at this house, as change_stay does. Nothing is
    half-done: the ledger is snapshotted and put back on ANY failure (422 a bad
    room or a soul not of his company, 409 a room held by someone else, 402 a
    short purse). Returns the rent_at_counter result."""
    store = _load(conn)
    snapshot = json.loads(json.dumps(store))
    try:
        party = [c for c in dict.fromkeys(party) if c]
        explicit = dict(placement or {})
        for cid, room in explicit.items():
            if cid not in party:
                return _fail(422, "That soul is not of your company.")
            if not isinstance(room, str) or not _known_room(facts, room):
                return _fail(422, "The house keeps no such room.")
        own = [b for b in store["bookings"]
               if b.get("structure_id") == structure_id and b.get("renter_cid") == player_cid
               and _live(b, now)]
        own.sort(key=lambda b: int(b.get("from_min", 0)))
        current = {}
        for b in own:
            for c in b.get("party") or []:
                current[c] = b["room_name"]       # the later booking wins
        # the same footing as the coin already paid (change_stay's rule)
        if own:
            gentry = any(b.get("gentry") for b in own)
        gentry = bool(gentry)
        unit = unit_prices(conn, structure_id, facts["grade_mult"], gentry)
        fixed = {c: current[c] for c in party if c in current and c not in explicit}
        fixed.update(explicit)
        # (review 2026-11-12) his own live bookings are not held by strangers:
        # facts with them freed, or his vacated chamber reads as taken and the
        # company spills into the loft
        own_facts = inn_facts(conn, structure_id, now, ignore_ids=[b["id"] for b in own]) \
            if own else facts
        final = default_placement(conn, structure_id, player_cid, party[1:],
                                  lord_room=lord_room, fixed=fixed, facts=own_facts)
        # housed here, no longer of his company: kept only if still living and
        # free (a dead or gaoled soul's bed is released, not carried forward)
        away = {c for b in own for c in (b.get("party") or []) if c not in final}
        try:
            from db.journey_runtime import company_at_liberty
            alive_free = set(company_at_liberty(conn, sorted(away))) if away else set()
        except Exception:
            alive_free = set(away)
        for b in own:
            for c in b.get("party") or []:
                if c in alive_free:
                    final.setdefault(c, current[c])
        by_room = {}
        for c, room in final.items():
            by_room.setdefault(room, []).append(c)
        others = {b["room_name"] for b in store["bookings"]
                  if b.get("structure_id") == structure_id and _live(b, now)
                  and b.get("renter_cid") != player_cid}
        for room, heads in by_room.items():
            if room != LOFT_NAME and len(heads) > HEADS_PER_CHAMBER:
                return _fail(422, f"{room} holds {HEADS_PER_CHAMBER}, no more.")
            if room != LOFT_NAME and room in others:
                return _fail(409, "That room is taken tonight.")
        paid_tonight = sum(int(b.get("price") or 0) for b in own)
        total = sum(_room_price(unit, facts, r, len(h)) for r, h in by_room.items())
        charge = max(0, total - paid_tonight)
        if charge and purse.balance(conn, (purse.CHAR, player_cid)) < charge:
            return _fail(402, f"The purse cannot meet the house's {money(charge)}.")
        order = list(party) + [c for c in final if c not in party]
        kept = {b["room_name"]: b for b in own}
        gone_ids = {b["id"] for b in own}
        rebuilt, recs = [], {}
        for room, heads in by_room.items():
            heads = sorted(heads, key=order.index)
            price = _room_price(unit, facts, room, len(heads))
            old = kept.get(room)
            if old is not None:
                rec = dict(old)
                rec["party"] = heads
                rec["price"] = price
            else:
                rec = {"id": f"bk|{structure_id}|{room}|{now}|{player_cid}",
                       "structure_id": structure_id, "room_name": room,
                       "renter_cid": player_cid, "party": heads,
                       "from_min": int(now), "until_min": int(until),
                       "price": price, "lodging": lodging}
                if gentry:
                    rec["gentry"] = True
            recs[room] = rec
            rebuilt.append(rec)
        lord_room_final = final.get(player_cid)
        rebuilt.sort(key=lambda r: r["room_name"] == lord_room_final)   # his own booking last
        store["bookings"] = [b for b in store["bookings"] if b.get("id") not in gone_ids] + rebuilt
        if len(store["bookings"]) > _MAX_BOOKINGS:
            store["bookings"] = store["bookings"][-_MAX_BOOKINGS:]
        if not _save(conn, store):
            return _fail(409, "The house's ledger could not be written.")
        paid = 0
        if charge:
            paid = pay_till(conn, player_cid, structure_id, charge, why)
            if paid < charge:
                _save(conn, snapshot)
                return _fail(402, f"The purse cannot meet the house's {money(charge)}.")
        refunded = 0
        if total < paid_tonight:
            # (review 2026-11-12) a CHEAPER placement is refunded the difference
            # out of the house's till, as change_stay does (what the till holds,
            # if less); the coin the till could not return stays on his own
            # booking, so a later give-up or re-move still counts it as paid
            want = paid_tonight - total
            refunded = purse.transfer(conn, (purse.TILL, structure_id), (purse.CHAR, player_cid),
                                      want, "lodging changed", partial=True)
            short = want - int(refunded or 0)
            if short > 0 and recs.get(lord_room_final):
                recs[lord_room_final]["price"] = int(recs[lord_room_final].get("price") or 0) + short
                _save(conn, store)
            refunded = int(refunded or 0)
        housed = [player_cid] + [c for c in final if c != player_cid]
        return {"ok": True, "booking": recs.get(lord_room_final), "paid": paid, "until": until,
                "refunded": refunded, "gentry": gentry,
                "room": {"name": lord_room_final,
                         "id": room_id_of(conn, structure_id, lord_room_final)},
                "party": housed, "heads": len(housed), "placement": dict(final)}
    except Exception as exc:
        print(f"[lodging] place_company failed, ledger restored: {exc}")
        _save(conn, snapshot)
        return _fail(500, "The house could not seat the company.")


def _placement_of(conn, structure_id, now, renter_cid):
    out = {}
    for b in bookings_for(structure_id, now, conn=conn):
        if b.get("renter_cid") == renter_cid:
            for c in b.get("party") or []:
                out[c] = b["room_name"]
    return out


def rent_at_counter(conn, player_cid, structure_id, *, lodging=None, room_name=None,
                    locations=None, check_inside=True, gentry=None, placement=None):
    """The counter booking, then the keys it calls for (sync_keys). See
    _rent_at_counter for the booking itself."""
    res = _rent_at_counter(conn, player_cid, structure_id, lodging=lodging, room_name=room_name,
                           locations=locations, check_inside=check_inside, gentry=gentry,
                           placement=placement)
    if res.get("ok"):
        sync_keys(conn, structure_id, locations=locations)
        try:
            from db import keys
            mine = [k for k in keys.keys_of(conn, player_cid)
                    if (k.get("blob") or {}).get("structure_id") == structure_id]
            res["keys"] = [k.get("name") for k in mine]
        except Exception:
            pass
    return res


def _rent_at_counter(conn, player_cid, structure_id, *, lodging=None, room_name=None,
                     locations=None, check_inside=True, gentry=None, placement=None):
    """POST /api/venue/room: the player takes a bed from now to noon and pays the
    till. `lodging` (one of LODGINGS) or `room_name` (the loft, a chamber, the
    best chamber) or `placement` ({cid: room_name}: where each of his party
    sleeps, the lord's own room among them). Returns {ok, code?, reason?,
    booking, room, paid, until, gentry, party, heads, placement}. code: 404 no
    such inn, 403 not inside, 409 held, 402 purse short, 422 bad ask.

    Without `placement` the company is placed by rank (default_placement):
    servants and guards in the loft, the spouse with him, other nobles in
    chambers; a soul already housed here tonight keeps her bed. With one,
    place_company rewrites the lord's bookings here and charges only the
    difference from what he has paid tonight.

    `gentry`: the price to a guest the keeper takes for gentry. None (what the
    endpoint passes) asks the keeper: recognition.sees_lord(keeper, player) —
    his clothes, his train in the room with him, whether they have met, whether
    the keeper is a local who knows their lord by sight (gentry_for). A house
    with no keeper is the common price."""
    facts = inn_facts(conn, structure_id)
    if not facts:
        return {"ok": False, "code": 404, "reason": "There is no inn by that name."}
    if check_inside and not player_inside(conn, player_cid, structure_id, locations):
        return {"ok": False, "code": 403,
                "reason": "You must stand inside the house to ask for a room."}
    now = now_abs(conn)
    until = lease_end(now)
    comp = company_here(conn, player_cid, structure_id)
    party = [player_cid] + [c for c in comp if c != player_cid]
    if gentry is None:
        gentry = gentry_for(conn, structure_id, player_cid, party=party, locations=locations)
    gentry = bool(gentry)
    why = f"a bed at {facts['sign_name'] or 'an inn'}"
    if placement is not None:
        if not isinstance(placement, dict):
            return _fail(422, "A placement is {soul: room}.")
        return place_company(conn, player_cid, structure_id, facts, party, placement,
                             now=now, until=until, lodging=lodging, gentry=gentry, why=why,
                             lord_room=placement.get(player_cid))
    if room_name:
        if not _known_room(facts, room_name):
            return _fail(422, "The house keeps no such room.")
        if room_name != LOFT_NAME and room_name in facts["held"] \
                and renter_of(structure_id, room_name, now, conn=conn) != player_cid:
            return _fail(409, "That room is taken tonight.")
        mine_now = [b for b in stays_of(structure_id, player_cid, now, conn=conn)
                    if b["room_name"] == room_name]
        if mine_now:
            housed = _renter_party(conn, structure_id, player_cid, now,
                                   fallback=mine_now[0].get("party") or [player_cid])
            return {"ok": True, "booking": mine_now[0], "paid": 0, "until": mine_now[0]["until_min"],
                    "room": {"name": room_name, "id": room_id_of(conn, structure_id, room_name)},
                    "already": True, "party": housed, "heads": len(housed),
                    "placement": _placement_of(conn, structure_id, now, player_cid)}
        # He takes ANOTHER room the same evening (he changes his mind, or moves
        # up to the best chamber): those of his company already housed here keep
        # their beds and are not charged twice; only the unhoused are placed.
        return place_company(conn, player_cid, structure_id, facts, party,
                             {player_cid: room_name}, now=now, until=until,
                             lodging=lodging, gentry=gentry, why=why, lord_room=room_name)
    key = lodging if lodging in LODGINGS else DEFAULT_LODGING
    already = stays_of(structure_id, player_cid, now, conn=conn)
    if already:
        b = already[0]
        housed = _renter_party(conn, structure_id, player_cid, now,
                               fallback=b.get("party") or [player_cid])
        return {"ok": True, "booking": b, "paid": 0, "until": b["until_min"], "already": True,
                "room": {"name": b["room_name"], "id": room_id_of(conn, structure_id, b["room_name"])},
                "party": housed, "heads": len(housed),
                "placement": _placement_of(conn, structure_id, now, player_cid)}
    stay = book_stay(conn, structure_id, key, party, now, until, why=why, gentry=gentry)
    if not stay["ok"]:
        return {"ok": False, "code": 402,
                "reason": "The purse cannot meet the house's price for a bed."}
    first = stay["rooms"][0]
    booking = next((b for b in bookings_for(structure_id, now, conn=conn)
                    if b["id"] in stay["booking_ids"]), None)
    return {"ok": True, "booking": booking, "paid": stay["paid"], "until": until,
            "gentry": gentry, "applied": stay["applied"], "notes": stay["notes"],
            "room": {"name": first, "id": room_id_of(conn, structure_id, first)},
            "party": list(party), "heads": len(party),
            "placement": _placement_of(conn, structure_id, now, player_cid)}


def party_view(conn, player_cid, structure_id, facts, unit):
    """GET /api/venue/rooms `party`: the lord and each of his company here, with
    where each sleeps (the booking he holds, else the rank default) and every
    room she could be put in. [{cid, name, kind, placed, housed, default,
    options:[{room, kind, price, price_s, per, free, heads}]}]; kind is 'you'
    for the lord."""
    now = now_abs(conn)
    comp = company_here(conn, player_cid, structure_id)
    cids = [player_cid] + [c for c in comp if c != player_cid]
    current = _placement_of(conn, structure_id, now, player_cid)
    # (review 2026-11-12) every soul his bookings house is listed, here or not,
    # so the panel's head count per chamber is place_company's (which keeps them)
    for c in current:
        if c not in cids:
            cids.append(c)
    own_ids = [b["id"] for b in bookings_for(structure_id, now, conn=conn)
               if b.get("renter_cid") == player_cid]
    facts_own = inn_facts(conn, structure_id, now, ignore_ids=own_ids) if own_ids else facts
    fixed = {c: current[c] for c in cids if c in current}
    default = default_placement(conn, structure_id, player_cid, cids[1:], facts=facts_own, fixed=fixed)
    kinds = member_kinds(conn, player_cid, cids[1:])
    names = {c: n for c, n in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name", {"ids": cids})}
    heads_in = {}
    foreign = set()
    for b in bookings_for(structure_id, now, conn=conn):
        for _c_ in b.get("party") or []:
            heads_in[b["room_name"]] = heads_in.get(b["room_name"], 0) + 1
        if b.get("renter_cid") != player_cid:
            foreign.add(b["room_name"])
    rooms = facts["rooms"]
    opts = []
    if rooms["loft"]:
        opts.append((rooms["loft"], "loft", "bed_loft", "head"))
    for n in rooms["private"]:
        opts.append((n, "chamber", "room_private", "room"))
    if rooms["best"]:
        opts.append((rooms["best"], "best", "room_best", "room"))
    out = []
    for c in cids:
        options = []
        for name, kind, service, per in opts:
            price = int(unit[service])
            options.append({"room": name, "kind": kind, "price": price,
                            "price_s": money(price), "per": per,
                            "free": kind == "loft" or name not in foreign,
                            "heads": heads_in.get(name, 0) - (1 if current.get(c) == name else 0)})
        out.append({"cid": c, "name": names.get(c) or "",
                    "kind": "you" if c == player_cid else kinds.get(c, "servant"),
                    "placed": current.get(c) or default.get(c), "housed": c in current,
                    "default": default.get(c), "options": options})
    return out


# ---------------------------------------------------------------------------
# the room the player stands in (the /api/room payload) and the bed refusal
# ---------------------------------------------------------------------------

def is_inn_bed_room(name, blob):
    """A room a guest pays to lie in: the Common Loft, or a guest chamber."""
    return name == LOFT_NAME or _json(blob).get("room_role") == GUEST_ROLE


def room_context(conn, player_cid, room_id, at_min=None):
    """{"venue": {...} | None, "here": {...} | None} for the room the player
    stands in. `venue` names the inn (structure_id, kind, sign_name) and carries
    `rooms`, a map room id -> {name, is_inn_bed_room, rented_by_player, held} for
    every room a guest may sleep in; `here` is the player's own room's two flags.
    All None outdoors and in any building that is no inn (the castle, the
    player's house, the camp)."""
    none = {"venue": None, "here": None}
    if not room_id:
        return none
    sid = structure_of_room(conn, room_id)
    if not sid:
        return none
    prof = venues.venue_of(conn, sid)
    if not prof:
        return none
    at = now_abs(conn) if at_min is None else int(at_min)
    live = bookings_for(sid, at, conn=conn)
    # (inn-arrival W1) the OCCUPANT, never merely the renter: he may pay for his
    # sister's chamber and it is still not his bed. Only a booking with no
    # party at all (an old ledger line) falls back to its renter.
    mine = {b["room_name"] for b in live
            if player_cid in (b["party"] if "party" in b else [b.get("renter_cid")])}
    held = {b["room_name"] for b in live}
    rooms = {}
    for rid, name, raw in _rows(
            conn,
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"s": sid}):
        if is_inn_bed_room(name, raw):
            rooms[rid] = {"name": name, "is_inn_bed_room": True,
                          "rented_by_player": name in mine, "held": name in held}
    here = rooms.get(room_id) or {"name": None, "is_inn_bed_room": False,
                                  "rented_by_player": False, "held": False}
    # THE ROOM HE HOLDS HERE (bug inbox 11-12: he paid for the Dove Chamber,
    # forgot which it was, lay down in the Plough Chamber and was told "Take
    # a room first" as if the booking had failed). Named so the bed's refusal
    # and the client's door mark can say which is his.
    yours = [{"id": rid, "name": r["name"]} for rid, r in rooms.items()
             if r["rented_by_player"]]
    return {"venue": {"structure_id": sid, "kind": prof["kind"],
                      "sign_name": prof.get("sign_name"),
                      "sign_known": bool(sign_known(conn, player_cid, structure_id=sid)),
                      "rooms": rooms,
                      "yours": yours},
            "here": {"is_inn_bed_room": here["is_inn_bed_room"],
                     "rented_by_player": here["rented_by_player"],
                     "yours": [y["name"] for y in yours]}}


def sleep_refusal(conn, player_cid, room_id, at_min=None):
    """The reason the player may NOT sleep where he stands, or None. Only an inn's
    guest chamber or loft that he has not rented refuses; the castle, a camp,
    his own house and every other room are never touched."""
    ctx = room_context(conn, player_cid, room_id, at_min)
    here = ctx.get("here")
    if here and here["is_inn_bed_room"] and not here["rented_by_player"]:
        yours = here.get("yours") or []
        if yours:
            return (f"This is not your room: you have taken {_and_list(yours)} tonight.")
        return "Take a room first: the house does not let its beds to a guest who has not paid for them."
    return None


def _and_list(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
