"""
A roadside inn gets its regulars (Living Inn epic; user, 2026-10-04: "build
nearby + share") — the BUILD half, db/inn_catchment.py. (The SHARE half, the
King's Road draw, is in venue_life_probe's SH checks.)

  N1  neighbours(): only Settlements and Villages within an evening's walk of a
      Traveler's Inn, nearest first; a non-inn is no one's neighbour
  N2  buildable(): villages only — NEVER a Town or City; an inn whose only
      neighbour is a town queues, builds and touches nothing
  B1  build_for_inn: the village is built the way a first visit builds it
      (structures, households, a tavern), THIN placeholders only (no sheet, no
      HAS_MET), and a second call builds nothing (idempotent)
  B2  needs_build: a village with ONE lot materialised (the lazy first visit)
      still needs the rest; once built, it does not
  B3  failures and stops: a throwing build is counted and given up after
      MAX_FAILURES; should_stop builds nothing and does not mark the inn done
  Q1  world_api.inn_regulars is OFF the request path: it returns at once (no
      build on the caller), the thread builds under the generation lock, and a
      second entry builds nothing
  Q2  the hooks: plan confirm / amend pass the inn halts (and only inn halts);
      POI entry (world_poi) passes the inn; the evening's seating and the
      status poll never reach the queue
  E0  the inn's cached evening follows the new build with no cache reset
  E1  the evening: with the village built, the inn's patrons include its people,
      only through the King's Road draw while the village keeps a tavern of its
      own

Runs on a COPY of the world (the runner hands one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe inn_catchment_probe
"""
import datetime
import inspect
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import travel_api  # noqa: E402
import world_api  # noqa: E402
from db import inn_catchment as ic  # noqa: E402
from db import venue_life as vl  # noqa: E402
from db import generate_on_demand as god  # noqa: E402

conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def structures_in(sid):
    return rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN count(b)", {"s": sid})[0][0]


def souls_in_structures(sid):
    return rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE b.type = 'Structure' RETURN c.id ORDER BY c.id", {"s": sid})


ic.reset()
vl.reset_caches()
PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
inns = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
            "RETURN p.id, p.name ORDER BY p.id")

# ---------------------------------------------------------------------------
# N1 / N2 — what there is to build (read-only)
# ---------------------------------------------------------------------------
# Settlements that stand within an evening's walk of some inn: the probe keeps
# its OTHER villages (B2, B3) away from them, so the inn tests see them unbuilt.
RESERVED = {sid for poi, _n in inns for _d, sid, _t, _nm in ic.neighbours(conn, poi)}
village_inns, town_only_inns = [], []
for poi, name in inns:
    nb = ic.neighbours(conn, poi)
    if not nb:
        continue
    kinds = {t for _d, _s, t, _n in nb}
    if "Village" in kinds and ic.buildable(conn, poi):
        village_inns.append((poi, name, nb))
    elif kinds == {"Settlement"}:
        town_only_inns.append((poi, name, nb))



def _village_inn_lists():
    vi, to = [], []
    for poi, name in inns:
        nb = ic.neighbours(conn, poi)
        if not nb:
            continue
        kinds = {t for _d, _s, t, _n in nb}
        if "Village" in kinds and ic.buildable(conn, poi):
            vi.append((poi, name, nb))
        elif kinds == {"Settlement"}:
            to.append((poi, name, nb))
    return vi, to


