"""THE HOUSES OF WORSHIP (bug batch 11-21, P10; report 20261120-215446 "the castle chapel interior"): the Shrine, the
Chapel, the Church, the Cathedral and the Monastery (and the wilderness Isolated Monastery) laid out on the POI interiors
engine (db/landmark_plans.py: the plan builder and the emitter; db/landmark_zones.py: the zones furnishing) instead of
poi_generator's generic kit, where a Shrine came out a shop Workshop with a counter, a Chapel or a Church the two-floor
workshop (a store room, "Upper Living quarters", a study with a loom), a Cathedral eight rooms whose transepts overlapped
its aisles and five props, and a Monastery four props and not one bed. Only the keep's own chapel was real.

THE PROGRAMS (`_geometry`): local frame as every town building's -- x in [-w/2, w/2], y in [-l/2, l/2], the street door
at (0, -l/2) -- and the holy end at the far (+y) end, so one walks in at the west door and up the nave to the altar.
  Shrine      one small room, its holy thing on the far wall; a lot wide enough gives the keeper an alcove beside it.
  Chapel      the nave, the sanctuary across its far end (the full width, or narrowed between a vestry and the
              priest's chamber), the vestry off the sanctuary (the priest sleeps there when the lot has no chamber).
  Church      the CROSS the settlement tier draws (settlementBuildings.ts `slot.shape === 'cross'`: the nave a strip
              half the lot wide, the transept the full width across [0.01 l, 0.27 l]): the nave, the choir in the
              crossing, the chancel beyond it (flat-ended, or stepped in like an apse), the vestry in one arm and the
              priest's chamber (with a side chapel before it, on a deep arm) in the other.
  Cathedral   the same cross, big: a narthex, the nave between its aisles (each cut into BAYS that open on the nave),
              the crossing between two transepts (an outer transept chapel on a wide arm), the choir, the presbytery and
              the lady chapel beyond, the sacristy and treasury down one side of the choir, the chapter house and the
              canons' lodging down the other. No two rooms overlap (validate_plan says so, and the probe).
  Monastery   the church along the far side, the cloister garth in the middle, the dormitory (with its beds) and the
              chapter house down one range, the scriptorium and the cellarer's store down the other, the refectory and
              the kitchen either side of the outer parlour the gate opens into; a small house has a cloister walk in
              place of the garth.
Every one varies by its own seed (siting.unit on the lot and the structure): proportions, which side the vestry falls,
an apse or a flat end, how many bays, the ranges' order -- never one template.

FAITH-NATIVE (religion_catalog: ten faiths). The building's faith (the blob's `faith` / the charter's faith_override /
the county's) is handed in, and each faith's TRADITION (`TRADITION`) names the rooms and fits them: a mosque's prayer
hall has its mihrab on the far wall, its minbar beside it and prayer rugs in rows on a carpet (no pews); a synagogue
its ark, its bimah and benches; a hof its fire pit, its high seat and the idols in the afhús; the Orthodox their icon
screen and no pews; the Cathars a bare table and the book. A faith the caller cannot name yet (the world forge builds
before the county's faith is decided) gets the Latin fittings, which population_engine.holy_fittings_rename turns to the
county's faith afterwards, as it always has.

TALL. The worship rooms carry a room_role in TALL_ROLES (interiorStyles.ts, keep_dims.py): `grounds_chapel` for the
main one (db/bodies.py lays the dead there, schedule_model keeps it apart from a keep's chapel) and `sanctuary` for the
rest, so InteriorTier raises their storey to the great hall's 5 m. Everything here is one storey.

OLD WORLDS. Only a house of worship raised from now on is planned here: one whose rooms already stand keeps them.
"""

from db import landmark_plans as lp
from db import landmark_zones as lz
from db.siting import unit as _unit

RELIGIOUS_KINDS = ("Shrine", "Chapel", "Church", "Cathedral", "Monastery", "Isolated Monastery")
RELIGIOUS_PLAN_VERSION = 1       # written on every Room blob (`religious_plan`)
MAIN_ROLE = "grounds_chapel"     # the main worship room (bodies.chapel_room, schedule_model's grounds-chapel pool)
WORSHIP_ROLE = "sanctuary"       # every other worship room: tall too (TALL_ROLES)

# The pieces this module adds that the castle's FOOTPRINT table has no size for (half across the facing, half along
# it), read off the client's meshes (interiorProps SPECS altar, font, screen, pool, fountain; the new lectern, pulpit,
# minbar, prayer_rug, bimah). Registered beside landmark_zones' own (its size_of reads NEW_SIZE first) and never over
# an existing entry, so no other plan's piece changes size.
SIZES = {
    "Altar": (0.8, 0.45), "Baptismal Font": (0.48, 0.48), "Rood Screen": (1.2, 0.12), "Icon Screen": (0.75, 0.12),
    "Pulpit": (0.6, 0.6), "Minbar": (0.5, 1.3), "Prayer Rug": (0.45, 0.75), "Felt Mat": (0.6, 0.9),
    "Bimah": (1.28, 1.25), "Torah Ark": (0.65, 0.35), "Mihrab": (0.65, 0.35), "Fire Pit": (0.6, 0.6),
    "High Seat": (0.45, 0.45), "Moon Pool": (1.05, 1.05), "Mikveh Pool": (1.05, 1.05),
    "Ablution Fountain": (0.8, 0.8), "Cloister Fountain": (0.8, 0.8), "Reliquary Chest": (0.5, 0.33),
    "Choir Bench": (0.8, 0.2), "Bishop's Throne": (0.45, 0.45), "Cairn Stones": (0.45, 0.45),
    "Eternal Lamp": (0.25, 0.25), "Seven-Branched Candelabrum": (0.4, 0.3), "Abbot's Chair": (0.3, 0.3),
}
for _n, _s in SIZES.items():
    lz.NEW_SIZE.setdefault(_n, _s)

# ---------------------------------------------------------------------------------------------------------------------
# THE TRADITIONS: what each faith's house is called inside, and what stands in it
# ---------------------------------------------------------------------------------------------------------------------
TRADITION = {"rel_catholic": "latin", "rel_orthodox": "orthodox", "rel_cathar": "cathar", "rel_sunni": "mosque",
             "rel_jewish": "synagogue", "rel_norse": "norse", "rel_tengri": "tengri", "rel_slavic": "slavic",
             "rel_matriarchal": "moon", "rel_atheism": "plain"}

_LATIN = {
    "nave": "Nave", "sanctuary": "Sanctuary", "chancel": "Chancel", "choir": "Choir", "vestry": "Vestry",
    "chamber": "Priest's Chamber", "side_chapel": "Chantry Chapel", "shrine": "Shrine", "alcove": "Keeper's Alcove",
    "narthex": "Narthex", "aisle": "Aisle", "crossing": "Crossing", "transept": "Transept",
    "transept_chapel": "Transept Chapel", "presbytery": "Presbytery", "lady": "Lady Chapel",
    "chapter": "Chapter House", "sacristy": "Sacristy", "treasury": "Treasury", "lodging": "Canons' Lodging",
    "church": "Abbey Church", "cloister": "Cloister Garth", "walk": "Cloister Walk", "refectory": "Refectory",
    "kitchen": "Kitchen", "parlour": "Outer Parlour", "dormitory": "Dormitory", "scriptorium": "Scriptorium",
    "cellar": "Cellarer's Store", "abbot": "Abbot's Lodging"}
