"""NPC debt, receivership and recovery (macro-economy M2; review-fix H2, 10-25).

A ruler's distress is what he owes REAL people. Since review-fix H2 his household is paid only
what his pooled chest holds (finance_engine step 2, as the player's waterfall): what it cannot pay
is ARREARS owed to the named men of his household (wages_pay's one store, state["wage_arrears"]),
made good first when money returns. Before, the household was paid in full whatever the chest
held, the shortfall was lifted back into the purse (coin made from nothing) and written as a debt
owed to nobody, whose repayment and interest then left the world - a mint and a burn. Now:

    d = the back wages he owes his men + the project-loan instalments he has missed in a row

and `d` walks a ladder with an exit on every rung:

    solvent -> indebted -> bankrupt (receivership) -> indebted -> solvent

* indebted : anything is owed. No interest (his men charge none; a missed loan instalment's
  interest is the merchant's, added to the loan).
* bankrupt : d >= BANKRUPT_MONTHS x the realm's gross monthly income (floor BANKRUPT_INCOME_FLOOR).
  His sworn men leave while it lasts (the `deserted` counter, which the household bill reads).
  Exits: d under NPC_DEBT_RECOVER_MONTHS of income -> indebted; nothing owed -> solvent;
  RECEIVERSHIP_SETTLE_MONTHS in receivership -> his men settle for half their back wages (a claim
  struck, no coin moves; so does a rising that deposes the ruler: `discharge_half`).

The ladder never touches the purse: `settle` returns take = lift = 0.

The store is ONE dict in finance_state: state["npc_debt"][top_title_id] =
{"d": pence owed (derived each month), "holder": the ruler whose arrears these are, "since": day
the debt began, "months_short": consecutive months his chest paid his wages short, "status",
"deserted", "bk_months", "bk_since", "paid", "interest" (legacy, no longer moved), "income": last
gross income}. A solvent title with nothing remembered has NO record. Every status change is
appended to state["npc_debt_log"] (capped) for the balance sim.

PROJECT LOANS (scarcity v2.7 / F15) are NOT distress debt. A ruler who borrows to
raise a work keeps the loan as a sub-record on his debt record,
state["npc_debt"][top]["project_loan"] = {"principal_d", "rem_d", "rate_m", "term_m",
"service_d" (the level monthly instalment), "lender" (a merchant soul's id),
"lender_name", "work", "county", "since", "last_m" (the month last served: a replayed
month is a no-op), "paid_m", "missed"}. At most one. It amortises over
PROJECT_LOAN_TERM_M months at PROJECT_LOAN_RATE_M a month and is serviced by
ruler_ai.month out of the ruler's pooled purse, the instalment going to the lender's
purse (never minted: the principal came out of that purse). A missed instalment stays on
the loan (its interest added) and the missed run counts toward the distress `d` above
(and from there the ladder). A record that holds a project loan is never forgotten while
the loan stands.

Pure arithmetic over a plain dict: no graph, no randomness (replay-safe -
a month is applied once because the caller stamps `npc_debt_month`).
All money is integer pence.
"""

import math

from db import finance_model as fm

STORE_KEY = "npc_debt"
LOG_KEY = "npc_debt_log"
STAMP_KEY = "npc_debt_month"
ARREARS_KEY = "wage_arrears"       # wages_pay's one store of back wages owed (review-fix H2)

SOLVENT, INDEBTED, BANKRUPT = "solvent", "indebted", "bankrupt"

# --- Project loans (scarcity v2.7 / F15; tune from the balance sim) ---------
PROJECT_KEY = "project_loan"
PROJECT_LOAN_RATE_M = 0.005        # a month: 6 % a year - under the 1.5 % a month of distress debt (v2.7)
PROJECT_LOAN_TERM_M = 24           # months it amortises over (v2.7)
PROJECT_LOAN_MAX_SHARE = 0.5       # most of a work's cost he may borrow: his chest must cover the other half
PROJECT_LOAN_SERVICE_COVER = 1.5   # his monthly surplus must cover this many times the monthly instalment
PROJECT_LOAN_RETURN_MARGIN = 1.25  # the work's monthly return per penny must beat the rate by this factor
PROJECT_LOAN_MIN_WAIT_M = 6        # a sensible ruler borrows only when saving would take this many months more
PROJECT_LOAN_RASH_LAG = 2          # restraint_lag at which he borrows without the return and surplus tests
PROJECT_LOAN_MIN_D = 240           # a loan under a pound is not worth a merchant's name
PROJECT_LOAN_LENDER_KEEP_D = 240   # a merchant lends only what leaves him a pound


