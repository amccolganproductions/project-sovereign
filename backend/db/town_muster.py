"""TOWN MUSTER YARD (Living Towns P6): inspect a held county's muster and raise
muster-yard companies at a town Barracks when its sergeant is present.

Rules:
  * Presence-gated on the lord's LIVE location (`spot`, resolved from the live
    room map or `LOCATED_IN`): he must stand inside the town `Barracks` (or
    `Muster Yard` structure) itself or a room it `CONTAINS` (Kuzu Law 3).
  * County ownership: the lord must personally hold the `Count` title of the
    county the settlement sits in; another lord's county is refused with a
    reason and reveals none of that lord's roll.
  * Sergeant present & yard open: a living `Watch Sergeant` (with `Guard
    Sergeant` fallback for undoctored worlds) belonging to the barracks must
    currently stand inside it (live `locations` respected when present), and
    the yard must not be shut for the night (`world_clock.household_night`) or
    under leaguer (`war_leaguer.place_locked` / `trade_catalog.trade_frozen`).
  * One read path: county levy share / people, raised companies, company kinds,
    and hire options (with `why_not` reasons when blocked) all come through
    `military_api`'s own helpers — no parallel query path.
  * Recruitment calls `finance_military.hire_company` with the parent
    `Settlement` id as `home_loc_id` (never the `Structure` id, since
    `_WORK_SITE_TYPES['muster_yard'] == ('Settlement',)`), and only allows
    company kinds opened by `muster_yard` (`spears`, `bows` — never `horse`).
  * No drilling (no XP mechanic exists).
"""
import json

from db import purse
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

MUSTER_SUBCATS = ("Barracks", "Muster Yard")
SERGEANT_ROLES = ("watch sergeant", "guard sergeant")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _blob_of(raw):
    try:
        b = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        return {}
    return b if isinstance(b, dict) else {}


def _ancestry(conn, node_id, max_hops=8):
    """CONTAINS chain leaf->root (`node_id` first), walked in Python (Kuzu Laws 2 & 3)."""
    chain, cur = [], node_id
    while cur and cur not in chain and len(chain) < max_hops:
        chain.append(cur)
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(l:LocationNode {id: $id}) "
                        "RETURN p.id ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return chain


def _inside_nodes(conn, structure_id):
    """The Structure and every interior node it CONTAINS (up to 3 hops)."""
    inside = {structure_id}
    frontier = [structure_id]
    for _ in range(3):
        if not frontier:
            break
        nxt = []
        for nid in frontier:
            for (child_id,) in _rows(
                    conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(r:LocationNode) "
                          "WHERE NOT r.type IN ['AssetPoint', 'Window'] "
                          "RETURN r.id ORDER BY r.id", {"p": nid}):
                if child_id not in inside:
                    inside.add(child_id)
                    nxt.append(child_id)
        frontier = nxt
    return inside


def muster_yard_kinds():
    """Company kinds that a `muster_yard` war work can raise (`spears`, `bows`)."""
    from db import finance_military as fmil
    return tuple(k for k, v in fmil.COMPANY_KINDS.items()
                 if "muster_yard" in (v.get("needs_work") or ()))


