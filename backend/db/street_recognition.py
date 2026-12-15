"""
street_recognition.py - "the street knows him" (Inn & Arrival epic W8, server half).

/life (world_api.world_settlement_life) draws up to 60 souls. Asking
recognition.sees_lord() of each would cost 4-6 Kuzu reads a soul (~250 a poll).
Most of what it asks is about the LORD and is the same for every viewer, so it
is read ONCE here and combined with what /life already holds:

    per lord, once    garments (the worn set claims a rank), the retinue standing
                      with him, his seat counties, the county he stands in
    per viewer, free  recognition._blind (in-memory), HAS_MET (the met set /life
                      fetched), voiced_known, household (name_knowledge's TTL
                      cache), recognition.sight_roll (a crc32)
    per viewer, rare  the seat cause also needs the viewer's home county, and
                      only for the 30% whom the roll passes, in a lord standing
                      in his own county. Their roofs come from ONE batched read
                      and each distinct town or castle is resolved to its county
                      once: the cost follows the number of PLACES the crowd
                      sleeps in, never the number of souls.

THE RULE IS recognition.py's, not a second one: this module calls its causes and
constants (RANK_STATIONS via marked_by_garments, RETINUE_MIN, sight_roll,
seat_counties, _blind, retinue) and only hoists the lord-constant parts out of
the loop. recognition.sees_lord(conn, viewer, lord, room) is the reference
(street_recognition_probe checks the two agree).

Pure reads; every failure answers False for that viewer (never raises).
"""
from db import recognition as R


class LordContext:
    """The lord-constant facts of recognition, read once."""
    __slots__ = ("lord", "garments", "retinue", "seats", "in_seat", "locations")

    def __init__(self, lord, garments, retinue, seats, in_seat, locations):
        self.lord = lord
        self.garments = garments
        self.retinue = retinue
        self.seats = seats
        self.in_seat = in_seat
        self.locations = locations


def lord_context(conn, lord, locations=None):
    """Read the lord-constant causes once. `locations` is the live room map
    (cid -> room) when the caller holds it."""
    try:
        garments = bool(R.marked_by_garments(conn, lord))
    except Exception:
        garments = False
    try:
        retinue = frozenset(R.retinue(conn, lord, None, None, locations=locations))
    except Exception:
        retinue = frozenset()
    try:
        seats = R.seat_counties(conn, lord)
    except Exception:
        seats = set()
    in_seat = False
    if seats:
        try:
            here = R._room_of(conn, lord, locations)
            in_seat = R._county_of(conn, here) in seats
        except Exception:
            in_seat = False
    return LordContext(lord, garments, retinue, seats, in_seat, locations)


def _homes_of(conn, ids):
    """cid -> the outdoor place (town, village, castle) whose roof they sleep
    under, ONE read for any number of souls. Souls with no bed under an outdoor
    place are absent."""
    if not ids:
        return {}
    try:
        out = {}
        for cid, place in _rows(
                conn,
                "MATCH (p:LocationNode)-[:CONTAINS*1..3]->(r:LocationNode)"
                "<-[:SLEEPS_AT]-(c:Character) WHERE c.id IN $ids "
                "AND p.type IN ['Settlement', 'Village', 'Fortification'] "
                "RETURN DISTINCT c.id, p.id ORDER BY c.id, p.id",
                {"ids": sorted(ids)}):
            out.setdefault(cid, place)
        return out
    except Exception:
        return {}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def sees_lord_many(conn, ctx, viewers, met_ids, place_id):
    """{cid: bool} - does each viewer take the lord for gentry or the lord, as
    recognition.sees_lord would answer standing where /life draws them (on
    `place_id`)? `met_ids` is the set the player has met (HAS_MET), already in
    hand. Query count: independent of len(viewers) (see the module docstring)."""
    lord = ctx.lord
    out = {}
    pending = []          # passed the roll; the seat cause needs their home
    for v in viewers:
        try:
            if not v or v == lord or R._blind(v, lord):
                out[v] = False
                continue
            if v in met_ids:
                out[v] = True
                continue
            try:
                from db import name_knowledge as nk
                if nk.voiced_known(v, lord) or nk._serves_this_lord(conn, v, lord):
                    out[v] = True
                    continue
            except Exception:
                pass
            if ctx.garments:
                out[v] = True
                continue
            if len(ctx.retinue - {v}) >= R.RETINUE_MIN:
                out[v] = True
                continue
            out[v] = False
            if ctx.in_seat and R.sight_roll(v, lord):
                pending.append(v)
        except Exception:
            out[v] = False
    if pending:
        try:
            place_county = R._county_of(conn, place_id)
            beds = _homes_of(conn, pending)
            by_place = {place_id: place_county}
            for v in pending:
                # the county of the roof they sleep under (resolved once per
                # distinct town or castle), else where they stand: this place
                home = beds.get(v)
                if home not in by_place:
                    by_place[home] = R._county_of(conn, home) if home else place_county
                home_county = by_place[home] if home else place_county
                if home_county in ctx.seats:
                    out[v] = True
        except Exception:
            pass
    return out