NAMES = {
    "latin": {},
    "orthodox": {"choir": "Solea", "vestry": "Diaconicon", "sacristy": "Prothesis", "crossing": "Dome Crossing",
                 "lady": "Chapel of the Theotokos", "church": "Katholikon", "dormitory": "Monks' Cells",
                 "abbot": "Hegumen's Lodging", "lodging": "Clergy Lodging", "side_chapel": "Side Chapel"},
    "cathar": {"nave": "Meeting Hall", "sanctuary": "Table of the Word", "chancel": "Table of the Word",
               "choir": "Inner Hall", "vestry": "Almonry", "chamber": "Perfect's Cell",
               "side_chapel": "Consolamentum Room", "shrine": "Hidden Shrine", "crossing": "Inner Hall",
               "transept": "Believers' Hall", "transept_chapel": "Consolamentum Room",
               "presbytery": "Table of the Word", "lady": "Room of the Gospel", "chapter": "Chapter of the Perfect",
               "sacristy": "Almonry", "treasury": "Alms Store", "lodging": "Perfects' Cells", "church": "Meeting Hall",
               "cloister": "Garden", "dormitory": "Hospice Ward", "scriptorium": "Copying Room",
               "cellar": "Store", "abbot": "Elder's Cell"},
    "mosque": {"nave": "Prayer Hall", "sanctuary": "Mihrab Bay", "chancel": "Mihrab Bay", "choir": "Maqsura",
               "vestry": "Ablution Room", "chamber": "Imam's Chamber", "side_chapel": "Women's Prayer Room",
               "shrine": "Musalla", "alcove": "Keeper's Alcove", "narthex": "Portico", "aisle": "Riwaq",
               "crossing": "Dome Chamber", "transept": "Prayer Hall Wing", "transept_chapel": "Women's Gallery",
               "presbytery": "Qibla Hall", "lady": "Library", "chapter": "Teaching Hall",
               "sacristy": "Ablution Room", "treasury": "Waqf Store", "lodging": "Imams' Lodging",
               "church": "Prayer Hall", "cloister": "Sahn", "walk": "Arcade", "refectory": "Dining Hall",
               "parlour": "Gate Hall", "dormitory": "Students' Cells", "scriptorium": "Library",
               "cellar": "Store", "abbot": "Mudarris's Chamber"},
    "synagogue": {"nave": "Prayer Hall", "sanctuary": "Ark Alcove", "chancel": "Ark Alcove", "choir": "Bimah Hall",
                  "vestry": "Genizah", "chamber": "Rabbi's Chamber", "side_chapel": "Women's Gallery",
                  "shrine": "Mikveh", "alcove": "Changing Room", "narthex": "Vestibule", "aisle": "Side Hall",
                  "crossing": "Bimah Hall", "transept": "Women's Section", "transept_chapel": "Women's Gallery",
                  "presbytery": "Ark Hall", "lady": "Study Hall", "chapter": "Beth Din Chamber",
                  "sacristy": "Genizah", "treasury": "Store of Scrolls", "lodging": "Scholars' Lodging",
                  "church": "Beth Midrash", "cloister": "Courtyard", "walk": "Covered Walk",
                  "refectory": "Dining Hall", "parlour": "Vestibule", "dormitory": "Students' Dormitory",
                  "scriptorium": "Library", "cellar": "Store", "abbot": "Rosh Yeshiva's Chamber"},
    "norse": {"nave": "Hof Hall", "sanctuary": "Afhús", "chancel": "Afhús", "choir": "Hearth Hall",
              "vestry": "Blót Store", "chamber": "Goði's Chamber", "side_chapel": "Hörgr", "shrine": "Vé",
              "alcove": "Keeper's Nook", "narthex": "Porch", "aisle": "Side Hall", "crossing": "Hearth Hall",
              "transept": "Feast Hall", "transept_chapel": "Hörgr", "presbytery": "Afhús", "lady": "Idol House",
              "chapter": "Oath Hall", "sacristy": "Blót Store", "treasury": "Hoard Room", "lodging": "Goðar Lodging",
              "church": "Hof", "cloister": "Blót Yard", "walk": "Covered Way", "refectory": "Feast Hall",
              "kitchen": "Cookhouse", "parlour": "Porch", "dormitory": "Sleeping Hall", "scriptorium": "Rune Room",
              "cellar": "Mead Store", "abbot": "Goði's Chamber"},
    "tengri": {"nave": "Spirit Hall", "sanctuary": "Sky Altar", "chancel": "Sky Altar", "choir": "Fire Circle",
               "vestry": "Offering Store", "chamber": "Shaman's Chamber", "side_chapel": "Ancestor Corner",
               "shrine": "Ovoo", "alcove": "Keeper's Nook", "narthex": "Threshold", "aisle": "Side Hall",
               "crossing": "Fire Circle", "transept": "Felt Hall", "transept_chapel": "Ancestor Corner",
               "presbytery": "Sky Altar", "lady": "Ancestor Hall", "chapter": "Elders' Council",
               "sacristy": "Offering Store", "treasury": "Offering Hoard", "lodging": "Shamans' Lodging",
               "church": "Spirit Hall", "cloister": "Sky Court", "walk": "Covered Way", "refectory": "Feast Hall",
               "parlour": "Threshold", "dormitory": "Sleeping Hall", "scriptorium": "Lore Room", "cellar": "Store",
               "abbot": "Elder Shaman's Chamber"},
    "slavic": {"nave": "Temple Hall", "sanctuary": "Idol Sanctum", "chancel": "Idol Sanctum", "choir": "Fire Hall",
               "vestry": "Offering Store", "chamber": "Volkhv's Chamber", "side_chapel": "Ancestor Shrine",
               "shrine": "Shrine of the Chur", "alcove": "Keeper's Nook", "narthex": "Porch", "aisle": "Side Hall",
               "crossing": "Fire Hall", "transept": "Feast Hall", "transept_chapel": "Ancestor Shrine",
               "presbytery": "Idol Sanctum", "lady": "Sanctum of Svantevit", "chapter": "Elders' Hall",
               "sacristy": "Offering Store", "treasury": "Temple Hoard", "lodging": "Volkhvy Lodging",
               "church": "Grove Temple", "cloister": "Grove Court", "walk": "Covered Way",
               "refectory": "Feast Hall", "parlour": "Porch", "dormitory": "Sleeping Hall",
               "scriptorium": "Lore Room", "cellar": "Mead Store", "abbot": "Elder Volkhv's Chamber"},
    "moon": {"nave": "Moon Hall", "sanctuary": "Moon Sanctum", "chancel": "Moon Sanctum", "choir": "Pool Hall",
             "vestry": "Robing Room", "chamber": "Priestess's Chamber", "side_chapel": "Mothers' Chapel",
             "shrine": "Moon Shrine", "narthex": "Moon Porch", "crossing": "Pool Hall", "transept": "Hall of Sisters",
             "transept_chapel": "Mothers' Chapel", "presbytery": "Moon Sanctum", "lady": "Chapel of the Crescent",
             "chapter": "Sisters' Chapter", "sacristy": "Robing Room", "treasury": "Silver Room",
             "lodging": "Priestesses' Lodging", "church": "Moon Chapel", "cloister": "Moon Garden",
             "parlour": "Gate Room", "dormitory": "Sisters' Dormitory", "scriptorium": "Weaving Room",
             "cellar": "Store", "abbot": "High Priestess's Chamber"},
    "plain": {"nave": "Meeting Hall", "sanctuary": "Speakers' End", "chancel": "Speakers' End", "choir": "Inner Hall",
              "vestry": "Store", "chamber": "Keeper's Chamber", "side_chapel": "Quiet Room", "shrine": "Quiet Room",
              "crossing": "Inner Hall", "transept": "Side Hall", "transept_chapel": "Quiet Room",
              "presbytery": "Speakers' End", "lady": "Quiet Room", "church": "Meeting Hall", "cloister": "Garden",
              "lodging": "Keepers' Lodging", "abbot": "Warden's Chamber"},
}
# the floor and wall of each slot (legacy tokens; interiorStyles.ts paints them), by tradition where it differs
_TIMBER_TRADS = {"norse": "plank", "slavic": "log", "tengri": "wattle"}
WORSHIP_SLOTS = ("nave", "sanctuary", "chancel", "choir", "side_chapel", "shrine", "narthex", "aisle", "crossing",
                 "transept", "transept_chapel", "presbytery", "lady", "church")