def yard_at(conn, spot, structure_id=""):
    """Resolve the town Barracks / Muster Yard the lord stands in.
    Returns `(yard_dict, "", "")` or `(None, code, reason)`."""
    req_sid = (structure_id or "").strip()
    if not spot:
        return None, "not_here", "You must be inside the barracks."
    chain = _ancestry(conn, spot)
    if req_sid:
        if req_sid not in chain:
            return None, "not_here", "You must be inside the barracks."
        srow = _one(conn, "MATCH (s:LocationNode {id: $s}) "
                          "RETURN s.type, coalesce(s.name, ''), s.blob",
                    {"s": req_sid})
        if not srow or srow[0] != "Structure":
            return None, "not_barracks", "This is not a barracks."
        sid, sname, blob = req_sid, srow[1], _blob_of(srow[2])
        subcat = blob.get("charter_subcategory") or ""
        if subcat not in MUSTER_SUBCATS:
            return None, "not_barracks", "This is not a barracks."
    else:
        sid, sname, blob, subcat = "", "", {}, ""
        for nid in chain:
            srow = _one(conn, "MATCH (n:LocationNode {id: $id}) "
                              "RETURN n.type, coalesce(n.name, ''), n.blob",
                        {"id": nid})
            if srow and srow[0] == "Structure":
                sid, sname, blob = nid, srow[1], _blob_of(srow[2])
                subcat = blob.get("charter_subcategory") or ""
                break
        if not sid or subcat not in MUSTER_SUBCATS:
            return None, "not_here", "You are not at a barracks."

    up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) "
                    "RETURN p.id, p.type, coalesce(p.name, '') ORDER BY p.id LIMIT 1",
              {"s": sid})
    if not up or up[1] != "Settlement":
        return None, "not_settlement", "Only a chartered town or city keeps a muster yard."
    settlement_id, settlement_name = up[0], up[2] or up[0]

    county_id, county_name = "", ""
    cur = settlement_id
    for _ in range(4):
        crow = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
                          "RETURN p.id, p.type, coalesce(p.name, '') ORDER BY p.id LIMIT 1",
                    {"id": cur})
        if not crow:
            break
        if crow[1] == "County":
            county_id, county_name = crow[0], crow[2] or crow[0]
            break
        cur = crow[0]
    if not county_id:
        return None, "no_county", "This town sits in no county."

    return {
        "structure_id": sid,
        "name": sname or "Barracks",
        "subcat": subcat,
        "settlement_id": settlement_id,
        "settlement_name": settlement_name,
        "county_id": county_id,
        "county_name": county_name,
    }, "", ""


def held_county_title(conn, pid, county_id):
    """The `Count` title for `county_id` if `pid` personally holds it, else None."""
    if not pid or not county_id:
        return None
    from db import manpower
    tid = manpower.title_of_county(conn, county_id)
    if tid and _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                          "(t:TitleNode {id: $t}) RETURN t.id",
                    {"c": pid, "t": tid}):
        return tid
    return None


def book_title(conn, county_title_id):
    """The ONE title a yard company belongs to: the title the Military book and the war
    engine read companies from (`war_engine._player_war_title`), not the county's Count
    title unless that is also the lord's top title (towns-m2m6 F1: a duke's or king's
    town-raised company must not vanish from the book, nor slip its slot cap)."""
    try:
        from db import war_engine as we
        _pw, top, _wk = we._player_war_title(conn)
    except Exception:
        top = None
    return top or county_title_id


def sergeant_of(conn, structure_id, locations=None):
    """The living Watch Sergeant (fallback Guard Sergeant) currently inside
    `structure_id` (or one of its rooms). Returns `{cid, name, role}` or None."""
    if not structure_id:
        return None
    inside = _inside_nodes(conn, structure_id)
    cands = {}
    if _wp is not None:
        for w in _wp.workers_at(conn, structure_id):
            cands[w["id"]] = (w.get("name") or "", list(w.get("roles") or []), structure_id)
    for nid in sorted(inside):
        for cid, cname, roles in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(n:LocationNode {id: $n}) "
                      "WHERE coalesce(c.is_dead, false) = false "
                      "RETURN c.id, coalesce(c.name, ''), c.roles ORDER BY c.id",
                {"n": nid}):
            cands.setdefault(cid, (cname, list(roles or []), nid))
    if isinstance(locations, dict):
        for cid, loc in sorted(locations.items()):
            if loc in inside and cid not in cands:
                row = _one(conn, "MATCH (c:Character {id: $c}) "
                                 "WHERE coalesce(c.is_dead, false) = false "
                                 "RETURN coalesce(c.name, ''), c.roles",
                           {"c": cid})
                if row:
                    cands[cid] = (row[0], list(row[1] or []), loc)

    ranked = []
    away = None
    for cid, (cname, roles, db_loc) in cands.items():
        rlow = {str(r).strip().lower() for r in roles}
        if not (rlow & set(SERGEANT_ROLES)):
            continue
        # F27: a gaoled, outlawed or away-on-a-journey sergeant staffs no yard (the same checks the
        # mill's miller and the customs officer pass: cogs._char_status / cogs._away_cids)
        if away is None:
            from db import cogs, econ
            away = cogs._away_cids(conn)
            today_ord = int(econ.world_date(conn)[0])
        if cid in away:
            continue
        _alive, _avail, _nm = cogs._char_status(conn, cid, today_ord)
        if not _alive or not _avail:
            continue
        live_loc = (locations.get(cid)
                    if isinstance(locations, dict) and locations.get(cid)
                    else db_loc)
        if live_loc not in inside:
            continue
        is_watch = "watch sergeant" in rlow
        ranked.append((0 if is_watch else 1, cid, cname,
                       "Watch Sergeant" if is_watch else "Guard Sergeant"))
    if not ranked:
        return None
    ranked.sort(key=lambda t: (t[0], t[1]))
    _, cid, cname, role = ranked[0]
    return {"cid": cid, "name": cname or role, "role": role}


