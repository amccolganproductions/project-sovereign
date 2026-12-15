"""NPC debt probe (macro-economy M0 + M1.1 + M1.2 bill side + M2; db/npc_debt.py).

  A  the ladder in pure arithmetic (review-fix H2, 10-25: the distress is what the
     lord OWES REAL PEOPLE - his men's back wages, a merchant's missed instalments -
     never a faceless debt): wages owed make him indebted, no interest, nothing
     taken from or lifted into the purse, an overdrawn purse is no debt; both
     exits, receivership at six months of income with his men leaving, his men
     settling for half after 24 months (the arrears struck), the capped log, a
     discharge on deposition, a missed loan instalment staying on the loan
  B  ruler_ai.solvency: the pool (a subordinate title's purse swept into the
     top), unpaid men read as distress with no coin lifted, back wages paid
     making him solvent, the AI's start undone when the POOL is short, the
     bankrupt realm's unrest with no gage leaving to nobody
  C  the bill: hall weight, the table multipliers (default customary read from
     state["policy"][top]["table"]), desertion off the wages, renown
  D  tribute: no self-tribute (one purse), the cascade Duke -> King, a king
     hears from his dukes, a player title is left alone
  E  the world: the NPC steward snapshot follows a seated council steward and
     falls back to the holder; a real month with every wage cranked pays each
     NPC household what its chest holds and leaves the rest owed to the named
     men (no treasury below nothing, the ladder read off those arrears); an NPC
     county at 90 unrest arms the riot flight

Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe npc_debt_probe
"""
import copy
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# A. the ladder
# ---------------------------------------------------------------------------