_KIND = {"vestry": "storage", "sacristy": "storage", "treasury": "storage", "cellar": "storage", "chamber": "bedroom",
         "alcove": "bedroom", "lodging": "bedroom", "dormitory": "bedroom", "abbot": "bedroom", "chapter": "hall",
         "refectory": "hall", "kitchen": "kitchen", "parlour": "passage", "walk": "passage", "cloister": "courtyard",
         "scriptorium": "workshop"}


def tradition_of(faith):
    """The tradition a faith id builds in ("latin" for none: the forge's default, renamed later)."""
    if not faith:
        return "latin"
    try:
        from db import religion_catalog as cat
        fid = cat.resolve_id(faith)
        if fid in TRADITION:
            return TRADITION[fid]
        group = (cat.get(fid) or {}).get("group")
    except Exception:
        fid, group = faith, None
    return TRADITION.get(fid) or {"christian": "latin", "abrahamic": "synagogue", "pagan": "norse",
                                  "none": "plain"}.get(group, "latin")


def room_name(trad, slot):
    return NAMES.get(trad, {}).get(slot) or _LATIN[slot]


def _u(key, tag):
    return _unit(f"{key}|{tag}")


def _lerp(lo, hi, f):
    return lo + (hi - lo) * f


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


# ---------------------------------------------------------------------------------------------------------------------
# THE GEOMETRY (pure): [(slot, rect)], [(slot, slot, door kind | None)], the entrance slot, the beds wanted per slot
# ---------------------------------------------------------------------------------------------------------------------
GRAND_SPAN = 3.4                 # a shared wall this long opens as an arch (doors.half_w("grand") 1.1 + jambs)
# (Neon diff2 #1: the floors are the least lots whose rooms are all 1.9 m a side and whose altar, mihrab or ark finds its
# place on every faith: below them the chapel's sanctuary or the cathedral's nave shrinks to nothing, so _chapel and
# _cathedral also clamp, defensively. A church under 12 x 18 m is a chapel.)
MIN_LOT = {"Shrine": (2.6, 3.2), "Chapel": (6.5, 9.0), "Church": (6.5, 9.0), "Cathedral": (34.0, 50.0),
           "Monastery": (14.0, 20.0), "Isolated Monastery": (16.0, 22.0)}


def _shrine(w, l, key):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    aw = _clamp(0.36 * w, 1.9, 2.6)
    if w >= 5.6 and l >= 5.0 and w / 2.0 - aw >= 1.0:
        ya = _lerp(y0, y1, _lerp(0.25, 0.45, _u(key, "alcove")))
        rooms = [("shrine", (x0, y0, x1 - aw, y1)), ("alcove", (x1 - aw, ya, x1, y1))]
        return rooms, [("shrine", "alcove", None)], "shrine", {"alcove": 1}
    # (the keeper sleeps by the holy thing when the floor holds a pallet beside it: a 3 m square wayside shrine does not)
    return [("shrine", (x0, y0, x1, y1))], [], "shrine", ({"shrine": 1} if w * l >= 13.5 else {})


def _chapel(w, l, key):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    # (the vestry the priest sleeps in wants his bed clear of its door, and the altar the arch: 3.6 m deep, 3.2 wide at the least)
    sd = _clamp(_lerp(0.24, 0.32, _u(key, "sd")) * l, 3.6, 5.4)
    ys = y1 - sd
    rooms = [("nave", (x0, y0, x1, ys))]
    links = []
    side = min(_clamp(_lerp(0.22, 0.3, _u(key, "side")) * w, 3.2, 3.8), w - 2.2)
    if w - 2.0 * side >= 3.8 and (w >= 10.5 or _u(key, "apse") < 0.5):
        # the sanctuary narrowed between the vestry and the priest's chamber (the "apse")
        rooms += [("chamber", (x0, ys, x0 + side, y1)), ("sanctuary", (x0 + side, ys, x1 - side, y1)),
                  ("vestry", (x1 - side, ys, x1, y1))]
        links += [("nave", "sanctuary", "grand"), ("sanctuary", "vestry", None), ("nave", "chamber", None)]
        beds = {"chamber": 1}
    else:
        # the flat end: the sanctuary the width of the nave but for the vestry, where the priest sleeps
        rooms += [("sanctuary", (x0, ys, x1 - side, y1)), ("vestry", (x1 - side, ys, x1, y1))]
        links += [("nave", "sanctuary", "grand"), ("sanctuary", "vestry", None)]
        beds = {"vestry": 1}
    return rooms, links, "nave", beds


def _cross_bands(w, l):
    """The settlement tier's cross (settlementBuildings.ts): the nave strip half the lot wide, the transept the full
    width from 0.01 l to 0.27 l (its centre 0.14 l behind the middle, 0.26 l deep)."""
    return 0.5 * w, (0.01 * l, 0.27 * l)


def _church(w, l, key):
    if w < 12.0 or l < 18.0:
        return _chapel(w, l, key)
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    nw, (t0, t1) = _cross_bands(w, l)
    h = nw / 2.0
    rooms = [("nave", (-h, y0, h, t0)), ("choir", (-h, t0, h, t1))]
    links = [("nave", "choir", "grand")]
    # the chancel: flat-ended at the strip's width, or stepped in like an apse
    cw = nw if _u(key, "apse") < 0.45 else max(4.2, nw * _lerp(0.62, 0.78, _u(key, "apse_w")))
    rooms.append(("chancel", (-cw / 2.0, t1, cw / 2.0, y1)))
    links.append(("choir", "chancel", "grand"))
    # the arms: the vestry in one, the priest's chamber (behind a side chapel on a deep arm) in the other
    rooms.append(("vestry", (x0, t0, -h, t1)))
    links.append(("choir", "vestry", None))
    if t1 - t0 >= 7.0 and _u(key, "side_chapel") < 0.6:
        ym = _lerp(t0, t1, 0.55)
        rooms += [("side_chapel", (h, t0, x1, ym)), ("chamber", (h, ym, x1, t1))]
        links += [("choir", "side_chapel", None), ("side_chapel", "chamber", None)]
    else:
        rooms.append(("chamber", (h, t0, x1, t1)))
        links.append(("choir", "chamber", None))
    return rooms, links, "nave", {"chamber": 1}