def closed_reason(conn, yard):
    """`(code, reason)` when the barracks is shut for the night or besieged, else `("", "")`."""
    import world_clock
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if row and row[0] is not None:
        d = row[0].date() if hasattr(row[0], "date") else row[0]
        minute = 480 if row[1] is None else int(row[1])
        if world_clock.household_night(d, minute):
            return "night", "The muster yard is shut for the night."
    try:
        from db import trade_catalog as tc
        frozen = tc.trade_frozen(conn, yard["settlement_id"])
        if frozen:
            return "besieged", str(frozen)
    except Exception:
        pass
    try:
        from db import war_leaguer as wl
        if wl.place_locked(conn, yard["settlement_id"]):
            return ("besieged",
                    "The county is under leaguer; no company can be mustered in the town.")
    except Exception:
        pass
    return "", ""


def open_yard(conn, pid, spot, structure_id="", locations=None):
    """Gate helper shared by `state_for` and `recruit`.
    Returns `(yard_dict_or_None, error_code, error_reason)`."""
    if not pid:
        return None, "no_player", "No player character."
    yard, code, why = yard_at(conn, spot, structure_id=structure_id)
    if not yard:
        return None, code, why
    title_id = held_county_title(conn, pid, yard["county_id"])
    sergeant = sergeant_of(conn, yard["structure_id"], locations=locations)
    if not title_id:
        return ({**yard, "held": False, "sergeant": sergeant},
                "not_your_county", "That county is not yours to muster.")
    if not sergeant:
        return ({**yard, "held": True, "title_id": title_id, "sergeant": None},
                "no_sergeant", "The watch sergeant is not in the yard.")
    shut_code, shut_why = closed_reason(conn, yard)
    if shut_code:
        return ({**yard, "held": True, "title_id": title_id, "sergeant": sergeant},
                shut_code, shut_why)
    return ({**yard, "held": True, "title_id": title_id, "sergeant": sergeant},
            "", "")


def shown_officer(conn, pid, officer):
    """The officer as the lord may name him (F27): an unmet sergeant is a stranger's descriptor,
    never his name (name_knowledge.perceived_npc, as the miller is shown)."""
    if not isinstance(officer, dict) or not officer.get("cid"):
        return officer
    try:
        from db import name_knowledge
        shown = name_knowledge.perceived_npc(conn, pid, officer["cid"], officer.get("name") or "",
                                             roles=[officer.get("role") or ""])
        return {**officer, "name": str(shown.get("name") or ""), "known": bool(shown.get("known"))}
    except Exception:
        return {**officer, "name": officer.get("role") or "", "known": False}


