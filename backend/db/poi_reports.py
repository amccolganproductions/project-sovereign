"""Zero-omniscience POI & county works report ledger (`GameState.poi_reports`).

Tracks what the lord last saw in person (Door 1) or heard from council/officers
(Doors 2-3). County map badges read ONLY this stored ledger (never live ground
truth for unvisited/unreported places, never hidden sites or hidden traits).
"""
import json
from db import graft, location_chain, sites, work_sites, workplace

VALID_SOURCES = frozenset({"self", "council", "steward", "chancellor", "foreman", "marshal", "spymaster", "chaplain", "patrol", "ranger", "lighthouse", "scout", "courier"})
_SOURCE_PREFIX = {"self": "Seen yourself", "council": "Council word", "steward": "Steward's word",
                  "chancellor": "Chancellor's word", "foreman": "Master of Works",
                  "marshal": "Marshal's word", "spymaster": "Spymaster's word",
                  "chaplain": "Chaplain's word", "patrol": "Patrol debrief",
                  "ranger": "Ranger's word", "lighthouse": "Lighthouse log",
                  "scout": "Scout's report", "courier": "Courier's word"}
STALE_OUTLYING_DAYS = 60
_WAR_STATUS = {"allied": (1, "Allied at war"), "own_war": (2, "At war"), "contested": (3, "Contested"), "occupied": (4, "Occupied"), "besieged": (5, "Under siege")}
_WAR_KINDS = {"host": "War host", "siege": "Siege camp", "supply_cart": "Supply train"}
_NON_MAP_TYPES = frozenset({"Structure", "Room", "Window", "AssetPoint", "Hamlet", "County"})
SOFTENED_SUMMARY = "Work proceeds under the steward's watch"
SOFTEN_CORRUPTION_MIN, DECAY_REPORT_AT = 35, 40

_rows = workplace._rows
_jdict = lambda raw: raw if isinstance(raw, dict) else workplace._blob(raw)
def _one(conn, q, p=None): return r[0] if (r := _rows(conn, q, p)) else None


def _ensure_col(conn, create: bool = False) -> bool:
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_poi_reports"): return True
    try:
        cols = {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}
        if "poi_reports" not in cols:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD poi_reports STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_poi_reports"] = True
        return True
    except Exception as exc:
        if create: print(f"[poi_reports] configure skipped: {exc}")
        return False

def configure(conn) -> None:
    """Ensure GameState.poi_reports exists outside any txn (cached per conn)."""
    _ensure_col(conn, create=True)

def load_reports(conn) -> dict:
    """Read `{player_cid: {loc_id: entry}}` strictly read-only (no DDL on miss)."""
    if not _ensure_col(conn, create=False): return {}
    try: return _jdict((r[0][0] if (r := _rows(conn, "MATCH (g:GameState) RETURN g.poi_reports")) else ""))
    except Exception: return {}

def save_reports(conn, data) -> None:
    """Persist `{player_cid: {loc_id: entry}}` into `GameState.poi_reports`."""
    if conn is None: return
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.poi_reports = $s",
                 {"s": json.dumps(data if isinstance(data, dict) else {}, separators=(",", ":"))})

def _today_ord(conn, day_ord=None) -> int:
    if day_ord is not None: return int(day_ord)
    try:
        from db import finance_facts as ff
        return int(ff._today(conn)) if conn is not None else 0
    except Exception: return 0

def _weather_flags(conn, county_id) -> tuple[bool, bool, bool]:
    """Pure read `(frost, flooded, frozen)` from `weather.weather_at` (zero DB writes)."""
    if conn is None or not county_id: return False, False, False
    try:
        from db import weather
        w = weather.weather_at(conn, county_id=str(county_id)) or {}
        temp, lying = float(w.get("temp", 10.0)), float(w.get("lying", 0.0))
        sky, strength, storm = str(w.get("sky") or "").lower(), float(w.get("strength", 0.0)), bool(w.get("storm", False))
        return (temp <= 0.0 or lying >= 0.4, sky == "rain" and (storm or strength >= 0.65), temp <= -2.0 and lying >= 0.35)
    except Exception: return False, False, False

def _frost_at(conn, county_id) -> bool:
    return _weather_flags(conn, county_id)[0]

def _works_dict(blob) -> dict:
    raw = (blob or {}).get("works") if isinstance(blob, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    return {"active": raw.get("active") if isinstance(raw.get("active"), dict) else None,
            "built": raw.get("built") if isinstance(raw.get("built"), dict) else {},
            "abandoned": raw.get("abandoned") if isinstance(raw.get("abandoned"), list) else []}

def _stage_of(rec) -> int:
    if not isinstance(rec, dict): return 0
    for k in ("build_stage", "stage"):
        if rec.get(k) is not None: return max(0, min(3, int(rec[k])))
    done, weeks = max(0, int(rec.get("weeks_done") or 0)), max(1, int(rec.get("weeks") or 1))
    return 0 if done <= 0 else (3 if done / weeks >= 0.75 else (2 if done / weeks >= 0.4 else 1))

def _fallback_place(conn, county_id, key) -> str:
    if conn is None or not county_id: return ""
    from db import finance_works as fw
    if str(key or "") in work_sites.CASTLE_KEYS and (fid := fw._seat_fort_of(conn, str(county_id))): return str(fid)
    r = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode) "
                   "WHERE p.type IN ['Settlement', 'Fortification', 'Village'] RETURN p.id ORDER BY p.id LIMIT 1",
             {"c": str(county_id)})
    return str(r[0]) if r and r[0] else ""

def _record_ids(rec) -> set:
    if not isinstance(rec, dict): return set()
    return {str(x) for x in (rec.get("site_id"), rec.get("place_id"), *(rec.get("site_ids") or ()), *(rec.get("place_ids") or ())) if x}

