"""opening_works - the steward's Day-1 proposal to build something real.

Crime-flow W1 (user 12-01): the lord's first day carries NO crime. Before You
leads with the steward's proposal to build; the lord may decree it, table it,
hand it to the steward or put it off, and the 15:00 sitting hears it when it is
tabled (or as its own Day-1 matter). The crime surfaces on Day 3.

ONE record on the seat county's blob, stamped the first time it is asked on
Day 1 (never at the forge's insert - econ is not seeded there; an unseeded
county simply skips the ind:* works and the granary, as officer_goal does):

    opening_works: {key, county_id, title_id, place_id, place_name, cost_d,
                    months, inst_d, day}

`key == ""` records that nothing was startable (no card; the council keeps its
normal Day-1 matter). The card lives while the work is neither under way nor
built; carrying it (finance_works.start_work through the one motion door)
makes the county's work active and the card clears by itself.
"""
import zlib
from db.world_start import START_DATE

MATTER_ID = "opening:works"
BLOB_KEY = "opening_works"
_EAGER_TRAITS = frozenset({"diligent", "ambitious", "generous", "brave", "bold", "gregarious"})
_CAUTIOUS_TRAITS = frozenset({"greedy", "thrifty", "frugal", "temperate", "craven", "shy", "paranoid", "cautious", "content"})
_RELUCTANT_TRAITS = frozenset({"lazy", "slothful", "cynical", "callous", "wrathful", "arrogant"})


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _seat(conn, pid):
    """(title_id, county_id) of the lord's seat Count title, or ('', '')."""
    try:
        from db import council_session as cs
        tid = cs.seat_count_title(conn, pid) or ""
        if not tid:
            return "", ""
        r = _rows(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->(l:LocationNode) "
                        "RETURN l.id ORDER BY l.id LIMIT 1", {"t": tid})
        return tid, (str(r[0][0]) if r and r[0][0] else "")
    except Exception as exc:
        print(f"[opening works] seat read skipped: {exc}")
        return "", ""


def _player(conn):
    try:
        r = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        return str(r[0][0]) if r and r[0][0] else ""
    except Exception:
        return ""


def _blob(conn, county_id):
    from db import finance_works as fw
    b = fw._county_blob(conn, county_id) if county_id else None
    return b if isinstance(b, dict) else {}


def _choose_work(cands, pid, county_id):
    """Deterministic lord-keyed pick over top eligible county needs."""
    if not cands:
        return ""
    needed = sorted((c for c in cands if c[1] > 0), key=lambda c: (-c[1], c[2], c[0]))
    affordable = sorted(cands, key=lambda c: (c[2], c[0]))
    pool = []
    for c in needed[:4] + affordable[:5]:
        if c[0] not in pool:
            pool.append(c[0])
        if len(pool) >= 5:
            break
    return min(pool, key=lambda k: (zlib.crc32(f"opening_works|{pid}|{county_id}|{k}".encode("utf-8")) & 0xFFFFFFFF, k))


def _pick(conn, pid, title_id, county_id):
    """Deterministic lord-keyed pick among eligible county needs, else short-coin."""
    from db import finance_works as fw
    from db import finance_engine as fe
    state = fe._load_state(conn)
    econ_st = fw._get_econ_for_needs(conn, state)
    seeded = fw._is_seeded_county(econ_st, county_id)
    title = {"id": title_id, "holder_cid": pid, "holder": pid}
    startable, short_cands, min_inst = [], [], None
    for key in sorted(fw.WORKS):
        if not seeded and (key.startswith("ind:") or key == "granary"):
            continue
        try:
            ok, _why = fw.can_start(conn, state, title, county_id, key, lord_cid=pid)
        except Exception as exc:
            print(f"[opening works] {key} check skipped: {exc}")
            continue
        spec = fw.WORKS[key]
        split = fw.cost_split(key) or (int(spec["cost_d"]), 0)
        inst = int(split[0]) // max(1, int(spec["months"]))
        if min_inst is None or inst < min_inst:
            min_inst = inst
        sc = fw._work_need_score(econ_st, county_id, key) if seeded else 0.0
        if ok:
            startable.append((key, sc, inst))
        elif _why == "short_coin":
            short_cands.append((key, sc, inst))
    key = _choose_work(startable, pid, county_id)
    if not key:
        key = _choose_work(short_cands, pid, county_id)
        if not key:
            have, _top = chest(conn, pid, title_id, county_id)
            if min_inst is not None and have < min_inst:
                return {"key": "", "coin": True, "county_id": county_id, "title_id": title_id}
            return None
        rec = _work_rec(conn, state, pid, title_id, county_id, key)
        have, _top = chest(conn, pid, title_id, county_id)
        rec["short_d"] = max(0, int(rec["inst_d"]) - int(have))
        return rec
    return _work_rec(conn, state, pid, title_id, county_id, key)


