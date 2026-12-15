"""THE TOWN HALL (Living Towns, 2026-11-11): the reeve's hall -- a Town Hall, or a City Hall for a mayor -- laid out on
the POI interiors engine (db/landmark_plans.py: the plan builder, the deterministic ids, the emitter; db/landmark_zones.py:
the zones furnishing on room_catalog.Fitter) instead of poi_generator's generic two-floor box ("Registry Hall",
"Storage Room", "Upper Living quarters", "Private Study" and a workbench).

The user's design (~/.claude/plans/living-towns.md section 5): "the Reeve's Hall, with its own interior: hall, counting
room, solar, kitchen, a guest chamber fit for a lord".

  ground floor  the HALL: a long room, the front door at its low end, a DAIS at the high (back) end with the reeve's
                chair and table on it and the town's banner behind, benches down its long walls for the petitioners, a
                hearth on an outer wall, trestle tables in a big one. Beside it the COUNTING ROOM (the counting table
                under a window, the rolls on their shelves, the strongbox), the STAIRS and a KITCHEN; a City Hall
                has a second counting room. Whatever floor the lot leaves over is store rooms (a buttery, a pantry).
  upper floor   the SOLAR (the head's own room: a bed, a writing desk, a fire with a chair at it) over the high end, the
                GUEST CHAMBER fit for a lord (a lord's bed, a chest, a stool, a fire, a washbasin) over the low end, the
                CLERKS' CHAMBER where the hall's two clerks sleep, a muniment room (a City Hall: a council chamber too),
                and wardrobes and store lofts over the rest.

THE LOT DECIDES THE SIZE. A town building's exterior is its layout lot (w x l, drawn by the settlement tier) and its front
door is the town's: (0, -l/2), the middle of the front face (world_api's door formula, the same as poi_generator's). So
the plan TILES the lot exactly, and the front door opens into the hall at x = 0: the hall stands against the west wall
(an outer wall for its hearth and windows) and is at least half the lot wide plus a door's margin, so x = 0 is on its
front wall; a lot too wide for that (over ~33 m) centres the hall with a range of rooms either side. The rest is cut
into cells no bigger than about 7.5 m a side, so every room is sized for what it holds and nothing is a barn.

DOORS. The hall opens only into the counting room(s), the stairs and the kitchen -- never through its dais wall. Every
other room is reached by the cheapest way from the hall (ground) or the stair head (upper), and a private room (the solar,
the guest chamber, the clerks' chamber) is never a passage to another.

WHO READS WHAT. The reeve's office hours (schedule_model._reeve_hall -> tick_engine's head-day place) and the sheriff's
post stand them in the hall's ENTRANCE room (move_engine.entrance_room_of: the room the street door opens into) -- the
hall, at the dais. The shire (shire_session.hall_at_room) is any room of the building. presence_seed puts the household
(the clerks) by day in the room whose role is `hall` (the entrance room: _P.finish) and by night in the clerks' chamber
(sleep_assign: the guest chamber and the solar are `reserved`, never dealt to a clerk).

OLD WORLDS. Only a hall raised from now on is planned here (generate_house_interior's callers raise a town's buildings
with their rooms, and ensure_structure_interior fills a hollow one): a hall whose rooms already stand keeps them. A world
gets the new halls in the towns it has not yet raised, or by a reroll.
"""
import math

from db import landmark_plans as lp
from db import landmark_zones as lz
from db.siting import unit as _unit

HALL_KINDS = ("Town Hall", "City Hall")
HALL_PLAN_VERSION = 1            # written on every Room blob (`hall_plan`): what tells a new-engine hall from an old one

CELL = 9.5                       # a side room's most, either way (a big lot gets bigger rooms, never more of them)
STAIR_LEN = 3.6                  # the stair room's length along the range
MIN_LOT = (9.0, 12.0)            # below this the old kit keeps it (no lot of the charter is this small)
HALL_MAX_W = 18.0                # wider than this the hall is centred, with a range of rooms either side
DOOR_MARGIN = 1.3                # the front door's least distance from the hall's side wall


def _u(key, tag):
    return _unit(f"{key}|{tag}")


def _split(lo, hi, most, least=3.0):
    """[lo, hi] cut into equal parts no longer than `most` (and, but for a stretch shorter than it, no shorter than
    `least`). Returns the cut points [lo, ..., hi]."""
    n = max(1, int(math.ceil((hi - lo) / most - 1e-9)))
    while n > 1 and (hi - lo) / n < least:
        n -= 1
    step = (hi - lo) / n
    return [lo + step * i for i in range(n)] + [hi]


def _overlap(a1, a2, b1, b2):
    return min(a2, b2) - max(a1, b1)


