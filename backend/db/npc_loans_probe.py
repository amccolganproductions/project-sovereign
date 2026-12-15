"""NPC project loans probe (scarcity v2.7 / F15; db/npc_debt.py + db/ruler_ai.py).

Runs offline on a COPY of the world (no server, no model):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe npc_loans_probe

  A  the pure rules (npc_debt): the level instalment amortises to nothing in 24 months;
     project_loan_want - the COVER rule (his chest must hold the other half), the cap
     (half the cost), the 1.5x SERVICE rule, the return-beats-the-rate rule, the RASH
     skip, outright-affordable means no loan; a record holding a loan survives settle
  B  ruler_ai.month on the real world - a ruler who cannot afford the best work borrows:
     the principal comes out of a living MERCHANT's purse (statement == the credit to his
     treasury: nothing minted), the loan is written on his debt record, logged `borrow`,
     the work starts; the cover rule, the service rule, one loan only (and one work at a
     time), no merchant with the coin = no loan, the lender keeps a pound, the realm's
     richest merchant is preferred to a richer stranger, the sensible wait a few months
     instead, the rash borrow regardless of return and surplus
  C  service: each month's instalment from his pool to the lender's purse (statement),
     24 months amortise it to nothing (`repaid` logged, record forgotten, total credited
     = total paid); an instalment he cannot meet is MISSED (`loan_missed`): it stays owed
     to the lender on the loan (review-fix H2), the missed run is his distress (indebted),
     and the lender is not paid; a replayed month is a no-op
  D  the lender dies: his heir takes the loan, else it is forgiven (both through
     ruler_ai.month and the finance_loans death hook); a seal that became a player's is
     written off
  E  solvency undoes a start AND its loan (the lender's statement zeroed in place, the
     principal gone from his delta, the record and the log line removed)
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


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def gold(conn, cid):
    return int(one(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.gold, 0)", {"i": cid})[0])


# ---------------------------------------------------------------------------
def section_a():
    print("A. the pure rules")
    from db import npc_debt as nd
    r = nd.PROJECT_LOAN_RATE_M
    svc = nd.project_service_d(10000)
    bal = 10000
    for _ in range(nd.PROJECT_LOAN_TERM_M):
        bal = bal + int(round(bal * r)) - svc
    check("A1 the level instalment amortises a loan to nothing over the term (rounded up)",
          abs(bal) <= 3 * nd.PROJECT_LOAN_TERM_M and svc * 24 > 10000, f"left {bal}, svc {svc}")
    rate_ok = r * nd.PROJECT_LOAN_RETURN_MARGIN * 1.01
    surplus_ok = nd.PROJECT_LOAN_SERVICE_COVER * nd.project_service_d(2600) * 1.01
    check("A2 the COVER rule: he borrows what his chest lacks, up to half the cost",
          nd.project_loan_want(5200, 2600, surplus_ok, rate_ok) == 2600
          and nd.project_loan_want(5200, 3200, surplus_ok, rate_ok) == 2000, "")
    check("A2 ... but a chest that cannot cover the other half is refused",
          nd.project_loan_want(5200, 2500, 10 ** 6, rate_ok) == 0)
    check("A2 ... and one who can afford it outright borrows nothing",
          nd.project_loan_want(5200, 5200, 10 ** 6, rate_ok) == 0
          and nd.project_loan_want(5200, 9000, 10 ** 6, rate_ok) == 0)
    check("A3 the SERVICE rule: his monthly surplus must cover 1.5x the instalment",
          nd.project_loan_want(5200, 2600, nd.PROJECT_LOAN_SERVICE_COVER
                               * nd.project_service_d(2600) - 1, rate_ok) == 0
          and nd.project_loan_want(5200, 2600, nd.PROJECT_LOAN_SERVICE_COVER
                                   * nd.project_service_d(2600), rate_ok) == 2600)
    check("A4 the RETURN rule: the work's monthly return per penny must beat the rate with margin",
          nd.project_loan_want(5200, 2600, 10 ** 6, r) == 0
          and nd.project_loan_want(5200, 2600, 10 ** 6,
                                   r * nd.PROJECT_LOAN_RETURN_MARGIN) == 2600)
    check("A5 the RASH skip both tests (but a work that returns nothing is still refused)",
          nd.project_loan_want(5200, 2600, 0, r * 0.1, rash=True) == 2600
          and nd.project_loan_want(5200, 2600, 0, 0.0, rash=True) == 0)
    # a record that holds a loan is not forgotten by settle; one without is
    st = {}
    nd.open_project_loan(st, "T", 100, 2000, "m1", "Hob", "mine_works", "c1", "1066-01")
    out = nd.settle(st, "T", 500, 1000, 800, 500, 400, 130)
    check("A6 a record holding a project loan survives a clean month (and stays solvent)",
          nd.rec_of(st, "T") is not None and nd.status_of(st, "T") == "solvent"
          and nd.project_loan_of(st, "T")["rem_d"] == 2000 and out["take"] == 0, str(st))
    check("A6 ... a second loan on the same record is refused (one only)",
          nd.open_project_loan(st, "T", 130, 500, "m2", "Bob", "granary", "c1", "1066-02") is None)
    st2 = {}
    nd.settle(st2, "U", 500, 1000, 800, 500, 400, 100)
    check("A6 ... and a record with nothing in it is still not kept", nd.rec_of(st2, "U") is None)
    # merge_into carries the loan to the new seat
    nd.merge_into(st, "T", "T2", 140)
    check("A7 a ruler who rises takes his loan to the new seat (merge_into)",
          nd.project_loan_of(st, "T2") is not None and nd.rec_of(st, "T") is None)


# ---------------------------------------------------------------------------
def build(conn, fe):
    """The fixtures every later section shares."""
    from db import ruler_ai_probe as rap
    from db import econ
    from db import finance_works as fw
    from db import merchant_travel as mt
    from db import ruler_ai as ra
    from db import temperament
    from db.placeholder_generator import insert_placeholder_char

    base_state = fe._load_state(conn)
    d0 = datetime.date.fromordinal(rap.today_ord(conn))
    d0 = (d0.replace(day=1) + datetime.timedelta(days=64)).replace(day=1)
    ctx0 = rap.build_ctx(conn, fe, d0, copy.deepcopy(base_state))
    market = mt.hop_table(conn)["market"]
    pick = None
    for holder, top, cs in rap.npc_rulers(ctx0):
        if cs and any(c in market for _t, c in cs):
            pick = (holder, top, cs)
            break
    if not pick:
        return None
    holder, top, cs = pick
    ctid, county = next((t, c) for t, c in cs if c in market)
    held = {c for _t, c in cs}
    far = next(c for c in sorted(market) if c not in held)
    pool = [top] + [c for c, _ in cs if c != top]
    return dict(rap=rap, econ=econ, fw=fw, mt=mt, ra=ra, temperament=temperament,
                insert=insert_placeholder_char, base_state=base_state, d0=d0, holder=holder,
                top=top, cs=cs, ctid=ctid, county=county, far=far, pool=pool, market=market)


class World:
    def __init__(self, conn, fe, fx):
        self.conn, self.fe, self.fx = conn, fe, fx
        self.made = set()
        self.cost = fx["fw"].WORKS["mine_works"]["cost_d"]

    def merchants(self, spec):
        """spec = [(cid, gold, 'near'|'far')]: living merchant souls on the econ roster."""
        fx = self.fx
        for cid, g, _w in spec:
            if cid not in self.made:
                fx["insert"](self.conn, cid, "Probe " + cid, datetime.date(1030, 1, 1), "Male",
                             roles=["Resident", "Merchant"])
                self.made.add(cid)
            self.conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.is_dead = false",
                              {"c": cid, "g": int(g)})
        roster = {}
        for cid, _g, where in spec:
            sid = fx["market"][fx["county"] if where == "near" else fx["far"]]
            roster.setdefault(sid, []).append(cid)
        return roster

    def run(self, vals, spendable, net, pm, spec=None, rec=None, building=None, month=0,
            state=None, econ_st=None, seed_net=None, gold_zero=False, wants=True, keep=None,
            steward=None):
        """One month on a state (a fresh one unless given). Returns (st, ctx, res, e)."""
        fx, conn, fe = self.fx, self.conn, self.fe
        ra, rap, fw, econ = fx["ra"], fx["rap"], fx["fw"], fx["econ"]
        if state is None:
            st = copy.deepcopy(fx["base_state"])
            # Economy round 2 (S6): a skilled steward now cuts the rate, so the plain-rate checks run
            # without the copied world's steward snapshot (B1c below tests the cut itself).
            st["steward"] = ({fx["top"]: steward} if steward else {})
            st["ruler_ai"] = {"building": dict(building or {})}
            st["npc_debt"] = {}
            st["npc_debt_log"] = []
            st["npc_ai_log"] = []
            if rec is not None:
                st["npc_debt"][fx["top"]] = rec
            if seed_net is not None:
                st["ruler_ai"].setdefault("rulers", {}).setdefault(fx["top"], {})["net_c"] = \
                    [int(seed_net)] * 2
        else:
            st = state
        e = econ_st if econ_st is not None else econ.load(conn)
        if spec is not None:
            e["merchants"] = self.merchants(spec)
        d = fx["d0"]
        for _ in range(month):
            d = (d + datetime.timedelta(days=32)).replace(day=1)
        ctx = rap.build_ctx(conn, fe, d, st)
        ctx["econ"] = e
        for t_ in ctx["titles"].values():
            t_["military_strength"] = 0
        for p in fx["pool"]:
            ctx["titles"][p]["gold"] = 0
        house = int(ctx["titles"][fx["top"]].get("_wages") or 0) \
            + int(ctx["titles"][fx["top"]].get("_lights") or 0)
        reserve = ra.reserve_of(vals, house, net, ra.war_chest_of(0))
        ctx["gold_delta"][fx["top"]] = int(net)
        ctx["titles"][fx["top"]]["gold"] = 0 if gold_zero else \
            int(keep if keep is not None else reserve + int(spendable) - int(net))
        real = (ra._needs, fw.monthly_return_d, fw._work_need_score, ra._wars_by_top,
                ra.wants_to_build, ra.works_weights)
        # ECONOMIC works only: whether a ruler turns to war works or economic ones first is a keyed roll
        # on (title, month), so on some worlds the tested ruler rolls "war" and builds stables with his
        # own coin, never borrowing (found 10-27 on northwatchmoor: stables, no loan, B1/B2/B6/B7/B9 failed)
        ra.works_weights = lambda vals_, martial_: (200.0, 5.0)   # weights are on the 100 scale; 5 is the floor, under WORKS_INCLINED_AT
        ra._needs = lambda *a, **k: ""
        fw._work_need_score = lambda e_, c_, k_: 1.0
        fw.monthly_return_d = lambda e_, c_, k_, v_=0, hidden=None: \
            pm * fw.WORKS[k_]["cost_d"] if k_ == "mine_works" else 0.0
        ra._wars_by_top = lambda c_: set()
        ra.wants_to_build = lambda tid, mkey, v: bool(wants) and tid == fx["top"]
        try:
            with rap._Vals(fx["temperament"], {fx["holder"]: vals}):
                res = ra.month(conn, ctx)
        finally:
            (ra._needs, fw.monthly_return_d, fw._work_need_score, ra._wars_by_top,
             ra.wants_to_build, ra.works_weights) = real
        return st, ctx, res, e


# ---------------------------------------------------------------------------
def section_bcde(conn, fe):
    print("B-E. the ruler AI on the real world")
    fx = build(conn, fe)
    if not fx:
        check("an NPC ruler with a market county (SKIP: none)", True)
        return
    ra, rap, fw = fx["ra"], fx["rap"], fx["fw"]
    from db import npc_debt as nd
    from db import finance_loans as fl
    w = World(conn, fe, fx)
    top, county, ctid = fx["top"], fx["county"], fx["ctid"]
    cost = w.cost
    if "mine_works" in fw.works_of(rap.build_ctx(conn, fe, fx["d0"], copy.deepcopy(fx["base_state"]))
                                    ["county_blobs"].get(county))["built"]:
        check("B (SKIP: the county already has its mine works)", True)
        return
    SENSIBLE = rap.GREEDY_RATIONAL
    RASH = dict(rap.EVEN, greed=40, ambition=40)       # greedy and vain: restraint_lag 2
    check("setup: the sensible ruler is not rash, the other is",
          ra.restraint_lag(SENSIBLE) < nd.PROJECT_LOAN_RASH_LAG
          <= ra.restraint_lag(RASH))
    good_pm = nd.PROJECT_LOAN_RATE_M * nd.PROJECT_LOAN_RETURN_MARGIN * 1.6
    spend = int(cost * 0.55)                       # covers the other half; lacks 45 per cent
    need = cost - spend
    svc = nd.project_service_d(need)
    net_ok = int(1.6 * nd.PROJECT_LOAN_SERVICE_COVER * svc)      # covers the service, 1.6x over
    rich = [("probe_nl_m1", 20000, "near")]
    started = lambda res: [s for s in res["starts"] if s["top"] == top]    # noqa: E731

    # ---------------------------------------------------------------- B
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, spec=rich, seed_net=net_ok)
    pl = nd.project_loan_of(st, top)
    check("B1 a ruler who lacks the best work's price BORROWS: a project loan is on his record "
          "(the work, its county, 0.5 per cent a month, 24 months, the lender)",
          pl is not None and pl["work"] == "mine_works" and pl["county"] == county
          and pl["rate_m"] == 0.005 and pl["term_m"] == 24 and pl["lender"] == "probe_nl_m1"
          and pl["principal_d"] == pl["rem_d"] == need and pl["service_d"] == svc, str(pl))
    check("B1 ... the work starts at once, the loan is logged `borrow`, and the status is "
          "still solvent (a project loan is not distress debt)",
          len(started(res)) == 1 and nd.status_of(st, top) == "solvent" and nd.debt_of(st, top) == 0
          and [x for x in st["npc_ai_log"] if x["kind"] == "borrow"
               and x["principal"] == need and x["lender"] == "probe_nl_m1"], str(st["npc_ai_log"]))
    # B1c (S6): the same borrower with a master steward (20) pays a quarter less interest, and the
    # loan on his record carries that rate and its service
    st_c, _ctx_c, _res_c, _e_c = w.run(SENSIBLE, spend, net_ok, good_pm, spec=rich, seed_net=net_ok,
                                       steward={"cid": "stw_probe", "stw": 20, "honest": True})
    pl_c = nd.project_loan_of(st_c, top)
    r_c = nd.PROJECT_LOAN_RATE_M * 0.75
    check("B1c a master steward cuts a quarter off the project loan's rate (0.375 per cent a month); "
          "none cuts nothing",
          pl_c is not None and abs(pl_c["rate_m"] - r_c) < 1e-12
          and pl_c["service_d"] == nd.project_service_d(pl_c["principal_d"], r_c)
          and pl_c["service_d"] < pl["service_d"] and abs(nd.credit_mult(0) - 1.0) < 1e-12
          and abs(nd.credit_mult(8) - 1.0) < 1e-12, str(pl_c))
    stm = [(q, p) for q, p in ctx["module_stmts"] if "c.gold" in q]
    g0 = gold(conn, "probe_nl_m1")
    for q, p in stm:
        conn.execute(q, p)
    spent = g0 - gold(conn, "probe_nl_m1")
    pool_delta = sum(ctx["gold_delta"].get(p, 0) for p in fx["pool"])
    # the same month for a ruler whose chest is bigger by the principal (he needs no loan)
    st_b, ctx_b, res_b, _e = w.run(SENSIBLE, spend + need, net_ok, good_pm, spec=rich,
                                   seed_net=net_ok)
    pool_b = sum(ctx_b["gold_delta"].get(p, 0) for p in fx["pool"])
    check("B2 NO COIN MINTED: the merchant's purse falls by exactly the principal, and the "
          "ruler's pool ends the month exactly the principal above what the same ruler with "
          "his own coin would have (the work costs both the same)",
          len(stm) == 1 and spent == need
          and nd.project_loan_of(st_b, top) is None and len(started(res_b)) == 1
          and pool_delta - pool_b == need,
          f"merchant {spent} vs {need}; pool {pool_delta} vs {pool_b}")

    st, ctx, res, e = w.run(SENSIBLE, int(cost * 0.45), net_ok, good_pm, spec=rich, seed_net=net_ok)
    check("B3 the COVER rule: a chest that cannot cover the other half borrows nothing and "
          "SAVES (a goal is kept)",
          nd.project_loan_of(st, top) is None and not started(res) and ra.goal_of(st, top),
          str(nd.project_loan_of(st, top)))

    st, ctx, res, e = w.run(SENSIBLE, spend, int(0.4 * nd.PROJECT_LOAN_SERVICE_COVER * svc),
                            good_pm, spec=rich, seed_net=int(0.4 * nd.PROJECT_LOAN_SERVICE_COVER * svc))
    check("B4 the SERVICE rule: a surplus that cannot carry 1.5x the instalment gets no loan",
          nd.project_loan_of(st, top) is None and not res["loans"])

    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, nd.PROJECT_LOAN_RATE_M * 0.5, spec=rich,
                            seed_net=net_ok)
    check("B5 the RETURN rule: a work that does not beat the rate with margin gets no loan "
          "from a sensible ruler", nd.project_loan_of(st, top) is None and not res["loans"])

    st, ctx, res, e = w.run(RASH, spend, int(0.4 * nd.PROJECT_LOAN_SERVICE_COVER * svc),
                            nd.PROJECT_LOAN_RATE_M * 0.5, spec=rich, seed_net=1)
    pl = nd.project_loan_of(st, top)
    check("B6 the RASH borrow even when the return does not beat the rate and the surplus "
          "cannot carry it (and it is logged as rash)",
          pl is not None and len(started(res)) == 1
          and [x for x in st["npc_ai_log"] if x["kind"] == "borrow" and x["rash"]], str(pl))
    st, ctx, res, e = w.run(RASH, spend, net_ok, 0.0, spec=rich)
    check("B6 ... but not for a work that returns nothing", nd.project_loan_of(st, top) is None)

    # a few months' saving (need / net < the wait) -> he waits instead of borrowing
    near_net = max(1, need // (nd.PROJECT_LOAN_MIN_WAIT_M - 2))
    st, ctx, res, e = w.run(SENSIBLE, spend, near_net, good_pm, spec=rich, seed_net=near_net)
    check("B7 a sensible ruler who is a few months from the price waits and saves "
          "(no loan, a goal)", nd.project_loan_of(st, top) is None and not started(res)
          and ra.goal_of(st, top) is not None)

    pre = {"project_loan": {"principal_d": 1000, "rem_d": 900, "rate_m": 0.005, "term_m": 24,
                            "service_d": 45, "lender": "probe_nl_m1", "lender_name": "x",
                            "work": "granary", "county": "elsewhere", "since": 1,
                            "last_m": "1000-01", "paid_m": 3, "missed": 0}}
    rec = nd._new_rec()
    rec.update(pre)
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, spec=rich, rec=rec, seed_net=net_ok)
    check("B8 ONE LOAN ONLY: a ruler already paying one borrows no more",
          nd.project_loan_of(st, top)["work"] == "granary" and not res["loans"])
    bld = {county: {"key": "granary", "done_day": fx["d0"].toordinal() + 90, "start_day": 1,
                    "title": ctid, "top": top, "paid": {}, "months": 3, "inst_d": 1, "inst_n": 3,
                    "inst_month": "9999-99", "stalled": 0, "materials": {}, "got": {}}}
    st, ctx, res, e = w.run(SENSIBLE, 10 * cost, net_ok, good_pm, spec=rich, rec=copy.deepcopy(rec),
                            building=bld, seed_net=net_ok)
    check("B8 ... and, while that loan stands, he raises one work at a time (none new while "
          "his own is in hand)", not started(res))

    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, spec=[], seed_net=net_ok)
    check("B9 NO MERCHANT, NO LOAN: nothing is minted to lend", nd.project_loan_of(st, top) is None
          and not [1 for q, _p in ctx["module_stmts"] if "c.gold" in q] and not started(res))
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm,
                            spec=[("probe_nl_m1", need + 100, "near")], seed_net=net_ok)
    check("B9 ... a merchant must be left a pound: one who has only the principal and a little "
          "over lends nothing", nd.project_loan_of(st, top) is None)
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm,
                            spec=[("probe_nl_m1", need + nd.PROJECT_LOAN_LENDER_KEEP_D, "near")],
                            seed_net=net_ok)
    check("B9 ... and one who can spare it and keep a pound does",
          nd.project_loan_of(st, top) is not None)

    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, seed_net=net_ok,
                            spec=[("probe_nl_m1", need + 1000, "near"),
                                  ("probe_nl_m2", need + 90000, "far")])
    check("B10 the lender is a merchant of his own realm when one can spare it, "
          "not a richer stranger", nd.project_loan_of(st, top)["lender"] == "probe_nl_m1")
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, seed_net=net_ok,
                            spec=[("probe_nl_m1", 100, "near"),
                                  ("probe_nl_m2", need + 5000, "far")])
    check("B10 ... else the nearest who can (a merchant elsewhere)",
          nd.project_loan_of(st, top) is not None
          and nd.project_loan_of(st, top)["lender"] == "probe_nl_m2")
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, seed_net=net_ok,
                            spec=[("probe_nl_m1", 50000, "near"),
                                  ("probe_nl_m3", 90000, "near")])
    check("B10 the richest merchant of the realm is the lender",
          nd.project_loan_of(st, top)["lender"] == "probe_nl_m3")

    # ---------------------------------------------------------------- C
    print("C. the service")
    loan_rec = lambda: nd._new_rec() | {"project_loan": {    # noqa: E731
        "principal_d": 2400, "rem_d": 2400, "rate_m": 0.005, "term_m": 24,
        "service_d": nd.project_service_d(2400), "lender": "probe_nl_m1", "lender_name": "Hob",
        "work": "mine_works", "county": county, "since": 1, "last_m": "1000-01",
        "paid_m": 0, "missed": 0}}
    pay = nd.project_service_d(2400)
    interest = int(round(2400 * 0.005))
    w.merchants([("probe_nl_m1", 1000, "near")])
    e = fx["econ"].load(conn)
    e["merchants"] = w.merchants([("probe_nl_m1", 1000, "near")])
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=loan_rec(), econ_st=e, keep=4000,
                            wants=False)
    pl = nd.project_loan_of(st, top)
    cr = [p for q, p in ctx["module_stmts"] if "c.gold" in q and "+" in q]
    base_pool = sum(w.run(SENSIBLE, 0, 0, 0.0, econ_st=e, keep=4000, wants=False)[1]
                    ["gold_delta"].get(p, 0) for p in fx["pool"])
    check("C1 each month his pool pays the instalment to the lender's purse (a credit "
          "statement of exactly that sum), and the balance falls by its principal share",
          len(cr) == 1 and cr[0] == {"c": "probe_nl_m1", "p": pay}
          and pl["rem_d"] == 2400 - (pay - interest) and pl["paid_m"] == 1
          and sum(ctx["gold_delta"].get(p, 0) for p in fx["pool"]) == base_pool - pay,
          f"{cr} {pl} {sum(ctx['gold_delta'].get(p, 0) for p in fx['pool'])} vs {base_pool - pay}")
    snap = (copy.deepcopy(st["npc_debt"]), dict(ctx["gold_delta"]))
    ra.month(conn, ctx)
    check("C1 a replayed month changes nothing",
          (st["npc_debt"], ctx["gold_delta"]) == snap)

    # 24 months amortise it to nothing
    st = None
    credited = 0
    cleared_at = None
    for m in range(26):
        st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=loan_rec() if st is None else None,
                                state=st, econ_st=e, month=m, keep=4000, wants=False)
        for q, p in ctx["module_stmts"]:
            if "c.gold" in q and "+" in q:
                credited += p["p"]
        if nd.project_loan_of(st, top) is None:
            cleared_at = m + 1
            break
    rem, want_total = 2400, 0
    while rem > 0:                                   # the schedule, worked independently
        i_ = max(1, int(round(rem * 0.005)))
        p_ = min(pay, rem + i_)
        want_total += p_
        rem -= p_ - i_
    check("C2 24 level instalments pay the loan off (record forgotten, `repaid` logged)",
          cleared_at in (24, 25) and nd.rec_of(st, top) is None
          and [x for x in st["npc_ai_log"] if x["kind"] == "repaid" and x["principal"] == 2400],
          f"cleared at {cleared_at}")
    check("C2 the lender was credited exactly the schedule: the principal and the interest",
          credited == want_total and credited > 2400, f"{credited} vs {want_total}")

    # an instalment he cannot meet is MISSED -> the distress debt
    e = fx["econ"].load(conn)
    e["merchants"] = w.merchants([("probe_nl_m1", 1000, "near")])
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=loan_rec(), econ_st=e, gold_zero=True,
                            wants=False)
    pl = nd.project_loan_of(st, top)
    check("C3 a missed instalment: the lender is NOT paid, the instalment stays owed to him on the "
          "loan with its interest (review-fix H2: it used to leave the loan for a debt owed to "
          "nobody), the missed run is his distress (indebted), and `loan_missed` is logged",
          not [1 for q, _p in ctx["module_stmts"] if "c.gold" in q]
          and nd.debt_of(st, top) == pay and nd.status_of(st, top) == "indebted"
          and pl["missed"] == 1 and pl["rem_d"] == 2400 + interest and pl["late"] == 1
          and [x for x in st["npc_ai_log"] if x["kind"] == "loan_missed" and x["due"] == pay],
          f"{nd.debt_of(st, top)} {pl}")
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, state=st, econ_st=e, month=1, keep=50000,
                            wants=False)
    check("C3 ... and next month, with coin, he pays again (the loan goes on)",
          nd.project_loan_of(st, top)["paid_m"] == 1)
    # in receivership the creditors hold the purse: the instalment is missed, never paid
    rb = loan_rec()
    rb.update(status="bankrupt", d=5000, since=1)
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=rb, econ_st=e, keep=4000, wants=False)
    check("C4 a ruler in receivership misses the instalment whatever his purse holds",
          nd.project_loan_of(st, top)["missed"] == 1
          and not [1 for q, _p in ctx["module_stmts"] if "c.gold" in q], "")

    # ---------------------------------------------------------------- D
    print("D. the lender dies / the seal changes hands")
    kid = "probe_nl_heir"
    fx["insert"](conn, kid, "Edith Probe", datetime.date(1050, 1, 1), "Female", roles=["Resident"])
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": "probe_nl_m1", "b": kid})
    conn.execute("MATCH (c:Character {id: 'probe_nl_m1'}) SET c.is_dead = true")
    e = fx["econ"].load(conn)
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=loan_rec(), econ_st=e, keep=4000, wants=False)
    pl = nd.project_loan_of(st, top)
    cr = [p for q, p in ctx["module_stmts"] if "c.gold" in q and "+" in q]
    check("D1 a dead lender's heir takes the loan and is paid (ruler_ai.month)",
          pl is not None and pl["lender"] == kid and cr and cr[0]["c"] == kid, f"{pl} {cr}")
    conn.execute("MATCH (a:Character {id: 'probe_nl_m1'})-[r:IS_PARENT_OF]->(b:Character {id: $b}) "
                 "DELETE r", {"b": kid})
    st, ctx, res, e = w.run(SENSIBLE, 0, 0, 0.0, rec=loan_rec(), econ_st=e, keep=4000, wants=False)
    check("D2 with no heir the loan is forgiven (`loan_forgiven`), no instalment is paid",
          nd.project_loan_of(st, top) is None and nd.rec_of(st, top) is None
          and [x for x in st["npc_ai_log"] if x["kind"] == "loan_forgiven"]
          and not [1 for q, _p in ctx["module_stmts"] if "c.gold" in q])
    # the finance_loans death hook (state in the DB)
    conn.execute("MATCH (a:Character {id: 'probe_nl_m1'}), (b:Character {id: $b}) "
                 "CREATE (a)-[:IS_PARENT_OF]->(b)", {"b": kid})
    fst = fe._load_state(conn)
    fst.setdefault("npc_debt", {})[top] = loan_rec()
    fe._save_state(conn, fst)
    res_d = fl.on_creditor_death(conn, "probe_nl_m1")
    after = nd.project_loan_of(fe._load_state(conn), top)
    check("D3 the finance_loans death hook hands an NPC's project loan to the heir",
          after is not None and after["lender"] == kid
          and {"key": f"project|{top}", "to": kid} in res_d["moved"], f"{res_d} {after}")
    conn.execute("MATCH (a:Character {id: 'probe_nl_m1'})-[r:IS_PARENT_OF]->(b:Character {id: $b}) "
                 "DELETE r", {"b": kid})
    fst = fe._load_state(conn)
    fst["npc_debt"][top] = loan_rec()
    fe._save_state(conn, fst)
    res_d = fl.on_creditor_death(conn, "probe_nl_m1")
    check("D3 ... and with no heir forgives it",
          nd.project_loan_of(fe._load_state(conn), top) is None
          and f"project|{top}" in res_d["forgiven"], str(res_d))
    fst = fe._load_state(conn)
    fst["npc_debt"] = {}
    fe._save_state(conn, fst)

    # ---------------------------------------------------------------- E
    print("E. solvency undoes a start and its loan")
    conn.execute("MATCH (c:Character {id: 'probe_nl_m1'}) SET c.is_dead = false")
    st, ctx, res, e = w.run(SENSIBLE, spend, net_ok, good_pm, spec=rich, seed_net=net_ok)
    check("E setup: he borrowed and started", len(res["loans"]) == 1 and len(started(res)) == 1)
    debit = res["loans"][0]["params"]
    ctx["gold_delta"][top] = int(ctx["gold_delta"].get(top, 0)) - 10 ** 7     # the month goes under
    ra.solvency(ctx["titles"], ctx["gold_delta"], st, res)
    check("E the start is undone, the loan with it: the lender's statement is zeroed in place, "
          "the principal left the delta, the record and its log lines are gone",
          not started(res) and not res["loans"] and debit["p"] == 0
          and nd.project_loan_of(st, top) is None
          and not [x for x in st["npc_ai_log"] if x["kind"] == "borrow"]
          and not [x for x in st["npc_debt_log"] if str(x.get("why", "")).startswith("a project loan")],
          f"{res['loans']} {debit}")


def main():
    db_path = world_paths.db_file()
    print(f"npc loans probe against {db_path}")
    section_a()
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
        section_bcde(conn, fe)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
