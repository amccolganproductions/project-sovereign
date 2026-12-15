"""Whether a room can be seen in — and how well.

The props were always there. `poi_generator` scatters "Candle Stand", "Wall
Sconce", "Brazier", "Hearth", "Oven" and "Torch Bracket" through every
building, and at :493 it already reasons in as many words: *"Nobody sleeps in
the dark: a sconce on a free wall, else a candle."* They simply carried no
STATE — nothing in the world knew whether any of them was burning, so at
midnight a gaol and a great hall were equally visible and equally sneakable.

This module is the one door to that question, and everything that cares goes
through it: the room payload, an NPC's own sense of where people are, and the
sneak dice.

RULES, each learned from something already in this codebase:

  - STATE RIDES THE AssetPoint's BLOB, exactly as a bed mat's `rolled` does
    (`act_engine._act_mat`). It therefore dies with the asset when an interior
    regenerates, which is correct: a candle that outlived the room it stood in
    would be a bug, not a feature.
  - A HEARTH IS NOT A CANDLE. Fires are kept, not lit and snuffed by passers-
    by: a hearth in a hall with people in it is burning, and nobody has to
    have said so. Only carried and set-down lights — candles, sconces,
    torches, lamps — have an explicit state, and their DEFAULT is the sensible
    one for the hour rather than "off", or every generated building would be
    pitch dark on the first night of a campaign until the player walked round
    it with a taper. A brazier is a kept fire INDOORS; out in a court or on
    the walls it is a light like a cresset, lit and doused on the schedule.
  - THE DEFAULT IS A DERIVED SCHEDULE, never ticked and never stored (room-
    lighting epic, 2026-09-25). What a household does with its lights is a
    pure function of the room's class, the fitting's rank in the room, the
    date and the minute (`scheduled_lit`). No hourly pass rewrites a blob, so
    no engine on /api/tick owes a cursor for any of it.
  - A HAND ON A LIGHT IS AN OVERRIDE WITH A LIFETIME. `set_asset_lit` writes
    `{"lit", "lit_at", "by"}`; the override stands until the schedule next
    changes its mind (at least half an hour after the hand), until a lit
    flame burns down, or until the morning makes a lamp pointless — then the
    schedule answers again. A legacy `lit` with no `lit_at` is ignored.
  - LIGHT IS A LEVEL, NOT A BIT. pitch < dark < dim < lit < bright, scored
    from daylight through the room's windows, the moon, every burning
    fitting, and the largest light somebody is carrying.

MIRROR: game/src/core/sun.ts carries `scheduledLit` — change both or neither.
"""

import json as _json
import re
import threading
import weakref
from collections import OrderedDict

import world_clock

# ---------------------------------------------------------------------------
# What is a light
# ---------------------------------------------------------------------------

# Things a soul can light and snuff. "Candelabrum" does NOT contain "candle"
# (c-a-n-d-E-L), so it needs its own stem.
LIGHTABLE_RE = re.compile(
    r"candelabr|rushlight|candle|taper|sconce|torch|lantern|lamp|cresset",
    re.I)

# Things that are simply BURNING when a room is in use — kept fires, not
# lights. `warm` is already an act at these, and `interiorProps` already draws
# every one of them with an ember glow. (A brazier OUTDOORS is not one: see
# `is_kept_fire`.)
KEPT_FIRE_RE = re.compile(
    r"hearth|brazier|oven|forge|furnace|firepit|fire pit|campfire", re.I)

_BRAZIER_RE = re.compile(r"brazier", re.I)
_LAMP_RE = re.compile(r"lamp", re.I)
_HEARTH_RE = re.compile(r"hearth|fire ?pit|campfire", re.I)

# Fitting weights — first match wins, case-insensitive on the AssetPoint name.
FITTING_WEIGHTS = (
    (re.compile(r"candelabr", re.I), 3.0),
    (re.compile(r"rushlight", re.I), 0.5),
    (re.compile(r"sanctuary lamp", re.I), 0.6),
    (re.compile(r"lantern", re.I), 2.0),
    (re.compile(r"lamp", re.I), 1.5),
    (re.compile(r"sconce", re.I), 1.0),
    (re.compile(r"torch", re.I), 3.0),
    (re.compile(r"cresset", re.I), 3.0),
    (re.compile(r"candle", re.I), 1.5),
    (re.compile(r"taper", re.I), 0.5),
    (re.compile(r"brazier", re.I), 3.5),
    (re.compile(r"hearth|fire ?pit|campfire", re.I), 5.0),
    (re.compile(r"forge|furnace", re.I), 4.0),
    (re.compile(r"oven", re.I), 1.0),
)

# How long a flame lit by hand lasts before it gutters (minutes).
_BURN_SHORT = re.compile(r"candle|taper|rushlight|torch", re.I)   # 6 h
_BURN_LONG = re.compile(r"lamp|lantern|cresset|brazier", re.I)    # 12 h
BURN_SHORT_MIN = 6 * 60
BURN_LONG_MIN = 12 * 60

OVERRIDE_GRACE_MIN = 30          # a schedule change this soon after a hand is not one
OVERRIDE_MAX_AGE_MIN = 2 * 1440  # older than two days: expired


def is_lightable(name, outdoor=False):
    """A candle stand is a thing you light; a hearth is a thing you warm at.
    Outdoors a brazier is a light too."""
    if not name:
        return False
    if LIGHTABLE_RE.search(name):
        return True
    return bool(outdoor) and bool(_BRAZIER_RE.search(name))


