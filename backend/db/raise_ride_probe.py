"""
raise_ride_probe.py - the town raised DURING THE RIDE (Towns epic B6).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe raise_ride_probe

The journey bar lays a far town's charter the moment the journey is live
(world_raise ?charter_only=true) and people it between the ride's legs, a
building a ~3 s call, nearest the arrival point first. So the same town must
come out the same however its people steps fall. Two copies of the world are
raised here, one in the order the server uses and one in the REVERSE order:

  RR1. charter_only lays the buildings and peoples nobody: charter True,
       done False, every building empty, `left` = the building count;
  RR2. the peopling order starts at the arrival side: the first building's
       lot is the nearest to town_arrival.arrival_point of every unpeopled
       lot, and the order's distances never fall;
  RR3. no people step (budget 3 s, as world_raise asks) runs over 5 s;
  RR4. the town is whole when the steps end: done, the reeve could be seated
       (it is not asked here: world_raise does that), people in the houses;
  RR5. the other order (the reverse, one building a call) gives the SAME
       buildings (ids) and the SAME number of souls in every building;
  RR6. a second charter_only on a raised town changes nothing (resumable,
       no second charter).
Times (the charter, the longest people step) are printed for the report.
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import death_engine  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import schema  # noqa: E402
from db import sleep_assign  # noqa: E402
from db import town_arrival  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0
STEP_LIMIT_S = 5.0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _open(path):
    db = kuzu.Database(path)
    conn = kuzu.Connection(db)
    schema.ensure_migrations(conn)
    death_engine.ensure_schema(conn)
    sleep_assign.ensure_schema(conn)
    return db, conn


def _unbuilt_town(conn):
    places = _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                         "RETURN s.id, s.name, s.blob ORDER BY s.id")
    built = {r[0] for r in _rows(
        conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) "
              "WHERE s.type = 'Settlement' AND b.type = 'Structure' RETURN DISTINCT s.id")}
    for sid, name, raw in places:
        if sid in built:
            continue
        try:
            blob = json.loads(raw) if raw else {}
        except Exception:
            blob = {}
        if not god.is_city(name, blob) and blob.get("kind") == "Town":
            return sid
    return None


def _souls_by_building(conn, sid):
    """{structure id: living souls LOCATED_IN it or one of its rooms}."""
    out = {}
    for (b,) in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                            "WHERE b.type = 'Structure' RETURN b.id", {"id": sid}):
        out[b] = 0
    for (b,) in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)"
                            "<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' "
                            "AND coalesce(c.is_dead, false) = false RETURN b.id", {"id": sid}):
        out[b] += 1
    for (b,) in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode)"
                            "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                            "WHERE b.type = 'Structure' AND r.type = 'Room' "
                            "AND coalesce(c.is_dead, false) = false RETURN b.id", {"id": sid}):
        out[b] += 1
    return out


def _lay_charter(conn, sid):
    """charter_only calls until the charter stands; returns (answer, seconds)."""
    t0 = time.perf_counter()
    r = {}
    for _ in range(10):
        r = god.raise_town(conn, sid, budget_s=3.0, charter_only=True)
        if r.get("charter") or r.get("done"):
            break
    return r, time.perf_counter() - t0


def run_probe(src_db):
    work = tempfile.mkdtemp(prefix="raise_ride_")
    try:
        paths = {}
        for tag in ("a", "b"):
            p = os.path.join(work, f"{tag}.kuzu")
            shutil.copyfile(src_db, p)
            if os.path.exists(src_db + ".wal"):
                shutil.copyfile(src_db + ".wal", p + ".wal")
            paths[tag] = p

        # ---------------- world A: the order the server uses ----------------
        dbA, ca = _open(paths["a"])
        sid = _unbuilt_town(ca)
        if not sid:
            print("SKIP: no unbuilt Town in this world; raise_ride_probe checked nothing")
            del ca
            dbA.close()
            return
        print(f"\nTown under test: {sid}")
        god._RAISE_TRIED.clear()
        r0, t_charter = _lay_charter(ca, sid)
        n_struct = len(god.existing_structures(ca, sid))
        souls0 = _souls_by_building(ca, sid)
        print(f"  charter: {t_charter:.1f}s, {n_struct} buildings")

        print("\nRR1. charter_only lays the buildings and peoples nobody")
        check("RR1: charter True, done False, every building empty, left = the building count",
              r0.get("charter") is True and r0.get("done") is False and n_struct > 0
              and sum(souls0.values()) == 0 and int(r0.get("left") or 0) == n_struct,
              f"r0={r0} structures={n_struct} souls={sum(souls0.values())}")

        print("\nRR2. the peopling starts at the arrival side")
        order = god._unpeopled_structures(ca, sid)
        layout = god.load_cached_layout(sid) or {}
        arr = town_arrival.arrival_point(layout, town_arrival.last_trip_approach(ca, sid))
        dist = {}
        for slot in layout.get("buildings") or []:
            if slot.get("structure_id"):
                dist[slot["structure_id"]] = ((float(slot["x"]) - arr["x"]) ** 2
                                              + (float(slot["z"]) - arr["z"]) ** 2) ** 0.5
        ds = [dist.get(b, float("inf")) for b in order]
        check("RR2: the first building is the nearest to the arrival point and distances never fall",
              bool(arr) and len(order) == n_struct and len(dist) > 0
              and ds[0] == min(dist.values()) and all(a <= b for a, b in zip(ds, ds[1:]))
              and order != sorted(order),
              f"arr={arr} first={ds[:3]} min={min(dist.values()) if dist else None} sorted_by_id={order == sorted(order)}")

        print("\nRR3. no people step runs long")
        steps, longest, last = [], 0.0, r0
        while not last.get("done") and len(steps) < 800:
            t0 = time.perf_counter()
            last = god.raise_town(ca, sid, budget_s=3.0)
            dt = time.perf_counter() - t0
            steps.append(dt)
            longest = max(longest, dt)
        print(f"  {len(steps)} people steps, longest {longest:.2f}s, total {sum(steps):.1f}s")
        check(f"RR3: every people step under {STEP_LIMIT_S:.0f}s", bool(steps) and longest < STEP_LIMIT_S,
              f"longest={longest:.2f}")

        souls_a = _souls_by_building(ca, sid)
        print("\nRR4. the town is whole at the end")
        check("RR4: done, same buildings, people in the houses",
              last.get("done") is True and set(souls_a) == set(souls0) and sum(souls_a.values()) > 0,
              f"last={last} souls={sum(souls_a.values())}")

        print("\nRR6. charter_only on a raised town changes nothing")
        again = god.raise_town(ca, sid, charter_only=True)
        check("RR6: built False, done True, building and soul counts unchanged",
              again.get("built") is False and again.get("done") is True
              and len(god.existing_structures(ca, sid)) == n_struct
              and sum(_souls_by_building(ca, sid).values()) == sum(souls_a.values()),
              f"again={again}")
        del ca
        dbA.close()

        # ---------------- world B: the REVERSE order, a building a call ----------------
        dbB, cb = _open(paths["b"])
        god._RAISE_TRIED.clear()
        try:
            os.remove(god.layout_path(sid))     # drawn afresh, as in a world that never saw A
        except OSError:
            pass
        _lay_charter(cb, sid)
        for bid in reversed(god._unpeopled_structures(cb, sid)):
            god.backfill_structure_occupants(cb, bid)
        god._RAISE_TRIED.clear()
        god.raise_town(cb, sid)                 # titles, the finishing
        souls_b = _souls_by_building(cb, sid)
        print("\nRR5. the other order gives the same town")
        check("RR5: same buildings (ids) and the same souls in each",
              set(souls_b) == set(souls_a) and souls_b == souls_a,
              f"buildings A={len(souls_a)} B={len(souls_b)} souls A={sum(souls_a.values())} "
              f"B={sum(souls_b.values())} "
              f"differ={[k for k in souls_a if souls_b.get(k) != souls_a[k]][:4]}")
        # F4: the raise never seeds or rewinds the process-global generator (a Kuzu call lets
        # other threads run, and they would steal draws from it or be rewound by it)
        import random as _rnd
        import zlib as _zlib
        from db.settlement_charter import SettlementCharter
        _rnd.seed(20261112)
        _st = _rnd.getstate()
        SettlementCharter("Town", rng=_rnd.Random(_zlib.crc32(b"x"))).generate_buildings()
        check("RR7a: a charter drawn on its own Random leaves the global generator untouched",
              _rnd.getstate() == _st, "random.getstate() moved")
        # F4: the tried-memo clears on a world switch (reset_town_memos) and a building is
        # tried only once backfill found nothing to do for it (or offered twice and still empty)
        god._RAISE_TRIED["ghost"] = {"x"}
        god._RAISE_OFFERED["ghost"] = {"x"}
        from db import idle_engine as _ie
        _ie.reset_town_memos()
        check("RR8: reset_town_memos empties the raise's memos",
              not god._RAISE_TRIED and not god._RAISE_OFFERED,
              f"{god._RAISE_TRIED} {god._RAISE_OFFERED}")
        god._RAISE_TRIED.clear()
        god._RAISE_OFFERED.clear()
        del cb
        dbB.close()

        # a fresh copy: a building that took people is NOT tried (it ran, it was not nothing)
        dbC, cc = _open(paths["a"])
        try:
            os.remove(god.layout_path(sid))
        except OSError:
            pass
        god._RAISE_TRIED.clear()
        god._RAISE_OFFERED.clear()
        # (world A's file holds the raised town already: clear its people by raising a different, unbuilt town)
        sid2 = _unbuilt_town(cc)
        if sid2:
            _lay_charter(cc, sid2)
            before = set(god._RAISE_TRIED.get(sid2, ()))
            _rnd.seed(20261113)
            _st2 = _rnd.getstate()
            for _bid in god._unpeopled_structures(cc, sid2)[:3]:
                god.backfill_structure_occupants(cc, _bid)
            check("RR7b: peopling buildings (houses and workshops) leaves the global generator untouched",
                  _rnd.getstate() == _st2, "random.getstate() moved")
            god.raise_town(cc, sid2, budget_s=3.0)
            tried = god._RAISE_TRIED.get(sid2, set())
            peopled = {b for b, n in _souls_by_building(cc, sid2).items() if n}
            check("RR9: a building that was peopled is never marked tried by its first offer",
                  not (tried & peopled) and not before, f"tried&peopled={list(tried & peopled)[:3]}")
            # RR10 (second review F4): `left` falls only for a building settled for good. A last
            # building that THROWS is still owed: done must not come early (the ride would mark
            # the town raised ahead and run the finishing on a building never peopled).
            _o_un, _o_bf = god._unpeopled_structures, god.backfill_structure_occupants
            god._unpeopled_structures = lambda _c, _s: ["probe_rr10_bid"]
            def _boom(_c, _b):
                raise RuntimeError("probe: the last building throws")
            god.backfill_structure_occupants = _boom
            god._RAISE_TRIED.pop(str(sid2), None)
            god._RAISE_OFFERED.pop(str(sid2), None)
            try:
                r_first = god.raise_town(cc, sid2)
                r_second = god.raise_town(cc, sid2)
            finally:
                god._unpeopled_structures, god.backfill_structure_occupants = _o_un, _o_bf
            check("RR10: a last building that throws leaves the town NOT done (left 1); settled "
                  "after its second offer, then done",
                  r_first.get("done") is False and r_first.get("left") == 1
                  and r_second.get("done") is True and r_second.get("left") == 0,
                  f"first={r_first} second={r_second}")
        else:
            print("  (RR9 skipped: no second unbuilt Town)")
        del cc
        dbC.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    print("=== raise_ride probe ===")
    src = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or world_paths.db_file()
    run_probe(src)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
