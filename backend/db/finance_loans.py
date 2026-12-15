"""
finance_loans.py — Finances II, D2: credit with a gage, and a court for the defaulter.

Doctrine (plans/finances-2-money-means-something.md, D0/D2): ONE store. A loan is an
`OWES_DEBT` edge from the LORD to a real soul — the abbey's Abbot, the nearest city's
Market Warden, or a liege / neighbouring count who thinks well of him — so the Debts tab
shows loans beside wergild judgments. The edge's real columns are (pence, case_id, kind,
opened_day): `pence` is the sum OWED, `case_id` is the loan key
("<debtor>|<creditor>|<day taken>"), `kind` is "loan:abbey|burgess|neighbour",
`opened_day` the day taken. (The plan's wider column list does not exist in the table;
no schema change is allowed, so the terms that are not the balance — principal, rate,
day_due, the gift — are FROZEN at the ask in finance_state["loans"][key].)

Where the facts live (every key filled with setdefault; no migration):
  state["loans"][key]       frozen terms {debtor, creditor_cid, creditor_name, kind,
                            title_id, principal, rate, day_due, gift_d, gage_county, office}
  state["loan_sched"][key]  {n, amount, month, last_due, last_day}: accounts struck, the
                            in-memory twin of the edge's balance (every writer here keeps
                            them together), the instalment the month asked for
  state["gage"][key]        {county_id, creditor_cid, kind, active}
  state["loan_missed"][key] the account day the balance went unpaid past its quarter day
  state["loan_letter"] / ["loan_pressed"]   the demand sent / the default pressed
  state["no_credit"]        {creditor_cid: True} — a creditor who pressed lends no more
  state["favours"]          {title_id: {to, kind, until_day}} — the neighbour's muster
  state["casus"]            {title_id: "debt"} — placeholder for war_catalog

The month's shape: `month_step` reads the loans and WANTS a charge (interest accrues, a
third of the principal falls due each account from the first one after taking, and the
whole balance on the quarter day); the orchestrator's waterfall clamps it and tells
`settle` what was actually paid. A shortfall past the quarter day arms the default, which
`consume_flags` carries out after the month commits — a letter, a month of grace, then the
gage (the abbey takes the county's coin; a burgess presses the lord before the shire moot;
a neighbour takes the gage and the lord's good opinion). A creditor's death passes his
loans to the office's next holder, else his heir, else forgives them.

PROJECT LOANS (scarcity v2.7 / F15): `take(..., for_work_key=...)` raises a loan for a NAMED
work - the ceiling rises to min(its cost, 6 months' render of its county) and no more than a
month's coin can bear beside the instalments already owed, a 360-day term billed in 12
monthly instalments at 200 / 250 / 350 bps a quarter (abbey / neighbour / burgess), no abbey
gift. The loan is tied to the work, never cancelled by it (abandoning the work leaves the
debt; the Debts row says where the work stands). Three instalments missed in a row arm the
default before the term does. A burgess project loan is paid from the Warden's purse, the
shortfall moved in from the merchants' purses (real coin); only what no merchant can spare is
topped up as before. An NPC ruler's project loan (db/npc_debt.py) is a different record: this
module only hands it to the lender's heir when he dies (`on_creditor_death`).

Nothing in `month_step` / `settle` calls purse, deeds, justice or the post: coin is a
gold_delta, writes are returned statements, doors are flags for `consume_flags`.
"""
import datetime
import json
import math
import random
import zlib

from db import finance_model as fm
from db import purse

KINDS = ("abbey", "burgess", "neighbour", "court", "moneylender")
CEILING_MONTHS = {"abbey": 3, "burgess": 2, "neighbour": 4, "court": 3, "moneylender": 3}
MONTHLY_RATE = {"abbey": 0.0, "burgess": 0.015, "neighbour": 0.0, "court": 0.0, "moneylender": 0.03}
GIFT_RATE = 0.10                 # the abbey's tenth, owed at clearance
INSTALMENTS = 3                  # a third of the principal each account
MIN_DUE_GAP_D = 60               # the quarter day is at least two months out
GRACE_D = 30                     # a missed quarter, then a month's grace
NEIGHBOUR_MIN_OPINION = 20       # his regard of the lord, read once at the ask
NEIGHBOUR_DEFAULT_OPINION = -40
MIN_CEILING = 240                # £1 — even a poor county can borrow something
CITY_SEARCH_HOPS = 8
TIDINGS_KEPT = 20
# Project loans (scarcity v2.7 / F15): a loan for a NAMED work, secured on it, with a term long
# enough to build it and a ceiling that rises to its cost.
PROJECT_CEILING_MONTHS = 6       # the ceiling rises to min(the work's cost, this many months' coin render)
PROJECT_TERM_D = 360             # four quarters
PROJECT_INSTALMENTS = 12         # billed monthly: a twelfth of the principal each account
PROJECT_QUARTER_BPS = {"abbey": 200, "neighbour": 250, "court": 250, "burgess": 350, "moneylender": 600}   # interest a quarter, by lender kind
PROJECT_SERVICE_CAP = 0.8        # all project instalments together may not pass this share of a month's coin render
PROJECT_MISS_LIMIT = 3           # instalments missed in a row that arm the default before the term ends
MERCHANT_KEEP_D = 240            # a merchant funding the Warden's purse keeps a pound
NEIGHBOUR_LEND_SHARE = 0.5       # a neighbour lord lends up to this share of his treasury beside his purse (coin-conservation 10-25: a lender lends only what he holds)
ABBEY_KEEP_D = 240               # the abbey lends from its county's church purse (comb f1, 10-25) and keeps a pound back for alms and wax

# THE MONEYLENDER (v2.19 item 7): a rich miser's own purse lends, not the merchants' pool. His principal
# leaves his purse for the borrower's title; every instalment and every penny of interest comes back to
# his purse (settle / gage_apply / repay pay the creditor's cid directly). He keeps a pound back, and he
# lends at three in the hundred a month. Every loan he makes is a USURY deed (record_usury): a sin the
# church holds, known to the borrower; a loan of USURY_GRAVE_D or more is grave enough (severity 6) to
# send him to a shrine in penance (soul_spend reads severity >= PILGRIM_GRAVE_SEVERITY).
MONEYLENDER_KEEP_D = 240         # a moneylender lends only what leaves him a pound
MONEYLENDER_MIN_D = 240          # a loan under a pound is not worth his time
MONEYLENDER_READ = 200           # the richest souls read (one query) to find the misers among them
COURT_KEEP_D = MONEYLENDER_KEEP_D
COURT_DEFAULT_OPINION = NEIGHBOUR_DEFAULT_OPINION
USURY_GRAVE_D = 1200             # a loan of £5 or more is a grave usury (deed severity 6)
USURY_GRAVE_SEVERITY = 6
OFFICE_ROLE = {"abbey": "Abbot", "burgess": "Market Warden"}
KIND_WORD = {"abbey": "the abbey", "burgess": "the burgess", "neighbour": "a neighbour lord",
             "court": "your own court", "moneylender": "a moneylender"}
TERMS_TEXT = {
    "abbey": "No interest. The county's coin is pledged, and a tenth is owed "
             "the house as a gift when the debt is cleared.",
    "burgess": "One and a half in the hundred each month. The county is pledged, and "
               "the Warden presses a defaulter before the shire.",
    "neighbour": "No interest. A favour is owed — his next muster must be answered — "
                 "and the county is pledged.",
    "court": "No interest. Borrowed from your own court; the county is pledged, "
             "and a default costs their good opinion of you.",
    "moneylender": "Three in the hundred each month, and the church calls it usury. The county is "
                   "pledged, and he presses a defaulter before the shire.",
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _fe():
    # Lazy: finance_engine will import this module for the monthly wiring.
    from db import finance_engine
    return finance_engine


def _defaults(state):
    for k in ("loans", "loan_sched", "gage", "loan_missed", "loan_letter",
              "loan_pressed", "no_credit", "favours", "casus"):
        state.setdefault(k, {})
    state.setdefault("loan_tidings", [])
    return state


def _empty():
    return {"lines": [], "gold_delta": 0, "stmts": [], "flags": {}, "tidings": [],
            "wanted": {}, "church_credit": {}}


def _today(conn):
    return purse._today_ord(conn)


def _blob(raw):
    try:
        b = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def loan_key(debtor, creditor, day):
    return f"{debtor}|{creditor}|{int(day)}"


def next_quarter_day(today_ord, gap=MIN_DUE_GAP_D):
    """The first quarter day at least `gap` days out (ordinal). Quarter days are
    about 91 days apart, so the search always lands within a season."""
    for i in range(0, 200):
        d = datetime.date.fromordinal(today_ord + gap + i)
        if fm.quarter_day_of(d):
            return today_ord + gap + i
    return today_ord + gap + 91


def _tiding(state, day, text):
    t = state.setdefault("loan_tidings", [])
    t.append({"day": int(day), "text": text})
    del t[:-TIDINGS_KEPT]


# ---------------------------------------------------------------------------
# Geography: the lord's home county, the nearest city, the offices
# ---------------------------------------------------------------------------

def _home_county(conn, title):
    """The county the loan is gaged on: the title's capital county; a duke's or
    king's title falls back to the first county its holder holds."""
    row = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode) RETURN l.id, l.type", {"t": title["id"]})
    if row and row[1] == "County":
        return row[0]
    holder = title.get("holder_cid")
    if holder:
        r = _one(conn, "MATCH (h:Character {id: $h})-[:HOLDS_TITLE]->"
                       "(t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                       "(l:LocationNode) RETURN l.id, t.id ORDER BY t.id",
                 {"h": holder})
        if r:
            return r[0]
    return row[0] if row else None


def _nearest_market_county(conn, demesne, start):
    """The nearest CITY by county BORDERS hops (a county rendering like a city:
    wealth_mult >= CITY_WEALTH_MULT_MIN with a Settlement); failing that the
    nearest county with any settlement; failing that the lord's own."""
    fe = _fe()
    info = {}
    for drow in demesne.values():
        wm = fe._county_wealth_mult(drow)
        info[drow["county"]] = (wm >= fm.CITY_WEALTH_MULT_MIN
                                and int(drow.get("Settlement") or 0) > 0,
                                int(drow.get("Settlement") or 0) > 0)
    adj = {}
    for a, b in _rows(conn, "MATCH (x:LocationNode {type: 'County'})-[:BORDERS]->"
                            "(y:LocationNode {type: 'County'}) RETURN x.id, y.id"):
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    seen, frontier, settled = {start}, [start], None
    for _hop in range(CITY_SEARCH_HOPS + 1):
        for c in sorted(frontier):
            is_city, has_town = info.get(c, (False, False))
            if is_city:
                return c
            if has_town and settled is None:
                settled = c
        nxt = {n for c in frontier for n in adj.get(c, ())} - seen
        seen |= nxt
        frontier = sorted(nxt)
        if not frontier:
            break
    return settled or start


def _structures_under(conn, county_id):
    """Every Structure under a county (CONTAINS nests): (id, name, blob dict)."""
    return [(r[0], r[1] or "", _blob(r[2])) for r in _rows(
        conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS*1..4]->"
              "(s:LocationNode) WHERE s.type = 'Structure' "
              "RETURN DISTINCT s.id, s.name, s.blob ORDER BY s.id",
        {"c": county_id})]


def _is_monastery(name, blob):
    sub = str(blob.get("charter_subcategory") or "")
    low = (name or "").lower()
    return sub == "Monastery" or "monastery" in low or "abbey" in low or "priory" in low


def _is_market(name, blob):
    sub = str(blob.get("charter_subcategory") or "")
    return sub == "Market" or (name or "").startswith("Market Square")


def _is_church(name, blob):
    sub = str(blob.get("charter_subcategory") or "")
    low = (name or "").lower()
    return sub in ("Church", "Chapel", "Cathedral") or any(
        w in low for w in ("church", "chapel", "cathedral"))


def _holders_at(conn, place_id, roles):
    """Living souls standing in a place or in the rooms under it whose roles
    include one of `roles`: [(id, name)] in id order (role filter in Python —
    list predicates are a Kuzu-version lottery)."""
    out = {}
    for q in ("MATCH (s:LocationNode {id: $s})<-[:LOCATED_IN]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false "
              "RETURN DISTINCT c.id, c.name, c.roles",
              "MATCH (s:LocationNode {id: $s})-[:CONTAINS*1..2]->(rm:LocationNode)"
              "<-[:LOCATED_IN]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false "
              "RETURN DISTINCT c.id, c.name, c.roles"):
        for cid, name, rl in _rows(conn, q, {"s": place_id}):
            if set(roles) & {str(x) for x in (rl or [])}:
                out[cid] = name
    return sorted(out.items())


def _office_roles(kind, place_id, conn):
    """The roles that hold this office: 'Abbot' plus the county faith's own
    monastic title; 'Market Warden'."""
    roles = {OFFICE_ROLE[kind]}
    if kind == "abbey":
        try:
            from db import religion, religion_catalog
            t = religion_catalog.clergy_title(religion.county_faith(conn, place_id),
                                              "monastic")
            if t:
                roles.add(t)
        except Exception:
            pass
    return roles