# ---------------------------------------------------------------------------
# Reads (for ruler_ai, the risings, the sim)
# ---------------------------------------------------------------------------

def rec_of(state, tid):
    """The debt record for a title, or None (a solvent title with no memory)."""
    return (state.get(STORE_KEY) or {}).get(tid)


def record_of(state, tid):
    """Ensure and return the debt record for `tid` in `state`."""
    store = state.setdefault(STORE_KEY, {})
    rec = store.get(tid)
    if rec is None:
        rec = _new_rec()
        store[tid] = rec
    return rec


def status_of(state, tid):
    rec = rec_of(state, tid)
    return rec["status"] if rec else SOLVENT


def debt_of(state, tid):
    rec = rec_of(state, tid)
    return int(rec["d"]) if rec else 0


def deserted_of(state, tid):
    rec = rec_of(state, tid)
    if rec and isinstance(state, dict):
        from db import seekers
        if seekers.STORE_KEY in state:
            return seekers.departure_count(state, lord_cid=rec.get("holder") or "", top_tid=tid)
    return int(rec.get("deserted") or 0) if rec else 0


def months_short_of(state, tid):
    rec = rec_of(state, tid)
    return int(rec.get("months_short") or 0) if rec else 0


def log_event(state, day, tid, frm, to, debt, why):
    """Append one status change to the capped log."""
    log = state.setdefault(LOG_KEY, [])
    log.append({"day": int(day), "tid": tid, "from": frm, "to": to,
                "debt": int(debt), "why": why})
    del log[:-int(fm.NPC_DEBT_LOG_KEEP)]


# ---------------------------------------------------------------------------
# Pure thresholds
# ---------------------------------------------------------------------------

def income_floor(income):
    return max(int(fm.BANKRUPT_INCOME_FLOOR), int(income or 0))


def bankrupt_line(income):
    """The debt at which an indebted ruler goes into receivership."""
    return int(fm.BANKRUPT_MONTHS) * income_floor(income)


def recover_line(income):
    """The debt under which a bankrupt ruler is only indebted again."""
    return int(fm.NPC_DEBT_RECOVER_MONTHS) * income_floor(income)


def debt_cap(customary_household):
    """The ceiling on a debt in receivership (creditors write off the rest)."""
    return max(1, int(fm.BANKRUPT_DEBT_CAP_MONTHS) * max(1, int(customary_household or 0)))


def interest_of(d):
    d = int(d)
    if d <= 0:
        return 0
    return max(1, int(round(d * float(fm.NPC_DEBT_RATE))))


# ---------------------------------------------------------------------------
# The ladder
# ---------------------------------------------------------------------------

def _new_rec():
    return {"d": 0, "since": 0, "months_short": 0, "status": SOLVENT,
            "deserted": 0, "bk_months": 0, "bk_since": 0, "paid": 0,
            "interest": 0, "income": 0}


def _go(state, rec, tid, day, to, why):
    frm = rec["status"]
    if frm == to:
        return
    rec["status"] = to
    if to == INDEBTED and frm == SOLVENT:
        rec["since"] = int(day)
    if to == BANKRUPT:
        rec["bk_since"] = int(day)
        rec["bk_months"] = 0
    if to == SOLVENT:
        rec["since"] = 0
        rec["bk_months"] = 0
    log_event(state, day, tid, frm, to, rec["d"], why)


