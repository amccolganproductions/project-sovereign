"""castellans.py - a lord feeds all his counties; his other castles have keepers (scarcity v2.17).

THE RULE (user, 2026-10-25): balance comes from who pays whom, never a cap. A living world where every
person has their own concerns. The roof feeds. A servant's pay spreads across the lord's lands.

Two halves, one module, because both are about the castles a lord holds BEYOND his seat.

1. THE BARNS (A). Before this a lord's every county rendered its food in kind into the TOP seat's barn
   (s8, Fieldness: the lesser county starved while its lord's barn was full, and famine at unrest 100
   halves the render, which is a lock). Now each county's render stays in THAT county's castle barn
   (finance_engine, `render_dest`), and a lord's barns are ONE LARDER: `weekly` moves grain from a barn
   with a surplus (above twelve weeks of its own household's eating, the same standard the hoard check
   judges by) to a held county in dearth or famine, over the road, with a delay in days, the carters
   paid out of the pooled chest into the SOURCE county's folk_d. When no barn of his has grain, the
   chest buys it of a neighbouring county's folk. TEMPERAMENT changes how fast and how much, never
   whether: a compassionate lord sends at the first week of dearth enough to lift the county to
   "enough"; a measured one waits two weeks and lifts it to "lean"; a callous or grasping one waits
   until famine, three weeks into it, and sends the least that gets it out of famine. A late send of the
   last kind is a deed (hoard_in_dearth, the fixed narration that already exists). The player's own
   counties follow the same rule through his steward, unless he has set the steward's first care
   elsewhere (focus is not 'accounts'); he is told in a tiding when grain moves.

2. THE CASTELLANS (B, C). Every castle a lord holds beyond his seat has a CASTELLAN, his own
   appointment, kept in finance_state["castellans"][fort] (the office has no graph shape: a role string
   would change how every household reader sees the man, and `council_of` is the council's). The pick is
   deterministic: a landless kinsman (portions.landless_kinsmen), else one of his knights, else a
   household officer, weighted by temperament (a family-minded lord leans to kin, a suspicious one to
   merit). The castellan LIVES there (his home moves like any household move, never a mint), is paid by
   wages_pay (kind 'castellan', the officer rate) and that wage counts against his portion. A reduced
   household is billed to the pooled chest: the castellan, a garrison (half a Count's guard quota) and
   three servants; the existing staff there are kept and paid, and those beyond the quota are let go,
   lowest station first, at most CASTLE_RELEASE_PER_MONTH a castle a month, becoming commoners of that
   county with their purses intact. ensure_castle_household asks `reduced_quota` so a let-go servant is
   not minted back. The previous lord's family: kin of the new lord's house are his dependants
   (portions); kin of another house are the castellan's guests for GUEST_DAYS from the holder change,
   then go to their own house's seat; a soul with no landed house stays a guest (portions' REASON_LANDLESS,
   the seam for v2.16's exiled houses).

Pure in memory where it can be: `month_plan` reads (one scan of the castles' residents), decides and
hands back what to write; `apply_after_commit` writes it, outside the month's transaction. Everything is
a function of the graph, the finance state and the month, so a jump and a day-by-day run agree. No
random, no model call.
"""
import datetime
import math

from db import econ as _econ
from db import econ_catalog as ec
from db import finance_model as fm
from db import purse

# --- the office and its household (scarcity v2.17) ---------------------------------------------------
# A castellan's monthly wage: the officer rate, as every councillor's fee (wages_pay.COUNCIL_FEE).
CASTELLAN_WAGE = fm.WAGE_BY_RANK["officer"]
# The least age of a castellan: a keep is not given to a boy (portions.ADULT_AGE is 16, a squire's).
CASTELLAN_MIN_AGE = 21
# A castle's garrison is this share of a Count's guard quota (ROLE_CATALOG guard x8 -> 4), with the
# sergeant of the guard (1) on top: the "reduced quota" of the plan.
CASTLE_GARRISON_SHARE = 0.5
# ... and a few servants: a cook, a chambermaid, a groom.
CASTLE_SERVANTS = {"cook": 1, "chambermaid": 1, "groom": 1}
# Staff beyond the quota are let go at most this many a castle a month, lowest station first, so a
# castle of forty winds down over a few accounts instead of in one shock.
CASTLE_RELEASE_PER_MONTH = 6
# A castle no one could be found for is looked at again after this many days (the pick reads the whole
# world's kin once; a son coming of age is found within a season).
NO_PICK_RETRY_DAYS = 90
# The previous lord's kin of ANOTHER house are guests for a season from the holder change (a keyed 90
# days), then go to their own house's seat.
GUEST_DAYS = 90
# A castle no one could be found for is looked at again after this many days (the pick reads the whole
# world's kin once; a son coming of age is found within a season).
NO_PICK_RETRY_DAYS = 90
# The ranks that are household STAFF (paid, kept to the quota, let go beyond it). Courtiers are
# nobles at table, not staff: at a castle they are guests.
STAFF_RANK_LEVEL = {"low": 0, "skilled": 1, "garrison": 2, "officer": 3}
# The household officers a lord may spare for a castle when no kinsman or knight will go (the
# chaplain is the church's, the council's two are not).
OFFICER_KEYS = ("steward", "marshal", "chamberlain")
# Temperament weights of the pick: kin 3, knight 2, officer 1, shifted by +-2 x the lord's lean to kin
# (-1 a suspicious lord, +1 a family-minded one), so a lean of -1 puts the knight (4) over the kin (1).
PICK_BASE = {"kin": 3.0, "knight": 2.0, "officer": 1.0}
PICK_LEAN = {"kin": 2.0, "knight": -2.0, "officer": 0.0}

# --- the barns and their relief ------------------------------------------------------------------
# (A barn keeps twelve weeks of its OWN household's eating before it has a surplus to send: the standard
# the hoard check already judges a lord by, econ_edicts.HOARD_BARN_WEEKS - see `reserve_pd`.)
# The carters' hire per unit per road hop, as a share of the grain's base price: a hop is about a day of a
# wain and its carter, who earns a couple of pence a day against a load worth ~200d, so one percent. A far
# county costs more than a near one (twelve hops, twelve percent), a barn in the same county half a hop.
HAUL_PRICE_FRAC = 0.01
# Days on the road per hop (a loaded wain makes about a hop a day, so a county twelve hops off is twelve
# days, the second weekly beat).
HAUL_DAYS_PER_HOP = 1
# A barn with no road to the needy county (no hop table entry): treated as this far.
HAUL_UNKNOWN_HOPS = 4
# The least a send is worth the carters' hire: person-days (a send below this is not made).
HAUL_MIN_PD = 25
# Temperament -> (band the lord acts on, weeks he waits after the band began, band he lifts it to).
WAIT_COMPASSIONATE, WAIT_MEASURED, WAIT_GRASPING = 0, 2, 3
# The weeks a county has been in need beyond which a send counts as LATE (a deed, once).
LATE_WEEKS = 4
# A food unit that is not worth counting (rounding dust).
EPS_U = 0.01
# The customary harvest share charged on a seed-corn loan from the lord's barn (F2, sim-tuned).
SEED_LOAN_RATE = 0.25
# Greed at or above which a callous NPC lord (compassion < 0) refuses to lend seed corn (F2, sim-tuned).
SEED_REFUSE_GREED = 45
# Maximum share of a county's harvest lump taken to repay a seed-corn loan (F2/R2, sim-tuned).
SEED_REPAY_CAP = 0.25
# County unrest delta when a lord lends seed corn free of interest (F2/R2, sim-tuned).
SEED_FREE_UNREST = -2
# County unrest delta when a two-harvest-old unpaid seed loan is forgiven (F2/R2, sim-tuned).
SEED_FORGIVE_UNREST = -3
SEED_LOAN_ORDERS = ("free", "customary", "refuse")

_TIER_ORDER = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}
_R_TARGET = {ec.BAND_ENOUGH: 1.0, ec.BAND_LEAN: 0.6, ec.BAND_DEARTH: 0.25}


# The herald's role string (db/herald.py HERALD_ROLE): he is the lord's voice abroad, never a keeper of a castle.
HERALD_ROLE = "Herald"


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _h01(key):
    import zlib
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _catalog():
    from db.household_generator import ROLE_CATALOG
    return ROLE_CATALOG


def castle_quota():
    """The reduced household of a castle: {role key: n}. A share of a Count's guard quota (and its
    sergeant), and a few servants. The castellan is on top of this."""
    cat = _catalog()
    t = fm.HOUSEHOLD_TIER["Count"] - 1
    q = {"guard_sergeant": int(cat["guard_sergeant"]["counts"][t]),
         "guard": int(math.ceil(CASTLE_GARRISON_SHARE * int(cat["guard"]["counts"][t])))}
    q.update(CASTLE_SERVANTS)
    return q


def castle_heads():
    """Souls at board in a castle: the castellan and the reduced quota (billed, as the seat's
    `_wage_quota` is, by the quota and not the live roster)."""
    return 1 + sum(castle_quota().values())


def is_staff_key(key):
    """A household role that is STAFF at a castle: paid, kept to the quota, let go beyond it. A
    household knight is sworn, not staff (never let go, paid as at the seat); a courtier is a guest."""
    if not key:
        return False
    if key == "household_knight":
        return True
    return _catalog().get(key, {}).get("rank") in STAFF_RANK_LEVEL


# ---------------------------------------------------------------------------
# Where a lord's castles are
# ---------------------------------------------------------------------------

def seat_for(fe, conn, top, held, demesne, county_forts):
    """The seat fort of a ruler's top title: the player's by his title, an NPC's by the one rule the
    barn and the wages share (finance_engine._npc_seat), computed fresh from what he holds now (a
    connection-long cache kept a lord at a fort he had lost: review-fix M3)."""
    if top.get("is_player"):
        return top.get("_seat") or fe._seat_fort(conn, top["id"]) or ""
    return fe._npc_seat(conn, top, held, demesne, county_forts) or ""


def castles_of(held, demesne, county_forts, seat):
    """(counties, castles) of a lord: every county of a held Count title (sorted), and the forts of
    those beyond his seat as [(fort id, county id)]."""
    counties = sorted({demesne[t["id"]]["county"] for t in held
                       if t["tier"] == "Count" and t["id"] in demesne and demesne[t["id"]].get("county")})
    if not seat:
        return counties, []                  # a lord with no seat fort has no "beyond"
    castles = [(county_forts[c], c) for c in counties if county_forts.get(c) and county_forts[c] != seat]
    return counties, castles


def reduced_quota(conn, fort_id):
    """The castle's reduced household quota while `fort_id` is a lord's NON-SEAT castle, else None.
    household_generator.ensure_castle_household asks it, so a servant let go is not minted back."""
    try:
        from db import finance_engine as fe
        rec = ((fe._load_state(conn).get("castle_book") or {}).get(fort_id) or {})
        return castle_quota() if rec.get("reduced") else None
    except Exception:
        return None


CASTELLAN_BETRAYAL_OPINION = -30


