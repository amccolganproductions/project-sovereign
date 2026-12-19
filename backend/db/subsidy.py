"""
subsidy — the king's subsidy: a fifteenth of the movable coin of his realm (economy epic M5, R11, D2).

A king (or an emperor) may ask his realm for a subsidy, but only with a CAUSE - never for a thin purse
alone. The causes (cause ids are strings; `causes_for` lists the ones open to a king today):
    "war:<war id>"                 he is fighting: a herald/raging WarNode names his title or an ally of his
    "ransom:<cid>:<since_day>"     he is a prisoner and the realm must raise his price
    "threat:<top>:<until>"         his intelligence senses a realm arming against him (ruler_ai.sensed_threat)
    "amb:<top>:<target>:<since>"   war ambition's chest or host stage (a war he is preparing)
One subsidy per cause (the cause id is the key), and one at a time per king (a second waits for the first to
close). The ask writes NO coin: it opens a record under finance_state["subsidy"]["asked"][cause]; the
collection runs from ruler_ai.after_commit, month by month (`collect`).

COLLECTION: 3 months, 1/45 of the purse each month (a fifteenth in all, taken off whatever stands there that
month), from
    - every county's folk_d in his realm (the realm = every Count title whose DE_FACTO liege chain, honouring
      independence, passes through his top title),
    - every living soul's Character.gold ABOVE a month of his station's usual income (soul_spend.INCOME_D;
      a trader keeps merchant_purse.SPEND_STAKE_D) - merchants included, children under soul_spend.MIN_AGE,
      the outlawed and the king himself excepted,
    - the CHURCH is exempt (its church_d is never touched) and so is the clergy (station "clergy"): it grants
      its own tenths, later.
Each county's coin goes first to its Count's title chest, who keeps a collector's twentieth and remits the
rest to the king's top title - unless the king holds that county himself (or it is vacant), when it goes
straight to him. Every pence moves by purse.transfer; nothing is minted or burnt.

COSTS, natural: each collection month adds SUBSIDY_UNREST to the unrest of every county that paid, and every
payer whose month's levy was at least RICH_DUE_D thinks the less of the king (OPINION_OF payer -> king).

DEED: `ask` mints `subsidy_levied` (once per cause; life_deeds.subsidy_levied). The PLAYER hears of it only by
a letter from the king's collector, sent once when the first collection month takes from his counties or purse.

MEMORY: finance_state["subsidy"] = {"asked": {cause: {"king", "top", "kind", "asked_day", "asked_m",
"done": [month keys], "closed": bool, "taken_d", "kept_d", "counties": {ctid: pence}}}}. Absent on an old
world: every reader defaults it.
"""
import datetime
import zlib

SHARE_DEN = 45               # a fifteenth in three months: 1/45 of the purse each month
MONTHS = 3
COLLECTOR_DEN = 20           # the Count keeps a twentieth of what his county pays
SUBSIDY_UNREST = 2           # unrest added to a county in each month it pays (sim-tuned)
RICH_DUE_D = 10              # a payer whose month's levy is this much or more (pence) resents it (sim-tuned)
RICH_OPINION = -1            # ... by this much toward the king, each collection month
SOUL_GOLD_MIN = 46           # nobody holds a levy of a whole penny below this (45 plus the smallest keep)
CAUSE_KINDS = ("war", "ransom", "host", "chest")
KINGS = ("King", "Emperor")
CAUSE_NOUN = {"war": "a fifteenth for a war", "ransom": "a fifteenth for a ransom",   # the deed's `what:` (noun phrase)
              "host": "a fifteenth against a threat", "chest": "a fifteenth against a threat"}


def h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _day_ord(day):
    if isinstance(day, datetime.datetime):
        return day.date().toordinal()
    if isinstance(day, datetime.date):
        return day.toordinal()
    return int(day)


def _mkey(d_ord):
    d = datetime.date.fromordinal(int(d_ord))
    return f"{d.year:04d}-{d.month:02d}"


def _store(state):
    s = state.get("subsidy")
    if not isinstance(s, dict):
        s = state["subsidy"] = {}
    a = s.get("asked")
    if not isinstance(a, dict):
        s["asked"] = {}
    return s


def active(state):
    """{cause: record} of the subsidies still being collected."""
    asked = ((state or {}).get("subsidy") or {}).get("asked") or {}
    return {k: v for k, v in sorted(asked.items()) if isinstance(v, dict) and not v.get("closed")}


