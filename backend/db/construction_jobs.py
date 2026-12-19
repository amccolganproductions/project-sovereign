"""Living construction crews, site inspection, injuries, corvee petitions & salvage.

Stores live construction station jobs under `GameState.station_queues` via
`station_jobs` (keyed `f"{site_id}|construction"`, never in `Structure.blob`).
"""
import datetime, json, zlib
from db import location_chain, station_jobs, workplace

INJURY_CARE_D, INJURY_DAILY_P, SALVAGE_SHARE = 12, 0.0055, 0.40
CORVEE_PET_COOLDOWN, INJURY_COOLDOWN = 14, 14
TRADE_ROLES = frozenset({"mason", "master mason", "carpenter", "quarryman", "woodcutter", "stonecutter", "builder"})
HAND_ROLES = frozenset({"labourer", "laborer", "carter", "bricklayer", "sawyer", "thatcher", "plasterer", "apprentice", "hand"})
CORVEE_ROLES = frozenset({"farmer", "farmhand", "peasant", "cottager", "woodsman", "resident"})
SKIP_ROLES = frozenset({
    "player", "master of works", "lord", "lady", "king", "queen", "duke", "duchess", "count", "countess",
    "steward", "chancellor", "marshal", "spymaster", "seneschal", "chaplain", "bishop", "priest", "abbot",
    "abbess", "monk", "nun", "imam", "rabbi", "godi", "volkhv", "guard", "watchman", "gate guard", "merchant",
})
_HOOKS_DONE = [False]

def _h01(*p) -> float: return (zlib.crc32("|".join(str(x) for x in p).encode("utf-8")) % 100_000) / 100_000.0
def _rows(conn, q, p=None): return workplace._rows(conn, q, p)
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _site_id_of(cid, act): return str((act or {}).get("site_id") or (act or {}).get("place_id") or cid or "").strip()
def _char_cols(conn):
    c = conn.__dict__.get("_sov_cj_char_cols")
    if c is None:
        try: c = frozenset(r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *"))
        except Exception: c = frozenset()
        conn.__dict__["_sov_cj_char_cols"] = c
    return c
def _today_and_now(conn, day_ord=None, now_min=0):
    if now_min and int(now_min) >= 1440:
        nm = int(now_min); return (int(day_ord) if day_ord else nm // 1440), nm
    nm = station_jobs._now_min(conn) if conn is not None else 0
    if day_ord: d = int(day_ord); return d, (nm if nm // 1440 == d else d * 1440 + 420)
    d0 = nm // 1440 if nm >= 1440 else datetime.date(1066, 1, 1).toordinal()
    return d0, (nm if nm >= 1440 else d0 * 1440 + 420)
def _node_dict(conn, nid):
    r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id, l.name, l.type, l.x, l.y", {"id": str(nid)}) if (nid and conn is not None) else None
    return {"id": str(r[0]), "name": str(r[1] or ""), "type": str(r[2] or ""), "x": r[3], "y": r[4]} if r else None
def _wp_target_of(conn, cid, act):
    a = act if isinstance(act, dict) else {}
    return next((s for c in (a.get("site_id"), a.get("place_id"), cid) if (s := str(c or "").strip()) and _node_dict(conn, s)), "")
def _county_lord(conn, cid):
    r = _one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode {id: $c}) "
                   "WHERE coalesce(h.is_dead, false) = false RETURN h.id, t.id ORDER BY h.id, t.id LIMIT 1",
             {"c": str(cid)}) if (cid and conn is not None) else None
    return (str(r[0]), str(r[1])) if r else ("", "")
def _holds_county(conn, pid, cid):
    if not pid or not cid or conn is None: return False
    if _county_lord(conn, cid)[0] == str(pid): return True
    try: from db import sites; return str(cid) in set(sites.counties_held(conn, str(pid)) or ())
    except Exception: return False
def _all_jobs(conn):
    data = station_jobs._load_all(conn) if conn is not None else {}
    return [(qk, st, j) for qk in sorted(data)
            if isinstance((st := data.get(qk)), dict) and st.get("kind") == "construction" and st.get("items") for j in st["items"]]
def _find_job(conn, *, site_id="", county_id="", place_id="", work_key=""):
    sid, cid, pid, wk = str(site_id or ""), str(county_id or ""), str(place_id or ""), str(work_key or "")
    for qk, _st, j in _all_jobs(conn):
        m, base = j.get("meta") or {}, station_jobs.base_station_id(qk)
        if sid and sid in (base, str(m.get("site_id") or ""), str(m.get("wp_target") or "")): return qk, j
        if pid and str(m.get("place_id") or "") == pid and (not wk or str(m.get("work_key") or "") == wk): return qk, j
        if cid and str(m.get("county_id") or "") == cid and (not wk or str(m.get("work_key") or "") == wk): return qk, j
    return None, None
def _update_job_meta(conn, qk, job_id, fn):
    if not qk or not job_id: return
    data = station_jobs._load_all(conn)
    for it in ((data.get(qk) or {}).get("items") or ()):
        if it.get("id") == job_id: fn(it.setdefault("meta", {})); station_jobs._save_all(conn, data); return
def _resolve_target(conn, target, county_id=""):
    t, c_hint = str(target or "").strip(), str(county_id or "").strip()
    if not (t or c_hint) or conn is None: return "", "", None, None
    for kw in (({"site_id": t}, {"place_id": t}, {"county_id": t}) if t else ()):
        qk, j = _find_job(conn, **kw)
        if j: return str((j.get("meta") or {}).get("county_id") or ""), station_jobs.base_station_id(qk), qk, j
    chain = location_chain._chain(conn, t) if t else []
    for anc, _ty in chain:
        for kw in ({"site_id": anc}, {"place_id": anc}):
            qk, j = _find_job(conn, **kw)
            if j: return str((j.get("meta") or {}).get("county_id") or ""), station_jobs.base_station_id(qk), qk, j
    nd = _node_dict(conn, t) if t else None
    cid = (t if (nd and nd["type"] == "County") else next((str(l) for l, ty in chain if ty == "County"), "")) or c_hint
    if cid:
        qk, j = _find_job(conn, county_id=cid)
        if j: return cid, station_jobs.base_station_id(qk), qk, j
    return cid, t or cid, None, None

def _ensure_county_unpacked(conn, county_id, place_id=""):
    """Lazy unpack guardrail: unpack ONE settlement layout ONLY when the county has 0 non-fort structures."""
    setts = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.type ORDER BY s.id", {"c": str(county_id)})
    if not setts or _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"c": str(county_id)}):
        return False
    sids = [str(r[0]) for r in setts]
    target = str(place_id) if str(place_id) in sids else next((str(r[0]) for r in setts if r[1] == "Settlement"), sids[0])
    try: from db import generate_on_demand; generate_on_demand.ensure_settlement_layout(conn, target); return True
    except Exception as exc: print(f"[construction_jobs] lazy unpack skipped for {target}: {exc}"); return False

