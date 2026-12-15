"""A roadside inn gets its regulars (Living Inn epic; user, 2026-10-04:
"build nearby + share").

THE PROBLEM. A county Traveler's Inn draws its evening patrons from the
settlements within an evening's walk (venue_life.WALK_BOUND_UNITS), and from
BUILT settlements only: a settlement nobody has visited holds 0-8 thin souls on
its own node, because its streets, houses and households are made the first
time the lord comes (generate_on_demand). So in play a county inn was nearly
always empty.

THE FIX, HALF ONE (this module). When the lord BOOKS an inn halt (travel_api
plan confirm / amend) or WALKS INTO a county inn (world_api's POI entry), the
villages within the walk bound are built the way a first visit builds them —
`generate_on_demand.ensure_settlement_layout`: the charter's structures, every
remaining lot, a household in each home and staff in each shop, THIN
placeholders only. No enrichment, no LLM, no HAS_MET, no KNOWS_NAME. (The other
half is venue_life's King's Road draw: a settlement that keeps a tavern of its
own still sends a share of its goers to the inn.)

OFF THE REQUEST PATH, ONE VILLAGE PER LOCK HOLD. A background daemon thread
takes the caller's generation lock (world_api._generation_lock) for ONE
village at a time and lets go between them, so a request that needs the lock
waits for at most one village (measured on the test world: 4-8 s a village,
27-45 structures, 94-142 souls) and never for the whole catchment. The thread
re-reads the connection under the lock each time (a save closes and rebinds
it while holding the lock) and honours the maintenance flag. Every step is
idempotent: a visit that got there first leaves the thread nothing to do.

NEVER A TOWN OR A CITY. A Settlement-type node (a Town or City) built the same
way took 30-36 s on the test world, 179 structures and 661 souls: that holds
the generation lock for half a minute, stalls every room and map request, and
makes a save (worlds_api waits 15 s for the lock) fail. An inn whose only
neighbour is a town stays quiet until the lord visits the town himself; from
then on the town (which keeps taverns) sends the inn its share.

NEVER ON A POLL. queue() does no database work at all; it is called from
confirm, amend and POI entry only. The journey halt's seating
(travel_api._seat_party_at_stop, which travel_status() polls) never calls it.

Pure where possible: `buildable` and `needs_build` read only. `build_for_inn`
is the synchronous, test-facing worker body; `queue` is the thread front door.
"""
import math
import threading
import time

# Only these are built for an inn's catchment. venue_life.SETTLEMENT_TYPES also
# names "Settlement" (a Town or City): never built here — see the docstring.
BUILD_TYPES = ("Village",)

# At most this many villages per inn per trigger, nearest first (the walk bound
# holds one or two on the test world; the cap is a belt over the braces).
MAX_BUILDS_PER_INN = 4

# A pause between two villages with the lock let go, so a request waiting on it
# gets its turn (threading.Lock is not fair).
YIELD_S = 1.0

# A build is tried this many times in one hold of the lock (the second attempt
# heals what a rolled-back first one left); a village that failed this many
# whole triggers this process is left alone.
ATTEMPTS = 2
MAX_FAILURES = 2

_cv = threading.Condition()
_queue = []          # [(poi_id, reason)]
_queued = set()      # poi ids waiting in _queue
_done = set()        # poi ids whose catchment is fully built (or has nothing to build)
_failures = {}       # settlement id -> failed builds this process
_thread = None
_busy = False        # the worker is inside build_for_inn
# What the worker built, newest last: (settlement id, seconds, structures,
# souls). Diagnostic and test-facing; also printed as it happens.
BUILT = []


def reset():
    """Forget the process memory (probes switch worlds)."""
    with _cv:
        del _queue[:]
        _queued.clear()
        _done.clear()
        _failures.clear()
        del BUILT[:]


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
# What there is to build (read-only)
# ---------------------------------------------------------------------------