# County inns are drawn only where the road network reached the county, so a world whose roads are sparse
# (northwatchmoor: four inns, none beside a village) has no inn with an unbuilt village in its evening walk, and
# the probe needs two (A for the build, C for the background build). Mint what is missing: a county inn one unit
# from the first unbuilt village that no inn already serves.
for _k in range(2):
    if len(village_inns) >= 2:
        break
    _served = {s for p, _n in inns for _d, s, _t, _nm in ic.neighbours(conn, p)}
    _pick = next(((vid, vx, vy, cid) for vid, vx, vy, cid in rows(
        "MATCH (c:LocationNode)-[:CONTAINS]->(v:LocationNode) WHERE c.type = 'County' AND v.type = 'Village' "
        "RETURN v.id, v.x, v.y, c.id ORDER BY v.id") if vid not in _served and ic.needs_build(conn, vid)), None)
    if _pick is None:
        break
    _vid, _vx, _vy, _cid = _pick
    god._insert_nodes_edges(conn, [{
        "id": f"loc_probe_catchment_inn_{_k}", "name": f"Probe Catchment Inn {_k}", "type": "Traveler's Inn",
        "x": float(_vx) + 1.0, "y": float(_vy), "elevation": 0.0, "local_x": 50.0, "local_y": 50.0,
        "width": 15.0, "height": 15.0, "z_level": 0, "blob": {"kind": "Inn"}}],
        [{"type": "CONTAINS", "from": _cid, "to": f"loc_probe_catchment_inn_{_k}"}])
    inns = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                "RETURN p.id, p.name ORDER BY p.id")
    vl.reset_caches()
    RESERVED = {sid for poi, _n in inns for _d, sid, _t, _nm in ic.neighbours(conn, poi)}
    village_inns, town_only_inns = _village_inn_lists()
check("substrate: county inns exist", len(inns) > 0)
check("substrate: an inn with an unbuilt village within an evening's walk", len(village_inns) >= 1,
      f"{len(village_inns)}")
check("substrate: an inn whose only neighbour is a town", len(town_only_inns) >= 1,
      f"{len(town_only_inns)}")
if not village_inns:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)

all_ok = True
for poi, _n in inns:
    nb = ic.neighbours(conn, poi)
    ds = [d for d, _s, _t, _nm in nb]
    all_ok = all_ok and ds == sorted(ds) and all(d <= vl.WALK_BOUND_UNITS for d in ds) \
        and all(t in ("Settlement", "Village") for _d, _s, t, _nm in nb)
check("N1 neighbours: Settlements and Villages within the walk only, nearest first", all_ok)
fort = rows("MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")[0][0]
check("N1 a castle (or any non-inn) has no neighbours", ic.neighbours(conn, fort) == []
      and ic.neighbours(conn, "loc_does_not_exist") == [])
check("N2 buildable never names a Town or City, whatever stands round the inn",
      all(all(rows("MATCH (s:LocationNode {id: $s}) RETURN s.type", {"s": sid})[0][0] == "Village"
              for sid, _nm in ic.buildable(conn, poi)) for poi, _n in inns))
if town_only_inns:
    t_poi, _t_name, t_nb = town_only_inns[0]
    check("N2 an inn with only a town near it has nothing to build", ic.buildable(conn, t_poi) == [])

# ---------------------------------------------------------------------------
# B1 — the build, synchronous (inn A)
# ---------------------------------------------------------------------------
A_POI, A_NAME, A_NB = village_inns[0]
A_VILLAGES = ic.buildable(conn, A_POI)
A_V, A_VNAME = A_VILLAGES[0]
before_structs = structures_in(A_V)
before_souls = {r[0] for r in rows("MATCH (c:Character)-[:LOCATED_IN]->(:LocationNode) RETURN c.id")}
town_snapshot = {}
for _d, sid, typ, _nm in A_NB:
    if typ == "Settlement":
        town_snapshot[sid] = structures_in(sid)


class RecordingLock:
    """A real lock that notes how long each hold lasted (one village per hold)."""

    def __init__(self):
        self._l = threading.Lock()
        self.holds = []
        self._t0 = None

    def __enter__(self):
        self._l.acquire()
        self._t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.holds.append(time.perf_counter() - self._t0)
        self._l.release()
        return False