def _matches(conn, rec, loc_id, county_id, key="") -> bool:
    ids = _record_ids(rec)
    return str(loc_id) in ids or (not ids and bool(county_id) and str(loc_id) == _fallback_place(conn, county_id, key or (rec or {}).get("key")))

def _make_entry(day: int, src: str, snap: dict, soften: bool = False) -> dict:
    return {"day": day, "source": src, "summary": SOFTENED_SUMMARY if soften else snap["summary"],
            "stage": snap["stage"], "stalled": "" if soften else snap["stalled"],
            "frost": False if soften else bool(snap["frost"]), "condition": None if soften else snap["condition"], "softened": bool(soften),
            **({"relic": str(snap["relic"]), "relic_present": bool(snap.get("relic_present", True))} if (not soften and snap.get("relic")) else {})}

def _econ_ro(conn) -> dict:
    try:
        from db import econ as _ec
        if (live := _ec.live_get(conn, "econ")) is not None: return live
        if "econ_state" in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            r = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.econ_state, '')")
            return _jdict(r[0]) if r else {}
    except Exception: pass
    return {}

def _maritime_county_flags(conn, cid: str) -> tuple[set, dict]:
    wreck_pois, dark_lh = set(), {}
    if conn is None or not cid: return wreck_pois, dark_lh
    try:
        from db import maritime_pois as _mp
        mst, est = _mp._load(conn), _econ_ro(conn)
        for wid, w in sorted((est.get("wrecks") or {}).items()):
            if not isinstance(w, dict) or w.get("status", "open") != "open" or str(w.get("county") or "") != cid: continue
            rec = (mst.get("wrecks") or {}).get(wid)
            wp = str((rec or {}).get("poi_id") or w.get("poi_id") or "") or _mp._find_coastal_wreck_poi(conn, cid)
            if wp: wreck_pois.add(wp)
        for _c, lh_sid, lh_name in _mp._structs_of_kind(conn, "Lighthouse", cid):
            if not _mp.is_lighthouse_lit(conn, lh_sid): dark_lh[lh_sid] = lh_name or "Lighthouse"
    except Exception: pass
    return wreck_pois, dark_lh

def _e4_struct_tag(name: str, blob: dict) -> str:
    if blob.get("point_scene"): return ""
    sk = str(blob.get("charter_subcategory") or blob.get("kind") or "").strip()
    if sk == "Vineyard": return "vineyard"
    if sk in ("Mine", "Mine Shaft"): return "mine"
    tk = str((blob.get("toll") or {}).get("kind") or "").strip().lower() if isinstance(blob.get("toll"), dict) else ""
    if sk == "Ferry Crossing" or tk in ("bridge", "ferry") or "ferry crossing" in str(name or "").lower(): return "crossing"
    return ""

def _e4_place_status(conn, lid: str, wflags: tuple, vacs: dict) -> tuple[str, str] | None:
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name, l.type, l.blob", {"id": lid})
    if not row: return None
    name, ltype, blob = str(row[0] or ""), str(row[1] or ""), _jdict(row[2])
    tag = "vineyard" if ltype == "Vineyard" else ("mine" if ltype == "Mine" else ("crossing" if ltype == "Crossing" else (_e4_struct_tag(name, blob) if ltype == "Structure" else "")))
    if tag == "crossing":
        if wflags[1]: return ("flooded", f"{name or 'Crossing'} stands flooded by high water")
        if wflags[2]: return ("frozen", f"{name or 'Crossing'} lies frozen with river ice")
        return None
    if tag in ("vineyard", "mine"):
        is_vac = bool(blob.get("keeper_vacant")) or (lid in vacs)
        if ltype == "Mine" and not is_vac:
            is_vac = any(str(cid_s) in vacs or _jdict(cb).get("keeper_vacant") for cid_s, cb in _rows(
                conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id, s.blob ORDER BY s.id", {"id": lid}))
        if is_vac: return ("vacant franchise", f"{'Vineyard' if tag == 'vineyard' else 'Mine'} stands as a vacant franchise")
        return (("vineyard thriving", f"{name or 'Vineyard'} — vineyard thriving") if tag == "vineyard" else ("mine active", f"{name or 'Mine'} — mine active"))
    if ltype == "Fortification":
        try:
            from db import estate_yields as _ey
            if labels := _ey.feature_labels_of(lid):
                return ("estate stocked", f"{name or 'Estate'} — estate stocked ({', '.join(labels)})")
        except Exception: pass
    return None

def _e4_county_targets(conn, cid: str, wflags: tuple) -> list[str]:
    out, seen, bad_w = [], set(), bool(wflags[1] or wflags[2])
    def _add(x):
        if x and x not in seen: seen.add(x); out.append(x)
    try:
        from db import estate_yields as _ey
        for mid, mtype, mname, mblob in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode) RETURN m.id, m.type, m.name, m.blob ORDER BY m.id", {"c": cid}):
            ms, mt = str(mid or ""), str(mtype or "")
            if mt in ("Mine", "Vineyard") or (mt == "Crossing" and bad_w): _add(ms)
            elif mt == "Fortification" and _ey.has_estate_features(ms): _add(ms)
            elif mt == "Structure" and (st := _e4_struct_tag(str(mname or ""), _jdict(mblob))):
                if st in ("vineyard", "mine") or (st == "crossing" and bad_w): _add(ms)
        for sid, sname, sblob in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode)-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) WHERE NOT m.type IN ['Settlement', 'Village', 'Fortification'] RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": cid}):
            if (st := _e4_struct_tag(str(sname or ""), _jdict(sblob))) and (st in ("vineyard", "mine") or (st == "crossing" and bad_w)):
                _add(str(sid or ""))
    except Exception: pass
    return out

