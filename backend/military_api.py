"""
military_api.py — the Military book's payload and its realm acts (military
options, plans/military-options.md section 11).

GET  /api/military/book  — one payload for the four pages of the book.
POST /api/military/act   — the acts that have no route of their own.

Hiring companies stays on /api/finance/arms; composing and declaring stay on
/api/war/act. Sentences for war score (war_api.py's law); numbers are allowed
for people, levies, companies and coin — this book counts like the Economy
book.
"""
import datetime
import zlib

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()
_conn = None   # fallback only: the live handle is war_api's (main.py reconfigures it on save)

WIN_LINE = "It is won when their banners break or their seat falls."

# claim kind on the edge -> the cause that kind of claim opens
_CB_BY_CLAIM = {"fabricated": "cb_claim", "forged": "cb_claim",
                "de_jure": "cb_claim", "succession": "cb_succession",
                "holy": "cb_holy_war"}
_OFFICER_ROLES = ("chancellor", "spymaster", "chaplain", "marshal")
_MISSION_KINDS = ("fabricate_claim", "forge_pretext", "sanctify_cause")
_HIRE_PER_KIND = 8


def configure(conn):
    global _conn
    _conn = conn


def _live():
    """war_api's handle follows a manual save's reconnect; ours would go stale."""
    import war_api
    return war_api._conn or _conn


# ---------------------------------------------------------------- small reads

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0].toordinal() if row and row[0] else 0


def _cname(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row and row[0] else "") or ""


def _holder(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "WHERE coalesce(c.is_dead, false) = false "
                     "RETURN c.id ORDER BY c.id", {"t": tid})
    return row[0] if row else None


def _strip(name):
    from db import war_engine as we
    return we._strip(name or "")


def _age(conn, cid, today_ord):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})
    if not row or row[0] is None:
        return None
    dob, today = row[0], datetime.date.fromordinal(today_ord or 1)
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


# ------------------------------------------------------------ section builders

def _holders_map(conn, tids):
    """{tid: (cid, name)} of living holders for `tids` in one query."""
    out = {}
    if tids:
        for tid, hcid, hname in _rows(
                conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.id IN $ids "
                      "AND coalesce(c.is_dead, false) = false RETURN t.id, c.id, c.name ORDER BY t.id, c.id",
                {"ids": sorted(set(tids))}):
            out.setdefault(tid, (hcid, hname or ""))
    return out