def _transitions(state, rec, tid, day, income, cust):
    """Walk the thresholds after the month's arithmetic. Several rungs can be
    crossed in one month (a huge shortfall)."""
    inc = income_floor(income)
    if rec["d"] <= 0:
        rec["d"] = 0
        _go(state, rec, tid, day, SOLVENT, "paid in full")
        return
    if rec["status"] == SOLVENT:
        _go(state, rec, tid, day, INDEBTED, "a shortfall became debt")
    if rec["status"] == INDEBTED and rec["d"] >= bankrupt_line(income):
        _go(state, rec, tid, day, BANKRUPT, "debt past "
            f"{int(fm.BANKRUPT_MONTHS)} months of income")
    if rec["status"] == BANKRUPT:
        if rec["bk_months"] >= int(fm.RECEIVERSHIP_SETTLE_MONTHS):
            # his men settle for part of their back wages (a claim struck; no coin moves)
            before = rec["d"]
            struck = _forgive_arrears(state, rec.get("holder"), fm.RECEIVERSHIP_SETTLE_KEEP)
            rec["d"] = max(0, int(before) - int(struck))
            rec["bk_months"] = 0
            log_event(state, day, tid, BANKRUPT, BANKRUPT, rec["d"],
                      f"his men settle ({before - rec['d']}d of back wages struck)")
            if rec["d"] <= 0:
                _go(state, rec, tid, day, SOLVENT, "settled in full")
                return
        if rec["d"] < recover_line(income):
            _go(state, rec, tid, day, INDEBTED, "debt under "
                f"{int(fm.NPC_DEBT_RECOVER_MONTHS)} months of income")
        # (no cap on what he owes: his men leave instead, and settle in time - review-fix H2)


def arrears_owed(state, holder):
    """The back wages `holder` owes the men of his household (wages_pay's one store,
    state["wage_arrears"]: {cid: {"by", "owed", ...}}), in pence."""
    if not holder:
        return 0
    arr = state.get(ARREARS_KEY)
    if not isinstance(arr, dict):
        return 0
    return sum(int(r.get("owed") or 0) for _c, r in sorted(arr.items())
               if isinstance(r, dict) and r.get("by") == holder and int(r.get("owed") or 0) > 0)


def _forgive_arrears(state, holder, keep):
    """His men settle for `keep` of what he owes them (a claim struck: no coin moves). Returns the
    pence struck."""
    arr = state.get(ARREARS_KEY)
    if not holder or not isinstance(arr, dict):
        return 0
    struck = 0
    for c in sorted(arr):
        r = arr[c]
        if not isinstance(r, dict) or r.get("by") != holder or int(r.get("owed") or 0) <= 0:
            continue
        new = int(int(r["owed"]) * float(keep))
        struck += int(r["owed"]) - new
        if new <= 0:
            arr.pop(c, None)
        else:
            r["owed"] = new
    return struck


def _late_d(rec):
    """The project loan's instalments he has missed in a row (owed to the merchant who lent)."""
    pl = rec.get(PROJECT_KEY) if rec else None
    if not isinstance(pl, dict):
        return 0
    return int(pl.get("late") or 0) * int(pl.get("service_d") or 0)


