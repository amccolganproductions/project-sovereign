"""
Lifecycle pacing probe (death epic M6): fast-forward the daily pass for
SOVEREIGN_PROBE_YEARS game-years (default 5) and assert the demography
holds — the world neither empties nor drowns in cradles, titles never sit
on corpses, nobody under 50 dies of old age, and the deathbed telegraph
dominates the unheralded strike.

Run under the wrapper (temp world copy; safe while the server runs):
    powershell -File backend\\db\\run_probe.ps1 lifecycle_probe.py
"""
import faulthandler
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

# Watchdog: a healthy year finishes well inside 30 min; if the loop ever
# stalls that long, dump every thread's stack to stderr so a dead run
# leaves an autopsy. Re-armed at each heartbeat below.
WATCHDOG_S = 1800
faulthandler.enable()

import kuzu  # noqa: E402

from db import death_engine as dth  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import world_paths  # noqa: E402

# 5 game-years by default (user, 2026-10-23: the 20-year run outgrew the
# runner's 40-minute limit at ~145 s per game-year); set
# SOVEREIGN_PROBE_YEARS=20 for the long demography sweep.
YEARS = int(os.environ.get("SOVEREIGN_PROBE_YEARS", "5"))
POP_BAND = (0.75, 1.35)   # tolerated drift over the whole run

PASS, FAIL = 0, 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def count(conn, q, p=None):
    return rows(conn, q, p)[0][0]


def main():
    print(f"=== lifecycle pacing probe: {YEARS} game-years ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    dth.ensure_schema(conn)
    de.ensure_schema(conn)
    lc.configure(conn)
    # Mirror the production boot: the religion doctor always runs before any
    # tick — without it, pre-epic commoners are faithless and the same-faith
    # matchmaker (religion epic M8) idles, understating marriages/births.
    try:
        from db import religion as _religion
        from db import religion_mechanics as _rm
        _rm.ensure_schema(conn)
        _religion.ensure_religions(conn)
        _religion.ensure_state_religions(conn)
        _religion.ensure_character_faiths(conn)
    except Exception as exc:
        print(f"  religion doctor skipped: {exc}")

    start_alive = count(conn, "MATCH (c:Character) "
                              "WHERE coalesce(c.is_dead, false) = false "
                              "AND coalesce(c.is_placeholder, true) IN "
                              "[true, false] RETURN count(c)")
    today = de.now_abs(conn) // 1440
    print(f"  population {start_alive}, starting day {today}")

    t0 = time.time()
    faulthandler.dump_traceback_later(WATCHDOG_S, repeat=True)
    total_days = YEARS * 365
    for i in range(1, total_days + 1):
        if i % 30 == 0:
            # The world fold (db/world_fold.py): close + reopen the Database every
            # 30 days (a long-lived one slows 6-10x; CHECKPOINT is forbidden, Law #12).
            import gc
            conn.__dict__.pop("_sov_stmt_cache", None)
            gc.collect()
            conn.close()
            db.close()
            db = kuzu.Database(world_paths.db_file())
            conn = kuzu.Connection(db)
            lc.configure(conn)
        lc.daily_pass(conn, today + i, [])
        if i % 91 == 0:
            # Heartbeat: re-arm the watchdog and leave a pulse in the log
            # so a stall is visible within a quarter, not a whole year.
            faulthandler.cancel_dump_traceback_later()
            faulthandler.dump_traceback_later(WATCHDOG_S, repeat=True)
            if i % 365 != 0:
                print(f"    .. day {i}/{total_days} ({time.time() - t0:.0f}s)")
        if i % 365 == 0:
            alive = count(conn, "MATCH (c:Character) WHERE "
                                "coalesce(c.is_dead, false) = false "
                                "RETURN count(c)")
            state = lc._load_state(conn)
            deaths = state.get("stats", {}).get("deaths", {})
            births = state.get("stats", {}).get("births", 0)
            print(f"  year {i // 365:>2}: alive={alive} births={births} "
                  f"deaths={deaths} ({time.time() - t0:.0f}s)")
    faulthandler.cancel_dump_traceback_later()

    state = lc._load_state(conn)
    stats = state.get("stats", {})
    deaths = stats.get("deaths", {})
    end_alive = count(conn, "MATCH (c:Character) "
                            "WHERE coalesce(c.is_dead, false) = false "
                            "RETURN count(c)")
    dead_total = count(conn, "MATCH (c:Character) "
                             "WHERE coalesce(c.is_dead, false) RETURN count(c)")
    print(f"  final: alive={end_alive} dead={dead_total} stats={stats}")

    # 1. Population band.
    ratio = end_alive / max(1, start_alive)
    check(f"population within band {POP_BAND}",
          POP_BAND[0] <= ratio <= POP_BAND[1], f"ratio {ratio:.2f}")

    # 2. No title ever rests on a corpse.
    dead_holders = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                              "WHERE coalesce(c.is_dead, false) "
                              "RETURN c.id, t.id")
    check("no dead title holders", not dead_holders, str(dead_holders[:3]))

    # 3. Old age never takes the young.
    young_old_age = rows(
        conn,
        "MATCH (c:Character) WHERE c.death_cause = 'old_age' "
        "AND c.dob IS NOT NULL AND c.died_on IS NOT NULL "
        "RETURN c.id, c.dob, c.died_on")
    bad = [r for r in young_old_age
           if (r[2].year - r[1].year - ((r[2].month, r[2].day) <
                                        (r[1].month, r[1].day)))
           < lc.OLD_AGE_MIN_AGE]
    check("zero old-age deaths under 50", not bad, str(bad[:3]))

    # 4. The telegraph dominates: sickbed deaths outnumber unheralded ones.
    check("deathbed telegraph dominates",
          deaths.get("illness", 0) > deaths.get("old_age", 0),
          str(deaths))

    # 5. Newborn integrity, sampled.
    newborns = rows(conn, "MATCH (m:Character)-[:IS_PARENT_OF]->(k:Character) "
                          "WHERE k.id STARTS WITH 'ch_' "
                          "RETURN DISTINCT k.id LIMIT 25")
    bad_kids = []
    for (kid,) in newborns:
        n_par = count(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->"
                            "(k:Character {id: $k}) RETURN count(DISTINCT p)",
                      {"k": kid})
        n_loc = count(conn, "MATCH (k:Character {id: $k})-[:LOCATED_IN]->"
                            "(l:LocationNode) RETURN count(l)", {"k": kid})
        alive_flag = rows(conn, "MATCH (k:Character {id: $k}) RETURN "
                                "coalesce(k.is_dead, false)", {"k": kid})[0][0]
        if n_par < 1 or (n_loc < 1 and not alive_flag is True):
            bad_kids.append((kid, n_par, n_loc))
    check("newborns fully wired (sample)", not bad_kids, str(bad_kids[:3]))

    # 6. The ledger agrees with the graves (lifecycle causes only).
    lifecycle_dead = count(
        conn, "MATCH (c:Character) WHERE c.death_cause IN "
              "['old_age', 'illness', 'childbirth'] RETURN count(c)")
    ledger = (deaths.get("old_age", 0) + deaths.get("illness", 0)
              + deaths.get("childbirth", 0))
    check("ledger matches graves", lifecycle_dead >= ledger > 0,
          f"graves {lifecycle_dead} vs ledger {ledger}")

    print(f"=== {PASS} passed, {FAIL} failed ({time.time() - t0:.0f}s) ===")
    del conn
    del db
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