def _place_extras(conn, lid: str, cid: str, mflags=None, wflags=None) -> tuple[dict | None, dict | None, tuple | None, tuple | None]:
    vac_t1, relic_info, maritime_info, vacs = None, None, None, {}
    try:
        from db import keeper_franchises as _kf
        vacs = _kf.load_state(conn).get("vacancies") or {}
        vac_t1 = vacs[lid] if isinstance(vacs.get(lid), dict) and int(vacs[lid].get("tier") or 0) == 1 else next(
            (v for s, v in sorted(vacs.items()) if isinstance(v, dict) and int(v.get("tier") or 0) == 1
             and (not cid or str(v.get("county_id") or "") == cid) and any(n == lid for n, _t in location_chain._chain(conn, s)[:2])), None)
    except Exception: pass
    try:
        from db import holy_sites as _hs, pilgrimage_vows as _pv
        if isinstance(hs := (_hs.sites_of(conn) or {}).get(lid), dict):
            fr = _pv._find_relic(conn, lid)
            relic_info = {"relic": str(hs.get("relic") or "").strip() or "holy relic", "relic_present": not bool(fr and fr.get("owner"))}
    except Exception: pass
    try:
        wreck_pois, dark_lh = mflags if mflags is not None else _maritime_county_flags(conn, cid)
        if lid in dark_lh: maritime_info = ("lamp dark", f"{dark_lh[lid]} lamp stands dark")
        elif lid in wreck_pois or any(len(ch := location_chain._chain(conn, wp)) >= 2 and ch[1][0] == lid for wp in wreck_pois):
            maritime_info = ("shipwreck reported", "Coastal shipwreck reported ashore")
        elif hit := next((ls for ls in sorted(dark_lh) if len(ch := location_chain._chain(conn, ls)) >= 2 and ch[1][0] == lid), ""):
            maritime_info = ("lamp dark", f"{dark_lh[hit]} lamp stands dark")
    except Exception: pass
    e4_info = None
    try: e4_info = _e4_place_status(conn, lid, wflags or (False, False, False), vacs)
    except Exception: pass
    return vac_t1, relic_info, maritime_info, e4_info


def _snapshot_for_place(conn, loc_id, county_id=None, *, viewer_cid=None, works=None, frost=None, hidden=None, mflags=None, wflags=None):
    """Build a clean read-only ground snapshot of `loc_id` from county works + weather."""
    if conn is None or not loc_id: return None
    lid = str(loc_id)
    hid = hidden if hidden is not None else (sites.hidden_ids(conn, viewer_cid=viewer_cid) | sites.hidden_secret_pois(conn, viewer_cid=viewer_cid))
    if lid in hid: return None
    cid = str(county_id or "") or next((n for n, t in location_chain._chain(conn, lid) if t == "County"), "")
    from db import finance_works as fw
    w = works if isinstance(works, dict) else _works_dict(fw._county_blob(conn, cid) if cid else None)
    wf = wflags if wflags is not None else _weather_flags(conn, cid)
    is_frost = bool(frost) if frost is not None else bool(wf[0])
    wname = lambda k: str((fw.WORKS.get(k) or {}).get("name") or k or "Work")
    built_hits = [(int(e["condition"]) if e.get("condition") is not None else 100, k)
                  for k, e in sorted((w.get("built") or {}).items())
                  if isinstance(e, dict) and _matches(conn, e, lid, cid, k)]
    worst_cond = min((c for c, _ in built_hits), default=None)
    vac_t1, relic_info, maritime_info, e4_info = _place_extras(conn, lid, cid, mflags=mflags, wflags=wf)
    rx = relic_info or {}
    act = w.get("active")
    if isinstance(act, dict) and _matches(conn, act, lid, cid):
        weeks, done, lacks = max(1, int(act.get("weeks") or 1)), int(act.get("weeks_done") or 0), act.get("lacks") or []
        stalled = ("no hands" if act.get("no_worker")
                   else "unpaid" if (int(act.get("due_d") or 0) > 0 or int(act.get("stalled") or 0) > 0)
                   else ("lacks " + ", ".join(str(g).replace("_load", "").replace("_", " ") for g in list(lacks)[:2]) if lacks else ""))
        act_frost = bool(act.get("frost_slow") or (fw.is_stone_work(act.get("key"), act) and is_frost))
        tail = f", stalled ({stalled})" if stalled else (", slowed by frost" if act_frost else "")
        return {"summary": f"{wname(act.get('key'))} rising ({done}/{weeks} wk){tail}",
                "stage": _stage_of(act), "stalled": stalled, "frost": act_frost, "condition": worst_cond, **rx}
    for ab in reversed(w.get("abandoned") or ()):
        if isinstance(ab, dict) and _matches(conn, ab, lid, cid):
            return {"summary": f"Unfinished {wname(ab.get('key')).lower()} stands abandoned",
                    "stage": _stage_of(ab), "stalled": "abandoned", "frost": is_frost, "condition": worst_cond, **rx}
    if built_hits and (worst_cond is not None and worst_cond < DECAY_REPORT_AT):
        cond, key = min(built_hits)
        summary, stalled = ((f"{wname(key)} lies in ruin", "ruined") if cond <= 0
                            else (f"{wname(key)} stands in poor repair", "decaying"))
        return {"summary": summary, "stage": None, "stalled": stalled, "frost": is_frost, "condition": cond, **rx}
    if vac_t1:
        return {"summary": f"{vac_t1.get('kind') or 'Franchise'} stands as a vacant franchise",
                "stage": None, "stalled": "vacant franchise", "frost": is_frost, "condition": None, **rx}
    if relic_info:
        rel, pres = relic_info["relic"], relic_info["relic_present"]
        return {"summary": f"Shrine of {rel} stands in order" if pres else f"Shrine relic missing ({rel})",
                "stage": None, "stalled": "" if pres else "relic missing", "frost": is_frost, "condition": None, **rx}
    if maritime_info:
        return {"summary": maritime_info[1], "stage": None, "stalled": maritime_info[0], "frost": is_frost, "condition": None, **rx}
    if e4_info:
        return {"summary": e4_info[1], "stage": None, "stalled": e4_info[0], "frost": is_frost, "condition": worst_cond, **rx}
    if built_hits:
        cond, key = min(built_hits)
        return {"summary": f"{wname(key)} stands in good order", "stage": None, "stalled": "", "frost": is_frost, "condition": cond, **rx}
    return {"summary": "Quiet under frost" if is_frost else "All stands in order",
            "stage": None, "stalled": "", "frost": is_frost, "condition": None}