def _titles_block(conn, pid, tids):
    from db import manpower, titles
    if not tids:
        return []
    seat = titles.primary_seat(conn, pid)[0]
    tinfo = {r[0]: (r[1], r[2]) for r in _rows(
        conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name, t.tier", {"ids": list(tids)})}
    count_tids = [t for t in tids if t in tinfo and tinfo[t][1] == "Count"]
    county_by_tid, gov_by_tid = {}, {}
    if count_tids:
        for tid, lid in _rows(
                conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) WHERE t.id IN $ids "
                      "AND l.type = 'County' RETURN t.id, l.id ORDER BY t.id, l.id", {"ids": count_tids}):
            county_by_tid.setdefault(tid, lid)
        miss = [t for t in count_tids if t not in county_by_tid]
        if miss:
            county_by_tid.update(manpower.realm_seat_counties(conn, miss))
        for tid, gcid, gname in _rows(
                conn, "MATCH (c:Character)-[:GOVERNS]->(t:TitleNode) WHERE t.id IN $ids "
                      "RETURN t.id, c.id, c.name ORDER BY t.id, c.id", {"ids": count_tids}):
            gov_by_tid.setdefault(tid, (gcid, gname or ""))
    out = []
    for tid in tids:
        r = tinfo.get(tid)
        if not r:
            continue
        gov = gov_by_tid.get(tid) if r[1] == "Count" else None
        out.append({"id": tid, "name": r[0] or tid, "tier": r[1], "primary": tid == seat,
                    "county_id": county_by_tid.get(tid) if r[1] == "Count" else None,
                    "governor": ({"cid": gov[0], "name": gov[1]} if gov else None)})
    out.sort(key=lambda t: (-{"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}.get(t["tier"], 0), t["id"]))
    return out


def _lord_block(conn, pid, top, kind, tids):
    out = {"cid": pid, "name": _cname(conn, pid), "kind": kind,
           "war_title": top, "liege": None, "independent": True,
           "titles": _titles_block(conn, pid, tids)}
    if top:
        # The one door (db/lieges.py): a title that won its independence has
        # no liege even while a de facto edge lingers.
        from db import lieges
        lt = lieges.title_liege(conn, top)
        lg = _one(conn, "MATCH (l:TitleNode {id: $t}) RETURN l.id, l.name",
                  {"t": lt}) if lt else None
        if lg:
            out["independent"] = False
            h = _holder(conn, lg[0])
            out["liege"] = {"title_id": lg[0], "name": lg[1] or lg[0],
                            "ruler_name": _cname(conn, h) if h else ""}
    return out


def _hire_options(conn, top, fstate, include_blocked=False,
                  county_id=None, home_loc=None, kinds=None):
    from db import econ_catalog as ec, finance_military as fmil, finance_works as fw
    if not top:
        return []
    allowed_kinds = (tuple(kinds) if kinds is not None
                     else tuple(fmil.COMPANY_KINDS.keys()))
    counties = ([county_id] if county_id
                else list(fw._county_ids_of(conn, top)))
    if not counties:
        return []
    county_locs = {c: [] for c in counties}
    for cid_, lid, ltype, lname in _rows(
            conn, "MATCH (c:LocationNode)-[:CONTAINS]->(l:LocationNode) "
                  "WHERE c.id IN $ids AND l.type IN ['Fortification', 'Settlement', 'Village'] "
                  "RETURN c.id, l.id, l.type, coalesce(l.name, '') ORDER BY c.id, l.id",
            {"ids": counties}):
        county_locs[cid_].append((lid, ltype, lname))
    raw_blobs = {r[0]: fw._blob_of(r[1]) for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.blob", {"ids": counties})}
    county_built = {c: fw.works_of(raw_blobs.get(c, {}))["built"] for c in counties}

    def _home_ok_local(built, l_type, raw_name, loc_id, kind):
        for key in fmil.COMPANY_KINDS[kind]["needs_work"]:
            b = built.get(key)
            if isinstance(b, dict) and int(b.get("condition", 100)) > 0 \
                    and l_type in fmil._WORK_SITE_TYPES.get(key, ()):
                return True, raw_name or loc_id
        return False, raw_name or loc_id

    out = []
    if not include_blocked:
        for kind in allowed_kinds:
            if kind not in fmil.COMPANY_KINDS:
                continue
            n = 0
            for county in counties:
                built = county_built[county]
                for loc_id, l_type, raw_name in county_locs[county]:
                    if home_loc and loc_id != home_loc:
                        continue
                    ok, name = _home_ok_local(built, l_type, raw_name, loc_id, kind)
                    if ok and n < _HIRE_PER_KIND:
                        out.append({"kind": kind, "home_loc": loc_id,
                                    "home_name": name})
                        n += 1
        return out

    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                {"t": top})
    treasury = int(trow[0]) if trow else 0
    _total_slots, free_slots = fmil.company_slots_free(conn, top, fstate,
                                                       county_id=county_id)
    econ_st, _ = fmil._econ_for_arms(conn)
    county_surcharge = {}
    for county in counties:
        c_rec = ((econ_st or {}).get("counties") or {}).get(county)
        surcharge = 0
        if isinstance(c_rec, dict):
            stock = float((c_rec.get("stock") or {}).get("arms_crate", 0.0) or 0.0)
            if stock < fmil.COMPANY_ARMS_CRATES:
                surcharge = fmil.ARMS_IMPORT_SURCHARGE_X * ec.good_base_d("arms_crate")
        county_surcharge[county] = int(surcharge)

    for kind in allowed_kinds:
        spec = fmil.COMPANY_KINDS.get(kind)
        if not spec:
            continue
        per_kind = []
        for county in counties:
            built = county_built[county]
            surcharge = county_surcharge[county]
            any_kind_work = any(
                isinstance(built.get(w), dict)
                and int(built[w].get("condition", 100)) > 0
                for w in spec["needs_work"]
            )
            for loc_id, l_type, raw_name in county_locs[county]:
                if home_loc and loc_id != home_loc:
                    continue
                site_works = [w for w in spec["needs_work"]
                              if l_type in fmil._WORK_SITE_TYPES.get(w, ())]
                if not site_works and not home_loc:
                    continue
                ok_home, name = _home_ok_local(built, l_type, raw_name, loc_id, kind)
                name = name or raw_name or loc_id
                if not ok_home:
                    if not site_works:
                        reason = "bad_home"
                        why_not = "that place cannot raise such a company"
                    elif not any_kind_work:
                        reason = "no_work"
                        why_not = "no war work stands to raise such a company"
                    else:
                        w_names = " or ".join(
                            (fw.WORKS.get(w) or {}).get("name", w.replace("_", " "))
                            for w in site_works
                        )
                        reason = "no_work"
                        why_not = f"no {w_names} stands to raise such a company"
                elif free_slots <= 0:
                    reason = "no_slot"
                    why_not = "every company the works can muster is already raised"
                elif treasury < int(spec["wage"]) + surcharge:
                    reason = "short_coin"
                    why_not = ("the coffers do not hold a month's wages for the company"
                               + (" and the cost of bringing in its arms"
                                  if surcharge else ""))
                else:
                    reason = ""
                    why_not = ""
                opt_ok = (reason == "")
                per_kind.append({
                    "kind": kind,
                    "label": spec["label"],
                    "size": int(spec["size"]),
                    "wage": int(spec["wage"]),
                    "surcharge": surcharge,
                    "needs_work": list(spec["needs_work"]),
                    "home_loc": loc_id,
                    "home_name": name,
                    "county_id": county,
                    "ok": opt_ok,
                    "blocked": not opt_ok,
                    "reason": reason,
                    "why_not": why_not,
                })
        per_kind.sort(key=lambda r: (not r["ok"],))
        limit = len(per_kind) if home_loc else _HIRE_PER_KIND
        out.extend(per_kind[:limit])
    return out


def county_muster_row(conn, tid, fstate, mst=None, company_men=None):
    """One held county's people / levy share and war-work adders — shared by
    the Military book and the town Muster Yard."""
    from db import finance_military as fmil, finance_works as fw, manpower
    county = manpower.county_of_title(conn, tid)
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name, t.tier",
               {"t": tid})
    if not county or not row or row[1] != "Count":
        return None
    if mst is None:
        mst = manpower.load_state(conn)
    men = (int(fmil.company_men(fstate, tid) or 0)
           if company_men is None else int(company_men))
    blob = fw._county_blob(conn, county)
    return {
        "county_id": county,
        "title_id": tid,
        "name": row[0] or tid,
        "people": manpower.view(conn, mst, county, men),
        "adders": fw.military_adders(blob),
        "works_built": sorted(fw.works_of(blob)["built"].keys()),
    }


def title_companies_view(conn, tid, fstate, county_id=None):
    """`(retinue_view, companies, slots_free)` for `tid`, optionally narrowed
    to companies whose home lies in `county_id` — shared by the Military book
    and the town Muster Yard."""
    from db import finance_military as fmil
    if not tid:
        return None, [], 0
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id, t.tier, "
                      "coalesce(t.gold, 0)", {"t": tid})
    if not trow:
        return None, [], 0
    title = {"id": trow[0], "tier": trow[1], "gold": int(trow[2])}
    retinue = fmil.view(conn, fstate, title)
    in_county = None
    if county_id:
        in_county = {r[0] for r in _rows(
            conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->"
                  "(l:LocationNode) RETURN l.id", {"c": county_id})}
    raw_cos = [c for c in (retinue.get("companies") or [])
               if in_county is None or c.get("home_loc") in in_county]
    loc_ids = sorted({c.get("home_loc") for c in raw_cos if c.get("home_loc")})
    loc_names = ({r[0]: r[1] for r in _rows(
        conn, "MATCH (l:LocationNode) WHERE l.id IN $ids RETURN l.id, l.name",
        {"ids": loc_ids})} if loc_ids else {})
    companies = []
    for c in raw_cos:
        loc = c.get("home_loc")
        has_stables = (bool(fmil._company_has_stables(conn, tid, c))
                       if c.get("kind") == "horse" else bool(c.get("has_stables")))
        companies.append({"id": c.get("id"), "kind": c.get("kind"),
                          "name": c.get("name"),
                          "home": (loc_names.get(loc) or loc) if loc else loc,
                          "home_loc": loc, "size": c.get("size"),
                          "size_full": c.get("size_full"),
                          "drill": c.get("drill"),
                          "readiness": round(float(c.get("readiness", fmil.DEFAULT_READINESS)), 3),
                          "bound_count": len(c.get("member_cids") or ()),
                          "has_stables": has_stables})
    free = int(fmil.company_slots_free(conn, tid, fstate, county_id=county_id)[1])
    return retinue, companies, free


def company_kinds_view(kinds=None):
    from db import finance_military as fmil
    allowed = set(kinds) if kinds is not None else None
    return [{"kind": k, "label": v["label"], "size": v["size"],
             "wage": v["wage"], "needs_work": list(v["needs_work"])}
            for k, v in fmil.COMPANY_KINDS.items()
            if allowed is None or k in allowed]


def _muster_block(conn, top, tids, fstate, include_blocked=False):
    from db import finance_military as fmil, manpower
    mst = manpower.load_state(conn)
    men = int(fmil.company_men(fstate, top) or 0) if top else 0
    counties = []
    for tid in tids:
        crow = county_muster_row(conn, tid, fstate, mst=mst, company_men=men)
        if crow:
            counties.append(crow)
    retinue, companies, hires, free = None, [], [], 0
    if top:
        retinue, companies, free = title_companies_view(conn, top, fstate)
        hires = _hire_options(conn, top, fstate,
                              include_blocked=include_blocked)
    kinds = company_kinds_view()
    return {"counties": counties, "retinue": retinue, "companies": companies,
            "company_kinds": kinds, "hire_options": hires, "slots_free": free}


def _officers(conn, pid):
    from db import officer_missions as om
    out = {r: None for r in _OFFICER_ROLES}
    seated, names = {}, {}
    for cid, roles, name in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                  "AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles, c.name ORDER BY c.id", {"p": pid}):
        names[cid] = name or ""
        for r in roles or []:
            seated.setdefault(str(r).strip().lower(), cid)
    for role in _OFFICER_ROLES:
        cid = seated.get(role)
        if not cid and role == "chaplain":
            cid = om.officer_of(conn, pid, "sanctify_cause") or None
        if cid:
            out[role] = {"cid": cid, "name": names[cid] if cid in names else _cname(conn, cid)}
    return out


def _claims_block(conn, pid, top, fstate, day, council):
    from db import officer_missions as om, war_declare, war_engine as we
    ctx = we.WarContext(conn, day)
    causes = (council or {}).get("causes") or []
    raw_claims = [(tid, kind, int(exp) if exp is not None else 0, name)
                  for tid, kind, exp, name in _rows(
                      conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode) "
                            "RETURN t.id, cl.kind, cl.expires_day, t.name ORDER BY t.id", {"c": pid})
                  if not (exp is not None and int(exp) and int(exp) < day)]
    claim_holders = _holders_map(conn, [tid for tid, _k, _e, _n in raw_claims])
    held = []
    for tid, kind, exp, name in raw_claims:
        h, hname = claim_holders.get(tid, (None, ""))
        if h == pid:
            continue
        cb = _CB_BY_CLAIM.get(kind or "", "cb_claim")
        base = ctx.realm_top(tid)
        cause = (next((c for c in causes if c["cb"] == cb
                       and (c["def_top"] == base
                            or ctx.realm_top(c["def_top"]) == base)), None)
                 or next((c for c in causes
                          if c["def_top"] == base
                          or ctx.realm_top(c["def_top"]) == base), None))
        def_top = cause["def_top"] if cause else base
        try:
            heard = bool(war_declare.is_heard(conn, cb, def_top))
        except Exception:
            heard = False
        held.append({"kind": kind or "", "title_id": tid,
                     "title_name": name or tid,
                     "holder_name": hname,
                     "expires_in_days": (exp - day) if exp else None,
                     "cb": cb, "def_top": def_top, "heard": heard})
    eligible = {}
    for k in _MISSION_KINDS:
        try:
            eligible[k] = om.eligible_targets(conn, pid, k, top, day) if top else []
        except Exception as exc:
            print(f"[military] eligible {k} skipped: {exc}")
            eligible[k] = []
    return {"held": held, "missions": om.view(fstate, pid, day),
            "eligible": eligible, "officers": _officers(conn, pid),
            "causes": council if council is not None
            else {"eligible": False, "causes": [], "line": ""},
            "win": WIN_LINE}