def _cathedral(w, l, key):
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    nw, (t0, t1) = _cross_bands(w, l)
    h = nw / 2.0
    aw = _clamp(_lerp(0.2, 0.25, _u(key, "aisle")) * nw, 3.2, 7.0)
    aw = min(aw, h - 1.2)
    c = h - aw                                     # the nave's half width between its aisles
    nd = _clamp(0.07 * l, 4.0, 8.0)
    yn = y0 + nd
    rooms = [("narthex", (-h, y0, h, yn)), ("nave", (-c, yn, c, t0))]
    links = [("narthex", "nave", "grand")]
    # the aisles in bays (each opens on the nave)
    span = t0 - yn
    nb = int(_clamp(round(span / _lerp(9.0, 13.0, _u(key, "bay"))), 2, 5))
    ys = [_lerp(yn, t0, i / nb) for i in range(nb + 1)]
    for s, (ax1, ax2) in (("w", (-h, -c)), ("e", (c, h))):
        for i in range(nb):
            k = f"aisle_{s}{i}"
            rooms.append((k, (ax1, ys[i], ax2, ys[i + 1])))
            links.append(("nave", k, "grand"))
            if i:
                links.append((f"aisle_{s}{i - 1}", k, None))
        links.append(("narthex", f"aisle_{s}0", None))
    # the crossing, the transepts (an outer chapel on a wide arm)
    rooms.append(("crossing", (-c, t0, c, t1)))
    links.append(("nave", "crossing", "grand"))
    arm = x1 - c
    for s, sg in (("w", -1.0), ("e", 1.0)):
        tk = f"transept_{s}"
        if arm >= 13.0:
            cwid = _clamp(arm * _lerp(0.3, 0.4, _u(key, f"tchap{s}")), 5.0, 9.0)
            inner, outer = (c, x1 - cwid), (x1 - cwid, x1)
            rooms.append((tk, _xr(sg, inner, t0, t1)))
            rooms.append((f"transept_chapel_{s}", _xr(sg, outer, t0, t1)))
            links.append((tk, f"transept_chapel_{s}", "grand"))
        else:
            rooms.append((tk, _xr(sg, (c, x1), t0, t1)))
        links += [("crossing", tk, "grand"), (f"aisle_{s}{nb - 1}", tk, None)]
    # beyond the crossing: the choir, the presbytery, the lady chapel; the side ranges
    rest = y1 - t1
    yc = t1 + rest * _lerp(0.32, 0.4, _u(key, "choir"))
    yl = t1 + rest * _lerp(0.66, 0.74, _u(key, "lady"))
    lw = _clamp(2.0 * c * _lerp(0.55, 0.8, _u(key, "lady_w")), 5.0, 2.0 * c)
    rooms += [("choir", (-c, t1, c, yc)), ("presbytery", (-c, yc, c, yl)), ("lady", (-lw / 2.0, yl, lw / 2.0, y1))]
    links += [("crossing", "choir", "grand"), ("choir", "presbytery", "grand"), ("presbytery", "lady", "grand")]
    ym = _lerp(t1, yl, _lerp(0.45, 0.6, _u(key, "ranges")))
    first, second = (("sacristy", "treasury") if _u(key, "sac") < 0.5 else ("treasury", "sacristy"))
    rooms += [(first, (-h, t1, -c, ym)), (second, (-h, ym, -c, yl)),
              ("chapter", (c, t1, h, ym)), ("lodging", (c, ym, h, yl))]
    links += [("choir", first, None), (first, second, None), ("choir", "chapter", None), ("chapter", "lodging", None)]
    if first == "treasury":
        links.append(("presbytery", "sacristy", None))
    return rooms, links, "narthex", {"lodging": 3}


def _xr(sg, xs, ya, yb):
    a, b = xs
    return (a, ya, b, yb) if sg > 0 else (-b, ya, -a, yb)


def _monastery(w, l, key, kind):
    mw, ml = MIN_LOT[kind]
    w, l = max(w, mw), max(l, ml)
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    cd = _clamp(_lerp(0.24, 0.32, _u(key, "church")) * l, 6.0, 14.0)
    yc = y1 - cd
    rooms = [("church", (x0, yc, x1, y1))]
    links = []
    sr = _clamp(_lerp(0.18, 0.24, _u(key, "south")) * l, 5.0, 9.0)
    ys = y0 + sr
    pw = _clamp(0.16 * w, 3.0, 4.4)                 # the outer parlour the gate opens into
    small = w < 20.0 or l < 30.0
    # (a small house: the ranges either side of a cloister WALK a few paces wide, not a garth)
    rw = ((w - _clamp(0.18 * w, 2.4, 3.2)) / 2.0 if small else _clamp(_lerp(0.24, 0.3, _u(key, "range")) * w, 4.6, 8.5))
    rooms += [("refectory", (x0, y0, -pw / 2.0, ys)), ("parlour", (-pw / 2.0, y0, pw / 2.0, ys)),
              ("kitchen", (pw / 2.0, y0, x1, ys))]
    links += [("parlour", "refectory", None), ("parlour", "kitchen", None)]
    mid = "walk" if small else "cloister"
    rooms.append((mid, (x0 + rw, ys, x1 - rw, yc)))
    links += [("parlour", mid, None), (mid, "church", "grand")]
    # the east range: the chapter house by the church, the dormitory (and on a long one the abbot's lodging) below
    ry = _lerp(ys, yc, _lerp(0.42, 0.55, _u(key, "erange")))
    if not small and yc - ys >= 18.0:
        ra = max(ys + 3.6, _lerp(ys, ry, 0.4))
        rooms += [("abbot", (x1 - rw, ys, x1, ra)), ("dormitory", (x1 - rw, ra, x1, ry)),
                  ("chapter", (x1 - rw, ry, x1, yc))]
        links += [(mid, "dormitory", None), ("dormitory", "abbot", None), (mid, "chapter", None)]
        beds = {"abbot": 1}
    else:
        rooms += [("dormitory", (x1 - rw, ys, x1, ry)), ("chapter", (x1 - rw, ry, x1, yc))]
        links += [(mid, "dormitory", None), (mid, "chapter", None)]
        beds = {}
    links.append(("chapter", "church", None))
    rooms += [("cellar", (x0, ys, x0 + rw, ry)), ("scriptorium", (x0, ry, x0 + rw, yc))]
    links += [(mid, "scriptorium", None), (mid, "cellar", None), ("cellar", "refectory", None)]
    dorm = next(r for k, r in rooms if k == "dormitory")
    beds["dormitory"] = int(_clamp(((dorm[2] - dorm[0]) * (dorm[3] - dorm[1])) / 6.5, 3, 16))
    return rooms, links, "parlour", beds


def _geometry(kind, w, l, key):
    mw, ml = MIN_LOT[kind]
    w, l = max(float(w), mw), max(float(l), ml)
    if kind == "Shrine":
        return _shrine(w, l, key)
    if kind == "Chapel":
        return _chapel(w, l, key)
    if kind == "Church":
        return _church(w, l, key)
    if kind == "Cathedral":
        return _cathedral(w, l, key)
    return _monastery(w, l, key, kind)


# ---------------------------------------------------------------------------------------------------------------------
# THE FURNISHING (zones programs), written in the FINISHED plan's frame (after the mirror), with the doors known
# ---------------------------------------------------------------------------------------------------------------------
def _clear_of_doors(x, y, hw, hd, doors, room_rect):
    """Is a box (x +- hw, y +- hd) clear of every doorway's approach (its opening plus a margin, 2.2 m deep)?"""
    for dx, dy, kind in doors:
        half = (1.1 if kind == "grand" else 0.75) + 0.55
        deep = 2.4 if kind == "grand" else 1.9
        if abs(dy - room_rect[1]) < 1e-6 or abs(dy - room_rect[3]) < 1e-6:
            if abs(x - dx) < hw + half and abs(y - dy) < hd + deep:
                return False
        elif abs(y - dy) < hd + half and abs(x - dx) < hw + deep:
            return False
    return True


def _fx(rect, x):
    return (x - rect[0]) / (rect[2] - rect[0])


def _fy(rect, y):
    return (y - rect[1]) / (rect[3] - rect[1])


def _rows(rect, doors, name, hw, hd, face=(0.0, 1.0), front=2.6, back=2.0, aisle=1.6, pitch=None,
          side_pass=None, max_rows=40, from_back=False):
    """Seats (pews, benches, rugs) in rows facing the holy end, in two blocks either side of a middle aisle, every one
    clear of the doors' approaches: free ops at exact spots (each spot already clear, so the engine lays it as asked)."""
    x1, y1, x2, y2 = rect
    pitch = pitch or (2.0 * hd + 0.12)
    width = x2 - x1
    side_pass = (0.9 if width >= 9.0 else 0.4) if side_pass is None else side_pass
    lo, hi = y1 + front + hd, y2 - back - hd
    if hi < lo:
        return []
    n = min(max_rows, int((hi - lo) / pitch) + 1)
    cols = []
    for sgn in (-1.0, 1.0):
        inner = (x1 + x2) / 2.0 + sgn * aisle / 2.0
        outer = (x1 if sgn < 0 else x2) + (-sgn) * (0.18 + side_pass)
        span = abs(outer - inner)
        k = int((span + 0.08) / (2.0 * hw + 0.08))
        for i in range(k):
            cols.append(inner + sgn * (hw + i * (2.0 * hw + 0.08)))
    ops = []
    for j in range(n):
        y = (hi - j * pitch) if from_back else (lo + j * pitch)
        for x in cols:
            if _clear_of_doors(x, y, hw, hd, doors, rect):
                ops.append(lz.free(name, _fx(rect, x), _fy(rect, y), face))
    return ops


