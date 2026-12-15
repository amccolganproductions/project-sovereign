"""THE CROWD (Living Towns WP-M): how many of a town's people are drawn in its
streets, which of them take their turn, and where each one stands.

The owner (2026-11-09): "There was no-one walking around outside. I'd expect
the town to be bustling." A town holds 350-1,500 souls in its houses and the
street showed twenty, the same twenty (the first sixty residents by id), each
dropped by a hash onto ANY of the town's six hundred road segments: nobody in
sight, and nobody at the market the schedule sent them to.

Three answers live here, for the two callers that own a street:
move_engine.seed_street (who is stood on the street in the live map) and
world_api.world_settlement_life (who is drawn, and where).

- HOW MANY: `budget()` — the share of the place's own people its streets hold
  at their busiest (STREET_SHARE of its residents, never under the kind's
  floor BUDGET_BY_KIND: a village 12, a town 36, a city 48), a third more on
  the place's market day (schedule_model._is_market_day), more on a feast or
  the fair (town_fair.budget_boost). The two-layer crowd (Towns M1, 2026-11-12):
  a town of 400-600 draws ~90-130, the testbed's city of ~980 ~215, a village
  stays small. No ceiling: the town's own head count is the bound. Castle
  grounds keep 20. The budget caps what is DRAWN; how many are out at this
  hour is still the schedule's answer (seed_street stands only souls whose
  schedule puts them on the street).
- WHO: `order_key()` — the whole town takes its turn, in an order keyed by
  (soul, day, hour): the same faces within the hour, others through the day.
  `street_ctx()` — one bulk read context so the schedule can be asked of a few
  dozen souls in one request (resolve_schedule's own ctx= door, the circle
  panels' CircleReadCtx, filled for this place only).
- WHERE: `StreetPlan.place()` — by what the soul is doing: the market's open
  ground and the streets touching it for the market, a cookshop's door for a
  dinner bought there, the town's main streets weighted to its middle for
  anything else by day, the tracks at the rim for the fields, a street at the
  edge for the reeve walking the bounds. Deterministic for (soul, hour), drifting
  with the game minute as the old road hash did, never inside a building's
  footprint.

Castle grounds use NONE of this: their life, their seeding and their 20 are
exactly what they were (the caller keeps the old path).
"""
import bisect
import datetime
import heapq
import json
import math
import re
import threading
import zlib

from db import holy_day as _holy_day
from db import town_fair as _town_fair
from db import village_life as _village_life

CASTLE_BUDGET = 20
# THE FLOOR by kind: a place whose people are few (a hamlet the world-gen left
# thin, a town not yet raised) still has this much street.
BUDGET_BY_KIND = {"Village": 12, "Town": 36, "City": 48}
# THE STREET'S SHARE of a place's own people (Towns M1, 2026-11-12: "a town
# feels busy"): the street draws this share of its residents, so the drawn
# crowd grows with the town itself (Stagcross City, ~980 souls: ~215; a town
# of 430-570: ~95-125) and never asks for more people than live there. How
# many are really out at a given hour stays the schedule's answer;
# crowd_scale_probe prints the measured out-of-doors share beside it.
STREET_SHARE = 0.22
MARKET_DAY_BOOST = 4.0 / 3.0
SPECTACLE_BOOST = 1.5
TOWN_TYPES = ("Settlement", "Village")

# How many souls ONE quarter hour of one town's seeding may ask the schedule
# about (move_engine.seed_street): SEED_TRIES_PER_HEAD for every head of the
# day's budget (only a share of those asked are out of doors at any hour, so a
# big town must ask many more than it draws), never fewer than SEED_TRIES.
# ONE call asks at most SEED_CALL_TRIES of them: enough that the lord riding
# into an empty city street sees it full on his first paint (Stagcross City,
# ~980 souls, ~26% out of doors at 09:00: ~830 asked for its 216), never an
# unbounded request; whatever is left steps out of its door on the next call
# of the quarter hour (the client walks a soul new to the street out of the
# nearest door). A street already full asks nobody. resolve_schedule costs
# ~0.3 ms a soul through street_ctx (measured on the testbed's city).
SEED_TRIES = 160
SEED_TRIES_PER_HEAD = 4
SEED_CALL_TRIES = 1200
SEED_BUCKET_MIN = 15
# node id -> {"bucket": (day, hour, quarter), "next": index, "tries": n}
SEED_MEMO = {}

MARKET_ACTS = frozenset({"At the market", "Dinner at the market", "Overseeing the market"})
SELLER_ACTS = frozenset({"At the market"})
COOKSHOP_ACTS = frozenset({"At a cookshop"})
# THE FEAST AND THE FAIR (db/town_fair.py): the ale on the green and a stranger at the fair stand
# on the market's ground like the market (but are not in MARKET_ACTS: no stall, no seller); the
# procession walks the road route from the house of worship to the square; a performer and the
# contest-keeper hold a spot in the middle of the square.
FAIR_GROUND_ACTS = frozenset({_town_fair.ACT_GREEN, _town_fair.ACT_FAIR, _town_fair.ACT_MARKET_VISIT})
ACT_FUNERAL_PROCESSION = "In the funeral procession"
PROCESSION_ACTS = frozenset({_holy_day.ACT_PROCESSION, _town_fair.ACT_LEADING, ACT_FUNERAL_PROCESSION})
_SQUARE_TAIL = _town_fair._SQUARE_TAIL
PROCESSION_SPREAD = 0.4       # the column's length as a share of the route
PROCESSION_PACE = 1.4         # the head's route-lengths in the hour (the tail ends the hour at the square)
FIELD_ACTS = frozenset({"In the fields"})
# THE TOWNSFOLK'S ERRANDS (towns-missing B2, schedule_model's commoner day): a household soul walks
# from her own door to a real structure of the town (the baker's, the mill, a shop of the right
# trade; the Wellhouse of a city, the square or green of a town or village), waits at its door, and
# walks back. `sched["door_of"]` is the pair (home structure id, destination structure id or None
# for the square); the soul's position is a pure function of (soul, minute) - `errand_phase`.
# schedule_model and `StreetPlan.place` both read that one function, so the activity string a
# schedule gives and the spot the plan draws always agree. kind -> (walking, at the door).
ERRAND_KINDS = {
    "water": ("Fetching water", "At the well"),
    "bread": ("Fetching bread", "At the baker's"),
    "mill": ("Carrying grain to the mill", "At the mill"),
    "wares": ("Delivering wares", "Handing over wares"),
}
ERRAND_WALK_ACTS = frozenset(w for w, _a in ERRAND_KINDS.values())
ERRAND_AT_ACTS = frozenset(a for _w, a in ERRAND_KINDS.values())
ERRAND_ACTS = ERRAND_WALK_ACTS | ERRAND_AT_ACTS
ERRAND_OUT_MIN = 10           # minutes walking out
ERRAND_AT_MIN = 16            # minutes at the door (the queue)
ERRAND_BACK_MIN = 10          # minutes walking home
ERRAND_LEN = ERRAND_OUT_MIN + ERRAND_AT_MIN + ERRAND_BACK_MIN
ERRAND_OFFSET_SPREAD = 60 - ERRAND_LEN    # a soul's errand starts at minute 0..23 of its hour
BOUNDS_ACTS = frozenset({"Walking the bounds"})
PATROL_ACTS = frozenset({"On patrol", "Walking the watch"})
PATROL_PACE_MPM = 12.0
CRIER_ACTS = frozenset({_town_fair.ACT_CRIER})


def is_patrol(activity):
    return (activity or "") in PATROL_ACTS


def is_crier(activity):
    return (activity or "") in CRIER_ACTS
# THE VILLAGE GREEN (db/village_life.py): in a VILLAGE the market, the ale, a performer's spot, the
# evening air, the after-office talk, the children at play and the manor court all stand on the
# green (the open ground nearest the village's middle), not on the roads or at the church door.
VILLAGE_GREEN_ACTS = (frozenset(_village_life.GREEN_ACTS) | MARKET_ACTS | FAIR_GROUND_ACTS
                      | frozenset({_holy_day.ACT_AFTER}))
GREEN_CLEAR_WANT = 9.0        # metres of clear ground about the green's middle we look for
GREEN_SEARCH_STEP = 3.0
GREEN_MAX_RADIUS = 7.0        # the green's own radius (people stand within it)

_COOKSHOP_RE = re.compile(r"tavern|\binn\b|bakery|alehouse|cookshop", re.I)
_MARKET_RE = re.compile(r"^(?!.*fish).*market", re.I)

# The middle a town's day-time crowd gathers in (StreetPlan.mid): this share of
# the median distance of its buildings from the market square, never under
# MID_FLOOR metres.
MID_FRACTION = 0.2
MID_FLOOR = 25.0

# Road classes as the layout stores them (`type`). A back lane is quiet.
# `lane` (a back lane) and `ford` come only in a v2 layout (db/town_plan; no v1 layout has
# either type, so a v1 town's weights are what they were).
_MAIN_WEIGHT = {"arterial": 1.0, "street": 0.9, "kings_road": 0.6, "bridge": 0.5, "track": 0.12,
                "lane": 0.3, "ford": 0.2}
_NOT_A_ROAD = {"ferry"}
# A v2 layout's plot states with no building on the plot (db/town_layout.NO_DOOR_STATES): a
# spare plot is open ground; a fallen/burnt/building/abandoned house has no door.
from db.town_layout import NO_DOOR_STATES as _NO_DOOR_STATES


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _h(s):
    return zlib.crc32(s.encode())


def errand_phase(cid, minute):
    """Where a soul is in her errand `minute` minutes into its hour: ("out", f), ("at", f) or
    ("back", f) with f the 0..1 progress of that leg, or None outside her window. Each soul's window
    opens at a minute of its own (stable per soul), and never crosses the hour."""
    t = int(minute) - (_h(f"{cid}|errand_off") % ERRAND_OFFSET_SPREAD)
    if t < 0 or t >= ERRAND_LEN:
        return None
    if t < ERRAND_OUT_MIN:
        return "out", t / float(ERRAND_OUT_MIN)
    t -= ERRAND_OUT_MIN
    if t < ERRAND_AT_MIN:
        return "at", t / float(ERRAND_AT_MIN)
    return "back", (t - ERRAND_AT_MIN) / float(ERRAND_BACK_MIN)