def _claimed(conn, pid, tid, day):
    return any((e is None or int(e) == 0 or int(e) >= day) for (e,) in _rows(
        conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
              "WHERE cl.kind = 'de_jure' RETURN cl.expires_day",
        {"c": pid, "t": tid}))


def _realm_block(conn, pid, top, tids, day, council):
    from db import ages, titles
    held, sorted_tids = set(tids), sorted(tids)
    duchy_ids, king_ids = [], []

    def add(lst, x):
        if x not in lst:
            lst.append(x)

    def _dj_up(ids):
        m = {}
        if ids:
            for a, b, t in _rows(
                    conn, "MATCH (a:TitleNode)-[:DE_JURE_VASSAL_OF]->(b:TitleNode) "
                          "WHERE a.id IN $ids RETURN a.id, b.id, b.tier ORDER BY a.id, b.id", {"ids": ids}):
                m.setdefault(a, []).append((b, t))
        return m

    up1 = _dj_up(sorted_tids)
    for tid in sorted_tids:
        for pid_, tier in up1.get(tid, ()):
            add(duchy_ids if tier == "Duke" else king_ids, pid_) if tier in ("Duke", "King") else None
    up2 = _dj_up(duchy_ids)
    for d in duchy_ids:
        for k, tier in up2.get(d, ()):
            if tier == "King":
                add(king_ids, k)

    all_tids = sorted(held | set(duchy_ids) | set(king_ids))
    tinfo = ({r[0]: (r[1], r[2]) for r in _rows(
        conn, "MATCH (t:TitleNode) WHERE t.id IN $ids RETURN t.id, t.name, t.tier", {"ids": all_tids})}
        if all_tids else {})
    realm_ids = sorted(set(duchy_ids) | set(king_ids))
    dj_kids, r_holders, claimed = {}, _holders_map(conn, realm_ids), set()
    if realm_ids:
        for rid, kid, kt in _rows(
                conn, "MATCH (k:TitleNode)-[:DE_JURE_VASSAL_OF]->(t:TitleNode) "
                      "WHERE t.id IN $ids RETURN t.id, k.id, k.tier", {"ids": realm_ids}):
            dj_kids.setdefault(rid, []).append((kid, kt))
        claimed = {rid for rid, exp in _rows(
            conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode) WHERE t.id IN $ids "
                  "AND cl.kind = 'de_jure' RETURN t.id, cl.expires_day", {"c": pid, "ids": realm_ids})
            if exp is None or int(exp) == 0 or int(exp) >= day}

    def realm_rows(ids):
        out = []
        for rid in ids:
            tname, ttier = tinfo.get(rid, (None, ""))
            child = {"Duke": "Count", "King": "Duke"}.get(ttier)
            kids = [k for k, kt in dj_kids.get(rid, ()) if kt == child] if child else []
            out.append({"title_id": rid, "name": tname or rid, "holder_name": r_holders.get(rid, (None, ""))[1],
                        "held": sum(1 for k in kids if k in held), "total": len(kids),
                        "claimed": rid in claimed, "mine": rid in held})
        return out
    duchies, kingdoms = realm_rows(duchy_ids), realm_rows(king_ids)

    kings_held = sum(1 for tid in tids if tinfo.get(tid, (None, None))[1] == "King")
    eid = "title_empire_" + format(zlib.crc32(pid.encode("utf-8")) & 0xFFFFFFFF, "08x")
    exists = bool(_one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id", {"t": eid})) \
        or any(tinfo.get(tid, (None, None))[1] == "Emperor" for tid in tids)
    empire = {"eligible": kings_held >= 2 and not exists,
              "held_kingdoms": kings_held, "exists": exists}

    indep = next((c for c in (council or {}).get("causes") or []
                  if c.get("cb") == "cb_independence"), None)

    # governor candidates: the court and the kin who hold nothing, govern nothing
    from db.generate_rulers import _player_kin_ids
    kin = set(_player_kin_ids(conn, pid))
    court = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p RETURN c.id", {"p": pid})}
    cand_ids, cands = sorted((kin | court) - {pid}), []
    if cand_ids:
        today = datetime.date.fromordinal(day or 1)
        adults = []
        for cid, cname, roles, dead, dob in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name, c.roles, "
                      "coalesce(c.is_dead, false), c.dob ORDER BY c.id", {"ids": cand_ids}):
            if dead or "Player" in list(roles or []) or dob is None:
                continue
            age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
            if age >= ages.ADULT_AGE:
                adults.append((cid, cname or cid, age))
        if adults:
            aids = [a[0] for a in adults]
            busy = {r[0] for r in _rows(
                conn, "MATCH (c:Character)-[:HOLDS_TITLE|GOVERNS]->(:TitleNode) "
                      "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": aids})}
            cands = [{"cid": cid, "name": cname, "kin": cid in kin, "age": age}
                     for cid, cname, age in adults if cid not in busy]

    # the charter: the duchy he is nearest to by petition
    charter = None
    pool = [d for d in duchies if not d["mine"] and d["total"] > 0]
    if pool:
        best = max(pool, key=lambda d: (d["held"] / d["total"], d["title_id"]))
        charter = {"duchy_tid": best["title_id"], "gift": titles.charter_gift(),
                   "eligible": best["held"] * 2 >= best["total"]}
    return {"duchies": duchies, "kingdoms": kingdoms, "empire": empire,
            "independence_cause": indep, "governor_candidates": cands,
            "charter": charter}