# ---------------------------------------------------------------------------
# THE PROGRAMS (landmark_zones ops). Written for the UNMIRRORED plan (the hall on the west wall, the dais on the north);
# a mirrored plan's are turned by lz.mirror_op. `rect` sizes them: a big room gets more of the same, never a barn.
# ---------------------------------------------------------------------------
def _area(rect):
    return (rect[2] - rect[0]) * (rect[3] - rect[1])


def _n(rect, per, lo=1, hi=6):
    return max(lo, min(hi, int(_area(rect) / per)))


# ---------------------------------------------------------------------------
# EACH TOWN ITS OWN HALL (town hall variety, 2026-11-11: user "does every town's hall look the same?" -- "Sure" to:
# the town's own arms on its banners, a per-town shuffle of the filler rooms, a choice of hearth wall and dais style,
# and a richer or poorer furnishing by the town's wealth). Every pick is keyed on the TOWN (the settlement id: the
# same key the client's townColours paints the street banner by), never a fresh draw per build: a town raised twice,
# or a world rerolled from its seed, has the same hall.
# ---------------------------------------------------------------------------
WEALTH_TIERS = ("poor", "middling", "rich")
POOR_BELOW = 1.15                # the county's wealth (tolls.county_wealth) under this: a poor town's hall
RICH_FROM = 2.0                  # ... at or over this (a duchy's or the kingdom's county; the inns grade by the same)


def wealth_tier(wealth, from_mult=False):
    """poor | middling | rich from the county's wealth figure (tolls.county_wealth: the POI pass's `wealth`, 0.8 .. ~3.5
    on a new world). `from_mult`: the figure is an old world's bare `wealth_mult` (1 for every county but the duchies'
    and the capital's), which says nothing of a poor county -- 1 is then middling. None (unreadable): middling."""
    if wealth is None:
        return "middling"
    w = float(wealth)
    if w >= RICH_FROM:
        return "rich"
    if w < POOR_BELOW and not from_mult:
        return "poor"
    return "middling"


def town_wealth(conn, settlement_id):
    """The wealth tier of the town a hall stands in: its county's wealth figure (tolls.county_wealth, the figure the
    county inns are graded by; db/venues.settlement_context reads the same county). Read-only; never raises:
    "middling" when the world cannot say."""
    try:
        res = conn.execute("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {id: $id}) "
                           "RETURN c.blob ORDER BY c.id", {"id": settlement_id})
        raw = res.get_next()[0] if res.has_next() else None
        if raw is None:
            return "middling"
        import json as _json
        from db import tolls
        blob = _json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
        return wealth_tier(tolls.county_wealth(blob), from_mult=blob.get("wealth") is None)
    except Exception as exc:
        print(f"[town_hall] no wealth for the town {settlement_id}: {exc}")
        return "middling"


def _shuffled(seq, key, tag):
    """`seq` in an order fixed by (key, tag): a Fisher-Yates walk on siting.unit draws (stable per town)."""
    out = list(seq)
    for i in range(len(out) - 1, 0, -1):
        j = int(_u(key, f"{tag}|{i}") * (i + 1)) % (i + 1)
        out[i], out[j] = out[j], out[i]
    return tuple(out)


def _pick(seq, key, tag):
    return seq[int(_u(key, tag) * len(seq)) % len(seq)]


def hall_variety(kind, town_key, wealth="middling", long_outer=("W",)):
    """What makes THIS town's hall its own (pure, stable per `town_key`): {"ground_fill", "upper_fill" (the filler rooms'
    order), "hearth" (side, t), "dais" (one of landmark_zones.DAIS_STYLES), "wealth"}. `long_outer`: the hall's long walls
    that are outer walls (the unmirrored plan's: "W" for a hall against the west wall, () for a centred one)."""
    city = kind == "City Hall"
    tier = wealth if wealth in WEALTH_TIERS else "middling"
    if tier == "poor":
        styles = ("dais", "dais_clerk")
    elif tier == "rich":
        styles = ("dais_clerk", "dais_hung")
    else:
        styles = ("dais", "dais_clerk", "dais_hung")
    if city:
        styles = styles + ("dais_aldermen",)
    # the hearth: on a long outer wall, at the low end, the middle or towards the dais; a centred hall (no long outer
    # wall) has the front wall only, at either hand of the street door
    if long_outer:
        hearths = tuple((s, t) for s in long_outer for t in (0.3, 0.45, 0.62))
    else:
        hearths = (("S", 0.22), ("S", 0.78))
    return {"ground_fill": _shuffled(_GROUND_FILL, town_key, "ground_fill"),
            "upper_fill": _shuffled(_UPPER_FILL, town_key, "upper_fill"),
            "hearth": _pick(hearths, town_key, "hearth"),
            "dais": _pick(styles, town_key, "dais"),
            "wealth": tier}