def _focus_ops(trad, rect, big=False, small=False):
    """The holy end: what stands against the far (N) wall of the room that holds it (`small`: a shrine's, the holy
    thing and a light beside it and no more)."""
    if small and trad in ("latin", "orthodox", "cathar", "moon", "plain"):
        holy = {"latin": "Altar", "orthodox": "Altar", "moon": "Altar Stone"}.get(trad, "Table")
        return [lz.wall(holy, "N", 0.5, must=True), lz.near("Candle Stand", holy, 1.0, 0.0)]
    if small and trad == "mosque":
        # a wayside musalla has no pulpit: the 2.6 m Friday-mosque minbar will not stand beside its mihrab (Neon diff2 #8)
        return [lz.wall("Mihrab", "N", 0.5, must=True), lz.light("Hanging Lamp", "E", 0.5)]
    if small and trad in ("norse", "slavic"):
        return [lz.wall("Altar Stone", "N", 0.5, must=True), lz.wall("Idol Post", "N", 0.15)]
    if trad in ("latin", "orthodox"):
        ops = [lz.wall("High Altar" if big or trad == "orthodox" else "Altar", "N", 0.5, must=True),
               lz.near("Candelabrum", "High Altar" if big or trad == "orthodox" else "Altar", -1.35, -0.25),
               lz.near("Candelabrum", "High Altar" if big or trad == "orthodox" else "Altar", 1.35, -0.25),
               lz.light("Sanctuary Lamp", "E", 0.75), lz.wall("Bench", "W", 0.55)]
        if trad == "latin":
            ops.append(lz.hang("Tapestry", "W", 0.8))
        return ops
    if trad == "cathar":
        return [lz.wall("Table", "N", 0.5, must=True), lz.near("Lectern", "Table", 0.0, -1.3, (0.0, 1.0)),
                lz.light("Candle Stand", "N", 0.2), lz.light("Candle Stand", "N", 0.8)]
    if trad == "mosque":
        return [lz.wall("Mihrab", "N", 0.5, must=True), lz.wall("Minbar", "N", 0.78, must=True),
                lz.light("Hanging Lamp", "N", 0.3), lz.light("Hanging Lamp", "E", 0.5)]
    if trad == "synagogue":
        return [lz.wall("Torah Ark", "N", 0.5, must=True), lz.light("Eternal Lamp", "N", 0.65),
                lz.wall("Seven-Branched Candelabrum", "N", 0.2), lz.hang("Tapestry", "E", 0.6)]
    if trad == "norse":
        return [lz.wall("Altar Stone", "N", 0.5, must=True), lz.wall("Idol Post", "N", 0.2),
                lz.wall("Idol Post", "N", 0.8), lz.near("Idol Post", "Altar Stone", 0.0, -0.9),
                lz.near("Brazier", "Altar Stone", 0.0, -1.5), lz.hang("Banner", "W", 0.5)]
    if trad == "tengri":
        return [lz.wall("Altar Stone", "N", 0.5, must=True), lz.wall("Idol Post", "N", 0.15),
                lz.wall("Idol Post", "N", 0.85), lz.near("Cairn Stones", "Altar Stone", -1.6, -0.6),
                lz.near("Brazier", "Altar Stone", 0.0, -1.6)]
    if trad == "slavic":
        return [lz.wall("Altar Stone", "N", 0.5, must=True), lz.free("Idol Post", 0.5, 0.45, must=True),
                lz.near("Brazier", "Idol Post", -1.4, 0.0), lz.near("Brazier", "Idol Post", 1.4, 0.0),
                lz.hang("Banner", "E", 0.5)]
    if trad == "moon":
        return [lz.wall("Altar Stone", "N", 0.5, must=True), lz.near("Candelabrum", "Altar Stone", -1.3, -0.2),
                lz.near("Candelabrum", "Altar Stone", 1.3, -0.2), lz.hang("Tapestry", "W", 0.5)]
    return [lz.wall("Table", "N", 0.5, must=True), lz.light("Candle Stand", "N", 0.2)]


def _sconces(rect, ts=(0.25, 0.55, 0.85)):
    return [lz.light("Wall Sconce", s, t) for t in ts for s in ("W", "E")]


def _congregation_ops(trad, rect, doors, key, with_focus=False, font=True):
    """The people's room: the seats facing the holy end, the font by the door, the pulpit and lectern at the front."""
    x1, y1, x2, y2 = rect
    width, length = x2 - x1, y2 - y1
    back = 3.0 if with_focus else 1.8
    ops = []
    if trad == "latin":
        fs = 0.22 if _u(key, "font") < 0.5 else 0.78
        if font:
            ops.append(lz.free("Baptismal Font", fs, min(0.4, 1.5 / length)))
        if length >= 9.0:
            ops += [lz.free("Pulpit", 1.0 - fs, 1.0 - (back * 0.6 + 0.6) / length),
                    lz.free("Lectern", fs, 1.0 - (back * 0.6 + 0.4) / length, (0.0, 1.0))]
        ops += _rows(rect, doors, "Pews Row", 1.0, 0.72, front=2.8, back=back + 0.6, aisle=1.7 if width < 9 else 2.2)
        ops += [lz.hang("Banner", "W", 0.45), lz.hang("Banner", "E", 0.62)] + _sconces(rect)
    elif trad == "orthodox":
        # the faithful stand: benches only along the walls, icon lamps before them
        if font:
            ops.append(lz.free("Baptismal Font", 0.22 if _u(key, "font") < 0.5 else 0.78, min(0.4, 1.5 / length)))
        ops += [lz.row("Bench", ("W", "E"), 0.12, 0.88, 0.8), lz.free("Lectern", 0.5, 1.0 - (back + 0.6) / length,
                                                                       (0.0, 1.0)),
                lz.light("Candle Stand", "N", 0.15), lz.light("Candle Stand", "N", 0.85),
                lz.hang("Tapestry", "W", 0.5)] + _sconces(rect, (0.3, 0.7))
    elif trad == "mosque":
        ops += _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=2.4, back=1.6 if not with_focus else 2.2,
                     aisle=0.0, side_pass=0.3, max_rows=6, from_back=True)
        ops += [lz.light("Hanging Lamp", "W", 0.5), lz.light("Hanging Lamp", "E", 0.3)]
    elif trad == "synagogue":
        ops += [lz.free("Bimah", 0.5, 0.58 if not with_focus else 0.5, (0.0, 1.0), must=True)]
        ops += _rows(rect, doors, "Bench", 0.8, 0.3, front=2.4, back=back + 0.4, aisle=4.0 if width >= 9 else 3.2)
        ops += [lz.row("Bench", ("W", "E"), 0.15, 0.85, 0.6), lz.light("Candle Stand", "S", 0.2)] + _sconces(rect, (0.4,))
    elif trad in ("norse", "slavic"):
        ops += [lz.free("Fire Pit", 0.5, 0.45) if trad == "norse" else lz.free("Brazier", 0.5, 0.45),
                lz.row("Bench", ("W", "E"), 0.1, 0.9, 0.5), lz.wall("High Seat", "W" if _u(key, "seat") < 0.5 else "E", 0.55),
                lz.hang("Banner", "N", 0.2), lz.hang("Banner", "N", 0.8),
                lz.light("Torch Bracket", "S", 0.2), lz.light("Torch Bracket", "S", 0.8)] + [
                    lz.light("Torch Bracket", s, 0.5) for s in ("W", "E")]
    elif trad == "tengri":
        ops += [lz.free("Brazier", 0.5, 0.45)]
        for dx, dy, f in ((-1.7, 0.0, (1.0, 0.0)), (1.7, 0.0, (-1.0, 0.0)), (0.0, -1.9, (0.0, 1.0)),
                          (-1.5, 1.5, (0.7, -0.7)), (1.5, 1.5, (-0.7, -0.7))):
            ops.append(lz.near("Felt Mat", "Brazier", dx, dy, f))
        ops += [lz.light("Candle Stand", "W", 0.3), lz.light("Candle Stand", "E", 0.7)]
    elif trad == "moon":
        ops += [lz.free("Moon Pool", 0.5, 0.42)]
        ops += [lz.near("Bench", "Moon Pool", -2.1, 0.0, (1.0, 0.0)), lz.near("Bench", "Moon Pool", 2.1, 0.0, (-1.0, 0.0)),
                lz.near("Bench", "Moon Pool", 0.0, -2.3, (0.0, 1.0)), lz.light("Candelabrum", "W", 0.25),
                lz.light("Candelabrum", "E", 0.75), lz.hang("Tapestry", "E", 0.4)]
    else:
        # the Cathars (and a faithless meeting house): plain benches facing the book, nothing on the walls
        ops += _rows(rect, doors, "Bench", 0.8, 0.3, front=2.4, back=back + 0.3, aisle=1.4, pitch=1.15)
        ops += [lz.light("Candle Stand", "W", 0.3), lz.light("Candle Stand", "E", 0.7)]
    if with_focus:
        ops = _focus_ops(trad, rect) + ops
    return ops


