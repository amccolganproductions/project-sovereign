"""Venue profiles — what KIND of inn a drinking house is (Living Inn epic, phases A + B).

One module owns the answer to "how good is this inn": four kinds by grade
(alehouse, inn, coaching_inn, great_tavern), the profile each carries (what its
food and drink cost, how many seats the taproom has, how many guest rooms, whether
it keeps a best chamber), the sign over its door, and the layout of the building
(plan_inn — pure geometry, no database).

THE GRADE IS STORED ON THE STRUCTURE'S BLOB AT CREATION (venue_kind, venue_grade,
sign_name). A lot materialises as "{archetype} [{seq}]" and loses the charter's
name ("Great Tavern", "Merchant's Inn", "Village Tavern") for good, so the grade
cannot be recomputed from the name later. Every creation site calls blob_fields();
an old world's inn, which has no venue_kind, is graded once by venue_of() and
written back.

Nothing here draws from the global `random` (world generation calls these between
its own draws): every choice is crc32-keyed, or takes the Random it is handed.

THE EXACT-LOOKUP RULE. "inn" is a substring of "skinner", "spinney" and a dozen
other words, so a venue is recognised by an EXACT table lookup on the lower-cased
subcategory (kind_for_subcategory), never a substring test. is_venue_name() is the
one place a NAME is read, for the county map, and it matches whole words only.
"""
import json
import re
import zlib

KINDS = ("alehouse", "inn", "coaching_inn", "great_tavern")

# grade_mult   x the food and drink prices (trade_catalog.price_of grade_mult)
# taproom_seats  seats the taproom is furnished with (the room cap is 20)
# guest_rooms  (lo, hi) private guest chambers; guest_count() picks one, keyed
# best_room    keeps a best chamber besides
# common_loft  keeps a loft of pallets and bedrolls (every kind does)
# staff_roles  the placeholder_generator.OCCUPATIONS roles that staff this kind
#              today. Nothing here adds a person: headcounts stay OCCUPATIONS'.
# performer_p  the base chance of a performer on a given night
# footprint    (w, l) metres of a building raised for this kind where nothing
#              else sets the size (a county's Traveler's Inn); a lot keeps its own
PROFILES = {
    "alehouse": {
        "grade_mult": 0.8, "taproom_seats": 8, "guest_rooms": (0, 1),
        "best_room": False, "common_loft": True,
        "staff_roles": ("Tavern Keeper", "Innkeeper"),
        "performer_p": 0.25, "footprint": (11.0, 15.0),
    },
    "inn": {
        "grade_mult": 1.0, "taproom_seats": 14, "guest_rooms": (2, 3),
        "best_room": False, "common_loft": True,
        "staff_roles": ("Tavern Keeper", "Innkeeper"),
        "performer_p": 0.4, "footprint": (13.0, 17.0),
    },
    "coaching_inn": {
        "grade_mult": 1.25, "taproom_seats": 20, "guest_rooms": (4, 5),
        "best_room": True, "common_loft": True,
        "staff_roles": ("Innkeeper",),
        "performer_p": 0.55, "footprint": (15.0, 20.0),
    },
    "great_tavern": {
        "grade_mult": 1.5, "taproom_seats": 20, "guest_rooms": (5, 6),
        "best_room": True, "common_loft": True,
        "staff_roles": ("Tavern Keeper",),
        "performer_p": 0.7, "footprint": (20.0, 28.0),
    },
}

# EXACT lookups, lower-cased. The subcategories the charter and the voronoi
# BUILDING_CATALOG use ("Tavern", "Inn", "Great Tavern"), the county POI's
# ("Inn", from POI_STRUCTURE_SPECS "Traveler's Inn"), and the charter NAMES that
# say more about the grade ("Village Tavern", "Merchant's Inn", "Simple Tavern",
# "The Cozy Inn"). The default kind of a bare "Tavern" or "Inn" is `inn`;
# grade_for_town / grade_for_county_inn refine it by the place.
_KIND_BY_NAME = {
    "tavern": "inn",
    "inn": "inn",
    "great tavern": "great_tavern",
    "simple tavern": "inn",
    "merchant's inn": "coaching_inn",
    "village tavern": "alehouse",
    "traveler's inn": "inn",
    "the cozy inn": "inn",
    "alehouse": "alehouse",
    "coaching inn": "coaching_inn",
}