def _county_nodes(conn, cid: str) -> set:
    return {str(r[0]) for q in ("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode) RETURN m.id ORDER BY m.id",
            "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(m:LocationNode)-[:CONTAINS]->(s:LocationNode {type: 'Structure'}) RETURN s.id ORDER BY s.id") for r in _rows(conn, q, {"c": str(cid)}) if r and r[0]}
def _char_county(conn, cid) -> str:
    r = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)}) if (conn and cid) else None
    return next((str(n) for n, t in location_chain._chain(conn, str(r[0])) if t == "County"), "") if r and r[0] else ""
def seat_county_of(conn, pid) -> str:
    if conn is None or not pid: return ""
    held = sites.counties_held(conn, str(pid))
    r = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(pid)})
    if r and r[0] and (bc := next((str(n) for n, t in location_chain._chain(conn, str(r[0])) if t == "County"), "")) in held: return bc
    try:
        from db import render_ride
        if (sc := render_ride.seat_county(conn, str(pid))) and str(sc) in held: return str(sc)
    except Exception: pass
    cur = _char_county(conn, pid)
    return cur if cur in held else (held[0] if held else "")
def _stamp_county_word(mine: dict, cid: str, day: int, src: str, soften: bool, *, by: str = "", summary: str = "", kind: str = "") -> bool:
    if not cid: return False
    cmap, prev = mine.setdefault("_counties", {}), mine.get("_counties", {}).get(cid)
    if soften and isinstance(prev, dict) and not prev.get("softened") and int(prev.get("day") or -1) >= day: return False
    ent = {"day": int(day), "source": src, "softened": bool(soften), "by": str(by or ""), "summary": str(summary or (prev.get("summary") if isinstance(prev, dict) and not soften else "") or ""), "kind": str(kind or (prev.get("kind") if isinstance(prev, dict) else "") or "")}
    if prev == ent: return False
    cmap[cid] = ent; return True

def record_self_visit(conn, pid, loc_id, day_ord=None):
    """Door 1: record truthful self-observed snapshot for `loc_id` (+ parent map place)."""
    if conn is None or not pid or not loc_id: return None
    pid_s, lid_s = str(pid), str(loc_id)
    hidden = sites.hidden_ids(conn, viewer_cid=pid_s)
    if lid_s in hidden: return None
    chain = location_chain._chain(conn, lid_s)
    if chain and chain[0][1] == "County": return None
    county_id, targets = next((n for n, t in chain if t == "County"), ""), []
    for i, (nid, ntype) in enumerate(chain or [(lid_s, "")]):
        if ntype == "County": break
        if ntype == "Hamlet": targets.append(location_chain.hamlet_fort(conn, nid) or nid)
        elif ntype == "Structure":
            parent_t = chain[i + 1][1] if i + 1 < len(chain) else ""
            if i == 0 or parent_t not in ("Settlement", "Village", "Fortification", "Hamlet", ""):
                r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": nid})
                if not (r and _jdict(r[0]).get("point_scene")): targets.append(nid)
        elif i == 0 or ntype not in _NON_MAP_TYPES:
            targets.append(nid)
            if ntype and ntype not in _NON_MAP_TYPES: break
    targets = list(dict.fromkeys(t for t in targets if t and t not in hidden))
    if not targets: return None
    is_room = bool(chain and chain[0][1] in ("Room", "Window", "AssetPoint"))
    if is_room and len(targets) > 1:
        targets = targets[1:]
    day, data = _today_ord(conn, day_ord), load_reports(conn)
    mine, primary, dirty = data.setdefault(pid_s, {}), None, False
    for tid_loc in targets:
        snap = _snapshot_for_place(conn, tid_loc, county_id=county_id, viewer_cid=pid_s, hidden=hidden)
        if snap is None: continue
        entry = _make_entry(day, "self", snap, soften=False)
        if mine.get(tid_loc) != entry:
            mine[tid_loc] = entry
            dirty = True
        if primary is None: primary = entry
    if county_id and _stamp_county_word(mine, county_id, day, "self", False, by=pid_s, summary=(primary or {}).get("summary") or ""):
        dirty = True
    if dirty: save_reports(conn, data)
    return primary


def is_report_officer(conn, pid, npc_cid) -> str:
    """Return `'steward' | 'chancellor' | 'foreman' | ''` if `npc_cid` serves `pid`."""
    if conn is None or not pid or not npc_cid or str(pid) == str(npc_cid): return ""
    pid_s, cid_s = str(pid), str(npc_cid)
    try:
        from db import finance_engine as fe, finance_facts as ff, foreman
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_dead, false)", {"c": cid_s})
        if not row or bool(row[1]): return ""
        council_of, serves_cid = ff._char_service(conn, cid_s)
        if council_of and council_of != pid_s: return ""
        if (fm_rec := foreman.of_lord(conn, pid_s)) and str(fm_rec.get("cid") or "") == cid_s: return "foreman"
        roles = {str(r).strip().lower().replace(" ", "_") for r in (row[0] or [])}
        state, titles = fe._load_state(conn), ff._player_titles(conn, pid_s)
        for office in ("chancellor", "steward", "master_of_works", "marshal", "spymaster"):
            if office in roles and ff._belongs_to_player(conn, cid_s, pid_s, office, council_of, serves_cid, state, titles):
                return "foreman" if office == "master_of_works" else office
        if any(((state.get("steward") or {}).get(t[0]) or {}).get("cid") == cid_s for t in titles): return "steward"
    except Exception as exc:
        print(f"[poi_reports] officer check skipped: {exc}")
    return ""


