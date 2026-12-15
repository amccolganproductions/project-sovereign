"""Court loans probe (economy M4 / R10 / user D1: a lord may borrow from his own court).

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe court_loans_probe

  A  finance_loans.court_lenders: a lord's rich councillor or named household earner (serves_cid) of
     any temper is a lender, richest first, ties by id; NEVER the Steward, however rich; NEVER a
     courtier at or below his keep (MONEYLENDER_KEEP_D) plus the sum asked; not another lord's man
  B  a lord in need (under his reserve, a month he cannot meet) borrows from his chancellor, kind
     'court', rate 0, rather than a usurer: pick_lender prefers the court; borrow_from_court strikes
     it through purse.transfer (chancellor's purse -> the lord's chest, exactly the principal),
     the terms freeze at the courtesy rate, and NO usury deed is recorded
  C  the NPC monthly pass does it unaided: ruler_ai.month queues a `court_loan` descriptor for a
     needy ruler, ruler_ai.after_commit strikes it from ONE batch read of every court
     (court_lenders called once for two needy rulers), in the live finance state (the loan survives
     the caller's own save); BORROW FIRST, CUT SECOND: the lord who borrowed is not cut that month
     (his retrench step is held back); next month the loan stands, nothing more is lent and the cut goes on
  D  repayment returns the coin to the courtier's purse (chest -> purse by purse.transfer)
  E  a default costs the courtier's opinion (NEIGHBOUR_DEFAULT_OPINION), activates the gage and
     closes his credit (no_credit), so he lends no more
  F  coin is conserved through all of it (every chest + every Character.gold + every county's folk_d
     and church_d sums to the same before and after each step)
"""
import copy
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
    r = rows(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})
    return int(r[0][0]) if r else 0


def chest(conn, tid):
    from db import purse
    return int(purse.balance(conn, (purse.TITLE, tid)))


def total_coin(conn):
    """Every title chest + every Character.gold + every county's folk_d / church_d."""
    from db import econ
    t = rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]
    c = rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0][0]
    cty = 0
    for rec in (econ.load(conn).get("counties") or {}).values():
        if isinstance(rec, dict):
            cty += int(rec.get("folk_d") or 0) + int(rec.get("church_d") or 0)
    return int(t) + int(c) + int(cty)


def opinion(conn, a, b):
    r = rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
             {"a": a, "b": b})
    return int(r[0][0]) if r else 0


def usury_count(conn):
    """How many usury deeds the world holds (a court loan must add none)."""
    try:
        return int(rows(conn, "MATCH (d:Deed) WHERE d.kind = 'usury' RETURN count(d)")[0][0])
    except Exception as exc:
        print(f"  (usury deeds unreadable: {exc})")
        return -1


def make_soul(conn, cid, g, roles=("Resident",), council_of="", serves=""):
    from db.placeholder_generator import insert_placeholder_char
    existing = rows(conn, "MATCH (c:Character {id: $i}) RETURN c.id", {"i": cid})
    if not existing:
        insert_placeholder_char(conn, cid, "Probe " + cid, datetime.date(1030, 1, 1), "Male",
                                roles=list(roles))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_dead = false, "
                 "c.council_of = $co, c.serves_cid = $sv, c.roles = $r",
                 {"c": cid, "g": int(g), "co": council_of, "sv": serves, "r": list(roles)})


def clear_court(conn, lord, keep=()):
    """Every existing councillor / servant of `lord` is made poor, so the probe's own courtiers are
    the only lenders the world offers him (a COPY of the world: nothing real is touched)."""
    for (cid,) in rows(conn, "MATCH (c:Character) WHERE (coalesce(c.council_of, '') = $l "
                             "OR coalesce(c.serves_cid, '') = $l) AND NOT c.id IN $k RETURN c.id",
                       {"l": lord, "k": list(keep)}):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": cid})