def _hall_ops(rect, city, v=None):
    x1, y1, x2, y2 = rect
    w, l = x2 - x1, y2 - y1
    v = v or {"hearth": ("W", 0.4), "dais": "dais", "wealth": "middling"}
    tier = v.get("wealth", "middling")
    hside, ht = v["hearth"]
    # the chosen wall first, then the old order (the engine lays the hearth on the first OUTER wall that holds it)
    hsides = (hside,) + tuple(s for s in ("W", "E", "S") if s != hside)
    ops = [lz.dais(("N",), 0.5, vignette=v.get("dais", "dais")), lz.hearth(hsides, ht, vignette="hearth_bare")]
    # trestle tables down the low end of a big hall (a guildhall's feast and the town's meeting), their length along
    # the hall, a bench either side; the middle of the floor before the dais stays open for the petitioners. A poor
    # town's hall sets one only in a hall big enough to want it; a rich one a second board sooner
    area = w * l
    big = {"poor": 200.0, "middling": 120.0, "rich": 110.0}[tier]
    two = {"poor": 1e9, "middling": 260.0, "rich": 200.0}[tier]
    if area >= big and w >= 7.0:
        xs = (0.5,) if area < two or w < 11.0 else (0.32, 0.68)
        for fx in xs:
            ops.append(lz.free("Refectory Table", fx, 0.33, (1.0, 0.0)))
            ops.append(lz.free("Bench", fx - 1.0 / w, 0.33, (1.0, 0.0)))
            ops.append(lz.free("Bench", fx + 1.0 / w, 0.33, (-1.0, 0.0)))
    # the petitioners' benches along the long walls, from the low end to short of the dais: a poor hall's few and far
    # apart, a rich one's close
    gap = {"poor": 1.8, "middling": 0.6, "rich": 0.45}[tier]
    ops.append(lz.row("Bench", ("W", "E"), 0.06, 0.8, gap))
    # the hangings on the long wall(s) the hearth is not on: none in a poor hall, a tapestry in a middling one, two
    # tapestries and the town's banner in a rich one (a City Hall's banner as before)
    free_long = tuple(s for s in ("E", "W") if s != hside) or ("E",)
    # (the town's banner towards the dais, where one walking in sees it; look bench round 2: at the low end it fell
    # to the street wall by the door)
    if tier != "poor":
        ops.append(lz.hang("Tapestry", free_long[0], 0.55 if tier == "middling" else 0.3))
    if tier == "rich":
        ops.append(lz.hang("Tapestry", free_long[0], 0.6))
    if city or tier == "rich":
        ops.append(lz.hang("Banner", free_long[-1] if len(free_long) > 1 else free_long[0],
                           0.65 if len(free_long) > 1 else 0.88))
    # the lights: sconces down both long walls (a poor hall's two a wall), a candelabrum by the dais (a poor hall's a
    # candle stand; a rich one's a pair). None where the hearth stands.
    ts = (0.25, 0.7) if tier == "poor" else (0.2, 0.5, 0.8)
    for t in ts:
        for s in ("W", "E"):
            if s == hside and abs(t - ht) < 0.12:
                continue
            ops.append(lz.light("Wall Sconce", s, t))
    if tier == "poor":
        ops.append(lz.wall("Candle Stand", "N", 0.2))
    else:
        ops.append(lz.wall("Candelabrum", "N", 0.2))
        if tier == "rich":
            ops.append(lz.wall("Candelabrum", "N", 0.8))
    return ops


def _counting_ops(rect, second=False):
    ops = [lz.table(("S", "E", "W", "N"), "counting"), lz.group("rolls", ("N", "E", "W"), 0.5),
           lz.hang("Tally Board", "W", 0.5), lz.wall("Chest", "E", 0.3)]
    if _area(rect) >= 30.0:
        ops.append(lz.wall("Writing Desk", "N", 0.2) if not second else lz.wall("Lectern", "N", 0.8))
    ops += [lz.light("Candle Stand", "N", 0.85), lz.scatter(("Chest", "Shelf", "Stool", "Crate"), _n(rect, 14.0, 1, 3))]
    return ops


def _kitchen_ops(rect):
    return [lz.hearth(("E", "N", "W", "S"), 0.5, vignette="hearth_pot"), lz.table(("S", "N", "E", "W"), "cook"),
            lz.group("larder", ("N", "W", "E"), 0.5), lz.wall("Butcher Block", "W", 0.7),
            lz.light("Lantern", "S", 0.6),
            lz.scatter(("Barrel", "Sack Pile", "Wash Tub", "Water Bucket", "Basket", "Crate"), _n(rect, 9.0, 2, 5))]