def state_for(conn, pid, spot, structure_id="", locations=None):
    """Payload for `GET /api/muster/state?structure_id=`."""
    yard, code, why = open_yard(conn, pid, spot, structure_id=structure_id,
                                locations=locations)
    if yard is None:
        return {
            "ok": False,
            "here": False,
            "not_here": True,
            "open": False,
            "code": code,
            "reason": why,
        }
    base = {
        "structure_id": yard["structure_id"],
        "name": yard["name"],
        "settlement_id": yard["settlement_id"],
        "settlement_name": yard["settlement_name"],
        "town": yard["settlement_name"],
        "county_id": yard["county_id"],
        "county_name": yard["county_name"],
        "sergeant": shown_officer(conn, pid, yard.get("sergeant")),
    }
    if code:
        return {
            "ok": False,
            "here": True,
            "open": False,
            "held": bool(yard.get("held")),
            "code": code,
            "reason": why,
            **base,
        }

    import military_api as ma
    from db import finance_engine as fe, finance_military as fmil, war_engine as we

    fstate = fe._load_state(conn)
    county_title = yard["title_id"]
    title_id = book_title(conn, county_title)
    county_row = ma.county_muster_row(conn, county_title, fstate)
    retinue, companies, slots_free = ma.title_companies_view(
        conn, title_id, fstate, county_id=yard["county_id"])
    if county_title != title_id:
        # companies an older yard hired onto the county's own title stay visible
        _r2, extra, _ = ma.title_companies_view(
            conn, county_title, fstate, county_id=yard["county_id"])
        seen = {c["id"] for c in companies}
        for c in extra:
            if c["id"] not in seen:
                companies.append(c)
                seen.add(c["id"])
    raw_by_id = {c.get("id"): c for t_ in {title_id, county_title}
                 for c in fmil._companies(fstate, t_)}
    for card in companies:
        rc = raw_by_id.get(card.get("id")) or {}
        card["readiness"] = round(float(rc.get("readiness", fmil.DEFAULT_READINESS)), 3)
        card["bound_count"] = len(rc.get("member_cids") or ())

    kinds = muster_yard_kinds()
    hire_options = ma._hire_options(
        conn, title_id, fstate,
        include_blocked=True,
        county_id=yard["county_id"],
        home_loc=yard["settlement_id"],
        kinds=kinds,
    )
    people = (county_row or {}).get("people") or {}
    shares = people.get("shares") or {}
    target = people.get("target") or {}
    treasury = int((retinue or {}).get("treasury")
                   if retinue is not None and "treasury" in retinue
                   else purse.balance(conn, (purse.TITLE, title_id)))
    return {
        "ok": True,
        "here": True,
        "open": True,
        "held": True,
        "code": "",
        "reason": "",
        "title_id": title_id,
        **base,
        "county": county_row,
        "levy_share": int(shares.get("arms", 0)),
        "levy_target": int(target.get("arms", 0)),
        "levy_pool": int(people.get("levy_pool", 0)),
        "companies": companies,
        "company_kinds": ma.company_kinds_view(kinds=kinds),
        "hire_options": hire_options,
        "slots_free": int(slots_free),
        "treasury": treasury,
    }


def recruit(conn, pid, spot, structure_id="", kind="", locations=None):
    """Act for `POST /api/muster/recruit` — raises a muster-yard company at the
    parent Settlement (`yard['settlement_id']`, never `structure_id`)."""
    yard, code, why = open_yard(conn, pid, spot, structure_id=structure_id,
                                locations=locations)
    if code:
        out = {"ok": False, "code": code, "reason": why, "line": why}
        if yard is None:
            out["not_here"] = True
        return out

    from db import finance_military as fmil, finance_works as fw
    k = (kind or "").strip()
    if k not in fmil.COMPANY_KINDS:
        return {"ok": False, "code": "unknown_kind",
                "reason": "no such company", "line": "no such company"}
    if k not in muster_yard_kinds():
        msg = "the town muster yard raises only foot companies, not horse"
        return {"ok": False, "code": "not_muster_yard_kind",
                "reason": msg, "line": msg}

    title_id = book_title(conn, yard["title_id"])
    settlement_id = yard["settlement_id"]
    res = fmil.hire_company(conn, pid, title_id, k, settlement_id,
                            fw._today_ord(conn), county_id=yard["county_id"])
    if not res.get("ok"):
        msg = res.get("line") or res.get("reason") or "The company cannot be raised."
        return {
            "ok": False,
            "code": str(res.get("reason") or "refused"),
            "reason": msg,
            "line": msg,
        }

    import military_api as ma
    ma._refresh_caps(conn)
    co = dict(res.get("company") or {})
    if co:
        co["readiness"] = round(float(co.get("readiness", fmil.DEFAULT_READINESS)), 3)
        co["bound_count"] = len(co.get("member_cids") or ())
    return {
        "ok": True,
        "code": "",
        "reason": "",
        "line": res.get("line") or "",
        "company": co or res.get("company"),
        "arms": res.get("arms"),
        "home_loc": settlement_id,
        "title_id": title_id,
        "treasury": int(purse.balance(conn, (purse.TITLE, title_id))),
    }