def _steward_is_dishonest(state, tid, top_tid, county_blob) -> bool:
    if graft.corruption_of(county_blob) < SOFTEN_CORRUPTION_MIN: return False
    snaps, alias = (state or {}).get("steward") or {}, (state or {}).get("steward_top") or {}
    return any(isinstance(r, dict) and r.get("honest") is False for k in (tid, top_tid) if k for r in (snaps.get(k) or alias.get(k),))

def refresh_from_officer(conn, pid, officer_cid, role_source, day_ord=None, *, _allow_soften=None, _force_soften=False, counties=None, visited=False):
    """Doors 2-3: update `poi_reports[pid]`. Seat county refreshes via in-keep officers;
    outlying held counties refresh ONLY via inspection/patrol/courier (`counties`/`visited`)."""
    if conn is None or not pid: return []
    pid_s = str(pid)
    src = str(role_source or "").strip().lower() or is_report_officer(conn, pid_s, officer_cid)
    if src not in VALID_SOURCES or src == "self": return []
    from db import finance_engine as fe, finance_facts as ff, finance_works as fw
    if officer_cid and ff._char_service(conn, str(officer_cid))[0] not in ("", pid_s): return []
    if not (held_cids := sites.counties_held(conn, pid_s)): return []
    if counties is not None: scan_cids = [c for c in held_cids if c in {str(x) for x in counties if x}]
    elif visited or src in ("courier", "patrol", "scout"): scan_cids = list(held_cids)
    else:
        local = next((c for c in (_char_county(conn, officer_cid), _char_county(conn, pid_s), seat_county_of(conn, pid_s)) if c in held_cids), "")
        scan_cids = [local] if local else []
    if not scan_cids: return []
    state, titles = fe._load_state(conn), ff._player_titles(conn, pid_s)
    top_tid = ff._top_title(titles)[0] if titles else ""
    tid_by_cid = {c: t for t, c, _n, _b in ff._held_counties(conn, pid_s)}
    hidden = sites.hidden_ids(conn, viewer_cid=pid_s, state=state) | sites.hidden_secret_pois(conn, viewer_cid=pid_s, state=state)
    day = _today_ord(conn, day_ord)
    can_soften = (src == "steward") if _allow_soften is None else bool(_allow_soften)
    data = load_reports(conn)
    mine, updated, meta_dirty = data.setdefault(pid_s, {}), [], False
    for cid in scan_cids:
        cblob = fw._county_blob(conn, cid)
        works = _works_dict(cblob)
        recs = ([works["active"]] if works["active"] else []) + list(works["abandoned"]) + [
            {**e, "key": k} for k, e in sorted(works["built"].items())
            if isinstance(e, dict) and (int(e["condition"]) if e.get("condition") is not None else 100) < DECAY_REPORT_AT]
        targets = []
        for rec in recs:
            ids = sorted(_record_ids(rec)) or ([fb] if (fb := _fallback_place(conn, cid, rec.get("key"))) else [])
            for x in ids:
                if x not in hidden and x not in targets: targets.append(x)
        try:
            from db import holy_sites as _hs_ro, keeper_franchises as _kf_ro
            _vids = [k for k, v in sorted((_kf_ro.load_state(conn).get("vacancies") or {}).items()) if isinstance(v, dict) and int(v.get("tier") or 0) == 1 and str(v.get("county_id") or "") == cid]
            _vpar = [ch[1][0] for s in _vids if len(ch := location_chain._chain(conn, s)) >= 2 and ch[1][1] not in ("Settlement", "Village", "Fortification", "County")]
            targets += [x for x in _vids + _vpar + sorted(k for k, h in (_hs_ro.sites_of(conn) or {}).items() if isinstance(h, dict) and str(h.get("county") or "") == cid) if x not in hidden and x not in targets]
        except Exception: pass
        wflags = _weather_flags(conn, cid)
        mflags = _maritime_county_flags(conn, cid)
        _mids = sorted(mflags[0] | set(mflags[1]))
        _mpar = [ch[1][0] for s in _mids if len(ch := location_chain._chain(conn, s)) >= 2 and ch[1][1] not in ("Settlement", "Village", "Fortification", "County")]
        targets += [x for x in _mids + _mpar + _e4_county_targets(conn, cid, wflags) if x not in hidden and x not in targets]
        stale_keys = [k for k, v in sorted(mine.items()) if not k.startswith("_") and isinstance(v, dict) and (v.get("stage") is not None or v.get("stalled") or v.get("softened"))]
        if stale_keys:
            cnodes = _county_nodes(conn, cid)
            for sk in stale_keys:
                if sk in cnodes and sk not in hidden and sk not in targets: targets.append(sk)
        soften = can_soften and (_steward_is_dishonest(state, tid_by_cid.get(cid, ""), top_tid, cblob) or bool(_force_soften))
        if not targets:
            if visited and _stamp_county_word(mine, cid, day, src, soften, by=str(officer_cid or "")): meta_dirty = True
            continue
        frost = wflags[0]
        for tid_loc in targets:
            snap = _snapshot_for_place(conn, tid_loc, county_id=cid, viewer_cid=pid_s, works=works, frost=frost, hidden=hidden, mflags=mflags, wflags=wflags)
            if snap is None: continue
            entry, prev = _make_entry(day, src, snap, soften), mine.get(tid_loc)
            if entry["softened"] and isinstance(prev, dict) and not prev.get("softened") and int(prev.get("day") or -1) >= day: continue
            if prev == entry: continue
            mine[tid_loc] = entry
            updated.append({"loc_id": tid_loc, "county_id": cid, **entry})
        if (visited or any(u["county_id"] == cid for u in updated)) and _stamp_county_word(mine, cid, day, src, soften, by=str(officer_cid or "")):
            meta_dirty = True
    if updated or meta_dirty: save_reports(conn, data)
    return updated