def _store_ops(rect, buttery=False):
    names = (("Barrel", "Beer Barrel", "Barrel", "Crate", "Sack Pile") if buttery
             else ("Crate", "Crate Stack", "Sack Pile", "Barrel", "Chest", "Basket"))
    return [lz.group("store", ("N", "E", "W"), 0.4), lz.scatter(names, _n(rect, 7.0, 2, 6)),
            lz.light("Rushlight Holder", "S", 0.5)]


def _solar_ops(rect):
    return [lz.hearth(("W", "E", "N"), 0.5, vignette="hearth_seat"), lz.table(("N", "W", "E", "S"), "desk"),
            lz.sleep("Bed", 1, chest="foot"), lz.hang("Tapestry", "E", 0.5),
            lz.wall("Cupboard", "S", 0.8), lz.light("Candle Stand", "S", 0.25),
            lz.scatter(("Shelf", "Chest", "Washbasin", "Stool"), _n(rect, 12.0, 1, 3))]


def _guest_ops(rect):
    # A LORD'S BED (capacity 2: the sleep op lays it for n = 2), a chest at its foot, a stool, a washbasin, a fire with
    # a chair turned to it, a tapestry; the room is `reserved` (no clerk is ever dealt it)
    return [lz.hearth(("W", "E", "S"), 0.5, vignette="hearth_seat"), lz.sleep("Lord's Bed", 2, chest=None),
            lz.wall("Chest", "N", 0.75), lz.wall("Stool", "E", 0.3), lz.wall("Washbasin", "S", 0.8),
            lz.hang("Tapestry", "E", 0.6), lz.light("Candle Stand", "N", 0.2),
            lz.scatter(("Cupboard", "Chest", "Shelf"), _n(rect, 16.0, 1, 2))]


def _clerks_ops(rect, hc):
    return [lz.sleep("Bed", max(1, hc), chest="foot"), lz.wall("Writing Desk", "N", 0.5),
            lz.light("Rushlight Holder", "S", 0.5), lz.scatter(("Chest", "Shelf", "Stool", "Washbasin"), _n(rect, 10.0, 1, 3))]


def _muniment_ops(rect):
    return [lz.group("rolls", ("N", "W", "E"), 0.5), lz.group("rolls", ("E", "W", "S"), 0.7),
            lz.wall("Lectern", "S", 0.3), lz.light("Candle Stand", "W", 0.8),
            lz.scatter(("Chest", "Chest", "Shelf", "Cupboard"), _n(rect, 9.0, 1, 4))]


def _council_ops(rect):
    x1, y1, x2, y2 = rect
    along_x = (x2 - x1) >= (y2 - y1)
    face = (0.0, 1.0) if along_x else (1.0, 0.0)
    ops = [lz.hearth(("W", "E", "N", "S"), 0.5, vignette="hearth_bare"),
           lz.free("Refectory Table", 0.5, 0.5, face, True)]
    for d in (-0.9, 0.9):
        dx, dy = (0.0, d) if along_x else (d, 0.0)
        sf = (0.0, -1.0 if d > 0 else 1.0) if along_x else (-1.0 if d > 0 else 1.0, 0.0)
        for s in (-0.7, 0.7):
            ex, ey = (s, 0.0) if along_x else (0.0, s)
            ops.append(lz.near("Chair", "Refectory Table", dx + ex, dy + ey, sf))
    ops += [lz.hang("Banner", "N", 0.5), lz.wall("Chest", "S", 0.2), lz.light("Candelabrum", "S", 0.8)]
    return ops


def _office_ops(rect):
    return [lz.table(("S", "E", "W", "N"), "desk"), lz.group("rolls", ("N", "E", "W"), 0.5),
            lz.wall("Writing Desk", "E", 0.6), lz.light("Candle Stand", "N", 0.85),
            lz.scatter(("Chest", "Shelf", "Stool", "Crate"), _n(rect, 12.0, 1, 3))]


def _strong_ops(rect):
    return [lz.wall("Chest", "N", 0.3), lz.wall("Chest", "N", 0.7), lz.wall("Chest", "E", 0.5),
            lz.wall("Shelf", "W", 0.5), lz.light("Rushlight Holder", "S", 0.5),
            lz.scatter(("Chest", "Crate", "Shelf"), _n(rect, 12.0, 1, 3))]


def _chamber_ops(rect):
    return [lz.sleep("Bed", 1, chest="foot"), lz.wall("Stool", "E", 0.3), lz.light("Rushlight Holder", "S", 0.5),
            lz.scatter(("Washbasin", "Shelf", "Chest", "Cupboard"), _n(rect, 12.0, 1, 3))]


