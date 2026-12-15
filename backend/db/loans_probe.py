"""
loans_probe.py — Finances II, D2: loans with a gage, and a court for the defaulter.

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe loans_probe

Pins finance_loans on the real engines (purse, deeds, justice_engine, death_engine):

  A  creditors_for finds or mints an Abbot and a Market Warden (once — a second
     ask mints nobody), finds the neighbour by his frozen regard, and sizes the
     ceilings at 3 / 2 / 4 months of the lord's coin render
  B  take: coin moves creditor -> treasury through the purse door with a LedgerNode
     line, the OWES_DEBT edge is "loan:burgess" with the real columns, the gage is
     written, and the refusals hold (one per kind, the ceiling, a seal not his own)
  C  month_step accrues 1.5 per cent and schedules a third of the principal; settle
     reduces the balance and credits the creditor; a re-run of the same month is
     inert; the next month's instalment follows the schedule
  D  repay: partial, clamped, clears and deletes the edge, clears the gage
  E  a missed quarter day is marked, a letter goes at once, nothing is pressed inside
     the month of grace, then consume_flags records the debt_default deed with its
     deterministic id, presses it to the shire, takes the gage, closes the credit —
     and a second run changes nothing; gage_apply pays the loan from the county's coin
  F  the abbey: the gift is added to the balance at clearance, then repaid; a missed
     abbey loan takes the gage and NO deed
  G  the neighbour: the favour is written; a missed loan takes the gage, -40 regard,
     and the debt casus
  I  _service_debts services a wergild edge and leaves the lord's loan edge alone;
     the Debts view lists both
  H  a creditor's death: the loan moves to the office's next holder, then (through the
     real death_engine.kill hook) to the dead man's heir, then is forgiven
  J  project loans (scarcity v2.7 / F15): `for_work_key` raises the ceiling to
     min(the work's cost, 6 months' render of its county, what the month's coin can bear),
     a 360-day term in 12 monthly instalments at 200 / 250 / 350 bps a quarter; a burgess
     project loan is the Warden's purse topped up from the MERCHANTS' purses (all the
     money in the world unchanged); one loan a work; the debt stands when the work is never
     raised; three instalments missed in a row arm the default; the cap on instalments
"""
import datetime
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_loans as fl  # noqa: E402
from db import purse  # noqa: E402
from db import econ as econ_mod  # noqa: E402
from db import deeds  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import death_engine as de  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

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


def edge(conn, a, key):
    r = one(conn, "MATCH (x:Character {id: $a})-[r:OWES_DEBT]->(y:Character) "
                  "WHERE r.case_id = $k RETURN y.id, r.pence, r.kind, r.opened_day",
            {"a": a, "k": key})
    return r


def _econ_loaded(conn):
    """The econ ledger, seeded the way the game seeds it (the econ-seed doctor at boot): a fresh
    world has no counties in it until then."""
    st = econ_mod.load(conn)
    if not st.get("counties"):
        from db import world_doctors
        world_doctors._mig_econ_seed(conn)
        st = econ_mod.load(conn)
    return st


def church(conn, county):
    """The county's church purse (econ state counties[id]['church_d']): where the abbey lends from."""
    return int(_econ_loaded(conn)["counties"][county]["church_d"])


def set_church(conn, county, n):
    st = _econ_loaded(conn)
    st["counties"][county]["church_d"] = int(n)
    econ_mod.save(conn, st)


def set_date(conn, d):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": d})


def set_opinion(conn, a, b, score):
    if one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                 "RETURN r.score", {"a": a, "b": b}):
        conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                     "SET r.score = $s", {"a": a, "b": b, "s": score})
    else:
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:OPINION_OF {score: $s}]->(y)", {"a": a, "b": b, "s": score})


def opinion(conn, a, b):
    r = one(conn, "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) "
                  "RETURN r.score", {"a": a, "b": b})
    return int(r[0]) if r else None


def ctx_for(d):
    return {"day_ord": d.toordinal(), "date": d, "year": d.year, "month": d.month,
            "h01": fe.h01}


def run_month(conn, title, d, pay):
    """What the orchestrator does with one loan month: ask, clamp, settle, commit."""
    state = fe._load_state(conn)
    step = fl.month_step(conn, state, title, ctx_for(d))
    paid = {k: min(int(w), pay) if pay is not None else int(w)
            for k, w in step["wanted"].items()}
    st = fl.settle(conn, state, title, paid)
    fe._atomic(conn, step["stmts"] + st["stmts"])
    fe._save_state(conn, state)
    return step, st, state


