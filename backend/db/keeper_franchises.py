"""Finite-population keepers, lordly franchises, steward bribery & organic migrant trickle.

Replaces magic keeper respawning in visited/materialised and player-held counties with living
candidates, lordly franchise petitions (Tier 1), local fills (Tier 2), and claimable vacant
shelters (Tier 3). Mutable state lives ONLY in `GameState.franchise_state` (Kuzu Laws #4/#10/#13;
never touches `Structure.blob["shop"]`).
"""
import datetime, json
from db import ages, location_chain, open_country as oc, sites, trade_catalog as tc, workplace

TIER1_FRANCHISE_KINDS = frozenset({"Watermill", "Windmill", "Mine", "Mine Shaft", "Quarry", "Toll House", "Mountain Pass Tollgate", "Ferry Crossing", "Lighthouse", "Ranger's Outpost", "Vineyard"})
TIER3_MARGINAL_KINDS = frozenset({"Swamp Witch's Hut", "Hunter's Cabin", "Shepherd's Hut", "Alpine Cabin", "Fishing Shack", "Scavenger's Tent", "Nomad Camp", "Peat Bog"})
_RELIGIOUS_KINDS = frozenset({"Church", "Chapel", "Cathedral", "Monastery", "Isolated Monastery", "Shrine", "Hermitage", "Mosque", "Synagogue", "Temple", "Hof", "Sisterhouse"})
is_religious_structure = lambda blob, kind="": bool(_jdict(blob).get("charter_category") == "Religious" or str(kind or "").strip() in _RELIGIOUS_KINDS)
_FRANCHISE_BAND = {"Mine": ("middling", 1.5), "Mine Shaft": ("middling", 1.333), "Watermill": ("middling", 1.2), "Mountain Pass Tollgate": ("middling", 1.2), "Windmill": ("middling", 1.1),
                   "Vineyard": ("middling", 1.1), "Toll House": ("middling", 1.0), "Quarry": ("middling", 0.9), "Ferry Crossing": ("humble", 1.8), "Lighthouse": ("humble", 1.5), "Ranger's Outpost": ("humble", 1.2)}
_WEALTH_RANK = {"unemployed": 0, "humble": 1, "middling": 2, "prosperous": 3, "rich": 4}
_HUMBLE_ROLES = frozenset({"Resident", "Servant", "Labourer", "Peasant", "Farmer", "Hand", "Apprentice"})
_ROLE_OVERRIDES = {"Mountain Pass Tollgate": "Toll Keeper", "Mine Shaft": "Mine Foreman", "Swamp Witch's Hut": "Wise Woman"}
_ECON_KIND_FACE = {"mill": "Watermill", "mine": "Mine", "quarry": "Quarry", "fishery": "Fishing Shack", "shepherds": "Shepherd's Hut", "hunting_lodge": "Hunter's Cabin",
                   "vineyard": "Vineyard", "woodcutter": "Logging Camp", "saltern": "Salt Pans", "kiln": "Charcoal Burner's Kiln", "brewery": "Brewery", "weaver": "Weaver", "bakery": "Bakery", "smith": "Blacksmith"}
MIGRANT_VACANCY_DAYS, CORRUPT_STEWARD_MIN, _MIGRANT_LOG_CAP = 45, 35, 100

_rows = workplace._rows
_jdict = lambda raw: raw if isinstance(raw, dict) else workplace._blob(raw)
_one = lambda conn, q, p=None: r[0] if (r := _rows(conn, q, p)) else None
tier_of = lambda kind: 1 if (k := str(kind or "").strip()) in TIER1_FRANCHISE_KINDS else (3 if k in TIER3_MARGINAL_KINDS else 2)
econ_kind_to_face = lambda econ_kind, subcat="": str(subcat or "").strip() or _ECON_KIND_FACE.get(str(econ_kind or "").strip(), str(econ_kind or ""))
_pay_rank = lambda kind: 3 if tier_of(kind) == 1 else (1 if tier_of(kind) == 3 else _WEALTH_RANK.get(tc.TRADE_WEALTH_CLASS.get(str(kind or ""), "humble"), 1))

def _today_ord(conn, day_ord=0) -> int:
    if int(day_ord or 0) > 0: return int(day_ord)
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date") if conn is not None else None
    d = r[0] if r and r[0] else datetime.date(1066, 1, 1)
    return int(d.date().toordinal() if hasattr(d, "date") else d.toordinal())
def _has_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_franchise_state"): return True
    try:
        if "franchise_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD franchise_state STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_franchise_state"] = True; return True
    except Exception as exc:
        if create: print(f"[franchises] configure skipped: {exc}")
        return False
def configure(conn) -> None: _has_col(conn, create=True)
def load_state(conn) -> dict:
    base = {"vacancies": {}, "claims": {}, "grants": {}, "last_day_ord": 0, "migrant_log": []}
    if not _has_col(conn, create=False): return base
    try: d = _jdict(r[0]) if (r := _one(conn, "MATCH (g:GameState) RETURN g.franchise_state")) else {}
    except Exception: d = {}
    return {**base, **d}
def save_state(conn, data: dict) -> None:
    if conn is None: return
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.franchise_state = $s", {"s": json.dumps(data if isinstance(data, dict) else {}, separators=(",", ":"))})

def kind_of_structure(blob, name: str = "") -> str:
    b = _jdict(blob)
    for k in ("charter_subcategory", "kind"):
        if v := str(b.get(k) or "").strip(): return v
    if ok := oc.kind_of(b, name): return ok
    try:
        from db import tolls
        if tk := tolls.toll_kind(name, b): return "Mountain Pass Tollgate" if tk == "pass" else "Toll House"
    except Exception: pass
    from db.generate_on_demand import occupation_subcategory
    return occupation_subcategory(b, name) or str(name or "").strip()