def _wardrobe_ops(rect):
    return [lz.scatter(("Cupboard", "Chest", "Chest", "Shelf", "Crate"), _n(rect, 7.0, 2, 5)),
            lz.light("Rushlight Holder", "S", 0.5)]


# ---------------------------------------------------------------------------
# THE PLAN
# ---------------------------------------------------------------------------
_FLOOR = {"hall": "stone", "counting": "planks", "kitchen": "stone", "store": "dirt", "stair": "stone"}
_STORE_KINDS = ("store", "buttery", "pantry", "wardrobe", "storeloft")
# what each room key is: (name, style kind, room_role, reserved, private: never a passage)
_ROOM = {
    "hall": ("Hall", "hall", None, False, False),
    "counting": ("Counting Room", "workshop", "counting", False, False),
    "counting2": ("Second Counting Room", "workshop", "counting", False, False),
    "kitchen": ("Kitchen", "kitchen", "kitchen", False, False),
    "buttery": ("Buttery", "storage", "buttery", False, False),
    "pantry": ("Pantry", "storage", "pantry", False, False),
    "store": ("Store Room", "storage", None, False, False),
    "stairs": ("Stairs", "stair", None, False, False),
    "solar": ("Solar", "bedroom", "solar", True, True),
    "guest": ("Guest Chamber", "bedroom", "guest_chamber", True, True),
    "clerks": ("Clerks' Chamber", "bedroom", "chamber", False, True),
    # (no `muniment_room` or `treasury` role: light_state counts both DARK -- a castle's are windowless -- and these
    # have windows; the look bench shot them black, round 1)
    "muniment": ("Muniment Room", "workshop", None, False, False),
    "council": ("Council Chamber", "hall", "council", False, False),
    "wardrobe": ("Wardrobe", "storage", "wardrobe", False, False),
    "storeloft": ("Store Loft", "storage", None, False, False),
    "office": ("Clerks' Office", "workshop", "counting", False, False),
    "strong": ("Strong Room", "storage", None, False, False),
    "chamber": ("Chamber", "bedroom", "chamber", False, False),
}
# what a big lot's leftover floor becomes, in turn (a buttery, a store, the clerks' office, a pantry, the strong room)
_GROUND_FILL = ("buttery", "store", "office", "pantry", "strong", "store")
_UPPER_FILL = ("wardrobe", "chamber", "storeloft")


def _cells(x1, x2, y_cuts, col_most):
    """A range [x1, x2] cut into columns (col_most at most), each cut at y_cuts: [[(x1, y1, x2, y2) per row] per col]."""
    xs = _split(x1, x2, col_most)
    return [[(xs[i], y_cuts[j], xs[i + 1], y_cuts[j + 1]) for j in range(len(y_cuts) - 1)] for i in range(len(xs) - 1)]


def _geometry(kind, w, l):
    """The pure layout: {"hall", "back": [rect], "east": [[rect]], "west": [[rect]] (columns inner -> outer, rows front
    -> back), "core_x": (x1, x2), "rows": [y cuts of the ranges], "stair": (col, row)} or None for a lot too small."""
    city = kind == "City Hall"
    if w < MIN_LOT[0] or l < MIN_LOT[1]:
        return None
    x0, x1, y0, y1 = -w / 2.0, w / 2.0, -l / 2.0, l / 2.0
    need = w / 2.0 + DOOR_MARGIN
    if need <= HALL_MAX_W:
        hw = min(max(0.55 * w, need), w - 3.2)
        hx1, hx2 = x0, x0 + hw
    else:
        hw = HALL_MAX_W
        hx1, hx2 = -hw / 2.0, hw / 2.0
    if hw < 5.5 or not (hx1 + DOOR_MARGIN - 1e-6 <= 0.0 <= hx2 - DOOR_MARGIN + 1e-6):
        return None
    hl = min(max((1.8 if city else 1.7) * hw, 10.0), 34.0 if city else 26.0)
    if l - hl < 3.5:
        hl = l
    hall = (hx1, y0, hx2, y0 + hl)
    # the ranges' rows: the counting room's, the stair's, then the rest in rows of at most a cell
    cl = min(max(0.28 * hl, 4.0), 7.0)
    rows = [y0, y0 + cl, y0 + cl + STAIR_LEN]
    rest = y1 - rows[-1]
    if rest < 3.0:
        rows[-1] = y1                        # (the stair row takes the last of it)
    else:
        rows = rows[:-1] + _split(rows[-1], y1, CELL)
    east = _cells(hx2, x1, rows, CELL) if x1 - hx2 > 1e-6 else []
    west = list(reversed(_cells(x0, hx1, rows, CELL))) if hx1 - x0 > 1e-6 else []
    back = []
    if hl < l - 1e-6:
        for col in _cells(hx1, hx2, _split(y0 + hl, y1, CELL), CELL):
            back += col
    return {"hall": hall, "back": back, "east": east, "west": west, "core_x": (hx1, hx2), "rows": rows,
            "stair": (0, 1), "city": city}