def _identity(conn, seed, kind, place_id):
    """The deterministic soul an unmanned office is filled with (a pure function
    of the seed, so a preview and the mint agree): (cid, name, gender, dob, faith, role)."""
    from db import placeholder_generator as pg
    faith, role, restriction = None, OFFICE_ROLE[kind], "none"
    try:
        from db import religion, religion_catalog
        faith = religion.county_faith(conn, place_id)
        if kind == "abbey":
            role = religion_catalog.clergy_title(faith, "monastic") or role
        restriction = religion_catalog.get(faith)["clergy"].get("restriction") or "none"
    except Exception:
        faith = None
    rng = random.Random(zlib.crc32(seed.encode()))
    gender = {"male": "Male", "female": "Female"}.get(
        restriction, "Male" if rng.random() < 0.7 else "Female")
    age = rng.randint(38, 62)
    first = rng.choice(pg.MALE_NAMES if gender == "Male" else pg.FEMALE_NAMES)
    name = f"{first} {rng.choice(pg.PEASANT_SURNAMES)}"
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    dob = datetime.date(today.year - age, 1 + rng.randint(0, 11), 1 + rng.randint(0, 27))
    if (dob.month, dob.day) > (today.month, today.day):
        dob = dob.replace(year=dob.year - 1)
    cid = f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"
    return cid, name, gender, dob, faith, role


def _fill_office(conn, county_id, kind, place_id, mint):
    """The soul behind an office at `place_id`: the living holder if there is one,
    else a deterministic placeholder minted INTO that place (when `mint`), else
    a preview of who would be. Returns {cid, name, exists}."""
    roles = _office_roles(kind, place_id, conn)
    for cid, name in _holders_at(conn, place_id, roles):
        return {"cid": cid, "name": name, "exists": True}
    n = 0
    while True:
        seed = f"loan|{kind}|{county_id}" + (f"|{n}" if n else "")
        cid, name, gender, dob, faith, role = _identity(conn, seed, kind, place_id)
        have = _one(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN coalesce(c.is_dead, false)", {"id": cid})
        if have is None:
            break
        if not have[0]:
            return {"cid": cid, "name": name, "exists": True}
        n += 1                  # a dead predecessor under this seed: the next salt
    if not mint:
        return {"cid": cid, "name": name, "exists": False}
    from db.placeholder_generator import insert_placeholder_char
    from db.physique import SECULAR
    insert_placeholder_char(conn, cid, name, dob, gender, is_noble=False,
                            roles=["Resident", role], piety=72 if kind == "abbey" else None,
                            religion_id=faith or SECULAR)
    if faith:
        try:
            from db import religion
            religion.follow(conn, cid, faith)
        except Exception as exc:
            print(f"[loans] faith for {cid} skipped: {exc}")
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": place_id})
    return {"cid": cid, "name": name, "exists": True}


def _abbey(conn, county_id, mint):
    """The Abbot of the county's monastery; an empty house (or none) is manned from
    the county's church, else its castle, else the county itself."""
    structs = _structures_under(conn, county_id)
    monasteries = [s for s in structs if _is_monastery(s[1], s[2])]
    roles = _office_roles("abbey", county_id, conn)
    for sid, _n, _b in monasteries:
        for cid, name in _holders_at(conn, sid, roles):
            return {"cid": cid, "name": name, "exists": True, "place_id": sid,
                    "county_id": county_id}
    place = None
    for pool in (monasteries, [s for s in structs if _is_church(s[1], s[2])]):
        if pool:
            place = pool[0][0]
            break
    if place is None:
        fort = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->"
                          "(f:LocationNode {type: 'Fortification'}) "
                          "RETURN f.id ORDER BY f.id", {"c": county_id})
        place = fort[0] if fort else county_id
    got = _fill_office(conn, county_id, "abbey", place, mint)
    got["place_id"] = place
    got["county_id"] = county_id
    return got


def _burgess(conn, demesne, home_county, mint):
    """The Market Warden of the nearest city's market (minted if the market has
    none — a settlement not yet entered keeps its market empty)."""
    county = _nearest_market_county(conn, demesne, home_county)
    structs = _structures_under(conn, county)
    markets = [s for s in structs if _is_market(s[1], s[2])]
    roles = _office_roles("burgess", county, conn)
    for sid, _n, _b in markets:
        for cid, name in _holders_at(conn, sid, roles):
            return {"cid": cid, "name": name, "exists": True, "place_id": sid,
                    "county_id": county}
    place = markets[0][0] if markets else None
    if place is None:
        town = _one(conn, "MATCH (co:LocationNode {id: $c})-[:CONTAINS]->"
                          "(s:LocationNode {type: 'Settlement'}) "
                          "RETURN s.id ORDER BY s.id", {"c": county})
        place = town[0] if town else county
    got = _fill_office(conn, county, "burgess", place, mint)
    got.update(place_id=place, county_id=county)
    return got


def _neighbour(conn, title, home_county):
    """The best-disposed lord near the seat: the liege's holder or a bordering
    count, whose regard of the lord is read ONCE here (an action, not a sweep)
    and must reach NEIGHBOUR_MIN_OPINION. None when nobody qualifies."""
    lord = title.get("holder_cid")
    if not lord:
        return None
    queries = [("MATCH (:TitleNode {id: $t})-[:DE_FACTO_VASSAL_OF]->(lt:TitleNode)"
                "<-[:HOLDS_TITLE]-(h:Character) WHERE coalesce(h.is_dead, false) = false "
                "RETURN DISTINCT h.id, h.name, lt.id", {"t": title["id"]})]
    if home_county:
        queries.append(
            ("MATCH (:LocationNode {id: $c})-[:BORDERS]-(b:LocationNode {type: 'County'}), "
             "(nt:TitleNode)-[:CAPITAL_LOCATION]->(b), (h:Character)-[:HOLDS_TITLE]->(nt) "
             "WHERE coalesce(h.is_dead, false) = false "
             "RETURN DISTINCT h.id, h.name, nt.id", {"c": home_county}))
    cands = {}
    for q, p in queries:
        for hid, hname, tid in _rows(conn, q, p):
            if hid != lord:
                cands.setdefault(hid, (hname, tid))
    best = None
    for hid in sorted(cands):
        r = _one(conn, "MATCH (h:Character {id: $h})-[o:OPINION_OF]->"
                       "(l:Character {id: $l}) RETURN o.score", {"h": hid, "l": lord})
        score = int(r[0]) if r and r[0] is not None else None
        if score is not None and score >= NEIGHBOUR_MIN_OPINION \
                and (best is None or score > best[0]):
            best = (score, hid, cands[hid][0], cands[hid][1])
    if not best:
        return None
    return {"cid": best[1], "name": best[2], "exists": True, "opinion": best[0],
            "title_id": best[3]}


def _month_coin(conn, state, title, home_county, today):
    """One month's coin render of the counties the lord holds — the unit the
    ceilings are measured in. finance_engine._render_month is pure; the tax
    rate is taken as customary so a squeezed month does not widen the credit."""
    fe = _fe()
    titles, _lieges, demesne = fe._bulk_world(conn)
    holder = title.get("holder_cid")
    mine = [tid for tid, t in sorted(titles.items())
            if t["tier"] == "Count" and tid in demesne
            and (tid == title["id"] or (holder and t["holder"] == holder))]
    if not mine:        # a duke's or king's seal with no county of his own: the seat's
        mine = [tid for tid, t in sorted(titles.items())
                if t["tier"] == "Count" and tid in demesne
                and demesne[tid].get("county") == home_county]
    total = 0
    per = {}
    for tid in mine:
        stw =((state.get("steward") or {}).get(tid) or {}).get("stw", 8)
        _tot, coin, _k, _h = fe._render_month(
            tid, demesne[tid], today.year, today.month, "customary", stw)
        total += coin
        if demesne[tid].get("county"):
            per[demesne[tid]["county"]] = int(coin)
    return max(MIN_CEILING, total), demesne, per


# ---------------------------------------------------------------------------
# Project loans: a loan for a named work (scarcity v2.7 / F15)
# ---------------------------------------------------------------------------

def project_rate_m(kind, eff=0):
    """The monthly interest of a project loan from this kind of lender (a quarter's bps / 3), cut
    by the borrower's steward (economy round 2 S6: npc_debt.credit_mult of his effective skill,
    0 = none = the plain rate)."""
    from db import npc_debt
    return PROJECT_QUARTER_BPS[kind] / 10000.0 / 3.0 * npc_debt.credit_mult(eff)


def project_service_d(principal, kind, eff=0):
    """The first monthly instalment of a project loan: a twelfth of the principal and a month's
    interest on all of it (the interest falls as the balance does)."""
    p = int(principal)
    return int(math.ceil(p / float(PROJECT_INSTALMENTS))) + int(round(p * project_rate_m(kind, eff)))


def _steward_eff(conn, state, title):
    """The lord's steward's effective skill for credit (R1): finance_policy.focus_steward_stat over
    state["steward"][top title]["stw"]; no steward / no snapshot = 0 (no cut). The snapshot is
    keyed by the holder's TOP title."""
    try:
        from db import finance_policy as fpol
        from db import finance_works as fw
        holder = title.get("holder_cid") or title.get("holder") or ""
        steward = state.get("steward") or {}
        top = None
        if holder:
            top = fw._payers(conn, holder, title["id"], _home_county(conn, title))[1]
        # an NPC duke's/king's top title has no snapshot of its own: steward_top aliases his own
        # Count title's (the same council steward; finance_engine._run_month, fixer E1)
        alias = state.get("steward_top") or {}
        snap = (steward.get(top) or alias.get(top) or steward.get(title["id"])
                or alias.get(title["id"]) or {})
        if not snap.get("cid"):
            return 0
        return fpol.focus_steward_stat(state, top or title["id"], snap.get("stw", 0) or 0)
    except Exception as exc:
        print(f"[loans] steward credit unread ({title.get('id')}): {exc}")
        return 0


def _check_work(conn, state, key, county, held, lord_cid=None, paid_by="lord"):
    """(spec, error). The work a loan is raised for must exist, be on a county the lord holds,
    not be built already (an industry may be raised again), be one the land allows, and have
    somewhere to stand that the borrower (`lord_cid`) can see (work_sites.resolve, P5 fix H10).
    `paid_by` (P10, the town walls): the spec comes back with cost_d = the LORD's own part, so a
    project loan is capped at it; a wall the burgesses pay whole leaves him nothing to borrow for."""
    from db import finance_works as fw, work_sites
    spec = fw.WORKS.get(key)
    if not spec:
        return None, "unknown_work"
    split = fw.cost_split(key, paid_by)
    if split is None:
        return None, "bad_payer"
    if split[0] <= 0:
        return None, "no_lord_share"
    spec = dict(spec, cost_d=int(split[0]))
    if not county or county not in held:
        return None, "not_your_county"
    works = fw.works_of(fw._county_blob(conn, county))
    if key in works["built"] and not key.startswith("ind:") and not work_sites.per_place(key):
        return None, "already_built"
    try:
        why = fw.needs_for(conn, state, county, key, lord_cid)
        if not why:
            where = work_sites.resolve(conn, state, county, key, lord_cid=lord_cid, slot=False)
            why = "" if where["ok"] else (where["reason"] or "no_site")
    except Exception as exc:
        print(f"[loans] needs {key} at {county} skipped: {exc}")
        why = "error"
    if why:
        return None, str(why)
    return spec, ""


def _service_load(state, title_id):
    """What the lord's live project loans already ask each month (the next instalment of each)."""
    load = 0
    for key in sorted(state["loans"]):
        rec = state["loans"][key]
        if rec.get("title_id") != title_id or not rec.get("for_work_key"):
            continue
        sch = state["loan_sched"].get(key) or {}
        n = int(rec.get("instalments") or PROJECT_INSTALMENTS)
        load += int(math.ceil(int(rec["principal"]) / float(n))) \
            + int(round(int(sch.get("amount") or 0) * float(rec["rate"])))
    return load


def _work_status(conn, key, county):
    """Where the work a loan was raised for stands: built | building | idle (never begun, or
    abandoned - the debt stands either way)."""
    try:
        from db import finance_works as fw
        works = fw.works_of(fw._county_blob(conn, county))
    except Exception:
        return "idle"
    if key in works["built"] and not key.startswith("ind:"):
        return "built"
    act = works.get("active")
    if act and act.get("key") == key:
        return "building"
    return "idle"


def _merchant_pool(conn):
    """{cid: {"gold", "name", "county"}} of the merchant souls who hold coin ({} when none)."""
    try:
        from db import econ as _econ
        from db import ruler_ai
        return ruler_ai._merchant_purses(conn, _econ.load(conn))
    except Exception as exc:
        print(f"[loans] merchant funds skipped: {exc}")
        return {}