def _recruit_crew(conn, county_id, corvee, day_ord, now_min, limit):
    """Finite living county adult hands ranked trades > labourers > village/unposted hands. Never mints NPCs."""
    from db import ages, schedule_model as sm
    busy = {str(c) for _qk, _st, j in _all_jobs(conn) for c in ((j.get("meta") or {}).get("crew_cids") or ())}
    clergy, today = {str(r).lower() for r in sm.CLERGY_ROLES}, datetime.date.fromordinal(max(1, int(day_ord)))
    co_col, raw = ("coalesce(ch.council_of, '')" if "council_of" in _char_cols(conn) else "''"), {}
    for hop in ("", "-[:CONTAINS]->(:LocationNode)", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)"):
        q = (f"MATCH (c:LocationNode {{id: $c}})-[:CONTAINS]->(p:LocationNode){hop}<-[:LOCATED_IN]-(ch:Character) "
             f"WHERE p.type <> 'Fortification' AND coalesce(ch.is_dead, false) = false AND coalesce(ch.is_noble, false) = false "
             f"RETURN ch.id, ch.name, ch.roles, ch.dob, {co_col}, p.type")
        for cid, cname, roles, dob, council_of, ptype in _rows(conn, q, {"c": str(county_id)}):
            cs = str(cid)
            if cs in raw or cs in busy or council_of: continue
            rlist = [str(r).strip() for r in (roles or ()) if str(r or "").strip()]
            lows = {r.lower() for r in rlist}
            if lows & SKIP_ROLES or lows & clergy: continue
            db_d = (dob.date() if hasattr(dob, "date") else dob) if dob is not None else None
            if ages.is_minor((today.year - db_d.year - ((today.month, today.day) < (db_d.month, db_d.day))) if db_d else None): continue
            raw[cs] = {"cid": cs, "name": str(cname or ""), "roles": rlist, "lows": lows, "ptype": str(ptype or "")}
    free_ids = {w["cid"] for w in station_jobs._filter_free_workers(conn, list(raw.values()), now_min)} if raw else set()
    if not free_ids: return []
    wp_map, ranked = workplace.bulk_workplaces(conn, sorted(free_ids)), []
    for cs in sorted(free_ids):
        info, lows, has_wp = raw[cs], raw[cs]["lows"], int(cs in wp_map)
        if lows & TRADE_ROLES: ranked.append((0, has_wp, cs, next(r for r in info["roles"] if r.lower() in TRADE_ROLES)))
        elif lows & HAND_ROLES: ranked.append((1, has_wp, cs, next(r for r in info["roles"] if r.lower() in HAND_ROLES)))
        elif (corvee and info["ptype"] in ("Village", "Hamlet")) or (lows & CORVEE_ROLES) or not has_wp:
            ranked.append((2 if ((corvee and info["ptype"] in ("Village", "Hamlet")) or not has_wp) else 3, has_wp, cs, "Labourer"))
    ranked.sort()
    return [(cs, role) for _t, _w, cs, role in ranked[:max(1, int(limit))]]