def _links(rooms, z, start, allowed_from_start=None, forbid=(), weight=None):
    """The doors of one storey: a cheapest-path tree from `start` over every pair of same-storey rooms that share a
    wall of 1.4 m or more. `allowed_from_start` limits which rooms `start` opens into; `forbid` is pairs that never
    get a door; `weight(key)` the cost of walking INTO a room (a private room costs much, so it is never a passage).
    Returns ([(a, b)], unreachable keys)."""
    import heapq
    by = {r["key"]: r for r in rooms if r["z"] == z}
    adj = {k: [] for k in by}
    keys = sorted(by)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            e = lp._shared_edge(by[a]["rect"], by[b]["rect"])
            if e is None or e[2] < 1.4:
                continue
            if (a, b) in forbid or (b, a) in forbid:
                continue
            adj[a].append(b)
            adj[b].append(a)
    dist, parent = {start: 0.0}, {}
    heap = [(0.0, start)]
    while heap:
        d, k = heapq.heappop(heap)
        if d > dist.get(k, 1e18):
            continue
        for n in sorted(adj[k]):
            if k == start and allowed_from_start is not None and n not in allowed_from_start:
                continue
            nd = d + (weight(n) if weight else 1.0)
            if nd < dist.get(n, 1e18) - 1e-9:
                dist[n] = nd
                parent[n] = k
                heapq.heappush(heap, (nd, n))
    return [(parent[k], k) for k in sorted(parent)], [k for k in keys if k not in dist]


def lot_key(local_x, local_y):
    """The mirror's seed: the LOT, not the structure's id (a uuid4 minted when the town is raised). The same lot is built
    the same way however often a world is raised from its seed, and a before/after pair of one lot is one plan."""
    return f"lot|{float(local_x):.1f}|{float(local_y):.1f}"