_VENUE_NAME_RE = re.compile(r"\b(inn|tavern|alehouse)\b", re.I)
_SEQ_SUFFIX_RE = re.compile(r"\s*\[\d+\]\s*$")


def _norm(s):
    return str(s).strip().lower().replace("’", "'")


def kind_for_subcategory(sub):
    """The venue kind a subcategory (or charter name) names, or None. An EXACT
    lookup — never a substring test ("skinner" contains "inn")."""
    if not isinstance(sub, str) or not sub.strip():
        return None
    return _KIND_BY_NAME.get(_norm(sub))


def is_venue_name(name):
    """Does a structure NAME read as a drinking house ("Dorthorpe Inn — Inn",
    "Tavern [3]", "Great Tavern")? Whole words only, so "Spinney" and "Skinner"
    are not inns. The county map's built-or-generic test reads this; the
    interior cascade reads kind_for_subcategory."""
    return bool(name) and bool(_VENUE_NAME_RE.search(str(name)))


def _crc(key):
    return zlib.crc32(str(key).encode("utf-8"))


def _pick(seq, key):
    return seq[_crc(key) % len(seq)]


def guest_count(kind, key):
    """How many guest chambers this house keeps: a keyed choice inside the
    profile's (lo, hi) range."""
    lo, hi = PROFILES[kind]["guest_rooms"]
    return lo + _crc(f"guests|{key}") % (hi - lo + 1)


# ---------------------------------------------------------------------------
# Grades
# ---------------------------------------------------------------------------

def grade_for_county_inn(county_id, county_wealth, has_kings_road, toll_count):
    """The kind of a county's Traveler's Inn: richer and busier road, higher
    kind. alehouse, inn or coaching_inn — never great_tavern (a roadside inn is
    not a city's hall). crc32-keyed on the county, so deterministic.

    Score: the county's wealth band (0 poor, 1 plain, 2 rich) + 1 on the King's
    Road + 0.5 for one toll house or 1 for two or more + a keyed -0.5 / 0 / +0.5.
    Under 1.0 an alehouse, under 2.5 an inn, else a coaching inn."""
    try:
        w = float(county_wealth)
    except (TypeError, ValueError):
        w = 1.0
    band = 0 if w < 1.0 else 1 if w < 1.5 else 2
    n_toll = int(toll_count or 0)
    score = float(band)
    if has_kings_road:
        score += 1.0
    score += 1.0 if n_toll >= 2 else 0.5 if n_toll == 1 else 0.0
    score += (_crc(f"inngrade|{county_id}") % 3 - 1) * 0.5
    if score < 1.0:
        return "alehouse"
    if score < 2.5:
        return "inn"
    return "coaching_inn"


def grade_for_town(settlement_type, wealth_mult, archetype):
    """The kind of a tavern or inn in a settlement. `archetype` is the charter
    NAME where it is known ("Great Tavern", "Merchant's Inn", "Village Tavern")
    else the subcategory ("Tavern", "Inn"); a lot's "Tavern [3]" is read as
    "Tavern". village -> alehouse; a town's Tavern or Inn -> inn (a rich town's
    Inn -> coaching_inn); a city's Great Tavern -> great_tavern; a Merchant's Inn
    (and a city's Inn) -> coaching_inn. None when the archetype is no venue."""
    name = _norm(_SEQ_SUFFIX_RE.sub("", str(archetype or "")))
    base = _KIND_BY_NAME.get(name)
    if base is None:
        return None
    stype = settlement_type if settlement_type in ("Village", "Town", "City") else "Town"
    try:
        mult = float(wealth_mult)
    except (TypeError, ValueError):
        mult = 1.0
    if base == "great_tavern":
        return "great_tavern"
    if stype == "Village":
        return "alehouse"
    if name == "merchant's inn":
        return "coaching_inn"
    if name in ("inn", "the cozy inn", "traveler's inn", "coaching inn"):
        if stype == "City" or mult >= 1.5:
            return "coaching_inn"
        return "inn"
    return base


# ---------------------------------------------------------------------------
# The sign over the door (a UI / narration label, never spoken text)
# ---------------------------------------------------------------------------