def role_for_kind(kind: str) -> str:
    from db.placeholder_generator import OCCUPATIONS
    k = str(kind or "").strip()
    if k in _ROLE_OVERRIDES: return _ROLE_OVERRIDES[k]
    return OCCUPATIONS[k][0] if k in OCCUPATIONS else next((v[0] for key, v in OCCUPATIONS.items() if key.lower() in k.lower()), "Keeper")
def entry_fine_for(kind: str, relation: str = "local") -> int:
    """Entry fine in silver pence scaled to `trade_catalog.MERCHANT_WEALTH`."""
    k = str(kind or "").strip()
    if tier_of(k) == 3: return 0
    if k in _FRANCHISE_BAND: cls, mult = _FRANCHISE_BAND[k]; fine = int(round(tc.MERCHANT_WEALTH[cls][0] * mult))
    else:
        cls = tc.TRADE_WEALTH_CLASS.get(k, "humble")
        fine = max(15, min(40, int(round(tc.MERCHANT_WEALTH.get(cls, (20, 60))[0] * 0.5)) if cls != "humble" else 18))
    return max(1, fine // 2) if str(relation or "local").strip().lower() in ("widow", "kin", "apprentice") else max(0, int(fine))
def _struct_meta(conn, struct_id: str, kind_hint: str = "") -> dict | None:
    sid = str(struct_id or "")
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.name, s.type, s.blob", {"id": sid}) if (conn and sid) else None
    if not row or row[1] != "Structure": return None
    s_name, blob = str(row[0] or ""), _jdict(row[2]); kind = str(kind_hint or "").strip() or kind_of_structure(blob, s_name)
    return {"sid": sid, "name": s_name, "blob": blob, "kind": kind, "tier": tier_of(kind), "role": role_for_kind(kind), "county_id": location_chain.county_of_location(conn, sid) or ""}
def _update_struct_blob(conn, struct_id: str, mutator) -> None:
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.blob", {"id": str(struct_id)})
    if row and row[0] == "Structure":
        blob = _jdict(row[1]); mutator(blob); conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": str(struct_id), "b": json.dumps(blob)})

def is_finite_county(conn, county_id: str) -> bool:
    """True if county is player-held or visited/materialised (keeps unvisited NPC counties light)."""
    cid = str(county_id or "").strip()
    if conn is None or not cid: return False
    if (pid := sites.player_id(conn)) and cid in sites.counties_held(conn, pid): return True
    if pid:
        try:
            from db import poi_reports
            if any(lid == cid or location_chain.county_of_location(conn, lid) == cid for lid in ((poi_reports.load_reports(conn) or {}).get(pid) or {})): return True
        except Exception: pass
        try:
            from db import known_places
            ksids = sorted(((known_places._load(conn) or {}).get(pid) or {}).keys())
            if ksids and _one(conn, "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(s:LocationNode) WHERE s.id IN $sids RETURN s.id ORDER BY s.id LIMIT 1", {"cid": cid, "sids": ksids}): return True
        except Exception: pass
    if _one(conn, "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE p.type IN $types AND b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
            {"cid": cid, "types": ["Settlement", "Village", "Mine", "Traveler's Inn"]}): return True
    return bool(_one(conn, "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE p.type <> 'Fortification' AND b.type = 'Structure' AND r.type = 'Room' RETURN b.id ORDER BY b.id LIMIT 1", {"cid": cid}))

def _restricted_sets(conn) -> tuple[set, set, frozenset]:
    prisoners, titled, base = set(), set(), {"Priest", "Bishop", "Abbot", "Chaplain", "Monk", "Nun", "Hermit"}
    try:
        if any("PRISONER_OF" in [str(x) for x in r] for r in _rows(conn, "CALL show_tables() RETURN *")):
            prisoners = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:Character) RETURN DISTINCT c.id")}
    except Exception: pass
    try: titled = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT c.id")}
    except Exception: pass
    try:
        from db import religion_catalog as rc
        base |= set(rc.all_clergy_titles())
    except Exception: pass
    return prisoners, titled, frozenset(base)