def plan_town_hall(kind, key, w, l, headcount=2, mirror_key=None, town_key=None, wealth=None):
    """The plan of a Town Hall / City Hall on a w x l lot (landmark_plans' plan shape, `zones` on every room), or None
    when the lot is too small for one (the caller keeps the old kit). Deterministic: the mirror is keyed on
    `mirror_key` (lot_key) when given, else on `key`; the town's own picks (hall_variety: the filler rooms' order, the
    hearth wall, the dais style) on `town_key` (the settlement id) when given, else on the mirror's key; `wealth` is
    the town's tier (town_wealth; None: middling, a City Hall rich as before). The plan carries `variety`."""
    g = _geometry(kind, float(w), float(l))
    if g is None:
        return None
    city = g["city"]
    hx1_, hx2_ = g["core_x"]
    long_outer = tuple(s for s, edge in (("W", hx1_ <= -float(w) / 2.0 + 1e-6), ("E", hx2_ >= float(w) / 2.0 - 1e-6))
                       if edge)
    tier = wealth if wealth in WEALTH_TIERS else ("rich" if city else "middling")
    var = hall_variety(kind, str(town_key or mirror_key or key), tier, long_outer)
    ground_fill, upper_fill = var["ground_fill"], var["upper_fill"]
    p = lp._P(kind, str(key), int(headcount))
    kit = "stone_timber" if city else "timber_frame"
    legacy_wall = "stone" if city else "timber"
    kinds = {}

    def add(rkey, what, rect, z):
        name, skind, role, reserved, _private = _ROOM[what]
        floor = "planks" if z > 0 else _FLOOR.get("store" if what in _STORE_KINDS else what, "planks")
        if what == "stairs":
            floor = "stone" if z == 0 else "planks"
        p.room(rkey, name, rect, z=z, kind=skind, floor=floor, wall=legacy_wall, windows=(skind != "stair"),
               kit=kit)
        r = p.rooms[-1]
        r["role"] = role
        r["reserved"] = reserved
        kinds[rkey] = what

    # ---- the ground floor ------------------------------------------------------------------------
    add("hall", "hall", g["hall"], 0)
    east, west = g["east"], g["west"]
    sc, sr = g["stair"]
    ranges = [("e", east), ("w", west)]
    cells0 = []                              # (rkey, rect, side, col, row)
    for tag, cols in ranges:
        for ci, col in enumerate(cols):
            for ri, rect in enumerate(col):
                cells0.append((f"{tag}{ci}r{ri}", rect, tag, ci, ri))
    for bi, rect in enumerate(g["back"]):
        cells0.append((f"b{bi}", rect, "b", 0, bi))
    stair_key = None
    if east:
        stair_key = f"e{sc}r{sr}"
    elif west:
        stair_key = f"w{sc}r{sr}"
    assign = {}
    main = "e" if east else "w"
    assign[f"{main}0r0"] = "counting"
    if stair_key:
        assign[stair_key] = "stairs"
    # the kitchen: a cell with an outer wall for its hearth -- the outermost column's, behind the stair row first
    outer = (east or west)[-1]
    oi = len(east or west) - 1
    for ri in (2, 3, 0, 1):
        k = f"{main}{oi}r{ri}"
        if ri < len(outer) and k not in assign:
            assign[k] = "kitchen"
            break
    else:
        for k, _rect, *_rest in cells0:
            if k not in assign:
                assign[k] = "kitchen"
                break
    if city:
        for k in (f"{main}1r0", f"{main}0r2", f"{main}0r3"):
            if any(c[0] == k for c in cells0) and k not in assign:
                assign[k] = "counting2"
                break
    fill = 0
    for k, rect, *_rest in cells0:
        if k not in assign:
            assign[k] = ground_fill[fill % len(ground_fill)]
            fill += 1
    keys0 = {}
    for k, rect, *_rest in cells0:
        what = assign[k]
        rkey = "stairs0" if what == "stairs" else (what if what in ("counting", "counting2", "kitchen") else f"{what}_{k}")
        keys0[k] = rkey
        add(rkey, what, rect, 0)

    # ---- the upper floor: the same ranges (the stair rect identical), the core over the hall cut into chambers --------
    hx1, hx2 = g["core_x"]
    core = []
    xs = _split(hx1, hx2, 10.0)
    ys = _split(-l / 2.0, l / 2.0, 9.0)
    # the column nearest the stair's range first (its rooms open off that range)
    col_order = list(range(len(xs) - 1))
    if main == "e":
        col_order.reverse()
    for ci in col_order:
        for ri in range(len(ys) - 1):
            core.append((f"c{ci}r{ri}", (xs[ci], ys[ri], xs[ci + 1], ys[ri + 1]), ci, ri))
    up = {}
    nrow = len(ys) - 1
    near_col = col_order[0]
    up[f"c{near_col}r{nrow - 1}"] = "solar"              # over the high end
    up[f"c{near_col}r0"] = "guest" if nrow > 1 else up.get(f"c{near_col}r0", "solar")
    if nrow == 1:
        # one row over a short hall: the solar and the guest chamber side by side, or the guest chamber alone
        other = [c for c in core if c[0] != f"c{near_col}r0"]
        up[f"c{near_col}r0"] = "guest"
        if other:
            up[other[0][0]] = "solar"
    extra = (["council", "muniment"] if city else ["muniment"])
    for k, _rect, _ci, _ri in sorted(core, key=lambda c: (c[3], col_order.index(c[2]))):
        if k not in up and extra:
            up[k] = extra.pop(0)
    # (the council's board wants the core's width: a council chamber the core had no room for is not built)
    extra = [e for e in extra if e != "council"]
    # the ranges upstairs: the clerks next to the stair head, then whatever of the extras the core had no room for
    up_cells = []
    for k, rect, tag, ci, ri in cells0:
        if tag == "b":
            continue
        up_cells.append((k, rect, tag, ci, ri))
    clerks_at = None
    for cand in (f"{main}0r0", f"{main}0r2", f"{main}1r1", f"{main}1r0"):
        if any(c[0] == cand for c in up_cells):
            clerks_at = cand
            break
    fill = 0
    for k, rect, tag, ci, ri in up_cells:
        if k == stair_key:
            what = "stairs"
        elif k == clerks_at:
            what = "clerks"
        elif extra:
            what = extra.pop(0)
        else:
            what = upper_fill[fill % len(upper_fill)]
            fill += 1
        up[k] = what
    if "solar" not in up.values():
        # (a core of one cell went to the guest chamber: the solar takes the first spare range room)
        for k, what in sorted(up.items()):
            if what in _UPPER_FILL:
                up[k] = "solar"
                break
    for k, rect, _ci, _ri in core:
        what = up.get(k) or upper_fill[fill % len(upper_fill)]
        if k not in up:
            fill += 1
        add(f"{what}_u{k}" if what not in ("solar", "guest", "council", "muniment") else what, what, rect, 1)
    for k, rect, tag, ci, ri in up_cells:
        what = up[k]
        rkey = "stairs1" if what == "stairs" else (what if what in ("solar", "guest", "council", "muniment", "clerks")
                                                   else f"{what}_u{k}")
        add(rkey, what, rect, 1)

    # ---- the doors ------------------------------------------------------------------------------
    by = {r["key"]: r for r in p.rooms}
    hall_opens = {"counting", "counting2", "stairs0", "kitchen"}
    back_keys = {keys0[k] for k, _r, tag, *_x in cells0 if tag == "b"}
    forbid = {("hall", b) for b in back_keys}            # never through the dais wall

    def weight(k):
        return 25.0 if _ROOM[kinds[k]][4] else 1.0

    links0, lost0 = _links(p.rooms, 0, "hall", hall_opens, forbid, weight)
    if lost0:
        links0, lost0 = _links(p.rooms, 0, "hall", None, forbid, weight)
    if lost0:
        links0, lost0 = _links(p.rooms, 0, "hall", None, (), weight)
    links1, lost1 = _links(p.rooms, 1, "stairs1", None, (), weight)
    for a, b in links0 + links1:
        p.link(a, b)
    p.link("stairs0", "stairs1")
    # the front door at x = 0 on the hall's front wall (a fraction of its width from its left edge)
    hr = by["hall"]["rect"]
    p.entrance("hall", (0.0 - hr[0]) / (hr[2] - hr[0]))
    plan = p.finish(_u(mirror_key or key, "mirror") < 0.5)

    # ---- the furnishing (written unmirrored, turned with a mirrored plan) ------------------------
    hc = int(headcount)
    rooms = []
    for r in plan["rooms"]:
        what = kinds[r["key"]]
        rect0 = r["rect"]
        if what == "hall":
            ops = _hall_ops(rect0, city, var)
        elif what in ("counting", "counting2"):
            ops = _counting_ops(rect0, what == "counting2")
        elif what == "kitchen":
            ops = _kitchen_ops(rect0)
        elif what in ("buttery", "pantry", "store", "storeloft"):
            ops = _store_ops(rect0, what == "buttery")
        elif what == "solar":
            ops = _solar_ops(rect0)
        elif what == "guest":
            ops = _guest_ops(rect0)
        elif what == "clerks":
            ops = _clerks_ops(rect0, hc)
        elif what == "muniment":
            ops = _muniment_ops(rect0)
        elif what == "council":
            ops = _council_ops(rect0)
        elif what == "wardrobe":
            ops = _wardrobe_ops(rect0)
        elif what == "office":
            ops = _office_ops(rect0)
        elif what == "strong":
            ops = _strong_ops(rect0)
        elif what == "chamber":
            ops = _chamber_ops(rect0)
        else:
            ops = []
        if plan["mirrored"]:
            ops = [lz.mirror_op(op) for op in ops]
        rooms.append(dict(r, zones={"ops": ops}, dress=[], what=what))
    capacity = hc if any(kinds[r["key"]] == "clerks" for r in plan["rooms"]) else 0
    return dict(plan, rooms=rooms, capacity=capacity, hall_plan=HALL_PLAN_VERSION,
                unreachable=sorted(lost0 + lost1), variety=var)