def _choir_ops(trad, rect, doors, key, cathedral=False):
    """The choir / crossing between the nave and the holy end: the stalls facing each other, the lectern between."""
    if trad in ("latin", "orthodox", "cathar"):
        ops = [lz.row("Choir Bench", ("W", "E"), 0.12, 0.88, 0.3), lz.free("Lectern", 0.5, 0.5, (0.0, 1.0))]
        if trad == "latin":
            ops += [lz.wall("Rood Screen", "S", 0.12), lz.wall("Rood Screen", "S", 0.88)]
        if trad == "orthodox":
            ops += [lz.wall("Icon Screen", "N", 0.14), lz.wall("Icon Screen", "N", 0.86)]
        if cathedral and trad != "cathar":
            ops.append(lz.wall("Bishop's Throne", "E", 0.75))
        return ops + [lz.light("Candelabrum", "N", 0.2), lz.light("Candelabrum", "N", 0.8)]
    if trad == "mosque":
        return _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=1.2, back=1.2, aisle=0.0, side_pass=0.3,
                     max_rows=4, from_back=True) + [lz.light("Hanging Lamp", "W", 0.5), lz.light("Hanging Lamp", "E", 0.5)]
    if trad == "synagogue":
        return [lz.free("Bimah", 0.5, 0.5, (0.0, 1.0), must=True), lz.row("Bench", ("W", "E"), 0.1, 0.9, 0.5),
                lz.light("Seven-Branched Candelabrum", "N", 0.2), lz.light("Candle Stand", "S", 0.8)]
    return _congregation_ops(trad, rect, doors, key + "|choir", font=False)


def _side_chapel_ops(trad, rect, doors, key):
    ops = _focus_ops(trad, rect)
    if trad in ("latin", "cathar", "moon", "plain"):
        ops += _rows(rect, doors, "Pews Row" if trad == "latin" else "Bench", 1.0 if trad == "latin" else 0.8,
                     0.72 if trad == "latin" else 0.3, front=1.2, back=2.6, aisle=0.0 if rect[2] - rect[0] < 5 else 1.4,
                     max_rows=3)
    elif trad == "mosque":
        ops += _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=1.2, back=2.0, aisle=0.0, side_pass=0.3,
                     max_rows=3, from_back=True)
    elif trad == "synagogue":
        ops += _rows(rect, doors, "Bench", 0.8, 0.3, front=1.2, back=1.4, aisle=0.0, max_rows=5)
    else:
        ops += [lz.row("Bench", ("W", "E"), 0.15, 0.85, 0.6)]
    if trad == "latin":
        ops.append(lz.wall("Reliquary Chest", "E", 0.35))
    return ops + [lz.light("Candle Stand", "S", 0.25)]