def _free_county_adults(conn, county_id: str, d_ord: int, *, exclude=(), restricted=None) -> tuple[dict, dict]:
    """Living free non-noble non-clergy adults in `county_id` + workplace map (Kuzu Laws #1/#2/#3)."""
    cid = str(county_id or "")
    if conn is None or not cid: return {}, {}
    today = datetime.date.fromordinal(max(1, int(d_ord)))
    ch_cols = {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")}
    e_out = "coalesce(ch.outlawed, false)" if "outlawed" in ch_cols else "false"
    e_gaol = "coalesce(ch.gaoled_until_day, 0)" if "gaoled_until_day" in ch_cols else "0"
    e_coun = "coalesce(ch.council_of, '')" if "council_of" in ch_cols else "''"
    e_serv = "coalesce(ch.serves_cid, '')" if "serves_cid" in ch_cols else "''"
    tail = f" WHERE coalesce(ch.is_dead, false) = false RETURN ch.id, ch.name, ch.dob, coalesce(ch.gold, 0), coalesce(ch.is_noble, false), ch.roles, {e_out}, {e_gaol}, {e_coun}, {e_serv} ORDER BY ch.id"
    pats = [
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(ch:Character)",
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(ch:Character)",
        "MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(:LocationNode)<-[:LOCATED_IN]-(ch:Character)",
        "MATCH (c:LocationNode {id: $cid})<-[:LOCATED_IN]-(ch:Character)",
    ] + (["MATCH (c:LocationNode {id: $cid})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)<-[:WORKS_AT]-(ch:Character)"] if workplace.has_table(conn) else [])
    prisoners, titled, clergy = restricted if restricted is not None else _restricted_sets(conn)
    excl, out = {str(x) for x in (exclude or ()) if x}, {}
    for pat in pats:
        try:
            for r in _rows(conn, pat + tail, {"cid": cid}):
                ch_id = str(r[0] or "")
                if not ch_id or ch_id in out or ch_id in excl or bool(r[4]) or bool(r[6]) or int(r[7] or 0) > d_ord or str(r[8] or ""): continue
                roles = [str(x) for x in (r[5] or []) if x]; rset = set(roles)
                if ch_id in prisoners or ch_id in titled or "Player" in rset or (rset & clergy) or "Household Knight" in rset: continue
                d0 = (r[2].date() if hasattr(r[2], "date") else r[2]) if r[2] else None
                age = max(0, today.year - d0.year - ((today.month, today.day) < (d0.month, d0.day))) if d0 else 25
                if not ages.is_minor(age): out[ch_id] = {"cid": ch_id, "name": str(r[1] or ch_id), "gold": int(r[3] or 0), "roles": roles, "rset": rset, "age": age, "serves_cid": str(r[9] or "")}
        except Exception: continue
    return out, (workplace.bulk_workplaces(conn, sorted(out)) if (out and workplace.has_table(conn)) else {})

def _kin_of(conn, dead_cid: str) -> tuple[set, set]:
    if conn is None or not dead_cid: return set(), set()
    dc, widows, kin = str(dead_cid), set(), set()
    for rel in ("WIDOW_OF", "MARRIED_TO"):
        try: widows.update(str(r[0]) for r in _rows(conn, f"MATCH (x:Character)-[:{rel}]-(d:Character {{id: $d}}) RETURN DISTINCT x.id", {"d": dc}) if r[0] and str(r[0]) != dc)
        except Exception: pass
    for q in ("MATCH (d:Character {id: $d})-[:IS_PARENT_OF]->(x:Character) RETURN DISTINCT x.id", "MATCH (p:Character)-[:IS_PARENT_OF]->(d:Character {id: $d}) MATCH (p)-[:IS_PARENT_OF]->(x:Character) RETURN DISTINCT x.id"):
        try: kin.update(str(r[0]) for r in _rows(conn, q, {"d": dc}) if r[0] and str(r[0]) != dc)
        except Exception: pass
    return widows, kin - widows

def list_candidates(conn, county_id: str, struct_id: str, kind: str, role: str, *, dead_cid: str = "", day_ord: int = 0, limit: int = 3, exclude=()) -> list[dict]:
    """Rank living free adult candidates in `county_id` (1: widow/kin, 2: apprentice/hand, 3: local)."""
    if conn is None: return []
    d_ord, cid = _today_ord(conn, day_ord), str(county_id or "") or (location_chain.county_of_location(conn, struct_id) if struct_id else "")
    vac = (load_state(conn).get("vacancies") or {}).get(str(struct_id or "")) or {}
    prior = str(dead_cid or vac.get("prior_cid") or "")
    chars, wp_map = _free_county_adults(conn, cid, d_ord, exclude={prior} | set(exclude or ()) | set(vac.get("refused_cids") or ()))
    if not chars: return []
    wp_sids = sorted({s for s in wp_map.values() if s})
    wp_kind = {str(s): kind_of_structure(b, n) for s, n, b in _rows(conn, "MATCH (s:LocationNode) WHERE s.id IN $ids RETURN s.id, s.name, s.blob", {"ids": wp_sids})} if wp_sids else {}
    widows, kin = _kin_of(conn, prior)
    site_occ = {w["id"] for w in workplace.workers_or_located(conn, struct_id)} if struct_id else set()
    target_rank, app_role, hand_role, ranked = _pay_rank(kind), f"{role}'s Apprentice", f"{role}'s Hand", []
    for ch_id, ch in chars.items():
        rset, cur_wp = ch["rset"], wp_map.get(ch_id, "")
        cur_k = wp_kind.get(cur_wp, "") if cur_wp else ""
        is_app = any(r in (app_role, hand_role, "Apprentice", "Hand") or r.endswith(("'s Apprentice", "'s Hand")) for r in rset)
        if ch_id in widows or ch_id in kin:
            if cur_wp and cur_wp != str(struct_id) and tier_of(cur_k) == 1 and not is_app: continue
            bucket, sub, rel = (0, 0 if ch_id in widows else 1, "widow" if ch_id in widows else "kin")
        elif ch_id in site_occ and is_app: bucket, sub, rel = (1, 0 if app_role in rset else 1, "apprentice")
        elif cur_wp and cur_wp != str(struct_id):
            if (tier_of(cur_k) == 1 and not is_app) or (0 if is_app else _pay_rank(cur_k)) >= target_rank: continue
            bucket, sub, rel = (2, 1, "local")
        elif rset <= _HUMBLE_ROLES or is_app: bucket, sub, rel = (2, 0, "local")
        else: continue
        ranked.append((bucket, sub, -ch["gold"], -ch["age"], ch_id, {"cid": ch_id, "name": ch["name"], "relation": rel, "gold": ch["gold"], "age": ch["age"], "roles": ch["roles"], "entry_fine_d": entry_fine_for(kind, rel)}))
    ranked.sort(key=lambda x: x[:5])
    return [x[5] for x in ranked[:max(1, int(limit or 1))]]

def select_living_candidate(conn, county_id: str, struct_id: str, kind: str, role: str, *, dead_cid: str = "", day_ord: int = 0) -> dict | None:
    hits = list_candidates(conn, county_id, struct_id, kind, role, dead_cid=dead_cid, day_ord=day_ord, limit=1)
    return hits[0] if hits else None
def is_keeper_death(conn, struct_id: str, kind: str, blob, roles, dead_cid: str, pre_work: str = "") -> bool:
    b, k, rset = _jdict(blob), str(kind or ""), {str(r) for r in (roles or ())}
    if "Player" in rset or b.get("charter_category") == "Residential" or k in workplace.RESIDENTIAL_SUBCATS or k in ("Keep", "") or b.get("point_scene") or b.get("manor") or oc.is_unpeopled(b, k): return False
    mrole = role_for_kind(k)
    living = [w for w in workplace.workers_or_located(conn, struct_id) if w["id"] != str(dead_cid) and "Player" not in (w.get("roles") or ())]
    return False if any(mrole in (w.get("roles") or ()) for w in living) else ((mrole in rset or "Keeper" in rset or "Wise Woman" in rset) or (str(pre_work or "") == str(struct_id) and not living))
def is_structure_vacant(conn, struct_id: str) -> bool:
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.blob", {"id": str(struct_id)})
    b = _jdict(row[0]) if row else {}
    return bool(row and (b.get("keeper_vacant") or b.get("witch_hut_vacant") or str(struct_id) in (load_state(conn).get("vacancies") or {})))
def _open_franchise_petition(conn, pid: str, cand_cid: str, sid: str, cid: str, kind: str, role: str, fine_d: int, rel: str, d_ord: int, s_name: str = "") -> tuple[str, str]:
    try:
        from db import petitions
        label = f"the {kind} ({s_name})" if s_name and s_name != kind else f"the {kind}"
        rec = petitions.open_petition(conn, "franchise_grant", cand_cid, d_ord, pid=pid, matter=f"{label} for {fine_d}d",
                                      extra={"struct_id": sid, "county_id": cid, "kind": kind, "role": role, "entry_fine_d": fine_d, "relation": rel})
        return ("petition", rec["id"]) if rec else ("awaiting_grant", "")
    except Exception as exc: print(f"[franchises] petition open skipped for {sid}: {exc}"); return ("awaiting_grant", "")

def on_keeper_vacated(conn, struct_id: str, kind: str, dead_cid: str, day_ord: int) -> dict:
    """Mark `struct_id` vacant, record in `GameState.franchise_state`, and route by tier (1/2/3)."""
    d_ord, meta = _today_ord(conn, day_ord), _struct_meta(conn, struct_id, kind)
    if not meta: return {"ok": False, "status": "missing"}
    sid, cid, eff_kind, tier, role = meta["sid"], meta["county_id"], meta["kind"], meta["tier"], meta["role"]
    if dead_cid and workplace.workplace_of(conn, str(dead_cid)) == sid: workplace.clear_workplace(conn, str(dead_cid))
    _update_struct_blob(conn, sid, lambda b: b.update({"keeper_vacant": True, "ever_staffed": True, "vacated_day": d_ord, **({"witch_hut_vacant": True} if eff_kind == "Swamp Witch's Hut" else {})}))
    if is_religious_structure(meta["blob"], eff_kind):
        st = load_state(conn)
        if st["vacancies"].pop(sid, None) is not None: save_state(conn, st)
        return {"ok": True, "vacant": True, "religious": True, "struct_id": sid, "county_id": cid, "kind": eff_kind, "status": "vacant"}
    pid, st = sites.player_id(conn), load_state(conn)
    player_held = bool(pid and cid and cid in sites.counties_held(conn, pid))
    if dead_cid and (st["claims"].get(sid) or {}).get("owner_cid") == str(dead_cid): st["claims"].pop(sid, None)
    vac = {"struct_id": sid, "county_id": cid, "kind": eff_kind, "role": role, "tier": tier, "prior_cid": str(dead_cid or ""),
           "vacated_day": d_ord, "status": "vacant", "petition_id": "", "candidate_cid": "", "relation": "", "entry_fine_d": 0, "due_day": 0, "refused_cids": []}
    if tier == 1 and (cand := select_living_candidate(conn, cid, sid, eff_kind, role, dead_cid=dead_cid, day_ord=d_ord)):
        fine_d = entry_fine_for(eff_kind, cand["relation"]); vac.update(candidate_cid=cand["cid"], relation=cand["relation"], entry_fine_d=fine_d)
        if player_held: vac["status"], vac["petition_id"] = _open_franchise_petition(conn, pid, cand["cid"], sid, cid, eff_kind, role, fine_d, cand["relation"], d_ord, meta["name"])
        else: vac.update(status="scheduled", due_day=d_ord + 14)
    elif tier == 2:
        cand = select_living_candidate(conn, cid, sid, eff_kind, role, dead_cid=dead_cid, day_ord=d_ord)
        vac.update(status="scheduled" if cand else "vacant", due_day=d_ord + 7, **({"candidate_cid": cand["cid"], "relation": cand["relation"]} if cand else {}))
    st["vacancies"][sid] = vac; save_state(conn, st)
    return {"ok": True, "vacant": True, **vac}

def on_franchise_refused(conn, struct_id: str, candidate_cid: str, petition_id: str = "") -> None:
    if conn is None or not struct_id: return
    st, sid = load_state(conn), str(struct_id)
    if isinstance(vac := st["vacancies"].get(sid), dict):
        vac["refused_cids"] = list(dict.fromkeys(list(vac.get("refused_cids") or []) + ([str(candidate_cid)] if candidate_cid else [])))
        if not petition_id or vac.get("petition_id") == petition_id: vac.update(petition_id="", candidate_cid="", status="vacant")
        save_state(conn, st)

def clear_vacancy_petition(conn, struct_id: str, petition_id: str = "") -> None:
    if conn is None or not struct_id: return
    st, sid = load_state(conn), str(struct_id)
    if isinstance(vac := st["vacancies"].get(sid), dict) and (not petition_id or vac.get("petition_id") == petition_id):
        vac.update(petition_id="", candidate_cid="", status="vacant"); save_state(conn, st)
def _bind_econ_master(conn, county_id: str, struct_id: str, cand_cid: str, econ_st=None) -> None:
    try:
        from db import econ
        own, est = econ_st is None, (econ_st if isinstance(econ_st, dict) else (econ.live_get(conn, "econ") or econ.load(conn)))
        cty = (est.get("counties") or {}).get(str(county_id)) if isinstance(est, dict) else None
        if not isinstance(cty, dict): return
        par = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN p.id ORDER BY p.id LIMIT 1", {"s": str(struct_id)})
        sids = {str(struct_id)} | ({str(par[0])} if par and par[0] else set())
        for ind in cty.get("industries") or ():
            if isinstance(ind, dict) and (str(ind.get("structure_id") or "") == str(struct_id) or str(ind.get("site_id") or "") in sids):
                ind.update(master_cid=str(cand_cid), structure_id=str(struct_id), vacant_since=0); (est.get("succession") or {}).pop(str(ind.get("id") or ""), None)
                if own and econ.live_get(conn, "econ") is None: econ.save(conn, est)
                return
    except Exception as exc: print(f"[franchises] econ bind skipped for {struct_id}: {exc}")

def apply_franchise_grant(conn, pid: str, struct_id: str, candidate_cid: str, fine_d: int = 0, *, waive: bool = False, defer: bool = False, day_ord: int = 0, econ_st=None) -> dict:
    """Install living `candidate_cid` at `struct_id` with strict penny-for-penny coin conservation."""
    cid_ch, meta = str(candidate_cid or ""), _struct_meta(conn, struct_id)
    if not meta or not cid_ch: return {"ok": False, "reason": "Missing structure or candidate."}
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_dead, false), coalesce(c.home_id, '')", {"c": cid_ch})
    if not crow or bool(crow[1]): return {"ok": False, "reason": "The candidate is no longer living."}
    sid, kind, role, county_id, d_ord = meta["sid"], meta["kind"], meta["role"], meta["county_id"], _today_ord(conn, day_ord)
    req_fine, paid_d, deferred_d = max(0, int(fine_d or 0)), 0, 0
    if not waive and req_fine > 0:
        if defer: deferred_d = req_fine
        else:
            from db import purse, tolls
            tid = tolls.county_title(conn, county_id) if county_id else None
            dst = (purse.TITLE, tid) if tid else ((purse.CHAR, str(pid)) if pid else None)
            paid_d = purse.transfer(conn, (purse.CHAR, cid_ch), dst, req_fine, f"Franchise entry fine for {meta['name'] or kind}", partial=True, key=f"franchise|{sid}|{cid_ch}|{d_ord}", day_ord=d_ord) if dst else 0
            deferred_d = max(0, req_fine - paid_d)
    old_wp = workplace.workplace_of(conn, cid_ch)
    workplace.ensure_schema(conn); workplace.set_workplace(conn, cid_ch, sid, role=role)
    roles = list(dict.fromkeys([str(r) for r in (crow[0] or []) if r and not str(r).endswith(("'s Apprentice", "'s Hand")) and str(r) not in ("Apprentice", "Hand")] + ["Resident", role]))
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid_ch, "r": roles})
    if kind not in workplace.COMMUTER_SUBCATS or location_chain.county_of_location(conn, str(crow[2] or "")) != county_id:
        workplace.anchor_home(conn, cid_ch, sid, assign_bed=True)
    _update_struct_blob(conn, sid, lambda b: (b.update(keeper_vacant=False, ever_staffed=True), b.pop("witch_hut_vacant", None)))
    _bind_econ_master(conn, county_id, sid, cid_ch, econ_st=econ_st)
    st = load_state(conn); st["vacancies"].pop(sid, None)
    st["grants"][sid] = {"keeper_cid": cid_ch, "kind": kind, "paid_d": paid_d, "deferred_d": deferred_d, "waived": bool(waive), "day_ord": d_ord}
    save_state(conn, st)
    if old_wp and old_wp != sid and (om := _struct_meta(conn, old_wp)):
        if om["blob"].get("charter_category") != "Residential" and om["kind"] not in workplace.RESIDENTIAL_SUBCATS and om["kind"] not in ("Keep", "") and not is_religious_structure(om["blob"], om["kind"]):
            rem_occ = [w for w in workplace.workers_or_located(conn, old_wp) if w["id"] != cid_ch and "Player" not in (w.get("roles") or ())]
            if not any(om["role"] in (w.get("roles") or ()) for w in rem_occ):
                on_keeper_vacated(conn, old_wp, om["kind"], cid_ch, d_ord)
    return {"ok": True, "struct_id": sid, "county_id": county_id, "candidate_cid": cid_ch, "kind": kind, "role": role, "paid_d": paid_d, "deferred_d": deferred_d, "waived": bool(waive), "deferred": bool(defer)}