SIGN_NOUNS = (
    "Hart", "Stag", "Boar", "Swan", "Bell", "Plough", "Crown", "Oak", "Lamb",
    "Lion", "Fox", "Falcon", "Raven", "Dragon", "Anchor", "Wheatsheaf", "Mitre",
    "Cock", "Hound", "Bull", "Goat", "Hare", "Dove", "Eagle", "Ram", "Rose",
    "Thistle", "Griffin", "Pelican", "Harrow", "Cross Keys", "Barley Mow",
)
SIGN_ADJECTIVES = (
    "White", "Red", "Black", "Green", "Golden", "Silver", "Blue", "Crowned",
    "Grey", "Pied", "Royal", "Old", "Merry", "Wise", "Winged", "Laughing",
)
SIGN_COUNTED = (
    ("Three", ("Tuns", "Cups", "Cranes", "Hounds", "Swans", "Horseshoes", "Kings")),
    ("Two", ("Brewers", "Chairmen", "Magpies", "Bells")),
    ("Seven", ("Stars", "Sleepers")),
    ("Four", ("Alls", "Winds")),
)
SIGN_POSSESSIVE_HEADS = ("Boar", "King", "Saracen", "Bishop", "Abbot", "Hunter", "Miller", "Drover")


def sign_name(structure_id):
    """The name painted on the inn's sign — deterministic per structure.
    "The White Hart", "The Plough", "The Three Tuns", "The Green Man", "The
    Crowned Hart", "The Swan and Bell", "The Boar's Head"."""
    key = f"sign|{structure_id}"
    pattern = _crc(key) % 7
    if pattern == 0:
        return f"The {_pick(SIGN_ADJECTIVES, key + '|a')} {_pick(SIGN_NOUNS, key + '|n')}"
    if pattern == 1:
        return f"The {_pick(SIGN_NOUNS, key + '|n')}"
    if pattern == 2:
        a = _pick(SIGN_NOUNS, key + '|n')
        b = _pick(SIGN_NOUNS, key + '|m')
        if a == b:
            b = SIGN_NOUNS[(SIGN_NOUNS.index(b) + 1) % len(SIGN_NOUNS)]
        return f"The {a} and {b}"
    if pattern == 3:
        num, things = _pick(SIGN_COUNTED, key + '|c')
        return f"The {num} {_pick(things, key + '|t')}"
    if pattern == 4:
        return f"The {_pick(SIGN_POSSESSIVE_HEADS, key + '|p')}'s Head"
    if pattern == 5:
        return f"The {_pick(SIGN_ADJECTIVES, key + '|a')} Man"
    return f"The {_pick(SIGN_ADJECTIVES, key + '|a')} {_pick(SIGN_NOUNS, key + '|n')}"


def blob_fields(structure_id, subcategory, name, settlement_type, wealth_mult):
    """{venue_kind, venue_grade, sign_name} for a structure being CREATED, or
    {} when its subcategory is no venue. The one call every creation site makes.
    `name` is the charter name where there is one (it can say "Great Tavern"
    when the subcategory only says "Tavern"); a lot passes its archetype."""
    if kind_for_subcategory(subcategory) is None:
        return {}
    kind = grade_for_town(settlement_type, wealth_mult, name) \
        or grade_for_town(settlement_type, wealth_mult, subcategory) \
        or kind_for_subcategory(subcategory)
    return {"venue_kind": kind, "venue_grade": kind, "sign_name": sign_name(structure_id)}


# ---------------------------------------------------------------------------
# Context from the database (a live conn)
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


def _wealth_mult(county_blob):
    """The capital multiplier trade_engine and the Town/City rule read."""
    try:
        v = _json(county_blob).get("wealth_mult")
        return float(v) if v is not None else 1.0
    except (TypeError, ValueError):
        return 1.0


def settlement_context(conn, settlement_id):
    """(settlement_type, wealth_mult) for a Settlement or Village — the same
    durable rule trade_engine._settlement_of uses (a Settlement whose county
    wealth_mult is 2.0 or more is a City). ("Town", 1.0) when it cannot be
    read."""
    try:
        rows = _rows(
            conn,
            "MATCH (s:LocationNode {id: $s}) "
            "OPTIONAL MATCH (c:LocationNode)-[:CONTAINS]->(s) "
            "RETURN s.type, s.blob, c.blob ORDER BY c.id",
            {"s": settlement_id})
    except Exception:
        return "Town", 1.0
    if not rows:
        return "Town", 1.0
    ptype, sblob, cblob = rows[0]
    mult = _wealth_mult(cblob)
    if ptype == "Village":
        return "Village", mult
    kind = _json(sblob).get("kind")
    if kind in ("City", "Town"):
        return kind, mult
    return ("City" if mult >= 2.0 else "Town"), mult