# ---------------------------------------------------------------------------
# Causes, and may he ask
# ---------------------------------------------------------------------------

def causes_for(conn, king_cid, day, state, *, wars=None, war_st=None):
    """[{"id", "kind", "label"}] of the causes open to `king_cid` today (kind: war | ransom | host | chest),
    best first. Empty for a soul who is not a king or emperor."""
    from db import lieges, war_engine
    d_ord = _day_ord(day)
    top = lieges.top_title(conn, king_cid)
    tier = lieges.top_tier_of(conn, king_cid)
    if not top or tier not in KINGS:
        return []
    out = []
    if wars is None:
        wars = war_engine.active_wars(conn)
    for w in wars:
        if top in war_engine.side_tops(w, "attacker") or top in war_engine.side_tops(w, "defender"):
            out.append({"id": f"war:{w['id']}", "kind": "war", "label": "he is at war"})
    try:
        from db import dungeon
        e = dungeon.edge_of(conn, king_cid)
        if e and dungeon._alive(conn, king_cid):
            out.append({"id": f"ransom:{king_cid}:{int(e[2])}", "kind": "ransom", "label": "his ransom"})
    except Exception:
        pass
    from db import ruler_ai
    until = int((((state or {}).get(ruler_ai.STATE_KEY) or {}).get("rulers") or {}).get(top, {})
                .get("threat_until") or 0)
    if until > d_ord:
        out.append({"id": f"threat:{top}:{until}", "kind": "host", "label": "a realm arms against him"})
    if war_st is None:
        try:
            war_st = war_engine._load_state(conn)
        except Exception:
            war_st = {}
    amb = war_engine.ambition_of(war_st, top)
    if amb and amb.get("stage") in ("chest", "host"):
        out.append({"id": f"amb:{top}:{amb.get('target_top', '')}:{int(amb.get('since') or 0)}",
                    "kind": amb["stage"], "label": "the war he is preparing"})
    return out


def can_ask(conn, king_cid, cause, day, state, *, wars=None, war_st=None):
    """May `king_cid` ask the realm for a subsidy on `cause` (an id from `causes_for`)? ->
    {"ok", "reason", "cause", "kind"}; `reason` is why not: "not_a_king" | "no_cause" | "already_asked" |
    "collecting" (another of his is still being gathered) | "no_realm" | "" when ok. With cause None the best
    open cause is meant."""
    from db import lieges
    top = lieges.top_title(conn, king_cid) if king_cid else None
    if not top or lieges.top_tier_of(conn, king_cid) not in KINGS:
        return {"ok": False, "reason": "not_a_king", "cause": cause, "kind": ""}
    open_ = causes_for(conn, king_cid, day, state, wars=wars, war_st=war_st)
    asked = _store(state)["asked"]
    pick = None
    for c in open_:
        if cause is None and c["id"] not in asked or c["id"] == cause:
            pick = c
            break
    if pick is None:
        return {"ok": False, "reason": "no_cause", "cause": cause, "kind": ""}
    if pick["id"] in asked:
        return {"ok": False, "reason": "already_asked", "cause": pick["id"], "kind": pick["kind"]}
    if any(r.get("top") == top for r in active(state).values()):
        return {"ok": False, "reason": "collecting", "cause": pick["id"], "kind": pick["kind"]}
    if not realm_counties(conn, top):
        return {"ok": False, "reason": "no_realm", "cause": pick["id"], "kind": pick["kind"]}
    return {"ok": True, "reason": "", "cause": pick["id"], "kind": pick["kind"]}


def ask(conn, king_cid, cause, day, state, *, wars=None, war_st=None):
    """The king asks. Opens the record (no coin moves now: `collect` strikes it from the next month on).
    -> the can_ask answer, with "ok" False and nothing written when he may not."""
    v = can_ask(conn, king_cid, cause, day, state, wars=wars, war_st=war_st)
    if not v["ok"]:
        return v
    from db import lieges
    d_ord = _day_ord(day)
    top = lieges.top_title(conn, king_cid)
    _store(state)["asked"][v["cause"]] = {
        "king": king_cid, "top": top, "kind": v["kind"], "asked_day": d_ord, "asked_m": _mkey(d_ord),
        "done": [], "closed": False, "taken_d": 0, "kept_d": 0, "counties": {}}
    try:
        from db import life_deeds
        life_deeds.subsidy_levied(conn, king_cid, CAUSE_NOUN.get(v["kind"], "a fifteenth for the realm"),
                                  d_ord, cause_key=v["cause"])
    except Exception as exc:
        print(f"[subsidy] deed skipped: {exc}")
    return v