def _work_rec(conn, state, pid, title_id, county_id, key):
    from db import finance_works as fw
    spec = fw.WORKS[key]
    place_id, place_name = "", ""
    try:
        from db import work_sites
        r = work_sites.resolve(conn, state, county_id, key, lord_cid=pid, slot=False)
        if r.get("ok"):
            place_id = str(r.get("place_id") or "")
            place_name = str(r.get("place_name") or "")
    except Exception as exc:
        print(f"[opening works] site read skipped: {exc}")
    months = max(1, int(spec["months"]))
    cost = int((fw.cost_split(key) or (int(spec["cost_d"]), 0))[0])
    return {"key": key, "county_id": county_id, "title_id": title_id,
            "place_id": place_id, "place_name": place_name, "cost_d": cost,
            "months": months, "inst_d": cost // months}


def ensure(conn, pid, today):
    """Stamp the record the first time it is asked on Day 1; -> the record or None.
    Idempotent; any other day only reads."""
    pid = pid or _player(conn)
    if not pid or conn is None:
        return None
    title_id, county_id = _seat(conn, pid)
    if not county_id:
        return None
    blob = _blob(conn, county_id)
    rec = blob.get(BLOB_KEY)
    if isinstance(rec, dict):
        return rec if _standing(rec) else None
    if int(today or 0) != START_DATE.toordinal():
        return None
    try:
        rec = _pick(conn, pid, title_id, county_id)
    except Exception as exc:
        print(f"[opening works] pick skipped: {exc}")
        return None
    stamp = dict(rec or {"key": ""}, day=int(today))
    from db import opening_hook
    opening_hook._update_county_blob(conn, county_id, {BLOB_KEY: stamp})
    print(f"[opening works] the steward's Day-1 proposal: {stamp.get('key') or 'nothing startable'}"
          + (f" (short {stamp.get('short_d')}d)" if stamp.get("short_d") else "")
          + (" (the chest is too thin for any work)" if stamp.get("coin") else ""))
    return stamp if _standing(stamp) else None


def _standing(rec):
    """A record that stands a card: a work (startable or short), or the coin-only ask."""
    return isinstance(rec, dict) and bool(rec.get("key") or rec.get("coin"))


def record(conn, pid=None):
    """The stamped record (key set), or None. Never writes."""
    pid = pid or _player(conn)
    _tid, county_id = _seat(conn, pid) if pid else ("", "")
    if not county_id:
        return None
    rec = _blob(conn, county_id).get(BLOB_KEY)
    return rec if _standing(rec) else None


def live(conn, pid=None, today=None):
    """The record while its card stands: the county has no work under way and
    this work is not built. None once it is carried (or the county is busy)."""
    rec = record(conn, pid)
    if rec is None:
        return None
    # FR11d K6: the Day-1 proposal is a Week-1 card. Voted down or let lie, it must not hold off
    # the steward's monthly work goals for ever (finance_sweep._opening_works_live).
    try:
        from db import finance_loans as fl
        _now_d = int(fl._today(conn)) if today is None else int(today)   # FR13 E6: a sweep's own day
        if _now_d - int(rec.get("day") or 0) >= 7:
            return None
    except Exception as exc:
        print(f"[opening works] week bound unread: {exc}")
    from db import finance_works as fw
    w = fw.works_of(_blob(conn, rec.get("county_id") or ""))
    if w["active"] or (rec.get("key") and rec["key"] in w["built"]):
        return None
    return rec


def motion(rec):
    args = {"title_id": rec.get("title_id", ""), "county_id": rec.get("county_id", ""),
            "key": rec.get("key", "")}
    if rec.get("place_id"):
        args["place_id"] = rec["place_id"]
    if rec.get("place_name"):
        args["place_name"] = rec["place_name"]
    return {"kind": "start_work", "args": args}


def steward(conn, pid):
    """(cid, name) of the seated steward, ('', '') when the seat is empty."""
    try:
        from db import officer_missions as om
        cid = om.seat_holder(conn, pid, "steward") or ""
        if not cid:
            return "", ""
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
        return cid, (str(r[0][0]) if r and r[0][0] else "")
    except Exception:
        return "", ""


def steward_stance(conn, pid, steward_cid=None, rec=None):
    """Steward's stance on the Day-1 proposal from actual opinion toward the lord and traits."""
    cid, name = (steward_cid, "") if steward_cid else steward(conn, pid)
    if cid and not name:
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
        name = str(r[0][0]) if r and r[0][0] else ""
    who = f"{name}, the steward," if name else "The steward"
    op, traits = 0, set()
    if cid and conn is not None:
        try:
            r = _rows(conn, "MATCH (s:Character {id: $s})-[e:OPINION_OF]->(p:Character {id: $p}) RETURN e.score",
                      {"s": cid, "p": pid})
            if r and r[0][0] is not None:
                op = int(r[0][0])
            tr = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.visible_traits, [])", {"c": cid})
            traits = {str(t).strip().lower() for t in ((tr[0][0] if tr else None) or ()) if t}
        except Exception:
            pass
    thin = False
    if isinstance(rec, dict) and rec.get("county_id") and int(rec.get("inst_d") or 0) > 0:
        try:
            have, _top = chest(conn, pid, rec.get("title_id") or "", rec["county_id"])
            thin = have < int(rec["inst_d"]) * 2
        except Exception:
            pass
    if op <= -15 or (op < 0 and (traits & _RELUCTANT_TRAITS)):
        st, line = "reluctant", f"{who} lays the work before the board out of duty, holding little warmth for the spending."
    elif ((traits & _CAUTIOUS_TRAITS) or thin) and op < 25:
        st, line = "cautious", f"{who} sets the work forward cautiously, mindful of the chest and its cost."
    elif op >= 20 or ((traits & _EAGER_TRAITS) and op >= 0):
        st, line = "eager", f"{who} strongly favours the work and urges starting at once."
    else:
        st, line = "measured", f"{who} puts the work forward as sound husbandry, leaving the timing to the lord."
    return {"stance": st, "opinion": op, "traits": sorted(traits), "line": line}