# ------------------------------------------------------------------ the book

def build_book(conn, include_blocked: bool = False):
    """The whole payload. Every section is guarded: a broken section comes
    back empty rather than sinking the book."""
    import war_api
    from db import finance_engine as fe, war_engine as we
    if war_api._conn is None:
        war_api.configure(conn)
    pid, top, kind = we._player_war_title(conn)
    tids = we._player_and_titles(conn)[1] if pid else []
    day = _today(conn)
    fstate = fe._load_state(conn)
    book = {"lord": {"cid": pid, "name": "", "kind": None, "war_title": None,
                     "liege": None, "independent": True, "titles": []},
            "muster": {"counties": [], "retinue": None, "companies": [],
                       "company_kinds": [], "hire_options": [], "slots_free": 0},
            "claims": {"held": [], "missions": [], "eligible": {}, "officers": {},
                       "causes": {"eligible": False, "causes": [], "line": ""},
                       "win": WIN_LINE},
            # The contract's wars SECTION: the war overview's keys, nested
            # (the book reads wars.wars, wars.church ...), never flattened.
            "wars": {"wars": [], "truces": [], "prisoners": [], "church": None,
                     "mercy": False, "your_part": None, "my_wars": [],
                     "captive": False, "captivity": None, "threats": []},
            "realm": {"duchies": [], "kingdoms": [], "empire": {
                "eligible": False, "held_kingdoms": 0, "exists": False},
                "independence_cause": None, "governor_candidates": [],
                "charter": None}}
    if not pid:
        return book
    council = None
    try:
        ov = war_api.war_overview() or {}
        council = ov.get("council")
        for k in ("wars", "truces", "prisoners", "church", "mercy",
                  "your_part", "my_wars", "captive", "captivity"):
            if k in ov:
                book["wars"][k] = ov[k]
        # Spec §6.4: King's Peace eligibility on vassal private wars (guarded pre-merge).
        _kp_fn = getattr(we, "kings_peace_why", None)
        if callable(_kp_fn):
            for _wc in book["wars"].get("wars") or []:
                if isinstance(_wc, dict) and _wc.get("id"):
                    _ok, _why = _kp_fn(conn, pid, _wc["id"], day)
                    _wc["can_kings_peace"], _wc["kings_peace_why"] = bool(_ok), str(_why or "")
    except Exception as exc:
        print(f"[military] war overview skipped: {exc}")
    # War ambition P4: believed threats from committed realm_knowledge ONLY.
    try:
        from db import war_warning as _ww
        _th = []
        for _r in _ww.threats_for_player(conn, pid, day):
            _th.append({k: _r[k] for k in (
                "attacker_top", "attacker_name", "attacker_ruler_id", "level",
                "target_top", "target_name", "target_rel", "stage", "cause",
                "signs", "source", "carrier_name", "seen_date", "reached_date",
                "age_days", "fresh", "can_warn", "warn_why", "warning_out",
            )})
        book["wars"]["threats"] = _th
    except Exception as exc:
        print(f"[military] threats block skipped: {exc}")
    for key, fn in (
            ("lord", lambda: _lord_block(conn, pid, top, kind, tids)),
            ("muster", lambda: _muster_block(conn, top, tids, fstate,
                                             include_blocked=include_blocked)),
            ("claims", lambda: _claims_block(conn, pid, top, fstate, day, council)),
            ("realm", lambda: _realm_block(conn, pid, top, tids, day, council))):
        try:
            book[key] = fn()
        except Exception as exc:
            print(f"[military] {key} section skipped: {exc}")
    return book