def main():
    print("=== loans probe (Finances II D2: loans with a gage, and a court) ===")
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

    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    tid = one(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                    "RETURN t.id ORDER BY t.id", {"p": pid})[0]
    title = fl._held_title(conn, pid, tid)
    home = fl._home_county(conn, title)
    # The neighbour lender is the best-disposed of the liege's holder and the counts BORDERING the
    # seat (finance_loans._neighbour). `liege` below is that neighbour. On a world where the lord's
    # realm title is his own (he is the top of his chain, so DE_FACTO_VASSAL_OF leads back to him)
    # there is no other liege, so a bordering count stands in; every other candidate's regard is
    # pinned to 0 so the chosen one is the only one who qualifies (any world).
    cand = [r[0] for r in rows(
        conn, "MATCH (:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(:TitleNode)"
              "<-[:HOLDS_TITLE]-(h:Character) WHERE coalesce(h.is_dead, false) = false "
              "RETURN DISTINCT h.id ORDER BY h.id", {"t": tid})]
    cand += [r[0] for r in rows(
        conn, "MATCH (:LocationNode {id: $c})-[:BORDERS]-(b:LocationNode {type: 'County'}), "
              "(nt:TitleNode)-[:CAPITAL_LOCATION]->(b), (h:Character)-[:HOLDS_TITLE]->(nt) "
              "WHERE coalesce(h.is_dead, false) = false RETURN DISTINCT h.id ORDER BY h.id",
        {"c": home})]
    cand = [c for c in dict.fromkeys(cand) if c != pid]
    check("setup: the lord holds a county and has a neighbour (liege or bordering count)",
          bool(home and cand))
    liege = cand[0]
    for other in cand[1:]:
        set_opinion(conn, other, pid, 0)
    set_opinion(conn, liege, pid, 60)       # the neighbour's regard is read once, at the ask
    set_date(conn, datetime.date(1066, 1, 1))
    today = purse._today_ord(conn)
    state = fe._load_state(conn)

    # ---------------------------------------------------------------- A
    print("\nA. creditors_for")
    cs = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}
    # (+ a moneylender when the world holds a rich miser who is none of the others: scarcity v2.19 -
    # moneylender_probe pins him; this probe's three lenders are the ones it goes on to use)
    check("an abbey, a burgess and a neighbour are offered",
          set(cs) - {"moneylender"} == {"abbey", "burgess", "neighbour"}, str(sorted(cs)))
    ab, bu, ne = cs["abbey"], cs["burgess"], cs["neighbour"]
    ab_roles = set(one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": ab["cid"]})[0])
    bu_roles = set(one(conn, "MATCH (c:Character {id: $i}) RETURN c.roles", {"i": bu["cid"]})[0])
    from db import religion, religion_catalog
    monastic = religion_catalog.clergy_title(religion.county_faith(conn, home), "monastic")
    check("the abbey's lender is the house's head — an Abbot, or the faith's own title",
          bool(ab_roles & {"Abbot", monastic}), f"{ab_roles} (faith title {monastic})")
    check("the burgess is a Market Warden (found or minted)", "Market Warden" in bu_roles,
          str(bu_roles))
    check("both stand somewhere (LOCATED_IN)",
          bool(one(conn, "MATCH (c:Character {id: $i})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                   {"i": ab["cid"]})) and
          bool(one(conn, "MATCH (c:Character {id: $i})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                   {"i": bu["cid"]})))
    n_after = one(conn, "MATCH (c:Character) RETURN count(c)")[0]
    again = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}
    check("a second ask finds the same two (no second mint)",
          again["abbey"]["cid"] == ab["cid"] and again["burgess"]["cid"] == bu["cid"])
    check("and mints nobody", one(conn, "MATCH (c:Character) RETURN count(c)")[0] == n_after)
    check("the neighbour is the liege (regard 60 >= 20)", ne["cid"] == liege, ne["cid"])
    # coin-conservation 2026-10-25: a lender lends only what he holds. The abbey lends from its
    # county's CHURCH purse above ABBEY_KEEP_D (comb f1), never from the Abbot's own (empty) purse:
    # a parish chest at the keep offers nothing and says why; one with 100d above it cannot be
    # taken for 101d. (Then the three lenders are given deep purses, as the repayments and gifts
    # of earlier years would have made them, for the rest of the probe.)
    check("the abbey's county is named on the offer", ab.get("county_id") == home, str(ab))
    set_church(conn, home, fl.ABBEY_KEEP_D)
    state = fe._load_state(conn)
    ab = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}["abbey"]
    check("a parish chest at the keep offers nothing, and the offer says the lender is short",
          ab["ceiling_d"] == 0 and ab["lender_short"] and ab["capacity_d"] == 0, str(ab))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 5000", {"c": ab["cid"]})
    ab = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}["abbey"]
    check("the Abbot's own purse lends nothing (f1)", ab["capacity_d"] == 0, str(ab))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": ab["cid"]})
    r0 = fl.take(conn, pid, tid, "abbey", 10)
    check("and a loan asked of him is refused plainly, nothing struck",
          not r0["ok"] and "no coin" in r0["reason"] and not rows(
              conn, "MATCH (a:Character {id: $p})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence",
              {"p": pid, "b": ab["cid"]}), str(r0))
    set_church(conn, home, fl.ABBEY_KEEP_D + 100)
    ab_100 = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}["abbey"]
    check("a parish chest 100d over the keep offers no more than 100d", ab_100["ceiling_d"] == 100
          and ab_100["capacity_d"] == 100 and ab_100["lender_short"], str(ab_100))
    r1 = fl.take(conn, pid, tid, "abbey", 1000)
    check("1,000d cannot be had of it, and the chest is untouched",
          not r1["ok"] and r1.get("ceiling_d") == 100
          and church(conn, home) == fl.ABBEY_KEEP_D + 100, str(r1))
    set_church(conn, home, 10000000)
    for who in (bu["cid"], ne["cid"]):
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 10000000", {"c": who})
    cs = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}
    ab, bu, ne = cs["abbey"], cs["burgess"], cs["neighbour"]
    titles, _l, demesne = fe._bulk_world(conn)
    d0 = datetime.date.fromordinal(today)
    month_coin = sum(
        fe._render_month(t, demesne[t], d0.year, d0.month, "customary",
                         ((state.get("steward") or {}).get(t) or {}).get("stw", 8))[1]
        for t in sorted(titles) if titles[t]["tier"] == "Count" and t in demesne
        and titles[t]["holder"] == pid)
    check("ceilings are 3 / 2 / 4 months of the lord's coin render",
          (ab["ceiling_d"], bu["ceiling_d"], ne["ceiling_d"]) ==
          (3 * month_coin, 2 * month_coin, 4 * month_coin),
          f"{(ab['ceiling_d'], bu['ceiling_d'], ne['ceiling_d'])} vs month {month_coin}")
    check("the burgess charges 1.5 a month, the others nothing",
          (bu["rate"], ab["rate"], ne["rate"]) == (0.015, 0.0, 0.0))
    pre = fl.creditors_for(conn, state, title, mint=False)
    check("mint=False reads without minting",
          one(conn, "MATCH (c:Character) RETURN count(c)")[0] == n_after
          and len([o for o in pre if o["kind"] != "moneylender"]) == 3)

    # ---------------------------------------------------------------- B
    print("\nB. take (the burgess)")
    P = bu["ceiling_d"]
    tg0, cg0 = title_gold(conn, tid), gold(conn, bu["cid"])
    r = fl.take(conn, pid, tid, "burgess", P)
    check("take succeeds", r["ok"], str(r))
    key = r["loan"]["key"]
    e = edge(conn, pid, key)
    check("the OWES_DEBT edge is kind loan:burgess, to the Warden, for the sum",
          e is not None and e[0] == bu["cid"] and e[1] == P and e[2] == "loan:burgess"
          and e[3] == today, str(e))
    check("the treasury gained the principal", title_gold(conn, tid) == tg0 + P)
    check("the lender paid it out of the purse he held (nothing was set up to cover it)",
          gold(conn, bu["cid"]) == cg0 - P, f"{cg0} -> {gold(conn, bu['cid'])}")
    led = [json.loads(x[0]) for x in rows(
        conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.kind = 'purse' "
              "RETURN l.lines", {"t": tid})]
    check("a LedgerNode line names the loan and records the principal",
          any(str(ln.get("label", "")).startswith("A loan from ") and ln.get("amount") == P
              for lines in led for ln in lines), str(led))
    state = fe._load_state(conn)
    rec = state["loans"][key]
    qd = datetime.date.fromordinal(rec["day_due"])
    check("day_due is the first quarter day at least 60 days out",
          rec["day_due"] - today >= 60 and fm.quarter_day_of(qd) == "Lady Day", str(qd))
    check("the gage is the capital county, not yet active",
          state["gage"][key] == {"county_id": home, "creditor_cid": bu["cid"],
                                 "kind": "burgess", "active": False}, str(state["gage"].get(key)))
    check("a second loan of the same kind is refused",
          not fl.take(conn, pid, tid, "burgess", 10)["ok"])
    check("beyond the ceiling is refused",
          not fl.take(conn, pid, tid, "abbey", ab["ceiling_d"] + 1)["ok"])
    check("a seal not his own is refused",
          not fl.take(conn, liege, tid, "abbey", 10)["ok"])

    # ---------------------------------------------------------------- C
    print("\nC. month_step / settle")
    third = math.ceil(P / 3)
    i1 = int(round(P * 0.015))
    state = fe._load_state(conn)
    step = fl.month_step(conn, state, title, ctx_for(datetime.date(1066, 2, 1)))
    check("interest accrues at 1.5 per cent",
          any(p["i"] == i1 for _q, p in step["stmts"]), str(step["stmts"]))
    check("a third of the principal plus the interest is wanted, as a charge",
          step["gold_delta"] == -(third + i1) and step["wanted"] == {key: third + i1},
          f"{step['gold_delta']} vs {-(third + i1)}")
    check("the line names the creditor and the waterfall step",
          len(step["lines"]) == 1 and step["lines"][0]["step"] == "debt"
          and step["lines"][0]["amount"] == -(third + i1)
          and bu["name"] in step["lines"][0]["label"], str(step["lines"]))
    check("a re-run of the same month is inert",
          fl.month_step(conn, state, title, ctx_for(datetime.date(1066, 2, 1)))["lines"] == [])
    cg = gold(conn, bu["cid"])
    st = fl.settle(conn, state, title, {key: third + i1})
    fe._atomic(conn, step["stmts"] + st["stmts"])
    fe._save_state(conn, state)
    amount1 = P - third
    check("after paying the instalment the balance is the not-yet-due principal",
          edge(conn, pid, key)[1] == amount1, f"{edge(conn, pid, key)[1]} vs {amount1}")
    check("the creditor's purse was credited with it", gold(conn, bu["cid"]) == cg + third + i1)
    step2, st2, state = run_month(conn, title, datetime.date(1066, 3, 1), None)
    i2 = int(round(amount1 * 0.015))
    undue2 = P - math.ceil(2 * P / 3)
    due2 = amount1 + i2 - undue2
    check("the second account follows the schedule", step2["wanted"].get(key) == due2,
          f"{step2['wanted']} vs {due2}")
    amount2 = edge(conn, pid, key)[1]
    check("and leaves exactly the unmatured third", amount2 == undue2, f"{amount2} vs {undue2}")

    # ---------------------------------------------------------------- D
    print("\nD. repay")
    r1 = fl.repay(conn, pid, tid, key, 100)
    check("a partial repayment reduces the balance",
          r1["ok"] and r1["paid"] == 100 and edge(conn, pid, key)[1] == amount2 - 100, str(r1))
    cg = gold(conn, bu["cid"])
    tg = title_gold(conn, tid)
    r2 = fl.repay(conn, pid, tid, key, 10 ** 9)
    check("an over-large repayment is clamped to what is owed, and clears",
          r2["ok"] and r2["cleared"] and r2["paid"] == amount2 - 100, str(r2))
    check("the edge is gone, the loan and gage forgotten",
          edge(conn, pid, key) is None and key not in fe._load_state(conn)["loans"]
          and key not in fe._load_state(conn)["gage"])
    check("the coin went treasury -> creditor",
          title_gold(conn, tid) == tg - (amount2 - 100) and gold(conn, bu["cid"]) == cg + amount2 - 100)
    check("a ledger line names the repayment",
          any(str(ln.get("label", "")).startswith("Repaid to ") for x in rows(
              conn, "MATCH (l:LedgerNode) WHERE l.title_id = $t AND l.kind = 'purse' RETURN l.lines",
              {"t": tid}) for ln in json.loads(x[0])))
    check("repaying a cleared loan is refused", not fl.repay(conn, pid, tid, key, 10)["ok"])

    # ---------------------------------------------------------------- E
    print("\nE. a missed quarter -> the court")
    set_date(conn, datetime.date(1066, 1, 5))
    today = purse._today_ord(conn)
    P = bu["ceiling_d"]
    r = fl.take(conn, pid, tid, "burgess", P)
    check("the lord borrows again from the burgess", r["ok"], str(r))
    key = r["loan"]["key"]
    day_due = fe._load_state(conn)["loans"][key]["day_due"]
    for d in (datetime.date(1066, 2, 1), datetime.date(1066, 3, 1)):
        _s, st_, state = run_month(conn, title, d, 0)
    check("shortfalls before the quarter day are not a default",
          key not in state["loan_missed"] and not st_["flags"], str(state["loan_missed"]))
    apr = datetime.date(1066, 4, 1)
    step, st_, state = run_month(conn, title, apr, 0)
    check("past the quarter day the whole balance is wanted",
          step["wanted"][key] == edge(conn, pid, key)[1], str(step["wanted"]))
    check("the shortfall marks the loan missed and arms default_pending",
          state["loan_missed"].get(key) == apr.toordinal()
          and st_["flags"] == {"default_pending": [key]}, f"{state['loan_missed']} {st_['flags']}")
    n_deeds = one(conn, "MATCH (d:Deed) RETURN count(d)")[0]
    res = fl.consume_flags(conn, state, apr.toordinal() + 5)
    check("inside the month of grace a letter goes and nothing is pressed",
          res["pressed"] == [] and key in state["loan_letter"]
          and one(conn, "MATCH (d:Deed) RETURN count(d)")[0] == n_deeds
          and not state["gage"][key]["active"], str(res))
    res = fl.consume_flags(conn, state, apr.toordinal() + 31)
    did = f"deed_debt_default_{key}"
    deed = deeds.get(conn, did)
    check("a month on, the debt_default deed is recorded under its deterministic id",
          res["pressed"] == [key] and deed is not None and deed["kind"] == "debt_default"
          and deed["victim_id"] == bu["cid"] and deed["ref_id"] == key, str(deed))
    case = one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.court, k.state, "
                     "k.accused_id, k.accuser_id, k.crime", {"d": did})
    check("the creditor pressed it: a case against the lord before the shire",
          case is not None and case[0] == "shire" and case[2] == pid and case[3] == bu["cid"]
          and case[4] == "debt_default", str(case))
    check("the gage is active and redirects the county's coin to the creditor",
          fl.gage_redirect(state, home) == bu["cid"])
    check("the burgess lends no more", state["no_credit"].get(bu["cid"]) is True
          and not fl.take(conn, pid, tid, "burgess", 10)["ok"])
    n_cases = one(conn, "MATCH (k:CaseNode) RETURN count(k)")[0]
    n_deeds = one(conn, "MATCH (d:Deed) RETURN count(d)")[0]
    before = json.dumps({k: state[k] for k in ("loan_missed", "loan_letter", "loan_pressed",
                                              "gage", "no_credit")}, sort_keys=True)
    res = fl.consume_flags(conn, state, apr.toordinal() + 60)
    after = json.dumps({k: state[k] for k in ("loan_missed", "loan_letter", "loan_pressed",
                                             "gage", "no_credit")}, sort_keys=True)
    check("re-running changes nothing (no second deed, no second case)",
          res["pressed"] == [] and before == after
          and one(conn, "MATCH (k:CaseNode) RETURN count(k)")[0] == n_cases
          and one(conn, "MATCH (d:Deed) RETURN count(d)")[0] == n_deeds)
    owed = edge(conn, pid, key)[1]
    ga = fl.gage_apply(conn, state, home, owed + 1000)
    fe._atomic(conn, ga["stmts"])
    fe._save_state(conn, state)
    check("the gaged county's coin pays the balance and no more; the loan clears",
          ga["to_creditor"] == owed and ga["cleared"] and edge(conn, pid, key) is None
          and fl.gage_redirect(state, home) is None, str(ga["to_creditor"]))

    # ---------------------------------------------------------------- F
    print("\nF. the abbey")
    set_date(conn, datetime.date(1066, 1, 6))
    set_church(conn, home, 5000)
    tg_a, ab_purse = title_gold(conn, tid), gold(conn, ab["cid"])
    r = fl.take(conn, pid, tid, "abbey", 1000)
    check("the abbey lends", r["ok"], str(r))
    if not r["ok"] or "loan" not in r:
        print("  (stops here: no loan was struck: %s)" % (r,))
        return
    akey = r["loan"]["key"]
    gift = int(round(1000 * 0.10))
    check("the gift is a tenth, recorded at the ask", r["loan"]["gift_d"] == gift
          and r["loan"]["rate"] == 0.0)
    check("f1: the coin left the church purse (not the Abbot's) and reached the treasury",
          church(conn, home) == 4000 and gold(conn, ab["cid"]) == ab_purse
          and title_gold(conn, tid) == tg_a + 1000, f"{church(conn, home)} {title_gold(conn, tid)}")
    check("f1: the loan remembers the parish chest it came from",
          fe._load_state(conn)["loans"][akey].get("church_county") == home)
    set_church(conn, home, fl.ABBEY_KEEP_D + 50)
    ab_now = {c["kind"]: c for c in fl.creditors_for(conn, fe._load_state(conn), title)}["abbey"]
    check("f1: the keep is held back - only the 50d above it can be lent",
          ab_now["capacity_d"] == 50, str(ab_now["capacity_d"]))
    set_church(conn, home, 4000)
    r = fl.repay(conn, pid, tid, akey, 1000)
    check("clearing the principal adds the gift to the balance instead of ending it",
          r["ok"] and not r["cleared"] and r["gift_d"] == gift
          and edge(conn, pid, akey)[1] == gift, str(r))
    check("f1: the repayment went back into the church purse, not the Abbot's",
          church(conn, home) == 5000 and gold(conn, ab["cid"]) == ab_purse,
          f"{church(conn, home)} {gold(conn, ab['cid'])}")
    check("the gage stands until the gift is paid", akey in fe._load_state(conn)["gage"])
    r = fl.repay(conn, pid, tid, akey, gift)
    check("paying the gift ends it", r["ok"] and r["cleared"] and edge(conn, pid, akey) is None,
          str(r))
    check("f1: the tenth is the parish's too", church(conn, home) == 5000 + gift)
    r = fl.take(conn, pid, tid, "abbey", 1000)
    if not r["ok"] or "loan" not in r:
        print("  (stops here: no loan was struck: %s)" % (r,))
        return
    akey = r["loan"]["key"]
    state = fe._load_state(conn)
    state["loan_missed"][akey] = datetime.date(1066, 4, 1).toordinal()
    n_deeds = one(conn, "MATCH (d:Deed) RETURN count(d)")[0]
    res = fl.consume_flags(conn, state, datetime.date(1066, 5, 5).toordinal())
    check("a missed abbey loan takes the gage and records no deed",
          res["pressed"] == [akey] and state["gage"][akey]["active"]
          and fl.gage_redirect(state, home) == ab["cid"]
          and one(conn, "MATCH (d:Deed) RETURN count(d)")[0] == n_deeds, str(res))
    fe._save_state(conn, state)
    ab_purse = gold(conn, ab["cid"])
    state = fe._load_state(conn)
    ga = fl.gage_apply(conn, state, home, 300, econ_st=econ_mod.load(conn))
    fe._atomic(conn, ga["stmts"])
    fe._save_state(conn, state)
    check("f1: the gaged county's coin to an abbey rides church_credit to the parish chest, "
          "and no statement credits the Abbot",
          ga["to_creditor"] == 300 and ga["church_credit"] == {home: 300}
          and gold(conn, ab["cid"]) == ab_purse and edge(conn, pid, akey)[1] == 700, str(ga))
    # clear it so the neighbour's gage is the one standing
    fl.repay(conn, pid, tid, akey, 1000)
    fl.repay(conn, pid, tid, akey, gift)
    check("the abbey is paid off", edge(conn, pid, akey) is None
          and fl.gage_redirect(fe._load_state(conn), home) is None)

    # ---------------------------------------------------------------- G
    print("\nG. the neighbour")
    set_date(conn, datetime.date(1066, 1, 7))
    N = min(ne["ceiling_d"], 3000)
    r = fl.take(conn, pid, tid, "neighbour", N)
    check("the neighbour lends", r["ok"], str(r))
    nkey = r["loan"]["key"]
    state = fe._load_state(conn)
    due_n = state["loans"][nkey]["day_due"]
    check("a favour is owed: his next muster, until the quarter day",
          state["favours"].get(tid) == {"to": liege, "kind": "muster", "until_day": due_n},
          str(state["favours"]))
    state["loan_missed"][nkey] = datetime.date(1066, 4, 1).toordinal()
    op0 = opinion(conn, liege, pid)
    res = fl.consume_flags(conn, state, datetime.date(1066, 5, 5).toordinal())
    fe._save_state(conn, state)
    check("a missed neighbour loan takes the gage",
          res["pressed"] == [nkey] and fl.gage_redirect(state, home) == liege)
    check("his regard of the lord falls by 40", opinion(conn, liege, pid) == op0 - 40,
          f"{op0} -> {opinion(conn, liege, pid)}")
    check("a 'debt' casus is noted for the war catalog", state["casus"].get(tid) == "debt")

    # ---------------------------------------------------------------- I
    print("\nI. _service_debts leaves loans alone")
    other = one(conn, "MATCH (c:Character) WHERE c.id <> $p AND c.id <> $l AND "
                      "coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                {"p": pid, "l": liege})[0]
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OWES_DEBT {pence: 500, case_id: 'probe_wergild', "
                 "kind: 'wergild', opened_day: $d}]->(b)", {"a": pid, "b": other, "d": today})
    og, lg, pg = gold(conn, other), gold(conn, liege), gold(conn, pid)
    nloan = edge(conn, pid, nkey)[1]
    vw = fl.view(conn, fe._load_state(conn), title)
    kinds = sorted(d["kind"] for d in vw["debts"])
    check("the Debts view shows the loan beside the judgment", kinds == ["judgment", "neighbour"]
          and vw["total_owed_d"] == nloan + 500 and len(vw["offers"]) >= 2, str(kinds))
    gaged = [d for d in vw["debts"] if d["kind"] == "neighbour"][0]
    check("and the loan row carries creditor, rate, due day, gage and pressed state",
          gaged["creditor_cid"] == liege and gaged["gage_active"] and gaged["pressed"]
          and gaged["gage_county"] == home and gaged["day_due"] == due_n, str(gaged))
    je._service_debts(conn, today, [])
    check("the wergild edge was serviced and is gone", edge(conn, pid, "probe_wergild") is None
          and gold(conn, other) == og + 500)
    check("the lord paid exactly that and no loan penny", gold(conn, pid) == pg - 500)
    check("the loan edge is untouched, its creditor unpaid",
          edge(conn, pid, nkey)[1] == nloan and gold(conn, liege) == lg)

    # ---------------------------------------------------------------- H
    print("\nH. a creditor dies")
    # a fresh burgess loan; the old default's credit-bar is a probe fixture reset
    state = fe._load_state(conn)
    state["no_credit"].clear()
    fe._save_state(conn, state)
    set_date(conn, datetime.date(1066, 1, 8))
    r = fl.take(conn, pid, tid, "burgess", min(bu["ceiling_d"], 600))
    check("a burgess loan to carry across", r["ok"], str(r))
    hkey = r["loan"]["key"]
    old = bu["cid"]
    place = fe._load_state(conn)["loans"][hkey]["office"]["place_id"]
    new = "probe_loans_warden2"
    insert_placeholder_char(conn, new, "Aldwin Warden", datetime.date(1030, 1, 1), "Male",
                            roles=["Resident", "Market Warden"])
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": new, "l": place})
    amt = edge(conn, pid, hkey)[1]
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": old})
    res = fl.on_creditor_death(conn, old)
    e = edge(conn, pid, hkey)
    st = fe._load_state(conn)
    check("the loan passes to the office's next holder, balance intact",
          res["moved"] == [{"key": hkey, "to": new}] and e is not None and e[0] == new
          and e[1] == amt and e[2] == "loan:burgess", f"{res} {e}")
    check("the old edge is gone; terms and gage follow the new creditor",
          one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                    "RETURN r.pence", {"a": pid, "b": old}) is None
          and st["loans"][hkey]["creditor_cid"] == new
          and st["gage"][hkey]["creditor_cid"] == new)
    # the real hook: kill() the new Warden; he leaves a daughter, no office-mate. (P9: a burgess
    # loan goes to the town's OFFICE - the next Warden, else the town's head - before a personal
    # heir; debt_liberty_probe E.2 pins the head. Here the town is left with no head, so the
    # heir path under test is still the one reached.)
    _town = fl._town_of_place(conn, place)
    if _town:
        conn.execute("MATCH (:Character)-[h:HEADS]->(l:LocationNode {id: $l}) DELETE h", {"l": _town})
    kid = "probe_loans_heir"
    insert_placeholder_char(conn, kid, "Edith Warden", datetime.date(1050, 1, 1), "Female",
                            roles=["Resident"])
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": new, "b": kid})
    de.kill(conn, new, "illness", at_minute=389000 * 1440)
    e = edge(conn, pid, hkey)
    check("through death_engine.kill the loan passes to the dead man's heir",
          e is not None and e[0] == kid and e[1] == amt, str(e))
    de.kill(conn, kid, "illness", at_minute=389001 * 1440)
    st = fe._load_state(conn)
    check("with no heir and no office-mate the loan is forgiven, with a tiding",
          edge(conn, pid, hkey) is None and hkey not in st["loans"]
          and any("forgiven" in t["text"] for t in st["loan_tidings"]), str(st["loan_tidings"]))


    # ---------------------------------------------------------------- J
    print("\nJ. project loans (scarcity v2.7 / F15): a loan for a named work")
    from db import econ as _econ
    from db import finance_works as fw
    from db import merchant_travel as mt

    def total_money():
        return int(one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) \
            + int(one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0])

    # a work the land allows at the seat, not yet built (patched when the world offers none)
    state = fe._load_state(conn)
    state["no_credit"].clear()
    state["loans"] = {k: v for k, v in state["loans"].items() if v.get("title_id") != tid}
    state["loan_missed"] = {}
    # Economy round 2 (S6): a skilled steward cuts the project rate, so the plain-rate checks below run
    # with the copied world's steward snapshots cleared (J1b tests the cut itself).
    # ...and the steward_top alias too (finance_engine E1): an NPC-built world may alias a skilled
    # steward onto the lord's top title, which _steward_eff reads after the snapshot.
    state["steward"], state["steward_top"] = {}, {}
    fe._save_state(conn, state)
    wkeys = [k for k in sorted(fw.WORKS) if k != "market_charter"
             and not fl._check_work(conn, state, k, home, {home})[1]]
    if not wkeys:
        fw.WORKS["granary"]["needs"] = lambda *a, **k: ""
        wkeys = ["granary"]
    wkey = sorted(wkeys, key=lambda k: (-fw.WORKS[k]["cost_d"], k))[0]
    wkey2 = next((k for k in sorted(wkeys, key=lambda k: (-fw.WORKS[k]["cost_d"], k)) if k != wkey),
                 None)
    spec = fw.WORKS[wkey]
    set_date(conn, datetime.date(1067, 1, 1))
    today = purse._today_ord(conn)
    state = fe._load_state(conn)
    d0 = datetime.date.fromordinal(today)
    for c_ in fl.creditors_for(conn, state, title):       # lenders hold what they lend: refill them
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 10000000", {"c": c_["cid"]})
    set_church(conn, home, 10000000)                       # and the abbey's parish chest
    cs = {c["kind"]: c for c in fl.creditors_for(conn, state, title, for_work={"key": wkey})}
    month_coin, _dem, per = fl._month_coin(conn, state, title, home, d0)
    room = int(fl.PROJECT_SERVICE_CAP * month_coin)
    ccoin = max(fl.MIN_CEILING, per.get(home, month_coin))
    want_ceiling = {}
    for kind in cs:
        rate = fl.project_rate_m(kind)
        want_ceiling[kind] = max(0, min(spec["cost_d"], fl.PROJECT_CEILING_MONTHS * ccoin,
                                        int(room / (1.0 / 12 + rate))))
    check("J1 the offer carries the work, its name, a 360-day term in 12 instalments, the lender "
          "and the monthly service",
          all(c["for_work_key"] == wkey and c["work_name"] == spec["name"]
              and c["term_days"] == 360 and c["instalments"] == 12
              and c["lender_name"] == c["name"] and c["monthly_service_d"] > 0
              for c in cs.values()), str(cs))
    check("J1 the ceiling is min(the work's cost, 6 months' render of its county, what the "
          "month's coin can bear)",
          {k: c["ceiling_d"] for k, c in cs.items()} == want_ceiling,
          f"{ {k: c['ceiling_d'] for k, c in cs.items()} } vs {want_ceiling}")
    check("J1 interest is 200 / 250 / 350 bps a quarter by lender, no abbey gift",
          [round(cs[k]["rate"] * 3 * 10000) for k in ("abbey", "neighbour", "burgess")]
          == [200, 250, 350] and cs["abbey"]["gift_rate"] == 0.0)
    import copy as _copy
    st_s = _copy.deepcopy(state)
    top_s = fw._payers(conn, pid, tid, home)[1]
    st_s["steward"] = {top_s: {"cid": "stw_probe", "stw": 20, "honest": True}}
    cs_s = {c["kind"]: c for c in fl.creditors_for(conn, st_s, title, for_work={"key": wkey})}
    check("J1b a master steward cuts a quarter off every project rate and the offer SAYS so; "
          "no steward / skill 8 cuts nothing",
          all(abs(cs_s[k]["rate"] - cs[k]["rate"] * 0.75) < 1e-12 and "good books" in cs_s[k]["terms_text"]
              and cs_s[k]["monthly_service_d"] < cs[k]["monthly_service_d"] for k in cs)
          and abs(fl.project_rate_m("burgess", 8) - fl.project_rate_m("burgess")) < 1e-12,
          str({k: (cs_s[k]["rate"], cs[k]["rate"]) for k in cs}))
    bad = fl.creditors_for(conn, state, title, for_work={"key": "no_such_work"})
    check("J1 a work that does not exist leaves the ordinary offers and a work_error",
          bad and all(c["work_error"] == "unknown_work" and c["for_work_key"] == ""
                      and c["term_days"] != 360 for c in bad))
    check("J1 ... and take refuses it",
          not fl.take(conn, pid, tid, "burgess", 100, "no_such_work")["ok"])
    elsewhere = fl.take(conn, pid, tid, "burgess", 100, wkey, "not_my_county")
    check("J1 a county that is not the lord's is refused", not elsewhere["ok"], str(elsewhere))

    # the Warden's purse is empty: the merchants fund the loan with REAL coin
    ms = mt.hop_table(conn)["market"].get(home) or sorted(mt.hop_table(conn)["settlement_county"])[0]
    mid = "probe_loans_merchant"
    insert_placeholder_char(conn, mid, "Hob Chapman", datetime.date(1030, 1, 1), "Male",
                            roles=["Resident", "Merchant"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 9000", {"c": mid})
    e_ = _econ.load(conn)
    e_.setdefault("merchants", {}).setdefault(ms, []).append(mid)
    _econ.save(conn, e_)
    bu_cid = cs["burgess"]["cid"]
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": bu_cid})
    P = max(1, min(cs["burgess"]["ceiling_d"], 3000))
    m0, t0, g0 = total_money(), title_gold(conn, tid), gold(conn, mid)
    r = fl.take(conn, pid, tid, "burgess", P, wkey)
    check("J2 a burgess project loan is granted", r["ok"], str(r))
    jkey = r["loan"]["key"]
    check("J2 the treasury gained the principal, the merchant's purse paid it, and no coin was "
          "minted (all the money in the world is unchanged)",
          title_gold(conn, tid) == t0 + P and gold(conn, mid) == g0 - P
          and total_money() == m0 and gold(conn, bu_cid) == 0,
          f"treasury {title_gold(conn, tid) - t0} merchant {gold(conn, mid) - g0} "
          f"world {total_money() - m0}")
    st = fe._load_state(conn)
    rec = st["loans"][jkey]
    check("J2 the terms are frozen on the loan: the work, its county, 12 instalments, a year",
          rec["for_work_key"] == wkey and rec["work_county"] == home and rec["instalments"] == 12
          and rec["day_due"] == today + 360 and rec["gift_d"] == 0
          and abs(rec["rate"] - fl.project_rate_m("burgess")) < 1e-12, str(rec))
    again = fl.take(conn, pid, tid, "abbey", 100, wkey)
    check("J2 one loan at a time for a work: a second lender is refused", not again["ok"]
          and "financed" in again["reason"], str(again))
    # the schedule: a twelfth a month, to the year's end
    cg = gold(conn, bu_cid)
    first = fl.project_service_d(P, "burgess")
    stp, sti, st = run_month(conn, title, datetime.date(1067, 2, 1), None)
    check("J3 the first account wants a twelfth of the principal and a month's interest on it",
          stp["wanted"].get(jkey) == first, f"{stp['wanted']} vs {first}")
    paid_total, cleared_at = stp["wanted"].get(jkey, 0), None
    for i in range(1, 12):
        d = datetime.date(1067 + (1 + i) // 12, 1 + (1 + i) % 12, 1)
        stp, sti, st = run_month(conn, title, d, None)
        paid_total += stp["wanted"].get(jkey, 0)
        if edge(conn, pid, jkey) is None:
            cleared_at = i + 1
            break
    check("J3 paid in full each month, the loan clears at the twelfth account",
          cleared_at == 12, f"cleared at {cleared_at}")
    check("J3 the Warden's purse took every instalment (principal + interest)",
          gold(conn, bu_cid) == cg + paid_total and paid_total > P, f"{paid_total} vs {P}")
    want_int = P * fl.project_rate_m("burgess") * 6.5     # a month's rate on a balance falling by a twelfth
    check("J3 total interest is 3.5 per cent a quarter (a third of it a month) on a falling balance",
          abs((paid_total - P) - want_int) <= 40, f"{paid_total - P} vs {want_int:.0f} of {P}")

    # abandoning the work does not cancel the debt: the view says where the work stands
    set_date(conn, datetime.date(1068, 1, 1))
    st = fe._load_state(conn)
    st["no_credit"].clear()
    fe._save_state(conn, st)
    r = fl.take(conn, pid, tid, "abbey", min(1000, want_ceiling["abbey"]), wkey)
    check("J4 an abbey project loan (200 bps a quarter, no gift)", r["ok"]
          and r["loan"]["gift_d"] == 0, str(r))
    if not r["ok"] or "loan" not in r:
        print("  (stops here: no loan was struck: %s)" % (r,))
        return
    akey = r["loan"]["key"]
    vw = fl.view(conn, fe._load_state(conn), title)
    row = next(x for x in vw["debts"] if x["key"] == akey)
    check("J4 the Debts row carries the work, its county, the term, the service, the lender and "
          "where the work stands (idle: never begun)",
          row["for_work_key"] == wkey and row["work_name"] == spec["name"]
          and row["work_county"] == home and row["term_days"] == 360 and row["instalments"] == 12
          and row["monthly_service_d"] > 0 and row["lender_name"] == row["creditor"]
          and row["work_status"] == "idle", str(row))
    ab_ = fw.abandon_work(conn, pid, tid, home)             # nothing running: a no-op, never a cancel
    check("J4 abandoning (or never raising) the work leaves the debt standing",
          edge(conn, pid, akey) is not None and akey in fe._load_state(conn)["loans"]
          and not ab_["ok"], str(ab_))

    # three instalments missed in a row arm the default before the term is out
    st = fe._load_state(conn)
    flags_at = []
    for i in range(3):
        d = datetime.date(1068, 2 + i, 1)
        stp, sti, st = run_month(conn, title, d, 0)
        flags_at.append(bool(sti["flags"].get("default_pending")) or akey in st["loan_missed"])
    check("J5 two instalments missed in a row arm nothing; the third marks the loan missed "
          "(default pending) months before the term",
          flags_at == [False, False, True] and st["loan_missed"][akey] < st["loans"][akey]["day_due"],
          f"{flags_at} {st['loan_missed']}")

    # a lord cannot take on more instalments than a month's coin can bear
    st = fe._load_state(conn)
    load = fl._service_load(st, tid)
    check("J6 the instalments already owed are counted against the cap on a new project loan",
          load > 0)
    if wkey2:
        cs2 = {c["kind"]: c for c in fl.creditors_for(conn, st, title, for_work={"key": wkey2})}
        # the month's coin AS OF NOW (the render moves with the harvest month; the J1 figure is January's)
        mc_now = fl._month_coin(conn, st, title, home, datetime.date.fromordinal(fl._today(conn)))[0]
        room_left = max(0, int(fl.PROJECT_SERVICE_CAP * mc_now) - load)
        check("J6 ... so the next offer shrinks to what the rest of the month's coin can bear",
              cs2["burgess"]["ceiling_d"] <= int(room_left / (1.0 / 12
                                                              # S6: the monthly pass re-took the steward snapshot
                                                              + fl.project_rate_m("burgess", fl._steward_eff(conn, st, title)))),
              str({k: c["ceiling_d"] for k, c in cs2.items()}) + f" room {room_left}")


if __name__ == "__main__":
    main()
