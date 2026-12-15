"""LOANS IN PERSON (Living Towns, town services II): "Ask for a loan" in the talk with a lender.

The burgess and moneylender loans of db/finance_loans.py (D2, v2.19) were struck only from the
Economy book, with the office's nearest holder. Face to face, the lord can now ASK the soul he is
talking with, who must be one of:

  * a MARKET WARDEN (kind "burgess": the Warden lends from his own purse and what the merchants can
    spare), or
  * a MONEYLENDER - a rich miser soul (finance_loans.moneylenders' rules, judged on the soul who
    stands there: greed at the miser line, a pound kept back; never clergy, trader, titleholder,
    outlaw or the lord's own councillor) who lends out of his OWN purse at usury.

The loan he is granted is the same loan: `finance_loans.take(..., in_person=...)` strikes the
OWES_DEBT edge and the frozen terms in finance_state, so it lives in the Debts ledger beside the
rest (ONE STORE). What is new is only WHO and ON WHAT TERMS:

  * the creditor is THIS soul (not the office's nearest holder);
  * the MONTHLY RATE follows the lender's REGARD of the lord (OPINION_OF score): the kind's own
    rate (1.5% a month for a burgess, 3% for a moneylender) scaled by `regard_factor` - 1.0 at a
    stranger's 0, 0.6 at +60 and better, 1.4 at -60 and worse. Better regard, lower rate;
  * the ANSWER is the lender's OWN, in the talk: the chip arms a reach (verb `loan`), his model turn
    answers `reply_to_offer`, and only an accept strikes the loan (handshake._settle_loan). The
    grammar locks his answer to `decline` only when the loan is IMPOSSIBLE (`can_lend`: no seal to
    borrow on, a loan of that kind not yet repaid, the sum beyond what he holds or the lord's
    ceiling, a creditor who will lend no more) - never because of how he feels: that is his to say.

The sums offered are whole pounds up to the ceiling (the smaller of the lord's own credit, CEILING_MONTHS
of his month's render, and the lender's purse), at most three chips.
"""
from db import finance_loans as fl
from db import purse

KIND_OF_ROLE = {"Market Warden": "burgess"}
POUND = 240                       # pence
MIN_LOAN = fl.MONEYLENDER_MIN_D   # a loan under a pound is not worth the lender's time
SUM_POUNDS = (1, 5, 10, 25, 50, 100)
MAX_CHIPS = 3
REGARD_BEST = 60                  # +60 and better: the best rate
REGARD_WORST = -60                # -60 and worse: the worst
RATE_BEST = 0.6
RATE_WORST = 1.4


_MONTH_COIN = {}                  # (title id, year, month) -> the month's coin render (one entry)


def _rows(conn, query, params=None):
    return fl._rows(conn, query, params)


def _one(conn, query, params=None):
    return fl._one(conn, query, params)


def regard_factor(regard):
    """The multiplier on the kind's monthly rate: 1.0 at 0, falling to RATE_BEST at +REGARD_BEST,
    rising to RATE_WORST at REGARD_WORST (linear between)."""
    r = max(REGARD_WORST, min(REGARD_BEST, int(regard or 0)))
    if r >= 0:
        return 1.0 - (1.0 - RATE_BEST) * (r / float(REGARD_BEST))
    return 1.0 + (RATE_WORST - 1.0) * (r / float(REGARD_WORST))


def rate_for(kind, regard):
    return round(fl.MONTHLY_RATE[kind] * regard_factor(regard), 4)


def regard_of(conn, lender_cid, pid):
    """The lender's OPINION_OF score of the lord (0 for a stranger with no edge)."""
    r = _one(conn, "MATCH (h:Character {id: $h})-[o:OPINION_OF]->(l:Character {id: $l}) RETURN o.score",
             {"h": lender_cid, "l": pid})
    try:
        return int(r[0]) if r and r[0] is not None else 0
    except (TypeError, ValueError):
        return 0


def _county_of(conn, home_id):
    if not home_id:
        return ""
    r = _one(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode {id: $l}) "
                   "RETURN co.id ORDER BY co.id LIMIT 1", {"l": home_id})
    if r:
        return r[0]
    r = _one(conn, "MATCH (l:LocationNode {id: $l, type: 'County'}) RETURN l.id", {"l": home_id})
    return r[0] if r else ""