def _restore_crew(conn, prior_wp):
    n = 0
    for cid, prev in sorted((prior_wp or {}).items()):
        psid = str(prev[0] or "") if isinstance(prev, (list, tuple)) and prev else ""
        prole = str(prev[1] or "") if isinstance(prev, (list, tuple)) and len(prev) > 1 else ""
        workplace.set_workplace(conn, cid, psid, role=prole) if (psid and _node_dict(conn, psid)) else workplace.clear_workplace(conn, cid)
        n += 1
    return n

def _county_has_inhabitants(conn, county_id) -> bool:
    """True when the county has any non-fort Structure or any Character (living or dead)."""
    if _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE p.type <> 'Fortification' AND b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1", {"c": str(county_id)}):
        return True
    return any(_one(conn, f"MATCH (c:LocationNode {{id: $c}})-[:CONTAINS]->(p:LocationNode){hop}<-[:LOCATED_IN]-(ch:Character) RETURN ch.id ORDER BY ch.id LIMIT 1", {"c": str(county_id)})
               for hop in ("", "-[:CONTAINS]->(:LocationNode)", "-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(:LocationNode)"))

def open_site(conn, county_id, act, day_ord, now_min=0) -> dict:
    """Recruit 2-4 living county hands, preserve prior WORKS_AT, and enqueue a construction job."""
    if conn is None or not county_id or not isinstance(act, dict): return {"crew_cids": [], "site_id": "", "job_id": ""}
    from db import finance_works as fw
    register_hooks()
    d_ord, now_i = _today_and_now(conn, day_ord=day_ord, now_min=now_min)
    key, site_id, place_id = str(act.get("key") or ""), _site_id_of(county_id, act), str(act.get("place_id") or "")
    spec = fw.WORKS.get(key) or {}
    corvee = bool(spec.get("corvee"))
    _ensure_county_unpacked(conn, county_id, place_id=place_id)
    wp_target, owner_cid = _wp_target_of(conn, county_id, act), str(act.get("lord_cid") or "") or _county_lord(conn, county_id)[0]
    crew_pairs = _recruit_crew(conn, county_id, corvee, d_ord, now_i, limit=(4 if corvee else 3))
    if not crew_pairs and not _county_has_inhabitants(conn, county_id):
        return {"crew_cids": [], "site_id": site_id, "job_id": ""}
    workplace.ensure_schema(conn)
    prior_wp, crew_cids = {}, []
    for cid, crew_role in crew_pairs:
        pr = _one(conn, "MATCH (c:Character {id: $c})-[w:WORKS_AT]->(s:LocationNode) RETURN s.id, coalesce(w.role, '') ORDER BY s.id LIMIT 1", {"c": cid}) if workplace.has_table(conn) else None
        prior_wp[cid] = [str(pr[0] or ""), str(pr[1] or "")] if pr else ["", ""]
        if wp_target: workplace.set_workplace(conn, cid, wp_target, role=crew_role)
        crew_cids.append(cid)
    meta = {"county_id": str(county_id), "work_key": key, "work_name": str(spec.get("name") or key), "site_id": site_id, "place_id": place_id, "wp_target": wp_target, "slot_index": act.get("slot_index"), "corvee": corvee, "crew_cids": crew_cids, "prior_wp": prior_wp, "last_day_ord": d_ord, "inspected_day": -1, "injury": None, "shifts_done": 0, "started_day": int(act.get("started_day") or d_ord)}
    job = station_jobs.enqueue(conn, site_id, "construction", item_id=f"work:{county_id}:{key}:{meta['started_day']}", owner_cid=owner_cid, work_min=600, now_min=now_i, meta=meta)
    return {"crew_cids": list(crew_cids), "site_id": site_id, "job_id": str((job or {}).get("id") or "")}

def release_site(conn, county_id, act, *, reason="done") -> int:
    """Cancel construction job(s) for the site/county and restore EVERY worker's prior WORKS_AT."""
    if conn is None: return 0
    cid, sid, restored, cancelled = str(county_id or ""), _site_id_of(county_id, act), 0, 0
    for qk, _st, j in _all_jobs(conn):
        m = j.get("meta") or {}
        if (cid and str(m.get("county_id") or "") == cid) or (sid and station_jobs.base_station_id(qk) == sid):
            restored += _restore_crew(conn, m.get("prior_wp"))
            if station_jobs.cancel_job(conn, qk, job_id=j.get("id"), kind="construction"): cancelled += 1
    return restored or cancelled

def site_has_worker(conn, act, now_min=0) -> bool:
    """Return False ONLY when a live construction job exists with 0 free living hands."""
    if conn is None or not isinstance(act, dict): return True
    qk, _j = _find_job(conn, site_id=str(act.get("site_id") or ""), place_id=str(act.get("place_id") or ""), work_key=str(act.get("key") or ""))
    return True if not qk else bool(station_jobs.eligible_workers(conn, qk, "construction", _today_and_now(conn, now_min=now_min)[1], locations=None))