def section_a():
    print("A. the ladder (pure)")
    from db import finance_model as fm
    from db import npc_debt as nd

    def owed(st, holder, **men):
        """Put wages owed to his men on the one store (wages_pay's wage_arrears)."""
        arr = st.setdefault("wage_arrears", {})
        for c, n in men.items():
            arr[c] = {"by": holder, "owed": int(n), "months": 1, "last": "1066-01"}

    # A1 wages he could not pay make him indebted: owed to his men, nothing made or burned
    st = {}
    owed(st, "H", m1=300, m2=200)
    owed(st, "other", m9=999)                     # another lord's men are not his debt
    r = nd.settle(st, "T", 0, 1000, 800, 500, 400, 100, holder="H", short=500)
    check("A1 wages owed to his own men are his distress (500d), and the ladder touches no purse",
          r["lift"] == 0 and r["take"] == 0 and nd.debt_of(st, "T") == 500
          and nd.status_of(st, "T") == "indebted" and nd.rec_of(st, "T")["holder"] == "H", str(st))
    check("A1 the status change is logged",
          st["npc_debt_log"][-1]["to"] == "indebted"
          and st["npc_debt_log"][-1]["tid"] == "T")

    # A2 no interest: his men charge none (the old faceless debt's interest left the world)
    r = nd.settle(st, "T", 0, 1000, 800, 500, 400, 130, holder="H", short=0)
    check("A2 no interest accrues on wages owed", nd.debt_of(st, "T") == 500
          and int(nd.rec_of(st, "T").get("interest") or 0) == 0, str(nd.rec_of(st, "T")))
    st0 = {}
    r = nd.settle(st0, "N", -500, 1000, 800, 500, 400, 100, holder="Z", short=0)
    check("A2 an overdrawn purse is NOT a debt (no faceless creditor; the purse law is solvency's)",
          r["lift"] == 0 and nd.debt_of(st0, "N") == 0 and nd.rec_of(st0, "N") is None, str(st0))

    # A3/A4 his back wages made good (the household step pays them first) -> solvent, forgotten
    st["wage_arrears"] = {c: v for c, v in st["wage_arrears"].items() if v["by"] != "H"}
    r = nd.settle(st, "T", 200, 1000, 800, 500, 400, 160, holder="H", short=0)
    check("A3 the back wages paid, he is solvent and the record forgotten; nothing was taken "
          "from the purse to pay a creditor",
          r["take"] == 0 and nd.status_of(st, "T") == "solvent" and nd.rec_of(st, "T") is None
          and [e["to"] for e in st["npc_debt_log"]] == ["indebted", "solvent"], str(st))

    # A5 receivership: bankrupt at 6 months of income (floor 600)
    st3 = {}
    income = 1000
    owed(st3, "HB", m1=6 * income + 50)
    nd.settle(st3, "B", 0, income, 800, 500, 400, 100, holder="HB", short=50)
    check("A5 wages owed past six months of income is receivership",
          nd.status_of(st3, "B") == "bankrupt",
          f"{nd.rec_of(st3, 'B')}")
    st3b = {}
    owed(st3b, "HF", m1=6 * 600 + 5)
    nd.settle(st3b, "F", 0, 10, 0, 500, 400, 100, holder="HF", short=5)
    check("A5 a tiny income is floored at 600 pence for the test",
          nd.status_of(st3b, "F") == "bankrupt")
    st3c = {}
    owed(st3c, "HG", m1=6 * 600 - 5)
    nd.settle(st3c, "G", 0, 10, 0, 500, 400, 100, holder="HG", short=5)
    check("A5 ...and just under the line is only indebted",
          nd.status_of(st3c, "G") == "indebted")

    # A6 receivership: no interest, no gage to a faceless creditor, his sworn men leave
    d_b = nd.debt_of(st3, "B")
    r = nd.settle(st3, "B", 0, income, 800, 5000, 400, 130, holder="HB", short=300)
    check("A6 in receivership nothing is taken from the purse and nothing lifted into it",
          r["take"] == 0 and r["lift"] == 0 and nd.debt_of(st3, "B") == d_b,
          f"{d_b} -> {nd.debt_of(st3, 'B')} take {r['take']}")
    check("A6 the sworn men start to leave (counter)", nd.deserted_of(st3, "B") == 1)
    for k in range(5):
        nd.settle(st3, "B", 0, income, 0, 5000, 400, 160 + 30 * k, holder="HB", short=300)
    check("A6 desertion is capped", nd.deserted_of(st3, "B") <= fm.DESERTION_CAP)
    check("A6 no interest all the way", int(nd.rec_of(st3, "B").get("interest") or 0) == 0)

    # A7 exit: back wages under 2 months of income -> indebted -> solvent
    st4 = {"npc_debt": {"E": {"d": 3000, "since": 1, "months_short": 0, "holder": "HE",
                              "status": "bankrupt", "deserted": 3, "bk_months": 3,
                              "bk_since": 1, "paid": 0, "interest": 0, "income": 1000}}}
    owed(st4, "HE", m1=1500)                      # he paid half of what he owed
    nd.settle(st4, "E", 5000, 1000, 800, 5000, 400, 200, short=0)
    check("A7 bankrupt -> indebted when the back wages fall under two months of income",
          nd.status_of(st4, "E") == "indebted" and nd.debt_of(st4, "E") == 1500,
          str(nd.rec_of(st4, "E")))
    st4["wage_arrears"] = {}                      # ... and the rest
    for k in range(6):
        nd.settle(st4, "E", 5000, 1000, 800, 5000, 400, 230 + 30 * k, short=0)
    check("A7 ...and on to solvent with the deserters' counter run down to nothing",
          nd.status_of(st4, "E") == "solvent" and nd.rec_of(st4, "E") is None,
          str(nd.rec_of(st4, "E")))
    check("A7 the log says so",
          st4.get("npc_debt_log") and st4["npc_debt_log"][-1]["from"] == "indebted"
          and st4["npc_debt_log"][-1]["to"] == "solvent", str(st4.get("npc_debt_log")))

    # A8 his men settle after 24 months in receivership: half their back wages struck
    st5 = {"npc_debt": {"H": {"d": 9000, "since": 1, "months_short": 0, "holder": "HH",
                              "status": "bankrupt", "deserted": 3, "bk_months": 23,
                              "bk_since": 1, "paid": 0, "interest": 0, "income": 1000}}}
    owed(st5, "HH", m1=6000, m2=3000)
    nd.settle(st5, "H", 0, 1000, 0, 100000, 400, 300, short=400)
    check("A8 after 24 months in receivership his men settle for half (the claims struck, no coin "
          "moves)", nd.debt_of(st5, "H") == 4500 and nd.arrears_owed(st5, "HH") == 4500
          and st5["wage_arrears"]["m1"]["owed"] == 3000
          and any("settle" in e["why"] for e in st5["npc_debt_log"]), str(st5))

    # A9 a rising's discharge: the new lord's settlement with the old lord's men
    st6 = {"npc_debt": {"K": {"d": 8000, "since": 1, "months_short": 2, "holder": "HK",
                              "status": "bankrupt", "deserted": 2, "bk_months": 4,
                              "bk_since": 1, "paid": 0, "interest": 0, "income": 2000}}}
    owed(st6, "HK", m1=8000)
    got = nd.discharge_half(st6, "K", 400)
    check("A9 a deposition discharges half of what is owed",
          got == 4000 and nd.debt_of(st6, "K") == 4000 and nd.arrears_owed(st6, "HK") == 4000)

    # A9b a missed project-loan instalment stays owed to the merchant who lent
    st7b = {}
    nd.open_project_loan(st7b, "L", 100, 2400, "mer", "Hob", "mine_works", "c1", "1066-01")
    pl0 = nd.project_loan_of(st7b, "L")
    s_ = nd.service_due(st7b, "L")
    nd.apply_service(st7b, "L", 130, "1066-02", False)
    pl1 = nd.project_loan_of(st7b, "L")
    check("A9b a missed instalment stays on the loan with its interest (still the merchant's), "
          "and the missed run is his distress",
          pl1["rem_d"] == pl0["rem_d"] + s_["interest"] and pl1["late"] == 1
          and nd.debt_of(st7b, "L") == pl0["service_d"] and nd.status_of(st7b, "L") == "indebted",
          str((pl1, nd.rec_of(st7b, "L"))))
    nd.apply_service(st7b, "L", 160, "1066-03", True)
    nd.settle(st7b, "L", 100, 1000, 0, 500, 400, 160, short=0)
    check("A9b ...paid again, the run is over and he is solvent (the loan goes on)",
          nd.project_loan_of(st7b, "L")["late"] == 0 and nd.status_of(st7b, "L") == "solvent"
          and nd.rec_of(st7b, "L") is not None)

    # A10 the log is capped
    st7 = {}
    for i in range(fm.NPC_DEBT_LOG_KEEP + 40):
        nd.log_event(st7, i, "L", "solvent", "indebted", 1, "x")
    check("the debt log is capped", len(st7["npc_debt_log"]) == fm.NPC_DEBT_LOG_KEEP)

    # A11 a rising debt can't flap forever: months_short counts consecutive deficits
    st8 = {}
    nd.settle(st8, "M", -10, 1000, 0, 500, 400, 1)
    nd.settle(st8, "M", -10, 1000, 0, 500, 400, 31)
    check("months_short counts consecutive deficit months", nd.months_short_of(st8, "M") == 2)
    nd.settle(st8, "M", 10, 1000, 0, 500, 400, 61)
    check("...and resets on a month in the black", nd.months_short_of(st8, "M") == 0)

    # A12 merge when a holder's top changes
    st9 = {"npc_debt": {"A": {"d": 100, "status": "indebted", "since": 1, "months_short": 1,
                              "deserted": 1, "bk_months": 0, "bk_since": 0, "paid": 0,
                              "interest": 0, "income": 0},
                        "B": {"d": 50, "status": "indebted", "since": 1, "months_short": 1,
                              "deserted": 0, "bk_months": 0, "bk_since": 0, "paid": 0,
                              "interest": 0, "income": 0}}}
    nd.merge_into(st9, "A", "B", 10)
    check("a debt follows the holder to his new top seat",
          nd.debt_of(st9, "B") == 150 and nd.rec_of(st9, "A") is None
          and nd.deserted_of(st9, "B") == 1)