def _record_franchise_crime(conn, kind: str, actor_cid: str, victim_cid: str, county_id: str, struct_id: str, d_ord: int, detail: dict, witnesses=(), facts=()) -> tuple[str, str]:
    from db import deeds, justice_engine as je, market_crimes as mc, virtues
    deeds.configure(conn); je.configure(conn); lord, fort_id = mc._county_soke(conn, county_id)
    vic, minute, ev_key = str(victim_cid or lord or ""), max(1, int(d_ord)) * 1440 + 720, f"{kind}_{county_id}_{actor_cid}_{struct_id}_{d_ord}"
    did = deeds.record(conn, kind, str(actor_cid), victim_id=vic, place_id=str(struct_id), fort_id=fort_id, county_id=str(county_id), minute=minute, crime_key=kind, facts=tuple(facts or ()), origin="franchise", deed_id=f"deed_{ev_key}") or ""
    case_id = (je.mint_case(conn, ev_key, kind, str(actor_cid), accuser_id=lord, victim_id=vic, fort_id=fort_id, county_id=str(county_id), minted_minute=minute, detail=dict(detail or {}), deed_id=did, state="accused" if lord else "grievance") or "") if (did and kind in ("bribery", "embezzlement")) else ""
    shows, betrays = virtues.DEED_VIRTUES.get(kind, ((), ()))
    for wcid in sorted({str(w) for w in (witnesses or ()) if w and str(w) != str(actor_cid)}):
        if did: deeds.learn(conn, wcid, did, "saw", minute, queue=False)
        virtues.judge(conn, wcid, str(actor_cid), shows, betrays, virtues.W_FIRSTHAND, f"franchise {kind}", deed_id=did, wronged=(wcid == vic))
    return did, case_id