@router.get("/api/military/book")
def military_book(include_blocked: bool = False):
    conn = _live()
    if conn is None:
        return {"error": "no world"}
    try:
        return build_book(conn, include_blocked=include_blocked)
    except Exception as exc:
        print(f"[military] book error: {exc}")
        return {"error": "the clerks lost the roll"}


# ------------------------------------------------------------------- the acts

class MilitaryActBody(BaseModel):
    action: str
    county_id: str | None = None
    pool: str | None = None
    pct: float | None = None
    kind: str | None = None
    officer_cid: str | None = None
    target_tid: str | None = None
    mission_id: str | None = None
    tid: str | None = None
    cid: str | None = None
    duchy_tid: str | None = None
    cb: str | None = None
    def_top: str | None = None


def _refresh_caps(conn):
    from db import war_engine as we
    ws = we._load_state(conn)
    we.refresh_caps(conn, ws)
    we._save_state(conn, ws)


def _res(r, lines=None):
    r = r or {}
    line = r.get("line") or ""
    ls = list(lines if lines is not None else r.get("lines") or
              ([line] if line else []))
    return {"ok": bool(r.get("ok")), "reason": str(r.get("reason") or ""),
            "lines": ls}


def _sync_place(conn, cid, fort_id):
    """Best-effort: keep the live location dict in step with the moved soul
    (main.py's handlers call move_engine.place_npc the same way)."""
    try:
        if cid and fort_id:
            import move_engine
            move_engine.place_npc(cid, fort_id)
    except Exception as exc:
        print(f"[military] place_npc skipped: {exc}")


