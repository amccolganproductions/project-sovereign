"""
county_inn_card.py — what a Traveler's Inn on the county map tells you before you
go in (Living Inn epic; the PlaceCard of an inn).

The county payload (world_api.world_county) used to carry an inn as a bare member.
Now every Traveler's Inn member also carries `venue`:

    {"sign_name": str | None, "kind": "alehouse" | "inn" | "coaching_inn" | "great_tavern",
     "grade_label": "an alehouse" | "an inn" | "a coaching inn" | "a great tavern",
     "ale_price_text": "2d", "room_from_text": "1d", "music_tonight": bool}

THIS IS A READ PATH. Opening a county must write NOTHING (the structure's blob is the
till's home — trade_engine rewrites the whole of it from a stale copy, and
venues.venue_of's own write-back for an old blob is exactly the hazard its docstring
warns of). So nothing here calls venue_of: the same answers are derived with the pure
functions it is built from, and the write is left for the day someone walks in.

THE SIGN BEFORE THE BUILDING. generate_on_demand.ensure_poi_structures mints the
structure's id from a fresh uuid4 and keys the sign on THAT id (sign_name(sid)), so
the sign cannot be known before the building stands: an unbuilt inn reports
`sign_name: None` (the card then carries the inn's own map name) and gains its sign
the first time anyone walks up. A built inn's sign is the blob's, or — for an old
blob that has none yet — sign_name(structure id), which is exactly what venue_of
would write.

PRICES are the COMMON rate (the card cannot know the keeper's read of the lord): the
house's own price function, venue_facts.price, at the inn's county, this quarter and
its grade, gentry=False.

MUSIC is the evening's keyed performer (venue_life.tonight_for_venue). A house
that is not built yet has no taproom, no patrons and no performer, so it says
nothing: false. (A lie of "music" that is not there is worse than silence.)
"""
import datetime
import json

from db import finance_model as fm
from db import venues

INN_POI_TYPE = "Traveler's Inn"

GRADE_LABEL = {
    "alehouse": "an alehouse",
    "inn": "an inn",
    "coaching_inn": "a coaching inn",
    "great_tavern": "a great tavern",
}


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


def _game_day(conn):
    rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = rows[0][0] if rows and rows[0][0] else datetime.date(1066, 1, 1)
    return d.date() if hasattr(d, "date") else d


def _structure_of(conn, poi_id):
    """(structure_id, blob) of the inn's building, or (None, {}) while none stands.
    ensure_poi_structures raises exactly one; ORDER BY keeps the pick stable
    should an old world ever hold two (the one that carries a venue_kind first)."""
    rows = _rows(
        conn,
        "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id",
        {"p": poi_id})
    if not rows:
        return None, {}
    parsed = [(sid, _json(raw)) for sid, raw in rows]
    for sid, blob in parsed:
        if blob.get("venue_kind") in venues.PROFILES:
            return sid, blob
    return parsed[0]


def _county_of(conn, poi_id):
    try:
        from db import rider_fog
        return rider_fog._county_of_place(conn, poi_id)
    except Exception:
        return None


def _music_tonight(conn, structure_id):
    """Does a musician play at this built house tonight? False when anything
    cannot be read."""
    if not structure_id:
        return False
    try:
        from db import venue_life
        t = venue_life.tonight_for_venue(conn, structure_id, _game_day(conn))
        return bool((t or {}).get("performer"))
    except Exception as exc:
        print(f"[county] inn music not read for {structure_id}: {exc}")
        return False


def venue_card(conn, poi_id):
    """The `venue` dict for one Traveler's Inn POI. Pure read."""
    sid, blob = _structure_of(conn, poi_id)
    kind = blob.get("venue_kind") if blob else None
    sign = blob.get("sign_name") if blob else None
    if kind not in venues.PROFILES:
        # unbuilt, or an old building that was never graded: the grade the
        # county gives (venue_of grades an old inn from this same call)
        try:
            kind = venues.county_inn_kind(conn, poi_id)
        except Exception as exc:
            print(f"[county] inn grade not read for {poi_id}: {exc}")
            kind = "inn"
        if kind not in venues.PROFILES:
            kind = "inn"
    if sid and not sign:
        sign = venues.sign_name(sid)    # what venue_of would write for an old blob
    if not sid:
        # Unbuilt: ensure_poi_structures keys a county inn's sign on its map
        # point, so the card can name the house before it stands.
        sign = venues.sign_name(poi_id)
    grade_mult = float(venues.PROFILES[kind]["grade_mult"])

    from db import venue_facts
    county = _county_of(conn, poi_id)
    prof = {"grade_mult": grade_mult}

    def price(key):
        return venue_facts.price(conn, poi_id, key, gentry=False, prof=prof, county_id=county)

    return {
        "sign_name": sign,
        "kind": kind,
        "grade_label": GRADE_LABEL[kind],
        "ale_price_text": fm.fmt_lsd(price("ale_cup")),
        "room_from_text": fm.fmt_lsd(price("bed_loft")),
        "music_tonight": _music_tonight(conn, sid),
    }


def attach_inn_venues(conn, members):
    """Give every Traveler's Inn member of a county payload its `venue`. A
    failing read leaves that inn without one (the client then walks in as it
    always did) — never a failed county."""
    for m in members:
        if m.get("type") != INN_POI_TYPE:
            continue
        try:
            m["venue"] = venue_card(conn, m["id"])
        except Exception as exc:
            print(f"[county] no venue card for inn {m.get('id')}: {exc}")