def facts(conn, pid=None, rec=None):
    """Data lines (no instruction) for the council's and the intro's fact lists."""
    pid = pid or _player(conn)
    rec = rec or live(conn, pid)
    if not rec:
        return []
    from db import finance_matters as fmat, finance_model as fm
    county = ""
    try:
        county = str(_blob(conn, rec["county_id"]).get("name") or "")
    except Exception:
        pass
    if not county:
        try:
            r = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": rec["county_id"]})
            county = str(r[0][0]) if r and r[0][0] else "the county"
        except Exception:
            county = "the county"
    _cid, st_name = steward(conn, pid)
    who = f"{st_name}, the steward," if st_name else "The steward"
    st = status(conn, pid, rec)
    if st is None:
        return []
    if st["short"]:
        if rec.get("key"):
            what = fmat.work_phrase(motion(rec)["args"], county)
            out = [f"{who} would begin {what}, but its first instalment is "
                   f"{fm.fmt_lsd(st['need_d'])} and the chest holds {fm.fmt_lsd(st['have_d'])}: "
                   f"{fm.fmt_lsd(st['short_d'])} short."]
        else:
            out = [f"The chest holds {fm.fmt_lsd(st['have_d'])}, less than the first instalment "
                   f"of any work the county could begin."]
        out.extend(lv["fact"] for lv in st["levers"])
        if not st["levers"]:
            out.append("No lender has coin to lend, and no levy or saving is open just now.")
        return out[:5]
    what = fmat.work_phrase(motion(rec)["args"], county)
    out = [f"{who} proposes to begin {what}.",
           f"It costs {fm.fmt_lsd(int(rec.get('cost_d') or 0))} in all, paid in "
           f"{int(rec.get('months') or 1)} monthly instalments of {fm.fmt_lsd(int(rec.get('inst_d') or 0))}.",
           steward_stance(conn, pid, _cid, rec)["line"]]
    from db import finance_facts as _ff
    alt = _ff.work_alternatives_line(conn, pid, rec.get("county_id"), rec.get("key"))
    if alt:
        out.append(alt)
    return out