def _lend_capacity(conn, kind, who, econ_st=None):
    """What this lender can truly put on the table: only coin that exists (coin-conservation
    2026-10-25 - the old off-screen banking that SET an Abbot's or Warden's purse up to the
    sum is gone). The Abbot holds his purse; the Market Warden his purse and what the
    merchants can spare (each keeps MERCHANT_KEEP_D); a neighbour lord his purse and
    NEIGHBOUR_LEND_SHARE of his treasury. A minted office-holder starts with nothing, so a
    house lends once repayments and gifts have filled its purse.

    THE ABBEY (comb f1, 10-25) lends from its county's CHURCH purse, the parish chest the folk's
    alms, the souls' gifts and the endowments all fill - never from the Abbot's own purse, which
    is empty by design - and keeps ABBEY_KEEP_D back."""
    if kind == "abbey":
        return max(0, int(purse.balance(conn, (purse.CHURCH, who.get("county_id") or ""), econ_st))
                   - ABBEY_KEEP_D)
    if kind in ("moneylender", "court"):
        # his OWN purse is the whole of it (no merchants beside him); he keeps a pound back
        return max(0, int(purse.total_wealth(conn, who["cid"])) - MONEYLENDER_KEEP_D)
    cap = int(purse.balance(conn, (purse.CHAR, who["cid"])))
    if kind == "burgess":
        cap += sum(max(0, int(m["gold"]) - MERCHANT_KEEP_D) for m in _merchant_pool(conn).values())
    elif kind == "neighbour" and who.get("title_id"):
        cap += int(NEIGHBOUR_LEND_SHARE * int(purse.balance(conn, (purse.TITLE, who["title_id"]))))
    return max(0, cap)


def _fund_lender(conn, kind, cid, title_id, county_id, need):
    """Bring `need` pence MORE into the lender's purse from coin that exists: the merchants'
    purses for a Warden, the neighbour's own treasury (up to NEIGHBOUR_LEND_SHARE of it) for a
    neighbour lord. Nothing is minted. -> pence moved."""
    if need <= 0:
        return 0
    if kind == "abbey":
        # take() lends an abbey's coin straight from the church purse to the treasury (no
        # stop in the Abbot's purse); nothing to bring in here, and nothing is minted.
        return 0
    if kind == "burgess":
        return _merchant_funds(conn, cid, need, county_id)
    if kind == "neighbour" and title_id:
        give = min(int(need), int(NEIGHBOUR_LEND_SHARE * int(purse.balance(conn, (purse.TITLE, title_id)))))
        if give > 0:
            return purse.transfer(conn, (purse.TITLE, title_id), (purse.CHAR, cid), give,
                                  "Coin set aside for a loan")
    return 0


def moneylenders(conn, need=0, near="", exclude=(), not_council_of=""):
    """The rich misers who would lend `need` pence at usury: [{cid, name, gold, county}], the
    borrower's own county first, then the richest (ties by id). A moneylender is a soul with greed at
    or over soul_spend.MISER_GREED whose purse holds MONEYLENDER_KEEP_D more than `need` (and at least
    a pound to lend); never clergy, never a trader (a merchant's purse is his trade's stake, lent
    through the Warden's pool already), never a titleholder (a lord lends as a neighbour), never the
    player, never an outlaw or one of `exclude`, never a councillor of `not_council_of` (the borrower: his
    own steward is not his usurer, nor his creditor at the moot; each entry carries "council_of" so a
    caller that reads the lenders once for many borrowers filters per borrower). ONE batched read of the MONEYLENDER_READ richest
    souls, then one for their temperaments, one for the titled among them and one for their counties
    (set differences in Python, Kuzu law 1). -> [] when nobody qualifies."""
    floor = MONEYLENDER_KEEP_D + max(MONEYLENDER_MIN_D, int(need))
    try:
        from db import strongbox
        boxes = strongbox.box_owners(conn)
        rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                           "AND coalesce(c.outlawed, false) = false AND NOT 'Player' IN c.roles "
                           "AND (coalesce(c.gold, 0) >= $f OR c.id IN $bx) "
                           "RETURN c.id, c.name, c.gold, c.roles, coalesce(c.home_id, ''), "
                           "coalesce(c.council_of, '') "
                           f"ORDER BY c.gold DESC, c.id LIMIT {int(MONEYLENDER_READ)}",
                     {"f": int(floor), "bx": sorted(boxes)})
        # a strongbox is lending coin too (cases C2b-2): wealth = purse + box
        rows = [(r[0], r[1], int(r[2] or 0) + boxes.get(r[0], 0)) + tuple(r[3:]) for r in rows]
        rows = [r for r in rows if r[2] >= floor]
        if not rows:
            return []
        from db import merchant_purse, soul_spend, temperament
        from db.schedule_model import CLERGY_ROLES
        skip = set(exclude or ())
        cands = []
        for cid, name, gold, roles, home, council in rows:
            rs = {str(r) for r in (roles or [])}
            if cid in skip or rs & CLERGY_ROLES or rs & set(merchant_purse.TRADER_ROLES):
                continue
            if not_council_of and council == not_council_of:
                continue                    # a councillor of the borrower: never his own lord's usurer
            cands.append((cid, name or "", int(gold), home or "", council or ""))
        if not cands:
            return []
        ids = [c[0] for c in cands]
        vals = temperament.values_for(conn, ids)
        titled = {r[0] for r in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE h.id IN $ids "
                  "RETURN DISTINCT h.id ORDER BY h.id", {"ids": ids})}
        cands = [c for c in cands if c[0] not in titled
                 and int((vals.get(c[0]) or {}).get("greed", 0)) >= soul_spend.MISER_GREED]
        if not cands:
            return []
        homes = sorted({c[3] for c in cands if c[3]})
        county_of = {}
        if homes:
            for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->"
                                       "(l:LocationNode) WHERE l.id IN $l RETURN l.id, co.id "
                                       "ORDER BY l.id, co.id", {"l": homes}):
                county_of.setdefault(loc, co)
            for (loc,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l "
                                      "RETURN l.id ORDER BY l.id", {"l": homes}):
                county_of[loc] = loc
    except Exception as exc:
        print(f"[loans] moneylenders unread: {exc}")
        return []
    out = [{"cid": c[0], "name": c[1], "gold": c[2], "county": county_of.get(c[3], ""), "council_of": c[4]}
           for c in cands]
    out.sort(key=lambda m: (m["county"] != near, -m["gold"], m["cid"]))
    return out


def _moneylender(conn, title, home_county, principal=0):
    """The one moneylender offered to a lord: the best of moneylenders() for his home county, or
    None. {cid, name, exists, county_id, place_id, title_id} like the other finders'."""
    got = moneylenders(conn, need=principal, near=home_county or "", exclude=(title.get("holder_cid"),),
                       not_council_of=title.get("holder_cid") or "")
    if not got:
        return None
    m = got[0]
    return {"cid": m["cid"], "name": m["name"], "exists": True, "county_id": m["county"],
            "place_id": ""}


def court_lenders(conn, lord="", need=0, near="", exclude=(), title_id="", borrower="", state=None):
    """The borrowing lord's own court who can lend `need` pence at the courtesy rate (M4 / D1):
    [{cid, name, gold, county, council_of, lord, role, kind, court}], the richest willing courtier
    first, ties by id. A court lender is a living councillor or named household earner of the
    borrowing lord (`council_of == lord`, an attendant via `serves_cid`, a herald / envoy /
    castellan, or a soul with a household role at his seat, as `wages_pay.read_book` finds them)
    whose own purse holds more than his keep (`MONEYLENDER_KEEP_D`) plus the sum lent (`need`).
    Any temperament qualifies (not only misers). NEVER the Steward himself (he keeps the accounts:
    his own steward is not his creditor). When `lord` is omitted, reads every ruler's court lenders
    in one batch, stamping each entry's employer on `council_of` and `lord`."""
    if isinstance(lord, (int, float)) and not isinstance(lord, bool):
        if isinstance(need, str) and need and not need.lstrip("-").isdigit():
            lord, need = need, int(lord)
        else:
            need, lord = int(lord), ""
    elif isinstance(lord, dict):
        title_id = title_id or str(lord.get("id") or "")
        lord = str(lord.get("holder_cid") or lord.get("holder") or "")
    if isinstance(need, str) and not need.lstrip("-").isdigit():
        if not lord:
            lord = need
        need = 0
    lord = str(lord or borrower or "").strip()
    if lord and not lord.startswith("ch_"):
        trow = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                          "WHERE coalesce(h.is_dead, false) = false RETURN h.id ORDER BY h.id LIMIT 1",
                    {"t": lord})
        if trow:
            title_id = title_id or lord
            lord = str(trow[0])
    floor = MONEYLENDER_KEEP_D + (int(need) if int(need or 0) > 0 else MONEYLENDER_MIN_D)
    try:
        try:
            from db import household_generator as _hg
            from db import knights as _kn
            _kn._ensure_home_col(conn)
            _hg._ensure_serves_column(conn)
        except Exception:
            pass
        if lord:
            holders = {lord}
        else:
            holders = {r[0] for r in _rows(
                conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                      "WHERE coalesce(h.is_dead, false) = false RETURN DISTINCT h.id ORDER BY h.id")}
        if not holders:
            return []
        fe = _fe()
        home_of = {}
        fort_to_holder = {}
        holder_county = {}
        county_to_holder = {}
        holder_titles = {}
        if title_id and lord:
            sf = fe._seat_fort(conn, title_id) or ""
            if sf:
                home_of.setdefault(sf, lord)
                fort_to_holder.setdefault(sf, lord)
        for hid, tid, tier, cap_id, cap_type in _rows(
            conn,
            "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
            "WHERE h.id IN $h RETURN h.id, t.id, t.tier, l.id, l.type ORDER BY h.id, t.id",
            {"h": sorted(holders)},
        ):
            holder_titles.setdefault(hid, []).append((tid, tier or ""))
            if cap_type == "Fortification" and cap_id:
                home_of.setdefault(cap_id, hid)
                fort_to_holder.setdefault(cap_id, hid)
            elif cap_type == "County" and cap_id:
                holder_county.setdefault(hid, cap_id)
                county_to_holder.setdefault(cap_id, hid)
        if county_to_holder:
            for co_id, fid in _rows(
                conn,
                "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) "
                "WHERE co.id IN $c RETURN co.id, f.id ORDER BY co.id, f.id",
                {"c": sorted(county_to_holder)},
            ):
                owner = county_to_holder[co_id]
                home_of.setdefault(fid, owner)
                fort_to_holder.setdefault(fid, owner)
        for hid in sorted(holders):
            if hid not in set(fort_to_holder.values()):
                for tid, _tier in holder_titles.get(hid, ()):
                    sf = fe._seat_fort(conn, tid) or ""
                    if sf:
                        home_of.setdefault(sf, hid)
                        fort_to_holder.setdefault(sf, hid)
                        break
                if hid not in set(fort_to_holder.values()):
                    try:
                        from db import household_roles as _hr
                        sf = _hr.fort_of(conn, hid) or ""
                        if sf:
                            home_of.setdefault(sf, hid)
                            fort_to_holder.setdefault(sf, hid)
                    except Exception:
                        pass
        if fort_to_holder:
            for fid, bid in _rows(
                conn,
                "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                "WHERE f.id IN $f AND b.type = 'Structure' RETURN f.id, b.id ORDER BY f.id, b.id",
                {"f": sorted(fort_to_holder)},
            ):
                home_of.setdefault(bid, fort_to_holder[fid])
        by_herald = {}
        try:
            from db import herald as _hd
            hmap = {l_: h_ for l_, h_ in _hd._map(conn).items() if l_ in holders and h_}
            living = _hd._living_with_role(conn, list(hmap.values()))
            by_herald = {h_: l_ for l_, h_ in hmap.items() if h_ in living}
        except Exception:
            pass
        by_envoy = {}
        try:
            from db import diplomacy as _dp
            dst = _dp.load_state(conn)
            for h_ in sorted(holders):
                for e_ in (_dp.envoys_of(conn, h_, st=dst) or []):
                    if e_.get("cid"):
                        by_envoy.setdefault(e_["cid"], h_)
        except Exception:
            pass
        stewards_of = {}
        try:
            from db import officer_missions as _om
            for h_ in sorted(holders):
                scid = _om.seat_holder(conn, h_, "steward")
                if scid:
                    stewards_of.setdefault(h_, set()).add(scid)
        except Exception:
            pass
        loc_fort_of = {}
        if fort_to_holder:
            for q_loc in (
                "MATCH (f:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE f.id IN $f AND coalesce(c.is_dead, false) = false AND coalesce(c.gold, 0) >= $fg "
                "RETURN f.id, c.id ORDER BY f.id, c.id",
                "MATCH (f:LocationNode)-[:CONTAINS*1..3]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                "WHERE f.id IN $f AND coalesce(c.is_dead, false) = false AND coalesce(c.gold, 0) >= $fg "
                "RETURN f.id, c.id ORDER BY f.id, c.id",
            ):
                for fid, cid_ in _rows(conn, q_loc, {"f": sorted(fort_to_holder), "fg": int(floor)}):
                    loc_fort_of.setdefault(cid_, fid)
        xids = set(by_herald) | set(by_envoy) | set(loc_fort_of)
        rows = _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.outlawed, false) = false AND NOT 'Player' IN c.roles "
            "AND coalesce(c.gold, 0) >= $f "
            "AND (c.home_id IN $homes OR coalesce(c.council_of, '') <> '' "
            "     OR coalesce(c.serves_cid, '') <> '' OR c.id IN $x) "
            "RETURN c.id, c.name, c.gold, c.roles, coalesce(c.home_id, ''), "
            "coalesce(c.council_of, ''), coalesce(c.serves_cid, '') "
            "ORDER BY c.gold DESC, c.id",
            {"f": int(floor), "homes": sorted(home_of), "x": sorted(xids)},
        )
        if not rows:
            return []
        from db.household_generator import role_key_of
        from db.wages_pay import title_of
        charge_home = {}
        ch_ids = sorted({r_[6] for r_ in rows if r_[6] and r_[6] not in holders})
        if ch_ids:
            for ch_, hm_ in _rows(
                conn,
                "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, coalesce(c.home_id, '') ORDER BY c.id",
                {"i": ch_ids},
            ):
                charge_home[ch_] = hm_
        row_ids = [r_[0] for r_ in rows]
        titled = {r_[0] for r_ in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) WHERE h.id IN $ids "
                  "RETURN DISTINCT h.id ORDER BY h.id", {"ids": row_ids})}
        skip = set(exclude or ())
        cands = []
        for cid, name, gold, roles, home, council_of, serves in rows:
            if cid in skip or cid in holders or cid in titled:
                continue
            rlist = [str(r) for r in (roles or [])]
            rlow = {r.strip().lower() for r in rlist}
            key = role_key_of(rlist)
            if key == "steward" or any("steward" in r for r in rlow):
                continue                    # the steward keeps the accounts: never his own lord's creditor
            eff_home = home if home in home_of else loc_fort_of.get(cid, "")
            employer = ""
            if cid in by_herald and by_herald[cid] in holders and by_herald[cid] != cid:
                employer = by_herald[cid]
            elif council_of in holders and council_of != cid:
                employer = council_of
            elif serves and serves != cid:
                if serves in holders:
                    employer = serves
                else:
                    ch_lord = home_of.get(charge_home.get(serves, ""), "")
                    if ch_lord in holders and ch_lord != cid:
                        employer = ch_lord
            elif eff_home in home_of and home_of[eff_home] in holders and home_of[eff_home] != cid:
                if not council_of and key and "abbot" not in rlow and "market warden" not in rlow:
                    employer = home_of[eff_home]
            elif cid in by_envoy and by_envoy[cid] in holders and by_envoy[cid] != cid:
                employer = by_envoy[cid]
            if not employer or cid in stewards_of.get(employer, ()):
                continue
            role_label = title_of(key, rlist) if key else (rlist[0] if rlist else "Courtier")
            cands.append((cid, name or "", int(gold), home or eff_home, employer, role_label))
        if not cands:
            return []
        homes = sorted({c[3] for c in cands if c[3]})
        county_of = {}
        if homes:
            for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->"
                                       "(l:LocationNode) WHERE l.id IN $l RETURN l.id, co.id "
                                       "ORDER BY l.id, co.id", {"l": homes}):
                county_of.setdefault(loc, co)
            for (loc,) in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l "
                                      "RETURN l.id ORDER BY l.id", {"l": homes}):
                county_of[loc] = loc
    except Exception as exc:
        print(f"[loans] court lenders unread: {exc}")
        return []
    no_credit = (state or {}).get("no_credit") or {} if isinstance(state, dict) else {}
    out = [{
        "cid": c[0], "name": c[1], "gold": c[2],
        "county": county_of.get(c[3]) or holder_county.get(c[4]) or (near if lord else ""),
        "council_of": c[4], "lord": c[4], "role": c[5],
        "kind": "court", "court": True,
    } for c in cands]
    out.sort(key=lambda m: (bool(no_credit.get(m["cid"])), -int(m["gold"]), m["cid"]))
    return out