def _program(slot, trad, rect, doors, key, beds, kind):
    big = kind in ("Cathedral",)
    if slot in ("nave",):
        return _congregation_ops(trad, rect, doors, key, font=kind != "Cathedral")
    if slot in ("sanctuary", "chancel", "presbytery"):
        ops = _focus_ops(trad, rect, big=big or kind == "Church")
        if trad == "latin" and slot != "presbytery":
            ops.append(lz.wall("Chest", "W", 0.2))
        if trad == "orthodox" and slot == "sanctuary" and kind == "Chapel":
            ops += [lz.wall("Icon Screen", "S", 0.12), lz.wall("Icon Screen", "S", 0.88)]
        return ops + [lz.light("Candle Stand", "S", 0.15)]
    if slot == "shrine":
        ops = _focus_ops(trad, rect, small=True)
        if trad == "synagogue":
            ops = [lz.free("Mikveh Pool", 0.5, 0.55, must=True), lz.wall("Bench", "W", 0.3),
                   lz.light("Eternal Lamp", "E", 0.6)]
        elif trad == "mosque":
            ops += _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=1.0, back=1.6, aisle=0.0, side_pass=0.2,
                         max_rows=2, from_back=True)
        elif trad == "tengri":
            ops = [lz.free("Cairn Stones", 0.5, 0.6, must=True), lz.wall("Idol Post", "N", 0.2),
                   lz.wall("Idol Post", "N", 0.8), lz.light("Candle Stand", "W", 0.4)]
        else:
            ops += [lz.free("Bench", 0.5, 0.42, (0.0, 1.0))]
        ops += [lz.scatter(("Basket", "Chest"), 1, ("W", "E")), lz.light("Candle Stand", "S", 0.2)]
        if beds.get("shrine"):
            ops.append(lz.sleep("Straw Pallet", beds["shrine"], chest=None, sides=("W", "E")))
        return ops
    if slot == "choir":
        return _choir_ops(trad, rect, doors, key, cathedral=big)
    if slot == "crossing":
        if trad == "mosque":
            return _choir_ops(trad, rect, doors, key)
        return [lz.light("Candelabrum", "W", 0.15), lz.light("Candelabrum", "E", 0.85),
                lz.light("Candelabrum", "W", 0.85), lz.light("Candelabrum", "E", 0.15)]
    if slot in ("side_chapel", "lady") or slot.startswith("transept_chapel"):
        return _side_chapel_ops(trad, rect, doors, key)
    if slot.startswith("transept"):
        if trad == "latin":
            return [lz.wall("Altar", "N", 0.5, must=True), lz.near("Candle Stand", "Altar", -1.2, -0.2),
                    lz.near("Candle Stand", "Altar", 1.2, -0.2), lz.hang("Banner", "S", 0.5)] + _rows(
                rect, doors, "Pews Row", 1.0, 0.72, front=2.2, back=2.8, aisle=1.6, max_rows=4) + _sconces(rect, (0.5,))
        return _congregation_ops(trad, rect, doors, key + "|t", font=False)
    if slot.startswith("aisle"):
        if trad == "mosque":
            return _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=1.0, back=1.0, aisle=0.0, side_pass=0.3,
                         max_rows=8, from_back=True) + [lz.light("Hanging Lamp", "W", 0.5)]
        outer = "W" if rect[0] < 0 else "E"
        ops = [lz.row("Bench", (outer,), 0.12, 0.88, 1.2), lz.light("Wall Sconce", outer, 0.5)]
        if trad == "latin":
            ops += [lz.hang("Banner", outer, 0.3), lz.free("Candle Stand", 0.5, 0.5)]
        return ops
    if slot == "narthex":
        ops = [lz.row("Bench", ("W", "E"), 0.1, 0.9, 0.6), lz.light("Wall Sconce", "S", 0.2),
               lz.light("Wall Sconce", "S", 0.8)]
        if trad in ("latin", "orthodox"):
            ops.insert(0, lz.free("Baptismal Font", 0.5, 0.55))
        elif trad == "mosque":
            ops.insert(0, lz.free("Ablution Fountain", 0.5, 0.55))
        return ops
    if slot in ("vestry", "sacristy"):
        if trad == "mosque":
            # (laid after the imam's cot when he sleeps here: a `must` piece goes down first and took the floor)
            ops = [lz.free("Ablution Fountain", 0.5, 0.5, must=not beds.get(slot)), lz.row("Bench", ("W", "E"), 0.15, 0.85, 0.6),
                   lz.wall("Water Bucket", "N", 0.2)]
        elif trad in ("norse", "slavic", "tengri"):
            ops = [lz.group("store", ("N", "E", "W"), 0.5), lz.wall("Cauldron", "W", 0.5),
                   lz.scatter(("Barrel", "Basket", "Sack Pile", "Chest", "Crate"), 3)]
        else:
            ops = [lz.wall("Cupboard", "N", 0.3), lz.wall("Chest", "W", 0.5), lz.wall("Washbasin", "E", 0.4),
                   lz.scatter(("Shelf", "Chest", "Stool", "Candle Stand"), 2)]
        if beds.get(slot):
            ops.append(lz.sleep("Cot", beds[slot], chest=None))
        return ops + [lz.light("Candle Stand", "S", 0.5)]
    if slot in ("chamber", "alcove", "abbot"):
        n = beds.get(slot, 1)
        ops = [lz.sleep("Bed" if slot != "alcove" else "Cot", n, chest="foot" if slot != "alcove" else None),
               lz.light("Candle Stand", "S", 0.3)]
        if slot != "alcove":
            # (the desk after the bed: a table op is laid before the beds and took the small chamber's floor)
            ops += [lz.wall("Writing Desk", "N", 0.5), lz.wall("Stool", "E", 0.3),
                    lz.scatter(("Shelf", "Chest", "Washbasin"), 1)]
        if trad in ("latin", "orthodox"):
            ops.append(lz.hang("Tapestry", "E", 0.6))
        return ops
    if slot == "lodging":
        return [lz.sleep("Bed", beds.get("lodging", 3), chest="foot"), lz.wall("Writing Desk", "N", 0.5),
                lz.light("Candle Stand", "S", 0.5), lz.scatter(("Stool", "Shelf", "Washbasin", "Chest"), 2)]
    if slot == "dormitory":
        return [lz.sleep("Cot", beds.get("dormitory", 4), chest=None, sides=("W", "E", "N", "S")),
                lz.light("Candle Stand", "S", 0.5), lz.light("Candle Stand", "N", 0.5),
                lz.scatter(("Chest", "Washbasin", "Stool"), 2)]
    if slot == "chapter":
        seat = "Abbot's Chair" if trad in ("latin", "orthodox", "cathar") else "High Seat"
        return [lz.wall(seat, "N", 0.5, must=True), lz.row("Bench", ("W", "E"), 0.1, 0.9, 0.4),
                lz.free("Lectern", 0.5, 0.45, (0.0, 1.0)), lz.light("Candelabrum", "N", 0.2),
                lz.light("Candle Stand", "S", 0.5)]
    if slot == "treasury":
        return [lz.wall("Chest", "N", 0.3), lz.wall("Chest", "N", 0.7), lz.wall("Reliquary Chest", "W", 0.5),
                lz.wall("Cupboard", "E", 0.5), lz.light("Candle Stand", "S", 0.3)]
    if slot == "church":
        ops = _focus_ops(trad, rect, big=True)
        if trad in ("latin", "orthodox", "cathar", "moon"):
            ops += [lz.row("Choir Bench", ("W", "E"), 0.12, 0.7, 0.3), lz.free("Lectern", 0.5, 0.45, (0.0, 1.0))]
        elif trad == "mosque":
            ops += _rows(rect, doors, "Prayer Rug", 0.45, 0.75, front=1.6, back=2.2, aisle=0.0, side_pass=0.3,
                         max_rows=3, from_back=True)
        elif trad == "synagogue":
            ops += [lz.free("Bimah", 0.5, 0.4, (0.0, 1.0)), lz.row("Bench", ("W", "E"), 0.1, 0.75, 0.5)]
        else:
            ops += [lz.row("Bench", ("W", "E"), 0.1, 0.7, 0.5)]
        return ops + _sconces(rect, (0.3, 0.7))
    if slot == "cloister":
        centre = {"mosque": "Ablution Fountain", "moon": "Moon Pool", "norse": "Altar Stone", "slavic": "Idol Post",
                  "tengri": "Cairn Stones"}.get(trad, "Cloister Fountain" if trad in ("latin", "orthodox") else "Well Head")
        return [lz.free(centre, 0.5, 0.5, must=True), lz.row("Bench", ("W", "E", "S", "N"), 0.15, 0.85, 1.4)]
    if slot == "walk":
        return [lz.light("Wall Sconce", "W", 0.5)]
    if slot == "refectory":
        x1, y1, x2, y2 = rect
        along_x = (x2 - x1) >= (y2 - y1)
        face = (0.0, 1.0) if along_x else (1.0, 0.0)
        # (a big refectory sets two boards, each with its benches: near() finds the FIRST board, so the second
        # board's benches are laid as free pieces beside it)
        two = (x2 - x1) * (y2 - y1) >= 55.0
        spots = ((0.3, 0.5), (0.7, 0.5)) if two and along_x else ((0.5, 0.3), (0.5, 0.7)) if two else ((0.5, 0.5),)
        ops = []
        for fx, fy in spots:
            ops.append(lz.free("Refectory Table", fx, fy, face, must=True))
            for d in (-0.95, 0.95):
                bx = fx + (0.0 if along_x else d / (x2 - x1))
                by_ = fy + (d / (y2 - y1) if along_x else 0.0)
                ops.append(lz.free("Bench", bx, by_, face))
        ops += [lz.wall("Lectern", "N" if along_x else "E", 0.5), lz.light("Candle Stand", "S", 0.2),
                lz.light("Candle Stand", "S", 0.8), lz.scatter(("Cupboard", "Chest"), 1)]
        return ops
    if slot == "kitchen":
        return [lz.hearth(("E", "N", "W", "S"), 0.5, vignette="hearth_pot"), lz.table(("S", "N", "E", "W"), "cook"),
                lz.group("larder", ("N", "W", "E"), 0.5), lz.light("Lantern", "S", 0.6),
                lz.scatter(("Barrel", "Sack Pile", "Wash Tub", "Water Bucket", "Basket"), 3)]
    if slot == "parlour":
        return [lz.row("Bench", ("W", "E"), 0.2, 0.8, 0.6), lz.light("Lantern", "N", 0.5)]
    if slot == "scriptorium":
        return [lz.row("Writing Desk", ("W", "E"), 0.12, 0.88, 0.5), lz.free("Lectern", 0.5, 0.5, (0.0, 1.0)),
                lz.scatter(("Shelf", "Shelf", "Chest", "Cupboard"), 2, ("N", "S")),
                lz.light("Candle Stand", "N", 0.5), lz.light("Candle Stand", "S", 0.5)]
    if slot == "cellar":
        return [lz.group("store", ("N", "E", "W"), 0.4),
                lz.scatter(("Barrel", "Beer Barrel", "Crate", "Sack Pile", "Crate Stack"), 4),
                lz.light("Rushlight Holder", "S", 0.5)]
    return []