def do_act(conn, body, _direct=False):
    from db import (finance_engine as fe, manpower, matter_post as mp, officer_missions as om,
                    titles, war_engine as we)
    a = body.action
    pid, top, _kind = we._player_war_title(conn)
    if not pid:
        return {"ok": False, "reason": "no player soul", "lines": []}
    day = _today(conn)

    if a == "set_target":
        tid = manpower.title_of_county(conn, body.county_id or "")
        if not tid or not _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                     "(t:TitleNode {id: $t}) RETURN t.id",
                               {"c": pid, "t": tid}):
            return {"ok": False, "reason": "that county is not yours to order",
                    "lines": []}
        mst = manpower.load_state(conn)
        if manpower.set_target(conn, mst, body.county_id, body.pool or "",
                               body.pct if body.pct is not None else 0) is None:
            return {"ok": False, "reason": "no such calling", "lines": []}
        manpower.save_state(conn, mst)
        _refresh_caps(conn)
        return {"ok": True, "reason": "",
                "lines": ["The steward is told how the county's hands should "
                          "be turned."]}
    if a == "start_mission":
        ocid = body.officer_cid or om.officer_of(conn, pid, body.kind or "") or ""
        if not _direct and ocid and body.kind and body.target_tid and (g := mp.order_gate_env(conn, pid, "council_mission", {"mkey": f"{body.kind}:{body.target_tid}", "officer_cid": ocid, "kind": body.kind, "target_tid": body.target_tid})) is not None: return g
        r = om.start_mission(conn, pid, top, body.kind or "", ocid, body.target_tid or "", day)
        return _res(r)
    if a == "cancel_mission":
        # A recall by post (Realm Statecraft 2.2): the line says whether he
        # was called back at once or a rider has gone after him.
        r = om.cancel_mission(conn, pid, body.mission_id or "", day)
        return _res(r)
    if a == "appoint_governor":
        if not _direct and body.tid and body.cid and (g := mp.order_gate_env(conn, pid, "governor", {"tid": body.tid, "cid": body.cid})) is not None: return g
        r = titles.appoint_governor(conn, pid, body.tid or "", body.cid or "",
                                    day, commit_safe=True)
        if r.get("ok"):
            _sync_place(conn, body.cid, titles.county_fort(conn, body.tid))
            _refresh_caps(conn)
        return _res(r)
    if a == "recall_governor":
        if not _direct and body.tid and (gr := _one(conn, "MATCH (c:Character)-[:GOVERNS]->(t:TitleNode {id: $t}) RETURN c.id ORDER BY c.id LIMIT 1", {"t": body.tid})) and gr[0] and (g := mp.order_gate_env(conn, pid, "governor", {"tid": body.tid, "cid": gr[0], "recall": "1"})) is not None: return g
        r = titles.recall_governor(conn, pid, body.tid or "")
        if r.get("ok"):
            seat = titles.primary_seat(conn, pid)[1]
            _sync_place(conn, r.get("cid"), titles._fort_of_county(conn, seat))
            _refresh_caps(conn)
        return _res(r)
    if a == "proclaim_empire":
        r = titles.proclaim_empire(conn, pid, day)
        if r.get("ok"):
            _refresh_caps(conn)
            name = (r.get("deed") or {}).get("name") or "the Empire"
            return {"ok": True, "reason": "",
                    "lines": [f"{name} is proclaimed."]}
        return _res(r)
    if a == "petition_charter":
        duchy = body.duchy_tid or ""
        liege = titles.duchy_liege(conn, duchy)
        if not _direct and duchy and liege and liege != pid and (g := mp.order_gate_env(conn, pid, "petition_charter", {"duchy_tid": duchy, "liege_cid": liege})) is not None: return g
        r = titles.petition_charter(conn, pid, duchy, day)
        if not r.get("ok"):
            return {"ok": False, "reason": r.get("reason") or "refused",
                    "lines": []}
        _pay_gift(conn, pid, liege, int(r.get("gift") or 0), duchy)
        _refresh_caps(conn)
        return {"ok": True, "reason": "",
                "lines": ["The king grants the charter, and the gift is "
                          "counted into his hand."]}
    if a == "put_to_council":
        import finance_api
        if finance_api._conn is None:
            finance_api.configure(conn)
        cb, def_top = body.cb or "", body.def_top or ""
        if not top or not cb or not def_top:
            return {"ok": False, "reason": "no cause named", "lines": []}
        indep = cb in ("cb_independence", "independence")
        drow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name",
                    {"t": def_top})
        from db import matters as _matters
        r = finance_api.post_proposal(finance_api.ProposalBody(
            # the agenda has ONE title (matters.council_title_id); `top` is the
            # fallback for a lord whose council title cannot be read
            title_id=_matters.council_title_id(conn, pid) or top,
            kind="press_independence" if indep else "press_claim",
            args={"cb": cb, "def_top": def_top,
                  "def_name": _strip((drow[0] if drow else def_top) or def_top)}))
        return {"ok": bool(r.get("ok")), "reason": str(r.get("reason") or ""),
                "lines": ["The matter is put to the council."]
                if r.get("ok") else []}
    return {"ok": False, "reason": "no such act", "lines": []}


