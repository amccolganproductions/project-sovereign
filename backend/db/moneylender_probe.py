"""
moneylender_probe.py - scarcity v2.19 items 7 (the moneylender) and 3 (usury).

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe moneylender_probe

  A  finance_loans.moneylenders: a rich soul with a shown Greedy trait (greed >= MISER_GREED) is
     found; a rich soul of the same purse who is open-handed, a rich priest, a rich merchant and a
     rich titleholder are NOT; a purse that cannot cover the pound he keeps back is not
  B  the lord's offers carry a "moneylender" row backed by that soul's OWN purse (capacity =
     purse less MONEYLENDER_KEEP_D); take(): principal leaves HIS purse for the title (the sum of
     the two purses is unchanged: no coin made or burnt), the OWES_DEBT edge is "loan:moneylender"
     to him, a loan he cannot cover is refused and nothing is struck
  C  the loan is a USURY deed: the lender is its actor, the lord (the borrower) KNOWS it, a replay
     of the record makes no second deed, and a loan of USURY_GRAVE_D or more is stamped severity 6
     (a penance's reason); the deed has no crime key
  D  month_step accrues 3 per cent and settle credits the instalment to the MONEYLENDER's purse
  E  a missed quarter day is carried by consume_flags for a moneylender (letter, shire, credit
     closed) with no KeyError, and the gage pays HIM
  F  ruler_ai._pick_lender considers him (a miser, from the batched read) and a second pick the
     same month sees his purse already reduced; usury_for_loans records the NPC project loan's
     usury (a merchant-roster lender commits none)
"""
import datetime
import math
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
from db import deeds  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_loans as fl  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import purse  # noqa: E402
from db import ruler_ai as ra  # noqa: E402
from db import temperament  # noqa: E402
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


def title_gold(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.gold, 0)", {"i": tid})[0])


def set_gold(conn, cid, n):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(n)})


def make_rich(conn, cid, n, traits):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.visible_traits = $t",
                 {"c": cid, "g": int(n), "t": list(traits)})


def ctx_for(d):
    return {"day_ord": d.toordinal(), "date": d, "year": d.year, "month": d.month, "h01": fe.h01}