def node_type(conn, place_id):
    rows = _rows(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": place_id})
    return rows[0][0] if rows else None


def is_town(conn, place_id):
    return node_type(conn, place_id) in TOWN_TYPES


def place_kind(conn, place_id):
    """"Village" | "Town" | "City" — venues.settlement_context's reading of the
    place's stored kind (a Village node is a village; a Settlement's blob.kind,
    else City by its county's wealth)."""
    from db import venues
    return venues.settlement_context(conn, place_id)[0]


def clock(conn):
    """(current_date, minute of the day) from GameState."""
    rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not rows:
        return None, 480
    d, t = rows[0]
    return d, (t if t is not None else 480) % 1440


def resident_count(conn, place_id):
    """The place's living people: anchored on its node or one CONTAINS hop
    below it (a house, a shop), the lord excepted - the pool
    move_engine._seed_town_street draws from (two plain queries joined in
    Python, Kuzu law 1)."""
    ids = set()
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $sid}) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id",
        "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(l:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id",
    ):
        ids.update(r[0] for r in _rows(conn, q, {"sid": place_id}))
    return len(ids)


def spectacle_crowd_active(conn, place_id, abs_min):
    """True when an active public_justice spectacle at `place_id` is inside its
    crowd window at `abs_min` (matching schedule_watch's +-8 min jitter band)."""
    if not place_id or abs_min is None:
        return False
    try:
        from db import public_justice as _pj
        m = int(abs_min)
        for s in _pj.active(conn, m):
            if s.get("town") != place_id:
                continue
            lo = s.get("crowd_lo")
            hi = s.get("crowd_hi")
            if lo is None or hi is None:
                lo, hi, _hlo, _hhi = _pj.windows(s.get("doom") or "", s.get("start") or 0)
            if int(lo) - 8 <= m < int(hi) + 8:
                return True
    except Exception:
        return False
    return False


def budget(conn, place_id, g_date=None, stype=None, now_min=None):
    """How many souls a place's street may DRAW: STREET_SHARE of its own
    people, never under its kind's floor (BUDGET_BY_KIND: village 12, town 36,
    city 48); a third more on its market day; on a feast or the fair the
    bigger lift of the day's own (town_fair.budget_boost); during an active
    public_justice spectacle crowd window at least SPECTACLE_BOOST, never
    stacked. No ceiling: the town's head count is the bound. When no spectacle
    is active, a pure function of (place, date): the hour never moves it; with
    no date given it takes today's. Anything that is not a town or village
    (castle grounds) keeps CASTLE_BUDGET."""
    stype = stype or node_type(conn, place_id)
    if stype not in TOWN_TYPES:
        return CASTLE_BUDGET
    floor = BUDGET_BY_KIND.get(place_kind(conn, place_id), BUDGET_BY_KIND["Town"])
    b = max(float(floor), resident_count(conn, place_id) * STREET_SHARE)
    check_min = int(now_min) if now_min is not None else None
    if g_date is None:
        if check_min is not None:
            g_date = datetime.date.fromordinal(max(1, check_min // 1440))
        else:
            cur_date, cur_min = clock(conn)
            g_date = cur_date
            if cur_date is not None:
                check_min = cur_date.toordinal() * 1440 + int(cur_min or 0) % 1440
    elif check_min is None:
        cur_date, cur_min = clock(conn)
        if cur_date is not None and cur_date == g_date:
            check_min = cur_date.toordinal() * 1440 + int(cur_min or 0) % 1440
    from db.schedule_model import _is_market_day
    try:
        from db import town_liberties
        town_liberties.ensure_synced(conn)      # the charters: a place without the market has no day
    except Exception:
        pass
    boost = 1.0
    if g_date is not None and _is_market_day(place_id, g_date):
        boost = MARKET_DAY_BOOST
    # A FEAST of the town's faith or the town's FAIR (db/town_fair.py): the bigger boost of the
    # day's own, never stacked with the market day's.
    if g_date is not None:
        try:
            from db import town_fair
            f_boost, _f_ceiling = town_fair.budget_boost(conn, place_id, g_date)
            if f_boost > boost:
                boost = f_boost
        except Exception:
            pass
    # PUBLIC JUSTICE SPECTACLE (OI-1073): lift crowd capacity while a spectacle's crowd
    # window is open at this place (never stacked with market/feast/fair boosts).
    if check_min is not None and spectacle_crowd_active(conn, place_id, check_min):
        if SPECTACLE_BOOST > boost:
            boost = SPECTACLE_BOOST
    return int(round(b * boost))


def seed_tries(cap):
    """How many souls one quarter hour of a street's seeding may ask: enough
    that a big town can actually fill its budget (SEED_TRIES_PER_HEAD a head of
    it), never fewer than SEED_TRIES."""
    return max(SEED_TRIES, SEED_TRIES_PER_HEAD * int(cap or 0))


# ONE SCHEDULE ANSWER PER SOUL PER /life REQUEST (Towns M1 plan review): the
# street sweep (tick_engine._street_home_sweep) and the seeding
# (move_engine._seed_town_street) ask resolve_schedule about the souls they
# weigh, and /life then asked the same souls again. While a /life request is
# open (life_memo_open .. life_memo_close, per thread) each answer is kept
# here by soul, for that request's place and clock only, and /life reads it
# before it asks. resolve_schedule reads the DB and the fair's visiting memo,
# never the live map, so an answer given earlier in the same request at the
# same clock is the answer it would give again.
_LIFE_MEMO = threading.local()


def life_memo_open(place_id, clock_key):
    _LIFE_MEMO.memo = {"place": place_id, "clock": clock_key, "by": {}}


def life_memo_close():
    _LIFE_MEMO.memo = None


def life_memo_note(place_id, cid, sched):
    """Keep one schedule answer while a /life request for `place_id` is open (else nothing)."""
    m = getattr(_LIFE_MEMO, "memo", None)
    if m is not None and m["place"] == place_id:
        m["by"][cid] = sched


def life_memo_get(place_id, clock_key):
    """The open request's answers {cid: sched}; empty when none is open for this place and clock."""
    m = getattr(_LIFE_MEMO, "memo", None)
    if m is None or m["place"] != place_id or m["clock"] != clock_key:
        return {}
    return m["by"]


def _soul_epoch(cid, minute, span=90):
    """Per-soul rolling epoch index of `span` minutes so crowd priority and
    street spots turn over gradually instead of reshuffling in lockstep at :00."""
    phase = _h(f"epoch|{cid}") % span
    return (int(minute) + phase) // span


def order_key(cid, day_key, hour, minute=None):
    """The turn order of a town's people: when `minute` is provided, rotates on
    a per-soul phased 90-minute epoch so the drawing budget never evicts/spawns
    a whole crowd at once at :00. Keeps legacy `(cid, day_key, hour)` fallback."""
    if minute is not None:
        return _h(f"crowd|{cid}|{day_key}|e{_soul_epoch(cid, minute, 90)}")
    return _h(f"crowd|{cid}|{day_key}|{hour}")


def seed_bucket(g_date, minute):
    return (str(g_date), minute // 60, (minute % 60) // SEED_BUCKET_MIN)


def street_ctx(conn, place_id, cids):
    """A bulk_reads.CircleReadCtx for resolve_schedule over `cids`, filled for
    this place: the place, its ancestors and every node it CONTAINS, each
    soul's home (and its ancestry, when it lies elsewhere), bed, flags, titles,
    the clock and the journeys (their destinations too). resolve_schedule's
    ctx= path then pays no point read for these souls. Every map is read by
    the same queries build_circle_ctx makes, scoped to the place;
    town_crowd_probe proves the answers equal ctx=None's."""
    from db.bulk_reads import CircleReadCtx

    ctx = CircleReadCtx(conn, None)
    ids = [i for i in dict.fromkeys(cids) if i]

    def add_node(row):
        ctx.loc.setdefault(row[0], (row[0], row[1], row[2], row[3], row[4]))

    def climb(lid):
        """The node and its CONTAINS ancestry into the maps (point reads)."""
        cur = lid
        for _hop in range(8):
            if not cur:
                return
            if cur not in ctx.loc:
                r = _rows(conn, "MATCH (l:LocationNode {id: $id}) "
                                "RETURN l.id, l.name, l.type, l.x, l.y", {"id": cur})
                if not r:
                    return
                add_node(r[0])
            if cur in ctx.parent:
                cur = ctx.parent[cur]
                continue
            up = _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                             "RETURN p.id, p.name, p.type, p.x, p.y", {"id": cur})
            if not up:
                return
            # first-wins, as build_circle_ctx's parent map
            ctx.parent.setdefault(cur, up[0][0])
            add_node(up[0])
            cur = ctx.parent[cur]

    climb(place_id)
    for r in _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(l:LocationNode) "
                         "WHERE l.type <> 'AssetPoint' "
                         "RETURN l.id, l.name, l.type, l.x, l.y", {"s": place_id}):
        add_node(r)
        ctx.parent.setdefault(r[0], place_id)
    if ids:
        p = {"ids": ids}
        for cid, lid in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                                    "WHERE c.id IN $ids RETURN c.id, l.id", p):
            ctx.located.setdefault(cid, lid)
        for cid, dead, noble, dob, gender, roles in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids "
                      "RETURN c.id, coalesce(c.is_dead, false), c.is_noble, "
                      "c.dob, c.gender, c.roles", p):
            ctx.flags.setdefault(cid, (bool(dead), noble, dob, gender, roles or []))
        for cid, bed in _rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
                                    "WHERE c.id IN $ids RETURN c.id, r.id", p):
            ctx.sleeps.setdefault(cid, bed)
        for cid, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                                    "WHERE c.id IN $ids RETURN c.id, r.id", p):
            ctx.faith.setdefault(cid, rid)
        ctx.titled = {r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                  "WHERE c.id IN $ids RETURN DISTINCT c.id", p)}
        try:
            from db import workplace as _wp
        except ImportError:
            _wp = None
        if _wp is not None:
            ctx.works_at = _wp.bulk_workplaces(conn, ids) or {}
        # THE BEDS' ROOMS IN ONE READ (Towns M1: a city's street of ~250 has
        # beds in ~100 houses, and the climb below paid two point reads for
        # each - most of the context's cost). A room with exactly ONE CONTAINS
        # parent takes it from this bulk read; a node with several keeps the
        # point read's first-wins answer (the climb), so the maps say what
        # build_circle_ctx's would.
        _all_lids = set(ctx.located.values()) | set(ctx.sleeps.values()) | set(ctx.works_at.values())
        _miss = sorted(lid for lid in _all_lids
                       if lid and lid not in ctx.parent)
        if _miss:
            _ups = {}
            for lid, pid_, pname, ptype, px, py in _rows(
                    conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode) WHERE l.id IN $ids "
                          "RETURN l.id, p.id, p.name, p.type, p.x, p.y", {"ids": _miss}):
                _ups.setdefault(lid, []).append((pid_, pname, ptype, px, py))
            for r in _rows(conn, "MATCH (l:LocationNode) WHERE l.id IN $ids "
                                 "RETURN l.id, l.name, l.type, l.x, l.y", {"ids": _miss}):
                add_node(r)
            for lid, ups in _ups.items():
                if len(ups) == 1 and lid not in ctx.parent:
                    ctx.parent[lid] = ups[0][0]
                    add_node(ups[0])
        # a home or a bed outside this place (a visitor, the lord's company):
        # its ancestry by point reads, so the walks answer as the DB would
        # (the bulk read above gives ONE hop for a node outside this place, so "in ctx.parent" is
        # not "ancestry complete": climb until the chain reaches the place or its ancestry)
        _anc = {place_id}
        _cur = place_id
        for _hop in range(8):
            _cur = ctx.parent.get(_cur)
            if not _cur:
                break
            _anc.add(_cur)

        def _chain_ok(lid):
            cur = lid
            for _hop in range(8):
                if cur in _anc:
                    return True
                cur = ctx.parent.get(cur)
                if not cur:
                    return False
            return True

        for lid in sorted(l for l in _all_lids if l):
            if lid not in ctx.loc or not _chain_ok(lid):
                climb(lid)
    row = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time, g.journeys")
    if row:
        d, t, j = row[0]
        ctx.clock = (d, t if t is not None else 480)
        try:
            ctx.journeys = json.loads(j) if j else []
        except (TypeError, ValueError):
            ctx.journeys = []
        for jr in ctx.journeys:
            to = (jr or {}).get("to") if isinstance(jr, dict) else None
            if to and to not in ctx.loc:
                climb(to)
    _pt = (ctx.loc.get(place_id) or (None, None, None))[2]
    if _pt in ("Settlement", "Village"):
        try:
            from db.schedule_model import _town_watch_roster
            _gd = ctx.clock[0] if getattr(ctx, "clock", None) else None
            ctx.town_watch = {place_id: _town_watch_roster(conn, place_id, g_date=_gd, stype=_pt, use_cache=False)}
        except Exception:
            ctx.town_watch = {}
    return ctx