def castellan_siege_defense(conn, fin_state, fort_id):
    """O(1) lookup of a fort's castellan for siege defence (zero minting; safe on empty fin_state)."""
    empty = {"cid": None, "banners": 0, "martial": 0, "opinion": 0, "betrayal_risk": False}
    rec = ((fin_state or {}).get("castellans") or {}).get(fort_id) if (fort_id and isinstance(fin_state, dict)) else None
    if not isinstance(rec, dict) or not rec.get("cid"):
        return empty
    cid = str(rec["cid"])
    if conn is None:
        return {**empty, "cid": cid}
    holder = str(rec.get("by") or ((fin_state.get("castle_book") or {}).get(fort_id) or {}).get("holder") or "")
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c}) OPTIONAL MATCH (c)-[:PRISONER_OF]->(pt:TitleNode) "
        "OPTIONAL MATCH (c)-[op:OPINION_OF]->(h:Character {id: $h}) "
        "RETURN coalesce(c.is_dead, false) AS dead, coalesce(c.martial, -1) AS m, "
        "coalesce(pt.id, '') AS pt_id, coalesce(op.score, 0) AS op ORDER BY pt_id DESC LIMIT 1",
        {"c": cid, "h": holder},
    )
    if not rows:
        return empty
    dead, m_raw, pt_id, op_score = rows[0]
    op = int(op_score or 0)
    if bool(dead) or bool(pt_id):
        return {"cid": cid, "banners": 0, "martial": max(0, int(m_raw)), "opinion": op, "betrayal_risk": False}
    if int(m_raw) >= 0:
        martial = int(m_raw)
    else:
        try:
            from db import war_engine as _we
            martial = int(_we.martial_of(conn, cid))
        except Exception:
            martial = 6
    banners = max(-10, min(40, (martial - 6) * 4))
    return {"cid": cid, "banners": banners, "martial": martial, "opinion": op,
            "betrayal_risk": op <= CASTELLAN_BETRAYAL_OPINION}


# ---------------------------------------------------------------------------
# The month: the office, the household, the guests
# ---------------------------------------------------------------------------

def _tree(conn, forts):
    """{node id -> fort id} for each fort and the structures it contains."""
    node = {f: f for f in forts}
    if forts:
        for fid, bid in _rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
                                    "WHERE f.id IN $f AND b.type = 'Structure' RETURN f.id, b.id ORDER BY f.id, b.id",
                              {"f": sorted(forts)}):
            node.setdefault(bid, fid)
    return node


def scan(conn, forts, d):
    """The living souls whose home is in any of `forts` (the fort or a structure in it):
    {fort: [row]}. A row: {cid, name, roles, home, serves, council, age, noble, outlawed, key}."""
    from db.household_generator import role_key_of
    from db import portions
    node = _tree(conn, forts)
    out = {f: [] for f in forts}
    if not node:
        return out
    for cid, name, roles, home, serves, council, dob, noble, outlawed in _rows(
            conn, "MATCH (c:Character) WHERE c.home_id IN $h AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.name, c.roles, c.home_id, coalesce(c.serves_cid, ''), "
                  "coalesce(c.council_of, ''), c.dob, coalesce(c.is_noble, false), "
                  "coalesce(c.outlawed, false) ORDER BY c.id", {"h": sorted(node)}):
        roles = [str(r) for r in (roles or [])]
        if "Player" in roles:
            continue
        out[node[home]].append({"cid": cid, "name": name or "", "roles": roles, "home": home,
                                "serves": serves, "council": council, "age": portions._age(dob, d),
                                "noble": bool(noble), "outlawed": bool(outlawed),
                                "key": role_key_of(roles)})
    return out


def charge_homes(conn, resident):
    """{charge cid: home id} for everyone the residents of `resident` ({fort: [row]}) attend (serves_cid)."""
    ids = sorted({r["serves"] for rows in resident.values() for r in rows if r["serves"]})
    if not ids:
        return {}
    try:
        return {c: h for c, h in _rows(conn, "MATCH (c:Character) WHERE c.id IN $i "
                                             "RETURN c.id, coalesce(c.home_id, '') ORDER BY c.id", {"i": ids})}
    except Exception as exc:
        print(f"[castellans] charges unread: {exc}")
        return {}


def attended_here(conn, fort, r, charge_home, holders, cache=None):
    """True when the resident `r` attends someone who lives at `fort` (or a ruler): he is that charge's
    man, billed as his attendant (wages_pay), not this castle's staff. An attendant whose charge lives
    elsewhere is the castle's staff: counted, and let go down to the quota (review comb b2)."""
    s = r.get("serves")
    if not s:
        return False
    if s in holders:
        return True
    return charge_home.get(s, "") in _tree_of(conn, fort, cache=cache if cache is not None else {})


def _names(conn, ids):
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    out = {}
    for tbl in ("LocationNode", "Character"):
        try:
            for i, n in _rows(conn, f"MATCH (x:{tbl}) WHERE x.id IN $i RETURN x.id, x.name", {"i": ids}):
                out[i] = n or i
        except Exception:
            pass
    return out


def _lean(conn, holder):
    """The lord's lean to kin over merit, -1..1: (sociability + compassion - vengefulness) / 300."""
    try:
        from db import temperament
        v = temperament.values_for(conn, [holder]).get(holder) or {}
    except Exception:
        v = {}
    raw = (int(v.get("sociability", 0)) + int(v.get("compassion", 0)) - int(v.get("vengefulness", 0))) / 300.0
    return max(-1.0, min(1.0, raw))


def _valid_castellan(conn, state, d, recs):
    """The castellans on the book who still serve: alive, not outlawed, an adult, holding no title,
    home in the castle. -> {fort: (ok, home_ok)}."""
    ids = sorted({r["cid"] for r in recs.values() if r.get("cid")})
    if not ids:
        return {}
    from db import portions
    info = {}
    for cid, dead, outl, dob, home in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, coalesce(c.is_dead, false), "
                  "coalesce(c.outlawed, false), c.dob, coalesce(c.home_id, '') ORDER BY c.id", {"i": ids}):
        info[cid] = (bool(dead), bool(outl), portions._age(dob, d), home)
    titled = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id IN $i "
                                        "RETURN DISTINCT c.id", {"i": ids})}
    out = {}
    for fort, rec in recs.items():
        i = info.get(rec.get("cid"))
        if not i:
            out[fort] = (False, "")
            continue
        dead, outl, age, home = i
        ok = not dead and not outl and rec["cid"] not in titled and (age is None or age >= CASTELLAN_MIN_AGE)
        out[fort] = (ok, home)
    return out


def candidates(conn, state, d, holder, seat, residents, taken=()):
    """The souls a lord could name castellan, in the AI's own order of preference with the kind of
    each: [{cid, name, relation, kind ('kin' | 'knight' | 'officer'), age}]. Adults only; never a
    councillor, an attendant, a man already castellan elsewhere, or an outlaw."""
    from db import portions
    taken = set(taken)
    out = []
    try:
        kin = [e for e in portions.landless_kinsmen(conn, holder, d, state)
               if e["cid"] not in taken and e["age"] is not None and e["age"] >= CASTELLAN_MIN_AGE]
        busy = set()                       # a kinsman who sits on the council, serves a noble or is the herald has his post
        if kin:
            for cid, council, serves, roles in _rows(
                    conn, "MATCH (c:Character) WHERE c.id IN $i RETURN c.id, coalesce(c.council_of, ''), "
                          "coalesce(c.serves_cid, ''), c.roles ORDER BY c.id", {"i": sorted(e["cid"] for e in kin)}):
                if council or serves or HERALD_ROLE in [str(r) for r in (roles or [])]:
                    busy.add(cid)
        for e in kin:
            if e["cid"] not in busy:
                out.append({"cid": e["cid"], "name": e["name"], "relation": e["relation"], "kind": "kin",
                            "age": e["age"]})
    except Exception as exc:
        print(f"[castellans] kin unread: {exc}")
    cat = _catalog()
    for r in sorted(residents.get(seat) or [], key=lambda x: (_h01(f"castellan_pool|{holder}|{x['cid']}"), x["cid"])):
        if (r["cid"] in taken or r["outlawed"] or r["council"] or r["serves"]
                or r["age"] is None or r["age"] < CASTELLAN_MIN_AGE or HERALD_ROLE in r["roles"]):
            continue                        # (the herald is the lord's voice abroad, not his keeper)
        if r["key"] == "household_knight":
            out.append({"cid": r["cid"], "name": r["name"], "relation": "household knight", "kind": "knight",
                        "age": r["age"]})
        elif r["key"] in OFFICER_KEYS:
            out.append({"cid": r["cid"], "name": r["name"], "relation": cat[r["key"]]["title"].lower(),
                        "kind": "officer", "age": r["age"]})
    return out


def pick(conn, holder, fort, cands, lean):
    """The AI's choice among `cands`: the pool whose weight (temperament-shifted) is highest, then
    that pool's first (kin in the order of nearness to the head, knights and officers in a keyed
    order). Deterministic. -> candidate dict or None."""
    best = None
    for kind in ("kin", "knight", "officer"):
        pool = [c for c in cands if c["kind"] == kind]
        if not pool:
            continue
        w = PICK_BASE[kind] + PICK_LEAN[kind] * lean
        w += _h01(f"castellan|{holder}|{fort}|{kind}") * 0.01          # a keyed tiebreak, never a rival
        if best is None or w > best[0]:
            best = (w, pool[0])
    return best[1] if best else None


def _kind_of(rec):
    """The kind of castellan on a book record: 'kin' | 'knight' | 'officer'. A player's appointment
    stores `pick: "player"` (who chose him) and keeps the kind apart, in `kind` (fix2 E8)."""
    rec = rec or {}
    return rec.get("kind") or ("" if rec.get("pick") == "player" else rec.get("pick", ""))


def new_plan():
    return {"castles": {}, "moves": [], "releases": [], "guests": [], "tidings": [], "forts": []}