def court_loan_need(conn, state=None, title=None, gold=None, reserve=None, net=None, household=None):
    """Whether a lord is under his reserve and owes wage arrears or cannot meet his month (M4):
    reuses `ruler_ai.reserve_of` and `npc_debt.arrears_owed`. Returns
    {needs, under_reserve, arrears_d, cannot_meet_month, gold_d, reserve_d, household_d, need_d}."""
    fe = _fe()
    if state is None:
        state = _defaults(fe._load_state(conn))
    else:
        _defaults(state)
    tid, holder, tier = "", "", "Count"
    if isinstance(title, dict):
        tid = str(title.get("id") or "")
        holder = str(title.get("holder_cid") or title.get("holder") or "")
        tier = str(title.get("tier") or "Count")
        if gold is None and "gold" in title:
            gold = int(title["gold"])
    elif isinstance(title, str) and title:
        if title.startswith("ch_"):
            holder = title
            r = _one(conn, "MATCH (h:Character {id: $h})-[:HOLDS_TITLE]->(t:TitleNode) "
                           "RETURN t.id, t.tier, coalesce(t.gold, 0) ORDER BY t.id LIMIT 1", {"h": holder})
            if r:
                tid, tier = str(r[0]), str(r[1] or "Count")
                if gold is None:
                    gold = int(r[2])
        else:
            tid = title
            r = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                           "RETURN h.id, t.tier, coalesce(t.gold, 0) ORDER BY h.id LIMIT 1", {"t": tid})
            if r:
                holder, tier = str(r[0]), str(r[1] or "Count")
                if gold is None:
                    gold = int(r[2])
    if gold is None:
        gold = int(purse.balance(conn, (purse.TITLE, tid))) if tid else 0
    if household is None:
        if isinstance(title, dict) and (title.get("_wages") or title.get("_lights")):
            household = int(title.get("_wages") or 0) + int(title.get("_lights") or 0)
        elif tid and (state.get("expenses_est") or {}).get(tid):
            household = int(state["expenses_est"][tid])
        else:
            # the static household quota for his tier (finance_engine's own estimate, never the live roster)
            household = int(fe._wage_quota(fm.HOUSEHOLD_TIER.get(tier, 2))[0])
    if reserve is None:
        # the ruler AI's own reserve rule (months of income by temper, never under the war chest)
        from db import ruler_ai as _ra
        from db import temperament as _temp
        vals = (_temp.values_for(conn, [holder]).get(holder) or {}) if holder else {}
        reserve = int(_ra.reserve_of(vals, int(household), int(net or 0),
                                     _ra.chest_goal_of(state, tid) if tid else 0))
    arrears = 0
    if holder:
        try:
            from db import npc_debt
            arrears = int(npc_debt.arrears_owed(state, holder))
        except Exception:
            arrears = sum(int(v or 0) for v in ((state.get("wages_owed") or {}).get(holder) or {}).values())
    under = int(gold) < int(reserve)
    cannot_meet = (net is not None and int(net) < 0) or int(gold) < int(household) \
        or (net is not None and int(gold) + int(net) < 0)
    needs = bool(under and (arrears > 0 or cannot_meet))
    need_d = max(
        int(arrears),
        max(0, -int(net or 0)),
        max(0, int(household) - int(gold)),
        min(max(0, int(reserve) - int(gold)), max(MIN_CEILING, int(household))),
    )
    return {
        "needs": needs, "under_reserve": under, "arrears_d": int(arrears),
        "cannot_meet_month": bool(cannot_meet), "gold_d": int(gold),
        "reserve_d": int(reserve), "household_d": int(household), "need_d": int(need_d),
    }


def _court(conn, title, home_county, principal=0, state=None, include_court=False):
    """The one court lender offered to a lord: the richest willing courtier of `court_lenders()`,
    ties broken by id, or None. Offered when explicitly requested (`include_court`), when the lord
    is under his reserve or owes wage arrears (`court_loan_need`), or when a courtier holds more
    than the world-gen landless-noble seed."""
    holder = title.get("holder_cid") or ""
    if not holder:
        return None
    got = court_lenders(conn, lord=holder, need=principal, near=home_county or "",
                        exclude=(holder,), title_id=title.get("id") or "", state=state)
    if not got:
        return None
    m = got[0]
    if not include_court and int(m["gold"]) <= fm.SEED_LANDLESS_NOBLE[1]:
        need_info = court_loan_need(conn, state=state, title=title)
        if not (need_info["under_reserve"] or need_info["needs"]):
            return None
    return {"cid": m["cid"], "name": m["name"], "exists": True,
            "county_id": m["county"] or (home_county or ""), "place_id": ""}


def pick_lender(conn, borrower="", need=0, near="", exclude=(), title_id="", state=None):
    """Pick a personal lender for `borrower` needing `need` pence: prefers the borrower's own
    `"court"` lender (at `MONTHLY_RATE["neighbour"]`, no usury, richest willing courtier first,
    ties by id) over a stranger `"moneylender"` when both can lend."""
    no_credit = (state or {}).get("no_credit") or {} if isinstance(state, dict) else {}
    if borrower:
        courtiers = [m for m in court_lenders(conn, lord=borrower, need=need, near=near,
                                              exclude=exclude, title_id=title_id, state=state)
                     if not no_credit.get(m["cid"])]
        if courtiers:
            m = dict(courtiers[0])
            m["rate"] = MONTHLY_RATE["court"]
            return m
    misers = [m for m in moneylenders(conn, need=need, near=near, exclude=exclude,
                                      not_council_of=borrower or "")
              if not no_credit.get(m["cid"])]
    if misers:
        m = dict(misers[0])
        m["kind"] = "moneylender"
        m["rate"] = MONTHLY_RATE["moneylender"]
        return m
    return None


def borrow_from_court(conn, pid, title_id="", principal_d=0, state=None, reserve=None,
                      net=None, household=None, for_work_key="", work_county="",
                      allow_moneylender=True, require_need=True):
    """Borrow for a lord from his own court (preferring `"court"` at `MONTHLY_RATE["neighbour"]`
    over `"moneylender"` when both can lend). When `require_need` is True, requires the lord to
    be under his reserve and owing wage arrears or unable to meet his month (`court_loan_need`).
    Coin moves through `purse.transfer` (`take`). Returns `{ok, reason, loan, kind, ...}`."""
    if pid and not str(pid).startswith("ch_"):
        trow = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                          "WHERE coalesce(h.is_dead, false) = false RETURN h.id ORDER BY h.id LIMIT 1",
                    {"t": str(pid)})
        if trow:
            title_id = title_id or str(pid)
            pid = str(trow[0])
    if not title_id and pid:
        trow = _one(conn, "MATCH (h:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                          "RETURN t.id ORDER BY t.id LIMIT 1", {"p": str(pid)})
        if trow:
            title_id = str(trow[0])
    title = _held_title(conn, pid, title_id) if (pid and title_id) else None
    if not title:
        return {"ok": False, "reason": "that seal is not yours"}
    fe = _fe()
    st = _defaults(fe._load_state(conn)) if state is None else _defaults(state)
    need_info = court_loan_need(conn, st, title, reserve=reserve, net=net, household=household)
    if require_need and not need_info["under_reserve"]:
        return {"ok": False, "reason": "not under reserve", "need": need_info}
    if require_need and not need_info["needs"] and int(principal_d or 0) <= 0:
        return {"ok": False, "reason": "month is met and no arrears owed", "need": need_info}
    for_work = {"key": str(for_work_key), "county": str(work_county or "")} if for_work_key else None
    kinds = ("court", "moneylender") if allow_moneylender else ("court",)
    last_err = {"ok": False, "reason": "no one of that kind will lend"}
    for kind in kinds:
        terms = offer(conn, st, title, kind, for_work=for_work)
        if not terms or terms.get("refuses") or int(terms.get("principal_max") or 0) <= 0:
            continue
        ask = int(principal_d) if int(principal_d or 0) > 0 \
            else min(max(MIN_CEILING, int(need_info["need_d"] or MIN_CEILING)), int(terms["principal_max"]))
        if ask > int(terms["principal_max"]):
            last_err = {"ok": False, "reason": "beyond what they will lend",
                        "ceiling_d": int(terms["principal_max"])}
            continue
        res = take(conn, pid, title_id, kind, ask, for_work_key=for_work_key, work_county=work_county,
                   state=st if state is not None else None)
        if res.get("ok"):
            if state is not None:
                state.update(_defaults(fe._load_state(conn)))
            res["kind"] = kind
            return res
        last_err = res
    return last_err


def record_usury(conn, lender, borrower, principal, key, minute=None, fort_id=""):
    """The USURY deed of a moneylender's loan: the lender is the actor and the borrower knows it
    (the player too, who is the party to his own debt). Deed id keyed on the loan, so a replayed loan
    records once (check-before-create). A loan of USURY_GRAVE_D or more is stamped severity
    USURY_GRAVE_SEVERITY: grave enough that soul_spend's penance reads it (sev >= 6) and the lender
    may vow a pilgrimage for it. No crime key (usury is the church's sin, no court's doom: life_deeds
    mints a kind with crime_key ''). -> the deed id, or None."""
    try:
        from db import deeds, life_deeds
        if minute is None:
            minute = deeds._now(conn)
        did = life_deeds.mint(
            conn, "usury", lender, minute=int(minute),
            deed_id=f"deed_usury_{zlib.crc32(str(key).encode()) & 0xffffffff:08x}",
            roles={borrower: "victim"}, parties=[lender], knowers=[borrower],
            fort_id=fort_id or "", facts=[f"pence:{int(principal)}"],
            allow_player=(borrower,))
        if did and int(principal) >= USURY_GRAVE_D:
            conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = $s",
                         {"d": did, "s": USURY_GRAVE_SEVERITY})
        return did
    except Exception as exc:
        print(f"[loans] usury deed skipped: {exc}")
        return None