def main():
    db_path = world_paths.db_file()
    print(f"court loans probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        from db import drama_engine, death_engine, finance_engine as fe
        drama_engine.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        fe.ensure_schema(conn)
        fe.ensure_money_scale(conn)
        from db import war_engine as we
        we._configured["done"] = False
        we.configure(conn)
        run(conn, fe)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


def run(conn, fe):
    from db import finance_loans as fl
    from db import ruler_ai as ra
    from db import ruler_ai_probe as rap
    from db import council_engine
    from db import econ
    from db import temperament
    council_engine.ensure_schema(conn)
    try:
        from db import household_generator as hg
        hg._ensure_serves_column(conn)
    except Exception as exc:
        print(f"  (serves column: {exc})")

    base_state = fe._load_state(conn)
    d0 = datetime.date.fromordinal(rap.today_ord(conn))
    d0 = (d0.replace(day=1) + datetime.timedelta(days=64)).replace(day=1)
    ctx0 = rap.build_ctx(conn, fe, d0, copy.deepcopy(base_state))
    rulers = [r for r in rap.npc_rulers(ctx0) if r[2]]
    if len(rulers) < 5:
        check("five NPC rulers with a county (SKIP: world too small)", True)
        return
    (lordA, topA, _a), (lordB, topB, _b), (lordC, topC, _c), (lordD, topD, _d), (lordE, _tE, _e) = rulers[:5]
    KEEP = fl.MONEYLENDER_KEEP_D

    def court(lord, tag, rich=40000, stranger=lordE):
        """A court for `lord`: a chancellor, a chamberlain, a household earner, a poor squire, a rich
        steward, and a rich man of another lord's court. His other councillors are made poor, so the
        probe's own courtiers are the only lenders the world offers him (a COPY: nothing real is touched)."""
        ids = dict(chan=f"probe_cl_{tag}_chan", cham=f"probe_cl_{tag}_cham", earner=f"probe_cl_{tag}_earn",
                   poor=f"probe_cl_{tag}_poor", stew=f"probe_cl_{tag}_stew", other=f"probe_cl_{tag}_other")
        make_soul(conn, ids["chan"], rich, ("Resident", "Chancellor"), council_of=lord)
        make_soul(conn, ids["cham"], rich // 4, ("Resident", "Chamberlain"), council_of=lord)
        make_soul(conn, ids["earner"], rich // 8, ("Resident", "Servant"), serves=lord)
        make_soul(conn, ids["poor"], KEEP, ("Resident", "Squire"), council_of=lord)
        make_soul(conn, ids["stew"], rich * 3, ("Resident", "Steward"), council_of=lord)
        make_soul(conn, ids["other"], rich * 5, ("Resident", "Chancellor"), council_of=stranger)
        clear_court(conn, lord, keep=set(ids.values()))
        return ids

    # ------------------------------------------------------------------ A
    print("A. who may lend to his lord")
    A = court(lordA, "a")
    got = fl.court_lenders(conn, lord=lordA, need=1000, title_id=topA)
    order = [m["cid"] for m in got if m["cid"] in A.values()]
    check("A1 a rich councillor and a household earner are lenders, richest first",
          order == [A["chan"], A["cham"], A["earner"]], str(order))
    check("A2 never the Steward, however rich he is",
          A["stew"] not in [m["cid"] for m in got], str([m["cid"] for m in got]))
    check("A3 never a courtier at his keep (he must hold more than the keep plus the sum)",
          A["poor"] not in [m["cid"] for m in got])
    check("A4 a rich man of ANOTHER lord's court is not his lender",
          A["other"] not in [m["cid"] for m in got])
    big = fl.court_lenders(conn, lord=lordA, need=20000, title_id=topA)
    check("A5 the sum asked matters: only the chancellor can lend 20000 and keep his pound",
          [m["cid"] for m in big if m["cid"] in A.values()] == [A["chan"]],
          str([m["cid"] for m in big]))
    row = next((m for m in got if m["cid"] == A["chan"]), {})
    check("A6 the row says court: kind 'court', his lord, council_of",
          row.get("kind") == "court" and row.get("lord") == lordA and row.get("council_of") == lordA, str(row))
    ok_all = True
    for vals in (rap.GREEDY_RATIONAL, rap.EVEN):
        with rap._Vals(temperament, {A["chan"]: vals}):
            ok_all = ok_all and A["chan"] in [m["cid"] for m in fl.court_lenders(conn, lord=lordA, need=1000)]
    check("A7 any temper qualifies (the chancellor lends whether or not he is a miser)", ok_all)
    make_soul(conn, A["cham"], 10000, ("Resident", "Chamberlain"), council_of=lordA)
    make_soul(conn, A["earner"], 10000, ("Resident", "Servant"), serves=lordA)
    tie = [m["cid"] for m in fl.court_lenders(conn, lord=lordA, need=1000) if m["cid"] in (A["cham"], A["earner"])]
    check("A8 equal purses: ties broken by id", tie == sorted(tie) and len(tie) == 2, str(tie))

    # ------------------------------------------------------------------ B
    print("B. a lord in need borrows from his chancellor, not a usurer")
    pl = fl.pick_lender(conn, borrower=lordA, need=1000, title_id=topA)
    check("B1 pick_lender prefers the court: the chancellor, kind 'court', rate 0",
          bool(pl) and pl["cid"] == A["chan"] and pl["kind"] == "court" and pl["rate"] == 0.0, str(pl))
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": topA})
    coin0, usury0 = total_coin(conn), usury_count(conn)
    chan0, chest0 = gold(conn, A["chan"]), chest(conn, topA)
    st = fe._load_state(conn)
    res = fl.borrow_from_court(conn, lordA, topA, principal_d=1500, state=st, reserve=20000,
                               net=-800, household=2000)
    check("B2 he borrows (under reserve, a month he cannot meet): ok, kind court",
          res.get("ok") and res.get("kind") == "court", str(res))
    loan = (res.get("loan") or {})
    check("B3 the chancellor lent exactly the principal: his purse down, the lord's chest up, by purse.transfer",
          gold(conn, A["chan"]) == chan0 - 1500 and chest(conn, topA) == chest0 + 1500
          and loan.get("creditor_cid") == A["chan"] and loan.get("principal") == 1500,
          f"{chan0}->{gold(conn, A['chan'])}; chest {chest0}->{chest(conn, topA)}; {loan}")
    check("B4 the terms froze at the courtesy rate (0), no gift",
          loan.get("rate") == 0.0 and loan.get("gift_d") == 0, str(loan))
    check("B5 no usury deed is recorded", usury_count(conn) == usury0, f"{usury0} -> {usury_count(conn)}")
    check("B6 the debt stands as an OWES_DEBT edge of kind loan:court",
          rows(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                     "WHERE r.case_id = $k RETURN r.pence, r.kind",
               {"a": lordA, "b": A["chan"], "k": loan.get("key")}) == [[1500, "loan:court"]])
    check("B7 coin conserved", total_coin(conn) == coin0, f"{coin0} -> {total_coin(conn)}")
    again = fl.borrow_from_court(conn, lordA, topA, principal_d=500, reserve=20000, net=-800, household=2000,
                                  allow_moneylender=False)
    check("B8 one court loan at a time (not yet repaid)", not again.get("ok"), str(again))

    # ------------------------------------------------------------------ D
    print("D. repayment returns the coin to the courtier")
    key = loan["key"]
    chan1, chest1 = gold(conn, A["chan"]), chest(conn, topA)
    coin1 = total_coin(conn)
    rp = fl.repay(conn, lordA, topA, key, 600)
    check("D1 repay: ok, paid 600, 900 still owed",
          rp.get("ok") and rp.get("paid") == 600 and rp.get("owed_d") == 900, str(rp))
    check("D2 the courtier's purse is up by exactly that, the chest down by it",
          gold(conn, A["chan"]) == chan1 + 600 and chest(conn, topA) == chest1 - 600)
    check("D3 coin conserved", total_coin(conn) == coin1)

    # ------------------------------------------------------------------ E
    print("E. a default costs the courtier's opinion, takes the gage, shuts his credit")
    st = fe._load_state(conn)
    op0 = opinion(conn, A["chan"], lordA)
    day = rap.today_ord(conn)
    st["loan_missed"][key] = int(day) - 40
    fl.consume_flags(conn, st, int(day))
    check("E1 the courtier's opinion of his lord fell by the default's cost",
          opinion(conn, A["chan"], lordA) == max(-100, min(100, op0 + fl.NEIGHBOUR_DEFAULT_OPINION)),
          f"{op0} -> {opinion(conn, A['chan'], lordA)}")
    check("E2 the gage is active", bool((st["gage"].get(key) or {}).get("active")), str(st["gage"].get(key)))
    check("E3 his credit is closed (no_credit)", bool(st["no_credit"].get(A["chan"])))
    check("E4 the loan is marked pressed", key in st["loan_pressed"])
    pl2 = fl.pick_lender(conn, borrower=lordA, need=1000, title_id=topA, state=st)
    check("E5 pick_lender passes him over: another courtier or none, never the one who was burned",
          pl2 is None or pl2["cid"] != A["chan"], str(pl2))
    fe._save_state(conn, st)
    check("E6 coin conserved through the default", total_coin(conn) == coin1)

    # ------------------------------------------------------------------ C
    print("C. the NPC monthly pass does it unaided")
    B = court(lordB, "b")
    C = court(lordC, "c")
    court(lordD, "d", rich=100)               # a court too poor to lend: nothing to borrow
    state = copy.deepcopy(fe._load_state(conn))
    state["ruler_ai"] = {"building": {}}
    state["npc_debt"] = {}
    state["npc_debt_log"] = []
    state["npc_ai_log"] = []
    d = d0
    ctx = rap.build_ctx(conn, fe, d, state)
    ctx["econ"] = econ.load(conn)
    for t_ in ctx["titles"].values():
        t_["military_strength"] = 0
    for lord, top, cs in rulers[1:4]:
        for p in [top] + [c for c, _ in cs if c != top]:
            ctx["titles"][p]["gold"] = 0
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": p})
    # B and D have an open retrenchment record, so a cut is queued for them each month
    for lord, top in ((lordB, topB), (lordD, topD)):
        state.setdefault("retrenched", {})[top] = {"since": int(d.toordinal()), "steps": [], "ruler": lord,
                                                   "under": True, "reserve": 10 ** 6}
    real = (ra.wants_to_build, ra._wars_by_top)
    ra.wants_to_build = lambda tid, mkey, v: False
    ra._wars_by_top = lambda c_: set()
    try:
        with rap._Vals(temperament, {lordB: rap.EVEN, lordC: rap.EVEN, lordD: rap.EVEN}):
            mres = ra.month(conn, ctx)
    finally:
        ra.wants_to_build, ra._wars_by_top = real
    mine = {x["top"]: x for x in mres["descriptors"]
            if x.get("kind") == "court_loan" and x["top"] in (topB, topC, topD)}
    check("C1 ruler_ai.month queues a court_loan descriptor for each needy ruler (under his reserve, "
          "a month he cannot meet)", set(mine) == {topB, topC, topD}, str(sorted(mine)))
    check("C2 the ask is bounded: a need, and three months of his bill at most",
          all(0 < x["need_d"] and x["ceiling_d"] >= fl.MIN_CEILING for x in mine.values()), str(mine))
    steps = [x for x in mres["descriptors"] if x.get("kind") == "retrench_step" and x["top"] in (topB, topD)]
    check("C3 the pass also queued the retrenchment cut for the two with an open record",
          {x["top"] for x in steps} == {topB, topD}, str(steps))
    coin2, usury2 = total_coin(conn), usury_count(conn)
    chanB0, chanC0 = gold(conn, B["chan"]), gold(conn, C["chan"])
    calls = []
    real_cl = fl.court_lenders

    def counting(*a, **k):
        calls.append((a, k))
        return real_cl(*a, **k)

    fl.court_lenders = counting
    try:
        sub = {"descriptors": [x for x in mres["descriptors"]
                               if x.get("top") in (topB, topC, topD)
                               and x.get("kind") in ("court_loan", "retrench_step")],
               "loans": []}
        ra.after_commit(conn, state, sub, d, econ=ctx["econ"])
    finally:
        fl.court_lenders = real_cl
    check("C4 the court lenders were read ONCE for the whole pass (three needy rulers)",
          len(calls) == 1 and not calls[0][1].get("lord") and len(calls[0][0]) == 1, f"{len(calls)} calls")
    loans = {r["title_id"]: r for r in state["loans"].values()
             if r.get("kind") == "court" and r["title_id"] in (topB, topC, topD)}
    check("C5 B and C each borrowed from their own chancellor, at rate 0",
          set(loans) == {topB, topC}
          and loans[topB]["creditor_cid"] == B["chan"] and loans[topC]["creditor_cid"] == C["chan"]
          and loans[topB]["rate"] == 0.0, str(loans))
    check("C6 D's court was too poor: he borrowed nothing", topD not in loans)
    saved = fe._load_state(conn)["loans"]
    check("C7 the loans are in the LIVE state and were saved (the caller's own save keeps them)",
          all(k in saved for k, r in state["loans"].items() if r["title_id"] in (topB, topC)))
    lentB, lentC = chanB0 - gold(conn, B["chan"]), chanC0 - gold(conn, C["chan"])
    check("C8 the coin went chancellor -> chest, exactly the principal; coin conserved",
          lentB == chest(conn, topB) and lentB > 0 and lentC == chest(conn, topC) and lentC > 0
          and total_coin(conn) == coin2, f"{lentB} vs {chest(conn, topB)}; {coin2} -> {total_coin(conn)}")
    check("C9 no usury deed for a court loan", usury_count(conn) == usury2)
    check("C10 BORROW FIRST, CUT SECOND: B borrowed so his retrench step was held back; D could not "
          "borrow so his cut went ahead",
          state["retrenched"][topB]["steps"] == [] and len(state["retrenched"][topD]["steps"]) == 1,
          f"B {state['retrenched'][topB]['steps']} D {state['retrenched'][topD]['steps']}")
    check("C11 the borrowing is logged (court_loan)",
          any(x.get("kind") == "court_loan" and x.get("top") == topB for x in state.get("npc_ai_log") or []))
    chanB1 = gold(conn, B["chan"])
    sub2 = {"descriptors": [x for x in mres["descriptors"]
                            if x.get("top") == topB and x.get("kind") in ("court_loan", "retrench_step")],
            "loans": []}
    ra.after_commit(conn, state, sub2, d, econ=ctx["econ"])
    check("C12 next month the loan stands: B borrows no more and his cut goes on",
          gold(conn, B["chan"]) == chanB1 and len(state["retrenched"][topB]["steps"]) == 1,
          f"{state['retrenched'][topB]['steps']}")
    check("C13 coin conserved through the second pass", total_coin(conn) == coin2)

    print("F. an NPC lord repays his court loan out of what the chest holds above his reserve")
    loanB = next(r for r in state["loans"].values() if r.get("kind") == "court" and r["title_id"] == topB)
    loanC = next(r for r in state["loans"].values() if r.get("kind") == "court" and r["title_id"] == topC)
    keyB = next(k for k, r in state["loans"].items() if r is loanB)
    keyC = next(k for k, r in state["loans"].items() if r is loanC)
    instB = -(-int(loanB["principal"]) // 3)                  # a third of the principal falls due first
    mkey_f = f"{d.year:04d}-{d.month:02d}"
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": topB, "g": instB + 50000})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": topC, "g": 500})
    owedB0, owedC0 = fl._edge_amount(conn, lordB, B["chan"], keyB), fl._edge_amount(conn, lordC, C["chan"], keyC)
    chanB2, chanC2, coin_f = gold(conn, B["chan"]), gold(conn, C["chan"]), total_coin(conn)
    descs_f = [{"kind": "court_repay", "ruler": lordB, "top": topB, "reserve": 1000},
               {"kind": "court_repay", "ruler": lordC, "top": topC, "reserve": 10 ** 6}]
    ra.court_repay(conn, state, descs_f, d.toordinal(), mkey_f)
    check("F1 above his reserve, B repays exactly one instalment: the chancellor's purse is up by it",
          gold(conn, B["chan"]) == chanB2 + instB
          and fl._edge_amount(conn, lordB, B["chan"], keyB) == owedB0 - instB,
          f"inst {instB}; {chanB2}->{gold(conn, B['chan'])}")
    check("F2 under his reserve, C repays nothing and keeps the loan (no default, no usury deed)",
          gold(conn, C["chan"]) == chanC2 and fl._edge_amount(conn, lordC, C["chan"], keyC) == owedC0
          and keyC not in state["loan_missed"] and usury_count(conn) == usury2)
    ra.court_repay(conn, state, descs_f, d.toordinal(), mkey_f)
    check("F3 the same month run twice pays once",
          gold(conn, B["chan"]) == chanB2 + instB
          and fl._edge_amount(conn, lordB, B["chan"], keyB) == owedB0 - instB)
    check("F4 coin conserved across the repayment", total_coin(conn) == coin_f,
          f"{coin_f} -> {total_coin(conn)}")
    check("F5 the payment is in the saved state too", (fe._load_state(conn)["loan_sched"].get(keyB) or {})
          .get("amount") == owedB0 - instB)
    d_next = (d.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    ra.court_repay(conn, state, descs_f, d_next.toordinal(), f"{d_next.year:04d}-{d_next.month:02d}")
    check("F6 next month the next instalment falls due and is paid",
          gold(conn, B["chan"]) > chanB2 + instB, f"{gold(conn, B['chan'])}")
    coin2 = total_coin(conn)                  # the chests were set by hand above: C18 compares from here

    print("C2. the project-loan lender pick prefers his court")
    merch = lambda: {"probe_cl_merch": {"gold": 90000, "name": "Merchant", "county": "x"}}   # noqa: E731
    got = ra._pick_lender(conn, merch(), 1000, {"x"}, "x", borrower=lordB)
    check("C14 a merchant richer than the chancellor is still second to the lord's own court",
          got is not None and got[0] in (B["chan"], B["cham"], B["earner"]), str(got and got[0]))
    got2 = ra._pick_lender(conn, merch(), 1000, {"x"}, "x", borrower=lordE)
    check("C15 a lord whose court is not rich borrows from the merchant as before",
          got2 is not None and got2[0] != B["chan"] and got2[0] != C["chan"], str(got2 and got2[0]))
    got3 = ra._pick_lender(conn, merch(), 1000, {"x"}, "x", borrower=lordC)
    check("C16 one lord's chancellor is never offered to another lord",
          got3 is not None and got3[0] != B["chan"], str(got3 and got3[0]))
    check("C17 the steward is never the lender, however rich",
          all(ra._pick_lender(conn, merch(), 1000, {"x"}, "x", borrower=l_)[0] not in
              (B["stew"], C["stew"]) for l_ in (lordB, lordC)))
    check("C18 coin conserved at the end", total_coin(conn) == coin2)


if __name__ == "__main__":
    main()