def month_plan(conn, state, d, d_ord, mkey, lords, seat_of):
    """Decide the month's castles. `lords`: [{"holder", "is_player", "seat", "castles": [(fort,
    county)], "counties": [...], "fort_of": {county: fort}}]. `seat_of(holder)` -> a holder's seat fort
    (for sending a guest home). Reads once, mutates only `state` (the book, the castellans), and
    returns the plan: {"castles": {holder: [castle]}, "moves": [(cid, fort)], "releases": [(cid,
    fort)], "guests": [(cid, fort)], "tidings": [str]}. A castle: {fort, county, castellan, quota,
    released (set), heads, staff (cids kept), name}."""
    plan = new_plan()
    book = state.setdefault("castle_book", {})
    quota = castle_quota()
    heads = castle_heads()
    # 1) the book of who holds each county fort, and whether it is a castle (reduced) or a seat
    castle_forts = {}
    for L in lords:
        seat = L["seat"]
        for cid, fort in sorted((L.get("fort_of") or {}).items()):
            rec = book.get(fort)
            reduced = fort != seat
            if rec is None:
                # first sight of the fort (the first account, or a county new to the book): no holder
                # CHANGE has been seen, so nobody there is a guest
                book[fort] = {"holder": L["holder"], "since": d_ord, "done": True, "reduced": reduced,
                              "county": cid}
            elif rec.get("holder") != L["holder"]:
                # inheritance or conquest: the season of the previous lord's guests starts now
                book[fort] = {"holder": L["holder"], "since": d_ord, "done": False, "reduced": reduced,
                              "county": cid}
            else:
                rec["reduced"] = reduced
                rec["county"] = cid
        for fort, cid in L["castles"]:
            castle_forts[fort] = (L, cid)
    if not castle_forts:
        return plan
    plan["forts"] = sorted(castle_forts)
    # 2) who lives in each castle, and at each lord's seat (the pool for a pick) when a keeper is wanted
    cas = state.setdefault("castellans", {})
    recs = {f: r for f, r in cas.items() if f in castle_forts}
    valid = _valid_castellan(conn, state, d, recs)
    need_pick = [f for f in sorted(castle_forts)
                 if (f not in recs or not valid.get(f, (False, ""))[0]
                     or (castle_forts[f][0]["holder"] != recs[f].get("by")))
                 and not (f not in recs and book.get(f, {}).get("no_pick")
                          and d_ord - int(book[f]["no_pick"]) < NO_PICK_RETRY_DAYS)]
    scan_forts = set(castle_forts)
    for f in need_pick:
        scan_forts.add(castle_forts[f][0]["seat"])
    resident = scan(conn, sorted(x for x in scan_forts if x), d)
    holders_ = {L_["holder"] for L_ in lords}
    chome = charge_homes(conn, resident)
    taken = {r["cid"] for f, r in recs.items() if f not in need_pick}
    cands_cache = {}
    sent_off = set()           # old keepers sent to their own lord's seat this month: not this castle's staff
    names = _names(conn, list(castle_forts))
    # 3) the office
    for fort in sorted(castle_forts):
        L, cid = castle_forts[fort]
        holder = L["holder"]
        if fort in need_pick:
            old = cas.pop(fort, None)
            ck = (holder, L["seat"])
            if ck not in cands_cache:
                cands_cache[ck] = candidates(conn, state, d, holder, L["seat"], resident, taken)
            cl = [c for c in cands_cache[ck] if c["cid"] not in taken]
            choice = pick(conn, holder, fort, cl, _lean(conn, holder))
            if not choice:
                book[fort]["no_pick"] = d_ord          # nobody to send: look again in a season
            else:
                book[fort].pop("no_pick", None)
                taken.add(choice["cid"])
                cas[fort] = {"cid": choice["cid"], "by": holder, "pick": choice["kind"], "since": mkey,
                             "name": choice["name"], "told": False}
                plan["moves"].append((choice["cid"], fort))
                if L["is_player"]:
                    cas[fort]["told"] = True
                    plan["tidings"].append(
                        f"Your steward has named {choice['name']} ({choice['relation']}) castellan of "
                        f"{names.get(fort, 'your castle')} until you choose another.")
            if (old and old.get("cid") and old.get("by") and old["by"] != holder
                    and valid.get(fort, (False, ""))[0]
                    and (cas.get(fort) or {}).get("cid") != old["cid"]):
                # the castle changed hands: the keeper of its previous lord goes home to THAT lord's
                # seat. Left here he is counted as the new lord's castle staff and let go over the
                # quota at the next account (his officer's post stripped, evicted to a village)
                # (fix2 E8; comb b1 fixed only the player's own replacement, in `appoint`).
                dest = seat_of(old["by"])
                if dest and dest != fort:
                    plan["guests"].append((old["cid"], dest))
                    sent_off.add(old["cid"])
        elif fort in cas:
            ok, home = valid[fort]
            if home not in _tree_of(conn, fort, cache=plan):
                plan["moves"].append((cas[fort]["cid"], fort))      # he is named but not yet living there
    # 4) the household: who is kept, who is let go (lowest station first, a few a month)
    for fort in sorted(castle_forts):
        L, cid = castle_forts[fort]
        keeper = (cas.get(fort) or {}).get("cid", "")
        # a councillor or attendant of someone (the previous lord's chancellor, a lady's maid) is not this
        # castle's staff: he is neither billed nor let go here
        staff = [r for r in resident.get(fort, []) if is_staff_key(r["key"]) and r["cid"] != keeper
                 and r["cid"] not in sent_off
                 and not r["council"] and not attended_here(conn, fort, r, chome, holders_, plan)]
        by_key = {}
        for r in sorted(staff, key=lambda x: x["cid"]):
            by_key.setdefault(r["key"], []).append(r)
        over = []
        for key, rows in sorted(by_key.items()):
            if key == "household_knight":
                continue                        # sworn men are not staff to be let go
            keep_n = int(quota.get(key, 0))
            for r in rows[keep_n:]:
                over.append(r)
        cat = _catalog()
        over.sort(key=lambda r: (STAFF_RANK_LEVEL.get(cat[r["key"]]["rank"], 9), r["cid"]))
        released = [r["cid"] for r in over[:CASTLE_RELEASE_PER_MONTH]]
        for c in released:
            plan["releases"].append((c, fort))
        plan["castles"].setdefault(L["holder"], []).append({
            "fort": fort, "county": cid, "castellan": keeper, "quota": dict(quota),
            "released": set(released), "heads": heads, "name": names.get(fort, fort),
            "staff": sorted(r["cid"] for r in staff if r["cid"] not in released)})
    # 5) the previous lord's family: guests of another house go home when the season is out
    from db import portions as _pt
    for fort in sorted(castle_forts):
        rec = book.get(fort) or {}
        if rec.get("done") or d_ord < int(rec.get("since") or 0) + GUEST_DAYS:
            continue
        L, cid = castle_forts[fort]
        keeper = (cas.get(fort) or {}).get("cid", "")
        for r in resident.get(fort, []):
            if (not r["noble"]
                    or (is_staff_key(r["key"]) and not r["council"] and not attended_here(conn, fort, r, chome, holders_, plan))
                    or r["cid"] == keeper or r["outlawed"]):
                continue
            head, _why = _pt.house_head_of(conn, r["cid"])
            if not head or head == L["holder"]:
                continue                        # his own house's dependant, or a house without land
            dest = seat_of(head)
            if dest and dest != fort:
                plan["guests"].append((r["cid"], dest))
        rec["done"] = True
    return plan


def _tree_of(conn, fort, cache=None):
    """The node ids of one fort (itself and its structures), memoised on the plan."""
    if cache is not None:
        memo = cache.setdefault("_tree", {})
        if fort in memo:
            return memo[fort]
    ids = set(_tree(conn, [fort]))
    if cache is not None:
        cache["_tree"][fort] = ids
    return ids


# ---------------------------------------------------------------------------
# Writes (after the month's commit)
# ---------------------------------------------------------------------------

def _live(conn, cid, where):
    try:
        from db import dungeon
        live = dungeon._live_locations()
        if live is not None:
            live[cid] = where
    except Exception:
        pass


def move_home(conn, cid, fort):
    """Move a soul's home and body to a fort's keep the way a household move does (contracts'
    _move_to_household): home_id, LOCATED_IN and a bed. A knight keeps his oath; nothing is minted."""
    from db import knights
    keep = knights.keep_of_fort(conn, fort) or fort
    knights._ensure_home_col(conn)
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": keep})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": keep})
    room = None
    try:
        room = knights.assign_bed_for(conn, cid, keep)
    except Exception as exc:
        print(f"[castellans] bed for {cid} skipped: {exc}")
    _live(conn, cid, room or keep)
    return keep


def release(conn, cid, fort):
    """Let a servant go: the post, the household role and any attendance cleared (as
    drama_engine.apply_dismissal strips them), a home in the county's first settlement. His purse is
    untouched. No replacement is queued: the castle's quota is the reduced one."""
    from db import knights
    from db.household_generator import ROLE_CATALOG, role_key_of
    row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    if not row:
        return
    roles = [str(r) for r in (row[0][0] or [])]
    spec = ROLE_CATALOG.get(role_key_of(roles) or "")
    keep = [r for r in roles if r not in ("Household", "Household Knight") and (not spec or r != spec["title"])]
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, c.serves_cid = ''", {"c": cid, "r": keep})
    conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": cid})
    home = knights._fallback_settlement_outside_fort(conn, fort)
    if home:
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": home})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": home})
        _live(conn, cid, home)


def apply_after_commit(conn, plan):
    """The month's moves, outside its transaction: a castellan to his castle, a servant let go, a
    guest to his own house's seat. Each is its own write; a failure skips that soul only."""
    for cid, fort in plan.get("moves") or []:
        try:
            move_home(conn, cid, fort)
        except Exception as exc:
            print(f"[castellans] move {cid} -> {fort} skipped: {exc}")
    for cid, fort in plan.get("releases") or []:
        try:
            release(conn, cid, fort)
        except Exception as exc:
            print(f"[castellans] release {cid} skipped: {exc}")
    for cid, dest in plan.get("guests") or []:
        try:
            move_home(conn, cid, dest)
        except Exception as exc:
            print(f"[castellans] guest {cid} -> {dest} skipped: {exc}")


# ---------------------------------------------------------------------------
# The barns, one larder
# ---------------------------------------------------------------------------

def render_dest(cid, top_county, seat, county_forts):
    """Where a county's render in kind goes: the seat's barn for the house county, else that county's
    own castle barn, else '' (no castle there: the render stays in the county's store)."""
    if not cid:
        return ""
    if cid == top_county:
        return seat
    fort = county_forts.get(cid, "")
    return seat if fort == seat else fort


def strike_kind(econ, cid, kind_in, dest, food_keep_order):
    """Move `kind_in` pence of the county's FOOD from its store into the barn at `dest` (kind pence =
    person-days at GRAIN_PENCE_PER_DAY), grain first. Returns the person-days moved."""
    moved = 0.0
    rem_pd = float(kind_in) / float(max(1, fm.GRAIN_PENCE_PER_DAY))
    c_store = (_econ.county(econ, cid).get("stock") or {})
    for g in food_keep_order:
        if rem_pd <= 0.0:
            break
        avail = float(c_store.get(g, 0.0) or 0.0)
        if avail <= 0.0:
            continue
        fpd = float(ec.good_food_pd(g))
        if fpd <= 0.0:
            continue
        want_u = rem_pd / fpd
        took = _econ.take(econ, cid, g, min(avail, want_u))
        if took > 0.0:
            _econ.barn_give(econ, dest, g, took)
            got_pd = took * fpd
            moved += got_pd
            rem_pd = 0.0 if avail >= want_u else max(0.0, rem_pd - got_pd)
    return moved


def strike_multure(econ, cid, dest, month_key):
    """THE MULTURE (v2.19 G, banalite): the lord's mill keeps MULTURE_SHARE (1/16) of the grain the county's
    mills ground in the month just closed. Real goods, moved exactly as strike_kind moves the render: out of
    the county's store (the folk's), into the barn at `dest` (the render's own destination) - a store that has
    run short yields what it holds, never more. A mill that stood idle ground nothing and so owes nothing.
    `month_key` is the month being struck (once: econ.mill_take_ground stamps it, so a replayed month moves
    nothing twice). A county with no barn to strike into keeps its tally untouched. Returns the sacks moved."""
    if not dest or not cid:
        return 0.0
    ground = _econ.mill_take_ground(_econ.county(econ, cid), month_key)
    want = round(ground * _econ.MULTURE_SHARE, 2)
    if want <= 0.0:
        return 0.0
    took = _econ.take(econ, cid, "grain_sack", want)
    if took > 0.0:
        _econ.barn_give(econ, dest, "grain_sack", took)
    return took


# ---------------------------------------------------------------------------
# Seed-corn loans from the lord's barn (F2, R1, R2, R3)
# ---------------------------------------------------------------------------

def player_seed_loan_policy(fin_state, top_tid="", ctid="", cid="", econ_st=None, c=None):
    """The player's standing order for seed-corn loans: 'free' | 'customary' | 'refuse',
    default 'customary'. ONE store: the finance policy envelope of his top title (finance_policy
    "seed_loans", set in the Economy book's Stores tab, binding from the next account like barn_sales)."""
    if not isinstance(fin_state, dict) or not top_tid:
        return "customary"
    from db import finance_policy as fpol
    order = fpol.policy_of(fin_state, top_tid).get("seed_loans")
    return order if order in SEED_LOAN_ORDERS else "customary"