def settle(state, tid, bal, income, coin, cust, hh, day, holder=None, short=None):
    """One ruler's month, judged AFTER the sweep (review-fix H2, 10-25).

    Since the household is paid only what his pooled chest holds, a poor lord's shortfall is
    WAGES OWED to the named men of his household (wages_pay's `wage_arrears`, by `holder`), and his
    distress is read off what he owes REAL people:
        d = the back wages he owes his men + the project-loan instalments he has missed in a row
    (no interest: his men charge none; a missed loan instalment's interest is the lender's, on the
    loan). The ladder walks on `d` as before: indebted while anything is owed, receivership at
    BANKRUPT_MONTHS of income, his sworn men leaving while he is in it, the men settling for half
    after RECEIVERSHIP_SETTLE_MONTHS, and the exits.

    bal    : the purse the month leaves (standing gold + the month's delta)
    income : gross monthly income of the realm (render coin + tribute + dues)
    coin   : the coin render of his held counties (kept for the callers; unused)
    cust   : the customary household bill (kept for the callers; unused)
    hh     : the household bill actually paid this month (kept for the callers; unused)
    holder : the ruler (whose arrears these are); none = nothing is owed
    short  : the month's wages his chest could not pay (None: read off a negative `bal`)

    Returns {"take": 0, "lift": 0, "status", "rec"}: the ladder neither draws from the purse (his
    men's back wages are the first call on it in the household's own bill) nor lifts a shortfall
    into it - no coin is made and none leaves to nobody. A negative `bal` is the purse law's
    business (ruler_ai.solvency's last guard), never a debt.
    """
    store = state.setdefault(STORE_KEY, {})
    rec = store.get(tid)
    if rec is None:
        rec = _new_rec()
        store[tid] = rec
    rec["income"] = int(income or 0)
    if holder:
        rec["holder"] = str(holder)
    holder = rec.get("holder") or ""
    status = rec["status"]
    was_short = (int(short) > 0) if short is not None else int(bal) < 0
    rec["months_short"] = int(rec["months_short"]) + 1 if was_short else 0
    d = arrears_owed(state, holder) + _late_d(rec)

    if status == BANKRUPT:
        rec["bk_months"] = int(rec["bk_months"]) + 1
        rec["deserted"] = min(int(fm.DESERTION_CAP), int(rec["deserted"]) + 1)   # unpaid men leave
    elif status == SOLVENT and d <= 0 and not was_short:
        rec["deserted"] = max(0, int(rec["deserted"]) - 1)   # men come back
    # (a first shortfall keeps the men; indebted holds the counter)
    from db import seekers
    if seekers.STORE_KEY in state:
        # M1: the men who left are real souls on record; the counter counts them, not months
        rec["deserted"] = seekers.departure_count(state, lord_cid=holder, top_tid=tid)

    rec["d"] = int(d)
    _transitions(state, rec, tid, day, income, cust)
    if (rec["status"] == SOLVENT and rec["d"] <= 0 and int(rec["deserted"]) <= 0
            and int(rec["months_short"]) <= 0 and not rec.get(PROJECT_KEY)):
        store.pop(tid, None)             # nothing owed, nothing remembered
    return {"take": 0, "lift": 0, "status": rec["status"], "rec": rec}


def discharge_half(state, tid, day, why="the ruler is deposed"):
    """The creditors settle with whoever takes over: half the debt is struck
    (a rising that deposes the ruler calls this). Returns pence discharged."""
    rec = rec_of(state, tid)
    if not rec or int(rec["d"]) <= 0:
        return 0
    before = int(rec["d"])
    # what is owed is his men's back wages (review-fix H2): they settle for part, a claim struck
    struck = _forgive_arrears(state, rec.get("holder"), fm.RECEIVERSHIP_SETTLE_KEEP)
    rec["d"] = (max(0, before - struck) if rec.get("holder")
                else int(before * float(fm.RECEIVERSHIP_SETTLE_KEEP)))
    rec["bk_months"] = 0
    log_event(state, day, tid, rec["status"], rec["status"], rec["d"],
              f"the creditors settle ({why})")
    _transitions(state, rec, tid, day, rec.get("income") or 0, 0)
    if (rec["status"] == SOLVENT and rec["d"] <= 0 and int(rec["deserted"]) <= 0
            and int(rec["months_short"]) <= 0 and not rec.get(PROJECT_KEY)):
        (state.get(STORE_KEY) or {}).pop(tid, None)
    return before - int(rec["d"])


def merge_into(state, from_tid, to_tid, day):
    """A holder whose top title changed (he took a higher title): the debt of
    the title that stopped being his top joins the new top's, as one purse."""
    store = state.get(STORE_KEY) or {}
    a = store.get(from_tid)
    if not a or from_tid == to_tid:
        return
    b = store.get(to_tid)
    if b is None:
        store[to_tid] = a
        store.pop(from_tid, None)
        log_event(state, day, to_tid, a["status"], a["status"], a["d"],
                  f"the debt of {from_tid} joins the new seat")
        return
    b["d"] = int(b["d"]) + int(a["d"])
    b["deserted"] = max(int(b.get("deserted") or 0), int(a.get("deserted") or 0))
    pa = a.get(PROJECT_KEY)
    if pa:
        if not b.get(PROJECT_KEY):
            b[PROJECT_KEY] = pa             # the one loan the new seat can hold
        else:
            b["d"] = int(b["d"]) + int(pa.get("rem_d") or 0)   # a second loan is a plain debt
            if b["status"] == SOLVENT and b["d"] > 0:
                _go(state, b, to_tid, day, INDEBTED, "a second project loan joined the seat")
    store.pop(from_tid, None)
    log_event(state, day, to_tid, b["status"], b["status"], b["d"],
              f"the debt of {from_tid} joins this seat")


