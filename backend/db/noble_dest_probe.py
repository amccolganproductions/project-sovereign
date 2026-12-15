"""
Headless NPC-destination-sense probe (travel epic M7).

Asserts:
  1. duchy_of — the kingdom_of twin walks containment to the Duchy.
  2. destination_candidates — ranked own-duchy → own-kingdom → afield,
     deduped, capped, home excluded, settlement/village/fort only.
  3. _pick_destination's errand branch — a hostless PLACE comes back.
  4. A real trip builds to an errand place (route + itinerary).
  5. on_arrival for a hostless errand — "puts up at", ledger entry, no
     guest-room requirement.

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\noble_dest_probe.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

BACKEND = os.path.join(os.path.dirname(__file__), "..")
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
# Scratch lives in the per-probe dir the runner hands out
# (SOVEREIGN_PROBE_WORK_DIR), so parallel jobs and concurrent runs never
# share it and a green run leaves no litter behind.
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or os.path.dirname(__file__), "noble_dest_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def main():
    print(f"source world: {SRC_DB}")
    db = kuzu.Database(fresh_world("dest"))
    conn = kuzu.Connection(db)
    try:
        from db.travel_routing import RouteEngine
        from db import noble_travel as nt
        from db.travel_model import duchy_of, kingdom_of
        engine = RouteEngine(conn)
        nt.configure(conn, engine)

        rulers = sorted(nt._rulers(), key=lambda r: r[0])
        home = None
        ruler = None
        for cid, name, tier in rulers:
            f = nt._fort_of(cid)
            if f:
                ruler, home = (cid, name, tier), f
                break
        check("substrate: a landed ruler with a home fort", bool(home))

        # --- 1. duchy_of ------------------------------------------------------
        d = duchy_of(engine, home, {})
        k = kingdom_of(engine, home, {})
        check("duchy_of: resolves a node", bool(d))
        check("duchy_of: the node is a Duchy",
              bool(d) and engine.locations.get(d, {}).get("type") == "Duchy")
        check("duchy_of: distinct from the kingdom", d != k)

        # --- 2. destination_candidates ---------------------------------------
        cands = nt.destination_candidates(ruler[0], home)
        check("candidates: some exist", len(cands) > 0)
        check("candidates: capped", len(cands) <= nt.ERRAND_CAND_CAP)
        check("candidates: home fort excluded",
              all(c["id"] != home for c in cands))
        check("candidates: rings ascend (own duchy first)",
              all(cands[i]["ring"] <= cands[i + 1]["ring"]
                  for i in range(len(cands) - 1)))
        check("candidates: no duplicates",
              len({c["id"] for c in cands}) == len(cands))
        check("candidates: only rideable place types",
              all(engine.locations.get(c["id"], {}).get("type")
                  in ("Settlement", "Village", "Fortification")
                  for c in cands))
        ring0 = [c for c in cands if c["ring"] == 0]
        check("candidates: ring-0 places truly share the duchy",
              all(duchy_of(engine, c["id"], {}) == d for c in ring0))

        # --- 3. the errand branch ---------------------------------------------
        pick = nt._pick_destination(ruler[0], 400000, home, forced="errand")
        check("errand: a destination comes back", pick is not None)
        if pick:
            dest_cid, dest_name, dest_loc, reason = pick
            check("errand: hostless (dest_cid None)", dest_cid is None)
            check("errand: reason is 'errand'", reason == "errand")
            check("errand: the place is not home", dest_loc != home)
            check("errand: the place is a candidate",
                  dest_loc in {c["id"] for c in cands})

        # --- 4. a real trip builds to an errand place --------------------------
        built = None
        for c in cands:
            row = nt._build_trip(
                ruler[0], ruler[1], ruler[2], home, c["id"], "npc_visit",
                "trip_probe_m7", {"leader": ruler[0], "companions": [],
                                  "guards": []},
                {"leader": ruler[0], "name": ruler[1], "tier": ruler[2],
                 "reason": "errand", "home": home, "dest": c["id"],
                 "host": None, "stay_days": 2, "guards": [],
                 "companions": [], "home_locs": {}, "beds": {}})
            if row:
                built = (c, row)
                break
        check("trip: a route + itinerary builds to an errand place",
              built is not None)
        if built:
            check("trip: rides as v2 auto", built[1]["v"] == 2
                  and built[1]["auto"] is True)

        # --- 5. hostless arrival ------------------------------------------------
        if built:
            c, row = built
            events = []
            nt.on_arrival(conn, row, events, 400001)
            # No line (2026-09-23): a guest putting up at some other hall is
            # nothing the lord sees.
            check("arrival: no omniscient flavor line",
                  not any("puts up at" in e for e in events))
            visits = nt._load_visits()
            check("arrival: the visit ledger records the errand",
                  any(v.get("leader") == ruler[0]
                      and v.get("reason") == "errand" for v in visits))
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