def _office_place(conn, cid):
    """The place a Warden keeps his office: the Market Structure he stands in (a Room's Structure),
    else the settlement / place he is anchored on; "" when he has no place. The key
    finance_loans stamps in a loan's office (`place_id`), as _burgess does for the office's finder."""
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                   "RETURN l.id, l.type ORDER BY l.id LIMIT 1", {"c": cid})
    if not r:
        return ""
    loc, ltype = r[0], r[1] or ""
    if ltype in ("Structure", "Room"):
        from db import town_services as ts
        sid = ts._structure_of(conn, loc)[0]
        return sid or ""
    return loc if ltype in ("Settlement", "Village") else ""


def capacity(conn, pid, cid):
    """What this lender can truly put on the table, in pence (finance_loans._lend_capacity: a
    Warden's purse AND what the merchants can spare; a moneylender's purse less the pound he
    keeps), 0 for a soul who is no lender. The figure his prompt carries - a minted Warden holds
    nothing of his own, yet lends."""
    lender = lenders_among(conn, pid, [cid]).get(cid)
    if not lender:
        return 0
    return int(fl._lend_capacity(conn, lender["kind"],
                                 {"cid": cid, "county_id": lender.get("county") or ""}))


def reset_memo():
    """Forget the month's coin render (one world's; configure calls it on a world switch)."""
    _MONTH_COIN.clear()


def lenders_among(conn, pid, cids):
    """Of the souls `cids`, those who would lend in person: {cid: {"kind", "name", "county"}}.
    A Market Warden by role (living); a moneylender by finance_loans.moneylenders() (rich misers).
    Cheap when nobody qualifies: one batched read of the souls, the moneylender scan only when one
    of them holds a pound beyond the lender's keep."""
    cids = [c for c in (cids or []) if c and c != pid]
    if not cids:
        return {}
    out = {}
    rows = _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                       "AND coalesce(c.outlawed, false) = false "
                       "RETURN c.id, c.name, c.roles, coalesce(c.gold, 0), coalesce(c.home_id, ''), "
                       "coalesce(c.council_of, '') ORDER BY c.id", {"ids": sorted(cids)})
    rich = []
    from db import merchant_purse
    from db.schedule_model import CLERGY_ROLES
    for cid, name, roles, gold, home, council in rows:
        rs = {str(r) for r in (roles or [])}
        if "Player" in rs:
            continue
        kind = next((KIND_OF_ROLE[r] for r in KIND_OF_ROLE if r in rs), None)
        if kind:
            # WHERE HE KEEPS HIS OFFICE: a minted Warden stands in his Market (his home_id is
            # blank), and the place is what the loan's succession and the merchants' county scope
            # read - finance_loans._successor passes the loan to the next Warden AT that place,
            # and _merchant_funds drains the Warden's own county first (review 2026-11-12).
            place = _office_place(conn, cid)
            out[cid] = {"kind": kind, "name": name or "",
                        "county": _county_of(conn, home) or _county_of(conn, place),
                        "place_id": place}
        elif (int(gold) >= fl.MONEYLENDER_KEEP_D + MIN_LOAN and not rs & CLERGY_ROLES
              and not rs & set(merchant_purse.TRADER_ROLES) and council != pid):
            rich.append((cid, name or "", home))
    if rich:
        # The rules of finance_loans.moneylenders() judged on THESE souls, not on the world's
        # richest two hundred: a miser who stands before the lord is his to ask however many purses
        # in the realm are fatter. Greed at the miser line; never a titleholder.
        from db import soul_spend, temperament
        ids = [r[0] for r in rich]
        vals = temperament.values_for(conn, ids)
        titled = {r[0] for r in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE h.id IN $ids "
                  "RETURN DISTINCT h.id ORDER BY h.id", {"ids": ids})}
        for cid, name, home in rich:
            if cid in titled or int((vals.get(cid) or {}).get("greed", 0)) < soul_spend.MISER_GREED:
                continue
            out[cid] = {"kind": "moneylender", "name": name, "county": _county_of(conn, home),
                        "place_id": ""}
    return out