def decide_npc(conn, king_cid, vals, state, day, *, wars=None, war_st=None):
    """An NPC king's monthly choice -> a cause id to ask on, or None. By temperament: a keyed roll per
    (king, cause, month) at 0.2 + greed/200 + rationality/400 (0.05..0.95); a cautious king (boldness under 0)
    asks only at war, for his ransom or at the host stage, never at the chest stage. Ask with `ask`."""
    d_ord = _day_ord(day)
    for c in causes_for(conn, king_cid, d_ord, state, wars=wars, war_st=war_st):
        if c["id"] in _store(state)["asked"]:
            continue
        if c["kind"] == "chest" and int((vals or {}).get("boldness", 0) or 0) < 0:
            continue
        g = int((vals or {}).get("greed", 0) or 0)
        r = int((vals or {}).get("rationality", 0) or 0)
        p = max(0.05, min(0.95, 0.2 + g / 200.0 + r / 400.0))
        if h01(f"subsidy|{king_cid}|{c['id']}|{_mkey(d_ord)}") < p:
            return c["id"]
    return None


# ---------------------------------------------------------------------------
# The realm, and the collection
# ---------------------------------------------------------------------------

def realm_counties(conn, top):
    """{county title id: {"loc": county location id, "holder": living holder or None}} of every Count title
    whose de facto liege chain passes through title `top`. One bulk read."""
    from db import lieges
    caps = {}
    for tid, loc in _rows(conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(l:LocationNode) "
                                "RETURN t.id, l.id ORDER BY t.id, l.id"):
        caps.setdefault(tid, loc)
    up = {}
    for a, b in _rows(conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
                            "RETURN a.id, b.id ORDER BY a.id, b.id"):
        up.setdefault(a, b)
    free = lieges._free(conn, set(up) | set(caps))
    out = {}
    for tid in sorted(caps):
        cur, seen, hit = tid, {tid}, False
        for _ in range(6):
            if cur in free:
                break
            nxt = up.get(cur)
            if not nxt or nxt in seen:
                break
            if nxt == top:
                hit = True
                break
            seen.add(nxt)
            cur = nxt
        if hit:
            out[tid] = {"loc": caps[tid], "holder": None}
    if out:
        for tid, h in _rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                  f"WHERE t.id IN $ids AND {lieges._alive('h')} RETURN t.id, h.id ORDER BY t.id, h.id",
                            {"ids": sorted(out)}):
            if out[tid]["holder"] is None:
                out[tid]["holder"] = h
    return out


def _soul_levies(conn, d_ord, skip_cid):
    """[(cid, county loc, due, rich)] one month's levy on every taxable soul, by id: 1/45 of the purse above a
    month of his station's usual income. The county is his home's, else where he stands."""
    from db import soul_spend, merchant_purse
    from db.schedule_model import CLERGY_ROLES
    d = datetime.date.fromordinal(int(d_ord))
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                       "AND coalesce(c.outlawed, false) = false AND coalesce(c.gold, 0) >= $f "
                       "RETURN c.id, c.dob, c.roles, coalesce(c.is_noble, false), coalesce(c.home_id, ''), "
                       "coalesce(c.council_of, ''), coalesce(c.gold, 0) ORDER BY c.id", {"f": SOUL_GOLD_MIN})
    try:
        from db import errand_journey as _ej_sub
        escrowed = _ej_sub.escrowed_coin(conn)
    except Exception:
        escrowed = {}
    cand = []
    for cid, dob, roles, noble, home, council, gold in rows:
        if cid == skip_cid:
            continue
        if dob is not None:
            try:
                if int((d - (dob.date() if hasattr(dob, "date") else dob)).days // 365.25) < soul_spend.MIN_AGE:
                    continue
            except Exception:
                pass
        roles = [str(r) for r in (roles or [])]
        if set(roles) & CLERGY_ROLES:
            continue                                  # the church grants its own tenths
        st = soul_spend.station_of(roles, bool(noble), bool(council))
        if st == "clergy":
            continue
        keep = int(merchant_purse.SPEND_STAKE_D) if st == "merchant" else int(soul_spend.INCOME_D.get(st, 8))
        own_gold = max(0, int(gold) - int(escrowed.get(cid, 0)))
        due = (own_gold - keep) // SHARE_DEN
        if due >= 1:
            cand.append((cid, home, due))
    if not cand:
        return []
    homes = sorted({h for _c, h, _d in cand if h})
    county_of = {}
    if homes:
        for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) "
                                   "WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": homes}):
            county_of.setdefault(loc, co)
        for loc, in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id ORDER BY l.id",
                          {"l": homes}):
            county_of[loc] = loc
    lost = sorted(c for c, h, _d in cand if not county_of.get(h))
    where = {}
    if lost:
        for cid, loc in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE c.id IN $i "
                                    "RETURN c.id, l.id ORDER BY c.id, l.id", {"i": lost}):
            where.setdefault(cid, loc)
        locs = sorted(set(where.values()) - set(county_of))
        if locs:
            for loc, co in _rows(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS*1..6]->(l:LocationNode) "
                                       "WHERE l.id IN $l RETURN l.id, co.id ORDER BY l.id, co.id", {"l": locs}):
                county_of.setdefault(loc, co)
            for loc, in _rows(conn, "MATCH (l:LocationNode {type: 'County'}) WHERE l.id IN $l RETURN l.id ORDER BY l.id",
                              {"l": locs}):
                county_of[loc] = loc
    out = []
    for cid, home, due in cand:
        co = county_of.get(home) or county_of.get(where.get(cid, ""), "")
        if co:
            out.append((cid, co, due, due >= RICH_DUE_D))
    return out