def steward_bribe_hook(conn, county_id: str, struct_id: str, crony_cid: str, steward_cid: str, bribe_d: int, day_ord: int, *, witnesses=()) -> dict:
    """Dishonest steward (`honest is False` or county corruption >= 35) accepts coin-conserving bribe."""
    from db import finance_engine as fe, graft, market_crimes as mc, purse, tolls
    cid, sid, crony, stw, d_ord, amt = str(county_id or ""), str(struct_id or ""), str(crony_cid or ""), str(steward_cid or ""), _today_ord(conn, day_ord), max(0, int(bribe_d or 0))
    if conn is None or not cid or not crony or not stw or amt <= 0: return {"ok": False, "accepted": False, "reason": "Invalid bribe offer."}
    c_row = _one(conn, "MATCH (l:LocationNode {id: $c}) RETURN l.blob", {"c": cid})
    corr, tid = graft.corruption_of(_jdict(c_row[0]) if c_row else {}), tolls.county_title(conn, cid)
    snap = (fe._load_state(conn).get("steward") or {}).get(tid) or {}
    dishonest = (snap.get("honest") is False) or (corr >= CORRUPT_STEWARD_MIN)
    if not dishonest and snap.get("honest") is not True:
        sr = _one(conn, "MATCH (c:Character {id: $s}) RETURN c.visible_traits, c.hidden_traits", {"s": stw})
        toks = {str(t).strip().lower() for t in (list((sr[0] if sr else []) or []) + list((sr[1] if sr else []) or []))}
        dishonest = ("honest" not in toks) and bool(toks & {"deceitful", "greedy", "arbitrary", "embezzler", "thief"})
    if not dishonest:
        did, case_id = _record_franchise_crime(conn, "bribery", crony, stw, cid, sid, d_ord, {"struct_id": sid, "bribe_d": amt, "refused": True}, witnesses=list(witnesses or ()) + [stw])
        return {"ok": True, "accepted": False, "paid_d": 0, "deed_id": did, "case_id": case_id, "reason": "The steward refused the bribe."}
    moved = purse.transfer(conn, (purse.CHAR, crony), (purse.CHAR, stw), amt, f"Franchise bribe for {sid}", partial=False, day_ord=d_ord)
    if moved < amt: return {"ok": False, "accepted": False, "paid_d": 0, "reason": "Insufficient coin for bribe."}
    st = load_state(conn)
    if sid in st["vacancies"]: st["vacancies"][sid].update(favoured_cid=crony, steward_cid=stw, skimmed_d=moved); save_state(conn, st)
    lord, _fort = mc._county_soke(conn, cid); bw = list(witnesses or ())
    b_did, b_case = _record_franchise_crime(conn, "bribery", crony, lord or stw, cid, sid, d_ord, {"struct_id": sid, "steward_cid": stw, "bribe_d": moved}, witnesses=bw or [w for w in (lord, stw) if w and w != crony])
    e_did, e_case = _record_franchise_crime(conn, "embezzlement", stw, lord or "", cid, sid, d_ord, {"struct_id": sid, "crony_cid": crony, "skimmed_d": moved}, witnesses=bw or [w for w in (lord, crony) if w and w != stw])
    return {"ok": True, "accepted": True, "paid_d": moved, "corruption": corr, "bribery_deed": b_did, "bribery_case": b_case, "embezzlement_deed": e_did, "embezzlement_case": e_case}