def main():
    print("=== moneylender probe (scarcity v2.19: the moneylender and usury) ===")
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
    je.configure(conn)
    deeds.configure(conn)
    from db import merchant_purse

    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    tid = one(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id", {"p": pid})[0]
    title = fl._held_title(conn, pid, tid)
    home = fl._home_county(conn, title)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date(1066, 1, 1)})
    today = purse._today_ord(conn)

    # the cast: ordinary souls (not the player, not nobles, not titled), picked in id order
    titled = {r[0] for r in rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT h.id")}
    pool = []
    for cid, roles in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                 "AND NOT 'Player' IN c.roles AND coalesce(c.is_noble, false) = false "
                                 "RETURN c.id, c.roles ORDER BY c.id LIMIT 300"):
        rs = {str(r) for r in (roles or [])}
        if cid in titled or rs & CLERGY_ROLES or rs & set(merchant_purse.TRADER_ROLES):
            continue
        pool.append(cid)
    # M4 / D1 (55130ebf): a lord's own court (his household earners, attendants, councillors) lends to him at the
    # courtesy rate with NO usury deed. The usurer's cast must be outside the player's court, which on some worlds
    # holds the first ordinary souls: make the candidates rich, ask the court read, drop whoever it names, put back.
    _golds = {c: gold(conn, c) for c in pool[:60]}
    for c in _golds:
        set_gold(conn, c, 10_000_000)
    _court = {m["cid"] for m in fl.court_lenders(conn, lord=pid)}
    for c, g in _golds.items():
        set_gold(conn, c, g)
    pool = [c for c in pool if c not in _court]
    check("setup: ordinary souls to cast", len(pool) >= 6, str(len(pool)))
    ML, OPEN, POOR, LORD_SOUL = pool[0], pool[1], pool[2], pool[3]
    GREED = ["Greedy", "Callous", "Gluttonous"]
    for cid in (ML, OPEN, POOR):
        set_gold(conn, cid, 0)
    # a priest, a merchant and a titleholder, each rich and greedy
    priest = next((c for c, rl in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                             "RETURN c.id, c.roles ORDER BY c.id")
                   if {str(r) for r in (rl or [])} & CLERGY_ROLES), None)
    merch = next((c for c, rl in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                            "RETURN c.id, c.roles ORDER BY c.id")
                  if {str(r) for r in (rl or [])} & set(merchant_purse.TRADER_ROLES)), None)
    lord_other = next((h for h in sorted(titled) if h != pid), None)

    # ---------------------------------------------------------------- A
    print("\nA. moneylenders()")
    BIG = 10_000_000
    make_rich(conn, ML, BIG, GREED)
    make_rich(conn, OPEN, BIG, ["Generous", "Compassionate"])
    make_rich(conn, POOR, fl.MONEYLENDER_KEEP_D + 10, GREED)           # a purse that cannot lend a pound
    for cid in (priest, merch, lord_other):
        if cid:
            make_rich(conn, cid, BIG, GREED)
    vals = temperament.values_for(conn, [ML, OPEN])
    check("setup: the miser is a miser and the open-handed one is not",
          vals[ML]["greed"] >= 45 and vals[OPEN]["greed"] < 45, str((vals[ML]["greed"], vals[OPEN]["greed"])))
    got = fl.moneylenders(conn, near=home)
    ids = [m["cid"] for m in got]
    check("the miser with a fat purse is a moneylender", ML in ids, str(ids[:5]))
    check("the open-handed rich soul is not", OPEN not in ids)
    check("a miser whose purse cannot cover the pound he keeps is not", POOR not in ids)
    check("a rich priest is not", priest is None or priest not in ids)
    check("a rich merchant is not", merch is None or merch not in ids)
    check("a rich titleholder is not (a lord lends as a neighbour)", lord_other is None or lord_other not in ids)
    check("the player is never one", pid not in ids)
    check("richest first within a county, the borrower's own county before the rest",
          [m["gold"] for m in got if m["county"] == home] ==
          sorted([m["gold"] for m in got if m["county"] == home], reverse=True))

    # ---------------------------------------------------------------- B
    print("\nB. the offer and take()")
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": ML, "h": home})
    state = fe._load_state(conn)
    cs = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}
    check("a moneylender row is offered", "moneylender" in cs, str(sorted(cs)))
    ml_row = cs["moneylender"]
    check("it is the miser we made richest, in the lord's own county", ml_row["cid"] == ML, str(ml_row["cid"]))
    check("his capacity is his own purse less the pound he keeps",
          ml_row["capacity_d"] == BIG - fl.MONEYLENDER_KEEP_D, str(ml_row["capacity_d"]))
    check("the rate is three in the hundred a month", ml_row["rate"] == 0.03)
    P = ml_row["ceiling_d"]
    check("a ceiling of three months' coin render, below his purse", 0 < P < BIG, str(P))
    tg0, lg0 = title_gold(conn, tid), gold(conn, ML)
    r = fl.take(conn, pid, tid, "moneylender", P)
    check("take succeeds", r["ok"], str(r))
    key = r["loan"]["key"]
    check("the principal left HIS purse and reached the title; the two together are unchanged",
          gold(conn, ML) == lg0 - P and title_gold(conn, tid) == tg0 + P
          and gold(conn, ML) + title_gold(conn, tid) == lg0 + tg0,
          f"{lg0}->{gold(conn, ML)} title {tg0}->{title_gold(conn, tid)}")
    e = one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character) WHERE r.case_id = $k "
                  "RETURN b.id, r.pence, r.kind", {"a": pid, "k": key})
    check("the OWES_DEBT edge is loan:moneylender, to him, for the sum", e is not None and e[0] == ML
          and e[1] == P and e[2] == "loan:moneylender", str(e))
    check("a second loan of the kind is refused and nothing is struck",
          not fl.take(conn, pid, tid, "moneylender", 10)["ok"])

    # ---------------------------------------------------------------- C
    print("\nC. the usury deed")
    d1 = rows(conn, "MATCH (c:Character {id: $c})-[e:INVOLVED_IN]->(x:Deed) "
                    "WHERE x.kind = 'usury' AND e.role = 'actor' RETURN x.id, x.severity, x.crime_key",
              {"c": ML})
    check("one usury deed with the lender as its actor", len(d1) == 1, str(d1))
    did = d1[0][0] if d1 else ""
    want_sev = fl.USURY_GRAVE_SEVERITY if P >= fl.USURY_GRAVE_D else 3
    check(f"its severity is {want_sev} for a loan of {P}d (grave from {fl.USURY_GRAVE_D}d)",
          d1 and int(d1[0][1]) == want_sev, str(d1))
    check("no crime key: usury is the church's sin, no court's doom", d1 and (d1[0][2] or "") == "", str(d1))
    knows = one(conn, "MATCH (c:Character {id: $c})-[k:KNOWS_DEED]->(x:Deed {id: $d}) RETURN k.via",
                {"c": pid, "d": did})
    check("the borrower (the lord) knows it", knows is not None, str(knows))
    from db import deed_record
    line = deed_record.render(deeds.get(conn, did), deeds.involved(conn, did), viewer=pid, secret_ok=True)
    check("it reads as a line of the record (a new kind is silently invisible without its template)",
          "usury" in line, repr(line))
    again = fl.record_usury(conn, ML, pid, P, key)
    n = one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0]
    check("a replay of the record finds the same deed and makes no second", again == did and n == 1, f"{again} {n}")
    check("a grave usury would be read by the penance: severity >= PILGRIM_GRAVE_SEVERITY",
          want_sev < 6 or int(d1[0][1]) >= 6)

    # ---------------------------------------------------------------- D
    print("\nD. month_step / settle pay HIM")
    third = math.ceil(P / 3)
    i1 = int(round(P * 0.03))
    state = fe._load_state(conn)
    step = fl.month_step(conn, state, title, ctx_for(datetime.date(1066, 2, 1)))
    check("interest accrues at three per cent and a third falls due",
          step["wanted"] == {key: third + i1}, f"{step['wanted']} vs {third + i1}")
    lg1 = gold(conn, ML)
    st = fl.settle(conn, state, title, {key: third + i1})
    fe._atomic(conn, step["stmts"] + st["stmts"])
    fe._save_state(conn, state)
    check("the instalment and the interest reached the moneylender's purse",
          gold(conn, ML) == lg1 + third + i1, f"{lg1} -> {gold(conn, ML)}")

    # ---------------------------------------------------------------- E
    print("\nE. default")
    state = fe._load_state(conn)
    rec = state["loans"][key]
    state["loan_missed"][key] = today - fl.GRACE_D - 5
    res = fl.consume_flags(conn, state, today)
    check("the missed loan is pressed (a letter, the shire) and the credit closed, no KeyError",
          key in res["pressed"] and state["no_credit"].get(ML) and
          any("shire" in t for t in res["tidings"]), str(res))
    check("the gage is active on the county", state["gage"][key]["active"] is True)
    lg2 = gold(conn, ML)
    ga = fl.gage_apply(conn, state, rec["gage_county"], 50)
    fe._atomic(conn, ga["stmts"])
    check("the gage pays the moneylender", ga["creditor_cid"] == ML and gold(conn, ML) == lg2 + ga["to_creditor"]
          and ga["to_creditor"] > 0, str(ga["to_creditor"]))
    deed_default = one(conn, "MATCH (x:Deed) WHERE x.kind = 'debt_default' AND x.ref_id = $k RETURN x.id", {"k": key})
    check("the default is recorded as a debt_default deed against the lord", deed_default is not None)

    # ---------------------------------------------------------------- F
    print("\nF. the NPC rulers")
    purses = {}
    got = ra._pick_lender(conn, purses, 500, set(), home)
    check("_pick_lender considers him: a miser from the batched read is picked when no merchant is at hand",
          got is not None and got[1].get("moneylender") and got[0] in {m["cid"] for m in fl.moneylenders(conn)},
          str(got))
    check("the read is kept in the month's purses (so a second loan the same month sees the first)",
          "__moneylenders__" in purses and got[0] in purses)
    picked, m = got
    m["gold"] = 0                                    # _borrow takes the coin off the dict it is handed
    got2 = ra._pick_lender(conn, purses, 500, set(), home)
    check("a second pick the same month does not lend his coin twice", got2 is None or got2[0] != picked, str(got2))
    n_before = one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0]
    loans = [{"top": tid, "county": home, "key": "w", "principal": 800, "lender": ML},
             {"top": tid, "county": home, "key": "w2", "principal": 800, "lender": "ch_a_merchant"}]
    made = fl.usury_for_loans(conn, loans, today, merchant_ids=("ch_a_merchant",))
    n_after = one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0]
    check("an NPC project loan from a moneylender records usury; one from a merchant on the roster does not",
          made == 1 and n_after == n_before + 1, f"{made} {n_before}->{n_after}")
    made2 = fl.usury_for_loans(conn, loans, today, merchant_ids=("ch_a_merchant",))
    check("and a replay of the month records nothing new",
          made2 == 1 and one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0] == n_after)
    # ruler_ai.after_commit is where the month's loans reach usury (v2.19 P3): a moneylender's is recorded, a
    # merchant's (the econ roster) is not, and a month with only loans (no descriptors) still runs it
    loans3 = [{"top": tid, "county": home, "key": "w3", "principal": 900, "lender": ML}]
    ra.after_commit(conn, fe._load_state(conn), {"descriptors": [], "loans": loans3},
                    datetime.date.fromordinal(today + 1), econ={"merchants": {"s": ["ch_a_merchant"]}})
    n_ac = one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0]
    check("ruler_ai.after_commit records the NPC project loan's usury from a moneylender",
          n_ac == n_after + 1, f"{n_after} -> {n_ac}")
    ra.after_commit(conn, fe._load_state(conn), {"descriptors": [], "loans": loans3},
                    datetime.date.fromordinal(today + 2), econ={"merchants": {"s": ["ch_a_merchant", ML]}})
    check("... and a lender on the merchant roster commits none",
          one(conn, "MATCH (x:Deed) WHERE x.kind = 'usury' RETURN count(x)")[0] == n_ac)

    # ---------------------------------------------------------------- G
    print("\nG. review fixes: a councillor is never his own lord's usurer; a lent coin is not spent twice")
    X = pool[4]
    make_rich(conn, X, 10 ** 7, GREED)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $o", {"c": X, "o": pid})
    ml_all = {m["cid"] for m in fl.moneylenders(conn)}
    ml_not = {m["cid"] for m in fl.moneylenders(conn, not_council_of=pid)}
    check("a rich greedy councillor of the lord is a moneylender in general, but not to HIS lord",
          X in ml_all and X not in ml_not, f"{X in ml_all} {X in ml_not}")
    check("the Debts tab's one moneylender is never the lord's own councillor",
          (fl._moneylender(conn, title, home) or {}).get("cid") != X)
    got_c = ra._pick_lender(conn, {}, 500, set(), home, borrower=pid)
    got_o = ra._pick_lender(conn, {}, 500, set(), home, borrower="ch_some_other_lord")
    # M4 / D1 (55130ebf, ec622abf): a councillor never lends to his lord as a USURER (the checks above), but he
    # IS his lord's COURT lender (interest-free, no usury deed), first choice; to another lord he is a moneylender
    check("ruler_ai._pick_lender takes his own councillor as the COURT lender (not the usurer), and as "
          "a plain moneylender for another lord",
          got_c is not None and got_c[0] == X and got_c[1].get("court_of") == pid
          and got_o is not None and got_o[0] == X, f"{got_c} {got_o}")
    # a lender's lent principal is already out of his purse when the month's wants are weighed
    from db import soul_spend as ss
    d_g = datetime.date.fromordinal(today)
    base_g = {s_["cid"]: s_["gold"] for s_ in ss.read_book(conn, fe._load_state(conn), d_g, {}, set(), set())["souls"]}
    net_g = {s_["cid"]: s_["gold"] for s_ in
             ss.read_book(conn, fe._load_state(conn), d_g, {}, set(), set(), purse_delta={X: -4000})["souls"]}
    check("soul_spend.read_book holds a lender's purse net of the principal he lent this month",
          X in base_g and net_g.get(X) == base_g[X] - 4000, f"{base_g.get(X)} {net_g.get(X)}")
    net_all = {s_["cid"] for s_ in
               ss.read_book(conn, fe._load_state(conn), d_g, {}, set(), set(), purse_delta={X: -10 ** 7})["souls"]}
    check("a lender who lent all he held spends nothing", X not in net_all)


if __name__ == "__main__":
    main()