# ---------------------------------------------------------------------------
# Project loans (scarcity v2.7 / F15) - pure
# ---------------------------------------------------------------------------

def project_loan_of(state, tid):
    """A COPY of the project loan the ruler whose top title is `tid` is paying, or None. The
    one door for readers (the steward's books, the folk's talk, the sim's columns)."""
    rec = rec_of(state, tid)
    pl = rec.get(PROJECT_KEY) if rec else None
    return dict(pl) if isinstance(pl, dict) and pl else None


CREDIT_CUT = 0.25          # economy round 2 (S6): the most a master steward cuts a project loan's interest
CREDIT_FROM = 8            # ...earned by each point of effective skill above this (to 20)


def credit_mult(eff):
    """The factor on a project loan's interest for a borrower whose steward has effective skill
    `eff` (finance_policy.focus_steward_stat; 0 = no steward = 1.0): lenders trust his books.
    1 - CREDIT_CUT x max(0, eff - 8)/12, so skill 8 or less pays the plain rate and skill 20 a
    quarter off. Pure."""
    over = max(0, min(20, int(eff or 0)) - CREDIT_FROM)
    return 1.0 - CREDIT_CUT * over / float(20 - CREDIT_FROM)


def project_service_d(principal, rate=None, term=None):
    """The level monthly instalment that amortises `principal` over `term` months at `rate` a
    month, rounded up (so the last instalment is never larger)."""
    p = int(principal)
    r = float(PROJECT_LOAN_RATE_M if rate is None else rate)
    n = max(1, int(PROJECT_LOAN_TERM_M if term is None else term))
    if p <= 0:
        return 0
    if r <= 0:
        return int(math.ceil(p / float(n)))
    return int(math.ceil(p * r / (1.0 - (1.0 + r) ** -n)))


def project_loan_want(cost_d, spendable, surplus_m, return_pm, rash=False, rate_m=None):
    """The principal a ruler borrows to raise a work of `cost_d` when his chest beyond the
    reserve is `spendable`, or 0 for no loan.
      * he borrows only what his chest lacks (the work's full cost beyond the reserve is what
        ruler_ai asks of a ruler who does not borrow), and never more than
        PROJECT_LOAN_MAX_SHARE of the cost: a chest that cannot cover the other half is refused;
      * a sensible ruler also needs the work's monthly return per penny to beat the loan's rate
        by PROJECT_LOAN_RETURN_MARGIN, and his monthly surplus to cover the instalment
        PROJECT_LOAN_SERVICE_COVER times over;
      * a rash one (restraint_lag >= PROJECT_LOAN_RASH_LAG, decided by the caller) skips both
        tests, so long as the work returns anything at all.
      `rate_m` is the borrower's monthly rate after his steward's credit (credit_mult); None = the
      plain PROJECT_LOAN_RATE_M."""
    rate_m = float(PROJECT_LOAN_RATE_M if rate_m is None else rate_m)
    cost = int(cost_d)
    need = cost - int(spendable)
    if cost <= 0 or need <= 0:
        return 0                          # he can afford it outright
    cap = int(cost * PROJECT_LOAN_MAX_SHARE)
    if need > cap:
        return 0                          # his chest does not cover the other half
    principal = min(cap, max(int(need), PROJECT_LOAN_MIN_D))
    if principal < PROJECT_LOAN_MIN_D:
        return 0
    if float(return_pm) <= 0.0:
        return 0
    if not rash:
        if float(return_pm) < rate_m * PROJECT_LOAN_RETURN_MARGIN:
            return 0
        if float(surplus_m) < PROJECT_LOAN_SERVICE_COVER * project_service_d(principal, rate_m):
            return 0
    return principal