def usury_for_loans(conn, loans, d_ord, merchant_ids=(), court_ids=()):
    """After the month's commit: the usury deeds of the NPC rulers' project loans (ruler_ai's
    res["loans"]: [{top, county, key, principal, lender, ...}]) that a MONEYLENDER made. A lender who
    is on the merchant roster (`merchant_ids`, econ_st["merchants"] flattened) or in the borrower's
    own court (`court_ids`, or kind=='court') lent without usury and commits no usury deed; anyone
    else is a moneylender (ruler_ai._pick_lender takes only misers). The borrower is the holder of
    the ruler's top title. ONE read of the holders. -> deeds recorded."""
    skip_ids = set(merchant_ids or ()) | set(court_ids or ())
    mine = [l for l in (loans or [])
            if l.get("lender") and l["lender"] not in skip_ids
            and l.get("kind") != "court" and not l.get("court")]
    if not mine:
        return 0
    try:
        holders = {tid: cid for tid, cid in _rows(
            conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.id IN $ids "
                  "RETURN t.id, h.id ORDER BY t.id, h.id", {"ids": sorted({l["top"] for l in mine})})}
    except Exception as exc:
        print(f"[loans] usury holders unread: {exc}")
        return 0
    court_by_holder = {}
    n = 0
    minute = int(d_ord) * 1440 + 9 * 60
    for ln in sorted(mine, key=lambda x: (str(x["top"]), str(x["lender"]))):
        borrower = holders.get(ln["top"])
        if not borrower:
            continue
        if borrower not in court_by_holder:
            court_by_holder[borrower] = {m["cid"] for m in court_lenders(conn, lord=borrower, need=1)}
        if ln["lender"] in court_by_holder[borrower]:
            continue
        if record_usury(conn, ln["lender"], borrower, int(ln["principal"]),
                        f"npc|{ln['top']}|{ln['lender']}|{int(d_ord)}", minute=minute):
            n += 1
    return n


def _merchant_funds(conn, cid, need, county_id):
    """Move up to `need` pence from the merchants' purses into soul `cid`'s (those of
    `county_id` first, then the richest elsewhere; each keeps MERCHANT_KEEP_D). Real coin
    through the purse door - nothing is minted. -> pence moved."""
    purses = _merchant_pool(conn)
    if not purses:
        return 0
    order = sorted(purses.items(),
                   key=lambda kv: (kv[1]["county"] != county_id, -int(kv[1]["gold"]), kv[0]))
    left, moved = int(need), 0
    for mid, m in order:
        give = min(left, int(m["gold"]) - MERCHANT_KEEP_D)
        if give <= 0:
            continue
        got = purse.transfer(conn, (purse.CHAR, mid), (purse.CHAR, cid), give,
                             "A loan funded by the merchants")
        left -= got
        moved += got
        if left <= 0:
            break
    return moved


# ---------------------------------------------------------------------------
# Creditors, offers, taking and repaying
# ---------------------------------------------------------------------------

def creditors_for(conn, state, title, mint=True, for_work=None, econ_st=None, include_court=False):
    """Who will lend to this title, and how much: [{kind, cid, name, lender_name, ceiling_d,
    rate, terms_text, term_days, instalments, monthly_service_d, for_work_key, ...}]. An
    unmanned abbey or market is staffed (mint=True, the default - an action); the book's read
    passes mint=False and gets the name the soul WOULD have, `exists` False.

    for_work = {"key": a finance_works key, "county": the work's county (default: the seat
    county), "paid_by": optional, the town walls' payer (P10: the cost is then the lord's own
    part)} offers PROJECT terms (scarcity v2.7 / F15): the ceiling is min(the work's cost,
    PROJECT_CEILING_MONTHS of that county's coin render) and no more than the lord's monthly
    coin can bear beside the project loans he already has (PROJECT_SERVICE_CAP); a
    PROJECT_TERM_D term billed in PROJECT_INSTALMENTS monthly instalments at PROJECT_QUARTER_BPS
    a quarter. A work that cannot be raised there leaves the ordinary offers and a `work_error`
    on every row. `econ_st` (optional) is the econ state a caller already holds: the abbey's
    capacity is its county's church purse, which lives there."""
    _defaults(state)
    home = _home_county(conn, title)
    if not home:
        return []
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    if hasattr(today, "date"):
        today = today.date()
    month_coin, demesne, per_county = _month_coin(conn, state, title, home, today)
    today_ord = today.toordinal()
    proj, work_error = None, ""
    if for_work and for_work.get("key"):
        wcounty = for_work.get("county") or home
        borrower = (title or {}).get("holder_cid") or (title or {}).get("holder")
        spec, work_error = _check_work(conn, state, for_work["key"], wcounty, set(per_county),
                                       lord_cid=borrower, paid_by=for_work.get("paid_by") or "lord")
        if spec:
            ccoin = max(MIN_CEILING, int(per_county.get(wcounty) or month_coin))
            room = int(PROJECT_SERVICE_CAP * month_coin) - _service_load(state, title["id"])
            proj = {"key": for_work["key"], "name": spec["name"], "county": wcounty,
                    "cost_d": int(spec["cost_d"]), "county_coin": ccoin, "room_d": max(0, room)}
    found = [("abbey", _abbey(conn, home, mint)),
             ("burgess", _burgess(conn, demesne, home, mint)),
             ("neighbour", _neighbour(conn, title, home)),
             ("court", _court(conn, title, home, state=state, include_court=include_court)),
             ("moneylender", _moneylender(conn, title, home))]
    out = []
    for kind, who in found:
        if not who:
            continue
        ceiling = CEILING_MONTHS[kind] * month_coin
        rate, gift, terms_text = MONTHLY_RATE[kind], GIFT_RATE if kind == "abbey" else 0.0, TERMS_TEXT[kind]
        term_days = next_quarter_day(today_ord) - today_ord
        inst = INSTALMENTS
        extra = {"for_work_key": "", "work_name": "", "work_county": "", "work_cost_d": 0,
                 "work_error": work_error}
        if proj:
            eff_c = _steward_eff(conn, state, title)
            rate, gift, inst, term_days = project_rate_m(kind, eff_c), 0.0, PROJECT_INSTALMENTS, PROJECT_TERM_D
            by_service = int(proj["room_d"] / (1.0 / PROJECT_INSTALMENTS + rate))
            ceiling = max(0, min(proj["cost_d"], PROJECT_CEILING_MONTHS * proj["county_coin"],
                                 by_service))
            q_pct = rate * 3.0 * 100.0
            cut = (" (cut for your steward's good books)" if eff_c > 8 else "")
            terms_text = (f"{q_pct:.3g} in the hundred each quarter{cut}, "
                          f"repaid in {PROJECT_INSTALMENTS} monthly instalments over a year, for "
                          f"the {proj['name']} - and the debt stands whether or not it is raised.")
            extra = {"for_work_key": proj["key"], "work_name": proj["name"],
                     "work_county": proj["county"], "work_cost_d": proj["cost_d"],
                     "work_error": ""}
        # A lender lends only what he holds (coin-conservation 2026-10-25).
        capacity = _lend_capacity(conn, kind, who, econ_st)
        lender_short = capacity < ceiling
        ceiling = min(ceiling, capacity)
        first = int(math.ceil(ceiling / float(inst))) + int(round(ceiling * rate))
        out.append({
            "kind": kind, "cid": who["cid"], "name": who["name"], "lender_name": who["name"],
            "exists": bool(who.get("exists")),
            "ceiling_d": ceiling,
            "capacity_d": capacity, "lender_short": bool(lender_short),
            "rate": rate, "terms_text": terms_text,
            "gift_rate": gift,
            "term_days": int(term_days), "instalments": int(inst),
            "monthly_service_d": first,
            "refuses": bool(state["no_credit"].get(who["cid"])),
            "place_id": who.get("place_id") or "",
            "title_id": who.get("title_id") or "",
            "county_id": who.get("county_id") or "",
            **extra,
        })
    return out


def offer(conn, state, title, kind, for_work=None, econ_st=None):
    """The terms on the table, frozen when the lord takes them: {principal_max,
    monthly_rate, gift_rate, day_due, gage_county, creditor_cid, ...} or None
    when that creditor is not to be had. `for_work`, `econ_st` as creditors_for."""
    for c in creditors_for(conn, state, title, for_work=for_work, econ_st=econ_st,
                           include_court=(kind == "court")):
        if c["kind"] == kind:
            today = _today(conn)
            return {
                "kind": kind, "creditor_cid": c["cid"], "creditor_name": c["name"],
                "principal_max": c["ceiling_d"], "monthly_rate": c["rate"],
                "lender_short": c["lender_short"],
                "gift_rate": c["gift_rate"],
                "day_due": (today + PROJECT_TERM_D if c["for_work_key"]
                            else next_quarter_day(today)),
                "instalments": c["instalments"],
                "for_work_key": c["for_work_key"], "work_county": c["work_county"],
                "work_name": c["work_name"], "work_error": c["work_error"],
                "gage_county": _home_county(conn, title),
                "refuses": c["refuses"], "terms_text": c["terms_text"],
                "place_id": c["place_id"], "title_id_of_creditor": c["title_id"],
                "creditor_county": c["county_id"],
            }
    return None


def _held_title(conn, pid, title_id):
    row = _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                     "(t:TitleNode {id: $t}) RETURN t.id, t.tier, "
                     "coalesce(t.gold, 0)", {"p": pid, "t": title_id})
    return {"id": row[0], "tier": row[1], "gold": int(row[2]),
            "holder_cid": pid} if row else None


def _edge_amount(conn, debtor, creditor, key):
    r = _one(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                   "WHERE r.case_id = $k RETURN r.pence", {"a": debtor, "b": creditor, "k": key})
    return int(r[0]) if r else None