def neighbours(conn, poi_id):
    """[(distance, settlement id, type, name)] of every Settlement and Village
    within an evening's walk of this Traveler's Inn, nearest first; [] when
    `poi_id` is no county inn."""
    from db import venue_life
    row = _rows(conn, "MATCH (p:LocationNode {id: $p}) RETURN p.type, p.x, p.y",
                {"p": poi_id})
    if not row or row[0][0] != venue_life.INN_POI_TYPE:
        return []
    px, py = float(row[0][1] or 0.0), float(row[0][2] or 0.0)
    near = []
    for sid, x, y in venue_life._settlement_points(conn):
        d = math.hypot(x - px, y - py)
        if d <= venue_life.WALK_BOUND_UNITS:
            near.append((d, sid))
    if not near:
        return []
    info = {r[0]: (r[1], r[2]) for r in _rows(
        conn, "MATCH (s:LocationNode) WHERE s.id IN $ids RETURN s.id, s.type, s.name",
        {"ids": sorted(sid for _d, sid in near)})}
    return [(d, sid, info.get(sid, (None, None))[0], info.get(sid, (None, None))[1])
            for d, sid in sorted(near)]


def needs_build(conn, settlement_id):
    """True when `ensure_settlement_layout` would still have something to do
    here: no structure stands in the settlement yet, or its cached layout still
    holds a lot with no structure (materialize_missing_slots' own test). A
    settlement that has structures and NO cached layout is an old world's: left
    as it is."""
    n = _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                    "WHERE b.type = 'Structure' RETURN count(b)", {"s": settlement_id})
    if not n or not n[0][0]:
        return True
    from db.generate_on_demand import load_cached_layout
    try:
        layout = load_cached_layout(settlement_id)
    except Exception:
        return False
    if layout is None:
        return False
    # materialize_missing_slots' own test, door and all (fix round L10): a v2 village always keeps
    # SPARE plots (no door, never raised), and a fallen or burnt one has none either - counted,
    # they made every build "leave lots unmade". A v1 lot has no plot_state: it has its door.
    from db.town_layout import has_door
    return any(not s.get("structure_id") and has_door(s) for s in layout.get("buildings", []))


def buildable(conn, poi_id):
    """[(settlement id, name)] of the villages round this inn that a build would
    still make, nearest first, at most MAX_BUILDS_PER_INN. Towns and cities are
    never in it."""
    out = []
    for _d, sid, stype, name in neighbours(conn, poi_id):
        if stype not in BUILD_TYPES:
            continue
        if _failures.get(sid, 0) >= MAX_FAILURES:
            continue
        if needs_build(conn, sid):
            out.append((sid, name))
        if len(out) >= MAX_BUILDS_PER_INN:
            break
    return out


# ---------------------------------------------------------------------------
# Building (the worker body)
# ---------------------------------------------------------------------------

def _souls_in(conn, settlement_id):
    r = _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
                    "<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' "
                    "RETURN count(c)", {"s": settlement_id})
    return int(r[0][0]) if r else 0


def _structures_in(conn, settlement_id):
    r = _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                    "WHERE b.type = 'Structure' RETURN count(b)", {"s": settlement_id})
    return int(r[0][0]) if r else 0


