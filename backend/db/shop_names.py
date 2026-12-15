"""
shop_names.py — Proper titles for working buildings in settlements and villages.

A working building gets a durable title of its own on `LocationNode.title`
("Dewi's Bakery", "Marsh and Sons, Bakers", "Widow Fletcher's", "The Old Crank"),
while `LocationNode.name` keeps the structural kind ("Bakery", "Inn", "Church").
"""
import datetime
import json
import math
import zlib

from db import schema
from db import trade_engine
from db.placeholder_generator import OCCUPATIONS
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

KIND_WORDS = {
    "Bakery": ("Bakery", "Bakers"),
    "Blacksmith": ("Smithy", "Smiths"),
    "Smithy": ("Smithy", "Smiths"),
    "Weaver": ("Loom", "Weavers"),
    "Tanner": ("Tannery", "Tanners"),
    "Cooper": ("Cooperage", "Coopers"),
    "Carpenter": ("Workshop", "Carpenters"),
    "Jeweler": ("Goldsmith's", "Goldsmiths"),
    "Tailor": ("Tailoring", "Tailors"),
    "Draper": ("Drapery", "Drapers"),
    "Mercer": ("Mercery", "Mercers"),
    "Scribe": ("Scriptorium", "Scriveners"),
    "Fletcher": ("Fletchery", "Fletchers"),
    "Glassblower": ("Glasshouse", "Glaziers"),
    "Potter": ("Pottery", "Potters"),
    "Brewery": ("Brewhouse", "Brewers"),
    "Stables": ("Stables", "Ostlers"),
    "Fish Market": ("Fish Stall", "Fishmongers"),
    "Apiary": ("Hives", "Beekeepers"),
    "Alchemist": ("Apothecary", "Apothecaries"),
    "Barber-Surgeon": ("Barber's", "Barbers"),
    "Bathhouse": ("Baths", "Bathkeepers"),
    "Watermill": ("Mill", "Millers"),
    "Windmill": ("Mill", "Millers"),
    "Storehouse": ("Storehouse", "Factors"),
    "Granary": ("Granary", "Factors"),
}

SIGN_KINDS = ("Tavern", "Great Tavern", "Inn", "Merchant's Inn", "Brothel")

ADJECTIVES = (
    "Old", "Black", "White", "Red", "Golden", "Green", "Blind", "Merry", "Crooked",
    "Silver", "Laughing", "Three", "Twin", "Sleeping", "Drowned", "Hanged",
)

NOUNS = (
    "Crank", "Boar", "Hart", "Swan", "Bell", "Plough", "Lamb", "Cock", "Crown", "Rose",
    "Anchor", "Stag", "Goose", "Monk", "Maiden", "Friar", "Oak", "Wheatsheaf", "Fox",
    "Raven",
)

KEEPER_KINDS = tuple(KIND_WORDS.keys())

CIVIC_HOLY_KINDS = (
    "Market", "Town Hall", "City Hall", "Guildhall", "Church", "Chapel",
    "Cathedral", "Monastery", "Shrine", "Synagogue", "Post House",
    "County Gaol", "Prison", "Barracks", "Gatehouse", "Watchtower",
    "Armory", "Docks", "Port Authority", "Customs House", "Dockyard",
    "Lighthouse", "Bank", "Infirmary", "Poorhouse", "Wellhouse", "Academy",
)

_NOUN_PLURALS = {
    "Fox": "Foxes",
    "Monk": "Monks",
    "Wheatsheaf": "Wheatsheaves",
}

