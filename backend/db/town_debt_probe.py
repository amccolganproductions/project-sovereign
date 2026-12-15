"""
town_debt_probe.py - P10 phase 3: THE BURGESSES' MONEY (db/town_liberties.gather_for_wall / repay_town_debt).

Offline, on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_debt_probe

Fixtures in the lord's seat county; the moneylender is a fixture (finance_loans.moneylenders is stubbed).

  A  rich purses gather the whole share: coin to the county's folk purse, nothing borrowed, no debt
  B  empty purses: nothing gathered, all borrowed from the named lender, town_debt on the blob
     (principal, owed = principal + 10%), coin conserved to the penny
  C  a part-poor town: the pool gives what it can spare, the lender the rest
  D  the same call again moves nothing (idempotent), the same answer comes back
  E  no lender able to pay: refused "no_lender", no coin moves, no debt written
  F  repayment: a month's instalment to the creditor, never more than owed, idempotent in a month, over
     months the debt is paid and REMOVED; coin conserved throughout
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import datetime  # noqa: E402
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
    sys.exit(1 if FAILED else 0)


def main_():
    import main as m
    from db import clergy_gen, finance_loans, matters, purse, render_ride, reeves
    from db import town_liberties as tl
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    from db.probe_fixtures import create_full

    conn = m.conn
    pid = matters.player_id(conn)
    county = render_ride.seat_county(conn, pid) if pid else ""
    if not county:
        print("SKIP: no seat county on this world")
        return _end()
    D0 = datetime.date(1066, 3, 10).toordinal()
    FOLK = (purse.FOLK, county)
    souls = []

    def gold(cid):
        return int(rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])

    def mk_town(tag, golds):
        sid = f"td_{tag}"
        create_full(conn, "LocationNode", {"id": sid, "name": f"Debtby {tag}", "type": "Settlement",
                                           "blob": json.dumps({"kind": "Town"})})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) CREATE (co)-[:CONTAINS]->(v)",
                     {"c": county, "v": sid})
        create_full(conn, "LocationNode", {"id": f"{sid}_h", "name": "House", "type": "Structure",
                                           "width": 30.0, "height": 30.0,
                                           "blob": json.dumps({"charter_category": "Residential"})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)",
                     {"s": sid, "b": f"{sid}_h"})
        ids = []
        for i, g in enumerate(golds):
            cid = f"tdc_{tag}_{i}"
            insert_placeholder_char(conn, cid, f"Soul {i} of {tag}", generate_dob(35, datetime.date.fromordinal(D0)),
                                    "Male", is_noble=False, roles=["Resident"])
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true, c.gold = $g",
                         {"c": cid, "g": int(g)})
            clergy_gen._locate(conn, cid, f"{sid}_h")
            ids.append(cid)
        souls.extend(ids)
        return sid, ids

    def mk_lender(cid, g):
        insert_placeholder_char(conn, cid, "Gerold the Usurer", generate_dob(50, datetime.date.fromordinal(D0)),
                                "Male", is_noble=False, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})
        souls.append(cid)
        return cid

    lender = mk_lender("td_lender", 5000)
    offered = [True]
    pool = [[lender]]                     # who the stub offers, in order (it IGNORES `exclude` on purpose)

    def fake(conn_, need=0, near="", exclude=(), not_council_of=""):
        if not offered[0]:
            return []
        return [{"cid": c, "name": "Gerold the Usurer" if c == lender else c, "gold": gold(c), "county": county,
                 "council_of": ""} for c in pool[0] if gold(c) >= need]
    finance_loans.moneylenders = fake

    def total():
        return sum(gold(c) for c in souls) + purse.balance(conn, FOLK)

    def debts(sid):
        b = json.loads(rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": sid})[0][0])
        return b.get("town_debt") or []

    # A: rich
    sid, ids = mk_town("rich", [400] * 5)
    t0, f0 = total(), purse.balance(conn, FOLK)
    r = tl.gather_for_wall(conn, sid, 600, county, D0, "td_holder")
    check("A.1 rich purses gather the whole share, nothing borrowed",
          r["ok"] and r["gathered_d"] == 600 and r["borrowed_d"] == 0 and not r["creditor_cid"], str(r))
    check("A.2 ...the coin is in the county's folk purse, conserved, no debt",
          purse.balance(conn, FOLK) - f0 == 600 and total() == t0 and debts(sid) == [], str(debts(sid)))

    # B: empty
    sid2, ids2 = mk_town("empty", [0] * 5)
    t0, f0, l0 = total(), purse.balance(conn, FOLK), gold(lender)
    r = tl.gather_for_wall(conn, sid2, 500, county, D0, "td_holder")
    d = debts(sid2)
    check("B.1 empty purses: all 500 borrowed from the named lender",
          r["ok"] and r["gathered_d"] == 0 and r["borrowed_d"] == 500 and r["creditor_cid"] == lender, str(r))
    check("B.2 ...the town owes him principal + a tenth, named, on its blob",
          len(d) == 1 and d[0]["creditor_cid"] == lender and d[0]["creditor_name"] == "Gerold the Usurer"
          and d[0]["principal_d"] == 500 and d[0]["owed_d"] == 550 and d[0]["for"] == "wall", str(d))
    check("B.3 ...his coin is in the folk purse, the whole world unchanged to the penny",
          purse.balance(conn, FOLK) - f0 == 500 and l0 - gold(lender) == 500 and total() == t0)

    # C: part-poor
    sid3, ids3 = mk_town("part", [100, 50, 0, 0, 0])
    t0, f0 = total(), purse.balance(conn, FOLK)
    r = tl.gather_for_wall(conn, sid3, 400, county, D0, "td_holder")
    check("C.1 the pool gives what it can spare (0.6 of each purse = 90), the lender the rest",
          r["ok"] and r["gathered_d"] == 90 and r["borrowed_d"] == 310, str(r))
    check("C.2 ...the folk purse got the whole 400, coin conserved, the people paid pro rata",
          purse.balance(conn, FOLK) - f0 == 400 and total() == t0 and gold(ids3[0]) == 40 and gold(ids3[1]) == 20)

    # D: idempotent
    t0, f0 = total(), purse.balance(conn, FOLK)
    r2 = tl.gather_for_wall(conn, sid3, 400, county, D0, "td_holder")
    check("D.1 the same call again moves nothing and answers the same",
          r2["ok"] and r2["borrowed_d"] == 310 and total() == t0 and purse.balance(conn, FOLK) == f0
          and len(debts(sid3)) == 1, str(r2))

    # E: no lender
    sid4, _ids4 = mk_town("nolend", [0] * 5)
    offered[0] = False
    t0, f0 = total(), purse.balance(conn, FOLK)
    r = tl.gather_for_wall(conn, sid4, 300, county, D0, "td_holder")
    check("E.1 no lender able to pay: refused, nothing moves, no debt",
          not r["ok"] and r["reason"] == "no_lender" and total() == t0 and purse.balance(conn, FOLK) == f0
          and debts(sid4) == [], str(r))
    offered[0] = True

    # F: repayment (town 'empty' owes 550; instalment 46; its people hold nothing -> pay nothing yet)
    t0 = total()
    check("F.1 a town whose people hold nothing pays nothing, the debt stands",
          tl.repay_town_debt(conn, sid2, D0 + 30) == 0 and total() == t0 and debts(sid2)[0]["owed_d"] == 550)
    for c in ids2:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 200", {"c": c})
    t0, l0 = total(), gold(lender)
    p1 = tl.repay_town_debt(conn, sid2, D0 + 60)
    check("F.2 a month's instalment (a twelfth of 550) goes to the creditor, coin conserved",
          p1 == 46 and gold(lender) - l0 == 46 and debts(sid2)[0]["owed_d"] == 504 and total() == t0, str(p1))
    check("F.3 ...the same month again pays nothing", tl.repay_town_debt(conn, sid2, D0 + 65) == 0
          and debts(sid2)[0]["owed_d"] == 504)
    paid, mo = p1, 3
    while debts(sid2) and mo < 40:
        paid += tl.repay_town_debt(conn, sid2, D0 + 30 * mo)
        mo += 1
    check("F.4 over the months the whole 550 is repaid, never more, and the paid debt is removed",
          paid == 550 and debts(sid2) == [] and total() == t0, f"paid {paid}")

    def set_debts(sid_, ds):
        b = json.loads(rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.blob", {"i": sid_})[0][0])
        b["town_debt"] = ds
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": sid_, "b": json.dumps(b)})
        tl.reset_memo()

    def debt(cred, principal, owed):
        return {"creditor_cid": cred, "creditor_name": cred, "principal_d": principal, "owed_d": owed,
                "day": D0, "for": "wall"}

    # G: the richest townsman is offered as the lender too: he gives his share, an outsider lends the rest
    sid5, ids5 = mk_town("lendtown", [3000, 0, 0, 0, 0])
    pool[0] = [ids5[0], lender]
    t0, l0 = total(), gold(lender)
    r = tl.gather_for_wall(conn, sid5, 2500, county, D0, "td_holder")
    check("G.1 a townsman is never the lender: he gives his 0.6 (1800), the outsider lends the 700",
          r["ok"] and r["creditor_cid"] == lender and r["gathered_d"] == 1800 and r["borrowed_d"] == 700
          and gold(ids5[0]) == 1200 and l0 - gold(lender) == 700 and total() == t0, str(r))
    sid6, ids6 = mk_town("onlytown", [2000, 0, 0, 0, 0])
    pool[0] = [ids6[0]]
    t0, g0 = total(), gold(ids6[0])
    r = tl.gather_for_wall(conn, sid6, 1900, county, D0, "td_holder")
    check("G.2 the only lender offered is a townsman: refused, nothing moves",
          not r["ok"] and r["reason"] == "no_lender" and total() == t0 and gold(ids6[0]) == g0
          and debts(sid6) == [], str(r))
    pool[0] = [lender]

    # H: the creditor lives in the town: the others pay him, he never pays himself
    sid7, ids7 = mk_town("credtown", [1000, 200, 200, 200, 200])
    set_debts(sid7, [debt(ids7[0], 500, 550)])
    t0, g0 = total(), gold(ids7[0])
    p = tl.repay_town_debt(conn, sid7, D0 + 30)
    check("H.1 a creditor who is a townsman is not asked to pay himself: he gains the whole instalment",
          p == 46 and gold(ids7[0]) - g0 == 46 and debts(sid7)[0]["owed_d"] == 504 and total() == t0, str(p))

    # I: a dead creditor - his widow takes the debt; with no heir it is forgiven
    sid8, _ids8 = mk_town("deadtown", [500] * 5)
    dead, widow = mk_lender("td_dead", 0), mk_lender("td_widow", 0)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dead})
    try:
        conn.execute("CREATE REL TABLE WIDOW_OF (FROM Character TO Character, wed DATE)")
    except Exception:
        pass
    conn.execute("MATCH (w:Character {id: $w}), (d:Character {id: $d}) CREATE (w)-[:WIDOW_OF]->(d)",
                 {"w": widow, "d": dead})
    set_debts(sid8, [debt(dead, 500, 550)])
    t0 = total()
    p = tl.repay_town_debt(conn, sid8, D0 + 30)
    d8 = debts(sid8)
    check("I.1 a dead creditor's debt passes to his widow, who is paid the instalment",
          p == 46 and gold(widow) == 46 and gold(dead) == 0 and d8 and d8[0]["creditor_cid"] == widow
          and d8[0]["owed_d"] == 504 and total() == t0, f"{p} {d8}")
    orphan = mk_lender("td_orphan", 0)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": orphan})
    sid9, _ids9 = mk_town("orphtown", [500] * 5)
    set_debts(sid9, [debt(orphan, 500, 550)])
    t0 = total()
    p = tl.repay_town_debt(conn, sid9, D0 + 30)
    check("I.2 a dead creditor with no heir: the debt is forgiven, nothing paid",
          p == 0 and debts(sid9) == [] and gold(orphan) == 0 and total() == t0, f"{p} {debts(sid9)}")

    # J: two debts, one month: paying the first off never exposes the second to a second instalment
    sid10, _ids10 = mk_town("twodebt", [500] * 5)
    set_debts(sid10, [debt(lender, 100, 10), debt(lender, 500, 550)])
    t0 = total()
    p1 = tl.repay_town_debt(conn, sid10, D0 + 30)
    p2 = tl.repay_town_debt(conn, sid10, D0 + 31)
    d10 = debts(sid10)
    check("J.1 the first debt is paid off; the second waits for the next month",
          p1 == 10 and p2 == 0 and len(d10) == 1 and d10[0]["owed_d"] == 550 and total() == t0, f"{p1} {p2} {d10}")
    p3 = tl.repay_town_debt(conn, sid10, D0 + 60)
    check("J.2 ...and is paid the next month", p3 == 46 and debts(sid10)[0]["owed_d"] == 504, str(p3))

    # K: a v1 Settlement (no layout_version) holding a debt is repaid by the monthly town pass
    from db import town_growth
    sid11, _ids11 = mk_town("v1town", [500] * 5)
    set_debts(sid11, [debt(lender, 500, 550)])
    t0, l0 = total(), gold(lender)
    town_growth.month_step(conn, {}, {}, {}, datetime.date.fromordinal(D0 + 90), only={sid11})
    check("K.1 the monthly pass repays a v1 Settlement's debt",
          gold(lender) - l0 == 46 and debts(sid11)[0]["owed_d"] == 504 and total() == t0, str(debts(sid11)))
    return _end()


if __name__ == "__main__":
    main_()