def take(conn, pid, title_id, kind, principal_d, for_work_key="", work_county="",
         state=None, lender=None, ceiling_d=None, day_ord=None, in_person=None, work_paid_by=""):
    """The lord borrows. One loan per creditor kind, up to the ceiling; the coin
    moves creditor -> treasury through the purse door (a LedgerNode line); the
    terms freeze in finance_state. Returns {ok, reason, loan}.

    for_work_key (scarcity v2.7 / F15) asks for a PROJECT loan: raised for that work at
    `work_county` (default the seat county), secured on it, a year's term in monthly
    instalments. The loan is tied to the work, never cancelled by it: abandoning the work
    leaves the debt standing (the Debts view says where the work stands). One loan may be
    raised for a work at a time. `work_paid_by` (P10, the town walls): the loan is capped at the
    lord's own part of a shared wall, and refused for one the burgesses pay. The Warden's coin is the Warden's: a burgess project loan
    is paid from his purse, the shortfall made up from the merchants' purses (real coin);
    only what no merchant can spare is the old off-screen banking below.

    `state` (optional): the finance state a pass already holds - the loan is struck in IT (and it is
    saved), so the pass's own later save cannot clobber the loan (ruler_ai.court_loans, M4 NPC wiring);
    `day_ord` the simulated day (a catch-up must not read the clock).
    `lender` + `ceiling_d` (kind "court" only): a court lender the caller already read in its one batch
    (a `court_lenders` row) and the most it may lend; the terms are built from them, with no offer()
    walk of every creditor kind per ruler.
    `in_person` (kind "burgess" or "moneylender" only; db/loan_in_person.py): THIS soul, whom the lord
    is asking face to face in a talk, is the creditor - {lender: {cid, name, county, place_id},
    rate: the monthly rate frozen into the loan (set from the lender's regard of the lord),
    ceiling_d: the most he will lend}. The terms are built from them instead of the office's
    nearest-holder offer(); everything after (the lender's purse and funding, the OWES_DEBT edge, the
    frozen terms, the usury deed) is the same code, so the loan lives in the same Debts ledger."""
    if kind not in KINDS:
        return {"ok": False, "reason": "no such creditor"}
    title = _held_title(conn, pid, title_id)
    if not title:
        return {"ok": False, "reason": "that seal is not yours"}
    try:
        principal = int(principal_d)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "no such sum"}
    if principal <= 0:
        return {"ok": False, "reason": "no such sum"}
    fe = _fe()
    state = _defaults(fe._load_state(conn)) if state is None else _defaults(state)
    for_work = None
    if for_work_key:
        for_work = {"key": str(for_work_key), "county": str(work_county or ""),
                    "paid_by": str(work_paid_by or "lord")}
    econ_st = None
    if kind == "abbey":
        # the abbey's coin is the county's church purse (comb f1): the econ state this action
        # loads, changes and saves itself - no finance pass is running around an action
        from db import econ as _econ
        econ_st = _econ.load(conn)
    if kind == "court" and lender and not for_work_key:
        cap = max(0, int(purse.total_wealth(conn, lender["cid"])) - MONEYLENDER_KEEP_D)
        terms = {"kind": "court", "creditor_cid": lender["cid"], "creditor_name": lender["name"],
                 "principal_max": min(cap, int(ceiling_d) if ceiling_d is not None else cap),
                 "monthly_rate": MONTHLY_RATE["court"], "lender_short": False, "gift_rate": 0.0,
                 "day_due": next_quarter_day(int(day_ord) if day_ord else _today(conn)),
                 "instalments": INSTALMENTS,
                 "for_work_key": "", "work_county": "", "work_name": "", "work_error": "",
                 "gage_county": _home_county(conn, title), "refuses": False, "terms_text": TERMS_TEXT["court"],
                 "place_id": "", "title_id_of_creditor": "",
                 "creditor_county": lender.get("county") or ""}
    elif in_person and kind in ("burgess", "moneylender") and not for_work_key:
        who = in_person["lender"]
        cap = _lend_capacity(conn, kind, {"cid": who["cid"], "county_id": who.get("county") or ""})
        terms = {"kind": kind, "creditor_cid": who["cid"], "creditor_name": who["name"],
                 "principal_max": min(cap, int(in_person.get("ceiling_d", cap))),
                 "monthly_rate": float(in_person.get("rate", MONTHLY_RATE[kind])),
                 "lender_short": False, "gift_rate": 0.0,
                 "day_due": next_quarter_day(int(day_ord) if day_ord else _today(conn)),
                 "instalments": INSTALMENTS,
                 "for_work_key": "", "work_county": "", "work_name": "", "work_error": "",
                 "gage_county": _home_county(conn, title), "refuses": False,
                 "terms_text": TERMS_TEXT[kind],
                 "place_id": who.get("place_id") or "", "title_id_of_creditor": "",
                 "creditor_county": who.get("county") or ""}
    else:
        terms = offer(conn, state, title, kind, for_work=for_work, econ_st=econ_st)
    if not terms:
        return {"ok": False, "reason": "no one of that kind will lend"}
    if for_work_key:
        if terms["work_error"]:
            return {"ok": False, "reason": "that work cannot be raised: " + terms["work_error"],
                    "work_error": terms["work_error"]}
        for rec in state["loans"].values():
            if rec.get("for_work_key") == terms["for_work_key"] \
                    and rec.get("work_county") == terms["work_county"] \
                    and rec["title_id"] == title_id:
                return {"ok": False, "reason": "that work is already financed"}
        if terms["principal_max"] <= 0 and not terms.get("lender_short"):
            return {"ok": False, "reason": "your accounts could bear no further instalment",
                    "ceiling_d": 0}
    cid = terms["creditor_cid"]
    if state["no_credit"].get(cid):
        return {"ok": False, "reason": f"{terms['creditor_name']} will lend no more"}
    if terms["principal_max"] <= 0 and terms.get("lender_short"):
        return {"ok": False, "ceiling_d": 0,
                "reason": f"{terms['creditor_name']} has no coin to lend just now"}
    if principal > terms["principal_max"]:
        return {"ok": False, "reason": "beyond what they will lend",
                "ceiling_d": terms["principal_max"]}
    for rec in state["loans"].values():
        if rec["title_id"] == title_id and rec["kind"] == kind:
            return {"ok": False, "reason": "that loan is not yet repaid"}
    today = int(day_ord) if day_ord else _today(conn)
    key = loan_key(pid, cid, today)
    if _edge_amount(conn, pid, cid, key) is not None:
        return {"ok": False, "reason": "that loan is already struck today"}
    # A lender lends only what he holds (coin-conservation 2026-10-25; this replaces the old
    # off-screen banking that SET his purse up to the sum from nothing). What his own purse
    # lacks is brought in from coin that exists - the merchants for a Warden (a PROJECT loan
    # or an ordinary one), a neighbour lord's own treasury - and if it still falls short the
    # loan is refused and nothing has been minted or struck.
    if kind == "abbey":
        # the house lends its parish chest's coin above ABBEY_KEEP_D, straight to the treasury
        church_county = terms.get("creditor_county") or ""
        room = int(purse.balance(conn, (purse.CHURCH, church_county), econ_st)) - ABBEY_KEEP_D
        if room < principal:
            return {"ok": False, "ceiling_d": max(0, room),
                    "reason": f"{terms['creditor_name']} has not the coin to lend that sum"}
    else:
        if kind in ("moneylender", "court"):
            # his own purse, less the pound he keeps back: nothing is brought in for him
            room = int(purse.total_wealth(conn, cid)) - MONEYLENDER_KEEP_D
            if room < principal:
                return {"ok": False, "ceiling_d": max(0, room),
                        "reason": f"{terms['creditor_name']} has not the coin to lend that sum"}
            purse.ensure_in_purse(conn, cid, principal)     # the loan is paid from his purse: bring box coin up
        short = principal - purse.balance(conn, (purse.CHAR, cid))
        if short > 0:
            _fund_lender(conn, kind, cid, terms.get("title_id_of_creditor") or "",
                         terms.get("creditor_county") or "", short)
        if purse.balance(conn, (purse.CHAR, cid)) < principal:
            return {"ok": False, "ceiling_d": 0,
                    "reason": f"{terms['creditor_name']} has not the coin to lend that sum"}
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OWES_DEBT {pence: $p, case_id: $k, kind: $kind, "
                 "opened_day: $d}]->(b)",
                 {"a": pid, "b": cid, "p": principal, "k": key,
                  "kind": f"loan:{kind}", "d": today})
    # No ledger key: the edge above is the replay guard (a loan of the same key
    # cannot be struck twice), and a lord may clear a loan and borrow again in
    # one day, which a caller-chosen ledger id would refuse.
    if kind == "abbey":
        moved = purse.transfer(conn, (purse.CHURCH, church_county), (purse.TITLE, title_id),
                               principal, f"A loan from {terms['creditor_name']}", econ_st=econ_st)
        if moved == principal:
            _econ.save(conn, econ_st)
    else:
        moved = purse.transfer(conn, (purse.CHAR, cid), (purse.TITLE, title_id),
                               principal, f"A loan from {terms['creditor_name']}",
                               day_ord=(int(day_ord) if day_ord else None))
    if moved != principal:
        conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                     "WHERE r.case_id = $k DELETE r", {"a": pid, "b": cid, "k": key})
        return {"ok": False, "reason": "the coin could not be counted out"}
    gift = int(round(principal * terms["gift_rate"]))
    rec = {"debtor": pid, "creditor_cid": cid, "creditor_name": terms["creditor_name"],
           "kind": kind, "title_id": title_id, "principal": principal,
           "rate": terms["monthly_rate"], "day_due": terms["day_due"],
           "gift_d": gift, "gift_added": False, "gage_county": terms["gage_county"],
           "office": {"place_id": terms["place_id"],
                      "title_id": terms["title_id_of_creditor"]}}
    if kind == "abbey":
        rec["church_county"] = church_county       # repayments and the gift go back to its parish chest
    if for_work_key:
        rec.update(for_work_key=terms["for_work_key"], work_county=terms["work_county"],
                   work_name=terms["work_name"], instalments=int(terms["instalments"]))
    state["loans"][key] = rec
    state["loan_sched"][key] = {"n": 0, "amount": principal, "month": ""}
    state["gage"][key] = {"county_id": terms["gage_county"], "creditor_cid": cid,
                          "kind": kind, "active": False}
    if kind == "neighbour":
        state["favours"][title_id] = {"to": cid, "kind": "muster",
                                      "until_day": terms["day_due"]}
    fe._save_state(conn, state)
    if kind == "moneylender":
        # the usury is recorded once the loan stands: the lender is the actor, the lord knows it
        record_usury(conn, cid, pid, principal, key, fort_id=fe._seat_fort(conn, title_id) or "")
    return {"ok": True, "reason": "", "loan": {"key": key, **rec}}


def repay(conn, pid, title_id, loan_key_, pence, state=None):
    """Pay down a loan from the treasury, any time, any part. The abbey's gift is
    added to what is owed the first time the balance would reach nothing, and is
    itself repaid the same way. Returns {ok, reason, paid, owed_d, cleared}.
    `state` (optional): the finance state a pass already holds (ruler_ai.court_repay) - the
    payment is struck in IT and it is saved, so the pass's own later save cannot undo it."""
    title = _held_title(conn, pid, title_id)
    if not title:
        return {"ok": False, "reason": "that seal is not yours"}
    fe = _fe()
    state = _defaults(fe._load_state(conn)) if state is None else _defaults(state)
    rec = state["loans"].get(loan_key_)
    sch = state["loan_sched"].get(loan_key_)
    if not rec or not sch or rec["title_id"] != title_id:
        return {"ok": False, "reason": "no such loan"}
    owed = _edge_amount(conn, pid, rec["creditor_cid"], loan_key_)
    if owed is None or owed <= 0:
        return {"ok": False, "reason": "no such loan"}
    try:
        pay = min(int(pence), owed)
    except (TypeError, ValueError):
        return {"ok": False, "reason": "no such sum"}
    if pay <= 0:
        return {"ok": False, "reason": "no such sum"}
    econ_st, church = None, ""
    if rec.get("kind") == "abbey":
        # an abbey's repayment (and its tenth) goes back to the county's church purse, where
        # it was lent from (comb f1); the econ state is this action's own to load and save
        from db import econ as _econ
        econ_st = _econ.load(conn)
        church = _church_of(rec, econ_st)
    moved = purse.transfer(conn, (purse.TITLE, title_id),
                           (purse.CHURCH, church) if church else (purse.CHAR, rec["creditor_cid"]),
                           pay, f"Repaid to {rec['creditor_name']}", econ_st=econ_st)
    if not moved:
        return {"ok": False, "reason": "the treasury cannot cover it"}
    if church:
        _econ.save(conn, econ_st)
    sch["amount"] = owed
    stmts, cleared, gift = _reduce(state, loan_key_, moved)
    for q, p in stmts:
        conn.execute(q, p)
    fe._save_state(conn, state)
    left = _edge_amount(conn, pid, rec["creditor_cid"], loan_key_) if not cleared else 0
    return {"ok": True, "reason": "", "paid": moved, "owed_d": left or 0,
            "cleared": cleared, "gift_d": gift}


def loan_standing(conn, state, key, debtor=""):
    """The live reading of one loan: {rec, owed_d, pressed} when it stands (a record in the state,
    an OWES_DEBT edge with pence owing, and - when `debtor` is given - it is that soul's), else
    None. Read only; the edge is the balance, the state the terms."""
    rec = (state.get("loans") or {}).get(key)
    if not rec or (debtor and rec.get("debtor") != debtor):
        return None
    owed = _edge_amount(conn, rec["debtor"], rec["creditor_cid"], key)
    if owed is None or owed <= 0:
        return None
    return {"rec": rec, "owed_d": int(owed), "pressed": key in (state.get("loan_pressed") or {})}


def forgive(conn, state, key, amount_d, *, why=""):
    """The creditor's side lets `amount_d` pence of a loan go (P9, debt for a liberty): the balance
    on the OWES_DEBT edge and its twin in finance_state fall by that much (the same statements
    `_reduce` runs for a payment), and at nothing the edge goes and the loan is forgotten
    (`_forget`: loans, loan_sched, gage, loan_missed, loan_letter, loan_pressed; a neighbour's
    favour and casus; the creditor's no_credit, only when no other loan of his stands pressed).
    NO COIN MOVES HERE: the caller pays the creditor (town_liberties' gather goes into his purse, as
    `repay` does), so what the lord is let off the creditor has been paid. No abbey gift is added
    (a gift is owed on a payment, not on a pardon). Like `repay`, the change is struck in `state`
    and saved. -> {ok, reason, forgiven, owed_d (left), cleared}."""
    _defaults(state)
    live = loan_standing(conn, state, key)
    if not live:
        return {"ok": False, "reason": "no such loan", "forgiven": 0, "owed_d": 0, "cleared": False}
    try:
        cut = min(int(amount_d), live["owed_d"])
    except (TypeError, ValueError):
        cut = 0
    if cut <= 0:
        return {"ok": False, "reason": "no such sum", "forgiven": 0, "owed_d": live["owed_d"],
                "cleared": False}
    rec = live["rec"]
    a, b = rec["debtor"], rec["creditor_cid"]
    today = _today(conn)
    left = live["owed_d"] - cut
    if left > 0:
        sch = state["loan_sched"].setdefault(key, {"n": 0, "amount": live["owed_d"], "month": ""})
        sch["amount"] = max(0, int(sch.get("amount") or live["owed_d"]) - cut)
        conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                     "WHERE r.case_id = $k SET r.pence = r.pence - $p",
                     {"a": a, "b": b, "k": key, "p": cut})
        _tiding(state, today, f"{rec['creditor_name']} lets {fm.fmt_lsd(cut)} of the loan go"
                              + (f": {why}." if why else "."))
        fe = _fe()
        fe._save_state(conn, state)
        return {"ok": True, "reason": "", "forgiven": cut, "owed_d": left, "cleared": False}
    was_pressed = key in state["loan_pressed"]
    conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                 "WHERE r.case_id = $k DELETE r", {"a": a, "b": b, "k": key})
    _forget(state, key)
    if rec.get("kind") == "neighbour":
        fav = state["favours"].get(rec["title_id"])
        if fav and fav.get("to") == b:
            state["favours"].pop(rec["title_id"], None)
        if state["casus"].get(rec["title_id"]) == "debt" and not any(
                r2.get("title_id") == rec["title_id"] and r2.get("kind") == "neighbour"
                for r2 in state["loans"].values()):
            state["casus"].pop(rec["title_id"], None)
    if was_pressed and not any(r2.get("creditor_cid") == b and k2 in state["loan_pressed"]
                               for k2, r2 in state["loans"].items()):
        state["no_credit"].pop(b, None)
    _tiding(state, today, f"The loan from {rec['creditor_name']} is cleared"
                          + (f": {why}." if why else "."))
    _fe()._save_state(conn, state)
    return {"ok": True, "reason": "", "forgiven": cut, "owed_d": 0, "cleared": True}