def _find_border_migrant(conn, county_id: str, d_ord: int, econ_st=None) -> tuple[str, str] | None:
    borders = [str(r[0]) for r in _rows(conn, "MATCH (a:LocationNode {id: $c})-[:BORDERS]-(b:LocationNode {type: 'County'}) RETURN DISTINCT b.id ORDER BY b.id", {"c": str(county_id)}) if r[0] and str(r[0]) != str(county_id)]
    if not borders: return None
    restr, away = _restricted_sets(conn), set()
    try:
        from db import journey_runtime, merchant_stay, merchant_travel as _mt, visits
        away = journey_runtime.travelling_cids(_mt._journeys(conn)) | merchant_stay.staying_cids(econ_st or {}) | visits.live_cids(conn)
    except Exception: pass
    for nb in borders:
        chars, wp_map = _free_county_adults(conn, nb, d_ord, restricted=restr)
        cids = [c for c in sorted(chars) if not wp_map.get(c) and not chars[c].get("serves_cid") and c not in away and (chars[c]["rset"] <= _HUMBLE_ROLES)]
        wed = ({str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[:MARRIED_TO]-(s:Character) WHERE c.id IN $ids AND coalesce(s.is_dead, false) = false RETURN DISTINCT c.id", {"ids": cids})} if cids else set())
        for ch_id in cids:
            if ch_id not in wed: return nb, ch_id
    return None

def daily_vacancy_pass(conn, day_ord: int, econ_st=None) -> dict:
    """Idempotent daily pass: fill Tier 2 vacancies from living locals & slow organic migrant trickle."""
    d_ord = _today_ord(conn, day_ord); out = {"day_ord": d_ord, "skipped": False, "filled": [], "migrated": []}
    if conn is None: return out
    st = load_state(conn)
    if int(st.get("last_day_ord") or 0) >= d_ord: out["skipped"] = True; return out
    st["last_day_ord"] = d_ord; save_state(conn, st)
    if not (vacs := dict(st.get("vacancies") or {})): return out
    from db import econ, econ_catalog as ec, petitions
    est = econ_st if isinstance(econ_st, dict) else (econ.live_get(conn, "econ") or econ.load(conn))
    pid = sites.player_id(conn); player_held, migrant_counties = (set(sites.counties_held(conn, pid)) if pid else set()), set()
    for sid in sorted(vacs):
        vac = vacs[sid]; cid, kind, tier = str(vac.get("county_id") or ""), str(vac.get("kind") or ""), int(vac.get("tier") or 2)
        if not cid or tier == 3 or kind in _RELIGIOUS_KINDS or not is_finite_county(conn, cid): continue
        if (pet_id := str(vac.get("petition_id") or "")) and petitions.petition_by_id(conn, pet_id) is None:
            clear_vacancy_petition(conn, sid, pet_id); vac["petition_id"], vac["status"] = "", "vacant"
        role, filled_now = str(vac.get("role") or role_for_kind(kind)), False
        if (tier == 2 or (tier == 1 and vac.get("status") == "scheduled" and cid not in player_held)) and int(vac.get("due_day") or 0) <= d_ord:
            cand = select_living_candidate(conn, cid, sid, kind, role, dead_cid=vac.get("prior_cid") or "", day_ord=d_ord)
            fine = 0 if tier == 2 else (entry_fine_for(kind, cand["relation"]) if cand else 0)
            if cand and apply_franchise_grant(conn, pid if tier == 2 else "", sid, cand["cid"], fine_d=fine, waive=(tier == 2), day_ord=d_ord, econ_st=est).get("ok"):
                out["filled"].append({"struct_id": sid, "cid": cand["cid"], "tier": tier}); filled_now = True
        if filled_now or vac.get("petition_id") or cid in migrant_counties or d_ord - int(vac.get("vacated_day") or d_ord) <= MIGRANT_VACANCY_DAYS: continue
        band = str((((est or {}).get("counties") or {}).get(cid) or {}).get("band") or ec.BAND_ENOUGH)
        if band in (ec.BAND_DEARTH, ec.BAND_FAMINE) or not (mig := _find_border_migrant(conn, cid, d_ord, econ_st=est)): continue
        src_cid, mig_cid = mig; migrant_counties.add(cid)
        if tier == 2 or cid not in player_held:
            if not apply_franchise_grant(conn, pid if cid in player_held else "", sid, mig_cid, fine_d=0 if tier == 2 else entry_fine_for(kind, "local"), waive=(tier == 2), day_ord=d_ord, econ_st=est).get("ok"):
                continue
        else:
            s_row = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1", {"c": cid})
            house = workplace.pick_residential_house(conn, str(s_row[0]))[0] if s_row else None
            workplace.anchor_home(conn, mig_cid, house or (str(s_row[0]) if s_row else cid), assign_bed=bool(house))
            fine_d = entry_fine_for(kind, "local"); status, pet_id = _open_franchise_petition(conn, pid, mig_cid, sid, cid, kind, role, fine_d, "local", d_ord)
            st2 = load_state(conn)
            if sid in st2["vacancies"]: st2["vacancies"][sid].update(candidate_cid=mig_cid, relation="local", entry_fine_d=fine_d, status=status, petition_id=pet_id); save_state(conn, st2)
        st3 = load_state(conn); st3["migrant_log"] = (st3.get("migrant_log") or [])[-(_MIGRANT_LOG_CAP - 1):] + [{"day": d_ord, "from_county": src_cid, "to_county": cid, "struct_id": sid, "cid": mig_cid}]
        save_state(conn, st3); out["migrated"].append({"from_county": src_cid, "to_county": cid, "struct_id": sid, "cid": mig_cid})
    return out

def _at_struct(conn, cid: str, sid: str, locations=None) -> bool:
    cur = str(locations.get(cid) or "") if isinstance(locations, dict) and locations.get(cid) else ""
    if not cur:
        r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)})
        cur = str(r[0]) if r else ""
    return bool(cur and (cur == str(sid) or str(sid) in {n for n, _ in location_chain._chain(conn, cur)}))