def _sums(ceiling):
    """At most MAX_CHIPS whole-pound sums up to `ceiling`, the smallest and the largest among them."""
    pool = [p * POUND for p in SUM_POUNDS if p * POUND <= ceiling]
    top = (ceiling // POUND) * POUND
    if top >= MIN_LOAN and top not in pool:
        pool.append(top)
    pool = sorted(set(pool))
    if len(pool) <= MAX_CHIPS:
        return pool
    mid = pool[len(pool) // 2]
    return sorted({pool[0], mid, pool[-1]})


def options(conn, pid, cid, lender=None, state=None):
    """What `cid` would lend the lord, face to face: {"ok", "why", "kind", "cid", "name", "title_id",
    "regard", "rate", "rate_pct", "ceiling_d", "sums"}. `ok` False carries the reason in `why` (and
    the kind/name when known). `lender` = lenders_among's row when the caller holds it."""
    if lender is None:
        lender = lenders_among(conn, pid, [cid]).get(cid)
    if not lender:
        return {"ok": False, "why": "They have no coin to lend.", "cid": cid}
    kind = lender["kind"]
    base = {"ok": False, "kind": kind, "cid": cid, "name": lender["name"], "sums": [], "ceiling_d": 0}
    from db import lieges
    title_id = lieges.top_title(conn, pid)
    if not title_id:
        return {**base, "why": "You hold no seal to borrow upon."}
    title = fl._held_title(conn, pid, title_id)
    if not title:
        return {**base, "why": "You hold no seal to borrow upon."}
    fe = fl._fe()
    state = fl._defaults(fe._load_state(conn)) if state is None else fl._defaults(state)
    for rec in state["loans"].values():
        if rec.get("title_id") == title_id and rec.get("kind") == kind:
            return {**base, "title_id": title_id,
                    "why": "You still owe a loan of that kind; it must be repaid first."}
    if state["no_credit"].get(cid):
        return {**base, "title_id": title_id, "why": f"{lender['name']} will lend you no more."}
    home = fl._home_county(conn, title)
    today = fl._today(conn)
    import datetime
    tdate = datetime.date.fromordinal(int(today)) if isinstance(today, int) else today
    # The month's coin render is the costly read (finance_engine._bulk_world) and changes only with
    # the month: kept for the title and month (the chip menu asks on every roster refresh of a talk).
    mkey = (title_id, tdate.year, tdate.month)
    if mkey not in _MONTH_COIN:
        _MONTH_COIN.clear()
        _MONTH_COIN[mkey] = int(fl._month_coin(conn, state, title, home, tdate)[0])
    mine = fl.CEILING_MONTHS[kind] * _MONTH_COIN[mkey]
    cap = fl._lend_capacity(conn, kind, {"cid": cid, "county_id": lender.get("county") or ""})
    ceiling = (min(mine, cap) // POUND) * POUND
    regard = regard_of(conn, cid, pid)
    rate = rate_for(kind, regard)
    res = {**base, "title_id": title_id, "regard": regard, "rate": rate,
           "rate_pct": round(rate * 100.0, 2), "ceiling_d": int(ceiling)}
    if ceiling < MIN_LOAN:
        why = ("They have not the coin to lend you a pound." if cap < MIN_LOAN
               else "Your credit would not bear a pound more.")
        return {**res, "why": why}
    return {**res, "ok": True, "why": "", "sums": _sums(ceiling)}


def can_lend(conn, pid, cid, amount):
    """(True, "") when `cid` could lend `amount` pence in person right now, else (False, why). The
    grammar lock and the chip's own gate - never a judgement of the soul's mind."""
    opt = options(conn, pid, cid)
    if not opt.get("ok"):
        return False, opt.get("why") or "They cannot lend."
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False, "No such sum."
    if amount < MIN_LOAN or amount > opt["ceiling_d"]:
        return False, "That sum is beyond what they will lend."
    return True, ""


def lend(conn, pid, cid, amount):
    """The lender, having ACCEPTED in his own turn, counts out the loan: the same
    finance_loans.take, with THIS soul as creditor at the regard-set rate. -> take()'s dict
    ({ok, reason, loan}), plus "rate" and "kind" on success."""
    ok, why = can_lend(conn, pid, cid, amount)
    if not ok:
        return {"ok": False, "reason": why}
    opt = options(conn, pid, cid)
    lender = lenders_among(conn, pid, [cid]).get(cid)
    r = fl.take(conn, pid, opt["title_id"], opt["kind"], int(amount),
                in_person={"lender": {"cid": cid, "name": lender["name"], "county": lender.get("county") or "",
                                      "place_id": lender.get("place_id") or ""},
                           "rate": opt["rate"], "ceiling_d": opt["ceiling_d"]})
    if r.get("ok"):
        r["rate"] = opt["rate"]
        r["kind"] = opt["kind"]
        r["name"] = lender["name"]
    return r