def county_inn_context(conn, poi_id):
    """What grades a county's Traveler's Inn: {county_id, wealth, kings_road,
    toll_count}.

    The county is the inn's CONTAINS parent; an inn minted before the atlas
    epic has none and is found by its name ("{county} Inn"). Wealth is
    tolls.county_wealth (the POI pass's `wealth`, else `wealth_mult`).

    KING'S ROAD PROXY. The world's King's Road is a HAS_ROAD of travel_cost 1
    between two Fortifications (the planner in poi_generator, and
    tolls.plan_toll_sites for the marches, both mean exactly that). A county
    "has" it when one of its own members is the Fortification end of such an
    edge: one CONTAINS hop and one edge scan, no county payload needed. Cost 1
    alone is NOT enough — a county's local roads cost 1 as well."""
    from db import tolls

    county_id, cblob = None, None
    rows = _rows(
        conn,
        "MATCH (c:LocationNode)-[:CONTAINS]->(p:LocationNode {id: $p}) "
        "WHERE c.type = 'County' RETURN c.id, c.blob ORDER BY c.id",
        {"p": poi_id})
    if rows:
        county_id, cblob = rows[0]
    else:
        nrow = _rows(conn, "MATCH (p:LocationNode {id: $p}) RETURN p.name", {"p": poi_id})
        pname = nrow[0][0] if nrow else None
        if pname and str(pname).endswith(" Inn"):
            rows = _rows(
                conn,
                "MATCH (c:LocationNode) WHERE c.type = 'County' AND c.name = $n "
                "RETURN c.id, c.blob ORDER BY c.id",
                {"n": str(pname)[:-len(" Inn")]})
            if rows:
                county_id, cblob = rows[0]
    if county_id is None:
        return {"county_id": None, "wealth": 1.0, "kings_road": False, "toll_count": 0}

    kings = _rows(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(a:LocationNode)-[e:HAS_ROAD]->(b:LocationNode) "
        "WHERE a.type = 'Fortification' AND b.type = 'Fortification' AND e.travel_cost = 1 "
        "RETURN count(e)",
        {"c": county_id})
    names = _rows(
        conn,
        "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(x:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' AND (s.name = $pass OR s.name ENDS WITH $bridge "
        "OR s.name ENDS WITH $march OR s.name ENDS WITH $ferry) RETURN s.name",
        {"c": county_id, "pass": tolls.PASS_GATE_NAME,
         "bridge": tolls._BRIDGE_SUFFIX, "march": tolls._MARCH_SUFFIX, "ferry": tolls._FERRY_SUFFIX})
    return {
        "county_id": county_id,
        "wealth": tolls.county_wealth(cblob),
        "kings_road": bool(kings and kings[0][0]),
        "toll_count": sum(1 for (n,) in names if tolls.toll_kind(n)),
    }


def county_inn_kind(conn, poi_id):
    """The grade of a county's Traveler's Inn, read from its county."""
    ctx = county_inn_context(conn, poi_id)
    return grade_for_county_inn(ctx["county_id"] or poi_id, ctx["wealth"],
                                ctx["kings_road"], ctx["toll_count"])


def _profile_view(kind, structure_id, sign):
    prof = dict(PROFILES[kind])
    prof.update({"kind": kind, "grade": kind, "sign_name": sign, "structure_id": structure_id,
                 "guest_count": guest_count(kind, structure_id)})
    return prof