def _crew_roster(conn, job, act, site_id, owner_cid, day_ord, now_min):
    m = (job.get("meta") or {}) if job else {}
    ids = list(dict.fromkeys(str(x) for x in (m.get("crew_cids") or (act or {}).get("crew_cids") or ()) if x))
    if not ids:
        ids = [str(w["id"]) for w in workplace.workers_at(conn, site_id)
               if str(w.get("role") or "").strip().lower() not in ("carter", "shipmaster")]
    fm_cid = ""
    if owner_cid:
        try: from db import foreman; fm_cid = str((foreman.of_lord(conn, owner_cid) or {}).get("cid") or "")
        except Exception: pass
        if fm_cid and fm_cid not in ids: ids.append(fm_cid)
    if not ids: return []
    inj_cid = str(((m.get("injury") or {}).get("cid") or "")) if isinstance(m.get("injury"), dict) and not m["injury"].get("resolved") else ""
    try: from db import dungeon; prisoners = set(dungeon.prisoner_cids(conn, ids))
    except Exception: prisoners = set()
    cols, hour = _char_cols(conn), (int(now_min) % 1440) // 60
    proj = ", ".join(["c.id", "c.name", "c.roles"] + [f"coalesce(c.{k}, {d})" if k in cols else d for k, d in (("is_dead", "false"), ("gaoled_until_day", "0"), ("sick_until_day", "0"), ("collapsed_until", "0"), ("temp_traits", "''"))])
    out = []
    for cid, cname, roles, dead, gaol_d, sick_d, col_m, raw_tt in _rows(conn, f"MATCH (c:Character) WHERE c.id IN $ids RETURN {proj} ORDER BY c.id", {"ids": ids}):
        cs = str(cid)
        role = "Master of Works" if cs == fm_cid else next((str(r) for r in (roles or ()) if r not in ("Resident", "Household", "Noble", "Player")), "Labourer")
        st = "dead" if dead else "gaoled" if (int(gaol_d or 0) > day_ord or cs in prisoners) else "injured" if (cs == inj_cid or station_jobs._is_abed_traits(raw_tt)) else "sick" if (int(sick_d or 0) > day_ord or int(col_m or 0) > now_min) else ("working" if 7 <= hour < 17 else "off_shift")
        out.append({"cid": cs, "name": str(cname or ""), "role": role, "status": st})
    return out