# ---------------------------------------------------------------------------------------------------------------------
# THE PLAN
# ---------------------------------------------------------------------------------------------------------------------
def _style(slot, trad, kind):
    if slot in WORSHIP_SLOTS:
        # (a mosque's floor is the stone its rugs lie on: on the carpet floor the red rugs vanished, look bench 11-21)
        floor = "tiles" if slot in ("sanctuary", "chancel", "presbytery", "lady", "choir") and trad in (
                "latin", "orthodox", "synagogue", "moon", "mosque") else (
                "rushes" if trad in ("norse", "slavic", "tengri") else "stone")
        return "sacred", floor
    skind = _KIND.get(slot, "hall")
    floor = {"kitchen": "stone", "storage": "stone", "courtyard": "dirt", "passage": "stone"}.get(skind, "planks")
    return skind, floor


def plan_religious(kind, key, w, l, faith=None, headcount=1, mirror_key=None):
    """The plan of a house of worship on a w x l lot (landmark_plans' plan shape, `zones` on every room), or None for
    a kind this module does not plan. Deterministic on (key, mirror_key)."""
    if kind not in RELIGIOUS_KINDS:
        return None
    trad = tradition_of(faith)
    mkey = str(mirror_key or key)
    rooms, links, entrance, beds = _geometry(kind, w, l, mkey)
    p = lp._P(kind, str(key), 0)
    kit = _TIMBER_TRADS.get(trad) if kind in ("Shrine", "Chapel") or trad in ("norse", "tengri") else None
    wall = "timber" if kit else "stone"
    keys = {}
    for i, (slot, rect) in enumerate(rooms):
        rk = f"{i:02d}_{slot}"
        keys[slot] = rk
        base = slot.split("_")[0] if slot.startswith(("aisle", "transept")) else slot
        if slot.startswith("transept_chapel"):
            base = "transept_chapel"
        skind, floor = _style(base, trad, kind)
        p.room(rk, room_name(trad, base), rect, z=0, kind=skind, floor=floor, wall=wall,
               windows=(skind not in ("courtyard",)), kit=kit)
        p.rooms[-1]["slot"] = slot
    for a, b, door in links:
        p.link(keys[a], keys[b], door=None)
    er = next(r for r in p.rooms if r["key"] == keys[entrance])
    p.entrance(keys[entrance], (0.0 - er["rect"][0]) / (er["rect"][2] - er["rect"][0]))
    mirrored = _u(mkey, "mirror") < 0.5
    plan = p.finish(mirrored)
    by = {r["key"]: r for r in plan["rooms"]}
    # the arches: a link marked grand opens as one where the shared wall can carry it (else a door)
    for a, b, door in links:
        ka, kb = keys[a], keys[b]
        edge = lp._shared_wall(by[ka], by[kb])
        if door == "grand" and edge is not None and edge[2] >= GRAND_SPAN:
            plan["door_opts"][(ka, kb)] = {"locked": False, "lock_dc": 0, "kind": "grand"}
    # every room's doorways (finished frame), for the seats' rows
    doors = {r["key"]: [] for r in plan["rooms"]}
    for ka, kb in plan["links"]:
        edge = lp._shared_wall(by[ka], by[kb])
        if edge is None:
            continue
        dk = (plan["door_opts"].get((ka, kb)) or {}).get("kind") or "normal"
        doors[ka].append((edge[0], edge[1], dk))
        doors[kb].append((edge[0], edge[1], dk))
    ent = plan["entrance"]
    doors[ent["room"]].append((ent["x"], ent["y"], "normal"))
    main = keys[{"Shrine": "shrine", "Monastery": "church", "Isolated Monastery": "church"}.get(kind, "nave")]
    out, capacity = [], 0
    for r in plan["rooms"]:
        slot = r["slot"]
        base = slot.split("_")[0] if slot.startswith(("aisle", "transept")) and not slot.startswith("transept_chapel") \
            else ("transept_chapel" if slot.startswith("transept_chapel") else slot)
        ops = _program(slot, trad, r["rect"], doors[r["key"]], f"{mkey}|{slot}", beds, kind)
        role = None
        if r["key"] == main:
            role = MAIN_ROLE
        elif base in WORSHIP_SLOTS:
            role = WORSHIP_ROLE
        elif base in ("chamber", "alcove", "lodging", "dormitory", "abbot"):
            role = "chamber"
        name = r["name"]
        if base in ("aisle", "transept", "transept_chapel"):
            # the north side is on the left hand of one facing the altar (the -x side of the finished plan)
            north = (r["rect"][0] + r["rect"][2]) < 0.0
            if trad in ("latin", "orthodox", "cathar"):
                name = f"{'North' if north else 'South'} {name}"
            if base == "aisle":
                bay = int(slot[-1]) + 1
                name = f"{name}, Bay {bay}" if trad in ("latin", "orthodox", "cathar") else f"{name} {bay}"
        # a house of worship is not a poor house: its other rooms burn a lantern, never
        # the rushlight landmark_zones falls back to (fittings_probe F8)
        light = "Candle Stand" if base in WORSHIP_SLOTS else "Lantern"
        room = dict(r, name=name, role=role, zones={"ops": ops}, dress=[], true_doors=True, light_name=light)
        if kind == "Shrine" and trad in ("norse", "tengri", "slavic"):
            room["light_name"] = "Torch Bracket"
        capacity += beds.get(slot, 0)
        out.append(room)
    return dict(plan, rooms=out, capacity=capacity, headcount=min(int(headcount), capacity),
                religious_plan=RELIGIOUS_PLAN_VERSION, tradition=trad, faith=faith or None)


HEADCOUNT = {"Shrine": 1, "Chapel": 1, "Church": 1, "Cathedral": 3, "Monastery": 3, "Isolated Monastery": 3}


def emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle, elevation, parent_id,
         faith=None, wealth=None):
    """generate_house_interior's branch for a house of worship: the plan emitted into new_nodes / new_edges (landmark_plans'
    emitter). Returns the emitter's summary, or None for a kind this module does not plan (the caller's cascade then
    builds it). `faith` the building's faith id (None: the Latin default, renamed by holy_fittings_rename later)."""
    if subcategory not in RELIGIOUS_KINDS:
        return None
    from db import town_hall_plan
    mkey = town_hall_plan.lot_key(local_x, local_y)
    plan = plan_religious(subcategory, structure_id, w, l, faith, HEADCOUNT.get(subcategory, 1),
                          mirror_key=f"{parent_id}|{mkey}|{subcategory}")
    if plan is None:
        return None
    issues = lp.validate_plan(plan)
    if issues:
        print(f"[religious_plan] WARNING {subcategory} ({structure_id}): {'; '.join(issues)}")
    tier = wealth if wealth in ("poor", "middling", "rich") else (
        "rich" if subcategory == "Cathedral" else "poor" if subcategory == "Shrine" else "middling")
    start = len(new_nodes)
    made = lp.emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x), float(local_y),
                                     float(angle or 0.0), float(elevation or 0.0), parent_id, occupant=None,
                                     wealth=tier, seed_key=f"{parent_id}|{mkey}")
    for n in new_nodes[start:]:
        if n.get("type") == "Room":
            n["blob"]["religious_plan"] = RELIGIOUS_PLAN_VERSION
    if made.get("essential"):
        print(f"[religious_plan] {subcategory} ({structure_id}): no place for {made['essential']}")
    return made