def collect(conn, state, day, econ_st):
    """The month's collection for every open subsidy (the caller saves `state` and `econ_st`). Idempotent per
    cause and month; the first month is the one AFTER the ask. -> [{"cause", "taken_d", "kept_d"}]."""
    from db import purse, lieges, life_deeds
    d_ord = _day_ord(day)
    mkey = _mkey(d_ord)
    out = []
    for cause, rec in active(state).items():
        if mkey <= rec.get("asked_m", "") or mkey in rec.get("done", []):
            continue
        top = rec.get("top")
        if not _title_is_crown(conn, top):
            rec["closed"] = True                      # the crown is gone: nothing left to collect for
            continue
        king = lieges.holder_of(conn, top)            # the crown's present head (a successor inherits the levy)
        realm = realm_counties(conn, top)
        paid_by = {}                                  # county title -> pence that reached its collector
        pid = life_deeds._player(conn)
        lost = 0                                      # pence that REALLY left the player's hands for the crown
        rich = []
        souls = _soul_levies(conn, d_ord, king)
        by_loc = {v["loc"]: tid for tid, v in realm.items()}

        def dest_of(ctid):
            h = realm[ctid]["holder"]
            return ("title", top) if not h or h == king else ("title", ctid)

        for cid, loc, due, is_rich in souls:
            ctid = by_loc.get(loc)
            if ctid is None:
                continue
            got = purse.transfer(conn, ("char", cid), dest_of(ctid), due, "the king's subsidy", partial=True,
                                 key=f"sub|{cause}|{mkey}|c|{cid}", day_ord=d_ord, econ_st=econ_st)
            if got > 0:
                paid_by[ctid] = paid_by.get(ctid, 0) + got
                if cid == pid and realm[ctid]["holder"] != pid:
                    lost += got                       # coin into his own county's chest was not taken from him
                if is_rich:
                    rich.append(cid)
        counties = (econ_st or {}).get("counties") or {}
        for ctid in sorted(realm):
            loc = realm[ctid]["loc"]
            rec_c = counties.get(loc)
            due = int((rec_c or {}).get("folk_d") or 0) // SHARE_DEN if isinstance(rec_c, dict) else 0
            if due >= 1:
                got = purse.transfer(conn, ("folk", loc), dest_of(ctid), due, "the king's subsidy", partial=True,
                                     key=f"sub|{cause}|{mkey}|f|{loc}", day_ord=d_ord, econ_st=econ_st)
                if got > 0:
                    paid_by[ctid] = paid_by.get(ctid, 0) + got
        taken = kept = 0
        unrest = state.setdefault("unrest", {})
        for ctid in sorted(paid_by):
            total = paid_by[ctid]
            if dest_of(ctid) != ("title", top):
                keep = total // COLLECTOR_DEN         # the collector's twentieth stays with the Count
                give = total - keep
                if give > 0:
                    give = purse.transfer(conn, ("title", ctid), ("title", top), give, "the king's subsidy",
                                          partial=True, key=f"sub|{cause}|{mkey}|r|{ctid}", day_ord=d_ord,
                                          econ_st=econ_st)
                kept += total - give
                taken += give
                if give > 0 and realm[ctid]["holder"] == pid:
                    lost += give                      # the Count's chest sent it up to the crown
            else:
                taken += total
            rec["counties"][ctid] = int(rec["counties"].get(ctid, 0)) + total
            unrest[ctid] = min(100, int(unrest.get(ctid, 0)) + SUBSIDY_UNREST)
        if king:
            from db import finance_engine as fe
            for cid in rich:
                fe._bump_opinion(conn, cid, king, RICH_OPINION)
        if not rec["done"]:
            _tell_player_levy(conn, cause, rec, king, lost)
        rec["done"].append(mkey)
        rec["taken_d"] = int(rec.get("taken_d", 0)) + taken
        rec["kept_d"] = int(rec.get("kept_d", 0)) + kept
        if len(rec["done"]) >= MONTHS:
            rec["closed"] = True
        out.append({"cause": cause, "taken_d": taken, "kept_d": kept})
    return out