def claim_marginal_poi(conn, cid: str, struct_id: str, day_ord: int = 0, *, witnesses=None, locations=None) -> dict:
    """Claim a vacant Tier 3 marginal POI (requires presence); refuse & record trespass/poaching on Tier 1."""
    ch_id, d_ord, meta = str(cid or ""), _today_ord(conn, day_ord), _struct_meta(conn, struct_id)
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_dead, false)", {"c": ch_id}) if (conn and ch_id) else None
    if not crow or bool(crow[1]): return {"ok": False, "reason": "Only a living soul may claim a shelter."}
    if not meta: return {"ok": False, "reason": "No structure stands here to claim."}
    sid, kind, tier, county_id, blob = meta["sid"], meta["kind"], meta["tier"], meta["county_id"], meta["blob"]
    if not _at_struct(conn, ch_id, sid, locations=locations):
        return {"ok": False, "reason": "You must stand at the site in person to claim it."}
    occ = [w for w in workplace.workers_or_located(conn, sid) if w["id"] != ch_id and "Player" not in (w.get("roles") or ())]
    if tier == 1:
        wits = sorted({str(w) for w in (witnesses if witnesses is not None else [o["id"] for o in occ]) if w and str(w) != ch_id})
        did = _record_franchise_crime(conn, "trespass", ch_id, occ[0]["id"] if occ else "", county_id, sid, d_ord, {"struct_id": sid, "kind": kind}, witnesses=wits, facts=("poaching",) if kind == "Ranger's Outpost" else ())[0] if wits else ""
        return {"ok": False, "refused": True, "tier": 1, "kind": kind, "deed_id": did, "witnesses": wits, "reason": f"{meta['name'] or kind} is a lordly franchise and cannot be squatted."}
    if tier != 3: return {"ok": False, "refused": True, "tier": tier, "kind": kind, "reason": "Only marginal wilderness shelters may be claimed directly."}
    st = load_state(conn)
    if isinstance(ex := st["claims"].get(sid), dict) and ex.get("owner_cid") and str(ex["owner_cid"]) != ch_id:
        er = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": str(ex["owner_cid"])})
        if er and not bool(er[0]): return {"ok": False, "tier": 3, "kind": kind, "reason": "Another already holds this shelter."}
    if occ or (not blob.get("keeper_vacant") and not blob.get("witch_hut_vacant")): return {"ok": False, "tier": 3, "kind": kind, "reason": "This shelter is still inhabited."}
    st["claims"][sid] = {"owner_cid": ch_id, "kind": kind, "county_id": county_id, "claimed_day": d_ord}; st["vacancies"].pop(sid, None); save_state(conn, st)
    _update_struct_blob(conn, sid, lambda b: (b.update(claimed_by=ch_id, keeper_vacant=False, ever_staffed=True), b.pop("witch_hut_vacant", None)))
    if "Player" not in (crow[0] or ()):
        workplace.ensure_schema(conn); workplace.set_workplace(conn, ch_id, sid, role=meta["role"]); workplace.anchor_home(conn, ch_id, sid, assign_bed=True)
    return {"ok": True, "struct_id": sid, "owner_cid": ch_id, "kind": kind, "tier": 3, "claimed_day": d_ord}