def open_project_loan(state, tid, day, principal, lender, lender_name, work, county, mkey,
                      rate_m=None):
    """Write the loan on the ruler's record (creating it). The caller has already moved the coin
    lender -> treasury. Returns the loan dict. One loan only: a second call is refused (None)."""
    store = state.setdefault(STORE_KEY, {})
    rec = store.get(tid)
    if rec is None:
        rec = _new_rec()
        store[tid] = rec
    if rec.get(PROJECT_KEY):
        return None
    principal = int(principal)
    rate_m = float(PROJECT_LOAN_RATE_M if rate_m is None else rate_m)   # S6: the steward's credit
    rec[PROJECT_KEY] = {"principal_d": principal, "rem_d": principal,
                        "rate_m": rate_m, "term_m": PROJECT_LOAN_TERM_M,
                        "service_d": project_service_d(principal, rate_m),
                        "lender": str(lender), "lender_name": str(lender_name or ""),
                        "work": str(work), "county": str(county), "since": int(day),
                        "last_m": str(mkey), "paid_m": 0, "missed": 0}
    log_event(state, day, tid, rec["status"], rec["status"], rec["d"],
              f"a project loan of {principal}d from {lender_name or lender} for {work}")
    return dict(rec[PROJECT_KEY])


def drop_project_loan(state, tid):
    """Remove the loan and, if the record then holds nothing, the record. Silent (the caller
    logs what it means by it)."""
    store = state.get(STORE_KEY) or {}
    rec = store.get(tid)
    if not rec:
        return
    rec.pop(PROJECT_KEY, None)
    if (rec["status"] == SOLVENT and int(rec["d"]) <= 0 and int(rec.get("deserted") or 0) <= 0
            and int(rec.get("months_short") or 0) <= 0):
        store.pop(tid, None)


def service_due(state, tid):
    """This month's instalment of the ruler's project loan: {"pay", "interest", "principal"}
    (the last instalment is only what is left), or None when he has none."""
    pl = project_loan_of(state, tid)
    if not pl or int(pl["rem_d"]) <= 0:
        return None
    rem = int(pl["rem_d"])
    interest = max(1, int(round(rem * float(pl["rate_m"]))))
    pay = min(int(pl["service_d"]), rem + interest)
    return {"pay": pay, "interest": interest, "principal": max(0, pay - interest)}


def apply_service(state, tid, day, mkey, paid):
    """Strike this month's instalment (stamped, so a replayed month is a no-op).
    paid=True : the lender was paid; the balance falls by the principal share.
    paid=False: the instalment was MISSED - the lender is not paid, so the principal stays on the
                loan and the month's interest is added to it (still owed to the merchant who lent:
                review-fix H2, it used to leave the loan for a faceless debt whose repayment went
                to nobody). The missed run (`late`) counts toward the ladder's `d` until an
                instalment is paid again (indebted, and from there the ladder: v2.7 / F15).
    Returns {"pay", "paid", "cleared", "rem_d"}, or None when there was nothing to strike."""
    rec = rec_of(state, tid)
    pl = rec.get(PROJECT_KEY) if rec else None
    if not pl or pl.get("last_m") == mkey:
        return None
    s = service_due(state, tid)
    if not s:
        return None
    pl["last_m"] = str(mkey)
    if paid:
        pl["rem_d"] = max(0, int(pl["rem_d"]) - int(s["principal"]))
        pl["paid_m"] = int(pl.get("paid_m") or 0) + 1
        pl["late"] = 0
    else:
        pl["rem_d"] = int(pl["rem_d"]) + int(s["interest"])
        pl["missed"] = int(pl.get("missed") or 0) + 1
        pl["late"] = int(pl.get("late") or 0) + 1
        rec["d"] = arrears_owed(state, rec.get("holder")) + _late_d(rec)
        if rec["status"] == SOLVENT:
            _go(state, rec, tid, day, INDEBTED, "a loan instalment was missed")
        _transitions(state, rec, tid, day, rec.get("income") or 0, 0)
    cleared = int(pl["rem_d"]) <= 0
    if cleared:
        drop_project_loan(state, tid)
    return {"pay": int(s["pay"]), "paid": bool(paid), "cleared": cleared,
            "rem_d": 0 if cleared else int(pl["rem_d"])}


def forgive_project_loan(state, tid, day, why):
    """The lender is gone with no heir, or the title left the NPC books: what is owed is
    forgiven. Returns the principal struck (0 when there was none)."""
    pl = project_loan_of(state, tid)
    if not pl:
        return 0
    rec = rec_of(state, tid)
    left = int(pl["rem_d"])
    drop_project_loan(state, tid)
    log_event(state, day, tid, rec["status"], rec["status"], rec["d"],
              f"the project loan is forgiven ({left}d): {why}")
    return left