def seed_loan_terms(vals, is_player=False, fin_state=None, top_tid="", ctid="", cid="",
                    econ_st=None, c=None):
    """(order, rate) for a county's seed-corn loan: ('free', 0.0), ('customary', SEED_LOAN_RATE)
    or ('refuse', None). For an NPC lord: compassion >= greed -> free (0); greed >= 45 and
    compassion < 0 -> refuse; else customary (SEED_LOAN_RATE). For the player: his `seed_loans`
    standing order in the finance state (default 'customary')."""
    if is_player:
        order = player_seed_loan_policy(fin_state, top_tid=top_tid, ctid=ctid, cid=cid,
                                        econ_st=econ_st, c=c)
        if order == "refuse":
            return "refuse", None
        if order == "free":
            return "free", 0.0
        return "customary", SEED_LOAN_RATE
    if isinstance(c, dict):
        for k in ("seed_loans", "seed_loan_policy"):
            v = c.get(k)
            if isinstance(v, str) and v in SEED_LOAN_ORDERS:
                if v == "refuse":
                    return "refuse", None
                if v == "free":
                    return "free", 0.0
                return "customary", SEED_LOAN_RATE
    comp = int((vals or {}).get("compassion", 0) or 0)
    greed = int((vals or {}).get("greed", 0) or 0)
    if greed >= SEED_REFUSE_GREED and comp < 0:
        return "refuse", None
    if comp >= greed:
        return "free", 0.0
    return "customary", SEED_LOAN_RATE


def seed_shortfall_sacks(c):
    """Sacks of seed corn a county is short for its next sowing half: max(0, seed_want/2 - seed)."""
    if not isinstance(c, dict):
        return 0.0
    # Both halves of this cycle are in the ground once the spring sowing is stamped past the
    # winter one (Apr-Aug: seed is 0 by design, nothing is short until the harvest sets a new want).
    # From the harvest on (harvest_year caught up with the spring sowing) it is a NEW cycle: after a
    # poor harvest the seed IS short for November, and the barn must hold it back to lend (F2).
    spring = int(c.get("sow_spring_year") or 0)
    if spring > int(c.get("sow_winter_year") or 0) and int(c.get("harvest_year") or 0) < spring:
        return 0.0
    want_half = 0.5 * max(0.0, float(c.get("seed_want") or 0.0))
    have = max(0.0, float(c.get("seed") or 0.0))
    return round(max(0.0, want_half - have), 2)


def county_seed_info(conn, fin_state=None, econ=None, *, titles=None, demesne=None,
                     county_forts=None, vals_by_holder=None, seats_by_holder=None, fe=None):
    """Build ONE map per weekly pass:
    `county -> {barn, ctid, holder, is_player, top_tid, policy, rate}`.
    Uses the same barn destination rule `strike_kind` uses (`render_dest` / `seat_for`) and reads
    temperament for all NPC holders in ONE `temperament.values_for` call so `barn_seed_reserve_pd`
    and `sow_loan` run in Python with zero Kuzu queries."""
    from db import econ_edicts, econ_step, temperament
    if fe is None and conn is not None:
        from db import finance_engine as fe
    if conn is not None and (titles is None or demesne is None):
        titles, _lieges, demesne = fe._bulk_world(conn)
    titles = titles or {}
    demesne = demesne or {}
    if county_forts is None:
        county_forts = econ_edicts._county_forts_map(conn) if conn is not None else {}
    fort_county = {f: k for k, f in county_forts.items()}
    by_holder = {}
    for t in titles.values():
        if t.get("holder"):
            by_holder.setdefault(t["holder"], []).append(t)
    if vals_by_holder is None:
        npc_holders = sorted(
            h for h, held in by_holder.items()
            if not any(t.get("is_player") for t in held)
        )
        vals_by_holder = (
            temperament.values_for(conn, npc_holders)
            if (conn is not None and npc_holders)
            else {}
        )
    counties_map = (econ.get("counties") or {}) if isinstance(econ, dict) else {}
    barns_map = (econ.get("barns") or {}) if isinstance(econ, dict) else {}
    out = {}
    for holder in sorted(by_holder):
        held = sorted(by_holder[holder], key=lambda t: t["id"])
        top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
        is_player = bool(top.get("is_player"))
        if seats_by_holder and holder in seats_by_holder:
            seat = seats_by_holder[holder] or ""
        elif conn is not None and fe is not None:
            seat = seat_for(fe, conn, top, held, demesne, county_forts)
        else:
            seat = ""
        top_county = fort_county.get(seat) or (demesne.get(top["id"]) or {}).get("county") or ""
        h_vals = vals_by_holder.get(holder) or {}
        # mouths each barn feeds, as castellans.weekly counts them: the seat's tier quota, a castle's own
        seat_heads = (fe._wage_quota(fm.HOUSEHOLD_TIER.get(top["tier"], 2))[1]
                      if fe is not None else 0)
        for ht in held:
            if ht.get("tier") != "Count" or ht["id"] not in demesne:
                continue
            cid = (demesne.get(ht["id"]) or {}).get("county") or ""
            if not cid:
                continue
            dest = (
                seat
                if ht["id"] == top["id"]
                else render_dest(cid, top_county, seat, county_forts)
            ) or seat
            if dest and seat and barns_map and dest not in barns_map and seat in barns_map:
                dest = seat
            c_rec = counties_map.get(cid) if isinstance(counties_map, dict) else None
            if isinstance(c_rec, dict) and c_rec.get("barn"):
                dest = str(c_rec["barn"])
            c_vals = (
                c_rec.get("_lord_vals")
                if (isinstance(c_rec, dict) and isinstance(c_rec.get("_lord_vals"), dict))
                else h_vals
            )
            policy, rate = seed_loan_terms(
                c_vals, is_player=is_player, fin_state=fin_state,
                top_tid=top["id"], ctid=ht["id"], cid=cid, econ_st=econ, c=c_rec,
            )
            out[cid] = {
                "barn": dest,
                "barn_heads": seat_heads if dest == seat else castle_heads(),
                "ctid": ht["id"],
                "holder": holder,
                "is_player": is_player,
                "top_tid": top["id"],
                "policy": policy,
                "rate": rate,
            }
    for tid, drow in sorted(demesne.items()):
        cid = (drow or {}).get("county") or ""
        if not cid or cid in out:
            continue
        c_rec = counties_map.get(cid) if isinstance(counties_map, dict) else None
        barn_id = str((c_rec or {}).get("barn") or county_forts.get(cid) or "")
        c_vals = c_rec.get("_lord_vals") if (isinstance(c_rec, dict) and isinstance(c_rec.get("_lord_vals"), dict)) else None
        policy, rate = seed_loan_terms(
            c_vals, is_player=False, fin_state=fin_state,
            top_tid=tid, ctid=tid, cid=cid, econ_st=econ, c=c_rec,
        )
        out[cid] = {
            "barn": barn_id,
            "ctid": tid,
            "holder": "",
            "is_player": False,
            "top_tid": tid,
            "policy": policy,
            "rate": rate,
        }
    if isinstance(counties_map, dict) and counties_map:
        missing = [cid for cid in sorted(counties_map) if cid not in out]
        if missing:
            ctmap = econ_step._county_titles_map(conn) if conn is not None else {}
            for cid in missing:
                c_rec = counties_map.get(cid)
                if not isinstance(c_rec, dict):
                    continue
                ctid = str(c_rec.get("ctid") or ctmap.get(cid) or "")
                t_row = titles.get(ctid) or {}
                holder = str(c_rec.get("holder") or t_row.get("holder") or "")
                is_player = bool(c_rec.get("is_player", t_row.get("is_player", False)))
                top_tid = str(c_rec.get("top_tid") or ctid)
                barn_id = str(c_rec.get("barn") or county_forts.get(cid) or "")
                if not barn_id and len(barns_map) == 1:
                    barn_id = next(iter(barns_map))
                c_vals = (
                    c_rec.get("_lord_vals")
                    if isinstance(c_rec.get("_lord_vals"), dict)
                    else (vals_by_holder.get(holder) if holder else None)
                )
                policy, rate = seed_loan_terms(
                    c_vals, is_player=is_player, fin_state=fin_state,
                    top_tid=top_tid, ctid=ctid, cid=cid, econ_st=econ, c=c_rec,
                )
                out[cid] = {
                    "barn": barn_id,
                    "ctid": ctid,
                    "holder": holder,
                    "is_player": is_player,
                    "top_tid": top_tid,
                    "policy": policy,
                    "rate": rate,
                }
    return out


def _bump_county_unrest(conn, fin_state, cid, ctid="", delta=0):
    """Apply `delta` to `fin_state['unrest']` for `cid`'s Count title, clamped 0..100."""
    if not isinstance(fin_state, dict) or not delta:
        return
    if not ctid and conn is not None and cid:
        from db import econ_step, manpower
        ctid = (econ_step._county_titles_map(conn).get(cid)
                or manpower.title_of_county(conn, cid) or "")
    unrest = fin_state.setdefault("unrest", {})
    keys = set()
    if ctid:
        keys.add(ctid)
    if cid and (cid in unrest or not ctid):
        keys.add(cid)
    for k in sorted(keys):
        unrest[k] = max(0, min(100, int(unrest.get(k, 0) or 0) + int(delta)))


def sow_loan(conn, st, cid, c, half, shortfall, d, fin_state=None, county_info=None):
    """Lend up to `shortfall` sacks of seed corn (`grain_sack`) from the county's barn (`strike_kind`'s
    destination: the county's own castle barn, else the lord's seat barn) straight into the ground
    (the caller adds the returned units to `sown`, never to `stock`). Keyed per county per sowing
    (idempotent). Records `c['seed_loan']`; a free loan eases the county's unrest by 2.
    Reads `county_info` in Python with zero Kuzu queries when `county_info` is given."""
    if not isinstance(st, dict) or not isinstance(c, dict) or not cid or d is None:
        return 0.0
    shortfall = round(max(0.0, float(shortfall or 0.0)), 2)
    if shortfall <= 0.0:
        return 0.0
    sow_yr = int(d.year if (half == "winter" and d.month >= 11) else (d.year - 1 if half == "winter" else d.year))
    sow_key = f"{cid}|{sow_yr}|{half}"
    loan = c.get("seed_loan")
    prev_keys = []
    if isinstance(loan, dict):
        prev_keys = list(loan.get("keys") or ([loan["key"]] if loan.get("key") else []))
        if sow_key in prev_keys:
            return 0.0
    if isinstance(county_info, dict) and cid in county_info:
        info = county_info[cid]
    else:
        info = county_seed_info(conn, fin_state=fin_state, econ=st).get(cid) or {}
    dest = str(info.get("barn") or c.get("barn") or "")
    if not dest:
        return 0.0
    order = info.get("policy")
    rate = info.get("rate")
    if order not in SEED_LOAN_ORDERS:
        order, rate = seed_loan_terms(
            c.get("_lord_vals") if isinstance(c.get("_lord_vals"), dict) else None,
            is_player=bool(info.get("is_player")),
            fin_state=fin_state,
            top_tid=str(info.get("top_tid") or ""),
            ctid=str(info.get("ctid") or ""),
            cid=cid,
            econ_st=st,
            c=c,
        )
    if order == "refuse" or rate is None:
        return 0.0
    # The steward lends from the surplus, never the lord's own larder: only grain above the barn's
    # household reserve (the same twelve weeks castellans.weekly keeps back) goes out as seed.
    spare_pd = _econ.barn_food_pd(st, dest) - reserve_pd(int(info.get("barn_heads") or 0))
    spare_sacks = max(0.0, spare_pd / float(max(1, ec.good_food_pd("grain_sack"))))
    lent = _econ.barn_take(st, dest, "grain_sack", min(float(shortfall), spare_sacks))
    if lent <= 0.0:
        return 0.0
    ctid = str(info.get("ctid") or "")
    if isinstance(loan, dict) and float(loan.get("principal") or 0.0) > 0.0:
        carried = int(loan.get("carried") or 0)
        if carried >= 1 and "carried_owed" not in loan:
            carried_owed = round(float(loan.get("principal") or 0.0) * (1.0 + float(loan.get("rate") or 0.0)), 2)
            new_p = round(lent, 2)
            eff_rate = float(rate)
        else:
            carried_owed = round(float(loan.get("carried_owed") or 0.0), 2)
            prev_p = round(float(loan.get("principal") or 0.0), 2)
            prev_r = float(loan.get("rate") or 0.0)
            new_p = round(prev_p + lent, 2)
            tot_due = round(prev_p * (1.0 + prev_r) + lent * (1.0 + float(rate)), 2)
            eff_rate = round(max(0.0, tot_due / new_p - 1.0), 4) if new_p > 0 else float(rate)
        rec = {
            "key": sow_key,
            "keys": prev_keys + [sow_key],
            "principal": new_p,
            "rate": eff_rate,
            "barn": str(dest),
            "ctid": ctid or str(loan.get("ctid") or ""),
            "year": int(d.year),
            "half": str(half),
            "carried": carried,
        }
        if carried_owed > 0.0:
            rec["carried_owed"] = carried_owed
        c["seed_loan"] = rec
    else:
        c["seed_loan"] = {
            "key": sow_key,
            "keys": [sow_key],
            "principal": round(lent, 2),
            "rate": float(rate),
            "barn": str(dest),
            "ctid": ctid,
            "year": int(d.year),
            "half": str(half),
            "carried": 0,
        }
    if float(rate) == 0.0:
        _bump_county_unrest(conn, fin_state, cid, ctid, SEED_FREE_UNREST)
    return round(lent, 2)