def _tell_player_levy(conn, cause, rec, king, lost):
    """The levy's first collection month: if coin REALLY left the player's hands (`lost`, tallied by collect():
    what his purse paid into the realm and what his county chest sent up to the crown - never a due that was
    not paid, never the levy of a king of another realm), the king's collector writes to him ONCE (a word with
    the deed on it, never a toast; later months say nothing)."""
    try:
        from db import life_deeds, word, finance_model
        pid = life_deeds._player(conn)
        if not pid or not king or pid == king:
            return
        mine = int(lost or 0)
        if mine <= 0:
            return
        noun = CAUSE_NOUN.get(rec.get("kind"), "a fifteenth for the realm")
        fact = (f"{word.tok(king)}'s collector has begun the king's subsidy, {noun}, "
                f"and this month he took {finance_model.fmt_lsd(int(mine))} from the player's lands and purse; "
                f"two more months of it will follow.")
        did = f"deed_subsidy_levied_{life_deeds._h(f'{king}|{cause}')}"
        life_deeds.tell_player(conn, "subsidy_levied", [fact], life_deeds.location_of(conn, king),
                               deed_id=did, sender=king, scope="far")
    except Exception as exc:
        print(f"[subsidy] word of the levy skipped: {exc}")


def _title_is_crown(conn, top):
    rows = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": top or ""})
    return bool(rows) and rows[0][0] in KINGS


def player_open_cause(conn, pid, day, state=None):
    """Pure reader: best askable subsidy cause for player King/Emperor `pid`, or None."""
    if not pid: return None
    from db import finance_engine as fe, lieges
    v = can_ask(conn, pid, None, day, dict((fe._load_state(conn) if state is None else state) or {}))
    if not v.get("ok"): return None
    return {"cause": v["cause"], "kind": v["kind"], "noun": CAUSE_NOUN.get(v["kind"], "a fifteenth for the realm"), "top": lieges.top_title(conn, pid) or ""}


def councillor_resistance(conn, king_cid, seated=()):
    """Rich or greedy lay councillors naturally resist a King's Fifteenth motion."""
    if not king_cid: return []
    from db import merchant_purse, soul_spend, temperament
    from db.schedule_model import CLERGY_ROLES
    cids = sorted({str(c) for c in (seated or ()) if c and c != king_cid}) or [
        r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.council_of = $p AND coalesce(c.is_dead, false) = false "
                                  "RETURN c.id ORDER BY c.id", {"p": king_cid}) if r and r[0] != king_cid]
    if not cids: return []
    vals_all, out = temperament.values_for(conn, cids) or {}, []
    for cid, roles, noble, gold in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.gold, 0) ORDER BY c.id", {"ids": cids}):
        rlist = [str(r) for r in (roles or [])]
        st = soul_spend.station_of(rlist, bool(noble), True)
        if (set(rlist) & CLERGY_ROLES) or st == "clergy": continue
        keep = int(merchant_purse.SPEND_STAKE_D) if st == "merchant" else int(soul_spend.INCOME_D.get(st, 8))
        if (int(gold or 0) - keep) // SHARE_DEN >= RICH_DUE_D:
            out.append({"cid": cid, "side": "against", "why": "their own purse stands to pay heavily under the fifteenth"})
        elif int((vals_all.get(cid) or {}).get("greed", 0) or 0) >= 25:
            out.append({"cid": cid, "side": "against", "why": "begrudges the crown a fifteenth of the realm's coin"})
    return out
