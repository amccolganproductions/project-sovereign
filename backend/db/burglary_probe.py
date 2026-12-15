"""
burglary_probe.py - scarcity v2.19 item 8: hoards draw thieves.

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe burglary_probe

  A  chance(): proportional to the purse, weighed up by a shown Greedy trait and a known usury deed
  B  month_pass: a very rich soul is burgled by an existing soul of his own county (an adult
     commoner, never himself); the take is a keyed share of the purse; it moves CHAR -> CHAR
     (the thief gains exactly what he lost); the housebreak deed names the thief as its actor and
     the victim as its victim, and the victim knows THAT it happened (not by whom)
  C  conservation: all the coin in the world (every purse and every title chest) is unchanged
  D  replay: the same month again changes nothing (the cursor), and with the cursor wiped the
     month's burglary of him is still struck once (the deed stands, so the coin does not move twice)
  E  a soul under the hoard line is never read; nobody is burgled on a month of no hit
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import burglary as bg  # noqa: E402
from db import deeds  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db.schedule_model import CLERGY_ROLES  # noqa: E402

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


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def gold(conn, cid):
    return int(one(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})[0])


def world_coin(conn):
    return (int(one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0)
            + int(one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0] or 0))


def main():
    print("=== burglary probe (scarcity v2.19 item 8) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


def run(conn):
    fe.ensure_schema(conn)
    deeds.configure(conn)

    # ---------------------------------------------------------------- A
    print("A. the chance")
    g = bg.HOARD_LINE_D
    check("P_MONTH at the line", abs(bg.chance(g, False, False) - bg.P_MONTH) < 1e-9)
    check("in proportion to the purse above it", abs(bg.chance(5 * g, False, False) - 5 * bg.P_MONTH) < 1e-9)
    check("a shown Greedy trait weighs it up", bg.chance(g, True, False) > bg.chance(g, False, False))
    check("a known usury deed weighs it up more", bg.chance(g, False, True) > bg.chance(g, True, False))
    check("both together multiply", abs(bg.chance(g, True, True) - bg.P_MONTH * bg.P_GREEDY * bg.P_USURY) < 1e-9)
    check("it is a probability", bg.chance(10 ** 9, True, True) <= bg.P_MAX)

    # the cast: a rich victim in a county that has an adult commoner (the thief), a poor one beside him
    clergy_free = []
    for cid, home, roles in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                       "AND NOT 'Player' IN c.roles AND coalesce(c.home_id, '') <> '' "
                                       "AND coalesce(c.is_noble, false) = false "
                                       "RETURN c.id, c.home_id, c.roles ORDER BY c.id LIMIT 500"):
        if not ({str(r) for r in (roles or [])} & CLERGY_ROLES):
            clergy_free.append((cid, home))
    homes = bg._counties_of(conn, [h for _c, h in clergy_free])
    today_ord = (one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]).toordinal()
    th = bg._thieves(conn, set(homes.values()), today_ord, skip=set())
    victim = next((c for c, h in clergy_free if homes.get(h) and len(th.get(homes[h]) or []) >= 3), None)
    check("setup: a soul whose county has commoners who could do it", bool(victim), str(len(clergy_free)))
    if not victim:
        return
    vhome = next(h for c, h in clergy_free if c == victim)
    vcounty = homes[vhome]
    poor = next(c for c, h in clergy_free if c != victim and homes.get(h) == vcounty)
    BIG = 5_000_000
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.visible_traits = ['Greedy']", {"c": victim, "g": BIG})
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": poor, "g": bg.HOARD_LINE_D - 1})

    # ---------------------------------------------------------------- B / C
    print("\nB. a month of burglary")
    state = fe._load_state(conn)
    coin0 = world_coin(conn)
    ev, d_hit, mk_hit = None, None, None
    for k in range(6):
        d = datetime.date(1066, 1 + k, 1)
        out = bg.month_pass(conn, state, {}, d, d.toordinal())
        mine = [e for e in out.get("events", []) if e["victim"] == victim]
        if mine:
            ev, d_hit, mk_hit = mine[0], d, bg.mkey_of(d)
            break
    check("the very rich soul is burgled within a few months", ev is not None, str(out))
    if not ev:
        return
    thief = ev["thief"]
    check("the thief is another soul, an adult commoner of his own county",
          thief != victim and thief in {c for c, _w in th.get(vcounty) or []}, thief)
    check("the take is a keyed share of the purse (5% to 25%)",
          0.05 * BIG - 1 <= ev["take"] <= 0.25 * BIG + 1, str(ev["take"]))
    check("the victim lost it", gold(conn, victim) == BIG - ev["take"], str(gold(conn, victim)))
    d_row = one(conn, "MATCH (a:Character)-[e:INVOLVED_IN]->(x:Deed {id: $d}) WHERE e.role = 'actor' RETURN a.id, x.kind, x.victim_id",
                {"d": ev["deed"]})
    check("the housebreak deed names the thief as actor and the victim", d_row is not None
          and d_row[0] == thief and d_row[1] == "housebreak" and d_row[2] == victim, str(d_row))
    kn = one(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(x:Deed {id: $d}) RETURN k.via",
             {"c": victim, "d": ev["deed"]})
    check("the victim knows it happened, not by whom (saw_unknown)", kn is not None and kn[0] == "saw_unknown", str(kn))
    check("no soul under the line was read: the poor soul's purse stands",
          gold(conn, poor) == bg.HOARD_LINE_D - 1)
    print("\nC. conservation")
    check("all the coin in the world is unchanged (the thief gained exactly what the victims lost)",
          world_coin(conn) == coin0, f"{coin0} -> {world_coin(conn)}")
    check("the cursor stands on the month", state["burglary"]["month"] == mk_hit and state["burglary"]["log"])

    # ---------------------------------------------------------------- D
    print("\nD. replay")
    snap_v, snap_t = gold(conn, victim), gold(conn, thief)
    again = bg.month_pass(conn, state, {}, d_hit, d_hit.toordinal())
    check("the same month again is inert", again == {} and gold(conn, victim) == snap_v)
    state["burglary"]["month"] = 0                       # the cursor lost (a clobbered save)
    n_deeds = one(conn, "MATCH (x:Deed) WHERE x.kind = 'housebreak' RETURN count(x)")[0]
    out3 = bg.month_pass(conn, state, {}, d_hit, d_hit.toordinal())
    check("with the cursor wiped his burglary of the month is still struck once: the deed stands, the coin does not move again",
          not [e for e in out3.get("events", []) if e["victim"] == victim]
          and gold(conn, victim) == snap_v
          # The thief holds the loot, so on a rich world he may now clear the
          # hoard line / draw a higher chance himself and be struck as a NEW
          # victim in the replayed month (the deed guard is per victim). That
          # loss is his own burglary, not this one moving again.
          and gold(conn, thief) >= snap_t - sum(
              e["take"] for e in out3.get("events", []) if e["victim"] == thief), str(out3))
    check("and no second deed of his", one(conn, "MATCH (x:Deed {id: $d}) RETURN count(x)", {"d": ev["deed"]})[0] == 1)

    # ---------------------------------------------------------------- E
    print("\nE. the poor are not read")
    hits = 0
    for k in range(12):
        d = datetime.date(1067, 1 + (k % 12), 1)
        st2 = {}
        o = bg.month_pass(conn, st2, {}, d, d.toordinal())
        hits += len([e for e in o.get("events", []) if e["victim"] == poor])
    check("a soul a penny under the line is never burgled in a year", hits == 0, str(hits))

    # ---------------------------------------------------------------- F
    print("\nF. the finance month calls it")
    d = datetime.date(1068, 6, 1)
    fin = fe._load_state(conn)
    fe._run_month(conn, d, d.toordinal(), [], fin, econ=None)
    after = fe._load_state(conn)
    check("the month's account strikes the burglary cursor in the saved finance state",
          int((after.get("burglary") or {}).get("month") or 0) == bg.mkey_of(d), str(after.get("burglary")))


if __name__ == "__main__":
    main()
