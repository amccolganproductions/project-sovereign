"""
merchant_purse_probe.py - scarcity tuning 2: the traders' monthly spending (db/merchant_purse.py).
Run via run_probes.py --probe merchant_purse_probe (a pristine world copy).

  A. a living trader over the stake spends SPEND_PCT of the excess: half to the Count of the
     county he lives in (a transfer), half to that county's common folk (folk_d, scarcity v2.15 B -
     it used to leave the map); a replayed month is a no-op; a trader under the stake and a dead
     one are untouched; no coin is minted
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import merchant_purse as mp  # noqa: E402
from db import tolls  # noqa: E402
from db import econ  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def gold(conn, cid):
    return int(rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])


def tgold(conn, tid):
    return int(rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})[0][0])


def main():
    print("merchant_purse_probe: scarcity tuning 2")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    # three living souls in one county with a Count: a rich trader, a poor one, a dead one
    pick = None
    for county, tid in rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                                  "(k:LocationNode {type: 'County'}) RETURN k.id, t.id ORDER BY k.id"):
        souls = rows(conn, "MATCH (k:LocationNode {id: $k})-[:CONTAINS*1..4]->(l:LocationNode)"
                           "<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false "
                           "AND NOT ('Player' IN c.roles) RETURN DISTINCT c.id ORDER BY c.id LIMIT 3",
                     {"k": county})
        if len(souls) == 3 and tolls.county_title(conn, county) == tid:
            pick = (county, tid, [s[0] for s in souls])
            break
    check("a county with a Count and three souls is found", bool(pick))
    if not pick:
        print(f"\n=== {PASS} passed, {FAIL} failed ===")
        sys.exit(1)
    county, tid, (rich, poor, dead) = pick
    # only our three are traders over the stake on this copy
    conn.execute("MATCH (c:Character) WHERE 'Merchant' IN c.roles OR 'Shipmaster' IN c.roles "
                 "OR 'Carter' IN c.roles SET c.gold = 0")
    for cid, g, dd in ((rich, 10000, False), (poor, 1000, False), (dead, 9000, True)):
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Merchant'], "
                     "c.gold = $g, c.is_dead = $d", {"c": cid, "g": g, "d": dd})
    lord0 = tgold(conn, tid)
    est = econ.load(conn)
    if not est.get("counties"):  # a fresh world: the econ-seed doctor runs at the game's boot
        from db import world_doctors
        world_doctors._mig_econ_seed(conn)
        est = econ.load(conn)
    check("the county keeps a folk purse in the econ state", county in est.get("counties", {})
          and "folk_d" in est["counties"][county])
    folk0 = int(est["counties"][county].get("folk_d") or 0)
    st = {}
    burned, dues = mp.month_step(conn, st, 400000, "1070-01", econ_st=est)
    spend = int((10000 - mp.SPEND_STAKE_D) * mp.SPEND_PCT)
    half = int(spend * mp.SPEND_DUES_SHARE)
    check("the rich trader spends SPEND_PCT of what he holds above the stake",
          gold(conn, rich) == 10000 - spend, f"{gold(conn, rich)} vs {10000 - spend}")
    check("half of it goes to the Count of his county as dues", tgold(conn, tid) - lord0 == half
          and dues == half, f"{tgold(conn, tid) - lord0} {dues} vs {half}")
    check("the rest is spent in his county (household and crew): it is paid", burned == spend - half, f"{burned}")
    check("... and lands in the county's folk_d, none burnt",
          int(est["counties"][county]["folk_d"]) - folk0 == spend - half,
          f"{est['counties'][county]['folk_d']} vs {folk0}+{spend - half}")
    check("a trader under the stake and a dead one are untouched",
          gold(conn, poor) == 1000 and gold(conn, dead) == 9000)
    b2, d2 = mp.month_step(conn, st, 400001, "1070-01", econ_st=est)
    check("a replayed month is a no-op", b2 == 0 and d2 == 0 and gold(conn, rich) == 10000 - spend)
    b3, _d3 = mp.month_step(conn, st, 400031, "1070-02", econ_st=est)
    check("the next month spends again", b3 > 0 and gold(conn, rich) < 10000 - spend)
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    conn.close()
    db.close()
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