# ---------------------------------------------------------------------------
# Crime-flow B3 (user 12-01): the Day-1 backup - "how shall the coin be found?"
# Only the levers the game really has that move coin from Day 1, each a real
# motion, each with its real number (the fact lines are data, never instruction).
# ---------------------------------------------------------------------------

def chest(conn, pid, title_id, county_id):
    """(pence, top title id): what the chest holds the way finance_works.can_start
    counts it - the county's own title and the ruler's highest title, pooled."""
    from db import finance_works as fw
    ct, top = fw._payers(conn, pid, title_id, county_id)
    pool = {t for t in (ct, top) if t} or {title_id}
    return sum(fw._gold_of(conn, t) for t in pool), (top or title_id)


def _date_words(day_ord):
    import datetime
    try:
        d = datetime.date.fromordinal(int(day_ord))
        return f"{d.day} {d.strftime('%B')}"
    except Exception:
        return ""


def _with_rate(state, ctitle, rate):
    st = dict(state)
    st["tax"] = dict(state.get("tax") or {})
    st["tax"][ctitle] = rate
    return st


def tallage_sum(conn, state, ctitle, county_id, day_ord):
    """(what a tallage would bring in now, what the reeves would ask): a month's
    coin render (finance_policy._coin_month), no more than the county's folk hold."""
    from db import finance_policy as fpol, purse
    ask = int(fpol._coin_month(conn, state, county_id, ctitle, day_ord))
    held = int(purse.balance(conn, (purse.FOLK, county_id)))
    return max(0, min(ask, held)), ask


def tax_delta(conn, state, ctitle, county_id, rate, day_ord):
    """Pence a month the county's coin render moves by under `rate`, against
    the rate that would stand at the next account."""
    from db import finance_policy as fpol
    base = ((state.get("tax_next") or {}).get(ctitle)
            or (state.get("tax") or {}).get(ctitle, "customary"))
    if base == rate:
        return 0
    a = int(fpol._coin_month(conn, _with_rate(state, ctitle, base), county_id, ctitle, day_ord))
    b = int(fpol._coin_month(conn, _with_rate(state, ctitle, rate), county_id, ctitle, day_ord))
    return b - a


def table_delta(conn, state, pid, top_tid, table, day_ord):
    """Pence a month the household's wages-and-board and lights move by under
    `table` (finance_policy's multipliers on the quota bill finance_engine
    charges a player: the tier's wages and the herald, less the retinue the
    military module bills itself). Negative is a saving. An estimate: the
    wage book's named adjustments are not read."""
    import datetime
    from db import finance_engine as fe, finance_model as fm, finance_policy as fpol
    from db import finance_military as fmil
    r = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top_tid})
    tier = str(r[0][0]) if r and r[0][0] else "Count"
    tier_n = fm.HOUSEHOLD_TIER.get(tier, 2)
    wages = int(fe._wage_quota(tier_n)[0]) + int(fe.herald_wage(conn, pid))
    try:
        wages -= int(fmil.quota_knight_wage(tier))
    except Exception:
        pass
    wages = max(0, wages)
    d = datetime.date.fromordinal(int(day_ord))
    nxt_month = 1 if d.month == 12 else d.month + 1
    lights = int(fm.lighting_cost(tier_n, nxt_month))
    cur = (((state.get("policy_next") or {}).get(top_tid) or {}).get("table")
           or fpol.policy_of(state, top_tid).get("table", "customary"))
    wb = (int(round(wages * fpol.TABLE_BOARD_MULT.get(table, 1.0)))
          - int(round(wages * fpol.TABLE_BOARD_MULT.get(cur, 1.0))))
    lb = (int(round(lights * fpol.TABLE_LIGHT_MULT.get(table, 1.0)))
          - int(round(lights * fpol.TABLE_LIGHT_MULT.get(cur, 1.0))))
    return wb + lb