# The inn is raised first and an evening is cached BEFORE the build, so E0 can
# show the cache following the build with no reset.
A_INN_STRUCTS = god.ensure_poi_structures(conn, A_POI)
vl.reset_caches()
A_INN = next((x["id"] for x in A_INN_STRUCTS if x["id"] in vl.world_venues(conn)["by_sid"]), None)
A_DAYS = [TODAY + datetime.timedelta(days=k) for k in range(1, 31)]
E0_SIG = None
if A_INN:
    for d in A_DAYS:
        vl.tonight_for_venue(conn, A_INN, d)
    E0_SIG = vl._TONIGHT[(A_INN, A_DAYS[-1].toordinal())]["sig"]

lock = RecordingLock()
t0 = time.perf_counter()
made = ic.build_for_inn(A_POI, "probe", get_conn=lambda: conn, lock=lock, pause_s=0.0)
dt = time.perf_counter() - t0
print(f"NOTE: building {A_VNAME} ({A_V}) took {dt:.2f}s; "
      f"{[(m[0][:12], round(m[1], 2), m[2], m[3]) for m in made]}")
check("B1 the build made the village (a structure per lot, households and staff)",
      [m[0] for m in made] == [sid for sid, _n in A_VILLAGES] and bool(made)
      and structures_in(A_V) > max(before_structs, 5) and len(souls_in_structures(A_V)) > 20,
      f"{before_structs}->{structures_in(A_V)} structures, {len(souls_in_structures(A_V))} souls")
new_ids = [r[0] for r in souls_in_structures(A_V) if r[0] not in before_souls]
thin = rows("MATCH (c:Character) WHERE c.id IN $ids RETURN count(c), "
            "sum(CASE WHEN coalesce(c.is_placeholder, false) THEN 1 ELSE 0 END)",
            {"ids": new_ids}) if new_ids else [[0, 0]]
check("B1 every soul it made is a THIN placeholder (no sheet, no enrichment)",
      bool(new_ids) and thin[0][0] == thin[0][1], f"{thin}")
met = rows("MATCH (a:Character {id: $p})-[:HAS_MET]-(b:Character) WHERE b.id IN $ids RETURN count(*)",
           {"p": PID, "ids": new_ids}) if new_ids else [[0]]
check("B1 ...and the lord has met none of them (no HAS_MET)", met[0][0] == 0)
vl.reset_caches()
print(f"NOTE: {A_VNAME} keeps taverns after the build: "
      f"{[v['name'] for v in vl.world_venues(conn)['by_settlement'].get(A_V, [])]}")
check("B1 ONE hold of the lock per village (the thread lets go between them)",
      len(lock.holds) == len(A_VILLAGES) == len(made),
      f"{len(lock.holds)} holds for {len(made)} built of {len(A_VILLAGES)}")
check("B1 a Town beside the inn was not touched",
      all(structures_in(s) == n for s, n in town_snapshot.items()), f"{town_snapshot}")
n_after = structures_in(A_V)
s_after = len(souls_in_structures(A_V))
again = ic.build_for_inn(A_POI, "probe again", get_conn=lambda: conn, lock=lock, pause_s=0.0)
check("B1 a second call builds nothing (idempotent)", again == [])
check("B1 ...the structure and soul counts did not move",
      structures_in(A_V) == n_after and len(souls_in_structures(A_V)) == s_after)
check("B2 once built, needs_build is False", ic.needs_build(conn, A_V) is False)
check("B1 the inn is marked done (a later queue costs nothing)", A_POI in ic._done)
check("B1 queue() of a done inn queues nothing",
      ic.queue([A_POI], "again", get_conn=lambda: conn, lock=lock) == 0)

# E0 — the inn's cached evening follows the build, with NO reset_caches()
check("E0 substrate: inn A is a venue and an evening was cached before the build",
      A_INN is not None and E0_SIG is not None)