def emit(new_nodes, new_edges, structure_id, subcategory, local_x, local_y, w, l, angle, elevation, parent_id,
         headcount=2, wealth=None):
    """generate_house_interior's hall branch: the plan emitted into new_nodes / new_edges (landmark_plans'
    emitter: the same Room / Window / AssetPoint shapes and edges every interior has). Returns the emitter's
    summary, or None when this kind has no plan here or the lot is too small (the caller keeps its own kit).

    `parent_id` is the town (the settlement the hall stands in): the hall's variety is keyed on it, and every Banner
    of the hall carries it as its `arms` (the AssetPoint blob; world_api serves it): the client paints the banner in
    the town's own colours, the very key render/townEmblems.townColours paints the banner over its street door by.
    `wealth` the town's tier (town_wealth), None for middling."""
    if subcategory not in HALL_KINDS:
        return None
    plan = plan_town_hall(subcategory, structure_id, w, l, headcount, mirror_key=lot_key(local_x, local_y),
                          town_key=parent_id or None, wealth=wealth)
    if plan is None:
        return None
    issues = lp.validate_plan(plan)
    if issues:
        print(f"[town_hall] WARNING {subcategory} ({structure_id}): {'; '.join(issues)}")
    start = len(new_nodes)
    made = lp.emit_landmark_interior(plan, new_nodes, new_edges, structure_id, float(local_x), float(local_y),
                                     float(angle or 0.0), float(elevation or 0.0), parent_id,
                                     occupant=None, wealth=plan["variety"]["wealth"],
                                     seed_key=f"{parent_id}|{lot_key(local_x, local_y)}" if parent_id else None)
    for n in new_nodes[start:]:
        if n.get("type") == "Room":
            n["blob"]["hall_plan"] = HALL_PLAN_VERSION
        elif n.get("type") == "AssetPoint" and n.get("name") == "Banner" and parent_id:
            if not isinstance(n.get("blob"), dict):
                n["blob"] = {}
            n["blob"]["arms"] = str(parent_id)
    return made