def _loan_terms(kind, rate):
    if rate > 0:
        return (f"{rate * 100:g} in the hundred a month"
                + (", which the church calls usury" if kind == "moneylender" else ""))
    if kind == "abbey":
        return "no interest, a tenth owed the house as a gift when it is cleared"
    if kind == "neighbour":
        return "no interest, his next muster to be answered"
    return "no interest"


def levers(conn, pid, rec, short_d):
    """The real levers open now that bring coin to this chest:
    [{id, kind, args, label, fact}] - a loan per lender kind with coin to lend,
    the tallage, the harsh render, the lean table. None already carried (a loan
    of that kind standing, a tallage within its cooldown, the render or the
    table already set) is offered again."""
    from db import finance_engine as fe, finance_loans as fl, finance_model as fm
    from db import finance_policy as fpol
    title_id = rec.get("title_id") or ""
    county_id = rec.get("county_id") or ""
    if not title_id or not county_id:
        return []
    state = fe._load_state(conn)
    today = int(fl._today(conn))
    out = []
    want = (-(-int(short_d) // 12) * 12) if int(short_d or 0) > 0 else 0   # a whole shilling up
    # 1) loans: coin today, from lenders who truly hold it (finance_loans.creditors_for)
    title = fl._held_title(conn, pid, title_id)
    if title:
        try:
            rows = fl.creditors_for(conn, dict(state), title, mint=False, include_court=True)
        except Exception as exc:
            print(f"[opening works] lenders unread: {exc}")
            rows = []
        taken = {(l.get("title_id"), l.get("kind")) for l in (state.get("loans") or {}).values()
                 if isinstance(l, dict)}
        due = _date_words(fl.next_quarter_day(today))
        order = {"abbey": 0, "neighbour": 1, "court": 2, "burgess": 3, "moneylender": 4}
        for row in sorted(rows, key=lambda r: order.get(r["kind"], 9)):
            kind = row["kind"]
            if row.get("refuses") or (title_id, kind) in taken:
                continue
            ceiling = int(row.get("ceiling_d") or 0)
            principal = min(ceiling, want) if want else ceiling
            if principal <= 0:
                continue                     # an empty lender is never argued for
            who = fl.KIND_WORD.get(kind, kind)
            terms = _loan_terms(kind, float(row.get("rate") or 0.0))
            out.append({
                "id": f"loan_{kind}", "kind": "take_loan",
                "args": {"creditor_kind": kind, "principal_d": int(principal), "title_id": title_id},
                "label": f"Borrow {fm.fmt_lsd(principal)} from {who} at {terms}",
                "fact": (f"A loan from {who}: {fm.fmt_lsd(principal)} now (up to {fm.fmt_lsd(ceiling)}), "
                         f"{terms}, repaid in {fl.INSTALMENTS} instalments, the first due by the "
                         f"quarter day{(', ' + due) if due else ''}.")})
    # 2) the tallage on the seat county: coin today, from the county's own folk
    try:
        tst = fpol._tallage_status(state, title_id, county_id, today)
        if tst["available"]:
            got, ask = tallage_sum(conn, state, title_id, county_id, today)
            if got > 0:
                more = "" if got >= ask else " (the hearths cannot give a whole month's render)"
                out.append({
                    "id": "tallage", "kind": "tallage", "args": {"county_id": county_id},
                    "label": (f"Levy a tallage: about {fm.fmt_lsd(got)} now; the county's unrest "
                              f"rises by {fpol.TALLAGE_UNREST}"),
                    "fact": (f"A tallage on the county: about {fm.fmt_lsd(got)} now{more}; its unrest "
                             f"rises by {fpol.TALLAGE_UNREST} and it cannot be asked again for "
                             f"{fpol.TALLAGE_COOLDOWN_D} days.")})
    except Exception as exc:
        print(f"[opening works] tallage unread: {exc}")
    # 3) the harsh render: more each month, from the next account
    try:
        cur = ((state.get("tax_next") or {}).get(title_id)
               or (state.get("tax") or {}).get(title_id, "customary"))
        if cur != "harsh":
            extra = tax_delta(conn, state, title_id, county_id, "harsh", today)
            if extra > 0:
                drift = int(fm.UNREST_DRIFT.get("harsh", 3))
                out.append({
                    "id": "harsh_tax", "kind": "set_tax", "args": {"rate": "harsh", "title_id": title_id},
                    "label": (f"Set the render harsh: about {fm.fmt_lsd(extra)} more a month from the "
                              f"next account; unrest rises by {drift} a month"),
                    "fact": (f"A harsh render: about {fm.fmt_lsd(extra)} more a month, from the next "
                             f"account, not today; the county's unrest rises by {drift} a month "
                             f"while it stands.")})
    except Exception as exc:
        print(f"[opening works] harsh render unread: {exc}")
    # 4) the lean table: a saving each month, from the next account - on the top
    #    title only (a table set on any other title never binds, OI-3059)
    try:
        _have, top = chest(conn, pid, title_id, county_id)
        cur_t = (((state.get("policy_next") or {}).get(top) or {}).get("table")
                 or fpol.policy_of(state, top).get("table", "customary"))
        if cur_t != "lean":            # FR8c O8: a Duke's/King's top title is not the county's
            save = -table_delta(conn, state, pid, top, "lean", today)
            if save > 0:
                out.append({
                    "id": "lean_table", "kind": "set_policy", "args": {"table": "lean", "title_id": top},
                    "label": (f"Keep a lean table: about {fm.fmt_lsd(save)} less a month from the next "
                              f"account; the steward and marshal think less of it"),
                    "fact": (f"A lean table: the household's board and lights cost about "
                             f"{fm.fmt_lsd(save)} less a month, from the next account, not today; the "
                             f"steward and the marshal think less of you each month it stands.")})
    except Exception as exc:
        print(f"[opening works] lean table unread: {exc}")
    return out


def _stand_down(conn, county_id, rec):
    """FR11d K6: the card stands down for good - the blob is cleared (key and coin gone, the day
    kept) so live() reads None and no read re-runs _pick. Returns None (status' stand-down)."""
    try:
        from db import opening_hook
        opening_hook._update_county_blob(conn, county_id, {BLOB_KEY: {"key": "", "day": rec.get("day")}})
        rec.clear()
    except Exception as exc:
        print(f"[opening works] stand-down not stamped: {exc}")
    return None


def status(conn, pid, rec):
    """The card's state now: {short, have_d, need_d, short_d, levers}, or None when
    the record's work can no longer be begun for a reason coin cannot mend (the
    card stands down). Re-checked every build: a work that can now start returns
    the card to the building proposal, the same day."""
    from db import finance_works as fw, finance_engine as fe
    title_id, county_id = rec.get("title_id") or "", rec.get("county_id") or ""
    have, _top = chest(conn, pid, title_id, county_id)
    if rec.get("key"):
        state = fe._load_state(conn)
        title = {"id": title_id, "holder_cid": pid, "holder": pid}
        try:
            ok, why = fw.can_start(conn, state, title, county_id, rec["key"],
                                   place_id=rec.get("place_id") or None, lord_cid=pid)
        except Exception as exc:
            print(f"[opening works] re-check skipped: {exc}")
            return None
        need = int(rec.get("inst_d") or 0)
        if ok:
            return {"short": False, "have_d": have, "need_d": need, "short_d": 0, "levers": []}
        if why != "short_coin":
            return _stand_down(conn, county_id, rec)
        short = max(1, need - have)
        return {"short": True, "have_d": have, "need_d": need, "short_d": short,
                "levers": levers(conn, pid, rec, short)}
    if rec.get("coin"):
        # FR8c O8: coin raised (or the county's needs read since): pick again. A work found
        # becomes the card's record (the proposal, or its own shortfall); a chest that now
        # covers the cheapest instalment with still nothing to begin stands the card down.
        try:
            new = _pick(conn, pid, title_id, county_id)
        except Exception as exc:
            print(f"[opening works] re-pick skipped: {exc}")
            new = rec
        if not isinstance(new, dict):
            return _stand_down(conn, county_id, rec)
        if new.get("key"):
            new = dict(new, day=rec.get("day"))
            from db import opening_hook
            opening_hook._update_county_blob(conn, county_id, {BLOB_KEY: new})
            rec.clear()
            rec.update(new)         # in place: the caller's card (motion, facts) reads the work
            return status(conn, pid, rec)
        return {"short": True, "have_d": have, "need_d": 0, "short_d": 0,
                "levers": levers(conn, pid, rec, 0)}
    return None