if A_INN:
    time.sleep(vl._RECHECK_S + 0.3)
    got = vl.tonight_for_venue(conn, A_INN, A_DAYS[-1])
    sig_now = vl._TONIGHT[(A_INN, A_DAYS[-1].toordinal())]["sig"]
    cached = {c for c, e in got["patrons"].items() if e["settlement"] == A_V}
    vl.reset_caches()
    fresh_t = vl.tonight_for_venue(conn, A_INN, A_DAYS[-1])
    fresh = {c for c, e in fresh_t["patrons"].items() if e["settlement"] == A_V}
    check("E0 the cached evening's signature moved with the build (taprooms and structures)",
          sig_now != E0_SIG, f"{E0_SIG} -> {sig_now}")
    check("E0 ...and the cached answer equals a fresh one (no reset needed)",
          cached == fresh and got["patrons"] == fresh_t["patrons"], f"{len(cached)} vs {len(fresh)}")

# ---------------------------------------------------------------------------
# B2 — a village with ONE lot materialised still needs the rest
# ---------------------------------------------------------------------------
lazy = None
for sid, in rows("MATCH (s:LocationNode) WHERE s.type = 'Village' RETURN s.id ORDER BY s.id"):
    if sid in RESERVED:
        continue
    if structures_in(sid) == 0:
        lazy = sid
        break
check("substrate: a village nobody has visited", lazy is not None)
if lazy:
    god.ensure_layout_geometry(conn, lazy)
    lots = [i for i, s in enumerate(god.load_cached_layout(lazy)["buildings"])
            if s.get("shape") not in god.NON_ENTERABLE_SHAPES]
    god.materialize_single_lot(conn, lazy, lots[0])
    check("B2 a village with one lot materialised (the lazy first visit) still needs a build",
          structures_in(lazy) == 1 and ic.needs_build(conn, lazy) is True,
          f"{structures_in(lazy)} structures")
    god.ensure_settlement_layout(conn, lazy)
    check("B2 ...and none once ensure_settlement_layout has completed it",
          structures_in(lazy) > 1 and ic.needs_build(conn, lazy) is False)

# ---------------------------------------------------------------------------
# B3 — failures and stops (another village, so inn A stays as it is)
# ---------------------------------------------------------------------------
if len(village_inns) > 1:
    C_POI, C_NAME, _nb = village_inns[1]
else:
    C_POI = None
if C_POI:
    ic.reset()
    real = god.ensure_settlement_layout
    calls = []

    def boom(c, sid):
        calls.append(sid)
        raise RuntimeError("probe: the build fails")
    god.ensure_settlement_layout = boom
    try:
        for _ in range(ic.MAX_FAILURES + 1):
            ic.build_for_inn(C_POI, "probe", get_conn=lambda: conn, lock=threading.Lock(), pause_s=0.0)
    finally:
        god.ensure_settlement_layout = real
    check("B3 a throwing build is tried ATTEMPTS times a trigger, MAX_FAILURES triggers, then given up",
          len(calls) == ic.ATTEMPTS * ic.MAX_FAILURES, f"{len(calls)} calls")
    check("B3 ...and the village is no longer offered", ic.buildable(conn, C_POI) == [])
    # The shared connection's hazard: another thread's failing statement rolls
    # the build's transaction back (or COMMIT finds none). The second attempt
    # in the same hold heals — either way the village ends built, uncounted as
    # a failure.
    ic.reset()
    lazy2 = None
    for sid, in rows("MATCH (s:LocationNode) WHERE s.type = 'Village' RETURN s.id ORDER BY s.id"):
        if sid in RESERVED:
            continue
        if structures_in(sid) == 0:
            lazy2 = sid
            break
    check("substrate: a second village nobody has visited", lazy2 is not None)
    if lazy2:
        real_buildable = ic.buildable
        ic.buildable = lambda c, poi: [(lazy2, "Probe Village")]
        tries = []

        def flaky_after_work(c, sid):
            tries.append(sid)
            real(c, sid)
            if len(tries) == 1:
                raise RuntimeError("probe: COMMIT found no active transaction")
        god.ensure_settlement_layout = flaky_after_work
        try:
            got = ic.build_for_inn("probe_poi", "probe", get_conn=lambda: conn,
                                   lock=threading.Lock(), pause_s=0.0)
        finally:
            god.ensure_settlement_layout = real
            ic.buildable = real_buildable
        check("B3 a build that did its work and then threw is found built on the second attempt",
              [g[0] for g in got] == [lazy2] and len(tries) == 1 and not ic._failures
              and ic.needs_build(conn, lazy2) is False, f"{got} {tries} {ic._failures}")
    ic.reset()
    stopped = ic.build_for_inn(C_POI, "probe", get_conn=lambda: conn, lock=threading.Lock(),
                               should_stop=lambda: True, pause_s=0.0)
    check("B3 should_stop builds nothing and does not mark the inn done",
          stopped == [] and C_POI not in ic._done and bool(ic.buildable(conn, C_POI)))
    ic.reset()