def _church_of(rec, econ_st=None):
    """The county whose church purse an abbey loan is repaid into ('' for any other kind, or
    when the econ state in hand has no such county - then the Abbot's own purse is paid, as
    it was before the abbey lent from the parish chest). With no `econ_st` the county is
    returned unchecked and the CALLER must apply the credit (settle -> `church_credit`)."""
    if rec.get("kind") != "abbey":
        return ""
    county = str(rec.get("church_county") or rec.get("gage_county") or "")
    if county and econ_st is not None \
            and not isinstance((econ_st.get("counties") or {}).get(county), dict):
        return ""
    return county


def _forget(state, key):
    for k in ("loans", "loan_sched", "gage", "loan_missed", "loan_letter", "loan_pressed"):
        state.get(k, {}).pop(key, None)


def _reduce(state, key, paid):
    """Apply a payment to the loan's balance (both the edge, as statements, and
    its in-memory twin). At nothing: the abbey's gift becomes the balance once;
    otherwise the edge goes and the loan is forgotten. -> (stmts, cleared, gift)."""
    rec, sch = state["loans"][key], state["loan_sched"][key]
    a, b = rec["debtor"], rec["creditor_cid"]
    sch["amount"] = max(0, int(sch["amount"]) - int(paid))
    stmts = [("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
              "WHERE r.case_id = $k SET r.pence = r.pence - $p",
              {"a": a, "b": b, "k": key, "p": int(paid)})]
    if sch["amount"] > 0:
        return stmts, False, 0
    gift = int(rec.get("gift_d") or 0)
    if gift > 0 and not rec.get("gift_added"):
        rec["gift_added"] = True
        sch["amount"] = gift
        sch["n"] = INSTALMENTS       # the gift is due whole, at the next account
        stmts.append(("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                      "WHERE r.case_id = $k SET r.pence = r.pence + $g",
                      {"a": a, "b": b, "k": key, "g": gift}))
        return stmts, False, gift
    stmts.append(("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                  "WHERE r.case_id = $k DELETE r", {"a": a, "b": b, "k": key}))
    _forget(state, key)
    return stmts, True, 0


# ---------------------------------------------------------------------------
# The monthly beat
# ---------------------------------------------------------------------------

def _loan_edges(conn, debtor):
    """The lord's OWES_DEBT edges, loans and judgments both:
    [(creditor id, creditor name, pence, case_id, kind, opened_day)]."""
    return [tuple(r) for r in _rows(
        conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character) "
              "RETURN b.id, b.name, r.pence, r.case_id, r.kind, r.opened_day "
              "ORDER BY r.case_id", {"a": debtor})]


def _plan(rec, sch, day_ord):
    """This account's arithmetic, pure: (interest, balance after interest, accounts
    struck, the instalment due). A third of the principal falls due at each of the
    first three accounts; from the quarter day the whole balance does."""
    amount = int(sch["amount"])
    interest = int(round(amount * float(rec["rate"]))) if amount > 0 else 0
    amt = amount + interest
    inst = int(rec.get("instalments") or INSTALMENTS)       # 12 for a project loan, else 3
    n = min(inst, int(sch.get("n") or 0) + 1)
    undue = max(0, int(rec["principal"]) - math.ceil(int(rec["principal"]) * n / inst))
    due = amt if day_ord >= int(rec["day_due"]) else max(0, amt - undue)
    return interest, amt, n, min(due, amt)


def month_step(conn, state, title, ctx):
    """Waterfall step "debt": accrue interest, schedule the instalment, WANT the
    charge. The orchestrator clamps it and reports back through `settle`."""
    _defaults(state)
    out = _empty()
    holder = title.get("holder_cid")
    if not holder:
        return out
    day_ord = int(ctx["day_ord"])
    mkey = f"{int(ctx['year']):04d}-{int(ctx['month']):02d}"
    live = {r[3]: r for r in _loan_edges(conn, holder) if str(r[4] or "").startswith("loan:")}
    for key in sorted(state["loans"]):
        rec = state["loans"][key]
        # The lord's debts, whichever of his titles took them: the step runs
        # on his top title (finance_sweep), the loan may name a county's.
        if rec.get("debtor") != holder or key not in live:
            continue
        sch = state["loan_sched"].setdefault(
            key, {"n": 0, "amount": int(live[key][2]), "month": ""})
        if sch.get("month") == mkey:
            continue                         # this account is already struck
        interest, amt, n, due = _plan(rec, sch, day_ord)
        sch.update(n=n, amount=amt, month=mkey, last_due=due, last_day=day_ord)
        if interest:
            out["stmts"].append((
                "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                "WHERE r.case_id = $k SET r.pence = r.pence + $i",
                {"a": holder, "b": rec["creditor_cid"], "k": key, "i": interest}))
        if due > 0:
            out["lines"].append({"label": f"To {rec['creditor_name']}, the loan",
                                 "amount": -due, "step": "debt", "key": key})
            out["wanted"][key] = due
            out["gold_delta"] -= due
        if day_ord >= int(rec["day_due"]) and key not in state["loan_missed"] and amt > 0:
            qd = datetime.date.fromordinal(int(rec["day_due"]))
            out["tidings"].append(
                f"The loan from {rec['creditor_name']} fell due at "
                f"{fm.QUARTER_DAYS.get((qd.month, qd.day), 'the quarter day' if not rec.get('for_work_key') else 'the end of its term')}.")
    return out


def settle(conn, state, title, paid_by_key, econ_st=None):
    """What the waterfall actually paid, loan key -> pence. Reduces each balance
    (statements, in the month's transaction, the creditor's purse credited with
    them) and marks a shortfall past the quarter day as a MISSED loan.

    An ABBEY loan's payment goes back to its county's church purse (comb f1): the result's
    `church_credit` {county: pence} is for the caller to add to church_d in the econ state it
    holds and saves (`econ_st`, passed so a county that is missing falls back to the Abbot's purse)."""
    _defaults(state)
    out = _empty()
    for key in sorted(state["loan_sched"]):
        rec, sch = state["loans"].get(key), state["loan_sched"][key]
        if not rec or rec.get("debtor") != title.get("holder_cid") or "last_due" not in sch:
            continue
        due, day = int(sch.pop("last_due")), int(sch.pop("last_day", 0))
        paid = max(0, min(int((paid_by_key or {}).get(key, 0)), int(sch["amount"])))
        name, creditor = rec["creditor_name"], rec["creditor_cid"]
        cleared = False
        if paid:
            stmts, cleared, gift = _reduce(state, key, paid)
            out["stmts"] += stmts
            church = _church_of(rec, econ_st)
            if church:
                out["church_credit"][church] = out["church_credit"].get(church, 0) + paid
            else:
                out["stmts"].append(("MATCH (c:Character {id: $c}) "
                                     "SET c.gold = coalesce(c.gold, 0) + $p",
                                     {"c": creditor, "p": paid}))
            if cleared:
                out["tidings"].append(f"The loan from {name} is cleared.")
                out["flags"].setdefault("loan_cleared", []).append(key)
            elif gift:
                out["tidings"].append(
                    f"The loan from {name} is paid; the house looks for its tenth, "
                    f"{fm.fmt_lsd(gift)}, in thanks.")
        short = due - paid
        run_out = False
        if rec.get("for_work_key"):
            # a project loan has a year to run: three instalments missed in a row arm the
            # default before the term does (scarcity v2.7), so arrears cannot sleep for months
            sch["miss_n"] = int(sch.get("miss_n") or 0) + 1 if (short > 0 and not cleared) else 0
            run_out = sch["miss_n"] >= PROJECT_MISS_LIMIT
        if short > 0 and not cleared:
            if (day >= int(rec["day_due"]) or run_out) and key not in state["loan_missed"]:
                state["loan_missed"][key] = day
                out["flags"].setdefault("default_pending", []).append(key)
                out["tidings"].append(
                    f"The coffers could not meet the loan from {name}; "
                    + (f"{PROJECT_MISS_LIMIT} instalments have gone unpaid."
                       if run_out and day < int(rec["day_due"])
                       else "the quarter day has passed."))
            elif day < int(rec["day_due"]):
                out["tidings"].append(
                    f"The instalment to {name} went short by {fm.fmt_lsd(short)}.")
    return out


def gage_redirect(state, county_id):
    """The creditor whose gage is ACTIVE on this county (its coin render goes to
    him until the loan is cleared), else None."""
    for key in sorted(state.get("gage") or {}):
        g = state["gage"][key]
        if g.get("active") and g.get("county_id") == county_id and g.get("creditor_cid"):
            return g["creditor_cid"]
    return None


def gage_apply(conn, state, county_id, coin, econ_st=None):
    """The orchestrator hands over a gaged county's `coin` render: up to the
    balance goes to the creditor (and reduces the loan), the rest stays with the
    title. -> {to_creditor, creditor_cid, label, stmts, cleared, church_credit}. An abbey's
    share goes to its county's church purse: `church_credit` {county: pence}, applied by the
    caller to the econ state it holds (as settle's)."""
    out = {"to_creditor": 0, "creditor_cid": None, "label": "", "stmts": [], "cleared": False,
           "church_credit": {}}
    for key in sorted(state.get("gage") or {}):
        g = state["gage"][key]
        if not (g.get("active") and g.get("county_id") == county_id):
            continue
        sch = state["loan_sched"].get(key)
        if not sch or int(sch["amount"]) <= 0:
            continue
        take_ = min(int(coin), int(sch["amount"]))
        if take_ <= 0:
            return out
        rec = state["loans"][key]
        stmts, cleared, _gift = _reduce(state, key, take_)
        church = _church_of(rec, econ_st)
        if church:
            out["church_credit"][church] = take_
        else:
            stmts.append(("MATCH (c:Character {id: $c}) SET c.gold = coalesce(c.gold, 0) + $p",
                          {"c": rec["creditor_cid"], "p": take_}))
        out.update(to_creditor=take_, creditor_cid=rec["creditor_cid"],
                   label=f"The county's coin is pledged to {rec['creditor_name']}",
                   stmts=stmts, cleared=cleared)
        return out
    return out


# ---------------------------------------------------------------------------
# Default — after the month commits (the doors that cannot run in a batch)
# ---------------------------------------------------------------------------

def _demand_letter(conn, rec, key, amount):
    try:
        from db import instrument_cover
        # The demand's terms are the clerk's sealed schedule (narration); the
        # creditor's own words are the model-written cover beneath it.
        amt = fm.fmt_lsd(amount)
        body = {
            "abbey": f"The loan of {amt} is past its day. One month remains "
                     f"before the pledged lands are taken into the abbey's hand.",
            "burgess": f"The loan of {amt} is past its day. One month is given "
                       f"to settle it; after that the matter goes before the shire.",
            "neighbour": f"The loan of {amt} is overdue. The lender will wait "
                         f"no more than a month.",
            "court": f"The loan of {amt} is overdue. The lender will wait no "
                     f"more than a month.",
            "moneylender": f"The loan of {amt} is past its day. One month is "
                           f"given to settle it; after that the matter goes "
                           f"before the shire.",
        }[rec["kind"]]
        _dem = instrument_cover.mint_sealed(conn, "loan_demand", rec["creditor_cid"],
                                            rec["debtor"], body)
        if _dem:
            # the demand IS the word of it: the missed loan's docket card is held
            # until he opens it (db/bearer.py)
            from db import bearer
            bearer.claim(conn, f"loan_missed:{key}", _dem)
    except Exception as exc:
        print(f"[loans] demand letter for {key} skipped: {exc}")


def _press(conn, state, key, rec, day_ord):
    """Carry out the default for one loan. True when the loan is dealt with."""
    kind, g = rec["kind"], state["gage"].get(key)
    amount = int(state["loan_sched"].get(key, {}).get("amount") or 0)
    if g:
        g["active"] = True
    if kind in ("burgess", "moneylender"):       # the moneylender presses before the shire as the Warden does
        from db import deeds
        fe = _fe()
        minute = deeds._now(conn)
        did = deeds.record(
            conn, "debt_default", rec["debtor"], victim_id=rec["creditor_cid"],
            ref_id=key, facts=[f"pence:{amount}"], origin="overnight",
            county_id=rec["gage_county"] or "",
            fort_id=fe._seat_fort(conn, rec["title_id"]) or "", minute=minute,
            deed_id=f"deed_debt_default_{key}")
        if not did:
            return False
        deeds.press(conn, rec["creditor_cid"], did, minute)
        state["no_credit"][rec["creditor_cid"]] = True
    elif kind == "neighbour":
        _fe()._bump_opinion(conn, rec["creditor_cid"], rec["debtor"], NEIGHBOUR_DEFAULT_OPINION)
        state["casus"][rec["title_id"]] = "debt"
    elif kind == "court":
        _fe()._bump_opinion(conn, rec["creditor_cid"], rec["debtor"], NEIGHBOUR_DEFAULT_OPINION)
        state["no_credit"][rec["creditor_cid"]] = True
    return True


def consume_flags(conn, state, day_ord):
    """Called by the daily pass after the month commits. A loan missed on its
    quarter day gets a letter at once and, a month on, its default: the abbey
    takes the gage, a burgess presses the lord before the shire moot, a neighbour
    takes the gage and his regard. Marked pressed, so it never repeats."""
    _defaults(state)
    res = {"pressed": [], "letters": 0, "tidings": []}
    for key in sorted(state["loan_missed"]):
        rec = state["loans"].get(key)
        if not rec or key in state["loan_pressed"]:
            continue
        amount = int(state["loan_sched"].get(key, {}).get("amount") or 0)
        if key not in state["loan_letter"]:
            state["loan_letter"][key] = int(day_ord)
            _demand_letter(conn, rec, key, amount)
            res["letters"] += 1
        if int(day_ord) - int(state["loan_missed"][key]) < GRACE_D:
            continue
        if _press(conn, state, key, rec, day_ord):
            state["loan_pressed"][key] = int(day_ord)
            res["pressed"].append(key)
            word = {"abbey": f"{rec['creditor_name']} has taken the pledged county into the abbey's hand.",
                    "burgess": f"{rec['creditor_name']} has brought the unpaid loan before the shire.",
                    "neighbour": f"{rec['creditor_name']} has taken the pledged county, and thinks the worse of you.",
                    "court": f"{rec['creditor_name']} has taken the pledged county, and thinks the worse of you.",
                    "moneylender": f"{rec['creditor_name']} has brought the unpaid loan before the shire."}[rec["kind"]]
            res["tidings"].append(word)
            _tiding(state, day_ord, word)
    return res


# ---------------------------------------------------------------------------
# A creditor dies
# ---------------------------------------------------------------------------

def _heir_of(conn, cid):
    """Whom a dead soul's estate passes to when he held no title: a living widow,
    else the eldest living child (the same order death_engine's bequest uses)."""
    from db import death_engine as de
    spouse = _one(conn, "MATCH (s:Character)-[:WIDOW_OF]->(c:Character {id: $c}) "
                        "WHERE coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id",
                  {"c": cid})
    if spouse:
        return spouse[0]
    kids = [k for k in de._law_order(de._kids_of(conn, cid), "") if not k["dead"]]
    return kids[0]["cid"] if kids else None


def _town_of_place(conn, place_id):
    """The Settlement / Village a loan's office place belongs to: the place itself when it is
    one, else the town that CONTAINS it (a market structure; a room under a structure). '' when
    it sits under none (a county fallback). Shapes copied from reeve_choosing._souls_of."""
    if not place_id:
        return ""
    me = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": place_id})
    if me and me[0] in ("Settlement", "Village"):
        return place_id
    for q in ("MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
              "WHERE f.type = 'Settlement' OR f.type = 'Village' RETURN f.id ORDER BY f.id",
              "MATCH (f:LocationNode)-[:CONTAINS]->(m:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
              "WHERE f.type = 'Settlement' OR f.type = 'Village' RETURN f.id ORDER BY f.id"):
        r = _one(conn, q, {"id": place_id})
        if r:
            return r[0]
    return ""


def wardens_of_town(conn, sid, exclude=()):
    """The living Market Wardens anchored in the town `sid` (at its node, a structure or a room),
    [cid] in id order. Role filter in Python (list predicates are a Kuzu lottery); the souls come
    from reeve_choosing._souls_of."""
    from db import reeve_choosing
    ids = sorted(reeve_choosing._souls_of(conn, sid))
    if not ids:
        return []
    out = []
    for cid, roles in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles ORDER BY c.id", {"ids": ids}):
        if cid not in exclude and OFFICE_ROLE["burgess"] in {str(r) for r in (roles or [])}:
            out.append(cid)
    return out


def _burgess_office_heir(conn, rec, dead):
    """A burgess loan passes to the OFFICE before any heir: the next Market Warden of the town
    its Warden served (anyone of the town holding the role, not only one standing in the market
    house), else the town's living head. None when the loan has no town or the town has neither
    (the caller falls back to the personal heir). A loan that lands on the town head no longer
    sits with a Warden, so a town's debt-for-a-liberty offer (town_liberties.debt_offer) stands
    only while a Warden holds it."""
    sid = _town_of_place(conn, (rec.get("office") or {}).get("place_id") or "")
    if not sid:
        return None
    for cid in wardens_of_town(conn, sid, exclude=(dead,)):
        return cid
    from db import reeve_choosing
    for cid, _since, _kind, alive in reeve_choosing._head_rows(conn, sid):
        if alive and cid != dead:
            return cid
    return None


def _successor(conn, rec, dead):
    """The new creditor: the next holder of the same office or title, else the
    dead man's heir; None when no one inherits. A burgess loan goes to the town's OFFICE
    (next Warden, else the town's head) before a personal heir (debt-for-a-liberty, P9)."""
    office = rec.get("office") or {}
    if rec["kind"] == "neighbour" and office.get("title_id"):
        r = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                       "WHERE coalesce(h.is_dead, false) = false RETURN h.id ORDER BY h.id",
                 {"t": office["title_id"]})
        if r and r[0] != dead:
            return r[0]
    elif office.get("place_id"):
        roles = _office_roles(rec["kind"], office["place_id"], conn)
        for cid, _n in _holders_at(conn, office["place_id"], roles):
            if cid != dead:
                return cid
        if rec["kind"] == "burgess":
            holder = _burgess_office_heir(conn, rec, dead)
            if holder:
                return holder
    return _heir_of(conn, dead)