def _pay_gift(conn, pid, liege, gift, duchy):
    """The charter's gift: the lord's purse first, the rest from his seat's
    treasury, to the liege (purse.transfer is the one coin door)."""
    from db import purse, titles
    if gift <= 0:
        return 0
    key = f"charter|{duchy}|{pid}"
    dst = (purse.CHAR, liege) if liege else None
    paid = purse.transfer(conn, (purse.CHAR, pid), dst, gift,
                          "a charter's gift", partial=True,
                          key=None, day_ord=_today(conn))
    rest = gift - int(paid or 0)
    if rest > 0:
        seat = titles.primary_seat(conn, pid)[0]
        if seat:
            paid += purse.transfer(conn, (purse.TITLE, seat), dst, rest,
                                   "a charter's gift", partial=True,
                                   key=key, day_ord=_today(conn)) or 0
    return paid


@router.post("/api/military/act")
def military_act(body: MilitaryActBody):
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "lines": []}
    try:
        return do_act(conn, body)
    except Exception as exc:
        print(f"[military] act {body.action} error: {exc}")
        return {"ok": False, "reason": "the clerks dropped the ledger",
                "lines": []}


# --------------------------------------------------------- town muster yard (P6)

class MusterRecruitBody(BaseModel):
    structure_id: str = ""
    kind: str = ""


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _live_locations():
    try:
        import tick_engine
        fn = getattr(tick_engine, "_get_locations", None)
        return fn() if callable(fn) else None
    except Exception:
        return None