_ROMAN_TABLE = (
    (1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
    (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
    (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"),
)


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _crc(key):
    return zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF


def _roman(n):
    val = max(1, int(n))
    parts = []
    for num, sym in _ROMAN_TABLE:
        while val >= num:
            parts.append(sym)
            val -= num
    return "".join(parts)


def _today(conn):
    row = _one(
        conn,
        "MATCH (g:GameState) RETURN g.current_date ORDER BY g.current_date LIMIT 1",
    )
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(d, "date"):
        d = d.date()
    return d if isinstance(d, datetime.date) else datetime.date(1066, 1, 1)


def _age_on(dob, today):
    if dob is None:
        return None
    if hasattr(dob, "date"):
        dob = dob.date()
    if not isinstance(dob, datetime.date):
        return None
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _split_name(name):
    clean = " ".join(str(name or "").strip().split())
    if not clean:
        return "", "", ""
    parts = clean.split(" ")
    if len(parts) == 1:
        return parts[0], "", parts[0]
    return parts[0], parts[-1], clean


def _format_sign(adj, noun):
    if adj in ("Three", "Twin"):
        noun_word = _NOUN_PLURALS.get(noun, f"{noun}s")
    else:
        noun_word = noun
    return f"The {adj} {noun_word}"


def _sign_title(structure_id, kind, taken_set):
    if kind == "Brothel":
        adjs = tuple(a for a in ADJECTIVES if a not in ("Hanged", "Drowned"))
    else:
        adjs = ADJECTIVES
    pairs = [(a, n) for a in adjs for n in NOUNS]
    total = len(pairs)
    start = _crc(f"shop_sign|{structure_id}") % total
    step = 1 + (_crc(f"shop_sign_step|{structure_id}") % max(1, total - 1))
    while math.gcd(step, total) != 1:
        step = (step % max(1, total - 1)) + 1
    for k in range(total):
        adj, noun = pairs[(start + k * step) % total]
        cand = _format_sign(adj, noun)
        if cand not in taken_set:
            return cand
    base = _format_sign(*pairs[start])
    num = 2
    while True:
        cand = f"{base} {_roman(num)}"
        if cand not in taken_set:
            return cand
        num += 1


def _living_keeper(conn, structure_id, subcat):
    """Return {'cid', 'name', 'gender', 'dob'} for the building's living master
    of trade, or None when none is alive."""
    master = trade_engine._master_of(conn, structure_id, subcat)
    if master and master.get("cid"):
        row = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN c.id, c.name, c.gender, c.dob, coalesce(c.is_dead, false)",
            {"id": master["cid"]},
        )
        if row and not bool(row[4]):
            return {
                "cid": row[0],
                "name": row[1] or "",
                "gender": row[2] or "",
                "dob": row[3],
            }

    role_title = OCCUPATIONS.get(subcat, ("Keeper", 1))[0].lower()
    if _wp is not None:
        for w in _wp.workers_at(conn, structure_id):
            if role_title in {str(x).strip().lower() for x in (w.get("roles") or [])}:
                row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": w["id"]})
                return {
                    "cid": w["id"],
                    "name": w.get("name") or "",
                    "gender": w.get("gender") or "",
                    "dob": row[0] if row else None,
                }
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.gender, c.dob, c.roles ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.gender, c.dob, c.roles ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.gender, c.dob, c.roles ORDER BY c.id",
    ):
        for cid, name, gender, dob, roles in _rows(conn, q, {"id": structure_id}):
            role_set = {str(x).strip().lower() for x in (roles or [])}
            if role_title in role_set:
                return {
                    "cid": cid,
                    "name": name or "",
                    "gender": gender or "",
                    "dob": dob,
                }
    return None


def _is_widow(conn, cid):
    """True when `cid` has an outgoing WIDOW_OF edge (survivor -> dead)."""
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $cid})-[:WIDOW_OF]->(d:Character) "
            "RETURN d.id ORDER BY d.id LIMIT 1",
            {"cid": cid},
        )
        return row is not None
    except Exception:
        return False


def _occupant_ids_of_structure(conn, structure_id):
    ids = set()
    if _wp is not None:
        for w in _wp.workers_at(conn, structure_id):
            if w.get("id"):
                ids.add(w["id"])
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        "MATCH (n:LocationNode {id: $id})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
    ):
        for r in _rows(conn, q, {"id": structure_id}):
            if r and r[0]:
                ids.add(r[0])
    return ids


def _living_adult_sons_here(conn, keeper_cid, structure_id):
    """Count of `keeper_cid`'s living male children (by IS_PARENT_OF) aged >= 14
    located in `structure_id` or its rooms."""
    kids = _rows(
        conn,
        "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
        "WHERE coalesce(k.is_dead, false) = false "
        "RETURN DISTINCT k.id, k.gender, k.dob ORDER BY k.id",
        {"id": keeper_cid},
    )
    if not kids:
        return 0
    here_ids = _occupant_ids_of_structure(conn, structure_id)
    if not here_ids:
        return 0
    today = _today(conn)
    count = 0
    for cid, gender, dob in kids:
        if cid not in here_ids or cid == keeper_cid:
            continue
        if str(gender or "").strip() != "Male":
            continue
        age = _age_on(dob, today)
        if age is not None and age >= 14:
            count += 1
    return count