def franchise_state_view(conn, pid: str, struct_id: str | None = None, county_id: str | None = None) -> dict:
    """Clean read-only view for Wave 2 API/UI (single structure or county vacancy list)."""
    if conn is None: return {"ok": False}
    st = load_state(conn)
    if struct_id:
        meta = _struct_meta(conn, struct_id)
        if not meta: return {"ok": False, "struct_id": str(struct_id), "vacant": False, "tier": 2, "kind": "", "entry_fine_d": 0, "candidates": [], "can_claim": False, "keeper_cid": "", "keeper_name": ""}
        sid, kind, tier, role, cid, blob = meta["sid"], meta["kind"], meta["tier"], meta["role"], str(county_id or meta["county_id"]), meta["blob"]
        occ = [w for w in workplace.workers_or_located(conn, sid) if "Player" not in (w.get("roles") or ())]
        keeper = next((w for w in occ if role in (w.get("roles") or ())), occ[0] if occ else None)
        vac, claim = st["vacancies"].get(sid) or {}, st["claims"].get(sid) or {}
        vacant = bool(blob.get("keeper_vacant") or blob.get("witch_hut_vacant") or (sid in st["vacancies"]) or not occ)
        cands = list_candidates(conn, cid, sid, kind, role, limit=3) if (vacant and tier in (1, 2) and blob.get("charter_category") != "Residential" and kind not in workplace.RESIDENTIAL_SUBCATS and kind not in ("Keep", "") and not is_religious_structure(blob, kind)) else []
        if tier != 1: cands = [{**c, "entry_fine_d": 0} for c in cands]
        fine_d = (int(vac.get("entry_fine_d") or (cands[0]["entry_fine_d"] if cands else entry_fine_for(kind))) if tier == 1 else 0)
        return {"ok": True, "struct_id": sid, "county_id": cid, "name": meta["name"], "kind": kind, "role": role, "tier": tier, "vacant": vacant, "entry_fine_d": fine_d,
                "candidates": cands, "can_claim": bool(tier == 3 and vacant and not occ and not claim.get("owner_cid")), "claimed_by": str(claim.get("owner_cid") or ""),
                "petition_id": str(vac.get("petition_id") or ""), "keeper_cid": str(keeper["id"]) if keeper else "", "keeper_name": str(keeper["name"]) if keeper else ""}
    cset = {str(county_id)} if county_id else (set(sites.counties_held(conn, pid)) if pid else set())
    items = [franchise_state_view(conn, pid, sid, county_id=v.get("county_id")) for sid, v in sorted((st.get("vacancies") or {}).items()) if not cset or v.get("county_id") in cset]
    return {"ok": True, "county_id": str(county_id or ""), "vacancies": items,
            "claims": {sid: v for sid, v in sorted((st.get("claims") or {}).items()) if not cset or v.get("county_id") in cset}}