def on_creditor_death(conn, cid):
    """Called from death_engine.kill after its transaction commits. Each active
    loan the dead soul held passes to the office's next holder, else his heir,
    else is forgiven. Returns {"moved": [...], "forgiven": [...]}."""
    fe = _fe()
    state = _defaults(fe._load_state(conn))
    res = {"moved": [], "forgiven": []}
    today = _today(conn)
    for key in sorted(state["loans"]):
        rec = state["loans"][key]
        if rec["creditor_cid"] != cid:
            continue
        owed = _edge_amount(conn, rec["debtor"], cid, key)
        if owed is None:
            continue
        old = rec["creditor_name"]
        heir = _successor(conn, rec, cid)
        conn.execute("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
                     "WHERE r.case_id = $k DELETE r", {"a": rec["debtor"], "b": cid, "k": key})
        if heir:
            name = (_one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": heir}) or [heir])[0]
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:OWES_DEBT {pence: $p, case_id: $k, kind: $kind, "
                         "opened_day: $d}]->(b)",
                         {"a": rec["debtor"], "b": heir, "p": owed, "k": key,
                          "kind": f"loan:{rec['kind']}",
                          "d": int(key.rsplit("|", 1)[1])})   # the key ends in the day taken
            rec["creditor_cid"], rec["creditor_name"] = heir, name
            if key in state["gage"]:
                state["gage"][key]["creditor_cid"] = heir
            fav = state["favours"].get(rec["title_id"])
            if fav and fav.get("to") == cid:
                fav["to"] = heir
            _tiding(state, today, f"{old} is dead; the loan passes to {name}.")
            res["moved"].append({"key": key, "to": heir})
        else:
            _forget(state, key)
            if rec["kind"] == "neighbour":
                state["favours"].pop(rec["title_id"], None)
            _tiding(state, today, f"{old} is dead and no one claims the loan; it is forgiven.")
            res["forgiven"].append(key)
    # An NPC ruler's project loan (npc_debt, scarcity v2.7): the merchant's heir takes the
    # claim, else it is forgiven. ruler_ai.month does the same at the next service, should
    # this hook have been clobbered by the daily pass's own save of the state.
    try:
        from db import npc_debt
        for tid in sorted(state.get(npc_debt.STORE_KEY) or {}):
            pl = npc_debt.project_loan_of(state, tid)
            if not pl or pl.get("lender") != cid:
                continue
            heir = _heir_of(conn, cid)
            alive = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, "
                               "coalesce(c.is_dead, false)", {"c": heir}) if heir else None
            if alive and not alive[1]:
                state[npc_debt.STORE_KEY][tid][npc_debt.PROJECT_KEY].update(
                    lender=heir, lender_name=str(alive[0] or ""))
                res["moved"].append({"key": f"project|{tid}", "to": heir})
            else:
                npc_debt.forgive_project_loan(state, tid, today, "the lender died with no heir")
                res["forgiven"].append(f"project|{tid}")
    except Exception as exc:
        print(f"[loans] project loans of the dead creditor skipped: {exc}")
    fe._save_state(conn, state)
    return res


# ---------------------------------------------------------------------------
# The Debts tab
# ---------------------------------------------------------------------------

def view(conn, state, title):
    """Every liability of the lord — loans AND judgments — and who would lend.
    Pence as ints; the client formats £sd."""
    _defaults(state)
    holder = title.get("holder_cid")
    day_ord = _today(conn)
    names = {}

    def county_name(cid):
        if cid not in names:
            r = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": cid})
            names[cid] = r[0] if r else ""
        return names[cid]

    debts = []
    for b_id, b_name, pence, key, kind, opened in (_loan_edges(conn, holder) if holder else []):
        pence = int(pence or 0)
        kind = str(kind or "")
        row = {"key": key, "creditor_cid": b_id, "creditor": b_name, "owed_d": pence,
               "opened_day": int(opened or 0), "is_loan": kind.startswith("loan:")}
        if row["is_loan"]:
            rec, sch = state["loans"].get(key), state["loan_sched"].get(key)
            if not rec or rec["title_id"] != title["id"]:
                continue
            _i, _amt, _n, due = _plan(rec, sch or {"amount": pence}, max(day_ord, 0))
            g = state["gage"].get(key) or {}
            inst = int(rec.get("instalments") or INSTALMENTS)
            wkey = str(rec.get("for_work_key") or "")
            row.update(
                kind=kind[5:], principal_d=int(rec["principal"]), rate=float(rec["rate"]),
                day_due=int(rec["day_due"]),
                due_text=datetime.date.fromordinal(int(rec["day_due"])).isoformat(),
                lender_name=b_name,
                term_days=int(rec["day_due"]) - int(opened or 0),
                instalments=inst,
                monthly_service_d=int(math.ceil(int(rec["principal"]) / float(inst)))
                + int(round(pence * float(rec["rate"]))),
                for_work_key=wkey, work_name=str(rec.get("work_name") or ""),
                work_county=str(rec.get("work_county") or ""),
                work_status=_work_status(conn, wkey, rec.get("work_county") or "") if wkey else "",
                next_due_d=due,
                gift_d=0 if rec.get("gift_added") else int(rec.get("gift_d") or 0),
                gage_county=g.get("county_id") or "", gage_name=county_name(g.get("county_id") or ""),
                gage_active=bool(g.get("active")),
                missed_day=state["loan_missed"].get(key),
                pressed=key in state["loan_pressed"])
        else:
            if not title.get("_judgments_here", True):
                continue    # a judgment is the man's: listed once, on his highest title (finance_sweep)
            row.update(kind="judgment", principal_d=pence, rate=0.0, day_due=None,
                       due_text="", next_due_d=pence, gift_d=0, gage_county="",
                       gage_name="", gage_active=False, missed_day=None, pressed=False,
                       lender_name=b_name, term_days=0, instalments=0, monthly_service_d=0,
                       for_work_key="", work_name="", work_county="", work_status="")
        debts.append(row)
    offers = creditors_for(conn, state, title, mint=False)
    # Fixed narration for the book when every lender in reach is out of coin.
    no_lender = ("" if any(o["ceiling_d"] > 0 for o in offers) else
                 "No lender within reach has the coin to lend just now.")
    return {"debts": debts, "total_owed_d": sum(d["owed_d"] for d in debts),
            "offers": offers, "no_lender_note": no_lender,
            "tidings": list(state.get("loan_tidings") or [])}