def title_for(conn, structure_id, taken=()):
    """Compute the title `structure_id` WOULD get ('' for none), reading only.
    `taken` is a collection of titles already used in its settlement."""
    if conn is None or not structure_id:
        return ""
    row = _one(
        conn,
        "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name, l.blob",
        {"id": str(structure_id)},
    )
    if not row or row[0] != "Structure":
        return ""
    parent = _one(
        conn,
        "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
        "RETURN p.type ORDER BY p.id LIMIT 1",
        {"id": str(structure_id)},
    )
    if parent and parent[0] not in ("Settlement", "Village"):
        return ""

    raw_blob = row[2]
    try:
        blob = json.loads(raw_blob) if raw_blob else {}
    except Exception:
        blob = {}
    if not isinstance(blob, dict):
        blob = {}

    cat = str(blob.get("charter_category") or "").strip()
    kind = str(blob.get("charter_subcategory") or "").strip()
    if not kind or not cat or cat == "Residential":
        return ""
    if kind in CIVIC_HOLY_KINDS or str(row[1] or "").strip() in CIVIC_HOLY_KINDS:
        return ""

    taken_set = set(taken or ())
    if kind in SIGN_KINDS:
        # ONE STORE (review 2026-11-10): a tavern or inn already has the sign
        # db/venues painted for it (blob.sign_name: what the room, the till,
        # the lodging line and the keeper's own sheet all call the house).
        # The street must read the same name, so that sign IS the title; only
        # a sign house venues does not know (a brothel) is named here.
        try:
            from db import venues as _venues
            sign = str(blob.get("sign_name") or "").strip()
            if not sign and (blob.get("venue_kind")
                             or _venues.kind_for_subcategory(kind) is not None):
                sign = _venues.sign_name(str(structure_id))
            if sign:
                return sign
        except Exception as exc:
            print(f"[shop names] venue sign unread for {structure_id}: {exc}")
        return _sign_title(str(structure_id), kind, taken_set)

    keeper = _living_keeper(conn, str(structure_id), kind)
    if not keeper:
        return ""
    first, surname, full_name = _split_name(keeper["name"])
    if not first:
        return ""

    shop_word, trade_word = KIND_WORDS.get(kind, (kind, kind))
    if kind in KEEPER_KINDS:
        if str(keeper["gender"]).strip() == "Female" and _is_widow(conn, keeper["cid"]):
            primary = f"Widow {surname or first}'s"
        elif surname:
            sons = _living_adult_sons_here(conn, keeper["cid"], str(structure_id))
            if sons >= 2:
                primary = f"{surname} and Sons, {trade_word}"
            elif sons == 1:
                primary = f"{surname} and Son, {trade_word}"
            else:
                primary = f"{first}'s {shop_word}"
        else:
            primary = f"{first}'s {shop_word}"
    else:
        primary = f"{first}'s {shop_word}"

    if primary not in taken_set:
        return primary

    full_c = f"{full_name}'s {shop_word}"
    if full_c not in taken_set:
        return full_c

    num = 2
    while True:
        cand = f"{full_c} {_roman(num)}"
        if cand not in taken_set:
            return cand
        num += 1


def ensure_titles(conn, settlement_id):
    """For every Structure directly under `settlement_id` (in id order) whose
    `title` is '' and that should have one, compute and SET `title`. Never
    overwrites a non-empty title. Returns how many titles were written."""
    if conn is None or not settlement_id:
        return 0
    schema.ensure_migrations(conn)
    structs = _rows(
        conn,
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, coalesce(b.title, '') ORDER BY b.id",
        {"sid": str(settlement_id)},
    )
    taken = {str(t) for _bid, t in structs if t}
    written = 0
    for bid, cur_title in structs:
        if cur_title:
            continue
        new_title = title_for(conn, bid, taken=taken)
        if new_title:
            conn.execute(
                "MATCH (l:LocationNode {id: $id}) SET l.title = $t",
                {"id": bid, "t": new_title},
            )
            taken.add(new_title)
            written += 1
    return written


def title_of(conn, structure_id):
    """Return the stored title of `structure_id`, or ''."""
    if conn is None or not structure_id:
        return ""
    try:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.title, '')",
            {"id": str(structure_id)},
        )
    except Exception:
        return ""
    return str(row[0] or "") if row else ""


def display_name(conn, structure_id):
    """Return `structure_id`'s title when it has one, else the node's `name`."""
    if conn is None or not structure_id:
        return ""
    try:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) "
            "RETURN coalesce(l.title, ''), coalesce(l.name, '')",
            {"id": str(structure_id)},
        )
    except Exception:
        row = _one(
            conn,
            "MATCH (l:LocationNode {id: $id}) RETURN '', coalesce(l.name, '')",
            {"id": str(structure_id)},
        )
    if not row:
        return ""
    title, name = str(row[0] or ""), str(row[1] or "")
    return title if title else name