def _lord_spot(conn, pid, locations=None):
    if not pid:
        return None
    locs = locations if locations is not None else _live_locations()
    loc = (locs or {}).get(pid)
    if loc:
        return loc
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                     "RETURN l.id ORDER BY l.id LIMIT 1", {"id": pid})
    return row[0] if row else None


@router.get("/api/muster/state")
def muster_state(structure_id: str = ""):
    conn = _live()
    if conn is None:
        return {"ok": False, "here": False, "open": False, "reason": "no world"}
    try:
        from db import town_muster
        pid = _player_id(conn)
        locs = _live_locations()
        spot = _lord_spot(conn, pid, locations=locs)
        return town_muster.state_for(
            conn, pid, spot, structure_id=structure_id, locations=locs)
    except Exception as exc:
        print(f"[military] muster state error: {exc}")
        return {"ok": False, "here": False, "open": False,
                "reason": "the clerks lost the roll"}


@router.post("/api/muster/recruit")
def muster_recruit(body: MusterRecruitBody):
    conn = _live()
    if conn is None:
        return {"ok": False, "reason": "no world", "line": "no world"}
    try:
        from db import town_muster
        pid = _player_id(conn)
        locs = _live_locations()
        spot = _lord_spot(conn, pid, locations=locs)
        return town_muster.recruit(
            conn, pid, spot, structure_id=body.structure_id,
            kind=body.kind, locations=locs)
    except Exception as exc:
        print(f"[military] muster recruit error: {exc}")
        return {"ok": False, "reason": "the clerks dropped the ledger",
                "line": "the clerks dropped the ledger"}


import finance_api
@router.get("/api/military/pending_proposals")
def get_military_pending(): from db import officer_proposals as op; c = _live(); return op.list_pending(c, _player_id(c), "marshal") if c else {"ok": True, "batches": []}
@router.post("/api/military/propose_batch")
def post_military_propose_batch(body: finance_api.BatchProposalBody): from db import officer_proposals as op; c = _live(); return op.propose_batch(c, _player_id(c), "marshal", body.title_id, body.ops) if c else {"ok": False, "reason": "no world"}
@router.post("/api/military/overrule_batch")
def post_military_overrule_batch(body: finance_api.BatchIdBody): from db import officer_proposals as op; c = _live(); return op.overrule_batch(c, _player_id(c), body.batch_id) if c else {"ok": False, "reason": "no world"}
@router.post("/api/military/withdraw_batch")
def post_military_withdraw_batch(body: finance_api.BatchIdBody): from db import officer_proposals as op; c = _live(); return op.withdraw_batch(c, _player_id(c), body.batch_id) if c else {"ok": False, "reason": "no world"}