# ---------------------------------------------------------------------------
# B. ruler_ai.solvency - the pool, the debt, the exits
# ---------------------------------------------------------------------------

def _titles():
    return {
        "k": {"id": "k", "tier": "King", "holder": "h1", "gold": 1000, "is_player": False},
        "c1": {"id": "c1", "tier": "Count", "holder": "h1", "gold": 400, "is_player": False},
        "c2": {"id": "c2", "tier": "Count", "holder": "h1", "gold": 0, "is_player": False},
        "d": {"id": "d", "tier": "Duke", "holder": "h2", "gold": 50, "is_player": False},
        "pl": {"id": "pl", "tier": "Count", "holder": "hp", "gold": 10, "is_player": True},
    }


def section_b():
    print("B. solvency: pool, debt, exits")
    from db import npc_debt as nd
    from db import ruler_ai as ra

    # B1 pooling: the counties' balances join the king's purse
    titles = _titles()
    gd = {"k": -300, "c1": 100, "c2": 250, "d": -20, "pl": -999}
    state = {}
    res = {"starts": [], "npc": {"day_ord": 100, "mkey": "1066-03"}}
    ra.solvency(titles, gd, state, res)
    end = {t: titles[t]["gold"] + gd[t] for t in titles}
    check("the pool: subordinate titles end at nothing, the king holds the purse",
          end["c1"] == 0 and end["c2"] == 0 and end["k"] == 1000 + 400 + 0 - 300 + 100 + 250,
          str(end))
    check("a solvent pool owes nothing", nd.rec_of(state, "k") is None)
    check("the player's title is not the AI's", gd["pl"] == -999)

    # B2 a household paid short (the pool emptied into it, finance_engine step 2): his men are
    # owed, and that is his distress - no coin lifted into the purse, no faceless debt
    titles = _titles()
    gd = {"k": -1400, "c1": 0, "c2": 0, "d": 0, "pl": 0}      # the whole pool went to the wages
    state = {"wage_arrears": {"m1": {"by": "h1", "owed": 600, "months": 1, "last": "1066-03"},
                              "m2": {"by": "h1", "owed": 300, "months": 1, "last": "1066-03"}}}
    npc2 = {"day_ord": 100, "mkey": "1066-03", "income_of": {"k": 3000},
            "short_of": {"k": 900}, "holder_of": {"k": "h1"}}
    sum0 = sum(gd.values())
    clamped = ra.solvency(titles, gd, state, {"starts": [], "npc": npc2})
    end_k = titles["k"]["gold"] + gd["k"]
    check("B2 his men's back wages (900d) are his distress: indebted, and nothing was lifted into the "
          "purse (the month's deltas sum as before)",
          nd.debt_of(state, "k") == 900 and nd.status_of(state, "k") == "indebted"
          and end_k == 0 and sum(gd.values()) == sum0 and "k" not in clamped,
          f"owed {nd.debt_of(state, 'k')} end {end_k} clamped {clamped}")
    titles_o = _titles()
    gd_o = {"k": -5000, "c1": -300, "c2": 0, "d": 0, "pl": 0}
    st_o = {}
    ra.solvency(titles_o, gd_o, st_o, {"starts": [], "npc": {"day_ord": 100, "mkey": "1066-03",
                                                              "income_of": {"k": 3000}}})
    check("B2 an overdrawn pool (a payment that should never be) is held to nothing by the purse "
          "law and is NOT written as a debt owed to nobody",
          titles_o["k"]["gold"] + gd_o["k"] >= 0 and nd.debt_of(st_o, "k") == 0, str(st_o))

    # B3 a replay of the same month changes nothing on the ladder
    gd2 = {"k": -1400, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    titles2 = _titles()
    state_c = copy.deepcopy(state)
    ra.solvency(titles2, gd2, state_c, {"starts": [], "npc": npc2})
    check("B3 the month's stamp: a replay does not walk the ladder again",
          nd.rec_of(state_c, "k") == nd.rec_of(state, "k"))
    check("B3 ...and the purse law still holds on a replay",
          titles2["k"]["gold"] + gd2["k"] >= 0)

    # B4 next month his chest pays the back wages (the household's own bill): solvent, and the
    # ladder takes nothing from the purse
    titles = _titles()
    titles["k"]["gold"] = 0
    titles["c1"]["gold"] = 0
    gd3 = {"k": 700, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    state["wage_arrears"] = {}
    ra.solvency(titles, gd3, state, {"starts": [], "npc": {
        "day_ord": 130, "mkey": "1066-04", "income_of": {"k": 3000}, "short_of": {"k": 0},
        "holder_of": {"k": "h1"}}})
    check("B4 the back wages made good: solvent, and the 700d stays in his purse",
          nd.status_of(state, "k") == "solvent" and titles["k"]["gold"] + gd3["k"] == 700,
          f"{nd.rec_of(state, 'k')} purse {titles['k']['gold'] + gd3['k']}")

    # B5 the AI's start is undone when the POOL is short
    titles = _titles()
    gd = {"k": -1700, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    state = {"ruler_ai": {"building": {"loc": {"key": "walls", "top": "k",
                                                "paid": {"k": 300}}},
                          "rulers": {"k": {"focus": "building"}}}}
    res = {"starts": [{"county": "loc", "top": "k", "paid": {"k": 300}}],
           "npc": {"day_ord": 100, "mkey": "1066-03"}}
    ra.solvency(titles, gd, state, res)
    check("a start is undone when the ruler's pooled purse is short",
          not res["starts"] and "loc" not in state["ruler_ai"]["building"]
          and state["ruler_ai"]["rulers"]["k"]["focus"] == "treasury")
    titles = _titles()
    gd = {"k": -300, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    state = {"ruler_ai": {"building": {"loc": {"key": "walls", "top": "k",
                                                "paid": {"k": 300}}},
                          "rulers": {"k": {"focus": "building"}}}}
    res = {"starts": [{"county": "loc", "top": "k", "paid": {"k": 300}}],
           "npc": {"day_ord": 100, "mkey": "1066-03"}}
    ra.solvency(titles, gd, state, res)
    check("...and kept when the pool (counties included) can pay for it",
          len(res["starts"]) == 1 and "loc" in state["ruler_ai"]["building"])

    # B6 a realm in receivership: unrest in its counties, his men leave, and no gage leaves the
    # purse for a faceless creditor (his men's back wages are paid in the household's own bill)
    titles = _titles()
    state = {"unrest": {"c1": 40, "c2": 99},
             "wage_arrears": {"m1": {"by": "h1", "owed": 20000, "months": 9, "last": "1066-05"}},
             "npc_debt": {"k": {"d": 20000, "since": 1, "months_short": 5, "holder": "h1",
                                "status": "bankrupt", "deserted": 1, "bk_months": 2,
                                "bk_since": 1, "paid": 0, "interest": 0, "income": 3000}}}
    gd = {"k": 900, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    ra.solvency(titles, gd, state, {"starts": [], "npc": {
        "day_ord": 200, "mkey": "1066-06", "income_of": {"k": 3000},
        "coin_of": {"k": 2000}, "cust_of": {"k": 1000}, "hh_of": {"k": 500},
        "counties_of": {"k": ["c1", "c2"]}, "short_of": {"k": 500}, "holder_of": {"k": "h1"}}})
    check("B6 a bankrupt realm's purse keeps every penny (no gage to nobody); his men leave",
          titles["k"]["gold"] + gd["k"] + titles["c1"]["gold"] + gd["c1"] == 1000 + 900 + 400
          and nd.deserted_of(state, "k") == 2 and nd.status_of(state, "k") == "bankrupt",
          str(nd.rec_of(state, "k")))
    check("B6 the reeves press its counties (unrest +2, capped at 100)",
          state["unrest"]["c1"] == 42 and state["unrest"]["c2"] == 100,
          str(state["unrest"]))

    # B7 no pool crosses a holder
    titles = _titles()
    gd = {"k": 0, "c1": 0, "c2": 0, "d": 0, "pl": 0}
    state = {"wage_arrears": {"m5": {"by": "h2", "owed": 30, "months": 1, "last": "1066-01"}}}
    ra.solvency(titles, gd, state, {"starts": [], "npc": {"day_ord": 1, "mkey": "1066-01",
                                                          "holder_of": {"d": "h2", "k": "h1"},
                                                          "short_of": {"d": 30}}})
    check("B7 a poor duke's unpaid men are his own (the king's purse is not drawn)",
          titles["k"]["gold"] + gd["k"] == 1400 and titles["d"]["gold"] + gd["d"] == 50
          and nd.debt_of(state, "d") == 30 and nd.debt_of(state, "k") == 0,
          str(state))


# ---------------------------------------------------------------------------
# C/D. the bill and the tribute (pure helpers of finance_engine)
# ---------------------------------------------------------------------------

def section_cd(fe):
    from db import finance_model as fm
    print("C. the household bill")
    drow_small = {"Village": 1, "Settlement": 0, "blob": "{}"}
    drow_big = {"Village": 5, "Settlement": 3, "blob": '{"wealth_mult": 2.5}'}
    drow_none = {"Village": 0, "Settlement": 0, "blob": "{}"}
    w_small = fe._hall_weight(drow_small)
    check("a one-village count keeps a small hall (360/720 = 0.5)",
          abs(w_small - 0.5) < 1e-9, str(w_small))
    check("a rich county is the full hall", fe._hall_weight(drow_big) == 1.0)
    check("the weight never falls under the floor",
          abs(fe._hall_weight(drow_none) - fm.HALL_WEIGHT_MIN) < 1e-9)

    count = {"id": "ct", "tier": "Count"}
    king = {"id": "kg", "tier": "King"}
    state = {}
    w, li, cust, table = fe._npc_household(state, count, drow_big, 500, 0, 24)
    check("default table is customary: wage and lights unscaled for a full hall",
          (w, li, cust, table) == (500, 24, 524, "customary"), str((w, li, cust, table)))
    w, li, cust, table = fe._npc_household(state, count, drow_small, 500, 0, 24)
    check("a small hall pays half", (w, li) == (250, 12), str((w, li)))
    state = {"policy": {"ct": {"table": "lordly"}}}
    w, li, cust, table = fe._npc_household(state, count, drow_big, 500, 0, 24)
    check("lordly: finance_policy's own multipliers (1.5 / 1.5), customary total unchanged",
          (w, li, cust) == (750, 36, 524), str((w, li, cust)))
    state = {"policy": {"ct": {"table": "lean"}}}
    w, li, cust, table = fe._npc_household(state, count, drow_big, 500, 0, 24)
    check("lean: 0.7 / 0.6", (w, li) == (350, 14), str((w, li)))
    state = {"npc_debt": {"ct": {"deserted": 3}}}
    w, li, cust, table = fe._npc_household(state, count, drow_big, 500, 0, 24)
    check("three deserters take 90 pence a month off the wages",
          w == 500 - 3 * fm.DESERTION_WAGE, str(w))
    w, li, cust, table = fe._npc_household({}, king, None, 1000, 25, 60)
    check("a king's hall is not scaled by any county; the herald is not scaled",
          (w, li) == (1000, 60))
    # the household by MEANS (10-24): customary = SHARE x the smoothed intake,
    # within MIN..MAX of the quota, for every tier; the EMA starts at the intake
    st_i = {}
    full = 1000 + 60
    want = fm.HOUSEHOLD_INCOME_SHARE * 600 / full          # a poor king: 600d a month
    w, li, cust, table = fe._npc_household(st_i, king, None, 1025, 25, 60, intake=600)
    s_exp = max(fm.HOUSEHOLD_SCALE_MIN, want)
    check("by means: a poor king's customary hall shrinks to his intake (herald kept)",
          w == int(round(1000 * s_exp)) + 25 and li == int(round(60 * s_exp))
          and abs(st_i["npc_intake"]["kg"] - 600) < 1e-9, str((w, li, st_i)))
    w2, li2, _c, _t = fe._npc_household(st_i, king, None, 1025, 25, 60, intake=600000)
    # economy round 2 R5: the EMA rate follows the steward's skill; this king has no steward = 0.07
    a0 = fm.intake_ema_rate(0)
    ema = (1 - a0) * 600 + a0 * 600000
    check("by means: the intake is smoothed (EMA) and the hall capped at MAX x quota",
          abs(st_i["npc_intake"]["kg"] - round(ema, 2)) < 1e-6
          and w2 == int(round(1000 * fm.HOUSEHOLD_SCALE_MAX)) + 25, str((w2, st_i)))
    # R5: a master steward (20) keeps current books (0.20), a poor one 0.07; with the steward_top alias too
    st_s = {"steward": {"kg": {"cid": "s1", "stw": 20}}, "npc_intake": {"kg": 600.0}}
    fe._npc_household(st_s, king, None, 1025, 25, 60, intake=200)
    st_r = {"steward": {"kg": {"cid": "s1", "stw": 20}}, "npc_intake": {"kg": 600.0}}
    fe._npc_household(st_r, king, None, 1025, 25, 60, intake=1000)    # a RISE: the cautious 0.07 even for him
    check("R5: a master steward's books follow the month (alpha 0.20); none = 0.07",
          abs(st_s["npc_intake"]["kg"] - round(0.8 * 600 + 0.2 * 200, 2)) < 1e-6
          and abs(st_r["npc_intake"]["kg"] - round(0.93 * 600 + 0.07 * 1000, 2)) < 1e-6
          and abs(fm.intake_ema_rate(0) - 0.07) < 1e-9 and abs(fm.intake_ema_rate(20) - 0.20) < 1e-9
          and fm.intake_ema_rate(99) == fm.intake_ema_rate(20),
          str(st_s))
    w3, _l, _c, _t = fe._npc_household({}, count, drow_big, 500, 0, 24, intake=0)
    check("by means: no intake still keeps the floor of a hall",
          w3 == int(round(500 * fm.HOUSEHOLD_SCALE_MIN)), str(w3))

    print("D. tribute")
    # fix1 Argon review: tribute is paid out of what the pooled chest holds, so each title has a treasury
    tl = [
        {"id": "c1", "tier": "Count", "holder": "h1", "is_player": False, "gold": 5000},
        {"id": "d1", "tier": "Duke", "holder": "h2", "is_player": False, "gold": 5000},
        {"id": "k1", "tier": "King", "holder": "h3", "is_player": False, "gold": 5000},
        {"id": "d2", "tier": "Duke", "holder": "h3", "is_player": False, "gold": 5000},   # the king's own duchy
        {"id": "kp", "tier": "King", "holder": "hp", "is_player": True, "gold": 5000},
    ]
    titles = {t["id"]: t for t in tl}
    lieges = {"c1": "d1", "d1": "k1", "d2": "k1", "k1": "kp"}
    top_of = {"h1": tl[0], "h2": tl[1], "h3": tl[2], "hp": tl[4]}
    income = {"h2": 1000, "h3": 500}
    paid_out = {}
    gd = {t: 0 for t in titles}
    up = {}
    fe._tribute_cascade(tl, titles, lieges, top_of, income, paid_out, gd, up)
    check("a duke sends a tenth of his pooled intake to the king",
          gd["d1"] == -100 and up.get("d1") == (100, "k1"), str((gd, up)))
    check("the king hears it, so his own tribute is a tenth of 600",
          gd["k1"] == 100 - 60 and up.get("k1") == (60, "kp"), str((gd, up)))
    check("a ruler's own duchy pays him nothing (one purse)", "d2" not in up)
    check("the player's liege title takes the cascade as a credit", gd["kp"] == 60)
    check("a count is left to his one hop (not the cascade)", "c1" not in up)
    # ... and a duke whose chest is empty sends up only what he holds - never a debt that solvency would mint
    tl2 = [dict(t) for t in tl]
    tl2[1]["gold"] = 30
    titles2 = {t["id"]: t for t in tl2}
    gd2, up2 = {t: 0 for t in titles2}, {}
    fe._tribute_cascade(tl2, titles2, lieges, {"h1": tl2[0], "h2": tl2[1], "h3": tl2[2], "hp": tl2[4]},
                        {"h2": 1000, "h3": 500}, {}, gd2, up2)
    check("a duke with 30d in his chest sends 30d, not a tenth he does not hold",
          gd2["d1"] == -30 and up2.get("d1") == (30, "k1"), str((gd2, up2)))


# ---------------------------------------------------------------------------
# E. the world
# ---------------------------------------------------------------------------

def section_e(conn):
    import datetime
    from db import finance_engine as fe
    from db import finance_model as fm
    from db import npc_debt as nd
    print("E. the world")
    fe.ensure_schema(conn)

    # E1 the steward snapshot follows the seated steward
    row = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) "
                     "WHERE NOT 'Player' IN h.roles RETURN h.id, t.id ORDER BY t.id")
    hold, tid = row[0], row[1]
    other = _one(conn, "MATCH (c:Character) WHERE c.id <> $h RETURN c.id ORDER BY c.id",
                 {"h": hold})[0]
    title = {"id": tid, "holder": hold, "is_player": False}
    state = {}
    snap = fe._steward_snapshot(conn, state, title, None, stewards={})
    check("no steward seated: the holder keeps the books", snap["cid"] == hold, str(snap))
    snap2 = fe._steward_snapshot(conn, state, title, None, stewards={hold: other})
    check("a seated council steward takes the account (his stewardship, not the holder's)",
          snap2["cid"] == other and snap2["stw"] == fe.stewardship_of(conn, other), str(snap2))
    snap3 = fe._steward_snapshot(conn, state, title, None, stewards={hold: other})
    check("the snapshot is cached while the same man sits", snap3 is snap2)
    snap4 = fe._steward_snapshot(conn, state, title, None, stewards={})
    check("when he leaves the seat the holder takes the books back",
          snap4["cid"] == hold)
    stewards = fe._council_stewards(conn)
    check("the bulk read of seated stewards is a plain map",
          isinstance(stewards, dict) and all(isinstance(v, str) for v in stewards.values()))
    if stewards:
        rh = sorted(stewards)[0]
        t2 = _one(conn, "MATCH (h:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) "
                        "RETURN t.id ORDER BY t.id", {"h": rh})
        if t2:
            sn = fe._steward_snapshot(conn, {}, {"id": t2[0], "holder": rh, "is_player": False},
                                      None, stewards=stewards)
            check("a real seated steward is picked up from the council",
                  sn["cid"] == stewards[rh], str(sn))

    # E2 a real month with every wage cranked: deficits become debt
    cur = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    cur_d = cur[0].date() if hasattr(cur[0], "date") else cur[0]
    start = cur_d.toordinal()
    fe.daily_pass(conn, start, [])
    st = fe._load_state(conn)
    ucounty = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'})"
                         "-[:CAPITAL_LOCATION]->(c:LocationNode) "
                         "WHERE NOT 'Player' IN h.roles RETURN t.id, c.id ORDER BY t.id")
    st.setdefault("unrest", {})[ucounty[0]] = 90
    fe._save_state(conn, st)
    saved = dict(fm.WAGE_BY_RANK)
    fm.WAGE_BY_RANK.update({"officer": 10_000_000, "skilled": 10_000_000})
    try:
        fe.daily_pass(conn, start + 75, [])
    finally:
        fm.WAGE_BY_RANK.clear()
        fm.WAGE_BY_RANK.update(saved)
    st = fe._load_state(conn)
    store = st.get("npc_debt") or {}
    arr = st.get("wage_arrears") or {}
    npc_holders = {r[0] for r in ph.rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                                               "WHERE NOT 'Player' IN h.roles RETURN DISTINCT h.id")}
    owed_by = {}
    for _c, _r in arr.items():
        if isinstance(_r, dict) and _r.get("by") in npc_holders and int(_r.get("owed") or 0) > 0:
            owed_by[_r["by"]] = owed_by.get(_r["by"], 0) + int(_r["owed"])
    check("the households paid short are wages OWED to their named men (arrears), by NPC lords",
          len(owed_by) >= 5, f"{len(owed_by)} lords owe their men")
    check("the month's shortfalls are on the ladder, each record's distress exactly what its lord "
          "owes his men (and a missed loan run) - no faceless debt",
          len(store) >= 5 and all(int(r["d"]) > 0 for r in store.values())
          and all(int(r["d"]) == nd.arrears_owed(st, r.get("holder")) + nd._late_d(r)
                  for r in store.values()),
          f"{len(store)} records")
    check("the month is stamped", bool(st.get("npc_debt_month")))
    check("the debt carries a status ladder entry in the log",
          any(e["to"] in ("indebted", "bankrupt") for e in st.get("npc_debt_log", [])))
    neg = ph.rows(conn, "MATCH (t:TitleNode) OPTIONAL MATCH (h:Character)-[:HOLDS_TITLE]->(t) "
                        "WITH t, h WHERE t.gold < 0 AND (h IS NULL OR NOT 'Player' IN h.roles) "
                        "RETURN t.id, t.gold")
    check("the purse law holds: no NPC treasury is below nothing", not neg, str(neg[:4]))
    over = [r for r in store.values() if r["status"] == "bankrupt"]
    # M1a (3f2e9a6f): `deserted` counts REAL departures (the seekers store), not months in receivership: a man
    # leaves only when owed 3+ months at opinion <= -20 (wages_pay.process_arrears_quits), so a ruler one month
    # into receivership may have none gone. The one exception is the legacy tick (npc_debt.py:294): the pass that
    # first bankrupts a ruler runs before the world has a seekers store, and adds 1 for the month; from then on
    # the counter is the real count. So: men do leave somewhere, and each counter is the real departures or the
    # first month's single tick.
    from db import seekers
    _bk = {t: r for t, r in store.items() if r["status"] == "bankrupt"}
    _left_ok = (any(int(r["deserted"]) >= 1 for r in _bk.values())
                and all(int(r["deserted"]) == seekers.departure_count(st, lord_cid=r.get("holder"), top_tid=t)
                        or (int(r["bk_months"]) <= 1 and int(r["deserted"]) <= 1)
                        for t, r in _bk.items()))
    check("a ruler 'owing a fortune' is in receivership, with men leaving (real departures, or the first month's tick)",
          (not over) or _left_ok, str(over[:2]))

    # E3 the NPC riot flight
    fl = (st.get("flight_until") or {}).get(ucounty[1], 0)
    check("an NPC county at 90 unrest armed the riot flight (x0.5 render for a quarter)",
          int(fl) > start, f"flight_until {fl} vs {start}")


def main():
    work = tempfile.mkdtemp(prefix="npc_debt_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        section_a()
        section_b()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "npc_debt_probe"))
            ph.assert_single_identity()
            from db import finance_engine as fe
            section_cd(fe)
            section_e(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