# --- geometry -------------------------------------------------------------------

class _Rect:
    __slots__ = ("x", "z", "hw", "hl", "c", "s")

    def __init__(self, slot):
        # ONE LOT FRAME for v1 and v2 (town-layout fix round L2): w along (cos a, sin a), the
        # door at local (0, -l/2) - world_settlement's door formula, generate_house_interior and
        # the client's building renderer (settlementBuildings.ts Frame(x, z, -angle)). A v2 lot
        # (db/town_plan) is laid in this same frame now; B2's negated angle for it is gone.
        self.x = float(slot["x"])
        self.z = float(slot["z"])
        self.hw = float(slot.get("w") or 0) / 2.0
        self.hl = float(slot.get("l") or 0) / 2.0
        th = math.radians(float(slot.get("angle") or 0.0))
        self.c = math.cos(th)
        self.s = math.sin(th)

    def local(self, px, pz):
        """World -> the lot's own frame (w along u, l along v); the inverse of
        world_settlement's door formula (a rotation by the lot's angle)."""
        dx, dz = px - self.x, pz - self.z
        return dx * self.c + dz * self.s, -dx * self.s + dz * self.c

    def world(self, u, v):
        return self.x + u * self.c - v * self.s, self.z + u * self.s + v * self.c

    def contains(self, px, pz, margin=0.0):
        u, v = self.local(px, pz)
        return abs(u) <= self.hw + margin and abs(v) <= self.hl + margin

    def dist(self, px, pz):
        """Distance from a point to the rect (0 inside)."""
        u, v = self.local(px, pz)
        du = max(0.0, abs(u) - self.hw)
        dv = max(0.0, abs(v) - self.hl)
        return math.hypot(du, dv)

    @property
    def radius(self):
        return math.hypot(self.hw, self.hl)


def _seg_dist(px, pz, x1, z1, x2, z2):
    dx, dz = x2 - x1, z2 - z1
    L2 = dx * dx + dz * dz
    t = 0.0 if L2 <= 1e-9 else max(0.0, min(1.0, ((px - x1) * dx + (pz - z1) * dz) / L2))
    return math.hypot(px - (x1 + dx * t), pz - (z1 + dz * t))


class _Pick:
    """A weighted list of road segments, picked by a 0..1 roll."""

    def __init__(self, segs, weights):
        self.segs = []
        self.cum = []
        tot = 0.0
        for s, w in zip(segs, weights):
            if w > 0:
                tot += w
                self.segs.append(s)
                self.cum.append(tot)
        self.total = tot

    def __bool__(self):
        return bool(self.segs)

    def pick(self, roll):
        i = bisect.bisect_left(self.cum, roll * self.total)
        return self.segs[min(i, len(self.segs) - 1)]