# ---------------------------------------------------------------------------
# Q1 — the queue is OFF the request path (inn C = the second village's inn when
# there is one, else inn A's other state is reused via a fresh inn)
# ---------------------------------------------------------------------------
Q_POI = C_POI
check("substrate: a second inn with an unbuilt village for the background build", Q_POI is not None)
if Q_POI:
    Q_VILLAGES = ic.buildable(conn, Q_POI)
    Q_V, Q_VNAME = Q_VILLAGES[0]
    # The county map's Inn click: world_poi raises the inn and queues the catchment.
    t0 = time.perf_counter()
    res = world_api.world_poi(Q_POI)
    call_s = time.perf_counter() - t0
    check("Q1 world_poi answers with the inn's structures", bool(res.get("structures")), f"{res}")
    # (No database read between the return and wait_idle: the thread's open
    # transaction shares this connection.)
    check(f"Q1 the request returned at once ({call_s:.2f}s), with the village not yet built",
          call_s < 3.0 and not any(b[0] == Q_V for b in ic.BUILT),
          f"{call_s:.2f}s, built {[b[0] for b in ic.BUILT]}")
    t1 = time.perf_counter()
    went_idle = ic.wait_idle(240.0)
    wait_s = time.perf_counter() - t1
    print(f"NOTE: the background build of {Q_VNAME} finished {wait_s:.1f}s after the request returned")
    check("Q1 the thread builds it (a Village with households)",
          went_idle and structures_in(Q_V) > 5 and len(souls_in_structures(Q_V)) > 20,
          f"{structures_in(Q_V)} structures")
    check("Q1 ...and it is the one village (a build record for it)",
          any(b[0] == Q_V for b in ic.BUILT))
    n_built = len(ic.BUILT)
    t0 = time.perf_counter()
    world_api.world_poi(Q_POI)
    world_api.inn_regulars([Q_POI], reason="again")
    ic.wait_idle(30.0)
    check("Q1 a second entry builds nothing", len(ic.BUILT) == n_built
          and (time.perf_counter() - t0) < 5.0)
    nn = ic.queue([Q_POI], "x", get_conn=lambda: conn, lock=threading.Lock())
    check("Q1 ...and queues nothing", nn == 0)
    fort_poi = fort
    n_built = len(ic.BUILT)
    world_api.inn_regulars([fort_poi, "loc_does_not_exist"], reason="not an inn")
    ic.wait_idle(10.0)
    check("Q1 a castle or an unknown id is dropped by inn_regulars (no thread work)",
          len(ic.BUILT) == n_built and fort_poi not in ic._queued)

# ---------------------------------------------------------------------------
# Q2 — the hooks
# ---------------------------------------------------------------------------
rec = []
real_regulars = world_api.inn_regulars
world_api.inn_regulars = lambda poi_ids, reason="": rec.append((list(poi_ids), reason))
try:
    legs = [{"stop": {"type": "inn", "poi_id": "inn_A"}},
            {"stop": {"type": "settlement", "poi_id": "town_B"}},
            {"stop": {"type": "camp"}},
            {"stop": {"type": "inn", "poi_id": "inn_A"}},
            {"stop": {"type": "inn", "poi_id": "inn_C"}},
            {"stop": {"type": "arrive"}}]
    travel_api._queue_inn_regulars(legs, "why")
    travel_api._queue_inn_regulars([], "empty")
    travel_api._queue_inn_regulars([{"stop": {"type": "settlement", "poi_id": "x"}}], "no inn")
    world_api.world_poi(inns[0][0])