def site_state(conn, pid, site_or_county_id, *, locations=None, county_id="") -> dict:
    """Read-only view for GET /api/works/site/state."""
    from db import finance_works as fw
    cid, sid, _qk, job = _resolve_target(conn, site_or_county_id, county_id=county_id)
    if not cid: return {"ok": False, "active": False, "reason": "No work site found."}
    d_ord, now_i, blob = *_today_and_now(conn), fw._county_blob(conn, cid)
    raw_w, act = (blob.get("works") if isinstance(blob.get("works"), dict) else {}), fw.works_of(blob).get("active")
    abandoned = [dict(a) for a in (raw_w.get("abandoned") or ()) if isinstance(a, dict)]
    key, spec = str((act or {}).get("key") or ""), fw.WORKS.get(str((act or {}).get("key") or "")) or {}
    wd, wks = int((act or {}).get("weeks_done") or 0), int((act or {}).get("weeks") or spec.get("weeks") or 0)
    stage = (int(act["build_stage"]) if (act and act.get("build_stage") is not None)
             else (fw.build_stage_of(act) if hasattr(fw, "build_stage_of") and act else (0 if wd <= 0 else min(3, max(1, (wd * 3) // max(1, wks))))))
    eff_sid, meta = (_site_id_of(cid, act) if act else sid), ((job.get("meta") or {}) if job else {})
    place_id, owner_cid = str((act or {}).get("place_id") or meta.get("place_id") or ""), str((job or {}).get("owner_cid") or _county_lord(conn, cid)[0])
    crew = _crew_roster(conn, job, act, eff_sid, owner_cid, d_ord, now_i) if act else []
    stall = ("" if not act else "unpaid" if int(act.get("stalled") or 0) > 0 else "materials" if act.get("lacks")
             else "no_worker" if (act.get("no_worker") or (job and not site_has_worker(conn, act, now_i))) else "")
    insp_day = int(meta.get("inspected_day") if meta.get("inspected_day") is not None else ((act or {}).get("inspected_day") or -1))
    inspected, own, present = bool(act and insp_day == d_ord), _holds_county(conn, pid, cid), True
    if locations is not None:
        ploc = str(locations.get(pid) or "")
        targets = {x for x in (eff_sid, place_id, str(meta.get("wp_target") or "")) if x}
        chain = {nid for nid, _t in location_chain._chain(conn, ploc)} if ploc else set()
        toks = set()
        for anc in (chain | ({ploc} if ploc else set())):
            rb = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": anc})
            if rb and rb[0]:
                try:
                    bd = json.loads(rb[0]) if isinstance(rb[0], str) else rb[0]
                    if isinstance(bd, dict): toks.update(str(bd[k]) for k in ("crossing_token", "toll_token", "site_id") if bd.get(k))
                except Exception: pass
        non_node = bool(eff_sid and not _node_dict(conn, eff_sid))
        present = bool(ploc and (ploc in targets or (targets and ((chain | toks) & targets)) or ((eff_sid == cid or non_node) and cid in chain)))
    inj = meta.get("injury") if isinstance(meta.get("injury"), dict) and not meta["injury"].get("resolved") else None
    frost = bool((act or {}).get("frost_slow"))
    if act and not frost and fw.is_stone_work(key, act):
        try:
            from db import weather as _w
            if _w.has_state(conn):
                wx = _w.weather_at(conn, county_id=cid)
                frost = float(wx.get("temp", 10.0)) <= 0.0 or float(wx.get("lying", 0.0)) >= 0.4
        except Exception: pass
    return {"ok": True, "county_id": cid, "site_id": eff_sid, "place_id": place_id, "own_county": own, "present": present, "active": bool(act), "work_key": key, "work_name": str(spec.get("name") or key), "where_text": str((act or {}).get("where_text") or ""), "weeks_done": wd, "weeks": wks, "build_stage": stage, "frost_slow": frost, "stalled": bool(stall), "stall_reason": stall, "crew": crew, "can_inspect": bool(act and own and present and not inspected), "inspected_today": inspected, "injury": dict(inj) if inj else None, "abandoned": abandoned}

def inspect_site(conn, pid, site_or_county_id, *, locations=None, county_id="") -> dict:
    """Once-per-day physical tally inspection; reuses existing 'embezzlement'/'false_measure' deeds."""
    from db import deeds, finance_works as fw, foreman, graft, justice_engine as je, market_crimes as mc, temperament
    st = site_state(conn, pid, site_or_county_id, locations=locations, county_id=county_id)
    if not st.get("ok") or not st.get("active"): return {"ok": False, "found": False, "reason": "No work is under way here."}
    if not st["own_county"]: return {"ok": False, "found": False, "reason": "These are not your works to inspect."}
    if not st["present"]: return {"ok": False, "found": False, "reason": "You must stand at the works in person to inspect the tally."}
    if st["inspected_today"]: return {"ok": False, "found": False, "reason": "You have already inspected the tally here today."}
    cid, sid, key, (d_ord, now_i) = st["county_id"], st["site_id"], st["work_key"], _today_and_now(conn)
    qk, job = _find_job(conn, site_id=sid, county_id=cid)
    blob = fw._county_blob(conn, cid)
    if isinstance(blob.get("works"), dict) and isinstance(blob["works"].get("active"), dict):
        blob["works"]["active"]["inspected_day"] = d_ord
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": cid, "b": json.dumps(blob)})
    _update_job_meta(conn, qk, (job or {}).get("id"), lambda m: m.__setitem__("inspected_day", d_ord))
    corr, fstate, tid = graft.corruption_of(blob), fw._load_state(conn), _county_lord(conn, cid)[1]
    top = fw._payers(conn, pid, tid, cid)[1] if tid else None
    snap = (fstate.get("steward") or {}).get(tid) or (fstate.get("steward") or {}).get(top) or (fstate.get("steward_top") or {}).get(top) or {}
    stw_cid, fm_cid = str(snap.get("cid") or ""), str((foreman.of_lord(conn, pid) or {}).get("cid") or "")
    week_idx, crime_kind, actor_cid = max(1, d_ord) // 7, "", ""
    if stw_cid and stw_cid != pid and snap.get("honest") is False and _h01("work_inspect", cid, stw_cid, week_idx) < max(0.50, min(0.95, 0.40 + corr / 120.0)):
        crime_kind, actor_cid = "embezzlement", stw_cid
    if not crime_kind:
        for cand in ([c for c in (fm_cid, stw_cid) if c and c != pid] + [w["cid"] for w in st["crew"] if w["status"] != "dead" and w["cid"] not in (pid, fm_cid, stw_cid)])[:2]:
            p_hit = mc.false_measure_chance(int((temperament.values_of(conn, cand) or {}).get("greed") or 0)) + (max(0, corr - 30) / 140.0 if corr >= 35 else 0.0)
            if p_hit > 0 and _h01("work_inspect", cid, cand, week_idx) < min(0.85, p_hit):
                crime_kind, actor_cid = ("embezzlement" if cand == stw_cid else "false_measure"), cand; break
    if not crime_kind or not actor_cid:
        return {"ok": True, "found": False, "kind": "", "actor_cid": "", "deed": None, "case": None, "reason": "The tallies and stone loads match the book."}
    deeds.configure(conn); je.configure(conn)
    tag = f"work:{cid}:w{week_idx}"
    ev_key, did = f"{crime_kind}_{cid}_{actor_cid}_{tag}", f"deed_{crime_kind}_{cid}_{actor_cid}_{tag}"
    if deeds.get(conn, did) is not None and deeds.via_of(conn, pid, did) == "saw":
        return {"ok": True, "found": False, "already_caught": True, "kind": crime_kind, "actor_cid": actor_cid, "deed": did, "case": None, "reason": "You have already caught this skimming this week."}
    if crime_kind == "false_measure":
        res = mc.record_crime(conn, "false_measure", actor_cid, cid, d_ord, tag=tag, extra_detail={"site_id": sid, "work_key": key})
        did, case_id = (res["deed"], res["case"]) if res else (None, None)
    else:
        fort_id = mc._county_soke(conn, cid)[1]
        did = deeds.record(conn, "embezzlement", actor_cid, victim_id=pid, place_id=_wp_target_of(conn, cid, {"site_id": sid}) or cid, fort_id=fort_id, county_id=cid, minute=now_i, crime_key="embezzlement", origin="works", deed_id=did)
        case_id = je.mint_case(conn, ev_key, "embezzlement", actor_cid, accuser_id=pid, victim_id=pid, fort_id=fort_id, county_id=cid, minted_minute=now_i, detail={"site_id": sid, "work_key": key}, deed_id=did, state="accused") if did else None
    if did: deeds.learn(conn, pid, did, "saw", now_i, queue=False)
    if case_id: je.mark_lord_told(conn, case_id, now_i)
    return {"ok": True, "found": True, "kind": crime_kind, "actor_cid": actor_cid, "deed": did, "case": case_id,
            "reason": "The tallies are cooked; a case of embezzlement is entered on your roll." if crime_kind == "embezzlement" else "Short stone and timber on the yard; a false-measure case is entered."}

def daily_site_pass(conn, day_ord, now_min, events_out=None) -> dict:
    """Idempotent daily pass per active site: harvest/dearth corvee petitions & rare site injuries."""
    if conn is None: return {"checked": 0, "injuries": 0, "petitions": 0}
    from db import conditions, econ, finance_works as fw, knights, petitions
    d_ord, now_i = _today_and_now(conn, day_ord=day_ord, now_min=now_min)
    g_date, pid = datetime.date.fromordinal(max(1, d_ord)), knights.player_id(conn)
    data, changed, checked, injuries, pets, econ_st = station_jobs._load_all(conn), False, 0, 0, 0, None
    for qk in sorted(data):
        st = data.get(qk)
        if not isinstance(st, dict) or st.get("kind") != "construction" or not st.get("items"): continue
        for job in st["items"]:
            m = job.setdefault("meta", {})
            if int(m.get("last_day_ord") or 0) >= d_ord: continue
            m["last_day_ord"] = d_ord; changed = True; checked += 1
            cid, wkey, wname = str(m.get("county_id") or ""), str(m.get("work_key") or ""), str(m.get("work_name") or "works")
            if not (cid and fw.works_of(fw._county_blob(conn, cid)).get("active")): continue
            free = [w for w in station_jobs.eligible_workers(conn, qk, "construction", now_i, locations=None) if w.get("role") != "master_of_works"]
            if bool(m.get("corvee")) and pid and str(job.get("owner_cid") or "") == pid and int(m.get("corvee_pet_day") or 0) + CORVEE_PET_COOLDOWN <= d_ord:
                if econ_st is None:
                    try: econ_st = econ.load(conn)
                    except Exception: econ_st = {}
                if (g_date.month in (8, 9, 10) or (econ.band_of(econ_st, cid) if isinstance(econ_st, dict) else "enough") in ("lean", "dearth", "famine")) and _h01("corvee_relief", cid, wkey, d_ord) < 0.20:
                    pet_cid = next((w["cid"] for w in free if petitions.eligible(conn, pid, w["cid"], d_ord, kind="corvee_relief")), "")
                    if pet_cid and petitions.open_petition(conn, "corvee_relief", pet_cid, d_ord, pid=pid,
                                                           matter=f"the {wname} corvee in {fw._county_name(conn, cid) or cid}",
                                                           extra={"county_id": cid, "work_key": wkey, "site_id": station_jobs.base_station_id(qk)}):
                        m["corvee_pet_day"] = d_ord; pets += 1
            cur_inj = m.get("injury")
            if free and not (isinstance(cur_inj, dict) and not cur_inj.get("resolved")) and int(m.get("injury_day") or 0) + INJURY_COOLDOWN <= d_ord and _h01("site_injury", cid, wkey, d_ord) < INJURY_DAILY_P:
                vic = free[int(_h01("site_injury_who", cid, d_ord) * len(free)) % len(free)]
                conditions.add(conn, vic["cid"], "wound", 3, now_i, source="construction_accident", detail=f"hurt at the {wname} works")
                m["injury"], m["injury_day"], injuries = {"cid": vic["cid"], "name": vic["name"], "role": vic["role"], "day": d_ord, "resolved": False}, d_ord, injuries + 1
                if pid and (str(job.get("owner_cid") or "") == pid or _holds_county(conn, pid, cid)):
                    try:
                        from db import foreman, word
                        fm_c = str((foreman.of_lord(conn, pid) or {}).get("cid") or "")
                        word.send_word(conn, facts=[f"{word.tok(vic['cid'])} was injured at the {wname} works in {fw._county_name(conn, cid) or cid}."],
                                       subjects=[x for x in (vic["cid"], fm_c) if x], origin_id=word.seat_of(conn, pid) or station_jobs.base_station_id(qk) or cid,
                                       scope=word.HOUSEHOLD, kind="work_injury", bearer=fm_c or None, at_minute=now_i)
                    except Exception: pass
    if changed: station_jobs._save_all(conn, data)
    return {"checked": checked, "injuries": injuries, "petitions": pets}

def pending_injury_matters(conn, pid, day_ord=0) -> list[dict]:
    """Unresolved work-site injury Matters for counties/works held by `pid` (Wave 2 Matter helper)."""
    p_s, out, fm_c = str(pid or "").strip(), [], ""
    if conn is None or not p_s: return []
    try: from db import foreman; fm_c = str((foreman.of_lord(conn, p_s) or {}).get("cid") or "")
    except Exception: pass
    for qk, _st, j in _all_jobs(conn):
        m = j.get("meta") or {}; inj, cid = m.get("injury"), str(m.get("county_id") or "")
        if not isinstance(inj, dict) or inj.get("resolved") or not inj.get("cid") or (str(j.get("owner_cid") or "") != p_s and not _holds_county(conn, p_s, cid)): continue
        sid, wname = station_jobs.base_station_id(qk), str(m.get("work_name") or "works")
        out.append({"id": f"work_injury:{sid}:{inj['cid']}:{int(inj.get('day') or 0)}", "kind": "work_injury", "category": "finance", "site_id": sid, "county_id": cid,
                    "victim_cid": str(inj["cid"]), "victim_name": str(inj.get("name") or ""), "work_name": wname, "raised_day": int(inj.get("day") or day_ord or 0),
                    "about": [fm_c] if fm_c else [], "title": f"Injury at the {wname} works",
                    "summary": f"{inj.get('name') or 'A worker'} was hurt at the {wname} works; pay {INJURY_CARE_D}d for care or press on.",
                    "choices": [{"id": "care", "label": f"Pay for care ({INJURY_CARE_D}d)"}, {"id": "press", "label": "Press the work on"}]})
    return out

def resolve_injury(conn, pid, site_id, choice, *, county_id="") -> dict:
    """Resolve a pending site injury: 'care' (12d purse transfer + virtues) or 'press'."""
    ch = str(choice or "").strip().lower()
    if ch not in ("care", "press"): return {"ok": False, "reason": "Choose care or press."}
    from db import finance_works as fw, foreman, purse, virtues
    cid, _sid, qk, job = _resolve_target(conn, site_id, county_id=county_id)
    if not qk or not job: return {"ok": False, "reason": "No active work site found."}
    if not _holds_county(conn, pid, cid) and str(job.get("owner_cid") or "") != str(pid): return {"ok": False, "reason": "Not your work site."}
    m = job.get("meta") or {}
    inj = m.get("injury") if isinstance(m.get("injury"), dict) else None
    if not inj or inj.get("resolved"): return {"ok": False, "reason": "No unresolved injury awaits at this site."}
    vic_cid, d_ord, paid = str(inj.get("cid") or ""), _today_and_now(conn)[0], 0
    if ch == "care":
        tid = _county_lord(conn, cid)[1]
        ct, top = fw._payers(conn, pid, tid, cid) if tid else (None, None)
        why, tkey = f"Care for injured hand {inj.get('name') or vic_cid}", f"work_inj:{cid}:{vic_cid}:{int(inj.get('day') or d_ord)}"
        for ep in ([("title", ct)] if ct else []) + ([("title", top)] if top and top != ct else []) + [("char", pid)]:
            paid = purse.transfer(conn, ep, ("char", vic_cid), INJURY_CARE_D, why, key=tkey, day_ord=d_ord, by=pid)
            if paid >= INJURY_CARE_D: break
        if paid < INJURY_CARE_D: return {"ok": False, "reason": "short_coin"}
    witnesses = [c for c in dict.fromkeys([vic_cid] + [str(x) for x in (m.get("crew_cids") or ())] + [str((foreman.of_lord(conn, pid) or {}).get("cid") or "")]) if c and c != pid]
    for wcid in witnesses:
        if ch == "care": virtues.judge(conn, wcid, pid, ("Compassionate", "Generous"), (), virtues.W_FIRSTHAND, "construction injury care", graced=(wcid == vic_cid))
        else: virtues.judge(conn, wcid, pid, (), ("Compassionate",), virtues.W_FIRSTHAND, "pressed injured worker", wronged=(wcid == vic_cid))
    _update_job_meta(conn, qk, job.get("id"), lambda dm: dm["injury"].update(resolved=True, choice=ch) if isinstance(dm.get("injury"), dict) else None)
    return {"ok": True, "choice": ch, "paid_d": paid, "victim_cid": vic_cid, "witnesses": len(witnesses)}

def salvage_abandoned(conn, pid, county_id, index=0) -> dict:
    """Clear an abandoned work, return 40% of delivered stone/timber to econ stock, revert town slot."""
    from db import econ, finance_works as fw, town_plots
    cid = str(county_id or "")
    if not _holds_county(conn, pid, cid): return {"ok": False, "reason": "not_yours"}
    blob = fw._county_blob(conn, cid)
    raw_w = blob.get("works") if isinstance(blob.get("works"), dict) else {}
    ab, idx = [dict(a) for a in (raw_w.get("abandoned") or ()) if isinstance(a, dict)], int(index or 0)
    if not (0 <= idx < len(ab)): return {"ok": False, "reason": "no_abandoned"}
    ent = ab.pop(idx); raw_w["abandoned"] = ab; blob["works"] = raw_w
    conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": cid, "b": json.dumps(blob)})
    returned, got = {}, (ent.get("got") if isinstance(ent.get("got"), dict) else {})
    if got:
        try:
            est = econ.load(conn)
            for good, qty in sorted(got.items()):
                amt = round(float(qty or 0) * SALVAGE_SHARE, 2)
                if amt > 0: econ.give(est, cid, str(good), amt); returned[str(good)] = amt
            if returned: econ.save(conn, est)
        except Exception as exc: print(f"[construction_jobs] salvage stock return skipped: {exc}")
    if ent.get("slot_index") is not None and ent.get("place_id"):
        try: town_plots.set_plot_state(conn, str(ent["place_id"]), int(ent["slot_index"]), "spare")
        except Exception as exc: print(f"[construction_jobs] salvage plot revert skipped: {exc}")
    return {"ok": True, "county_id": cid, "key": str(ent.get("key") or ""), "returned": returned, "remaining": len(ab)}

def on_complete(conn, job, worker, now_min, events_out=None):
    """Roll daily shift forward while the county work stays active; restore crew once finished."""
    from db import finance_works as fw
    m = dict(job.get("meta") or {})
    cid, sid = str(m.get("county_id") or ""), str(m.get("site_id") or "")
    act = fw.works_of(fw._county_blob(conn, cid)).get("active") if cid else None
    if act and str(act.get("key") or "") == str(m.get("work_key") or ""):
        m["shifts_done"] = int(m.get("shifts_done") or 0) + 1
        station_jobs.enqueue(conn, sid or cid, "construction", item_id=f"work:{cid}:{m.get('work_key')}:{m.get('started_day')}:s{m['shifts_done']}", owner_cid=str(job.get("owner_cid") or ""), work_min=600, now_min=int(now_min or 0), meta=m)
    else: _restore_crew(conn, m.get("prior_wp"))

def register_hooks():
    if not _HOOKS_DONE[0]: station_jobs.register_hook("construction", on_complete=on_complete); _HOOKS_DONE[0] = True
    return True

def active_job_for_worker(conn, cid):
    """Read-only active construction site info for `cid` (used by current_thread)."""
    cs = str(cid or "")
    if not cs or conn is None: return None
    from db import finance_works as fw
    for qk, _st, j in _all_jobs(conn):
        m = j.get("meta") or {}
        if cs in (m.get("crew_cids") or ()) and m.get("county_id"):
            act = fw.works_of(fw._county_blob(conn, str(m["county_id"]))).get("active")
            if act:
                pl = str(act.get("place_name") or "") or ((_node_dict(conn, m.get("place_id") or m.get("wp_target")) or {}).get("name") or "")
                return {"work_name": str(m.get("work_name") or act.get("key") or "works"), "place_name": pl, "frost_slow": bool(act.get("frost_slow")), "site_id": station_jobs.base_station_id(qk)}
    return None

def active_site_for_lord(conn, lord_cid, fort_id=None):
    """Read-only active work site node for a lord's Master of Works commute (schedule_model)."""
    if not lord_cid or conn is None: return None
    from db import finance_works as fw
    for (cid,) in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) RETURN DISTINCT l.id ORDER BY l.id", {"p": str(lord_cid)}):
        act = fw.works_of(fw._county_blob(conn, cid)).get("active")
        if act:
            nd = next((n for nid in (act.get("site_id"), act.get("place_id")) if (n := _node_dict(conn, nid))), None)
            if nd: return {"county_id": cid, "work_name": str((fw.WORKS.get(act.get("key")) or {}).get("name") or act.get("key") or "works"), "node": nd}
    return None

def site_brief_for_county(conn, county_id):
    """Read-only compact crew/injury/stall summary for foreman.works_lines (never leaks hidden sites)."""
    qk, j = _find_job(conn, county_id=str(county_id or ""))
    if not qk or not j: return {}
    m, free = j.get("meta") or {}, [w for w in station_jobs.eligible_workers(conn, qk, "construction", _today_and_now(conn)[1], locations=None) if w.get("role") != "master_of_works"]
    inj = m.get("injury") if isinstance(m.get("injury"), dict) and not m["injury"].get("resolved") else None
    return {"crew_active": len(free), "no_worker": len(free) == 0, "injury_name": str((inj or {}).get("name") or "")}