def repay_seed_loan(conn, st, cid, c, grain_lump, d=None, fin_state=None, county_info=None):
    """Repay `cid`'s seed-corn loan at the September harvest BEFORE seed is set aside:
    `principal * (1 + rate)` in grain into the same barn, capped at `SEED_REPAY_CAP` (25%) of
    `grain_lump` (R2). An unpaid remainder carries to the next harvest ONCE; after that it is
    forgiven with `SEED_FORGIVE_UNREST` (-3) on the county's Count title. Returns sacks repaid."""
    if not isinstance(st, dict) or not isinstance(c, dict):
        return 0.0
    loan = c.get("seed_loan")
    if not isinstance(loan, dict):
        return 0.0
    info = (county_info or {}).get(cid) if isinstance(county_info, dict) else None
    barn_id = str(loan.get("barn") or (info or {}).get("barn") or c.get("barn") or "")
    ctid = str(loan.get("ctid") or (info or {}).get("ctid") or "")
    carried = int(loan.get("carried") or 0)
    p = max(0.0, float(loan.get("principal") or 0.0))
    r = max(0.0, float(loan.get("rate") or 0.0))
    if "carried_owed" in loan:
        old_due = round(max(0.0, float(loan.get("carried_owed") or 0.0)), 2)
        fresh_due = round(p * (1.0 + r), 2)
    elif carried >= 1:
        old_due = round(p * (1.0 + r), 2)
        fresh_due = 0.0
    else:
        old_due = 0.0
        fresh_due = round(p * (1.0 + r), 2)
    total_due = round(old_due + fresh_due, 2)
    if total_due <= 0.0:
        c.pop("seed_loan", None)
        return 0.0
    cap = round(max(0.0, float(grain_lump or 0.0)) * SEED_REPAY_CAP, 2)
    repaid = round(min(total_due, cap), 2)
    if repaid > 0.0 and barn_id:
        _econ.barn_give(st, barn_id, "grain_sack", repaid)
    paid_old = min(old_due, repaid)
    rem_old = round(max(0.0, old_due - paid_old), 2)
    paid_fresh = max(0.0, round(repaid - paid_old, 2))
    rem_fresh = round(max(0.0, fresh_due - paid_fresh), 2)
    if rem_old > 0.0:
        _bump_county_unrest(conn, fin_state, cid, ctid, SEED_FORGIVE_UNREST)
    if rem_fresh > 0.0:
        c["seed_loan"] = {
            "key": str(loan.get("key") or ""),
            "keys": list(loan.get("keys") or []),
            "principal": rem_fresh,
            "rate": 0.0,
            "barn": str(barn_id),
            "ctid": ctid,
            "year": int(loan.get("year") or (d.year if d is not None else 0)),
            "carried": 1,
        }
    else:
        c.pop("seed_loan", None)
    return repaid


def barn_seed_reserve_pd(econ, dest, county_info=None):
    """Person-days of seed corn `dest`'s barn keeps back on top of its household reserve (R3):
    `max(0, seed_want/2 - seed)` per county served by `dest` whose loan policy is not 'refuse'.
    Pure Python read of `county_info` (zero queries); `None` means no seed reserve."""
    if not isinstance(econ, dict) or not dest or not isinstance(county_info, dict):
        return 0
    counties_map = econ.get("counties")
    if not isinstance(counties_map, dict) or not counties_map:
        return 0
    total_sacks = 0.0
    for c_id, info in sorted(county_info.items()):
        if not isinstance(info, dict) or info.get("barn") != dest:
            continue
        if info.get("policy") == "refuse":
            continue
        total_sacks = round(total_sacks + seed_shortfall_sacks(counties_map.get(c_id)), 2)
    if total_sacks <= 0.0:
        return 0
    fpd = float(max(1, ec.good_food_pd("grain_sack")))
    return int(round(total_sacks * fpd))


# ---------------------------------------------------------------------------
# The barns sold at market (v2.19, user 10-26)
# ---------------------------------------------------------------------------
# A lord's barns filled from the render in kind and the multure and were never sold from: the grain rotted
# there, earned nothing, and a county went hungry beside its lord's full barn. A medieval lord sold his barns'
# surplus at market. Each month, at the render strike, an NPC lord's steward offers whatever a barn holds above
# BARN_RESERVE_MONTHS of its own household's eating to the barn's COUNTY STORE: the folk buy what they need
# (the store's room below its target) and can afford (merchant_travel.TRADE_BUY_SHARE of what they hold above
# their reserve), at the store's price, paying the lord - the market dues to the county's Count when he is
# another lord. Real goods barn -> store, real coin folk -> lord. The PLAYER's steward sells only on the
# standing order the lord set (finance_policy "barn_sales") and he may sell by hand (`sell_from_barn`).
BARN_RESERVE_MONTHS = 12


def barn_reserve_pd(heads, months, stores=False):
    """Person-days a barn keeps back for its own household: `months` of its eating (heads x the month's
    board), doubled while the lord's steward keeps the 'stores' first care."""
    return int(float(heads) * float(fm.EAT_DAYS_PER_HEAD_M) * float(months) * (2.0 if stores else 1.0))


def _folk_power(econ, cid, pending=None):
    """Pence a county's folk will lay out at their market now: merchant_travel.TRADE_BUY_SHARE of what they
    hold above their reserve, less `pending` (county -> pence already pledged out of their purse this month,
    the render and the tallage, not yet debited)."""
    from db import merchant_travel as mt
    c = ((econ or {}).get("counties") or {}).get(cid)
    if not isinstance(c, dict):
        return 0
    held = int(c.get("folk_d") or 0) - int((pending or {}).get(cid, 0) or 0)
    return max(0, int(max(0, held - _econ.folk_reserve(econ, cid)) * mt.TRADE_BUY_SHARE))


def _plan_lots(econ, cid, dest, power, *, reserve_pd=None, goods=None, cap_units=None):
    """What a barn would sell to a county's store: [(good, units, unit price, value)], food in EAT_ORDER
    (the perishables first), each bounded by the barn's stock, the store's room below its target, the folk's
    `power` (shared, pence) and, when `reserve_pd` is given, the food above that reserve. `goods` limits the
    goods, `cap_units` the units of the first. Mutates nothing."""
    barn = ((econ or {}).get("barns") or {}).get(dest)
    c = ((econ or {}).get("counties") or {}).get(cid)
    if not isinstance(barn, dict) or not isinstance(c, dict):
        return []
    surplus = None if reserve_pd is None else float(_econ.barn_food_pd(econ, dest)) - float(reserve_pd)
    lots = []
    for g in (goods if goods is not None else ec.EAT_ORDER):
        if g not in ec.GOODS:
            continue
        have = float(barn.get(g, 0.0) or 0.0)
        if have < EPS_U or power < 2:
            continue
        fpd = float(ec.good_food_pd(g))
        room = _econ.raw_target_of(econ, cid, g) - float((c.get("stock") or {}).get(g, 0.0) or 0.0)
        price = max(1, int(_econ.price_d(econ, cid, g)))
        units = min(have, max(0.0, room), power / float(price))
        if cap_units is not None:
            units = min(units, float(cap_units))
        if surplus is not None and fpd > 0.0:
            units = min(units, max(0.0, surplus) / fpd)
        units = math.floor(units * 100.0) / 100.0
        value = int(round(units * price))
        while units >= EPS_U and value > power:
            units = round(units - 0.01, 2)           # integer rounding overshot the folk's means by a penny
            value = int(round(units * price))
        if units < EPS_U or value < 2:
            continue
        lots.append((g, units, price, value))
        power -= value
        if surplus is not None:
            surplus -= units * fpd
    return lots


def _apply_lots(econ, cid, dest, lots):
    """Move the planned goods: out of the barn, into the county's store. Returns [(good, units, value)] moved
    (the barn's own rounding may move a hair less than planned, never more)."""
    moved = []
    for g, units, price, value in lots:
        took = _econ.barn_take(econ, dest, g, units)
        if took <= 0.0:
            continue
        _econ.give(econ, cid, g, took)
        moved.append((g, took, int(round(took * price))))
    return moved


def sell_surplus(econ, cid, dest, reserve_pd, month_key, *, pending=None, county_info=None):
    """THE STEWARD SELLS THE BARN (v2.19): the food in the barn at `dest` above `reserve_pd` person-days is
    offered to county `cid`'s store - the folk buy what the store lacks of its target and what they can pay for
    (`_folk_power`, `pending` = the month's pledges out of their purse), at the store's price. Real goods move
    barn -> store and the price is debited from the county's folk_d HERE (in the econ state the caller holds
    and saves); the caller credits the same pence to the lord (and his Count's dues) in the month's account -
    nothing is made or lost. Once a month per barn (econ['barn_sold'][dest] = month_key: a replayed month sells
    nothing twice). Returns {"value": pence the folk paid, "pd": person-days sold, "sacks": the same in sacks
    of grain, "lots": [(good, units, value)]}."""
    out = {"value": 0, "pd": 0.0, "sacks": 0.0, "lots": []}
    if not isinstance(econ, dict) or not dest or not cid or not month_key:
        return out
    sold = econ.setdefault("barn_sold", {})
    if sold.get(dest) == month_key:
        return out
    sold[dest] = month_key
    eff_reserve = None
    if reserve_pd is not None:
        eff_reserve = float(reserve_pd) + float(
            barn_seed_reserve_pd(econ, dest, county_info=county_info)
        )
    lots = _plan_lots(econ, cid, dest, _folk_power(econ, cid, pending), reserve_pd=eff_reserve)
    moved = _apply_lots(econ, cid, dest, lots)
    value = sum(v for _g, _u, v in moved)
    if value <= 0:
        return out
    row = econ["counties"][cid]
    row["folk_d"] = max(0, int(row.get("folk_d") or 0) - value)
    pd = sum(u * float(ec.good_food_pd(g)) for g, u, _v in moved)
    out.update({"value": int(value), "pd": pd, "lots": moved,
                "sacks": pd / float(max(1, ec.good_food_pd("grain_sack")))})
    return out


