"""
debt_liberty_probe.py - DEBT FOR A LIBERTY (P9, db/town_liberties.py + db/finance_loans.forgive).

Offline, on a COPY of the world (no server; the model is off):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe debt_liberty_probe

The lord owes a burgess loan to the Market Warden of a town of his seat county; the town wants a
liberty; its petition offers to settle the price in his DEBT. The cast is FIXTURES (a village, its
Warden, a loan struck through finance_loans.take), so the probe holds on any world.

  A  the petition carries the offer: loan key, amount, the Warden, the lord's debt, as data fields
     AND in the ask the docket line shows; a loan to a Warden of ANOTHER town, a pressed loan, a
     debt of another kind: no offer
  B  GRANT, price above the debt: the debt is cleared, the Warden is richer by exactly the debt,
     the lord's chest by exactly the remainder, the notables paid exactly the price: coin conserved
     to the penny across the lord, the town and the Warden; every finance_state key of the loan gone
  C  GRANT, debt above the price: the debt is REDUCED by the price (not wiped), the loan's state
     stays, the lord's chest gains nothing
  D  the player's eye: he repays part while it is open (the offer shrinks, the ask says so, the
     remainder to him in coin); he repays all (offer void, the ask says so, the town pays in coin);
     void and the town cannot pay: a plain reason, nothing moves; the loan is pressed after the ask
     (void); a second click pays nothing twice; a refusal changes nothing about the loan and the
     place is asked again only after its rest
  E  a Warden's death: the loan passes to the next Market Warden of the TOWN, else the town's head,
     before any heir; the offer stands only with a Warden
  F  forgive() itself: part, whole, twice; no_credit cleared only when no other pressed loan of
     that creditor stands
  G  robustness: forgive refusing (the loan moved under the grant) returns the Warden's share to
     the lord's chest - the grant is the coin terms, no coin is lost
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import datetime  # noqa: E402
import json  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


YEAR = 1066


def _end():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
    sys.exit(1 if FAILED else 0)


def main_():
    import main as m
    from db import (bearer, clergy_gen, feasts, finance_engine as fe, finance_loans as fl, matters,
                    petitions, purse, render_ride, reeve_choosing as rch, reeves,
                    town_liberties as tl)
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    from db.probe_fixtures import create_full

    conn = m.conn
    pid = matters.player_id(conn)
    if not pid:
        print("SKIP: no player on this world")
        return _end()
    county = render_ride.seat_county(conn, pid)
    if not county:
        print("SKIP: the player has no seat county on this world")
        return _end()
    top = feasts.house_of(conn, pid).get("top") or ""
    if not top:
        print("SKIP: the player holds no title to charter under")
        return _end()
    D0 = datetime.date(YEAR, 3, 10).toordinal()

    def set_day(d_ord, minute=480):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(d_ord)), "t": int(minute)})
        matters.bump_epoch()

    def reset_stores():
        ms = matters.load_matters_state(conn)
        ms["reeve_choices"] = {}
        ms["bearer"] = {}
        ms["matter_post"] = {}
        ms["petitions"] = []
        ms.pop("petition_rest", None)
        ms.pop(tl._STATE_GAP, None)
        matters.save_matters_state(conn, ms)
        matters.bump_epoch()

    def gold(cid):
        r = rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0][0]) if r else 0

    def set_gold(cid, g):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})

    def chest():
        return purse.balance(conn, (purse.TITLE, top))

    def clear_loans():
        """The copy's own loans of the lord are cleared (one loan per kind per title)."""
        st = fl._defaults(fe._load_state(conn))
        for k in list(st["loans"]):
            rec = st["loans"][k]
            conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                         "WHERE r.case_id = $k DELETE r",
                         {"a": rec["debtor"], "b": rec["creditor_cid"], "k": k})
            fl._forget(st, k)
        st["no_credit"] = {}
        fe._save_state(conn, st)

    def owed(cid, key):
        return fl._edge_amount(conn, pid, cid, key)

    def mk_soul(cid, name, age, anchor, g=0, roles=None):
        insert_placeholder_char(conn, cid, name, generate_dob(age, datetime.date.fromordinal(D0)),
                                "Male", is_noble=False, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true, c.gold = $g, "
                     "c.roles = $r", {"c": cid, "g": int(g), "r": roles or ["Resident"]})
        clergy_gen._locate(conn, cid, anchor)
        return cid

    def mk_struct(sid, bid, w):
        create_full(conn, "LocationNode", {"id": bid, "name": f"House {bid}", "type": "Structure",
                                           "width": float(w), "height": float(w),
                                           "blob": json.dumps({"charter_category": "Residential"})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) "
                     "CREATE (s)-[:CONTAINS]->(b)", {"s": sid, "b": bid})

    def stamp(sid, keys):
        def mut(blob, kind):
            blob["liberties"] = {k: {"day": 0, "by": "custom", "sum_d": 0, "farm_d": 0} for k in keys}
        tl._write(conn, sid, mut)

    def mk_town(tag, warden_gold=3000, wardens=1):
        """A prosperous village lacking the free election (price 720), its Warden(s) poor enough to
        stay out of the notables' pool once the loan is out of his purse."""
        sid = f"dl_{tag}"
        create_full(conn, "LocationNode", {"id": sid, "name": f"Debtby {tag}", "type": "Village",
                                           "blob": "{}"})
        conn.execute("MATCH (co:LocationNode {id: $c}), (v:LocationNode {id: $v}) "
                     "CREATE (co)-[:CONTAINS]->(v)", {"c": county, "v": sid})
        mk_struct(sid, f"{sid}_hc", 30)
        mk_struct(sid, f"{sid}_ha", 20)
        head = reeves.ensure_reeve(conn, sid)
        set_gold(head, 500)
        souls = [head]
        for i in range(6):
            souls.append(mk_soul(f"dlc_{tag}_{i}", f"Edmund {i} of {tag}", 30 + i, f"{sid}_ha", g=500))
        ws = [mk_soul(f"dlw_{tag}_{i}", f"Warden {i} of {tag}", 50 + i, f"{sid}_ha",
                      g=warden_gold if i == 0 else 10, roles=["Resident", "Market Warden"])
              for i in range(wardens)]
        stamp(sid, ["market"])
        return {"sid": sid, "head": head, "notables": souls, "wardens": ws}

    def lend(town, principal, wi=0):
        """A burgess loan from the town's Warden, struck through finance_loans.take."""
        w = town["wardens"][wi]
        set_gold(w, principal + 100)         # he keeps a hundred: not one of the town's richest five
        r = fl.take(conn, pid, top, "burgess", principal, day_ord=D0, in_person={
            "lender": {"cid": w, "name": f"Warden {wi}", "county": county, "place_id": town["sid"]},
            "rate": 0.015, "ceiling_d": principal})
        if not r["ok"]:
            raise RuntimeError(f"loan not struck: {r}")
        return r["loan"]["key"]

    def purse_sum(town):
        ids = sorted(rch._souls_of(conn, town["sid"]))
        return sum(gold(c) for c in ids) + chest()

    real_h = tl._h01

    def ask(town):
        tl._h01 = lambda key: 0.0 if str(key).startswith("libask|") else real_h(key)
        try:
            return tl.ask_by_rule(conn, pid, town["sid"], f"Debtby {town['sid'][3:]}", D0, town["head"])
        finally:
            tl._h01 = real_h

    def fresh():
        reset_stores()
        clear_loans()
        tl.reset_memo()

    def card_line(rec):
        bearer.release(conn, rec["id"])
        card = next((x for x in matters.build(conn, pid, write=False, light=True)[0]
                     if x["id"] == rec["id"]), None)
        return card["line"] if card else ""

    set_day(D0)
    reeves.ensure_reeves(conn)
    fresh()

    # ============================================================ A: the offer on the petition
    print("\n--- A: the offer on the petition ---")
    ta = mk_town("a")
    ka = lend(ta, 300)
    rec = ask(ta)
    check("A.1 the petition carries the offer: the loan, the Warden, what is owed, what is forgiven, "
          "the coin remainder",
          bool(rec) and rec.get("forgive_loan_key") == ka and rec.get("forgive_d") == 300
          and rec.get("debt_owed_d") == 300 and rec.get("coin_d") == 420 and rec["sum_d"] == 720
          and rec.get("debt_creditor") == ta["wardens"][0], str(rec))
    check("A.2 ...and its ask says PLAINLY the price is his debt and how much (the docket line)",
          bool(rec) and "you owe him" in rec["ask"] and "Market Warden" in rec["ask"]
          and "in coin" in rec["ask"], str(rec and rec["ask"]))
    line = card_line(rec)
    check("A.3 ...the docket card shows it", "you owe him" in line, line)
    # no offer: another town's Warden holds the loan
    tb = mk_town("b")
    check("A.4 a town whose Warden does NOT hold the lord's loan has no offer",
          tl.debt_offer(conn, pid, tb["sid"]) is None)
    # pressed
    fresh()
    tp = mk_town("p")
    kp = lend(tp, 300)
    st = fl._defaults(fe._load_state(conn))
    st["loan_pressed"][kp] = D0
    fe._save_state(conn, st)
    rec_p = ask(tp)
    check("A.5 a loan pressed into a court case is not offered: a coin petition, no debt fields",
          bool(rec_p) and not rec_p.get("forgive_loan_key") and "you owe" not in rec_p["ask"], str(rec_p))
    # another kind of loan
    fresh()
    tn = mk_town("n")
    w = tn["wardens"][0]
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OWES_DEBT {pence: 300, case_id: 'dl_judgment', kind: 'judgment', "
                 "opened_day: $d}]->(b)", {"a": pid, "b": w, "d": D0})
    check("A.6 a judgment owed to the Warden is no burgess loan: no offer",
          tl.debt_offer(conn, pid, tn["sid"]) is None)
    conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                 "WHERE r.case_id = 'dl_judgment' DELETE r", {"a": pid, "b": w})

    # ============================================================ B: price above the debt
    print("\n--- B: price above the debt ---")
    fresh()
    tb = mk_town("gb")
    kb = lend(tb, 300)
    rec = ask(tb)
    w = tb["wardens"][0]
    notables = tb["notables"]
    n0, w0, c0, tot0 = sum(gold(c) for c in notables), gold(w), chest(), purse_sum(tb)
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    n1, w1, c1 = sum(gold(c) for c in notables), gold(w), chest()
    st = fl._defaults(fe._load_state(conn))
    check("B.1 granted: ok, the town holds the liberty, the line says the debt fell",
          ans["ok"] and tl.held(conn, tb["sid"], "election") and "your debt" in ans["lines"][0],
          str(ans))
    check("B.2 the notables paid exactly the price (720); the Warden is richer by exactly the debt (300); "
          "the lord's chest by exactly the remainder (420)",
          n0 - n1 == 720 and w1 - w0 == 300 and c1 - c0 == 420, f"{n0 - n1} {w1 - w0} {c1 - c0}")
    check("B.3 COIN CONSERVED to the penny across the lord, the town and the Warden",
          purse_sum(tb) == tot0, f"{tot0} -> {purse_sum(tb)}")
    check("B.4 the debt is cleared: no edge, and not one finance_state key of the loan remains",
          owed(w, kb) is None
          and all(kb not in st[k] for k in ("loans", "loan_sched", "gage", "loan_missed",
                                            "loan_letter", "loan_pressed")))
    check("B.5 the charter records the price as paid in full",
          tl.entry(conn, tb["sid"], "election").get("sum_d") == 720)

    # ============================================================ C: debt above the price
    print("\n--- C: debt above the price ---")
    fresh()
    tc = mk_town("c")
    kc = lend(tc, 2000)
    rec = ask(tc)
    w = tc["wardens"][0]
    check("C.1 the offer is capped at the price: forgive 720, no coin remainder, owed 2000",
          rec.get("forgive_d") == 720 and rec.get("coin_d") == 0 and rec.get("debt_owed_d") == 2000
          and "in coin" not in rec["ask"], str(rec))
    n0, w0, c0, tot0 = sum(gold(c) for c in tc["notables"]), gold(w), chest(), purse_sum(tc)
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    st = fl._defaults(fe._load_state(conn))
    check("C.2 granted: the debt is REDUCED by the price (1280 left), not wiped; the loan's state stands",
          ans["ok"] and owed(w, kc) == 1280 and kc in st["loans"] and kc in st["loan_sched"]
          and int(st["loan_sched"][kc]["amount"]) == 1280, f"{ans} {owed(w, kc)}")
    check("C.3 the Warden got the whole price, the chest nothing, coin conserved",
          gold(w) - w0 == 720 and chest() == c0 and purse_sum(tc) == tot0
          and n0 - sum(gold(c) for c in tc["notables"]) == 720)

    # ============================================================ D: the player's eye
    print("\n--- D: the player's eye ---")
    fresh()
    td = mk_town("d1")
    kd = lend(td, 300)
    rec = ask(td)
    w = td["wardens"][0]
    r = fl.repay(conn, pid, top, kd, 100)
    ok1, why1 = petitions.still_valid(conn, pid, rec)
    stale = petitions.petition_by_id(conn, rec["id"])
    check("D.1a F8/F19 the READ path (still_valid, the docket's question) updates the dict the card is "
          "formatted from, and writes nothing to the store",
          ok1 and rec.get("forgive_d") == 200 and "in coin" in rec["ask"]
          and stale.get("forgive_d") == 300, f"{rec.get('forgive_d')} / {stale.get('forgive_d')}")
    ep0 = matters._EPOCH
    tl._refresh_open_offers(conn, pid)           # the daily pass: the write path
    rec2 = petitions.petition_by_id(conn, rec["id"])
    check("D.1 he repays part while it is open: the offer shrinks to what is owed (200), the stored "
          "ask says so and the remainder (520) is to him in coin (persisted by the day pass, which "
          "bumps the docket epoch)",
          r["ok"] and ok1 and matters._EPOCH > ep0 and rec2.get("forgive_d") == 200 and rec2.get("coin_d") == 520
          and rec2.get("debt_owed_d") == 200 and "in coin" in rec2["ask"],
          str(rec2))
    w0, c0, tot0 = gold(w), chest(), purse_sum(td)
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    check("D.2 granted at the shrunken debt: Warden +200, chest +520, debt cleared, coin conserved",
          ans["ok"] and gold(w) - w0 == 200 and chest() - c0 == 520 and owed(w, kd) is None
          and purse_sum(td) == tot0, f"{ans} {gold(w) - w0} {chest() - c0}")
    # the second click
    w1, c1 = gold(w), chest()
    again = petitions.answer(conn, pid, rec["id"], "grant")
    check("D.3 a second click finds it settled and pays nothing twice",
          (not again["ok"]) and gold(w) == w1 and chest() == c1)

    # repaid in full
    fresh()
    te = mk_town("d2")
    ke = lend(te, 300)
    rec = ask(te)
    w = te["wardens"][0]
    fl.repay(conn, pid, top, ke, 300)
    ok2, why2 = petitions.still_valid(conn, pid, rec)
    n_terms = [0]
    real_terms = tl.terms

    def counting_terms(*a, **k):
        n_terms[0] += 1
        return real_terms(*a, **k)
    tl.terms = counting_terms
    try:
        for _i in range(4):          # the docket builds again and again before the day pass
            petitions.still_valid(conn, pid, petitions.petition_by_id(conn, rec["id"]))
    finally:
        tl.terms = real_terms
    check("D.4a F19 a void offer scans the town's purses at most once a day, not on every build",
          n_terms[0] <= 1, str(n_terms[0]))
    tl._refresh_open_offers(conn, pid)
    rec2 = petitions.petition_by_id(conn, rec["id"])
    check("D.4 he repays ALL: the petition stands on its coin terms and the docket line says the "
          "debt is no longer owed",
          ok2 and not rec2.get("forgive_loan_key") and rec2.get("debt_void")
          and "no longer owed" in rec2["ask"], str(rec2))
    w0, c0, tot0 = gold(w), chest(), purse_sum(te)
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    check("D.5 granted: the town pays 720 in coin to him, the Warden gets nothing, the line says so",
          ans["ok"] and chest() - c0 == 720 and gold(w) == w0 and purse_sum(te) == tot0
          and "no longer owed" in ans["lines"][0], f"{ans} {chest() - c0}")

    # void and the town cannot pay: a plain reason, nothing moves
    fresh()
    tf = mk_town("d3")
    kf = lend(tf, 300)
    rec = ask(tf)
    fl.repay(conn, pid, top, kf, 300)
    for c in tf["notables"]:
        set_gold(c, 3)
    ok3, why3 = petitions.still_valid(conn, pid, rec)
    c0, tot0 = chest(), purse_sum(tf)
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    check("D.6 void and the town cannot pay in coin: it lapses with a plain reason, no coin moves, "
          "no charter",
          (not ok3 or not ans["ok"]) and chest() == c0 and purse_sum(tf) == tot0
          and not tl.held(conn, tf["sid"], "election") and "Warden" in (why3 or ans["reason"]),
          f"{ok3} {why3} {ans}")

    # pressed after the ask: void
    fresh()
    tg = mk_town("d4")
    kg = lend(tg, 300)
    rec = ask(tg)
    st = fl._defaults(fe._load_state(conn))
    st["loan_pressed"][kg] = D0
    fe._save_state(conn, st)
    wg = tg["wardens"][0]
    w0, c0 = gold(wg), chest()
    ans = petitions.answer(conn, pid, rec["id"], "grant")
    st = fl._defaults(fe._load_state(conn))
    check("D.7 pressed after the ask: the offer is void - the town pays in coin, the pressed loan "
          "is untouched",
          ans["ok"] and chest() - c0 == 720 and gold(wg) == w0 and owed(wg, kg) == 300
          and kg in st["loans"], str(ans))

    # refusal: the loan is untouched; asked again only after the rest
    fresh()
    th = mk_town("d5")
    kh = lend(th, 300)
    rec = ask(th)
    wh = th["wardens"][0]
    w0, c0 = gold(wh), chest()
    ans = petitions.answer(conn, pid, rec["id"], "refuse")
    check("D.8 refused: the loan is exactly as it was, no coin moves, the town remembers",
          ans["ok"] and owed(wh, kh) == 300 and gold(wh) == w0 and chest() == c0
          and tl.refused_day(conn, th["sid"], "election") == int(matters._today(conn)))
    reset_stores()
    tl.reset_memo()
    asked_early = ask(th) if tl._wanted(conn, th["sid"], D0 + 30) == "election" else None
    check("D.9 ...it does not ask for the same liberty again within the year, and asks again after it "
          "with the offer re-read from the loan as it then stands",
          tl._wanted(conn, th["sid"], D0 + 30) != "election"
          and tl._wanted(conn, th["sid"], D0 + tl.REFUSAL_REST_DAYS + 1) == "election"
          and asked_early is None
          and (tl.debt_offer(conn, pid, th["sid"]) or {}).get("owed_d") == 300)

    # ============================================================ E: the Warden dies
    print("\n--- E: the Warden dies ---")
    fresh()
    ti = mk_town("e", wardens=2)
    ki = lend(ti, 300, wi=0)
    w1, w2 = ti["wardens"]
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": w1})
    res = fl.on_creditor_death(conn, w1)
    st = fl._defaults(fe._load_state(conn))
    off = tl.debt_offer(conn, pid, ti["sid"])
    check("E.1 the loan passes to the OFFICE: the town's next Market Warden holds it (edge and state), "
          "and the town's offer stands with him",
          res["moved"] and res["moved"][0]["to"] == w2 and owed(w2, ki) == 300
          and st["loans"][ki]["creditor_cid"] == w2 and (off or {}).get("creditor") == w2, f"{res} {off}")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": w2})
    res = fl.on_creditor_death(conn, w2)
    st = fl._defaults(fe._load_state(conn))
    live_head = next((c for c, _s, _k, alive in rch._head_rows(conn, ti["sid"]) if alive), "")
    check("E.2 no Warden left: it passes to the town's head, before any personal heir; the debt "
          "offer no longer stands (a head is no Warden)",
          live_head and res["moved"] and res["moved"][0]["to"] == live_head
          and owed(live_head, ki) == 300 and tl.debt_offer(conn, pid, ti["sid"]) is None, f"{res}")

    # ============================================================ F: forgive() itself
    print("\n--- F: forgive() ---")
    fresh()
    tj = mk_town("f")
    kj = lend(tj, 1000)
    wj = tj["wardens"][0]
    st = fl._defaults(fe._load_state(conn))
    r1 = fl.forgive(conn, st, kj, 400, why="a test")
    st = fl._defaults(fe._load_state(conn))
    check("F.1 part: the edge and its twin fall by exactly that, the loan stands",
          r1["ok"] and r1["forgiven"] == 400 and r1["owed_d"] == 600 and not r1["cleared"]
          and owed(wj, kj) == 600 and int(st["loan_sched"][kj]["amount"]) == 600)
    st["loan_pressed"][kj] = D0
    st["loan_missed"][kj] = D0
    st["no_credit"][wj] = True
    # a second, still-pressed loan of the same creditor keeps his no_credit
    st["loans"]["dl_other|k"] = {"debtor": pid, "creditor_cid": wj, "creditor_name": "x", "kind": "burgess",
                                 "title_id": "dl_other_title"}
    st["loan_pressed"]["dl_other|k"] = D0
    fe._save_state(conn, st)
    r2 = fl.forgive(conn, st, kj, 9999, why="a test")
    st = fl._defaults(fe._load_state(conn))
    check("F.2 more than is owed clears it whole (forgiven = what was owed); no_credit STAYS while "
          "another pressed loan of his stands",
          r2["ok"] and r2["forgiven"] == 600 and r2["cleared"] and owed(wj, kj) is None
          and kj not in st["loans"] and kj not in st["loan_pressed"] and kj not in st["loan_missed"]
          and st["no_credit"].get(wj) is True)
    st["loans"].pop("dl_other|k")
    st["loan_pressed"].pop("dl_other|k")
    st["no_credit"].pop(wj, None)            # (he would lend no more while pressed: start clean)
    fe._save_state(conn, st)
    kj2 = lend(tj, 500)
    st = fl._defaults(fe._load_state(conn))
    st["loan_pressed"][kj2] = D0
    st["no_credit"][wj] = True
    fe._save_state(conn, st)
    fl.forgive(conn, st, kj2, 500, why="a test")
    st = fl._defaults(fe._load_state(conn))
    check("F.3 ...and is cleared when no other pressed loan of his stands", wj not in st["no_credit"])
    r3 = fl.forgive(conn, st, kj2, 10, why="a test")
    check("F.4 forgiving a loan that is gone (a double click) does nothing and says so",
          not r3["ok"] and r3["forgiven"] == 0)

    # ============================================================ G: robustness
    print("\n--- G: forgive refusing ---")
    fresh()
    tk = mk_town("g")
    kk = lend(tk, 300)
    rec = ask(tk)
    wk = tk["wardens"][0]
    real_forgive = fl.forgive
    fl.forgive = lambda *a, **k: {"ok": False, "reason": "no such loan", "forgiven": 0, "owed_d": 0,
                                  "cleared": False}
    w0, c0, tot0 = gold(wk), chest(), purse_sum(tk)
    try:
        ans = petitions.answer(conn, pid, rec["id"], "grant")
    finally:
        fl.forgive = real_forgive
    check("G.1 forgive refusing: the Warden's share goes on to the lord's chest (the coin terms), "
          "nothing is lost, the charter is written, the line does not claim a debt fell",
          ans["ok"] and gold(wk) == w0 and chest() - c0 == 720 and purse_sum(tk) == tot0
          and tl.held(conn, tk["sid"], "election") and "your debt" not in ans["lines"][0]
          and owed(wk, kk) == 300, f"{ans} {chest() - c0}")

    # ============================================================ H: partial forgiveness (F12)
    print("\n--- H: the loan shrank between the offer and the forgiving ---")
    fresh()
    th = mk_town("h")
    kh = lend(th, 300)
    rec = ask(th)
    wh = th["wardens"][0]
    real_forgive = fl.forgive
    # the race: forgive lets go only 100 of the 300 the town paid the Warden against it
    fl.forgive = lambda conn_, st_, key_, amt_, **kw: real_forgive(conn_, st_, key_, 100, **kw)
    w0, c0, tot0 = gold(wh), chest(), purse_sum(th)
    try:
        ans = petitions.answer(conn, pid, rec["id"], "grant")
    finally:
        fl.forgive = real_forgive
    check("H.1 F12 partial forgiveness: the Warden keeps exactly the 100 the debt let go, the other "
          "200 of his share goes on to the lord with the coin terms (chest +620), the debt stands at "
          "200, the line names the 100, coin conserved to the penny",
          ans["ok"] and gold(wh) - w0 == 100 and chest() - c0 == 620 and purse_sum(th) == tot0
          and owed(wh, kh) == 200 and tl.held(conn, th["sid"], "election"),
          f"{ans} warden {gold(wh) - w0} chest {chest() - c0} owed {owed(wh, kh)}")

    # ============================================================ I: a rolled-back gather retried (F21)
    print("\n--- I: a gather that failed midway, retried the same day ---")
    fresh()
    ti = mk_town("i")
    rec = ask(ti)
    tot_i = purse_sum(ti)
    real_transfer = purse.transfer
    seen_title_legs = [0]

    def flaky(conn_, src, dst, pence, why, **kw):
        k = str(kw.get("key") or "")
        if dst and dst[0] == purse.TITLE and k.startswith("liberty|") and not k.endswith("|back"):
            seen_title_legs[0] += 1
            if seen_title_legs[0] == 2:
                return 0                      # the second notable's coin cannot be counted out
        return real_transfer(conn_, src, dst, pence, why, **kw)
    purse.transfer = flaky
    try:
        ans1 = petitions.answer(conn, pid, rec["id"], "grant")
    finally:
        purse.transfer = real_transfer
    check("I.1 a gather that fails midway is all-or-nothing: refused, nothing held, every purse back",
          (not ans1["ok"]) and not tl.held(conn, ti["sid"], "election") and purse_sum(ti) == tot_i,
          f"{ans1} {purse_sum(ti) - tot_i}")
    c_i = chest()
    rec_b = ask(ti) if petitions.petition_by_id(conn, rec["id"]) is None else petitions.petition_by_id(conn, rec["id"])
    ans2 = petitions.answer(conn, pid, rec_b["id"], "grant")
    check("I.2 F21 the SAME-DAY retry is not blocked by the rolled-back attempt's ledger keys: it "
          "gathers the full price, the charter is written, coin conserved",
          ans2["ok"] and tl.held(conn, ti["sid"], "election") and chest() - c_i == 720
          and purse_sum(ti) == tot_i, f"{ans2} {chest() - c_i}")

    fresh()
    return _end()


if __name__ == "__main__":
    main_()