def build_for_inn(poi_id, reason, *, get_conn, lock, should_stop=lambda: False,
                  pause_s=YIELD_S):
    """Build the villages round this county inn, ONE per hold of `lock`.
    Returns [(settlement id, seconds, structures, souls)] of what THIS call
    built ([] when there was nothing to do). A village another request built in
    the meantime is skipped (re-tested under the lock). Raises nothing: a
    failure is logged and counted. Marks the inn done only when every village
    was built or already stood."""
    from db.generate_on_demand import ensure_settlement_layout
    made = []
    try:
        conn0 = get_conn()
        if conn0 is None or should_stop():
            return made
        todo = buildable(conn0, poi_id)
    except Exception as exc:
        print(f"[inn_catchment] {poi_id} unresolved ({reason}): {exc}")
        return made
    clean = True
    for i, (sid, name) in enumerate(todo):
        if i:
            time.sleep(pause_s)
        with lock:
            conn = get_conn()
            # A save closes and rebinds the connection while holding the lock,
            # and a world switch replaces it: ids read from the old one mean
            # nothing on the new.
            if conn is None or conn is not conn0 or should_stop():
                return made
            rec, last = None, None
            t0 = time.perf_counter()
            for attempt in range(ATTEMPTS):
                try:
                    if not needs_build(conn, sid):
                        if last is not None:
                            # the failed attempt had in fact finished the work
                            rec = (sid, time.perf_counter() - t0, _structures_in(conn, sid),
                                   _souls_in(conn, sid))
                        break
                    ensure_settlement_layout(conn, sid)
                    if needs_build(conn, sid):
                        raise RuntimeError("the build left lots unmade")
                    rec = (sid, time.perf_counter() - t0, _structures_in(conn, sid),
                           _souls_in(conn, sid))
                    break
                except Exception as exc:
                    # THE CONNECTION IS SHARED with every request thread, the
                    # idle pump and the enrichment threads, and on Kuzu 0.11 a
                    # failing statement from ANOTHER thread rolls back the
                    # open transaction ensure_settlement_layout holds (see
                    # household_generator.ensure_castle_household). A first
                    # visit lives with the same hazard. Every step is
                    # idempotent and the second attempt HEALS what the first
                    # left (structures re-linked into the layout, missing lots
                    # made, empty ones populated), so try once more at once.
                    last = exc
                    print(f"[inn_catchment] {name or sid}: attempt {attempt + 1} "
                          f"failed ({reason}): {exc}")
            if rec is None:
                if last is not None:
                    _failures[sid] = _failures.get(sid, 0) + 1
                    clean = False
                    print(f"[inn_catchment] {name or sid} not built ({reason}): {last}")
                continue
        made.append(rec)
        BUILT.append(rec)
        print(f"[inn_catchment] built {name or sid} for the regulars of {poi_id} "
              f"in {rec[1]:.1f}s ({rec[2]} structures, {rec[3]} souls; {reason})")
    if clean:
        with _cv:
            _done.add(poi_id)
    return made


def _drain(get_conn, lock, should_stop):
    global _thread, _busy
    while True:
        with _cv:
            if not _queue:
                _cv.wait(timeout=30.0)
                if not _queue:
                    _thread = None
                    return
            poi_id, reason = _queue.pop(0)
            _queued.discard(poi_id)
            _busy = True
        try:
            build_for_inn(poi_id, reason, get_conn=get_conn, lock=lock,
                          should_stop=should_stop)
        except Exception as exc:
            print(f"[inn_catchment] {poi_id} skipped ({reason}): {exc}")
        finally:
            with _cv:
                _busy = False
                _cv.notify_all()


def queue(poi_ids, reason="", *, get_conn, lock, should_stop=lambda: False):
    """Queue the catchments of these county inns to be built in the background
    and return at ONCE: no database work happens on the calling thread. An inn
    already done this process, or already waiting, is not queued again. Never
    raises. Returns how many were queued."""
    global _thread
    n = 0
    try:
        with _cv:
            for poi_id in poi_ids or ():
                if not poi_id or poi_id in _done or poi_id in _queued:
                    continue
                _queue.append((poi_id, reason))
                _queued.add(poi_id)
                n += 1
            if _queue and _thread is None:
                _thread = threading.Thread(
                    target=_drain, args=(get_conn, lock, should_stop),
                    name="inn-catchment", daemon=True)
                _thread.start()
            _cv.notify_all()
    except Exception as exc:
        print(f"[inn_catchment] queue failed ({reason}): {exc}")
    return n


def wait_idle(timeout_s=120.0):
    """Block until the queue is empty and the worker is between jobs (tests and
    probes). True when it went idle in time."""
    end = time.monotonic() + timeout_s
    with _cv:
        while _queue or _busy:
            left = end - time.monotonic()
            if left <= 0:
                return False
            _cv.wait(timeout=min(left, 0.5))
    return True