def venue_of(conn, structure_id):
    """The venue profile of a structure, or None when it is no venue.

    Reads venue_kind / venue_grade / sign_name from the structure's blob and
    returns the PROFILES entry merged in (plus kind, grade, sign_name and the
    keyed guest_count). A venue-type structure (an exact subcategory match) with
    no venue_kind — an inn from an old world — is graded here from its
    settlement (or county), the three keys WRITTEN to its blob once, and
    returned.

    WRITE HAZARD. trade_engine rewrites a structure's WHOLE blob from the copy
    shop_of loaded (`_save_blob(ctxt["blob"])`), so a key written between that
    load and that save is lost, and a write of ours made from a stale blob would
    undo the till. So the blob is read FRESH immediately before the write, only
    our three keys are set, and the whole blob is saved straight back. A caller
    that holds a shop_of ctxt open must not call venue_of before it saves; the
    creation sites avoid the problem altogether by writing the keys into the new
    blob."""
    rows = _rows(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.name, n.blob, n.type",
                 {"id": structure_id})
    if not rows:
        return None
    name, raw, ntype = rows[0]
    blob = _json(raw)
    kind = blob.get("venue_kind")
    if kind in PROFILES:
        sign = blob.get("sign_name")
        if not sign:
            sign = _write_keys(conn, structure_id, {"sign_name": sign_name(structure_id)})["sign_name"]
        return _profile_view(kind, structure_id, sign)
    sub = blob.get("charter_subcategory")
    if kind_for_subcategory(sub) is None:
        return None
    parent = blob.get("parent_settlement_id")
    kind = None
    if parent:
        prow = _rows(conn, "MATCH (p:LocationNode {id: $p}) RETURN p.type", {"p": parent})
        ptype = prow[0][0] if prow else None
        if ptype == "Traveler's Inn":
            kind = county_inn_kind(conn, parent)
        else:
            stype, mult = settlement_context(conn, parent)
            kind = grade_for_town(stype, mult, name) or grade_for_town(stype, mult, sub)
    if kind is None:
        kind = kind_for_subcategory(sub)
    fields = {"venue_kind": kind, "venue_grade": kind, "sign_name": sign_name(structure_id)}
    _write_keys(conn, structure_id, fields)
    return _profile_view(kind, structure_id, fields["sign_name"])