class StreetPlan:
    """Where a town's people stand, read once from its layout (the cached
    tier-3 layout the settlement tier draws: `roads` with their class,
    `buildings` with their rects, the Market lot among them)."""

    FOOT_MARGIN = 0.8      # a pace clear of any wall
    GRID = 24.0            # metres per cell of the footprint index

    def __init__(self, layout):
        layout = layout or {}
        # a VILLAGE's layout is named "Village_<id>" (poi_generator.generate_blob_and_buildings)
        self.village = str(layout.get("name") or "").startswith("Village")
        self._green = None
        # THE CAMP (town-layout B6, db/town_growth.camp): the souls a v2 town has no roof for. The caller
        # sets it per request (the plan is memoised across requests); empty for a v1 place, always.
        self.camp_cids = frozenset()
        self.size = float(layout.get("size") or 100.0)
        self.roads = [r for r in (layout.get("roads") or [])
                      if r.get("type") not in _NOT_A_ROAD
                      and all(isinstance(r.get(k), (int, float)) for k in ("x1", "z1", "x2", "z2"))]
        blds = layout.get("buildings") or []
        self.market = None
        self.rects = []
        self.cookshops = []      # (door x, door z, normal x, normal z, tangent x, tangent z)
        # THE DOOR OF ANY LINKED BUILDING (Living Towns WP-H H2): structure id -> the same
        # six numbers, for the faithful who gather at a house of worship's door. The
        # arithmetic is the cookshop door's, to the digit.
        self.doors = {}
        # A v2 layout (db/town_plan, `version: 2`): its lots carry their street door
        # (door_x/door_z) and a plot state; its water, greens and crossings are its own.
        # Everything a v1 layout reads below is unchanged.
        self.v2 = layout.get("version") == 2
        self._layout = layout if self.v2 else {}
        self._water = None
        self._dry_ways = None     # the bridges' and fords' decks: standing ground over the water
        if self.v2:
            try:
                import shapely
                from shapely.geometry import LineString
                from shapely.ops import unary_union
                from db.town_plan import layout_water, ROAD_HW
                self._water = layout_water(layout)
                if self._water is not None:
                    shapely.prepare(self._water)
                    decks = [LineString([(r["x1"], r["z1"]), (r["x2"], r["z2"])]).buffer(
                                 ROAD_HW.get(r["type"], 3.0), cap_style=2)
                             for r in self.roads if r.get("type") in ("bridge", "ford")]
                    if decks:
                        self._dry_ways = unary_union(decks)
                        shapely.prepare(self._dry_ways)
            except Exception:
                self._water = None
                self._dry_ways = None
        # A v2 layout's cliffs (town_plan round C: ground.patches kind "scarp") are no standing
        # ground either, as its water is not (town-layout fix round C, item H)
        self._scarp = None
        if self.v2:
            try:
                import shapely
                from shapely.geometry import Polygon
                from shapely.ops import unary_union
                sc = []
                for p in ((layout.get("ground") or {}).get("patches") or []):
                    if p.get("kind") == "scarp" and len(p.get("poly") or []) >= 3:
                        g = Polygon(p["poly"])
                        sc.append(g if g.is_valid else g.buffer(0))
                if sc:
                    self._scarp = unary_union(sc)
                    shapely.prepare(self._scarp)
            except Exception:
                self._scarp = None
        # A v2 layout's market place and cathedral close (`greens[]` kind "market" / "close"):
        # civic open ground, never where unhoused households pitch their camp (F3-CROWD).
        self._no_camp = None
        if self.v2:
            try:
                import shapely
                from shapely.geometry import Polygon
                from shapely.ops import unary_union
                nc = []
                for g in (layout.get("greens") or []):
                    if isinstance(g, dict) and g.get("kind") in ("market", "close") \
                            and len(g.get("poly") or []) >= 3:
                        p = Polygon(g["poly"])
                        p = p if p.is_valid else p.buffer(0)
                        if not p.is_empty:
                            nc.append(p)
                if nc:
                    self._no_camp = unary_union(nc)
                    shapely.prepare(self._no_camp)
            except Exception:
                self._no_camp = None
        for slot in blds:
            if not all(isinstance(slot.get(k), (int, float)) for k in ("x", "z", "w", "l")):
                continue
            name = str(slot.get("name") or "")
            state = slot.get("plot_state") if self.v2 else None
            if state == "spare":
                continue  # a plot kept for growth: open ground, no body and no door
            if self.market is None and _MARKET_RE.search(name) and slot.get("shape", "rect") == "rect":
                self.market = _Rect(slot)
                continue  # open ground: the market's proxy is not a body
            r = _Rect(slot)
            self.rects.append(r)
            if state in _NO_DOOR_STATES:
                continue  # a fallen or burnt house: its walls stand in the way, no door
            v2door = None
            if self.v2 and isinstance(slot.get("door_x"), (int, float)) \
                    and isinstance(slot.get("door_z"), (int, float)):
                # its own street door, the normal out of the facade toward the street
                fx, fz = float(slot["door_x"]), float(slot["door_z"])
                u, v = r.local(fx, fz)
                if abs(v) * max(r.hw, 1e-6) >= abs(u) * max(r.hl, 1e-6):
                    a, b = 0.0, (1.0 if v >= 0 else -1.0)      # the door is on an l-end face
                else:
                    a, b = (1.0 if u >= 0 else -1.0), 0.0      # ... on a w-side face
                nx, nz = a * r.c - b * r.s, a * r.s + b * r.c
                v2door = (fx, fz, nx, nz, -nz, nx)
            if _COOKSHOP_RE.search(name):
                if v2door is not None:
                    self.cookshops.append(v2door)
                else:
                    # world_settlement's generic front door: lot-local (0, -l/2)
                    th = math.radians(float(slot.get("angle") or 0.0))
                    hl = float(slot["l"]) / 2.0
                    fx = r.x + hl * math.sin(th)
                    fz = r.z - hl * math.cos(th)
                    self.cookshops.append((fx, fz, math.sin(th), -math.cos(th),
                                           math.cos(th), math.sin(th)))
            if slot.get("structure_id"):
                if v2door is not None:
                    self.doors[slot["structure_id"]] = v2door
                else:
                    th = math.radians(float(slot.get("angle") or 0.0))
                    hl = float(slot["l"]) / 2.0
                    self.doors[slot["structure_id"]] = (
                        r.x + hl * math.sin(th), r.z - hl * math.cos(th),
                        math.sin(th), -math.cos(th), math.cos(th), math.sin(th))
        # A v2 town or city whose charter has no Market building still lays a market place in
        # `greens[]` (kind "market"): use that polygon so market-day crowds, stalls and the fair
        # stand on the square (F3-CROWD).
        if self.v2 and self.market is None:
            self.market = self._layout_market()
        # the footprint index
        self._grid = {}
        for r in self.rects:
            rad = r.radius + self.FOOT_MARGIN
            for gx in range(int((r.x - rad) // self.GRID), int((r.x + rad) // self.GRID) + 1):
                for gz in range(int((r.z - rad) // self.GRID), int((r.z + rad) // self.GRID) + 1):
                    self._grid.setdefault((gx, gz), []).append(r)
        # the middle: the market square, else the median of the buildings
        if self.market is not None:
            self.cx, self.cz = self.market.x, self.market.z
        elif self.rects:
            xs = sorted(r.x for r in self.rects)
            zs = sorted(r.z for r in self.rects)
            self.cx, self.cz = xs[len(xs) // 2], zs[len(zs) // 2]
        else:
            self.cx = self.cz = self.size / 2.0
        bd = sorted(math.hypot(r.x - self.cx, r.z - self.cz) for r in self.rects) or [self.size / 4.0]
        self.core = max(25.0, bd[len(bd) // 2])            # half the houses lie within this
        self.edge = max(self.core * 1.2, bd[int(len(bd) * 0.85)] if len(bd) > 1 else self.size / 3.0)
        # THE MIDDLE a crowd gathers in: a town's houses spread wide (the
        # testbed's city has half its houses beyond 240 m of the market) but
        # its shops and its traffic sit about the square — the first quarter
        # of its Commercial district lies within 50-95 m. A soul about the
        # streets is weighted to within about this radius: a bell round the
        # middle (two in three within it on a uniform street grid), and a thin
        # tail so the odd soul still walks an outer street. Measured on the
        # testbed's city at 10:00 (41 souls about the streets): a hash over
        # every road put about one within 40 m of the square; a middle of 0.3
        # of the core about 12 (the street still looked empty in the stills);
        # 0.2 about 20 within 40 m and 32 within 60 m; 0.15 packed all but
        # four into 60 m. A back lane stays quiet.
        self.mid = max(MID_FLOOR, MID_FRACTION * self.core)
        segs = self.roads
        mids = [math.hypot((s["x1"] + s["x2"]) / 2 - self.cx, (s["z1"] + s["z2"]) / 2 - self.cz) for s in segs]
        lens = [max(0.5, math.hypot(s["x2"] - s["x1"], s["z2"] - s["z1"])) for s in segs]
        cls = [str(s.get("type") or "street") for s in segs]
        if self._scarp is not None and segs:
            try:
                import shapely
                from shapely.geometry import LineString
                off_scarp = [not self._on_scarp(s["x1"], s["z1"])
                             if (s["x1"], s["z1"]) == (s["x2"], s["z2"])
                             else not shapely.intersects(
                                 self._scarp, LineString([(s["x1"], s["z1"]), (s["x2"], s["z2"])]))
                             for s in segs]
                if not any(off_scarp):
                    off_scarp = [True] * len(segs)
            except Exception:
                off_scarp = [True] * len(segs)
        else:
            off_scarp = [True] * len(segs)

        def bell(d, r):
            return math.exp(-(d / r) ** 2) + 0.02 / (1.0 + (d / r) ** 2)

        self.main = _Pick(segs, [ln * _MAIN_WEIGHT.get(c, 0.5) * bell(d, self.mid) if ok else 0.0
                                 for ln, c, d, ok in zip(lens, cls, mids, off_scarp)])
        self.middle = _Pick(segs, [ln * _MAIN_WEIGHT.get(c, 0.5) * bell(d, 0.6 * self.mid) if ok else 0.0
                                   for ln, c, d, ok in zip(lens, cls, mids, off_scarp)])
        # a cookshop near the square sells more dinners than one at the rim
        self.cook_pick = _Pick(list(range(len(self.cookshops))),
                               [0.15 + bell(math.hypot(fx - self.cx, fz - self.cz), 3.0 * self.mid)
                                for fx, fz, *_rest in self.cookshops])
        rim = _Pick(segs, [ln * max(0.0, d - self.core) if (ok and c == "track") else 0.0
                           for ln, c, d, ok in zip(lens, cls, mids, off_scarp)])
        self.rim = rim if rim else _Pick(segs, [ln if (ok and c == "track") else 0.0
                                                for ln, c, ok in zip(lens, cls, off_scarp)])
        bounds = _Pick(segs, [ln if (ok and c in ("street", "arterial", "track")
                                     and abs(d - self.edge) <= 0.25 * self.edge) else 0.0
                              for ln, c, d, ok in zip(lens, cls, mids, off_scarp)])
        self.bounds = bounds if bounds else _Pick(segs, [ln * d if ok else 0.0
                                                         for ln, d, ok in zip(lens, mids, off_scarp)])
        # the streets touching the market: each road cut into pieces of about
        # four metres, the pieces whose middle lies within 6 m of the lot
        pieces = []
        if self.market is not None:
            for s, ln, ok in zip(segs, lens, off_scarp):
                if not ok:
                    continue
                if _seg_dist(self.market.x, self.market.z, s["x1"], s["z1"], s["x2"], s["z2"]) \
                        > self.market.radius + 8.0:
                    continue
                n = max(1, int(math.ceil(ln / 4.0)))
                for i in range(n):
                    a, b = i / n, (i + 1) / n
                    p = {"x1": s["x1"] + (s["x2"] - s["x1"]) * a, "z1": s["z1"] + (s["z2"] - s["z1"]) * a,
                         "x2": s["x1"] + (s["x2"] - s["x1"]) * b, "z2": s["z1"] + (s["z2"] - s["z1"]) * b}
                    if self.market.dist((p["x1"] + p["x2"]) / 2, (p["z1"] + p["z2"]) / 2) <= 6.0:
                        pieces.append(p)
        self.by_market = _Pick(pieces, [1.0] * len(pieces))
        self._graph = None       # the road graph, built on the first procession
        self._routes = {}        # structure id -> the procession's polyline
        self._patrol_layout = layout
        self._patrol_loop = None
        self._castle_loops = {}

    # -- tests -------------------------------------------------------------
    def in_footprint(self, px, pz, margin=None):
        """No standing ground: inside a building's lot (with `margin`), or - a v2 layout - in its
        water off a bridge or ford deck (fix round L6: every standing-point helper - the market,
        a cookshop's or a church's door, the green, the square, a queue, an errand or a procession -
        asks this, so none stands a soul in the river). A v1 layout has no water: unchanged."""
        m = self.FOOT_MARGIN if margin is None else margin
        for r in self._grid.get((int(px // self.GRID), int(pz // self.GRID)), ()):
            if r.contains(px, pz, m):
                return True
        return self._wet(px, pz) or self._on_scarp(px, pz)

    def _on_scarp(self, px, pz):
        """On a v2 layout's scarp (a cliff): no standing ground (fix round C, item H)."""
        if self._scarp is None:
            return False
        import shapely
        return bool(shapely.contains_xy(self._scarp, px, pz))

    def _wet(self, px, pz):
        """In a v2 layout's water and not on a bridge or ford deck."""
        if self._water is None:
            return False
        import shapely
        if not shapely.contains_xy(self._water, px, pz):
            return False
        return not (self._dry_ways is not None and shapely.contains_xy(self._dry_ways, px, pz))

    def on_market(self, px, pz, reach=8.0):
        """On the Market lot, or within `reach` metres of it (its streets)."""
        return self.market is not None and self.market.dist(px, pz) <= reach

    # -- placement ---------------------------------------------------------
    # P2.1d: a share of "About the streets" souls stroll road segments within
    # QUARTER_RADIUS m of their own house door instead of the market-centred
    # `self.main` bell, so side streets carry a few townsfolk while the market
    # remains the busiest quarter (town_crowd_probe C4 >= 0.65).
    QUARTER_SHARE = 0.22
    QUARTER_RADIUS = 30.0

    @staticmethod
    def classify(activity, door_of=None):
        a = activity or ""
        if a in MARKET_ACTS or a in FAIR_GROUND_ACTS:
            return "market"
        if a in PROCESSION_ACTS:
            return "procession"
        if a == _town_fair.ACT_KEEPER or a in CRIER_ACTS or a.endswith(_SQUARE_TAIL):
            return "square"
        if a in PATROL_ACTS:
            return "patrol"
        if a in COOKSHOP_ACTS:
            return "cookshop"
        if a in ERRAND_ACTS:
            return "errand"
        if a in _holy_day.DOOR_ACTS or (a == "At their labours" and isinstance(door_of, str) and bool(door_of)):
            return "door"
        if a in FIELD_ACTS:
            return "fields"
        if a in BOUNDS_ACTS:
            return "bounds"
        return "streets"

    def _home_pick(self, home_id):
        """Road segments clipped to within QUARTER_RADIUS m of `home_id`'s door,
        weighted by clipped length and road class (same class weights as `self.main`).
        Memoised per `home_id` on the plan; None when no road passes within reach."""
        cache = getattr(self, "_home_picks", None)
        if cache is None:
            cache = self._home_picks = {}
        if home_id in cache:
            return cache[home_id]
        door = self.doors.get(home_id)
        if door is None or not self.roads:
            cache[home_id] = None
            return None
        fx, fz = door[0], door[1]
        r2 = self.QUARTER_RADIUS * self.QUARTER_RADIUS
        pieces, weights = [], []
        for s in self.roads:
            x1, z1, x2, z2 = s["x1"], s["z1"], s["x2"], s["z2"]
            dx, dz = x2 - x1, z2 - z1
            L2 = dx * dx + dz * dz
            if L2 <= 1e-9:
                if (x1 - fx) ** 2 + (z1 - fz) ** 2 > r2:
                    continue
                t_lo, t_hi = 0.0, 1.0
            else:
                ex, ez = x1 - fx, z1 - fz
                b = ex * dx + ez * dz
                c = ex * ex + ez * ez - r2
                disc = b * b - L2 * c
                if disc < 0.0:
                    continue
                sq = math.sqrt(disc)
                t_lo = max(0.0, (-b - sq) / L2)
                t_hi = min(1.0, (-b + sq) / L2)
                if t_hi - t_lo <= 1e-6:
                    continue
            cx1, cz1 = x1 + dx * t_lo, z1 + dz * t_lo
            cx2, cz2 = x1 + dx * t_hi, z1 + dz * t_hi
            if self._scarp is not None:
                try:
                    import shapely
                    from shapely.geometry import LineString
                    if (cx1, cz1) == (cx2, cz2):
                        if self._on_scarp(cx1, cz1):
                            continue
                    elif shapely.intersects(self._scarp, LineString([(cx1, cz1), (cx2, cz2)])):
                        continue
                except Exception:
                    pass
            cln = max(0.5, math.hypot(cx2 - cx1, cz2 - cz1))
            cls = str(s.get("type") or "street")
            pieces.append({"x1": cx1, "z1": cz1, "x2": cx2, "z2": cz2, "type": cls})
            weights.append(cln * _MAIN_WEIGHT.get(cls, 0.5))
        pick = _Pick(pieces, weights)
        cache[home_id] = pick if pick else None
        return cache[home_id]

    def _on_seg(self, seg, h, minute, drift):
        t0 = ((h >> 8) % 100) / 100.0
        direction = 1.0 if (h >> 16) & 1 else -1.0
        t = t0 if not drift else min(1.0, max(0.0, t0 + direction * (minute / 60.0) * 0.6))
        x = seg["x1"] + (seg["x2"] - seg["x1"]) * t
        z = seg["z1"] + (seg["z2"] - seg["z1"]) * t
        if self._scarp is not None and self._on_scarp(x, z):
            for step in range(1, 11):
                for sgn in (-1.0, 1.0):
                    alt = t + sgn * step * 0.1
                    if 0.0 <= alt <= 1.0:
                        ax = seg["x1"] + (seg["x2"] - seg["x1"]) * alt
                        az = seg["z1"] + (seg["z2"] - seg["z1"]) * alt
                        if not self._on_scarp(ax, az):
                            return (ax, az)
        return (x, z)

    def _clear_line(self, a, b, margin=None):
        for k in range(5):
            f = k / 4.0
            if self.in_footprint(a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, margin):
                return False
        return True

    def _market_ground(self, key, minute, drift):
        m = self.market
        iu, iv = max(0.5, m.hw - 1.5), max(0.5, m.hl - 1.5)
        for attempt in range(6):
            h = _h(f"{key}|mkt|{attempt}")
            u = ((h % 1000) / 1000.0 * 2 - 1) * iu
            v = (((h >> 10) % 1000) / 1000.0 * 2 - 1) * iv
            a = m.world(u, v)
            if self.in_footprint(*a):
                continue
            # a short stroll across the square within the hour
            ang = ((h >> 20) % 628) / 100.0
            du, dv = 3.0 * math.cos(ang), 3.0 * math.sin(ang)
            u2 = max(-iu, min(iu, u + du))
            v2 = max(-iv, min(iv, v + dv))
            b = m.world(u2, v2)
            if not drift or not self._clear_line(a, b):
                return a
            f = minute / 60.0
            return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
        return None

    def _cookshop_door(self, key, minute, drift):
        for attempt in range(4):
            h = _h(f"{key}|cook|{attempt}")
            fx, fz, nx, nz, tx, tz = self.cookshops[self.cook_pick.pick((h % 100_000) / 100_000.0)]
            d = 1.5 + ((h >> 8) % 100) / 100.0 * 1.6
            s = (((h >> 16) % 100) / 100.0 - 0.5) * 3.6
            a = (fx + nx * d + tx * s, fz + nz * d + tz * s)
            if self.in_footprint(a[0], a[1], 0.6):
                continue
            if not drift:
                return a
            sway = (((h >> 24) % 100) / 100.0 - 0.5) * 1.6 * (minute / 60.0)
            b = (a[0] + tx * sway, a[1] + tz * sway)
            return b if not self.in_footprint(b[0], b[1], 0.6) else a
        return None

    def _door_stand(self, door, key, minute, drift):
        """A spot 1.5 to 4.5 m out from a building's front door along its normal, spread along
        its frontage: the faithful waiting for the office, or talking after it."""
        fx, fz, nx, nz, tx, tz = door
        for attempt in range(4):
            h = _h(f"{key}|door|{attempt}")
            d = 1.5 + ((h >> 8) % 100) / 100.0 * 3.0
            s = (((h >> 16) % 100) / 100.0 - 0.5) * 3.6
            a = (fx + nx * d + tx * s, fz + nz * d + tz * s)
            if self.in_footprint(a[0], a[1], 0.6):
                continue
            if not drift:
                return a
            sway = (((h >> 24) % 100) / 100.0 - 0.5) * 1.6 * (minute / 60.0)
            b = (a[0] + tx * sway, a[1] + tz * sway)
            return b if not self.in_footprint(b[0], b[1], 0.6) else a
        return None

    # -- the square and the procession (Living Towns, db/town_fair.py) -----------
    def square_centre(self):
        """The middle of the square: the Market lot's centre; a village's, its green; else the
        town's middle."""
        if self.market is not None:
            return self.market.x, self.market.z
        if self.village:
            g = self.green()
            return g[0], g[1]
        return self.cx, self.cz

    # -- the village green (db/village_life.py) -----------------------------
    def _clearance(self, px, pz):
        """Metres from a point to the nearest building lot (0 inside one), looking three cells out.
        A v2 layout's water is no standing ground: 0 in it, and the distance to its bank counts
        like a lot's (fix round L6: a bankside green no longer reaches into the river)."""
        best = 1e9
        if self._water is not None:
            import shapely
            if shapely.contains_xy(self._water, px, pz):
                return 0.0
            best = float(shapely.distance(self._water, shapely.points(px, pz)))
        if self._scarp is not None:
            import shapely
            if shapely.contains_xy(self._scarp, px, pz):
                return 0.0
            best = min(best, float(shapely.distance(self._scarp, shapely.points(px, pz))))
        if self._no_camp is not None:
            import shapely
            if shapely.contains_xy(self._no_camp, px, pz):
                return 0.0
            best = min(best, float(shapely.distance(self._no_camp, shapely.points(px, pz))))
        gx, gz = int(px // self.GRID), int(pz // self.GRID)
        for ix in range(gx - 1, gx + 2):
            for iz in range(gz - 1, gz + 2):
                for r in self._grid.get((ix, iz), ()):
                    d = r.dist(px, pz)
                    if d < best:
                        best = d
        return best

    def green(self):
        """(x, z, radius) of the village's GREEN (or, in a v2 town or city with none, the open
        ground outside its market place and close where unhoused households camp): the open ground
        nearest the middle of its houses with room to stand on (GREEN_CLEAR_WANT metres clear of
        every lot, or the clearest ground near the middle when none has that). A pure function of
        the layout - the same on every surface and restart, stored nowhere. Memoised."""
        if self._green is None and self.v2:
            self._green = self._layout_green()
        if self._green is None:
            reach = max(24.0, 0.9 * self.core)
            if self._no_camp is not None:
                x0, z0, x1, z1 = self._no_camp.bounds
                r_nc = max(math.hypot(bx - self.cx, bz - self.cz)
                           for bx in (x0, x1) for bz in (z0, z1))
                reach = max(reach, r_nc + 24.0)
            best, best_score = None, -1e18

            def _scan(lo, hi, step):
                nonlocal best, best_score
                n = int(hi // step)
                for ix in range(-n, n + 1):
                    for iz in range(-n, n + 1):
                        px = self.cx + ix * step
                        pz = self.cz + iz * step
                        d = math.hypot(px - self.cx, pz - self.cz)
                        if d <= lo or d > hi or not (0.0 <= px <= self.size and 0.0 <= pz <= self.size):
                            continue
                        clear = self._clearance(px, pz)
                        if self._no_camp is not None and clear <= 0.0:
                            continue
                        # clear ground first (up to what a green wants), then nearness to the middle
                        score = min(clear, GREEN_CLEAR_WANT) * 6.0 - d
                        if score > best_score:
                            best, best_score = (px, pz, clear), score

            _scan(-1.0, reach, GREEN_SEARCH_STEP)
            if self._no_camp is not None and (best is None or best[2] < 3.3):
                reach2 = max(reach, self.edge, self.size * 0.75)
                _scan(reach, reach2, max(GREEN_SEARCH_STEP, reach2 / 60.0))
            if self._no_camp is not None and best is None:
                _scan(-1.0, self.size, 2.0)
            if best is None:
                best = (self.cx, self.cz, 0.0)
            gr = max(2.5, min(GREEN_MAX_RADIUS, best[2] - 0.8)) if best[2] > 0 else 2.5
            if self._no_camp is not None and 0.0 < best[2] < gr + 0.2:
                gr = min(best[2] * 0.8, max(0.1, best[2] - 0.2))
            self._green = (float(best[0]), float(best[1]), float(gr))
        return self._green

    def _layout_green(self):
        """(x, z, radius) of a v2 layout's own green (`greens[]`, kind "green" or untagged;
        db/town_plan lays one in every village): the point deepest inside it, the radius what it
        holds clear (within GREEN_MAX_RADIUS), shrunk off any lot. None when the layout has none."""
        greens = [g for g in (self._layout.get("greens") or [])
                  if isinstance(g, dict) and (g.get("kind") or "green") == "green"
                  and len(g.get("poly") or []) >= 3]
        if not greens:
            return None
        try:
            from shapely.geometry import Polygon
            from shapely.ops import polylabel
            poly = max((Polygon(g["poly"]) for g in greens), key=lambda p: p.area)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty:
                return None
            if poly.geom_type != "Polygon":
                poly = max(poly.geoms, key=lambda p: p.area)
            c = polylabel(poly, tolerance=0.5)
            clear = min(poly.exterior.distance(c), self._clearance(c.x, c.y))
        except Exception:
            return None
        gr = max(2.5, min(GREEN_MAX_RADIUS, clear - 0.8)) if clear > 0 else 2.5
        return (float(c.x), float(c.y), float(gr))

    def _layout_market(self):
        """_Rect of a v2 layout's market place (`greens[]`, kind "market"; db/town_plan lays one in
        every town and city even when the charter has no Market building), or None."""
        mkts = [g for g in (self._layout.get("greens") or [])
                if isinstance(g, dict) and g.get("kind") == "market" and len(g.get("poly") or []) >= 3]
        if not mkts:
            return None
        try:
            from shapely.geometry import Polygon
            poly = max((Polygon(g["poly"]) for g in mkts), key=lambda p: p.area)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if poly.is_empty:
                return None
            if poly.geom_type != "Polygon":
                poly = max(poly.geoms, key=lambda p: p.area)
            rect = poly.minimum_rotated_rectangle
            if rect.geom_type != "Polygon" or rect.area <= 0:
                return None
            pts = list(rect.exterior.coords)[:-1]
            if len(pts) != 4:
                return None
            cx = (pts[0][0] + pts[2][0]) / 2.0
            cz = (pts[0][1] + pts[2][1]) / 2.0
            dx1, dz1 = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
            dx2, dz2 = pts[2][0] - pts[1][0], pts[2][1] - pts[1][1]
            l1, l2 = math.hypot(dx1, dz1), math.hypot(dx2, dz2)
            if l1 < 1e-6 or l2 < 1e-6:
                return None
            if l1 >= l2:
                w, l, ang = l1, l2, math.degrees(math.atan2(dz1, dx1))
            else:
                w, l, ang = l2, l1, math.degrees(math.atan2(dz2, dx2))
            return _Rect({"x": cx, "z": cz, "w": w, "l": l, "angle": ang})
        except Exception:
            return None

    def _green_ground(self, key, activity, minute, drift):
        """A spot on the green for `activity`: the manor court's reeve at its middle, its parties in
        an arc before him, its watchers about; everyone else within the green's radius (the
        children range the whole of it, drifting with the minute). Never inside a footprint."""
        gx, gz, gr = self.green()
        if activity == _village_life.ACT_COURT_REEVE:
            return gx, gz
        for attempt in range(6):
            h = _h(f"{key}|green|{attempt}")
            ang = (h % 628) / 100.0
            u = ((h >> 10) % 1000) / 1000.0
            if activity == _village_life.ACT_COURT_PARTY:
                r = min(gr, 2.6 + 0.8 * u)
                ang = math.pi / 2 + ((h % 1000) / 1000.0 - 0.5) * 1.6    # the arc before him
            elif activity == _village_life.ACT_COURT_WATCH:
                r = min(gr, 4.0 + 3.5 * u)
            elif activity == _village_life.ACT_PLAY:
                r = gr * math.sqrt(u)
                if drift:
                    ang += (minute / 60.0) * 1.7
            elif activity == _town_fair.ACT_KEEPER:
                r = min(gr, 3.5)
            elif str(activity or "").endswith(_SQUARE_TAIL):
                r = min(gr, 1.6) * math.sqrt(u)          # a performer plays at the green's middle
            else:
                r = gr * (0.15 + 0.85 * math.sqrt(u))
            a = (gx + r * math.cos(ang), gz + r * math.sin(ang))
            if not self.in_footprint(*a, 0.3):
                return a
        return gx, gz

    def _square_spot(self, key, radius):
        """A spot within `radius` metres of the square's centre, never inside a building's footprint
        (the Market lot is open ground)."""
        cx, cz = self.square_centre()
        for attempt in range(6):
            h = _h(f"{key}|sq|{attempt}")
            ang = (h % 628) / 100.0
            r = radius * (0.35 + 0.65 * ((h >> 10) % 100) / 100.0)
            a = (cx + r * math.cos(ang), cz + r * math.sin(ang))
            if not self.in_footprint(*a):
                return a
        return None

    def _road_graph(self):
        """(points, adjacency) of the town's roads, endpoints snapped to a metre. Built once."""
        if self._graph is None:
            idx, pts, adj = {}, [], []

            def node(x, z):
                k = (round(x), round(z))
                i = idx.get(k)
                if i is None:
                    i = idx[k] = len(pts)
                    pts.append((x, z))
                    adj.append([])
                return i

            for s in self.roads:
                a, b = node(s["x1"], s["z1"]), node(s["x2"], s["z2"])
                if a != b:
                    d = math.hypot(pts[a][0] - pts[b][0], pts[a][1] - pts[b][1])
                    adj[a].append((b, d))
                    adj[b].append((a, d))
            self._graph = (pts, adj)
        return self._graph

    def _nearest_node(self, x, z):
        pts, _adj = self._road_graph()
        best, bd = None, 1e18
        for i, (px, pz) in enumerate(pts):
            d = (px - x) ** 2 + (pz - z) ** 2
            if d < bd:
                best, bd = i, d
        if (self._water is None and self._scarp is None) or best is None:
            return best
        # A v2 layout: never snap a door or a spot to a road node ACROSS the water or a cliff
        # (fix round L6 / F3-CROWD: an errand walker jumped a narrow river or a scarp). The
        # nearest node whose straight step from the point stays clear of both (a bridge or ford
        # deck is dry); the plain nearest when none is.
        import shapely
        from shapely.geometry import LineString
        wet = None
        if self._water is not None:
            wet = getattr(self, "_wet_geom", None)
            if wet is None:
                wet = self._water.buffer(-0.3)
                if self._dry_ways is not None:
                    wet = wet.difference(self._dry_ways)
                shapely.prepare(wet)
                self._wet_geom = wet
            if wet.is_empty:
                wet = None
        scarp = self._scarp if (self._scarp is not None and not self._scarp.is_empty) else None
        if wet is None and scarp is None:
            return best
        order = sorted(range(len(pts)), key=lambda i: ((pts[i][0] - x) ** 2 + (pts[i][1] - z) ** 2, i))
        for i in order[:40]:
            px, pz = pts[i]
            if (px, pz) == (x, z):
                return i
            seg = LineString([(x, z), (px, pz)])
            if (wet is None or not shapely.intersects(wet, seg)) \
                    and (scarp is None or not shapely.intersects(scarp, seg)):
                return i
        return best

    def _road_route(self, start, end):
        """The polyline [start, road nodes..., end] along the roads between two points; None when
        the town has no roads."""
        pts, adj = self._road_graph()
        if not pts:
            return None
        a, b = self._nearest_node(*start), self._nearest_node(*end)
        dist = {a: 0.0}
        prev = {}
        heap = [(0.0, a)]
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, 1e18):
                continue
            if u == b:
                break
            for v, w in adj[u]:
                nd = d + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(heap, (nd, v))
        if b not in dist:
            return None
        path = [b]
        while path[-1] != a:
            path.append(prev[path[-1]])
        path.reverse()
        return [start] + [pts[i] for i in path] + [end]

    def procession_route(self, door_of):
        """The polyline [(x, z)...] a feast's procession walks: out of the door of the house of
        worship `door_of` (a linked structure's id), along the roads, to the edge of the square.
        None when the house is not on this layout (the caller falls back to the middle). Memoised."""
        if door_of in self._routes:
            return self._routes[door_of]
        route = None
        door = self.doors.get(door_of)
        if door is not None:
            fx, fz, nx, nz, _tx, _tz = door
            route = self._road_route((fx + nx * 2.5, fz + nz * 2.5), self.square_centre())
        self._routes[door_of] = route
        return route

    def errand_route(self, home_id, dest_id):
        """The road route of an errand: from the door of the soul's own house to the door of the
        structure `dest_id` (None: the square's, or a village's green, middle). None when either
        door is not on this layout (the caller falls back to the old street). Memoised."""
        key = ("errand", home_id, dest_id)
        if key in self._routes:
            return self._routes[key]
        route = None
        hd = self.doors.get(home_id)
        dd = self.doors.get(dest_id) if dest_id else None
        if hd is not None and (dd is not None or not dest_id):
            start = (hd[0] + hd[2] * 2.5, hd[1] + hd[3] * 2.5)
            end = (dd[0] + dd[2] * 2.5, dd[1] + dd[3] * 2.5) if dd is not None else self.square_centre()
            route = self._road_route(start, end)
        self._routes[key] = route
        return route

    def _queue_stand(self, door, key):
        """A place in the line out from a building's door: close along its normal, a little off its
        middle, so the souls waiting there make a queue and not a ring."""
        fx, fz, nx, nz, tx, tz = door
        for attempt in range(4):
            h = _h(f"{key}|queue|{attempt}")
            d = 1.5 + ((h >> 8) % 100) / 100.0 * 3.6
            sd = (((h >> 16) % 100) / 100.0 - 0.5) * 0.9
            a = (fx + nx * d + tx * sd, fz + nz * d + tz * sd)
            if not self.in_footprint(a[0], a[1], 0.6):
                return a
        return None

    def _errand_point(self, cid, minute, door_of, key):
        """(x, z) of a soul on her errand `minute` minutes into the hour: out along the road route
        to the destination, in the queue at its door, back along the route; None when the schedule's
        pair is not usable here (the caller falls back to the street)."""
        ph = errand_phase(cid, minute)
        if ph is None or not isinstance(door_of, (tuple, list)) or len(door_of) != 2:
            return None
        home_id, dest_id = door_of
        route = self.errand_route(home_id, dest_id)
        if not route:
            return None
        state, f = ph
        if state == "at":
            if dest_id:
                return self._queue_stand(self.doors[dest_id], key)
            if self.village:
                return self._green_ground(key, "", minute, False)
            return self._square_spot(f"{key}|well", 4.0)
        t = f if state == "out" else 1.0 - f
        pt = self._along(route, t)
        if self.in_footprint(*pt):
            # a corner of a lot on the way: a step along the route that is clear, else the street
            for dt in (0.015, -0.015, 0.03, -0.03, 0.06, -0.06):
                q = self._along(route, t + dt)
                if not self.in_footprint(*q):
                    return q
            return None
        return pt

    @staticmethod
    def _along(route, t):
        """The point at the fraction `t` (0..1) of a polyline's length."""
        segs = []
        total = 0.0
        for (x1, z1), (x2, z2) in zip(route, route[1:]):
            ln = math.hypot(x2 - x1, z2 - z1)
            if ln > 1e-9:
                segs.append((total, ln, x1, z1, x2, z2))
                total += ln
        if not segs:
            return route[0]
        want = max(0.0, min(1.0, t)) * total
        for start, ln, x1, z1, x2, z2 in segs:
            if want <= start + ln:
                f = (want - start) / ln
                return x1 + (x2 - x1) * f, z1 + (z2 - z1) * f
        last = segs[-1]
        return last[4], last[5]

    def _procession_point(self, door_of, key, minute, leading=False, funeral_t=None):
        """Where one of the faithful walks `minute` minutes into the procession's hour: along the
        road route from the church door to the square, the column spread behind its head (the
        priest leads), never inside a footprint (a short step off the road is tried, then the road).
        None when the church has no route here."""
        route = self.procession_route(door_of) if door_of else None
        if not route:
            return None
        h = _h(key + "|proc")
        behind = 0.0 if leading else PROCESSION_SPREAD * ((h % 1000) / 1000.0)
        t = (float(funeral_t) - behind) if funeral_t is not None else (PROCESSION_PACE * (max(0, min(59, minute)) / 60.0) - behind)
        x, z = self._along(route, t)
        side = (((h >> 10) % 100) / 100.0 - 0.5) * 2.4
        ahead = self._along(route, t + 0.02)
        dx, dz = ahead[0] - x, ahead[1] - z
        ln = math.hypot(dx, dz)
        if ln > 1e-6 and not leading:
            p = (x - dz / ln * side, z + dx / ln * side)
            if not self.in_footprint(*p):
                return p
        return (x, z)

    def _slot_door_pt(self, slot):
        sid = slot.get("structure_id")
        if sid and sid in self.doors:
            fx, fz, nx, nz, _tx, _tz = self.doors[sid]
            return fx + nx * 2.5, fz + nz * 2.5
        if all(isinstance(slot.get(k), (int, float)) for k in ("x", "z", "w", "l")):
            r = _Rect(slot)
            if self.v2 and isinstance(slot.get("door_x"), (int, float)) \
                    and isinstance(slot.get("door_z"), (int, float)):
                fx, fz = float(slot["door_x"]), float(slot["door_z"])
                u, v = r.local(fx, fz)
                if abs(v) * max(r.hw, 1e-6) >= abs(u) * max(r.hl, 1e-6):
                    a, b = 0.0, (1.0 if v >= 0 else -1.0)
                else:
                    a, b = (1.0 if u >= 0 else -1.0), 0.0
                nx, nz = a * r.c - b * r.s, a * r.s + b * r.c
                return fx + nx * 2.5, fz + nz * 2.5
            th = math.radians(float(slot.get("angle") or 0.0))
            hl = float(slot["l"]) / 2.0
            nx, nz = math.sin(th), -math.cos(th)
            return r.x + hl * nx + nx * 2.5, r.z + hl * nz + nz * 2.5
        if isinstance(slot.get("x"), (int, float)) and isinstance(slot.get("z"), (int, float)):
            return float(slot["x"]), float(slot["z"])
        return None

    def _ensure_patrol_loop(self):
        if self._patrol_loop is not None:
            return self._patrol_loop
        lay = self._patrol_layout or {}
        blds = lay.get("buildings") or []
        watch_re = re.compile(r"watchtower|barracks|guardhouse|gatehouse|armou?ry|gaol|prison", re.I)
        civic_re = re.compile(r"town\s*hall|city\s*hall|guildhall", re.I)
        church_re = re.compile(r"church|cathedral|chapel|abbey|priory|shrine|temple", re.I)
        watch_pts, civic_pts, church_pts = [], [], []
        for slot in blds:
            if not isinstance(slot, dict):
                continue
            if self.v2 and slot.get("plot_state") in _NO_DOOR_STATES:
                continue
            txt = f"{slot.get('name') or ''} {slot.get('charter_subcategory') or ''}"
            pt = self._slot_door_pt(slot)
            if pt is None:
                continue
            if watch_re.search(txt):
                watch_pts.append(pt)
            elif civic_re.search(txt):
                civic_pts.append(pt)
            elif church_re.search(txt):
                church_pts.append(pt)
        gate_pts = []
        for g in ((lay.get("walls") or {}).get("gates") or []):
            if isinstance(g, dict) and isinstance(g.get("x"), (int, float)) and isinstance(g.get("z"), (int, float)):
                gate_pts.append((float(g["x"]), float(g["z"])))
        if not gate_pts and self.roads:
            deg, coords = {}, {}
            mains = [r for r in self.roads if r.get("type") in ("kings_road", "arterial")]
            for r in mains:
                for px, pz in ((r["x1"], r["z1"]), (r["x2"], r["z2"])):
                    k = (round(px, 1), round(pz, 1))
                    deg[k] = deg.get(k, 0) + 1
                    coords.setdefault(k, (float(px), float(pz)))
            lo_r, hi_r = max(25.0, self.mid * 0.8), max(self.edge * 1.15, 70.0)
            ends = [coords[k] for k, d in deg.items()
                    if d == 1 and lo_r <= math.hypot(coords[k][0] - self.cx, coords[k][1] - self.cz) <= hi_r]
            ends.sort(key=lambda p: -math.hypot(p[0] - self.cx, p[1] - self.cz))
            for p in ends:
                if len(gate_pts) >= 2:
                    break
                if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= 30.0 ** 2 for q in gate_pts):
                    gate_pts.append(p)
        stops = []
        for p in watch_pts + gate_pts + [self.square_centre()] + civic_pts:
            if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= 15.0 ** 2 for q in stops):
                stops.append(p)
        if len(stops) < 3:
            for p in church_pts:
                if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= 15.0 ** 2 for q in stops):
                    stops.append(p)
                if len(stops) >= 4:
                    break
        if len(stops) < 2 and self.main:
            for s in (self.main.segs[0], self.main.segs[-1]):
                p = (float(s["x1"]), float(s["z1"]))
                if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 >= 15.0 ** 2 for q in stops):
                    stops.append(p)
        stops.sort(key=lambda p: (math.atan2(p[1] - self.cz, p[0] - self.cx), p[0], p[1]))
        loop_pts = []
        if len(stops) >= 2:
            for i in range(len(stops)):
                seg = self._road_route(stops[i], stops[(i + 1) % len(stops)])
                if not seg:
                    continue
                for p in seg:
                    if not loop_pts or math.hypot(p[0] - loop_pts[-1][0], p[1] - loop_pts[-1][1]) > 1e-3:
                        loop_pts.append(p)
            if len(loop_pts) >= 2 and math.hypot(loop_pts[0][0] - loop_pts[-1][0], loop_pts[0][1] - loop_pts[-1][1]) > 1e-3:
                loop_pts.append(loop_pts[0])
        cum = [0.0]
        for (x1, z1), (x2, z2) in zip(loop_pts, loop_pts[1:]):
            cum.append(cum[-1] + math.hypot(x2 - x1, z2 - z1))
        self._patrol_loop = (loop_pts, cum, cum[-1])
        return self._patrol_loop

    def _walk_loop(self, loop_pts, cum, total_len, cid, abs_min, seed_tag, home_of=None):
        if len(loop_pts) < 2 or total_len < 1.0:
            return None
        h = _h(f"{cid}|{seed_tag}")
        if home_of and home_of in self.doors:
            hx, hz = self.doors[home_of][0], self.doors[home_of][1]
            best_i = min(range(len(loop_pts)),
                         key=lambda i: (loop_pts[i][0] - hx) ** 2 + (loop_pts[i][1] - hz) ** 2)
            phase_s = cum[best_i] + ((h % 100) / 100.0) * min(30.0, total_len * 0.15)
        else:
            phase_s = ((h % 1000) / 1000.0) * total_len
        direction = -1.0 if ((h >> 10) & 1) else 1.0
        s0 = (phase_s + direction * float(abs_min) * PATROL_PACE_MPM) % total_len

        def _at(dist_s):
            ds = dist_s % total_len
            idx = max(0, min(len(loop_pts) - 2, bisect.bisect_right(cum, ds) - 1))
            seg_len = max(1e-6, cum[idx + 1] - cum[idx])
            f = max(0.0, min(1.0, (ds - cum[idx]) / seg_len))
            ax, az = loop_pts[idx]
            bx, bz = loop_pts[idx + 1]
            return ax + (bx - ax) * f, az + (bz - az) * f

        pt = _at(s0)
        if not self.in_footprint(*pt):
            return pt
        for delta in (2.0, -2.0, 4.0, -4.0, 8.0, -8.0, 14.0, -14.0):
            q = _at(s0 + delta)
            if not self.in_footprint(*q):
                return q
        return None

    def _patrol_point(self, cid, abs_min, home_of=None):
        loop_pts, cum, total_len = self._ensure_patrol_loop()
        return self._walk_loop(loop_pts, cum, total_len, cid, abs_min, "patrol", home_of=home_of)

    def _castle_patrol_loop(self, post):
        key = post if post in ("gatehouse", "wall_walk", "bailey") else "bailey"
        if key in self._castle_loops:
            return self._castle_loops[key]
        blds = (self._patrol_layout or {}).get("buildings") or []
        def _match(pat):
            rx = re.compile(pat, re.I)
            return [p for s in blds if isinstance(s, dict) and rx.search(f"{s.get('name') or ''} {s.get('charter_subcategory') or ''}") and (p := self._slot_door_pt(s))]
        if key == "gatehouse":
            gp = (_match(r"gatehouse|outer\s*gate|\bgate\b") or [(self.cx, max(6.0, self.size * 0.22))])[0]
            pts = [(gp[0] - 5.0, gp[1]), (gp[0] + 5.0, gp[1]), (gp[0] - 5.0, gp[1])]
        elif key == "wall_walk" and len(wp := _match(r"wall|curtain|tower|drum|gatehouse|bastion")) >= 3:
            wp.sort(key=lambda p: (math.atan2(p[1] - self.cz, p[0] - self.cx), p[0], p[1]))
            pts = wp + [wp[0]]
        else:
            r = min(self.size * 0.36, max(20.0, self.core * 0.85)) if key == "wall_walk" else min(self.size * 0.28, max(14.0, self.core * 0.6))
            pts = [(self.cx + r * math.cos(i * math.pi / 4.0), self.cz + r * math.sin(i * math.pi / 4.0)) for i in range(9)]
        cum = [0.0]
        for (x1, z1), (x2, z2) in zip(pts, pts[1:]):
            cum.append(cum[-1] + math.hypot(x2 - x1, z2 - z1))
        self._castle_loops[key] = (pts, cum, cum[-1])
        return self._castle_loops[key]

    def _castle_patrol_point(self, cid, post, abs_min):
        loop_pts, cum, total_len = self._castle_patrol_loop(post)
        return self._walk_loop(loop_pts, cum, total_len, cid, abs_min, f"cpatrol|{post}")

    def place(self, cid, activity, hour, minute, key=None, drift=True, door_of=None, home_of=None,
              day_ordinal=0, post=None):
        """(x, z) for a soul doing `activity` this hour: deterministic for
        (soul, hour, what they are doing) — `key` stands for the hour when the
        caller pins the spot to something else (a seat taken at a moment) —
        drifting with the minute unless `drift` is off."""
        if self.v2 and cid in self.camp_cids:
            # a household with no roof camps on the green, not strolling the streets (town_growth.camp):
            # a spot of the soul's own all day, within the green's reach
            pt = self._green_ground(f"{cid}|camp", "", minute, False)
            return float(pt[0]), float(pt[1])
        kind = self.classify(activity, door_of=door_of)
        # A VILLAGE keeps all of this on its green (db/village_life.py)
        was_square = kind == "square"
        if self.village and (activity in VILLAGE_GREEN_ACTS or was_square) \
                and not (kind == "procession"):
            kind = "green"
        _total_min = int(hour) * 60 + int(minute or 0)
        _abs_min = int(day_ordinal or 0) * 1440 + _total_min
        _span = 30 if kind == "patrol" else 90
        _ek = f"e{_soul_epoch(cid, _total_min, _span)}" if key is None else key
        k = f"{cid}|{_ek}|{kind}"
        if was_square and kind == "green":
            k = f"{cid}|square"          # a performer holds one spot all day, as in a town's square
        h = _h(k)
        roll = (h % 100_000) / 100_000.0
        pt = None
        pick = None
        if kind == "green":
            pt = self._green_ground(k, activity, minute, drift)
        elif kind == "market":
            if self.market is not None:
                if (h >> 5) % 10 < 7 or not self.by_market:
                    pt = self._market_ground(k, minute, drift)
                if pt is None and self.by_market:
                    pick = self.by_market
            else:
                pick = self.middle   # a village keeps its market by the green: the middle
        elif kind == "cookshop":
            if self.cookshops:
                pt = self._cookshop_door(k, minute, drift)
            if pt is None:
                pick = self.middle
        elif kind == "door":
            # the door of the house named by the schedule (`door_of`); unknown or missing:
            # the middle, as the cookshop's own fallback (yard workers stay by their own
            # doorstep on narrow lanes and never fall back to the central market square)
            if door_of is not None and door_of in self.doors:
                pt = self._door_stand(self.doors[door_of], k, minute, drift)
                if pt is None and activity == "At their labours":
                    fx, fz, nx, nz, _tx, _tz = self.doors[door_of]
                    pt = (fx + nx * 0.9, fz + nz * 0.9)
            if pt is None:
                if activity == "At their labours":
                    pick = (self._home_pick(home_of)
                            if (home_of and home_of in self.doors) else self.main)
                else:
                    pick = self.middle
        elif kind == "errand":
            # on the road between her own door and the structure she is bound for, a pure
            # function of the clock (errand_phase); an unusable pair: the street, as before
            pt = self._errand_point(cid, minute, door_of, k)
            if pt is None:
                pick = self.main
        elif kind == "procession":
            # the road route from the house of worship to the square, walked through the hour
            pt = self._procession_point(door_of, k, minute,
                                        leading=(activity == _town_fair.ACT_LEADING))
            if pt is None:
                pick = self.middle
        elif kind == "square":
            # a performer holds the middle of the square, the contest-keeper a place at its edge
            # (a stable spot all day: the key is the soul's, not the hour's)
            pt = self._square_spot(f"{cid}|square",
                                   5.0 if activity == _town_fair.ACT_KEEPER else 2.0)
            if pt is None:
                pick = self.middle
        elif kind == "fields":
            pick = self.rim
        elif kind == "patrol":
            if post in ("gatehouse", "wall_walk", "bailey") or (self._patrol_layout or {}).get("kind") == "castle_grounds":
                pt = self._castle_patrol_point(cid, post or "bailey", _abs_min)
            else:
                pt = self._patrol_point(cid, _abs_min, home_of=home_of)
            if pt is None:
                pick = self.main
        elif kind == "bounds":
            pick = self.bounds
        else:
            if (home_of and home_of in self.doors
                    and (_h(f"{cid}|quarter|{_ek}") % 1000) / 1000.0
                    < self.QUARTER_SHARE):
                pick = self._home_pick(home_of)
            if not pick:
                pick = self.main
        if pt is None:
            if not pick:
                pick = self.main
            if pick:
                pt = self._on_seg(pick.pick(roll), _h(k + "|seg"), minute, drift)
        if pt is None:
            pt = (self.size / 2 + (h % 20) - 10, self.size / 2 + ((h >> 5) % 20) - 10)
        return float(pt[0]), float(pt[1])


def castle_patrol_point(layout, cid, post, abs_min):
    """Exterior `(x, z)` along a Fortification's `gatehouse` / `wall_walk` / `bailey` patrol loop."""
    lay = layout or {}
    return plan_for(str(lay.get("name") or "castle"), lay)._castle_patrol_point(cid, post or "bailey", abs_min)


def funeral_procession_spots(conn, settlement_id, layout, now_abs):
    """Walk mourners + priest + sexton along `StreetPlan.procession_route` during the
    30-min pre/post funeral window (OI-1094). Returns `[{cid, role, activity, door_of, x, z, phase}]`."""
    from db import graves as _graves
    cast = _graves.procession_cast(conn, settlement_id, int(now_abs or 0))
    if not cast or not cast.get("members"):
        return []
    plan = plan_for(settlement_id, layout)
    church_id, phase = cast["church_id"], cast["phase"]
    prog = float(cast.get("progress") or 0.0)
    ft = (1.0 - prog) if phase == "pre" else prog
    day_min = int(now_abs) % 1440
    hour, minute = day_min // 60, day_min % 60
    leaders = set(cast.get("leaders") or ())
    out = []
    for cid in cast["members"]:
        role = "priest" if cid == cast.get("priest") else ("sexton" if cid == cast.get("sexton") else "mourner")
        pt = plan._procession_point(church_id, f"{cid}|funeral|{phase}", minute, leading=(cid in leaders), funeral_t=ft)
        if pt is None:
            pt = plan.place(cid, ACT_FUNERAL_PROCESSION, hour, minute, door_of=church_id)
        out.append({"cid": cid, "role": role, "activity": ACT_FUNERAL_PROCESSION, "door_of": church_id,
                    "x": round(float(pt[0]), 2), "z": round(float(pt[1]), 2), "phase": phase})
    return out


_PLAN_CACHE = {}


def plan_for(place_id, layout):
    """The StreetPlan of a place's layout, memoized while the layout is the
    same one (its seed and its counts). The count of slots LINKED to a structure is in the key
    (WP-H review): a town raised, or a lot materialised, after the first ask changes `doors`
    without changing the slot count, and a stale plan sent the faithful to the middle."""
    _blds = (layout or {}).get("buildings") or []
    sig = (place_id, (layout or {}).get("seed"), len((layout or {}).get("roads") or []),
           len(_blds), (layout or {}).get("size"),
           sum(1 for b in _blds if isinstance(b, dict) and b.get("structure_id")),
           # a v2 plot that changed state (db/town_plots) changes the bodies and the doors
           hash(tuple(b.get("plot_state") for b in _blds if isinstance(b, dict))))
    plan = _PLAN_CACHE.get(sig)
    if plan is None:
        if len(_PLAN_CACHE) > 32:
            _PLAN_CACHE.clear()
        plan = StreetPlan(layout)
        _PLAN_CACHE[sig] = plan
    return plan