finally:
    world_api.inn_regulars = real_regulars
check("Q2 the planner hook passes each inn halt once, in order, and only inn halts",
      rec[:1] == [(["inn_A", "inn_C"], "why")] and len(rec) == 2, f"{rec}")
check("Q2 POI entry passes the inn it entered", rec[-1][0] == [inns[0][0]], f"{rec}")
src_confirm = inspect.getsource(travel_api.plan_confirm)
src_amend = inspect.getsource(travel_api.plan_amend)
check("Q2 plan confirm and plan amend raise the inns and then queue their regulars",
      "_queue_inn_regulars(" in src_confirm and "_queue_inn_regulars(" in src_amend
      and src_confirm.index("_materialise_halts") < src_confirm.index("_queue_inn_regulars")
      and src_amend.index("_materialise_halts") < src_amend.index("_queue_inn_regulars"))
poll_src = (inspect.getsource(travel_api._seat_party_at_stop)
            + inspect.getsource(travel_api.travel_status)
            + inspect.getsource(travel_api.travel_stop)
            + inspect.getsource(travel_api._night_views)
            + inspect.getsource(travel_api.plan_preview))
check("Q2 the evening's seating, the status poll and the preview never queue a build",
      "inn_regulars" not in poll_src and "inn_catchment" not in poll_src
      and "_queue_inn_regulars" not in poll_src)

# ---------------------------------------------------------------------------
# E1 — the evening: the built village's people at the inn
# ---------------------------------------------------------------------------
if Q_POI:
    pois = [s["id"] for s in god.ensure_poi_structures(conn, Q_POI)]
    vl.reset_caches()
    wv = vl.world_venues(conn)
    INN = next((sid for sid in pois if sid in wv["by_sid"]), None)
    check("E1 the inn is a venue", INN is not None)
    DAYS = [TODAY + datetime.timedelta(days=k) for k in range(1, 61)]
    keeps_tavern = bool(wv["by_settlement"].get(Q_V))
    from_v = {}
    for d in DAYS:
        t = vl.tonight_for_venue(conn, INN, d)
        from_v[d] = {c for c, e in t["patrons"].items() if e["settlement"] == Q_V}
    total = sum(len(x) for x in from_v.values())
    allp = sum(len(vl.tonight_for_venue(conn, INN, d)["patrons"]) for d in DAYS)
    print(f"NOTE: {Q_VNAME} keeps a tavern: {keeps_tavern}; over 60 evenings the inn seated "
          f"{total} of its people ({total / 60.0:.2f} a night) and {allp} patrons in all "
          f"({allp / 60.0:.2f} a night)")
    check("E1 the inn has patrons from the built village on some evening", total > 0, f"{total}")
    if keeps_tavern:
        check("E1 the village keeps a tavern, so only the King's Road share reaches the inn",
              all(vl.goes_to_inn(c, d) for d in DAYS for c in from_v[d]))
        town_side = set()
        for d in DAYS[:20]:
            for v in wv["by_settlement"][Q_V]:
                town_side |= set(vl.tonight_for_venue(conn, v["sid"], d)["patrons"]) & from_v[d]
        check("E1 nobody is at the village's tavern AND the inn the same night", not town_side)
    souls_there = {s["id"] for s in vl._souls_of(conn, sorted(set(vl.catchment(conn, INN))
                                                              | set(vl.sharers(conn, INN))))}
    check("E1 every patron lives in the catchment or a sharing settlement (nobody minted)",
          all(set(vl.tonight_for_venue(conn, INN, d)["patrons"]) <= souls_there for d in DAYS[:20]))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED: " + ", ".join(FAILED))
sys.exit(1 if FAILED else 0)