def player_barns(conn, state, pid):
    """The player's barns: [{fort, county, heads, top}] - his seat's and each castle beyond it - and his top
    title's id. The seat's heads are the seat household's quota, a castle's the reduced one. ([], "") for a
    lord who holds nothing; no seat fort means no barn at the seat."""
    from db import finance_engine as fe
    titles, _lieges, demesne = fe._bulk_world(conn)
    held = sorted((t for t in titles.values() if t.get("holder") == pid), key=lambda t: t["id"])
    if not held:
        return [], ""
    top = dict(max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"])), is_player=True)
    county_forts = fe._county_forts(conn)
    seat = seat_for(fe, conn, top, held, demesne, county_forts)
    counties, castles = castles_of(held, demesne, county_forts, seat)
    out = []
    if seat:
        fort_cty = {f: k for k, f in county_forts.items()}
        scounty = (fort_cty.get(seat) or (demesne.get(top["id"]) or {}).get("county")
                   or (counties[0] if counties else ""))
        out.append({"fort": seat, "county": scounty, "top": top["id"],
                    "heads": int(fe._wage_quota(fm.HOUSEHOLD_TIER.get(top["tier"], 2))[1])})
    for fort, cid in castles:
        out.append({"fort": fort, "county": cid, "top": top["id"], "heads": castle_heads()})
    return out, top["id"]


def _county_dues(conn, state, econ, pid, county):
    """(Count title, dues multiplier) of a county's market when its Count is ANOTHER lord (the dues are his:
    merchant_travel.dues_mult), else ("", 1.0): the lord's own county keeps its dues in his own chest."""
    from db import econ_step
    from db import merchant_travel as mt
    ctid = (econ_step._county_titles_map(conn) or {}).get(county, "")
    if not ctid:
        return "", 1.0
    holder = None
    for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id", {"t": ctid}):
        holder = r[0]
        break
    if holder is None or holder == pid:
        return "", 1.0
    try:
        mult = float(mt.dues_mult(conn, state, ctid, county, econ_st=econ))
    except Exception:
        mult = float(mt.charter_mult(econ, county))
    return ctid, mult


def barns_view(conn, state, pid, econ_st=None):
    """The Economy view's barns: {title_id, barn_sales (in force), barn_sales_next (pending or None), choices,
    stores_focus, barns: [{fort_id, name, county, county_name, heads, goods {good: units}, reserve_pd,
    surplus_pd, reserve_pd_by / surplus_pd_by {setting: pd}, sell_price {good: pence}, room {good: units},
    folk_can_pay_d}]}. Pure reads."""
    from db import finance_policy as fpol
    if econ_st is None:
        econ_st = _econ.load(conn)
    barns, top = player_barns(conn, state, pid)
    pol = fpol.policy_of(state, top) if top else dict(fpol.POLICY_DEFAULTS)
    nxt = (state.get("policy_next") or {}).get(top) if top else None
    stores = pol.get("focus") == "stores"
    names = _names(conn, [b["fort"] for b in barns] + [b["county"] for b in barns])
    rows = []
    for b in barns:
        bag = {g: round(float(u), 2) for g, u in sorted(((econ_st.get("barns") or {}).get(b["fort"]) or {}).items())
               if float(u or 0) >= EPS_U}
        food_pd = float(_econ.barn_food_pd(econ_st, b["fort"]))
        by_res = {k: barn_reserve_pd(b["heads"], m or BARN_RESERVE_MONTHS, stores)
                  for k, m in fpol.BARN_SALE_MONTHS.items()}
        by_sur = {k: max(0, int(food_pd - r)) for k, r in by_res.items()}
        cur = pol.get("barn_sales") or "keep"
        rows.append({
            "fort_id": b["fort"], "name": names.get(b["fort"], b["fort"]), "county": b["county"],
            "county_name": names.get(b["county"], b["county"]), "heads": b["heads"], "goods": bag,
            "reserve_pd": by_res[cur], "surplus_pd": by_sur[cur],
            "reserve_pd_by": by_res, "surplus_pd_by": by_sur,
            "sell_price": {g: int(_econ.price_d(econ_st, b["county"], g)) for g in bag} if b["county"] else {},
            "room": {g: round(max(0.0, _econ.raw_target_of(econ_st, b["county"], g)
                                  - float(((econ_st.get("counties") or {}).get(b["county"]) or {}).get("stock", {}).get(g, 0.0) or 0.0)), 2)
                     for g in bag} if b["county"] else {},
            "folk_can_pay_d": _folk_power(econ_st, b["county"]),
        })
    return {"title_id": top, "barn_sales": pol.get("barn_sales") or "keep",
            "barn_sales_next": (nxt or {}).get("barn_sales") if nxt else None,
            "choices": list(fpol._CHOICES["barn_sales"]), "stores_focus": stores, "barns": rows,
            # the steward's standing order on seed corn (economy F2), beside the barn order it draws on
            "seed_loans": pol.get("seed_loans") or "customary",
            "seed_loans_next": (nxt or {}).get("seed_loans") if nxt else None,
            "seed_choices": list(fpol._CHOICES["seed_loans"])}


def sell_from_barn(conn, pid, fort_id, good, units, d):
    """The lord sells from one of HIS barns by hand (user 10-26): up to `units` of `good` to the barn's county
    store at the store's price, bounded by the barn's stock, the store's room below its target and the folk's
    buying power. The coin path is the market's own: the folk pay (merchant_travel.folk_buy: purse.transfer
    FOLK -> his top title, the market dues to the county's Count when that is another lord), keyed by the day
    and the barn and the good so a double click sells once. No reserve is enforced - the household buys grain
    against a thin larder if he sells too deep. Returns {ok, reason, sold_units, paid_d, dues_d, net_d}."""
    from db import finance_engine as fe
    from db import finance_policy as fpol
    from db import merchant_travel as mt
    fail = lambda why: {"ok": False, "reason": why, "sold_units": 0.0, "paid_d": 0, "dues_d": 0, "net_d": 0}
    try:
        units = float(units)
    except (TypeError, ValueError):
        return fail("no such quantity")
    if not (units >= EPS_U) or units != units or units == float("inf"):
        return fail("sell at least a measure")
    if good not in ec.GOODS:
        return fail("no such good")
    state = fe._load_state(conn)
    barns, top = player_barns(conn, state, pid)
    b = next((x for x in barns if x["fort"] == fort_id), None)
    if b is None or not b["county"]:
        return fail("that is not one of your barns")
    econ_st = _econ.load(conn)
    _econ.ensure_seeded(conn, econ_st)
    cid = b["county"]
    have = float(((econ_st.get("barns") or {}).get(fort_id) or {}).get(good, 0.0) or 0.0)
    if have < EPS_U:
        return fail("the barn holds none")
    d_ord = d.toordinal() if hasattr(d, "toordinal") else int(d)
    key = f"barnsale|{fort_id}|{good}|{d_ord}"
    if purse._ledger_exists(conn, purse._ledger_id(conn, top, d_ord, key)):
        return fail("your steward has already sold that today")
    lots = _plan_lots(econ_st, cid, fort_id, _folk_power(econ_st, cid), goods=[good], cap_units=units)
    if not lots:
        room = _econ.raw_target_of(econ_st, cid, good) - float(((econ_st["counties"].get(cid) or {}).get("stock") or {}).get(good, 0.0) or 0.0)
        return fail("the county has no need of it" if room < EPS_U else "the folk have not the coin")
    g, u, price, value = lots[0]
    ctid, mult = _county_dues(conn, state, econ_st, pid, cid)
    dues = mt.market_dues(value, mult) if ctid else 0
    sacks = u * ec.good_food_pd(g) / float(max(1, ec.good_food_pd("grain_sack"))) if ec.good_food_pd(g) else u
    why = (f"Your steward sold {u:g} {ec.good_name(g)} from your barn at market" if not ec.good_food_pd(g)
           else f"Your steward sold {int(round(sacks))} sacks of grain from your barn at market")
    paid = mt.folk_buy(conn, econ_st, cid, ctid, value, dues, (purse.TITLE, top), key=key, day_ord=d_ord, why=why)
    if paid < value:
        return fail("the folk could not pay")
    _apply_lots(econ_st, cid, fort_id, lots)
    try:
        from db import econ_edicts
        econ_edicts._recompute_band(econ_st, cid, d if hasattr(d, "toordinal") else datetime.date.fromordinal(d_ord), d_ord)
    except Exception as exc:
        print(f"[castellans] band after the barn sale unread: {exc}")
    _econ.save(conn, econ_st)
    return {"ok": True, "reason": "", "sold_units": round(u, 2), "paid_d": int(value), "dues_d": int(dues),
            "net_d": int(value - dues)}


def castles_eat(econ, castles):
    """The castellan's household eats at its own barn: heads x the month's board, from whatever the
    barn holds (the roof feeds; what the barn lacks is not conjured)."""
    for c in castles or []:
        _econ.barn_eat(econ, c["fort"], int(c["heads"]) * fm.EAT_DAYS_PER_HEAD_M)


def reserve_pd(heads):
    """Person-days a barn keeps for its own household: twelve weeks of its eating."""
    from db import econ_edicts
    return int(econ_edicts.HOARD_BARN_WEEKS * float(heads) * (float(fm.EAT_DAYS_PER_HEAD_M) / 4.0))


def relief_terms(vals, is_player):
    """(triggers, wait_weeks, target) for a lord's relief: the bands he acts on, how many weeks after
    the band began he waits, and the band he lifts the county to. Temperament changes how fast and how
    much, never whether (scarcity v2.17)."""
    from db import ruler_ai
    if is_player:
        return (ec.BAND_DEARTH, ec.BAND_FAMINE), WAIT_MEASURED, ec.BAND_LEAN
    comp = int((vals or {}).get("compassion", 0) or 0)
    greed = int((vals or {}).get("greed", 0) or 0)
    if comp >= ruler_ai.DEARTH_COMPASSION and comp > greed:
        return (ec.BAND_DEARTH, ec.BAND_FAMINE), WAIT_COMPASSIONATE, ec.BAND_ENOUGH
    if greed >= ruler_ai.DEARTH_GREED:
        return (ec.BAND_FAMINE,), WAIT_GRASPING, ec.BAND_DEARTH
    return (ec.BAND_DEARTH, ec.BAND_FAMINE), WAIT_MEASURED, ec.BAND_LEAN


def need_pd(econ, cid, target, d):
    """Person-days of food the county needs to reach `target` band (0 when it is there)."""
    people, _arms, _sea = _econ._county_meta(econ, cid)
    if people <= 0:
        return 0
    stock = (_econ.county(econ, cid).get("stock") or {})
    want = _R_TARGET[target] * max(1.0, ec.weeks_to_harvest(d)) * ec.weekly_food_need(people)
    return max(0, int(math.ceil(want * 1.01)) - int(_econ.food_pd(stock)))


def in_transit(state, cid):
    """Person-days already on the road to a county."""
    tot = 0
    for h in state.get("castle_hauls") or []:
        if h.get("to") == cid:
            tot += int(float(h.get("units", 0.0)) * ec.good_food_pd(h.get("good", "grain_sack")))
    return tot


def _is_cut(econ, cid="", fort=""):
    from db import econ_war as _ew
    return _ew.is_cut(econ, cid, fort)


def deliver(conn, econ, state, d, d_ord):
    """Haulage that has reached its county: the grain goes into the county's store. Returns the
    number of loads landed."""
    left, n = [], 0
    from db import econ_edicts
    for h in state.get("castle_hauls") or []:
        if int(h.get("due", 0)) <= d_ord:
            if _is_cut(econ, h.get("to") or ""):
                left.append(dict(h, due=int(d_ord) + 1))   # held outside siege lines
                continue
            _econ.give(econ, h["to"], h["good"], float(h["units"]))
            econ_edicts._recompute_band(econ, h["to"], d, d_ord)
            n += 1
        else:
            left.append(h)
    state["castle_hauls"] = left
    return n


def _hops(conn, a, b):
    if a == b:
        return 0
    try:
        from db import merchant_travel as mt
        h = (mt.hop_table(conn).get("hops") or {}).get(a, {}).get(b)
        if h is None:
            h = (mt.hop_table(conn).get("hops") or {}).get(b, {}).get(a)
        return int(h) if h is not None else HAUL_UNKNOWN_HOPS
    except Exception:
        return HAUL_UNKNOWN_HOPS


def _pay(conn, econ, titles_held, dst, pence, why, key, d_ord):
    """Pay `pence` from the lord's pooled chest (his top title first, the lesser ones after) to
    `dst`; returns the pence paid (partial: a chest that cannot cover pays what it holds)."""
    left = int(pence)
    for tid in titles_held:
        if left <= 0:
            break
        left -= purse.transfer(conn, (purse.TITLE, tid), dst, left, why, partial=True,
                               key=f"{key}|{tid}", day_ord=d_ord, econ_st=econ)
    return int(pence) - left


def _chest(conn, titles_held):
    return sum(purse.balance(conn, (purse.TITLE, t)) for t in titles_held)


def weekly(conn, fe, state, d, d_ord, econ, titles, demesne):
    """The week's relief for every lord of two or more counties: grain lands that has reached its
    county, then each held county in need (by the lord's temperament) is sent grain from the nearest
    barn of his with a surplus, and, when no barn has any, bought of a neighbouring county's folk
    with the pooled chest. Returns {"tidings": [...]}; mutates econ and state in memory (the daily
    pass saves them)."""
    from db import finance_policy as fp
    out = {"tidings": [], "sent": [], "bought": []}
    deliver(conn, econ, state, d, d_ord)
    # when each county FIRST fell into need (dearth or famine): a send is late by how long it was there
    # (the band's own `band_since` restarts when dearth turns to famine)
    need_since = state.setdefault("castle_need", {})
    for c_ in sorted(need_since):
        if econ_band(econ, c_) not in (ec.BAND_DEARTH, ec.BAND_FAMINE):
            need_since.pop(c_, None)
    county_forts = fe._county_forts(conn)
    by_holder = {}
    for t in titles.values():
        if t.get("holder"):
            by_holder.setdefault(t["holder"], []).append(t)
    lords = []
    for holder in sorted(by_holder):
        held = sorted(by_holder[holder], key=lambda t: t["id"])
        top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
        counties, castles = castles_of(held, demesne, county_forts, "")
        if len(counties) < 2:
            continue
        seat = seat_for(fe, conn, top, held, demesne, county_forts)
        counties, castles = castles_of(held, demesne, county_forts, seat)
        # a barn per county that has a fort (the seat's among them)
        barns = [(county_forts[c], c) for c in counties if county_forts.get(c)]
        needy = [c for c in counties if econ_band(econ, c) in (ec.BAND_DEARTH, ec.BAND_FAMINE)]
        for c_ in needy:
            need_since.setdefault(c_, d_ord)
        if not needy:
            continue
        lords.append((holder, held, top, seat, counties, barns, needy))
    if not lords:
        return out
    from db import temperament
    vals = temperament.values_for(conn, [x[0] for x in lords])
    county_info = county_seed_info(
        conn, fin_state=state, econ=econ, titles=titles, demesne=demesne,
        county_forts=county_forts, vals_by_holder=vals,
        seats_by_holder={x[0]: x[3] for x in lords}, fe=fe,
    )
    for holder, held, top, seat, counties, barns, needy in lords:
        is_player = bool(top.get("is_player"))
        if is_player and fp.policy_of(state, top["id"]).get("focus", "accounts") != "accounts":
            continue                       # the player has put the steward's first care elsewhere
        triggers, wait_w, target = relief_terms(vals.get(holder), is_player)
        chest_t = [top["id"]] + [t["id"] for t in held if t["id"] != top["id"]]
        tier_n = fm.HOUSEHOLD_TIER.get(top["tier"], 2)
        seat_heads = fe._wage_quota(tier_n)[1]
        heads_of = {f: (seat_heads if f == seat else castle_heads()) for f, _c in barns}
        spare = {
            f: max(
                0,
                _econ.barn_food_pd(econ, f)
                - reserve_pd(heads_of[f])
                - barn_seed_reserve_pd(econ, f, county_info=county_info),
            )
            for f, _c in barns
        }
        for cid in sorted(needy, key=lambda c: (econ_band(econ, c) != ec.BAND_FAMINE, c)):
            if _is_cut(econ, cid):
                continue
            band = econ_band(econ, cid)
            rec = _econ.county(econ, cid)
            if band not in triggers:
                continue
            weeks_in = (d_ord - int(rec.get("band_since") or d_ord)) // 7
            if weeks_in < wait_w:
                continue
            weeks_need = (d_ord - int(need_since.get(cid, d_ord))) // 7
            want = need_pd(econ, cid, target, d) - in_transit(state, cid)
            if want < HAUL_MIN_PD:
                continue
            sent_pd = _send_from_barns(conn, econ, state, d, d_ord, holder, is_player, chest_t, barns,
                                       spare, cid, want, weeks_need, out)
            if sent_pd < want and band == ec.BAND_FAMINE and not any(v >= HAUL_MIN_PD for v in spare.values()):
                _buy_relief(conn, econ, state, d, d_ord, holder, is_player, chest_t, cid,
                            want - sent_pd, weeks_need, out)
    return out


def econ_band(econ, cid):
    return _econ.band_of(econ, cid)


def _send_from_barns(conn, econ, state, d, d_ord, holder, is_player, chest_t, barns, spare, cid, want,
                     weeks_in, out):
    """Send grain from the lord's barns (nearest first) to county `cid`, up to `want` person-days.
    The grain leaves the barn now, the carters are paid from the chest into the SOURCE county's
    folk_d, and it lands after the road (days by hops). Returns the person-days sent."""
    cands = sorted(((_hops(conn, c, cid), f, c) for f, c in barns if spare.get(f, 0) >= HAUL_MIN_PD),
                   key=lambda x: (x[0], x[1]))
    sent_total = 0
    for hops, fort, src_c in cands:
        if sent_total >= want:
            break
        if _is_cut(econ, src_c, fort) or _is_cut(econ, cid):
            continue
        if _econ.edict_active(econ, src_c, "forbid_export", d_ord) and src_c != cid:
            continue
        take_pd = min(want - sent_total, spare[fort])
        loads = _load_barn(econ, fort, take_pd)
        if not loads:
            continue
        eff = max(0.5, float(hops))
        cost = int(math.ceil(sum(u * ec.good_base_d(g) for g, u in loads.items()) * HAUL_PRICE_FRAC * eff))
        cost = max(1, cost)
        chest = _chest(conn, chest_t)
        if chest < cost:
            frac = chest / float(cost)             # a chest that cannot hire the carters sends less
            if frac * take_pd < HAUL_MIN_PD:
                for g, u in loads.items():
                    _econ.barn_give(econ, fort, g, u)
                continue
            for g, u in sorted(loads.items()):
                back = round(u * (1.0 - frac), 2)
                if back > 0:
                    _econ.barn_give(econ, fort, g, back)
                    loads[g] = round(u - back, 2)
            cost = chest
        paid = _pay(conn, econ, chest_t, (purse.FOLK, src_c), cost, f"Carters' hire: grain to {cid}",
                    f"haul|{fort}|{cid}|{d_ord}", d_ord)
        if paid <= 0:                                    # the carters could not be paid: the grain stays
            for g, u in loads.items():
                _econ.barn_give(econ, fort, g, u)
            continue
        pd = 0
        for g, u in sorted(loads.items()):
            if u <= EPS_U:
                continue
            pd += int(u * ec.good_food_pd(g))
            if src_c == cid:
                _econ.give(econ, cid, g, u)                  # his own barn, his own county: no road
            else:
                state.setdefault("castle_hauls", []).append(
                    {"id": f"{fort}|{cid}|{d_ord}|{g}", "lord": holder, "from": fort, "to": cid, "good": g,
                     "units": u, "due": d_ord + int(math.ceil(eff * HAUL_DAYS_PER_HOP))})
        if src_c == cid:
            from db import econ_edicts
            econ_edicts._recompute_band(econ, cid, d, d_ord)
        spare[fort] = max(0, spare[fort] - pd)
        sent_total += pd
        out["sent"].append({"lord": holder, "from": fort, "to": cid, "pd": pd, "cost_d": paid,
                            "weeks": weeks_in})
        _mark_send(econ, state, holder, is_player, cid, fort, d_ord, weeks_in)
        if is_player:
            n = _names(conn, [fort, cid])
            sacks = sum(loads.values())
            fp_line = (f"Your steward sent {sacks:g} sacks of grain from {n.get(fort, 'your barn')} to "
                       f"{n.get(cid, 'your county')}.")
            out["tidings"].append(fp_line)
            from db import finance_sweep as fsw
            fsw.push_tiding(state, fp_line)
    return sent_total


def _load_barn(econ, fort, pd):
    """Take `pd` person-days of food out of a barn, grain first (EAT_ORDER reversed keeps the
    flour and fish for the household). -> {good: units}."""
    loads, rem = {}, float(pd)
    for g in reversed(ec.EAT_ORDER):
        if rem <= 0.0:
            break
        if not ec.is_food(g):
            continue
        fpd = float(ec.good_food_pd(g))
        if fpd <= 0.0:
            continue
        have = float((_econ.barn(econ, fort).get(g, 0.0)) or 0.0)
        if have <= 0.0:
            continue
        took = _econ.barn_take(econ, fort, g, min(have, round(rem / fpd + 0.004, 2)))
        if took > 0.0:
            loads[g] = took
            rem -= took * fpd
    return loads


def _mark_send(econ, state, holder, is_player, cid, fort, d_ord, weeks_in, bought=False):
    """A send is the lord opening his barn (the hoard check reads these marks); one that came late
    (the county had been in need LATE_WEEKS or more) is the deed instead, once, by its fixed narration.
    A BOUGHT relief is never the deed (review comb b4): he had no grain to hoard, he spent his chest on a
    neighbour's - it only counts as help given. The deed also stamps the hoard marks econ_edicts.month_check
    reads, so the monthly check cannot record the same hoarding a second time while the haul is on the road."""
    marks = econ.setdefault("deed_marks", {})
    if weeks_in >= LATE_WEEKS and not is_player and not bought:
        from db import econ_edicts
        key = f"castle_late|{holder}|{cid}"
        last_hoard = max(int(marks.get(f"hoard_in_dearth|{holder}") or 0), int(marks.get(f"hoard_in_dearth:{holder}") or 0))
        if int(marks.get(key) or 0) + 180 <= d_ord and last_hoard + econ_edicts.HOARD_COOLDOWN_D <= d_ord:
            marks[key] = int(d_ord)
            for k in (f"hoard_in_dearth|{holder}", f"hoard_in_dearth:{holder}", f"hoard:{holder}", str(holder)):
                marks[k] = int(d_ord)
            econ_edicts._record_or_queue_deed(None, "hoard_in_dearth", holder, cid, fort, d_ord, True, econ,
                                              state, deed_id=f"deed_castle_late_{holder}_{cid}_{d_ord}",
                                              spread=True)
        return
    for k in (f"open_barn|{holder}", f"open_barn:{holder}", f"open_barn|{holder}|{cid}", f"open_barn|{cid}"):
        marks[k] = int(d_ord)


def _buy_relief(conn, econ, state, d, d_ord, holder, is_player, chest_t, cid, want_pd, weeks_in, out):
    """No barn of his has grain to spare and the county starves: the chest buys of the nearest
    neighbouring county with some (within three hops), paying that county's folk_d (who pays whom),
    the grain on the road for the days it takes."""
    from db import econ_edicts
    if _is_cut(econ, cid):
        return 0
    best = None
    for other in sorted((econ.get("counties") or {})):
        if other == cid or _is_cut(econ, other) or _econ.edict_active(econ, other, "forbid_export", d_ord):
            continue
        hops = _hops(conn, other, cid)
        if hops < 1 or hops > 3:
            continue
        good, spare_u, _s, _t, _g, o_band = econ_edicts._county_spare_food(econ, other, d)
        if not good or spare_u <= 0.0:
            continue
        key = (hops, -spare_u, other)
        if best is None or key < best[0]:
            best = (key, other, good, spare_u, hops)
    if best is None:
        return 0
    _k, src, good, spare_u, hops = best
    fpd = float(max(1, ec.good_food_pd(good)))
    want_u = min(spare_u, round(want_pd / fpd, 2))
    unit_cost = max(1.0, float(_econ.price_d(econ, src, good))) * econ_edicts.BUY_GRAIN_CARRIAGE_MULT
    chest = _chest(conn, chest_t)
    want_u = min(want_u, math.floor(chest / unit_cost * 100.0) / 100.0)
    if want_u * fpd < HAUL_MIN_PD:
        return 0
    cost = max(1, int(round(want_u * unit_cost)))
    # who pays whom, as trade does: the GRAIN comes out of the seller county's store, which is its
    # FOLK's (v2.19 B): they are paid its price less the market dues, which go to that county's Count
    # title; the carriage on top (CARRIAGE_MULT) goes to the carters, the same folk. A seller with no
    # title takes no dues; a lord who holds the seller title himself keeps them (his chest pays the rest).
    from db import merchant_travel as mt
    from db import tolls
    seller_t = tolls.county_title(conn, src)
    grain_d = min(cost, max(1, int(round(want_u * max(1.0, float(_econ.price_d(econ, src, good)))))))
    own = bool(seller_t) and seller_t in chest_t
    if chest < cost:
        return 0       # the pooled chest cannot cover the whole price: no coin moves without grain
    g_dues = mt.market_dues(grain_d, mt.dues_mult(conn, state, seller_t, src)) if seller_t else 0
    paid = _pay(conn, econ, chest_t, (purse.FOLK, src), grain_d - g_dues, f"Grain bought for {cid}",
                f"buy|{cid}|{d_ord}", d_ord)
    if paid <= 0:
        return 0       # nothing moved (the line was already struck): the sale does not happen
    frac = paid / float(grain_d - g_dues)
    if frac < 1.0:
        # a partial transfer cannot be unpaid: the grain taken is what was paid for, and the
        # carters and the dues are for that share only (fix2 E4)
        want_u = max(0.01, math.floor(want_u * frac * 100.0) / 100.0)
    if g_dues > 0 and not own:
        paid += _pay(conn, econ, chest_t, (purse.TITLE, seller_t), int(g_dues * frac),
                     f"Market dues: grain bought for {cid}", f"buydues|{cid}|{d_ord}", d_ord)
    carriage = cost - grain_d
    if frac < 1.0:
        carriage = int(carriage * frac)
    if carriage > 0:
        paid += _pay(conn, econ, chest_t, (purse.FOLK, src), carriage, f"Carters' hire: grain to {cid}",
                     f"buyhaul|{cid}|{d_ord}", d_ord)
    took = _econ.take(econ, src, good, want_u)
    econ_edicts._recompute_band(econ, src, d, d_ord)
    state.setdefault("castle_hauls", []).append(
        {"id": f"buy|{src}|{cid}|{d_ord}", "lord": holder, "from": src, "to": cid, "good": good,
         "units": took, "due": d_ord + hops * HAUL_DAYS_PER_HOP})
    out["bought"].append({"lord": holder, "from": src, "to": cid, "pd": int(took * fpd), "cost_d": paid})
    _mark_send(econ, state, holder, is_player, cid, src, d_ord, weeks_in, bought=True)
    if is_player:
        n = _names(conn, [src, cid])
        line = f"Your steward bought {took:g} sacks of grain of {n.get(src, 'a neighbour')} for {n.get(cid, 'your county')}."
        out["tidings"].append(line)
        from db import finance_sweep as fsw
        fsw.push_tiding(state, line)
    return int(took * fpd)


# ---------------------------------------------------------------------------
# The player's view and his appointment
# ---------------------------------------------------------------------------

def view(conn, state, pid, d):
    """The player's non-seat castles for the Household tab:
    [{fort_id, fort, county_id, county, castellan {cid, name, kind, since, standing_in}, candidates
    [{cid, name, relation, kind, age}], garrison {quota, present}, staff [...], guests [...],
    holder_since}]. Empty for a lord with one county."""
    from db import finance_engine as fe
    titles, _lieges, demesne = fe._bulk_world(conn)
    held = sorted((t for t in titles.values() if t.get("holder") == pid), key=lambda t: t["id"])
    if not held:
        return {"castles": []}
    top = max(held, key=lambda t: (_TIER_ORDER.get(t["tier"], 0), t["id"]))
    top = dict(top, is_player=True)
    county_forts = fe._county_forts(conn)
    seat = seat_for(fe, conn, top, held, demesne, county_forts)
    _counties, castles = castles_of(held, demesne, county_forts, seat)
    if not castles:
        return {"castles": []}
    resident = scan(conn, sorted({f for f, _c in castles} | ({seat} if seat else set())), d)
    names = _names(conn, [f for f, _c in castles] + [c for _f, c in castles])
    cas = state.get("castellans") or {}
    book = state.get("castle_book") or {}
    quota = castle_quota()
    taken = {cas[f]["cid"] for f, _c in castles if f in cas}
    cat = _catalog()
    chome = charge_homes(conn, resident)
    tcache = {}
    out = []
    for fort, cid in castles:
        rec = cas.get(fort) or {}
        keeper = rec.get("cid", "")
        cands = candidates(conn, state, d, pid, seat, resident, taken - {keeper})
        if keeper and not any(c_["cid"] == keeper for c_ in cands):
            # the keeper already lives at the castle, so the seat's scan misses him: he heads the list,
            # or the picker would show someone else selected and "Name castellan" would replace him
            cands.insert(0, {"cid": keeper, "name": rec.get("name", ""), "relation": "keeping it now",
                             "kind": _kind_of(rec), "age": None})
        residents = resident.get(fort, [])
        mine_ = [r for r in residents if is_staff_key(r["key"]) and r["cid"] != keeper
                 and not r["council"] and not attended_here(conn, fort, r, chome, {pid}, tcache)]
        present = {}
        for r in mine_:
            present[r["key"]] = present.get(r["key"], 0) + 1
        staff = [{"cid": r["cid"], "name": r["name"], "role": cat[r["key"]]["title"], "key": r["key"]}
                 for r in mine_]
        # the previous lord's family: the same filter month_plan sends home by - a noble of ANOTHER landed
        # house (kin of the player's own house are his dependants, not guests; a castellan's staff is staff)
        from db import portions as _pt
        guests = []
        for r in residents:
            if not r["noble"] or r["cid"] == keeper or r in mine_ or r["outlawed"]:
                continue
            head, _why = _pt.house_head_of(conn, r["cid"])
            if not head or head == pid:
                continue
            guests.append({"cid": r["cid"], "name": r["name"]})
        out.append({
            "fort_id": fort, "fort": names.get(fort, fort), "county_id": cid, "county": names.get(cid, cid),
            "castellan": ({"cid": keeper, "name": rec.get("name", ""), "kind": _kind_of(rec),
                           "since": rec.get("since", ""), "chosen_by": ("you" if rec.get("pick") == "player"
                                                                         else "your steward")}
                          if keeper else None),
            "candidates": cands,
            "garrison": {"quota": {"guard_sergeant": quota["guard_sergeant"], "guard": quota["guard"]},
                         "present": {"guard_sergeant": present.get("guard_sergeant", 0),
                                     "guard": present.get("guard", 0)}},
            "servants": {"quota": {k: quota[k] for k in CASTLE_SERVANTS},
                         "present": {k: present.get(k, 0) for k in CASTLE_SERVANTS}},
            # at board: the souls there now (the castellan, his staff, his guests), not the quota
            "wage_d": CASTELLAN_WAGE, "heads": (1 if keeper else 0) + len(mine_) + len(guests),
            "staff": staff, "guests": guests,
            "holder_since": int((book.get(fort) or {}).get("since") or 0),
        })
    return {"castles": out, "seat": seat}


def appoint(conn, state, pid, fort, cid, d):
    """The player names (or, with cid '', unnames) a castellan for one of his non-seat castles. The
    soul must be one of the candidates the view lists. He moves there at once; the wage binds at the
    next account. -> {"ok": bool, "reason": str}."""
    v = view(conn, state, pid, d)
    castle = next((c for c in v["castles"] if c["fort_id"] == fort), None)
    if not castle:
        return {"ok": False, "reason": "That is not one of your castles."}
    cas = state.setdefault("castellans", {})
    seat = v.get("seat") or ""
    if not cid:
        _send_home(conn, cas.pop(fort, None), pid, seat)
        return {"ok": True, "reason": "Your steward will name a castellan at the next account."}
    pick_ = next((c for c in castle["candidates"] if c["cid"] == cid), None)
    cur = cas.get(fort) or {}
    if not pick_ and cur.get("cid") != cid:
        return {"ok": False, "reason": "They cannot be named castellan."}
    info = pick_ or {"name": cur.get("name", ""), "kind": _kind_of(cur)}
    cas[fort] = {"cid": cid, "by": pid, "pick": "player", "since": f"{d.year:04d}-{d.month:02d}",
                 "name": info["name"], "told": True, "kind": info.get("kind") or ""}
    try:
        move_home(conn, cid, fort)
    except Exception as exc:
        print(f"[castellans] appointed {cid} not moved: {exc}")
    if cur.get("cid") and cur["cid"] != cid:
        if cur.get("by") == pid:
            _send_home(conn, cur, pid, seat)           # the keeper he replaces goes home to the seat
        elif cur.get("by"):
            # a keeper the castle's PREVIOUS lord named (the month has not yet turned him out):
            # he goes home to that lord's own seat (fix2 E8)
            old_seat = _seat_of_lord(conn, cur["by"])
            if old_seat and old_seat != fort:
                _send_home(conn, cur, cur["by"], old_seat)
    return {"ok": True, "reason": f"{info['name']} is castellan of {castle['fort']}."}


def _seat_of_lord(conn, holder):
    """The seat fort of a lord who is not the player's: his highest title's seat ('' when he holds
    none - a dead or landless lord has no house to send a keeper home to)."""
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.tier "
                           "ORDER BY t.id", {"c": holder})
        if not rows:
            return ""
        rank = {"King": 3, "Duke": 2, "Count": 1}
        best = max(rows, key=lambda r: (rank.get(r[1], 0), r[0]))
        from db import finance_engine as fe
        return fe._seat_fort(conn, best[0]) or ""
    except Exception:
        return ""


def _send_home(conn, old, pid, seat):
    """A castellan of this lord's who is replaced or unnamed goes home to the lord's seat (review comb b1). Left
    at the castle, a seat officer is counted as its staff and let go over the quota at the next account (evicted
    into a village), a kinsman is listed as the previous lord's guest, and a household knight drops out of the
    candidate list (it scans the seat). A man who is dead, an outlaw or has since come into a title is left
    where he is."""
    if not old or not old.get("cid") or old.get("by") != pid or not seat:
        return
    try:
        row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), "
                          "coalesce(c.outlawed, false)", {"c": old["cid"]})
        if not row or row[0][0] or row[0][1]:
            return
        titled = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN count(t)",
                       {"c": old["cid"]})
        if titled and int(titled[0][0] or 0) > 0:
            return
        move_home(conn, old["cid"], seat)
    except Exception as exc:
        print(f"[castellans] {old.get('cid')} not sent home: {exc}")
