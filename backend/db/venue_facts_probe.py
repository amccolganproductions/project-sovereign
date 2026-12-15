"""What the keeper of an inn knows of their own house (Living Inn, venue_facts).

F1  a county Traveler's Inn, raised the ordinary way: its keeper standing in
    the taproom gets the house lines (YOUR HOUSE, prices, beds), each clipped
    to 140 and with no quoted speech (the prompt law: facts, never sample lines)
F2  anyone who does not work the house gets nothing; nor does the keeper
    standing outside it
F3  prices: gentry dearer than common, never below 1d; a coaching inn dearer
    than an alehouse in the same county
F4  the free-chamber count reads the ledger: a held chamber is not free

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe venue_facts_probe
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def run(conn):
    from db import generate_on_demand as god
    from db import lodging
    from db import trade_catalog as tc
    from db import venue_facts as vf
    from db import venues

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    inns = rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                "RETURN p.id ORDER BY p.id")
    check("the world has a Traveler's Inn", bool(inns))
    if not inns:
        return
    poi = inns[0][0]
    god.ensure_poi_structures(conn, poi)
    sids = rows("MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id", {"p": poi})
    sid = None
    for (cand,) in sids:
        if venues.venue_of(conn, cand):
            sid = cand
            break
    check("the inn's building is a venue", sid is not None)
    if not sid:
        return
    taproom = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                   "WHERE r.type = 'Room' AND r.name = 'Taproom' RETURN r.id ORDER BY r.id",
                   {"s": sid})
    check("the inn has a Taproom", bool(taproom))
    staff = rows("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                 "RETURN c.id, c.roles ORDER BY c.id", {"s": sid})
    keeper = next((cid for cid, roles in staff
                   if any("keeper" in str(r).lower() for r in (roles or []))), None)
    check("the inn has a keeper", keeper is not None, str(staff))
    if not (taproom and keeper):
        return
    tap = taproom[0][0]

    # F1
    lines = vf.house_facts(conn, keeper, tap)
    check("F1 the keeper in the taproom gets house lines", bool(lines))
    check("F1 YOUR HOUSE leads", bool(lines) and lines[0].startswith("YOUR HOUSE:"), str(lines[:1]))
    check("F1 prices and beds are stated",
          any(l.startswith("THE HOUSE'S PRICES:") for l in lines)
          and any(l.startswith("BEDS:") for l in lines), str(lines))
    check("F1 every line is clipped to 140", all(len(l) <= 140 for l in lines))
    check("F1 no quoted speech in the lines", not any('"' in l for l in lines))

    # F2
    other = rows("MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
                 "RETURN c.id ORDER BY c.id")
    stranger = next((r[0] for r in other if r[0] not in {s[0] for s in staff}), None)
    check("F2 a soul who does not work the house gets nothing",
          stranger is not None and vf.house_facts(conn, stranger, tap) == [])
    elsewhere = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.name = 'Great Hall' "
                     "RETURN r.id ORDER BY r.id")
    if elsewhere:
        check("F2 the keeper outside the house gets nothing",
              vf.house_facts(conn, keeper, elsewhere[0][0]) == [])

    # F3
    common = vf.price(conn, sid, "room_private")
    gentry = vf.price(conn, sid, "room_private", gentry=True)
    check("F3 gentry pay dearer than common", gentry > common, f"{gentry} vs {common}")
    check("F3 never below a penny", vf.price(conn, sid, "ale_cup") >= 1)
    qk = tc.price_quarter_key(vf._today(conn))
    county = vf._county_of(conn, sid)
    lo = tc.price_of("roast", county, qk, 1.0, venues.PROFILES["alehouse"]["grade_mult"])
    hi = tc.price_of("roast", county, qk, 1.0, venues.PROFILES["coaching_inn"]["grade_mult"])
    check("F3 a coaching inn dearer than an alehouse", hi > lo, f"{hi} vs {lo}")
    g_lines = vf.house_facts(conn, keeper, tap, gentry=True)
    check("F3 the gentry pricing is stated as fact",
          any("gentry" in l for l in g_lines))

    # F4
    rooms = lodging._rooms_of(conn, sid)
    chambers = list(rooms.get("private") or []) + ([rooms["best"]] if rooms.get("best") else [])
    if chambers:
        def free_count(ls):
            for l in ls:
                if l.startswith("BEDS:") and " of " in l:
                    return int(l.split(" of ")[0].rsplit(" ", 1)[-1])
            return None
        before = free_count(vf.house_facts(conn, keeper, tap))
        now = lodging.now_abs(conn)
        lodging.book(sid, chambers[0], keeper, [keeper], now - 5, now + 600, 1, conn=conn)
        after = free_count(vf.house_facts(conn, keeper, tap))
        check("F4 a held chamber is not free", before is not None and after == before - 1,
              f"{before} -> {after}")


def main():
    work = tempfile.mkdtemp(prefix="venue_facts_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "venue_facts_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            del conn
            del db
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