def _write_keys(conn, structure_id, fields):
    """Set `fields` on the structure's blob: a FRESH read, our keys only, the
    whole blob saved back (see venue_of's WRITE HAZARD)."""
    rows = _rows(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.blob", {"id": structure_id})
    blob = _json(rows[0][0]) if rows else {}
    blob.update(fields)
    conn.execute("MATCH (n:LocationNode {id: $id}) SET n.blob = $b",
                 {"id": structure_id, "b": json.dumps(blob)})
    return fields


# ---------------------------------------------------------------------------
# The building (pure geometry — poi_generator furnishes what this lays out)
# ---------------------------------------------------------------------------

STRIP_W = 2.0          # the stair strip / upper landing
MIN_CELL = 3.0         # the shortest a guest room may run along the landing
GUEST_NAMES = (
    "Rose", "Lamb", "Hart", "Swan", "Bell", "Crown", "Heron", "Thistle", "Wren",
    "Dove", "Oak", "Fox", "Stag", "Plough", "Falcon", "Willow",
)


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def plan_inn(w, l, n_guest, best, rng, loft=True):
    """Lay out an inn in a w x l footprint, local frame (x in [-w/2, w/2], y in
    [-l/2, l/2], the front door on the -y face).

    Returns {"rooms": [...], "links": [(key, key)...]}. A room is {key, name,
    rect (x1, y1, x2, y2), z, role, reserved, kind, windows}. Rooms of a floor
    TILE the footprint exactly (no gaps, no overlap), every room is joined by a
    link (same-floor doors; the two stair rooms are joined by the caller), and
    the plan degrades with the footprint rather than failing:

      ground  Taproom across the front; behind it a stair strip (a Stairs room,
              with a Back Passage ahead of it when the band is deep) between
              two columns. Wide and deep enough: Kitchen over Cellar &
              Storeroom on one side, Yard & Stables on the other. Otherwise the
              Yard is dropped and the columns are Kitchen and Cellar &
              Storeroom (one column, "Kitchen & Storeroom" when narrow and
              shallow too).
      upper   the same strip as a landing ending in the Stairs, and a row of
              cells down each side: the Common Loft, the Keeper's Chamber, the
              Best Chamber when the house keeps one, then guest chambers as many
              as fit (no cell is shorter than MIN_CELL).

    `rng` (a random.Random) names the guest chambers and picks the loft's side;
    the same rng gives the same plan. `loft` is the profile's common_loft."""
    hw, hl = w / 2.0, l / 2.0
    single = w < 7.6
    if single:
        sx1, sx2 = -hw, -hw + STRIP_W
        cols = [("main", sx2, hw)]
    else:
        sx1, sx2 = -STRIP_W / 2.0, STRIP_W / 2.0
        cols = [("L", -hw, sx1), ("R", sx2, hw)]

    td = _clamp(l * 0.5, 4.0, 13.0)
    td = min(td, max(2.4, l - 2.4))
    bd = l - td
    y_s1 = -hl + td

    rooms = []
    links = []

    def room(key, name, rect, z, role=None, reserved=False, kind=None, windows=True):
        rooms.append({"key": key, "name": name, "rect": tuple(float(v) for v in rect), "z": z,
                      "role": role, "reserved": reserved, "kind": kind, "windows": windows})

    # ---- ground -------------------------------------------------------------
    room("taproom", "Taproom", (-hw, -hl, hw, y_s1), 0)

    sdp = bd if bd <= 6.4 else 5.0                  # the stairs' own depth
    y_st = hl - sdp                                 # where the stairs begin
    if sdp < bd:
        room("passage", "Back Passage", (sx1, y_s1, sx2, y_st), 0)
        room("stairs0", "Stairs", (sx1, y_st, sx2, hl), 0)
        links += [("taproom", "passage"), ("passage", "stairs0")]
    else:
        room("stairs0", "Stairs", (sx1, y_s1, sx2, hl), 0)
        links.append(("taproom", "stairs0"))

    full = (not single) and bd >= 7.2 and w >= 9.0
    if full:
        kd = bd * 0.5
        room("kitchen", "Kitchen", (-hw, y_s1, sx1, y_s1 + kd), 0)
        room("store", "Cellar & Storeroom", (-hw, y_s1 + kd, sx1, hl), 0)
        room("yard", "Yard & Stables", (sx2, y_s1, hw, hl), 0)
        links += [("taproom", "kitchen"), ("kitchen", "store"), ("taproom", "yard")]
    elif not single:
        room("kitchen", "Kitchen", (-hw, y_s1, sx1, hl), 0)
        room("store", "Cellar & Storeroom", (sx2, y_s1, hw, hl), 0)
        links += [("taproom", "kitchen"), ("taproom", "store")]
    else:
        _n, ca, cb = cols[0]
        if bd >= 6.8:
            kd = bd * 0.55
            room("kitchen", "Kitchen", (ca, y_s1, cb, y_s1 + kd), 0)
            room("store", "Cellar & Storeroom", (ca, y_s1 + kd, cb, hl), 0)
            links += [("taproom", "kitchen"), ("kitchen", "store")]
        else:
            room("kitchen", "Kitchen & Storeroom", (ca, y_s1, cb, hl), 0)
            links.append(("taproom", "kitchen"))

    # ---- upper --------------------------------------------------------------
    room("stairs1", "Stairs", (sx1, y_st, sx2, hl), 1)
    room("landing", "Upper Landing", (sx1, -hl, sx2, y_st), 1)
    links.append(("landing", "stairs1"))

    items = []     # (key, name, weight, role, reserved, kind)
    if loft:
        items.append(("loft", "Common Loft", 1.7, None, False, "bedroom"))
    items.append(("keeper", "Keeper's Chamber", 1.0, None, False, None))
    if best:
        items.append(("best", "Best Chamber", 1.3, "guest_chamber", True, None))
    names = list(GUEST_NAMES)
    rng.shuffle(names)
    for i in range(max(0, int(n_guest))):
        items.append((f"guest{i}", f"The {names[i % len(names)]} Chamber", 1.0, "guest_chamber", True, None))

    units = {sid: l / MIN_CELL for sid, _a, _b in cols}
    if rng.random() < 0.5:
        side_order = [c[0] for c in cols][::-1]
    else:
        side_order = [c[0] for c in cols]
    placed = {sid: [] for sid in units}
    for it in items:
        wt = it[2]
        cands = sorted(units, key=lambda s: (-units[s], side_order.index(s)))
        for s in cands:
            if units[s] + 1e-9 >= wt:
                placed[s].append(it)
                units[s] -= wt
                break
    rank = {"keeper": 0, "loft": 1, "best": 2}
    for sid, xa, xb in cols:
        lst = sorted(placed[sid], key=lambda it: (rank.get(it[0], 3), it[0]))
        total = sum(it[2] for it in lst)
        if not lst:
            continue
        y = hl
        # from the back (stairs end) toward the front
        for idx, (key, name, wt, role, reserved, kind) in enumerate(lst):
            ln = l * wt / total
            y_hi = y
            y_lo = -hl if idx == len(lst) - 1 else y - ln
            room(key, name, (xa, y_lo, xb, y_hi), 1, role=role, reserved=reserved, kind=kind)
            y = y_lo
            # the door goes to whichever of landing / stairs the cell borders most
            over_land = max(0.0, min(y_hi, y_st) - max(y_lo, -hl))
            over_stair = max(0.0, min(y_hi, hl) - max(y_lo, y_st))
            links.append((key, "landing" if over_land >= over_stair else "stairs1"))
    return {"rooms": rooms, "links": links}