def is_kept_fire(name, outdoor=False):
    """Always burning, never snuffed by a passer-by. `outdoor` defaults to
    False, which is the old answer: every brazier kept. In an OUTDOOR room a
    brazier is a scheduled, toggleable light instead."""
    if not name or not KEPT_FIRE_RE.search(name):
        return False
    if outdoor and _BRAZIER_RE.search(name) and not _HEARTH_RE.search(name):
        return False
    return True


def fitting_weight(name):
    """How much light one burning fitting throws (0 for anything else)."""
    for rx, w in FITTING_WEIGHTS:
        if name and rx.search(name):
            return w
    return 0.0


def _burn_minutes(name):
    if _BURN_SHORT.search(name or ""):
        return BURN_SHORT_MIN
    if _BURN_LONG.search(name or ""):
        return BURN_LONG_MIN
    return BURN_SHORT_MIN


def _blob(raw):
    try:
        if isinstance(raw, str) and raw:
            return _json.loads(raw)
        return raw or {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------

LEVELS = ("pitch", "dark", "dim", "lit", "bright")
_THRESHOLDS = (0.25, 1.0, 3.0, 6.0)   # pitch < .25 <= dark < 1 <= dim < 3 <= lit < 6 <= bright


def level_of(score):
    for i, t in enumerate(_THRESHOLDS):
        if score < t:
            return LEVELS[i]
    return LEVELS[-1]


def level_rank(level):
    """0 (pitch) .. 4 (bright); -1 for anything unknown."""
    try:
        return LEVELS.index(level)
    except ValueError:
        return -1


def at_least(level, floor):
    return level_rank(level) >= level_rank(floor) >= 0


# ---------------------------------------------------------------------------
# Rooms: class, aperture, outdoor-ness
# ---------------------------------------------------------------------------

# castle_tier.OUTDOOR_ROLES plus the wall walk (castle_windows.OPEN_ROLES).
OUTDOOR_ROLES = frozenset({"courtyard", "kitchen_court", "inner_court",
                           "pleasance", "battlements"})
OUTDOOR_KINDS = frozenset({"plaza", "courtyard", "battlements", "inner_court", "outdoor"})
# LocationNode types that are NOT under the open sky: a room, a building, a mine (below
# ground), a window or asset point (fixtures). Every other place a soul stands is open air.
ROOFED_NODE_TYPES = frozenset({"Room", "Structure", "Mine", "Window", "AssetPoint"})
# No window at all: below grade, or a room built without one.
DARK_ROLES = frozenset({"undercroft", "cellar_store", "wine_cellar",
                        "well_chamber", "gaol", "mural_passage", "garderobe",
                        "treasury", "muniment_room"})
# NOT a cell (the cell block): a cell on a wall of the range takes the gaol's
# small square light (castle_windows SERVICE_ROOMS), and the day comes in
# through it; below grade (a tower's undercroft cells) it is dark as ever.

_CLASS_BY_ROLE = {}
for _cls, _roles in (
        ("hall", ("great_hall", "servants_hall")),
        ("common", ("council", "war_room", "long_gallery", "parlour",
                    "withdrawing_chamber", "library", "study", "steward_room",
                    "counting", "state_chamber", "great_chamber", "antechamber",
                    "kitchen", "bakehouse", "brewhouse", "servery", "buttery",
                    "smithy", "bathhouse", "still_room", "dairy", "laundry",
                    "forebuilding", "courtyard", "inner_court",
                    "kitchen_court")),
        ("chamber", ("solar", "family_chamber", "guest_chamber",
                     "officer_chamber", "lodging", "servant_dorm", "barracks",
                     "closet", "lord_chamber", "canopy_chamber")),
        ("nursery", ("nursery",)),
        ("sacred", ("chapel", "chapel_second", "oratory")),
        ("watch", ("battlements", "gate_passage", "gatehouse", "porter_lodge",
                   "guard_room")),
        ("passage", ("stairs", "mural_passage", "bay")),
        ("none", ("pantry", "larder", "cellar_store", "wine_cellar",
                  "undercroft", "well_chamber", "wardrobe", "muniment_room",
                  "treasury", "gaol", "cell", "garderobe", "stables", "kennels",
                  "mews", "armoury", "pleasance", "loft"))):
    for _r in _roles:
        _CLASS_BY_ROLE[_r] = _cls

# A VENUE'S OPEN ROOMS (Living Inn): the house, not a household, keeps them
# lit, on the alehouse's hours (`late`, below). poi_generator stamps this word
# as the `light_role` of an inn's taproom, kitchen, store, yard, loft and guest
# chambers; `_meta_from` reads it. It is NOT in `_CLASS_BY_ROLE`, which is the
# castle's role table (castle_plan.LIGHT_CLASS_OF mirrors it, outdoor_lights_probe
# O6 holds the two equal): this is no castle role.
VENUE_OPEN_ROLE = "venue_open"

_CLASS_BY_KIND = {
    "hall": "hall", "kitchen": "common", "workshop": "common",
    "courtyard": "common", "plaza": "common", "bedroom": "chamber",
    "sacred": "sacred", "guard": "watch", "battlements": "watch",
    "stair": "passage", "passage": "passage", "storage": "none",
    "utility": "none",
}

_NAME_HINTS = (
    (re.compile(r"stair|passage", re.I), "passage"),
    (re.compile(r"chapel|oratory|shrine", re.I), "sacred"),
    (re.compile(r"bedchamber|bedroom|dormitory|barracks", re.I), "chamber"),
    (re.compile(r"cellar|store|larder|pantry", re.I), "none"),
    (re.compile(r"\bhall\b", re.I), "hall"),
)

SCHEDULE_CLASSES = ("hall", "common", "chamber", "nursery", "sacred",
                    "watch", "passage", "late", "early", "none")

# THE TOWN'S HOURS (WP-TOWNLIGHTS). Two classes the client's settlement
# lights wear: an alehouse's lantern and door (`late`), a bakehouse's oven
# glow before dawn (`early`). Here so the two sides can never disagree.
# `late` is also the class of a venue's open rooms (an inn's taproom, yard,
# store, kitchen, loft and guest chambers: the `venue_open` role) — the house
# keeps THEM lit on the alehouse's hours, because no household lives in them
# to light them on its own. `early` is still no room's. MIRROR: core/sun.ts
# LATE_CLOSE_MIN & co.
LATE_CLOSE_MIN = 23 * 60 + 30       # an alehouse is lit to half past eleven...
LATE_AFTER_BED_MIN = 150            # ...or 2 1/2 h past bedtime, the later
EARLY_BEFORE_RISING_MIN = 120       # the baker is up two hours before the house


def late_close(date):
    """The minute an alehouse puts its light out: max(bedtime + 150, 23:30).
    May run past midnight (>= 1440) — `late` measures it from noon."""
    return max(world_clock.bedtime(date) + LATE_AFTER_BED_MIN, LATE_CLOSE_MIN)


def _town_hours(cls, dark, hnight, date, minute):
    """`late` and `early` (they need the clock, not only its flags).

    late  — common's hours (dark and the house up), and on in the dark past
            bedtime until `late_close`, measured from noon
    early — dark, from two hours before the household rises until sunrise
            (dark ends at civil dawn, so in fact until then); never at night
    """
    m = int(minute) % 1440
    if cls == "late":
        since_noon = (m - 720) % 1440
        return bool((dark and not hnight)
                    or (dark and since_noon < late_close(date) - 720))
    return bool(dark
                and world_clock.rising(date) - EARLY_BEFORE_RISING_MIN <= m
                < world_clock.sun_times(date)["sunrise"])


def schedule_class(role, style_kind=None, name_hint=None, *, bedroom=False):
    """The room's lighting class. Role (castles) wins, then the house style
    kind, then a word in the room's name; anything unknown is `common`.
    A great chamber somebody sleeps in (`bedroom`) is a chamber. A venue's
    open room (role `venue_open`, from the blob's `light_role`) is `late`: the
    house keeps it lit on the alehouse's hours."""
    if role == "great_chamber" and bedroom:
        return "chamber"
    if role == VENUE_OPEN_ROLE:
        return "late"
    if role and role in _CLASS_BY_ROLE:
        return _CLASS_BY_ROLE[role]
    if style_kind and style_kind in _CLASS_BY_KIND:
        return _CLASS_BY_KIND[style_kind]
    if not role and not style_kind and name_hint:
        for rx, cls in _NAME_HINTS:
            if rx.search(name_hint):
                return cls
    return "common"


def room_aperture(role, style_kind=None, z_level=0, node_type=None):
    """(aperture 0..1, outdoor) — how much sky a room lets in."""
    if (node_type and node_type not in ROOFED_NODE_TYPES) \
            or (role and role in OUTDOOR_ROLES) \
            or (style_kind and style_kind in OUTDOOR_KINDS):
        return 1.0, True
    try:
        below = z_level is not None and float(z_level) < 0
    except (TypeError, ValueError):
        below = False
    if below or (role and role in DARK_ROLES):
        return 0.0, False
    if role == "stairs" or style_kind in ("stair", "storage"):
        return 0.3, False
    return 0.6, False


# ---------------------------------------------------------------------------
# The household's schedule (derived, never ticked, never stored)
# ---------------------------------------------------------------------------

def _sched(cls, idx, dark, hnight, name, aperture, date=None, minute=None):
    """scheduled_lit on already-computed flags (the hot path). The town's
    classes (`late`, `early`) also need the date and minute; without them
    they read as common."""
    common = dark and not hnight
    if cls == "none":
        return False
    if cls in ("late", "early"):
        if date is None or minute is None:
            return common
        return _town_hours(cls, dark, hnight, date, minute)
    if cls == "watch":
        return dark
    if cls == "sacred":
        if name and _LAMP_RE.search(name):
            return True           # the sanctuary lamp, day and night
        return common
    if cls in ("hall", "passage", "nursery"):
        lit = dark if idx == 0 else common
    else:                          # common, chamber, anything else
        lit = common
    # A windowless stair or passage is dark at noon: lit by day too, while
    # the house is up.
    if aperture < 0.5 and cls in ("common", "hall", "passage") and not hnight:
        lit = True
    return lit


def scheduled_lit(cls, idx, date, minute, name="", aperture=0.6):
    """Does the household keep THIS fitting burning now?

    common, chamber   — dark and the house is up (evening, and the winter
                        morning before sunrise)
    hall, passage     — idx 0 whenever it is dark (the watch light); others
                        as common
    nursery           — idx 0 whenever it is dark (the night light)
    sacred            — a lamp ALWAYS (the sanctuary lamp); others as common
    watch             — whenever it is dark
    none              — never
    late, early       — the town's (see `_town_hours`)
    A windowless room (aperture < 0.5) of class common/hall/passage is also
    lit by day while the house is up.
    """
    dark = world_clock.is_dark(date, minute)
    hnight = world_clock.household_night(date, minute)
    return _sched(cls, int(idx or 0), dark, hnight, name, float(aperture),
                  date, minute)


def _event_minutes(date):
    """The minutes of this day where the schedule can change its mind (the
    town's classes add the alehouse's close and the baker's hour)."""
    st = world_clock.sun_times(date)
    return sorted({st["civil_dawn"], st["civil_dusk"],
                   world_clock.rising(date), world_clock.bedtime(date),
                   world_clock.rising(date) - EARLY_BEFORE_RISING_MIN,
                   late_close(date) % 1440})


def _sched_at(cls, idx, name, aperture, tick):
    d, m = world_clock.split_tick(tick)
    return scheduled_lit(cls, idx, d, m, name, aperture)


def _override_end(cls, idx, name, aperture, lit_val, lit_at, now_tick):
    """The tick at which a hand's override lapses (may be past now), per
    the review's lifecycle:

      SNUFF: stands until the fitting's next scheduled-state change at least
             OVERRIDE_GRACE_MIN after lit_at.
      LIT:   stands until the FIRST of that change; burn-down (candle, taper,
             rushlight, torch 6 h; lamp, lantern, cresset, brazier 12 h); the
             moment daylight climbs to 0.5 in a room that has any window.
    """
    ends = [lit_at + OVERRIDE_MAX_AGE_MIN]
    earliest = lit_at + OVERRIDE_GRACE_MIN
    horizon = min(now_tick, lit_at + OVERRIDE_MAX_AGE_MIN)
    first_day = lit_at // 1440
    for day in range(first_day, horizon // 1440 + 2):
        try:
            date = world_clock.split_tick(day * 1440)[0]
        except (ValueError, OverflowError):
            continue
        if date is None:
            continue
        found = None
        for em in _event_minutes(date):
            t = day * 1440 + em
            if t < earliest:
                continue
            if _sched_at(cls, idx, name, aperture, t) != \
                    _sched_at(cls, idx, name, aperture, t - 1):
                found = t
                break
        if found is not None:
            ends.append(found)
            break
    if lit_val:
        ends.append(lit_at + _burn_minutes(name))
        if aperture > 0:
            for day in range(first_day, horizon // 1440 + 2):
                date = world_clock.split_tick(day * 1440)[0]
                if date is None:
                    continue
                st = world_clock.sun_times(date)
                half = st["civil_dawn"] + (st["sunrise"] - st["civil_dawn"]) / 2.0
                t = day * 1440 + int(-(-half // 1))   # first whole minute at >= 0.5
                if t > lit_at:
                    ends.append(t)
                    break
    return min(ends)


def effective_lit(name, blob, cls, idx, *, date, minute, aperture=0.6,
                  outdoor=False, dark=None, hnight=None):
    """Is THIS fitting burning at (date, minute)?

    A kept fire always is. A light follows the household schedule, unless a
    hand's override is still standing (see `_override_end`). `dark` /
    `hnight` may force the schedule's inputs (the compat `night=` path);
    None reads them from the clock."""
    if is_kept_fire(name, outdoor):
        return True
    if not is_lightable(name, outdoor):
        return False
    if dark is None:
        dark = world_clock.is_dark(date, minute)
    if hnight is None:
        hnight = world_clock.household_night(date, minute)
    sched = _sched(cls, int(idx or 0), bool(dark), bool(hnight), name,
                   float(aperture), date, minute)
    b = _blob(blob)
    if "lit" not in b or b.get("lit_at") is None:
        return sched               # no hand, or a legacy bit: the schedule
    try:
        lit_at = int(b["lit_at"])
    except (TypeError, ValueError):
        return sched
    d = world_clock._as_date(date)
    if d is None:
        return sched
    now_tick = d.toordinal() * 1440 + int(minute) % 1440
    if now_tick < lit_at or now_tick - lit_at > OVERRIDE_MAX_AGE_MIN:
        return sched
    if now_tick < _override_end(cls, idx, name, aperture, bool(b["lit"]),
                                lit_at, now_tick):
        return bool(b["lit"])
    return sched


def asset_lit(name, blob, *, night):
    """LEGACY, dateless reading (kept for its callers and the probe): a kept
    fire always burns; a light is its stored bit if it has one, else lit by
    night. The live answer is `effective_lit` / `room_light`."""
    if is_kept_fire(name):
        return True
    if not is_lightable(name):
        return False
    b = _blob(blob)
    if "lit" in b:
        return bool(b["lit"])
    return bool(night)


# ---------------------------------------------------------------------------
# Caches — keyed on the EXACT minute (a five-minute bucket would serve
# daylight for up to four minutes after dusk), cleared whenever a different
# `conn` is seen (probes open several copies of the SAME world in one
# process, so room ids repeat), bounded LRU, and dropped whole by any
# set_asset_lit.
# ---------------------------------------------------------------------------

_CACHE_MAX = 2000
_ROOM_CACHE = OrderedDict()       # (room_id, tick, dark, hnight, day) -> base dict
_BUILDING_CACHE = OrderedDict()   # (building_id, tick) -> payload
_CONN = {"ref": None, "id": None}
_GEN = {"n": 0}
# /api/room, the pulse and the walks read these from different worker
# threads; an OrderedDict's move/evict is not safe to interleave.
_CACHE_LOCK = threading.RLock()


def cache_generation():
    """Bumps whenever the light caches are dropped — a downstream cache (the
    idle perception rung's) compares it to know its entries went stale."""
    return _GEN["n"]


def clear_caches():
    with _CACHE_LOCK:
        _ROOM_CACHE.clear()
        _BUILDING_CACHE.clear()
        _GEN["n"] += 1


def _check_conn(conn):
    with _CACHE_LOCK:
        ref = _CONN["ref"]
        same = False
        if ref is not None:
            try:
                same = ref() is conn
            except Exception:
                same = False
        elif _CONN["id"] is not None:
            same = _CONN["id"] == id(conn)
        if same:
            return
        clear_caches()
        try:
            _CONN["ref"] = weakref.ref(conn)
            _CONN["id"] = None
        except TypeError:
            _CONN["ref"] = None
            _CONN["id"] = id(conn)


def _cache_get(cache, key):
    with _CACHE_LOCK:
        hit = cache.get(key)
        if hit is not None:
            cache.move_to_end(key)
        return hit


def _cache_put(cache, key, val):
    with _CACHE_LOCK:
        cache[key] = val
        cache.move_to_end(key)
        while len(cache) > _CACHE_MAX:
            cache.popitem(last=False)


# ---------------------------------------------------------------------------
# Reading the world
# ---------------------------------------------------------------------------

def _resolve_when(conn, date, minute):
    """(date, minute): what the caller gave, the live clock for what it did
    not. A date that cannot be had reads as the client's 1 March fallback."""
    d = world_clock._as_date(date)
    if d is None or minute is None:
        live_d, live_m = world_clock.now(conn)
        if d is None:
            d = world_clock._as_date(live_d)
        if minute is None:
            minute = live_m
    if d is None:
        d = world_clock._FALLBACK_DATE
    return d, int(minute or 0) % 1440


def _room_meta(conn, room_id):
    """(role, style_kind, z_level, name, bedroom) for one room."""
    res = conn.execute("MATCH (r:LocationNode {id: $id}) "
                       "RETURN r.blob, r.z_level, r.name, r.type", {"id": room_id})
    if not res.has_next():
        return None, None, 0, "", False
    raw, z, nm, typ = res.get_next()
    return _meta_from(raw, z, nm, node_type=typ)


def _meta_from(raw, z, nm, node_type=None):
    b = _blob(raw)
    style = b.get("style") if isinstance(b.get("style"), dict) else {}
    # `light_role` is the lighting model's own word for a room and wins over
    # `room_role` here, because room_role is what the lodging, sleep and
    # schedule code key on and a venue's guest chambers must keep it (a
    # blob with no `light_role` — every castle room, every house — reads
    # exactly as it always did).
    kind = style.get("kind") or None
    if not kind and node_type and node_type not in ROOFED_NODE_TYPES:
        # An outdoor LocationNode (Settlement, Village, Hamlet, Fortification...)
        # takes the open sky (aperture 1.0, outdoor=True), never a room's reading.
        kind = "outdoor"
    return (b.get("light_role") or b.get("room_role") or None,
            kind,
            z if z is not None else 0, nm or "",
            bool(b.get("owner_cids")))


def room_lights(conn, room_id, outdoor=None):
    """Every fitting in the room that bears on light: (id, name, blob),
    sorted by asset id (a fitting's `idx` is its rank here). `outdoor`
    None asks the room."""
    out = []
    if not room_id:
        return out
    if outdoor is None:
        try:
            role, kind, z, _nm, _bed = _room_meta(conn, room_id)
            outdoor = room_aperture(role, kind, z)[1]
        except Exception:
            outdoor = False
    try:
        res = conn.execute(
            "MATCH (r:LocationNode {id: $rid})-[:CONTAINS]->(a:LocationNode) "
            "WHERE a.type = 'AssetPoint' "
            "RETURN a.id, a.name, a.blob ORDER BY a.id", {"rid": room_id})
        while res.has_next():
            aid, name, blob = res.get_next()
            if is_lightable(name, outdoor) or is_kept_fire(name, outdoor):
                out.append((aid, name or "", blob))
    except Exception:
        pass
    return out


def _compute_base(meta, fittings, d, minute, dark=None, hnight=None,
                  day=None):
    """The room's light WITHOUT anyone carrying anything: daylight + moon +
    every effectively-lit fitting. `dark`/`hnight`/`day` force the
    environment (compat path); None reads the clock."""
    role, kind, z, nm, bedroom = meta
    cls = schedule_class(role, kind, nm, bedroom=bedroom)
    aperture, outdoor = room_aperture(role, kind, z)
    real_dark = world_clock.is_dark(d, minute)
    is_dark = real_dark if dark is None else bool(dark)
    hn = world_clock.household_night(d, minute) if hnight is None else bool(hnight)
    if day is None:
        dl = world_clock.daylight(d, minute)
    else:
        dl = 1.0 if day else 0.0
    daylight_term = dl * aperture * 8.0
    moon_term = 0.0
    if is_dark:
        mi = 0.3 + 0.6 * world_clock.moon_illum(d)
        moon_term = mi if outdoor else aperture * mi * 0.6
    lit = {}
    fixtures = 0.0
    lightables = [f for f in fittings if is_lightable(f[1], outdoor)]
    rank = {f[0]: i for i, f in enumerate(sorted(lightables, key=lambda f: f[0]))}
    for aid, name, blob in fittings:
        on = effective_lit(name, blob, cls, rank.get(aid, 0), date=d,
                           minute=minute, aperture=aperture, outdoor=outdoor,
                           dark=is_dark, hnight=hn)
        lit[aid] = on
        if on:
            w = fitting_weight(name)
            if _HEARTH_RE.search(name or "") and hn:
                w *= 0.5           # banked after bedtime
            fixtures += w
    score = daylight_term + moon_term + fixtures
    return {"score": score, "level": level_of(score), "fixtures": fixtures,
            "daylight": daylight_term, "moon": moon_term, "carried": 0.0,
            "cls": cls, "aperture": aperture, "outdoor": outdoor,
            "dark": is_dark, "lit": lit}


# THE CELL SEES BY THE PASSAGE'S TORCH (W2-C2; user 10-14, on the cell block's
# A/B shots: "lights go through the bars"). A cell has no light of its own
# (class `none`, and below grade no window), but its door is an iron GRILLE
# onto the gaol passage, and the passage's torch burns on the windowless
# passage's schedule. So a cell BORROWS a fraction of what burns in the
# passage (its `fixtures` term, the same tick): one torch (3.0) lends 1.05,
# `dim` — a face known close by, a prisoner seen at his bars; the torch out,
# nothing, and the cell is as black as it was. Only a `cell` borrows, and
# only from a room whose `light_role` is the passage's (castle_plan stamps it
# on the gaol passage), so nothing borrows from a borrower. ONE rule for the
# room read (`_base`) and the building sweep (`building_lights`): both go
# through `_lend`, and both cache the cell's base WITH its loan.
BORROW_ROLES = frozenset({"cell"})
BORROW_FROM_ROLE = "mural_passage"
BORROW_FRACTION = 0.35


def _lend(base, borrowed):
    """The base with a borrowed term folded into its score and level."""
    if borrowed <= 0:
        return base
    out = dict(base)
    out["borrowed"] = borrowed
    out["score"] = base["score"] + borrowed
    out["level"] = level_of(out["score"])
    return out


def _lenders(conn, room_ids):
    """{cell id: [passage room id, ...]} — the rooms each of `room_ids` opens
    onto whose `light_role` is the passage's. One query for the lot."""
    out = {}
    if not room_ids:
        return out
    try:
        res = conn.execute(
            "MATCH (c:LocationNode)-[:CONNECTS_TO]->(g:LocationNode) "
            "WHERE c.id IN $ids AND g.type = 'Room' "
            "RETURN c.id, g.id, g.blob ORDER BY c.id, g.id",
            {"ids": list(room_ids)})
        while res.has_next():
            cid, gid, raw = res.get_next()
            if _blob(raw).get("light_role") == BORROW_FROM_ROLE:
                lst = out.setdefault(cid, [])
                if gid not in lst:
                    lst.append(gid)
    except Exception:
        pass
    return out


def _base(conn, room_id, d, minute, dark=None, hnight=None, day=None):
    _check_conn(conn)
    key = (room_id, d.toordinal() * 1440 + minute, dark, hnight, day)
    hit = _cache_get(_ROOM_CACHE, key)
    if hit is not None:
        return hit
    meta = _room_meta(conn, room_id)
    outdoor = room_aperture(meta[0], meta[1], meta[2])[1]
    fittings = room_lights(conn, room_id, outdoor=outdoor)
    base = _compute_base(meta, fittings, d, minute, dark, hnight, day)
    if meta[0] in BORROW_ROLES:
        borrowed = sum(
            _base(conn, gid, d, minute, dark, hnight, day)["fixtures"]
            for gid in _lenders(conn, [room_id]).get(room_id, ()))
        base = _lend(base, borrowed * BORROW_FRACTION)
    _cache_put(_ROOM_CACHE, key, base)
    return base


# What a soul's carried light throws (the presence term's weights).
PRESENCE_WEIGHTS = {"candle": 1.5, "torch": 3.0}


def presence_carries(base, occ):
    """WHAT one soul carries in with them — None, "candle" or "torch" (the
    08-01 user decision, narrowed): a guard on watch carries a torch anywhere
    while it is dark; any other awake, not-sneaking soul carries a candle
    while it is dark, but only in a hall, a passage or out of doors. Souls
    who STAY in a room rely on its fittings.

    THE ONE RULE: room_light's presence term (`presence_light`) and the
    /api/room roster's `carries_light` both read it, so the flame drawn in a
    soul's hand is exactly the light the room is scored with."""
    if not occ or not base.get("dark"):
        return None
    if occ.get("awake", True) is False or occ.get("sneaking"):
        return None
    if occ.get("on_watch"):
        return "torch"
    if base.get("outdoor") or base.get("cls") in ("hall", "passage"):
        return "candle"
    return None


def presence_light(base, occ):
    """The light one soul carries in with them, as a score term (0.0 for
    none) — `presence_carries`, weighed."""
    return PRESENCE_WEIGHTS.get(presence_carries(base, occ), 0.0)


def with_presence(base, occupants=None, carried=0.0):
    """The base room light plus the largest carried light present (only the
    max counts, never the sum): the caller's own `carried` (the player's lit
    portable light) or any occupant's presence light."""
    best = 0.0
    try:
        best = max(0.0, float(carried or 0.0))
    except (TypeError, ValueError):
        best = 0.0
    for occ in occupants or ():
        best = max(best, presence_light(base, occ))
    out = dict(base)
    out["lit"] = dict(base.get("lit") or {})
    out["carried"] = best
    out["score"] = base["score"] + best
    out["level"] = level_of(out["score"])
    return out


def room_light(conn, room_id, *, date=None, minute=None, occupants=None,
               carried=0.0):
    """How well can a room be seen in, now (or at date/minute)?

    {"level", "score", "fixtures", "daylight", "moon", "carried", "cls",
     "aperture", "outdoor", "dark", "lit": {asset_id: bool}}
    `fixtures`/`daylight`/`moon`/`carried` are the score's TERMS (they sum to
    `score`). occupants: [{"cid", "awake", "sneaking", "on_watch"}]."""
    d, m = _resolve_when(conn, date, minute)
    if not room_id:
        base = {"score": 0.0, "level": "pitch", "fixtures": 0.0,
                "daylight": 0.0, "moon": 0.0, "carried": 0.0, "cls": "none",
                "aperture": 0.0, "outdoor": False,
                "dark": world_clock.is_dark(d, m), "lit": {}}
    else:
        base = _base(conn, room_id, d, m)
    return with_presence(base, occupants, carried)


def building_lights(conn, building_id, *, date=None, minute=None):
    """{"rooms": {room_id: {"level", "score", "cls"}}, "fittings": {asset_id:
    bool}} for every room a building CONTAINS — two queries for the lot."""
    d, m = _resolve_when(conn, date, minute)
    _check_conn(conn)
    tick = d.toordinal() * 1440 + m
    key = (building_id, tick)
    hit = _cache_get(_BUILDING_CACHE, key)
    if hit is not None:
        return _copy_building(hit)
    out = {"rooms": {}, "fittings": {}}
    if not building_id:
        return out
    metas = {}
    try:
        res = conn.execute(
            "MATCH (b:LocationNode {id: $bid})-[:CONTAINS]->(r:LocationNode) "
            "WHERE r.type = 'Room' RETURN r.id, r.blob, r.z_level, r.name "
            "ORDER BY r.id", {"bid": building_id})
        while res.has_next():
            rid, raw, z, nm = res.get_next()
            metas[rid] = _meta_from(raw, z, nm)
    except Exception:
        return out
    fittings = {rid: [] for rid in metas}
    if metas:
        try:
            res = conn.execute(
                "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
                "WHERE r.id IN $ids AND a.type = 'AssetPoint' "
                "RETURN r.id, a.id, a.name, a.blob ORDER BY r.id, a.id",
                {"ids": list(metas)})
            while res.has_next():
                rid, aid, name, blob = res.get_next()
                fittings.setdefault(rid, []).append((aid, name or "", blob))
        except Exception:
            pass
    # Lenders before borrowers: a cell's loan reads its passage's base (`_lend`).
    order = sorted(metas, key=lambda r: metas[r][0] in BORROW_ROLES)
    lenders = _lenders(conn, [r for r in order if metas[r][0] in BORROW_ROLES])
    for rid in order:
        meta = metas[rid]
        rkey = (rid, tick, None, None, None)
        base = _cache_get(_ROOM_CACHE, rkey)
        if base is None:
            outdoor = room_aperture(meta[0], meta[1], meta[2])[1]
            fl = [f for f in fittings.get(rid, [])
                  if is_lightable(f[1], outdoor) or is_kept_fire(f[1], outdoor)]
            base = _compute_base(meta, fl, d, m)
            if meta[0] in BORROW_ROLES:
                borrowed = 0.0
                for gid in lenders.get(rid, ()):
                    lent = _cache_get(_ROOM_CACHE, (gid, tick, None, None, None))
                    if lent is None:
                        lent = _base(conn, gid, d, m)
                    borrowed += lent["fixtures"]
                base = _lend(base, borrowed * BORROW_FRACTION)
            _cache_put(_ROOM_CACHE, rkey, base)
        out["rooms"][rid] = {"level": base["level"], "score": base["score"],
                             "cls": base["cls"]}
        if base.get("borrowed"):
            out["rooms"][rid]["borrowed"] = round(base["borrowed"], 3)
        out["fittings"].update(base["lit"])
    _cache_put(_BUILDING_CACHE, key, out)
    return _copy_building(out)


def _copy_building(payload):
    """A caller's own copy — the cached payload must never be mutated."""
    return {"rooms": {rid: dict(v) for rid, v in payload["rooms"].items()},
            "fittings": dict(payload["fittings"])}


def asset_light_state(conn, asset_id, *, date=None, minute=None):
    """(room_id, lit, outdoor) for one fitting, read through its room."""
    rid = None
    try:
        res = conn.execute(
            "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode {id: $id}) "
            "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1",
            {"id": asset_id})
        if res.has_next():
            rid = res.get_next()[0]
    except Exception:
        rid = None
    if not rid:
        return None, None, False
    rl = room_light(conn, rid, date=date, minute=minute)
    return rid, rl["lit"].get(asset_id), bool(rl.get("outdoor"))


def set_asset_lit(conn, asset_id, lit, *, by="player"):
    """A hand on a light: write the override onto the asset's own blob —
    `lit`, `lit_at` (the tick of the hand) and `by` (a cid, or "player") —
    and drop every light cache. Returns False if it could not be written, so
    a caller can refuse rather than lie."""
    try:
        res = conn.execute(
            "MATCH (a:LocationNode {id: $id}) RETURN a.blob", {"id": asset_id})
        if not res.has_next():
            # No such fitting: the SET below would match nothing and say
            # nothing, and a caller would report a light it never touched.
            return False
        blob = _blob(res.get_next()[0])
        blob["lit"] = bool(lit)
        blob["lit_at"] = int(world_clock.tick_index(conn))
        blob["by"] = by or "player"
        conn.execute("MATCH (a:LocationNode {id: $id}) SET a.blob = $b",
                     {"id": asset_id, "b": _json.dumps(blob)})
        clear_caches()
        return True
    except Exception as exc:
        print(f"[light] could not set {asset_id} lit={lit}: {exc}")
        return False


# ---------------------------------------------------------------------------
# Compat
# ---------------------------------------------------------------------------

def _compat_base(conn, room_id, night):
    """The room's base light, the live clock's, or — with `night` True/False
    — as if it were dark / broad day right now (fittings read at the live
    tick, so a hand's fresh override stands)."""
    d, m = _resolve_when(conn, None, None)
    if night is None:
        return _base(conn, room_id, d, m)
    return _base(conn, room_id, d, m, dark=bool(night), day=not night)


def room_is_lit(conn, room_id, *, night=None):
    """Can anyone see in here? COMPAT: at_least(level, "dim") on fixtures +
    daylight + moon (nobody carrying anything). `night` None reads the live
    clock; True/False forces the dark / the day."""
    if not room_id:
        return True
    return at_least(_compat_base(conn, room_id, night)["level"], "dim")


# The two lines a soul has been hearing since Track C. KEPT EXACTLY.
_LINE_NIGHT_LIT = ("It is night, and this room is lit — a flame is burning "
                   "somewhere in it.")
_LINE_FULL_DARK = ("It is full dark in here and nothing is burning. You know "
                   "this room by memory, not by sight, and you cannot make out "
                   "who else is in it.")

# One line per level, for a soul's own prompt. None = nothing worth saying.
# (dark outside?, level) -> line. Each line DESCRIBES what the soul can and
# cannot see — never a sample of speech (the model parrots samples) — and
# the words differ per level so no one phrase is dealt to every room.
_LINE_DAY_DIM = ("No daylight reaches this room, and only a little light "
                 "breaks the dark — enough to know a face close by, not "
                 "one across the room.")
_LINE_DAY_DARK = ("No daylight reaches this room and nothing is burning. You "
                  "see only the shapes of things; a face is lost to you unless "
                  "its owner speaks or comes close.")
_LINE_NIGHT_BRIGHT = ("It is night outside, but this room is brightly lit and "
                      "you see everyone in it plainly.")
_LINE_NIGHT_LIT_LEVEL = ("It is night outside, and this room is lit well "
                         "enough to see faces across it.")
_LINE_NIGHT_DIM = ("It is night, and only a little light burns in here — "
                   "enough to know a face close by, not one across the room.")
_LINE_NIGHT_DARK = ("It is night and nothing is burning in here; faint light "
                    "from outside shows the shapes of things and no more. A "
                    "face is lost to you unless its owner speaks or comes "
                    "close.")
_LEVEL_LINES = {
    # By day: silence unless the room itself is dark (a cellar at noon);
    # windowless interiors (`aperture == 0`) also speak for `"dim"` below.
    (False, "bright"): None,
    (False, "lit"): None,
    (False, "dim"): None,
    (False, "dark"): _LINE_DAY_DARK,
    (False, "pitch"): _LINE_FULL_DARK,
    (True, "bright"): _LINE_NIGHT_BRIGHT,
    (True, "lit"): _LINE_NIGHT_LIT_LEVEL,
    (True, "dim"): _LINE_NIGHT_DIM,
    (True, "dark"): _LINE_NIGHT_DARK,
    (True, "pitch"): _LINE_FULL_DARK,
}

_LINE_OUTDOOR_NIGHT_LIT = (
    "It is night, but there is light enough here in the open to see the "
    "faces about you plainly.")
_LINE_OUTDOOR_NIGHT_DIM = (
    "It is night in the open, with a little light about — enough to know "
    "a face close by, not one across the way.")
_LINE_OUTDOOR_NIGHT_DARK = (
    "It is night in the open; you see the shapes of things against the "
    "sky and no more. A face is lost to you unless its owner speaks or "
    "comes close.")
_OUTDOOR_LEVEL_LINES = {
    (False, "bright"): None,
    (False, "lit"): None,
    (False, "dim"): None,
    (False, "dark"): None,
    (False, "pitch"): None,
    (True, "bright"): _LINE_OUTDOOR_NIGHT_LIT,
    (True, "lit"): _LINE_OUTDOOR_NIGHT_LIT,
    (True, "dim"): _LINE_OUTDOOR_NIGHT_DIM,
    (True, "dark"): _LINE_OUTDOOR_NIGHT_DARK,
    (True, "pitch"): _LINE_OUTDOOR_NIGHT_DARK,
}


def describe_light(conn, room_id, *, night=None, level=None, date=None,
                   minute=None, occupants=None, carried=0.0, outdoor=None,
                   aperture=None):
    """One sentence for a soul's own prompt, or None when nothing is worth
    saying. This is the sentence that makes darkness REACH the model — the
    idle brain has never been told the hour in any form it can act on.

    `night` True/False: the old two-string contract, unchanged. Otherwise the
    level-aware reading: `level` if the caller has one, else `room_light`
    at (date, minute) with the occupants' and the caller's carried light."""
    if night is not None:
        if not night:
            return None
        if room_is_lit(conn, room_id, night=True):
            return _LINE_NIGHT_LIT
        return _LINE_FULL_DARK
    d, m = _resolve_when(conn, date, minute)
    dark = world_clock.is_dark(d, m)
    no_daylight = False
    if level is None:
        rl = room_light(conn, room_id, date=d, minute=m,
                        occupants=occupants, carried=carried)
        level = rl["level"]
        if outdoor is None:
            outdoor = bool(rl.get("outdoor"))
        if aperture is None:
            aperture = rl.get("aperture")
        no_daylight = (not outdoor) and float(rl.get("daylight") or 0.0) <= 0.0
    elif (outdoor is None or aperture is None) and room_id:
        try:
            role, kind, z, _nm, _bed = _room_meta(conn, room_id)
            ap, od = room_aperture(role, kind, z)
            if outdoor is None:
                outdoor = bool(od)
            if aperture is None:
                aperture = ap
        except Exception:
            if outdoor is None:
                outdoor = False
    windowless = (not outdoor) and (
        no_daylight or (aperture is not None and float(aperture) <= 0.0))
    if windowless and not dark and level == "dim":
        return _LINE_DAY_DIM
    lines = _OUTDOOR_LEVEL_LINES if outdoor else _LEVEL_LINES
    return lines.get((bool(dark), level))