def council_briefing(conn, pid, present_cids, day_ord=None) -> dict:
    """Door 2: refresh reports when Steward or Chancellor sits, returning a 1-2 sentence digest."""
    empty = {"digest": "", "updated": 0, "sources": []}
    if conn is None or not pid or not present_cids: return empty
    pid_s, found = str(pid), {}
    for item in present_cids:
        cid = str(item.get("cid") if isinstance(item, dict) else (item or "")).strip()
        if cid and (role := is_report_officer(conn, pid_s, cid)) and role not in found: found[role] = cid
    if "steward" not in found and "chancellor" not in found: return empty
    sources = [r for r in ("chancellor", "steward", "foreman") if r in found]
    steward_only = "steward" in found and "chancellor" not in found and "foreman" not in found
    updated = refresh_from_officer(conn, pid_s, found.get("chancellor") or found.get("steward"),
                                   "council", day_ord=day_ord, _allow_soften=steward_only)
    if not updated: return {"digest": "", "updated": 0, "sources": sources}
    bits, seen = [], set()
    for row in updated:
        if (row["county_id"], row["summary"]) in seen: continue
        seen.add((row["county_id"], row["summary"]))
        r = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": row["loc_id"]})
        pname = (r and r[0]) or (_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": row["county_id"]}) or [None])[0]
        bits.append(f"{pname or 'the county'}: {row['summary']}")
    digest = (f"{bits[0]}." if len(bits) == 1 else f"{bits[0]}. {bits[1]}." if len(bits) == 2
              else f"{bits[0]}; {bits[1]} (+{len(bits) - 2} more).")
    if len(digest) > 180: digest = digest[:177].rsplit(" ", 1)[0].rstrip(".,;") + "."
    return {"digest": digest, "updated": len(updated), "sources": sources}


def badges_for_county(conn, pid, county_id, today_ord=None) -> dict:
    """Strictly read-only zero-omniscience badges for `county_id` from stored `poi_reports`."""
    if conn is None or not pid or not county_id: return {}
    mine = load_reports(conn).get(str(pid))
    if not isinstance(mine, dict) or not mine: return {}
    cid = str(county_id)
    nodes = _county_nodes(conn, cid)
    hidden = sites.hidden_ids(conn, viewer_cid=str(pid)) | sites.hidden_secret_pois(conn, viewer_cid=str(pid))
    today, out = _today_ord(conn, today_ord), {}
    for loc_id, ent in sorted(mine.items()):
        if loc_id not in nodes or loc_id in hidden or not isinstance(ent, dict): continue
        day, src = int(ent.get("day") or 0), str(ent.get("source") or "self")
        age = max(0, today - day) if today > 0 and day > 0 else 0
        age_s = "today" if age == 0 else ("yesterday" if age == 1 else f"{age} days ago")
        out[loc_id] = {"day": day, "age_days": age, "source": src, "label": f"{_SOURCE_PREFIX.get(src, 'Word')}: {age_s}",
                       "summary": str(ent.get("summary") or ""), "stage": ent.get("stage"),
                       "stalled": str(ent.get("stalled") or ""), "frost": bool(ent.get("frost", False)),
                       **({"relic": str(ent["relic"]), "relic_present": bool(ent.get("relic_present", True))} if ent.get("relic") else {})}
    return out


def record_county_word(conn, pid, county_id, source, summary, *, day_ord=None, officer_cid="", kind="", soften=False, debrief=False, extra=None) -> dict | None:
    src = str(source or "").strip().lower()
    if conn is None or not pid or not county_id or src not in VALID_SOURCES: return None
    day, data = _today_ord(conn, day_ord), load_reports(conn)
    mine = data.setdefault(str(pid), {})
    dirty = _stamp_county_word(mine, str(county_id), day, src, bool(soften), by=str(officer_cid or ""), summary=str(summary or ""), kind=str(kind or ""))
    if debrief:
        debs = mine.setdefault("_debriefs", [])
        debs.append({"day": day, "county_id": str(county_id), "source": src, "by": str(officer_cid or ""), "kind": str(kind or ""), "summary": str(summary or ""), **(extra if isinstance(extra, dict) else {})})
        del debs[:-24]; dirty = True
    if dirty: save_reports(conn, data)
    return (mine.get("_counties") or {}).get(str(county_id))
def county_debriefs(conn, pid, county_id=None, max_age_days=14, today_ord=None) -> list[dict]:
    if conn is None or not pid: return []
    today = _today_ord(conn, today_ord)
    return [dict(d) for d in reversed((load_reports(conn).get(str(pid)) or {}).get("_debriefs") or ()) if isinstance(d, dict) and (not county_id or d.get("county_id") == str(county_id)) and (max_age_days is None or today - int(d.get("day") or 0) <= int(max_age_days))]
def county_word_status(conn, pid, county_id, today_ord=None, *, min_days=STALE_OUTLYING_DAYS) -> dict:
    from db import finance_facts as ff
    cid, today = str(county_id or ""), _today_ord(conn, today_ord)
    cname = str((_one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": cid}) or [cid])[0] or cid) if (conn and cid) else cid
    is_seat, mine = bool(cid and cid == seat_county_of(conn, pid)), (load_reports(conn).get(str(pid)) or {}) if (conn and pid) else {}
    rec = (mine.get("_counties") or {}).get(cid) if isinstance(mine.get("_counties"), dict) else None
    last_day, src, soft, summ = int((rec or {}).get("day") or 0), str((rec or {}).get("source") or ""), bool((rec or {}).get("softened")), str((rec or {}).get("summary") or "")
    if last_day <= 0 and cid and conn:
        for lid in _county_nodes(conn, cid):
            if isinstance(pe := mine.get(lid), dict) and int(pe.get("day") or 0) > last_day: last_day, src, soft, summ = int(pe["day"]), str(pe.get("source") or ""), bool(pe.get("softened")), str(pe.get("summary") or "")
    age, stale = (max(0, today - last_day) if (today > 0 and last_day > 0) else None), False
    stale = (not is_seat) and (last_day <= 0 or (age is not None and age > int(min_days)))
    status = ((f"no word from {cname} since {ff._fmt_day(last_day)}" if last_day > 0 else f"no word from {cname} since you took the seal") if stale else (summ or (f"{_SOURCE_PREFIX.get(src, 'Word')} on {cname} ({ff._fmt_day(last_day)})" if last_day > 0 else f"{cname} stands under your eye")))
    return {"county_id": cid, "county_name": cname, "is_seat": is_seat, "last_day": last_day, "age_days": age, "stale": stale, "source": src, "softened": soft, "summary": summ, "status": status}
def stale_outlying_counties(conn, pid, today_ord=None, min_days=STALE_OUTLYING_DAYS) -> list[dict]:
    if conn is None or not pid: return []
    today, seat = _today_ord(conn, today_ord), seat_county_of(conn, pid)
    return sorted([st for cid in sites.counties_held(conn, str(pid)) if cid != seat and (st := county_word_status(conn, pid, cid, today_ord=today, min_days=min_days)).get("stale")], key=lambda s: (int(s.get("last_day") or 0), s["county_id"]))


def record_war_sighting(conn, pid, loc_id, source, kind, summary, *, day_ord=None, war_id="", county_id="", label="", status="", extra=None):
    """Persist a zero-omniscience war sighting / county report under `GameState.poi_reports[pid]['_war']`."""
    src, k = str(source or "").strip().lower(), str(kind or "").strip().lower()
    if conn is None or not pid or src not in VALID_SOURCES or (k not in _WAR_KINDS and k != "county"): return None
    pid_s, lid_s, wid_s = str(pid), str(loc_id or ""), str(war_id or "")
    cid_s = str(county_id or "") or (next((str(n) for n, t in location_chain._chain(conn, lid_s) if t == "County"), "") if lid_s else "")
    day, data = _today_ord(conn, day_ord), load_reports(conn)
    mine = data.setdefault(pid_s, {})
    wb = mine.get("_war") if isinstance(mine.get("_war"), dict) else {}
    c_map, s_map = (wb.get("counties") if isinstance(wb.get("counties"), dict) else {}), (wb.get("sightings") if isinstance(wb.get("sightings"), dict) else {})
    wb["counties"], wb["sightings"], mine["_war"] = c_map, s_map, wb
    dirty, st, inf = False, str(status or "").strip().lower(), not str(status or "").strip()
    if inf and k in ("siege", "host"): st = "besieged" if k == "siege" else "contested"
    if cid_s and st in _WAR_STATUS:
        prev_c = c_map.get(cid_s) if isinstance(c_map.get(cid_s), dict) else None
        cent = {"status": st, "label": str(label or "").strip() or _WAR_STATUS[st][1], "day": day, "source": src, **({"war_id": wid_s} if wid_s else {})}
        if not (inf and prev_c and int(prev_c.get("day") or 0) >= day and (_WAR_STATUS.get(prev_c.get("status")) or (0,))[0] > _WAR_STATUS[st][0]) and prev_c != cent:
            c_map[cid_s], dirty = cent, True
            for dk, _ in sorted(c_map.items(), key=lambda kv: (int((kv[1] or {}).get("day") or 0), kv[0]))[:-120]: c_map.pop(dk, None)
    entry = None
    if k in _WAR_KINDS:
        ex = extra if isinstance(extra, dict) else {}
        skey = f"{k}|{wid_s}|{ex.get('key') or ex.get('host_id') or ex.get('cart_id') or lid_s or cid_s}"
        entry = {"loc_id": lid_s or cid_s, "county_id": cid_s, "kind": k, "label": str(label or "").strip() or _WAR_KINDS[k],
                 "summary": str(summary or ""), "day": day, "source": src, **({"war_id": wid_s} if wid_s else {})}
        if s_map.get(skey) != entry:
            s_map[skey], dirty = entry, True
            for dk, _ in sorted(s_map.items(), key=lambda kv: (int((kv[1] or {}).get("day") or 0), kv[0]))[:-80]: s_map.pop(dk, None)
    if dirty: save_reports(conn, data)
    return entry or (c_map.get(cid_s) if cid_s else None)

def war_map_snapshot(conn, pid=None, day_ord=None) -> dict:
    """Strictly read-only war map ledger: live own-eyes/own-realm visibility + stored `_war` sightings only."""
    if conn is None: return {"counties": {}, "sightings": []}
    if not pid:
        r = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
        pid = r[0] if r else ""
    if not pid: return {"counties": {}, "sightings": []}
    pid_s, today = str(pid), _today_ord(conn, day_ord)
    from db import host_orders as ho, manpower as mp, supply_carts as sc, war_engine as we
    held_c, player_c = set(sites.counties_held(conn, pid_s)), str(ho.lord_county(conn, pid_s) or "")
    if not player_c and (pr := _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid_s})) and pr[0]:
        player_c = next((str(n) for n, t in location_chain._chain(conn, str(pr[0])) if t == "County"), "")
    vis_c, vis_src, counties, sightings = held_c | ({player_c} if player_c else set()), (lambda c: "self" if (player_c and c == player_c) else "marshal"), {}, []
    def _put_c(cid, st, lbl, age, src):
        cur = counties.get(cid)
        if cur is None or age < cur["age_days"] or (age == cur["age_days"] and _WAR_STATUS[st][0] > (_WAR_STATUS.get(cur["status"]) or (0,))[0]):
            counties[cid] = {"status": st, "label": lbl, "age_days": age, "source": src}
    active = [w for w in we.active_wars(conn) if w.get("status") in ("herald", "raging")]
    if (my_bel := any(we._player_belligerent(conn, w) for w in active)) or any(we.player_war_side(conn, w) for w in active):
        bst = "own_war" if my_bel else "allied"
        for cid in sorted(held_c): _put_c(cid, bst, _WAR_STATUS[bst][1], 0, vis_src(cid))
    for tid, _w in _rows(conn, "MATCH (t:TitleNode)-[o:OCCUPIED_BY]->(:TitleNode) RETURN t.id, coalesce(o.war_id, '') ORDER BY t.id"):
        if (oc := str(mp.county_of_title(conn, tid) or "")) and oc in vis_c: _put_c(oc, "occupied", "Occupied", 0, vis_src(oc))
    for w in active:
        det, pside = we._det(w.get("detail")), we.player_war_side(conn, w)
        sg = det.get("siege") or {}
        if sg.get("invest_day") and not sg.get("fallen_day"):
            s_loc = str(sg.get("target_loc") or we._county_fort(conn, sg.get("target_title") or w.get("goal_title") or "") or "")
            s_cid = str(we._county_of(conn, s_loc) or mp.county_of_title(conn, sg.get("target_title") or w.get("goal_title") or "") or "")
            if s_cid and s_cid in vis_c:
                src, place = vis_src(s_cid), we._strip((sg.get("town_name") if sg.get("stage") == "town" else "") or sg.get("target_name") or det.get("goal_name") or "the walls")
                _put_c(s_cid, "besieged", "Under siege", 0, src)
                sightings.append({"loc_id": s_loc or s_cid, "county_id": s_cid, "kind": "siege", "label": f"Siege of {place}", "summary": f"Active siege before {place} ({sg.get('stage') or 'castle'} stage).", "age_days": 0, "source": src, "war_id": w["id"]})
        for h in sorted((we._hosts_of(conn, w["id"]) or {}).values(), key=lambda x: x.get("id", "")):
            if h.get("state") == "disbanded" or int(h.get("banners") or 0) <= 0: continue
            if not (h_cid := str(ho.host_county_live(conn, h, day_ord=today) or "")) or h_cid not in vis_c: continue
            src, h_side = vis_src(h_cid), str(h.get("side") or "")
            h_name = we._strip(det.get("atk_name" if h_side == "attacker" else "def_name") or "A war host")
            sightings.append({"loc_id": str(h.get("loc_id") or we._fort_in_county(conn, h_cid) or h_cid), "county_id": h_cid, "kind": "host", "label": f"Host of {h_name}", "summary": f"Host of {h_name} ({h.get('state') or 'camped'}).", "age_days": 0, "source": src, "war_id": w["id"]})
            if not pside or h_side != pside: _put_c(h_cid, "contested", "Contested", 0, src)
    for _ck, cart in sorted(((_econ_ro(conn).get("supply_carts") or {}).items())):
        if not isinstance(cart, dict) or not (c_cid := str(sc._county_on(cart.get("route_counties") or [], today) or cart.get("dest_county") or "")) or c_cid not in vis_c: continue
        c_loc = str((cart.get("dest_fort") if c_cid == cart.get("dest_county") else "") or we._fort_in_county(conn, c_cid) or c_cid)
        sightings.append({"loc_id": c_loc, "county_id": c_cid, "kind": "supply_cart", "label": "Siege supply train", "summary": "A supply train bound for the siege camp.", "age_days": 0, "source": vis_src(c_cid), **({"war_id": str(cart["war_id"])} if cart.get("war_id") else {})})
    if isinstance(wb := (load_reports(conn).get(pid_s) or {}).get("_war"), dict):
        for cid, ent in sorted((wb.get("counties") or {}).items()):
            if not isinstance(ent, dict) or ent.get("status") not in _WAR_STATUS: continue
            age = max(0, today - int(ent.get("day") or 0)) if today > 0 and int(ent.get("day") or 0) > 0 else 0
            if cid not in counties and not (cid in vis_c and age > 0):
                counties[cid] = {"status": ent["status"], "label": str(ent.get("label") or _WAR_STATUS[ent["status"]][1]), "age_days": age, "source": str(ent.get("source") or "scout")}
        live_k = {(s["kind"], s.get("war_id", ""), s["county_id"], s["loc_id"]) for s in sightings}
        for _sk, ent in sorted((wb.get("sightings") or {}).items()):
            if not isinstance(ent, dict) or ent.get("kind") not in _WAR_KINDS: continue
            cid_e, lid_e, wid_e = str(ent.get("county_id") or ""), str(ent.get("loc_id") or ""), str(ent.get("war_id") or "")
            age = max(0, today - int(ent.get("day") or 0)) if today > 0 and int(ent.get("day") or 0) > 0 else 0
            if (cid_e in vis_c and age > 0) or (ent["kind"], wid_e, cid_e, lid_e or cid_e) in live_k: continue
            sightings.append({"loc_id": lid_e or cid_e, "county_id": cid_e, "kind": ent["kind"], "label": str(ent.get("label") or ent["kind"]), "summary": str(ent.get("summary") or ""), "age_days": age, "source": str(ent.get("source") or "scout"), **({"war_id": wid_e} if wid_e else {})})
    sightings.sort(key=lambda s: (s["age_days"], s["county_id"], s["kind"], s["loc_id"]))
    return {"counties": counties, "sightings": sightings}
