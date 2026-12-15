"""maritime_pois.py — Functional Lighthouse & live coastal Shipwreck POIs (Epic 3 W1B).

ONE store: `GameState.maritime_state` JSON dict (never Structure.blob; Kuzu Law #13):
  {"lighthouses": {sid: {fuel_days, lit, doused_by, doused_day, log: [...]}},
   "wrecks": {wid: {poi_id, county_id, room_id, master_cid, item_ids, wreckers_present, ...}},
   "last_pass_day": int}
"""
import datetime, json, zlib
from db import (bodies, deeds, econ, econ_catalog as ec, econ_edicts, finance_engine as fe,
                finance_roads, justice_engine, location_chain, open_country as oc, purse,
                religion, room_items, sea_lanes, sites, tolls, trade_catalog as tc, virtues, workplace)

DEFAULT_FUEL_DAYS, FUEL_COST_PER_DAY, AUTO_RESUPPLY_DAYS, AUTO_RESUPPLY_AT = 14, 2, 14, 2
LOG_CAP, CATCH_WRECKERS_PIETY = 24, 4
STORM_MULT_DOUSED, STORM_MULT_LIT, STORM_MULT_DARK = 2.2, 0.5, 1.5
_FUEL_ITEM_KEYS = frozenset({"candles", "scented_oil"})
_jloads = workplace._blob

def _err(reason, **extra): return {"ok": False, "reason": reason, **extra}
def _crc(key): return f"{zlib.crc32(str(key).encode('utf-8')) & 0xFFFFFFFF:08x}"
def _rows(conn, q, p=None): return workplace._rows(conn, q, p) if conn is not None else []
def _one(conn, q, p=None): r = _rows(conn, q, p); return r[0] if r else None
def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    return (d.date() if hasattr(d, "date") else d).toordinal()
def _has_col(conn, create=False):
    if conn is None: return False
    if conn.__dict__.get("_sov_ddl_maritime_state"): return True
    try:
        if "maritime_state" not in {r[1] for r in _rows(conn, "CALL table_info('GameState') RETURN *")}:
            if not create: return False
            conn.execute("ALTER TABLE GameState ADD maritime_state STRING DEFAULT ''")
        conn.__dict__["_sov_ddl_maritime_state"] = True; return True
    except Exception: return False
def configure(conn): _has_col(conn, create=True)
def _load(conn):
    base = {"lighthouses": {}, "wrecks": {}, "last_pass_day": 0}
    if not _has_col(conn, create=False): return base
    row = _one(conn, "MATCH (g:GameState) RETURN coalesce(g.maritime_state, '')")
    st = _jloads(row[0] if row else "")
    for k in ("lighthouses", "wrecks"):
        if not isinstance(st.get(k), dict): st[k] = {}
    st["last_pass_day"] = int(st.get("last_pass_day") or 0)
    return st
def _save(conn, st):
    if conn is None: return
    configure(conn)
    conn.execute("MATCH (g:GameState) SET g.maritime_state = $s", {"s": json.dumps(st, separators=(",", ":"))})
def _lh_rec(st, sid):
    rec = st["lighthouses"].get(sid)
    if not isinstance(rec, dict):
        rec = st["lighthouses"][sid] = {"fuel_days": DEFAULT_FUEL_DAYS, "lit": True, "doused_by": "", "doused_day": 0, "log": []}
    if not isinstance(rec.get("log"), list): rec["log"] = []
    return rec
def _append_log(rec, day_ord, kind, text, **extra):
    entry = {"day": int(day_ord or 0), "kind": str(kind or "passing")[:24], "text": str(text or "")[:160], **{k: v for k, v in extra.items() if v}}
    rec["log"] = (list(rec.get("log") or []) + [entry])[-LOG_CAP:]
def _char_loc(conn, cid, locations=None):
    cid = str(cid or "")
    if not cid: return ""
    if isinstance(locations, dict) and locations.get(cid): return str(locations[cid])
    row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    return str(row[0] or "") if row else ""
def _is_present(conn, pid, site_id, locations=None):
    loc, target = _char_loc(conn, pid, locations=locations) if (pid and site_id) else "", str(site_id or "")
    return bool(loc and target and (loc == target or target in {n for n, _ in location_chain._chain(conn, loc)}))
def _is_lighthouse(conn, node_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, coalesce(l.name, ''), l.blob", {"id": str(node_id)}) if (conn and node_id) else None
    if not row: return None, "", {}
    if row[0] == "Structure": sid, name, blob = str(node_id), str(row[1]), _jloads(row[2])
    elif row[0] == "Room":
        up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' "
                        "RETURN s.id, coalesce(s.name, ''), s.blob ORDER BY s.id LIMIT 1", {"id": str(node_id)})
        if not up: return None, "", {}
        sid, name, blob = str(up[0]), str(up[1]), _jloads(up[2])
    else: return None, "", {}
    return (sid, name, blob) if (not sid.endswith("_scene") and oc.kind_of(blob, name) == "Lighthouse") else (None, "", {})
def _structs_of_kind(conn, kind, county_id=None):
    if conn is None: return []
    cflt, params = ("{id: $c}", {"c": str(county_id)}) if county_id else ("{type: 'County'}", {})
    out, seen = [], set()
    for mid in ("-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->", "-[:CONTAINS]->"):
        q = f"MATCH (c:LocationNode {cflt}){mid}(s:LocationNode {{type: 'Structure'}}) RETURN c.id, s.id, coalesce(s.name, ''), s.blob ORDER BY c.id, s.id"
        for cid, sid, sname, raw in _rows(conn, q, params):
            sid = str(sid or "")
            if sid and sid not in seen and not sid.endswith("_scene") and oc.kind_of(_jloads(raw), sname) == kind:
                seen.add(sid); out.append((str(cid), sid, str(sname)))
    return out
def _cove_active(conn, cove_sid):
    try: from db import outlaw_sites as _os; return bool(_os.is_cove_active(conn, cove_sid))
    except Exception: return True
def _lh_staff(conn, sid): return [w for w in workplace.workers_or_located(conn, sid) if "Player" not in (w.get("roles") or ())]
def _lh_gate(conn, pid, sid, msg, locations=None):
    lh_sid, name, _ = _is_lighthouse(conn, sid)
    if not lh_sid: return None, "", _err("Not a lighthouse.")
    return (None, "", _err(msg)) if not _is_present(conn, pid, lh_sid, locations=locations) else (lh_sid, name, None)

def _lh_witnesses(conn, pid, lh_sid, order_keeper=False, locations=None):
    pid_s = str(pid or "")
    rooms = {str(lh_sid)} | {str(r[0]) for r in _rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) RETURN r.id ORDER BY r.id", {"s": str(lh_sid)}) if r and r[0]}
    wits = {str(c) for c, l in (locations or {}).items() if c and str(c) != pid_s and str(l or "") in rooms} if isinstance(locations, dict) else set()
    for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $rs AND c.id <> $p "
                         "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles RETURN DISTINCT c.id ORDER BY c.id",
                   {"rs": sorted(rooms), "p": pid_s}):
        cid = str(r[0])
        if not (isinstance(locations, dict) and cid in locations and str(locations[cid] or "") not in rooms): wits.add(cid)
    if order_keeper: wits.update(w["id"] for w in _lh_staff(conn, lh_sid) if w["id"] != pid_s)
    else:
        for w in workplace.workers_at(conn, lh_sid):
            if w["id"] != pid_s and "Player" not in (w.get("roles") or ()):
                wloc = _char_loc(conn, w["id"], locations=locations)
                if not wloc or wloc in rooms: wits.add(w["id"])
    return sorted(wits)

# --- Lighthouse API ---------------------------------------------------------

def lighthouse_state(conn, sid, *, pid=None, locations=None):
    """Read-only lighthouse fuel, lamp, staff, log & presence state (never runs DDL)."""
    lh_sid, name, _ = _is_lighthouse(conn, sid)
    if not lh_sid: return _err("Not a lighthouse.")
    rec = _load(conn)["lighthouses"].get(lh_sid) or {}
    fuel, lamp_on, staff = (int(rec["fuel_days"]) if "fuel_days" in rec else DEFAULT_FUEL_DAYS), (rec.get("lit", True) is not False), _lh_staff(conn, lh_sid)
    return {"ok": True, "sid": lh_sid, "name": name, "county_id": location_chain.county_of_location(conn, lh_sid) or "",
            "fuel_days": fuel, "lit": bool(staff and fuel > 0 and lamp_on), "lamp_on": lamp_on,
            "doused_by": str(rec.get("doused_by") or ""), "doused_day": int(rec.get("doused_day") or 0),
            "staffed": bool(staff), "keeper_cid": staff[0]["id"] if staff else "", "keeper_name": staff[0]["name"] if staff else "",
            "log_entries": list(rec.get("log") or [])[-LOG_CAP:], "present": _is_present(conn, pid, lh_sid, locations=locations) if pid else False}

def is_lighthouse_lit(conn, sid): return bool(lighthouse_state(conn, sid).get("lit"))

def _consume_fuel_item(conn, pid):
    for iid, iname, raw in _rows(conn, "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) RETURN i.id, coalesce(i.name, ''), coalesce(i.blob, '') ORDER BY i.id", {"p": str(pid)}):
        b = _jloads(raw)
        if isinstance(b.get("placed"), dict): continue
        gk, low = str(b.get("good_key") or b.get("kind") or "").strip().lower(), str(iname or "").lower()
        if gk in _FUEL_ITEM_KEYS or "scented oil" in low or "tallow candle" in low or "candles" in low:
            if room_items.destroy_item(conn, str(iid)).get("ok"): return str(iid), str(iname or gk)
    return "", ""

def supply_lighthouse(conn, pid, sid, days=14, day_ord=0, *, locations=None):
    """Refuel & relight a lighthouse on site (held candles/scented_oil or CHAR->FOLK coin)."""
    lh_sid, name, err = _lh_gate(conn, pid, sid, "You must stand at the lighthouse to supply its lamp.", locations)
    if err: return err
    days = min(365, int(days or 0))
    if days <= 0: return _err("Supply days must be positive.")
    d_ord, county_id = int(day_ord or _today_ord(conn)), location_chain.county_of_location(conn, lh_sid) or ""
    used_id, used_name = _consume_fuel_item(conn, pid)
    paid_d = 0
    added = min(days, 30) if used_id else days
    if not used_id:
        cost_d = added * FUEL_COST_PER_DAY
        if not county_id: return _err("No county market can supply lamp oil here.")
        if purse.balance(conn, (purse.CHAR, pid)) < cost_d: return _err("Your purse cannot meet the cost of lamp oil.")
        est = econ.load(conn); econ.county(est, county_id)
        paid_d = purse.transfer(conn, (purse.CHAR, pid), (purse.FOLK, county_id), cost_d, f"Lighthouse lamp oil ({added}d)", day_ord=d_ord, econ_st=est)
        if paid_d != cost_d: return _err("Could not settle the oil purchase.")
        econ.save(conn, est)
    st = _load(conn); rec = _lh_rec(st, lh_sid)
    rec["fuel_days"], rec["lit"], rec["doused_by"], rec["doused_day"] = int(rec.get("fuel_days", DEFAULT_FUEL_DAYS)) + added, True, "", 0
    _append_log(rec, d_ord, "supply", f"Lamp supplied with {added} days of oil and tallow."); _save(conn, st)
    return {"ok": True, "sid": lh_sid, "name": name, "fuel_days": rec["fuel_days"], "lit": is_lighthouse_lit(conn, lh_sid),
            "paid_d": paid_d, "days_added": added, "used_item": used_id, "used_item_name": used_name}

def douse_lighthouse(conn, pid, sid, *, order_keeper=False, day_ord=0, locations=None):
    """Intentionally douse a lighthouse lamp on site; records secret `wrecking` deed + witness esteem."""
    lh_sid, name, err = _lh_gate(conn, pid, sid, "You must stand at the lighthouse to douse its lamp.", locations)
    if err: return err
    if not is_lighthouse_lit(conn, lh_sid): return _err("The great lamp is already dark.")
    d_ord, county_id = int(day_ord or _today_ord(conn)), location_chain.county_of_location(conn, lh_sid) or ""
    st = _load(conn); rec = _lh_rec(st, lh_sid)
    rec["lit"], rec["doused_by"], rec["doused_day"] = False, str(pid), d_ord
    _append_log(rec, d_ord, "douse", "The great lamp went dark before the watch ended."); _save(conn, st)
    wits = _lh_witnesses(conn, pid, lh_sid, order_keeper=order_keeper, locations=locations)
    did = deeds.record(conn, "wrecking", str(pid), place_id=lh_sid, county_id=county_id, minute=d_ord * 1440 + 1320,
                       facts=[f"lighthouse:{lh_sid}", "order_keeper" if order_keeper else "self"], witnesses=wits,
                       deed_id=f"deed_wrecking_{_crc(f'{pid}|{lh_sid}|{d_ord}')}")
    return {"ok": True, "sid": lh_sid, "name": name, "lit": False, "doused_by": str(pid), "doused_day": d_ord,
            "witnesses": wits, "witnessed": bool(wits or order_keeper), "deed_id": did}

def read_log_desk(conn, pid, sid, day_ord=0, *, locations=None):
    """Read local Lighthouse Log Desk; reveals local active Smuggler's Cove via `sites.learn`."""
    lh_sid, name, err = _lh_gate(conn, pid, sid, "You must stand inside the lighthouse to read the log desk.", locations)
    if err: return err
    d_ord, county_id = int(day_ord or _today_ord(conn)), location_chain.county_of_location(conn, lh_sid) or ""
    st = _load(conn); rec = _lh_rec(st, lh_sid)
    dirty, revealed = False, []
    active_coves = [s for _, s, _ in _structs_of_kind(conn, "Smuggler's Cove", county_id) if _cove_active(conn, s)] if county_id else []
    if active_coves:
        logged, fin_st, fin_dirty = {e.get("cove_id") for e in rec["log"] if isinstance(e, dict)}, fe._load_state(conn), False
        for cid_cov in active_coves:
            if cid_cov not in logged:
                _append_log(rec, d_ord, "night_landing", "Unlit night-landings sighted along the rocky inlet after dusk.", cove_id=cid_cov); dirty = True
            if sites.learn(fin_st, pid, cid_cov, how="lighthouse", day=d_ord): fin_dirty = True; revealed.append(cid_cov)
        if fin_dirty: fe._save_state(conn, fin_st)
    if dirty: _save(conn, st)
    return {"ok": True, "sid": lh_sid, "name": name, "county_id": county_id,
            "entries": sorted(rec["log"], key=lambda e: int(e.get("day") or 0))[-LOG_CAP:], "revealed_coves": revealed}

def storm_risk_multiplier(conn, sea_node):
    """Storm-risk multiplier from coastal lighthouses bordering `sea_node`: 2.2 doused, 0.5 lit, 1.5 dark, 1.0 none."""
    coasts = sea_lanes.coast_counties(conn, sea_node) if (conn and sea_node) else []
    if not coasts: return 1.0
    st, any_doused, any_lit, any_dark = _load(conn), False, False, False
    for cid in coasts:
        for _, lh_sid, _ in _structs_of_kind(conn, "Lighthouse", cid):
            rec = st["lighthouses"].get(lh_sid) or {}
            fuel = int(rec["fuel_days"]) if "fuel_days" in rec else DEFAULT_FUEL_DAYS
            if rec.get("lit") is False and rec.get("doused_by"): any_doused = True
            elif bool(_lh_staff(conn, lh_sid)) and fuel > 0 and rec.get("lit", True) is not False: any_lit = True
            else: any_dark = True
    return STORM_MULT_DOUSED if any_doused else (STORM_MULT_LIT if any_lit else (STORM_MULT_DARK if any_dark else 1.0))

def record_sea_event(conn, county_id, kind, text, day_ord):
    """Append a compact sea-traffic/wreck/pirate entry to every Lighthouse in `county_id`."""
    lhs = [s for _, s, _ in _structs_of_kind(conn, "Lighthouse", county_id)] if county_id else []
    if not lhs: return False
    d_ord, st = int(day_ord or _today_ord(conn)), _load(conn)
    for lh_sid in lhs: _append_log(_lh_rec(st, lh_sid), d_ord, kind, text)
    _save(conn, st); return True

# --- Coastal Shipwreck POIs -------------------------------------------------

def _find_coastal_wreck_poi(conn, county_id):
    ships = [s for _, s, _ in _structs_of_kind(conn, "Shipwreck", county_id)] if county_id else []
    if ships: return ships[0]
    rows = _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(p:LocationNode) WHERE p.type IN ['Beach', 'Coastline'] "
                       "RETURN p.id, p.type ORDER BY p.type, p.id", {"c": str(county_id)})
    return str(min(rows, key=lambda r: (0 if r[1] == "Beach" else 1, str(r[0])))[0]) if rows else ""
def _ground_room(conn, poi_id):
    pid_s = str(poi_id or "")
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": pid_s}) if (conn and pid_s) else None
    if not row: return ""
    if row[0] == "Room": return pid_s
    r1 = _one(conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid_s})
    if r1 and r1[0]: return str(r1[0])
    r2 = _one(conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode {type: 'Structure'})-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
                    "WHERE s.id = $sc RETURN r.id ORDER BY r.id LIMIT 1", {"id": pid_s, "sc": f"{pid_s}_scene"})
    return str(r2[0]) if (r2 and r2[0]) else ""
def _resolve_wreck_poi(conn, poi_id):
    pid_s = str(poi_id or "")
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": pid_s}) if (conn and pid_s) else None
    if not row: return pid_s
    if row[0] == "Room":
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) RETURN p.id ORDER BY p.id LIMIT 1", {"id": pid_s})
        if up and up[0]: pid_s = str(up[0])
    if pid_s.endswith("_scene"):
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) WHERE p.type IN ['Beach', 'Coastline'] RETURN p.id ORDER BY p.id LIMIT 1", {"id": pid_s})
        if up and up[0]: return str(up[0])
    return pid_s
def _wreckers_flag(conn, econ_st, wid, county_id):
    crow = _one(conn, "MATCH (c:LocationNode {id: $c}) RETURN coalesce(c.blob, '')", {"c": str(county_id)})
    cblob = _jloads(crow[0] if crow else "")
    banditry, wealth = finance_roads.banditry_of(cblob), float(cblob.get("wealth_mult") or 1.0)
    band = econ.band_of(econ_st, county_id) if isinstance(econ_st, dict) else ec.BAND_ENOUGH
    folk_d = int(((econ_st or {}).get("counties") or {}).get(county_id, {}).get("folk_d", 1000) or 0)
    if banditry >= 35 or band in (ec.BAND_DEARTH, ec.BAND_FAMINE) or wealth < 0.85 or folk_d < 300: return True
    return banditry >= 25 and band == ec.BAND_LEAN and (zlib.crc32(f"wreckers|{wid}|{county_id}".encode("utf-8")) % 100) < 50
def _materialize_wreck_room(conn, rec, wreck_entry):
    room_id = _ground_room(conn, rec["poi_id"])
    if not room_id: return False
    changed, wid_s = (rec.get("room_id") != room_id), str(rec["wid"])
    rec["room_id"], item_ids = room_id, list(rec.get("item_ids") or [])
    for g, u in sorted((wreck_entry.get("goods") or {}).items())[:4]:
        if float(u or 0) <= 0: continue
        iid = f"wreck_cargo_{_crc(f'{wid_s}|{g}')}"
        if not _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}):
            gname = tc.good_name(g) if g in tc.GOODS else g.replace("_", " ").capitalize()
            name = f"Washed-up {gname[0].lower() + gname[1:]}" if gname else "Washed-up cargo"
            val = max(1, int(round((tc.good_price(g) if g in tc.GOODS else 6) * min(5.0, float(u)))))
            blob = {"kind": "wreck_cargo", "wreck_id": wid_s, "good": g, "units": round(float(u), 2),
                    "county_id": rec["county_id"], "poi_id": rec["poi_id"], "kept": room_id, "carrier": None}
            conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
                         {"id": iid, "n": name, "v": val, "b": json.dumps(blob)})
            room_items.place_item(conn, iid, room_id, spot="floor", by_cid="", now_min=int(rec["day_ord"]) * 1440)
            changed = True
        if iid not in item_ids: item_ids.append(iid); changed = True
    rec["item_ids"] = item_ids
    mcid = str(rec.get("master_cid") or "")
    if mcid and (_one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)", {"c": mcid}) or [False])[0]:
        bodies.configure(conn)
        if not _one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) RETURN r.state ORDER BY r.state LIMIT 1", {"c": mcid}):
            bodies.lay(conn, mcid, room_id, int(rec["day_ord"]) * 1440 + 360, place_tag="wreck"); changed = True
    return changed
def _bind_in_state(conn, st, econ_st, wid, county_id, master_cid=None, day_ord=0):
    w = (econ_st.get("wrecks") or {}).get(wid) if isinstance(econ_st, dict) else None
    if not wid or not county_id or not isinstance(w, dict) or w.get("status", "open") != "open": return None
    ex = st["wrecks"].get(wid) if isinstance(st["wrecks"].get(wid), dict) else {}
    poi_id = str(ex.get("poi_id") or "") or _find_coastal_wreck_poi(conn, county_id)
    if not poi_id: return None
    cleared_w = bool(ex.get("cleared_wreckers"))
    rec = {"wid": str(wid), "poi_id": poi_id, "county_id": str(county_id), "room_id": str(ex.get("room_id") or ""),
           "master_cid": str(master_cid or ex.get("master_cid") or w.get("master_cid") or ""), "item_ids": list(ex.get("item_ids") or []),
           "wreckers_present": False if cleared_w else _wreckers_flag(conn, econ_st, wid, county_id),
           "cleared_wreckers": cleared_w, "day_ord": int(day_ord or w.get("day") or ex.get("day_ord") or _today_ord(conn))}
    w["poi_id"] = poi_id
    if rec["master_cid"]: w["master_cid"] = rec["master_cid"]
    _materialize_wreck_room(conn, rec, w)
    st["wrecks"][str(wid)] = rec
    return rec

def bind_wreck_to_poi(conn, econ_st, wid, county_id, master_cid=None, day_ord=0):
    """Bind an open `econ_st['wrecks'][wid]` to a coastal Shipwreck/Beach/Coastline POI in `county_id`."""
    st = _load(conn)
    rec = _bind_in_state(conn, st, econ_st, str(wid or ""), str(county_id or ""), master_cid=master_cid, day_ord=day_ord)
    if not rec: return _err("No open wreck or coastal POI to bind.")
    _save(conn, st); return {"ok": True, **rec}

def daily_maritime_pass(conn, day_ord):
    """Idempotent daily pass: lighthouse fuel burn/treasury resupply, wreck bindings & light logs."""
    d_ord, st = int(day_ord or _today_ord(conn)), _load(conn)
    if int(st.get("last_pass_day") or 0) == d_ord:
        return {"ok": True, "skipped": True, "day_ord": d_ord, "burned": [], "resupplied": [], "bound_wrecks": []}
    est, econ_dirty, burned, resupplied, bound_wrecks = econ.load(conn), False, [], [], []
    for county_id, lh_sid, _ in _structs_of_kind(conn, "Lighthouse"):
        rec = _lh_rec(st, lh_sid)
        staffed, int_doused = bool(_lh_staff(conn, lh_sid)), bool(rec.get("lit") is False and rec.get("doused_by"))
        if staffed and not int_doused:
            if int(rec.get("fuel_days", DEFAULT_FUEL_DAYS)) > 0 and rec.get("lit", True) is not False:
                rec["fuel_days"] = max(0, int(rec["fuel_days"]) - 1); burned.append(lh_sid)
                if rec["fuel_days"] == 0: rec["lit"] = False
            if int(rec.get("fuel_days") or 0) <= AUTO_RESUPPLY_AT and county_id in (est.get("counties") or {}):
                tid, cost_d = tolls.county_title(conn, county_id), AUTO_RESUPPLY_DAYS * FUEL_COST_PER_DAY
                if tid and purse.balance(conn, (purse.TITLE, tid)) >= cost_d:
                    moved = purse.transfer(conn, (purse.TITLE, tid), (purse.FOLK, county_id), cost_d, "Lighthouse oil upkeep", day_ord=d_ord, econ_st=est)
                    if moved == cost_d:
                        rec["fuel_days"] = int(rec.get("fuel_days") or 0) + AUTO_RESUPPLY_DAYS; rec["lit"] = True
                        resupplied.append({"sid": lh_sid, "cost_d": moved, "days": AUTO_RESUPPLY_DAYS}); econ_dirty = True
            coves = [s for _, s, _ in _structs_of_kind(conn, "Smuggler's Cove", county_id) if _cove_active(conn, s)]
            if coves and (zlib.crc32(f"lh_smug|{lh_sid}|{d_ord}".encode("utf-8")) % 7) == 0:
                _append_log(rec, d_ord, "night_landing", "Dark boats slipped past the headland after moonset.")
            elif (zlib.crc32(f"lh_pass|{lh_sid}|{d_ord}".encode("utf-8")) % 10) == 0:
                _append_log(rec, d_ord, "passing", "Merchant sails sighted standing along the outer channel.")
    for wid, w in sorted((est.get("wrecks") or {}).items()):
        if isinstance(w, dict) and w.get("status", "open") == "open":
            w_cid = str(w.get("county") or "")
            if wid not in st["wrecks"] and w_cid:
                if _bind_in_state(conn, st, est, wid, w_cid, master_cid=w.get("master_cid") or "", day_ord=int(w.get("day") or d_ord)):
                    bound_wrecks.append(wid); econ_dirty = True
            elif wid in st["wrecks"] and not st["wrecks"][wid].get("room_id"):
                _materialize_wreck_room(conn, st["wrecks"][wid], w)
    st["last_pass_day"] = d_ord; _save(conn, st)
    if econ_dirty: econ.save(conn, est)
    return {"ok": True, "skipped": False, "day_ord": d_ord, "burned": burned, "resupplied": resupplied, "bound_wrecks": bound_wrecks}

def _poi_present(conn, pid, poi_id, canon, locations=None):
    return _is_present(conn, pid, canon, locations=locations) or (str(poi_id) != canon and _is_present(conn, pid, poi_id, locations=locations))

def shipwreck_state(conn, pid, poi_id, *, locations=None, materialize=False):
    """Live coastal Shipwreck POI view (strictly read-only unless `materialize=True`)."""
    canon = _resolve_wreck_poi(conn, poi_id)
    present, st, est = _poi_present(conn, pid, poi_id, canon, locations), _load(conn), econ.load(conn)
    county_id, room_id = location_chain.county_of_location(conn, canon) or "", _ground_room(conn, canon)
    open_wrecks, cargo, wreckers_any, dirty = [], [], False, False
    for wid, rec in sorted(st["wrecks"].items()):
        if not isinstance(rec, dict) or rec.get("poi_id") not in (canon, str(poi_id or "")): continue
        w = (est.get("wrecks") or {}).get(wid)
        if not isinstance(w, dict) or w.get("status", "open") != "open": continue
        if materialize and present and room_id and not rec.get("room_id") and _materialize_wreck_room(conn, rec, w): dirty = True
        wreckers_any = wreckers_any or bool(rec.get("wreckers_present"))
        open_wrecks.append({"wreck_id": wid, "county_id": str(w.get("county") or county_id), "goods": dict(w.get("goods") or {}),
                            "day": int(w.get("day") or 0), "owner_title": str(w.get("owner_title") or ""), "bound_for": str(w.get("bound_for") or ""),
                            "status": "open", "wreckers_present": bool(rec.get("wreckers_present")), "master_cid": str(rec.get("master_cid") or "")})
        for iid in rec.get("item_ids") or ():
            irow = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, coalesce(i.name, ''), coalesce(i.blob, '')", {"i": iid})
            if irow and isinstance((b := _jloads(irow[2])).get("placed"), dict):
                cargo.append({"item_id": str(irow[0]), "name": str(irow[1]), "good": str(b.get("good") or ""), "units": float(b.get("units") or 0.0), "wreck_id": wid})
    if dirty: _save(conn, st)
    tid = tolls.county_title(conn, county_id) if (pid and county_id) else ""
    own = bool(tid and _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1", {"p": str(pid), "t": str(tid)}))
    corpse = None
    if open_wrecks and room_id:
        bods = bodies.bodies_in(conn, room_id)
        mcids = {w["master_cid"] for w in open_wrecks if w.get("master_cid")}
        corpse = next((b for b in bods if b["cid"] in mcids), bods[0] if bods else None)
    return {"ok": True, "poi_id": canon, "county_id": county_id, "room_id": room_id, "wrecks": open_wrecks, "cargo": cargo,
            "corpse": corpse, "wreckers_present": wreckers_any, "own_county": own, "present": present}

def resolve_shipwreck_on_site(conn, pid, poi_id, wid, action, day_ord=0, *, locations=None):
    """On-site Shipwreck actions (`claim`, `return`, `catch_wreckers`); strictly requires presence."""
    if action not in ("claim", "return", "catch_wreckers"): return _err(f"Unknown shipwreck action: {action}.")
    canon = _resolve_wreck_poi(conn, poi_id)
    if not _poi_present(conn, pid, poi_id, canon, locations): return _err("You must stand at the shipwreck site in person.")
    wid, st = str(wid or ""), _load(conn)
    rec = st["wrecks"].get(wid) if isinstance(st["wrecks"].get(wid), dict) else None
    county_id = str((rec or {}).get("county_id") or location_chain.county_of_location(conn, canon) or "")
    if not rec:
        est = econ.load(conn); w = (est.get("wrecks") or {}).get(wid)
        if not isinstance(w, dict) or w.get("status", "open") != "open" or str(w.get("county") or "") != county_id:
            return _err("No matching open wreck lies at this shore.")
        rec = _bind_in_state(conn, st, est, wid, county_id, day_ord=day_ord)
        if not rec or rec.get("poi_id") not in (canon, str(poi_id or "")): return _err("No matching open wreck lies at this shore.")
        _save(conn, st)
    elif rec.get("poi_id") not in (canon, str(poi_id or "")): return _err("That wreck lies on another shore.")
    d_ord, tid = int(day_ord or _today_ord(conn)), tolls.county_title(conn, county_id) or ""
    if action in ("claim", "return"):
        if not (tid and _one(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id ORDER BY t.id LIMIT 1", {"p": str(pid), "t": str(tid)})):
            return _err("Only the lord of this county may claim or return a wreck on its coast.")
        mk = "econ_claim_wreck" if action == "claim" else "econ_return_wreck"
        res = econ_edicts.apply(conn, fe, str(pid), tid, {"kind": mk, "args": {"wreck_id": wid}}, by="on_site")
        if not res.get("ok"): return res
        cleared = [iid for iid in list(rec.get("item_ids") or ())
                   if not _one(conn, "MATCH (:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id ORDER BY i.id LIMIT 1", {"i": iid})
                   and room_items.destroy_item(conn, iid).get("ok")]
        rec["item_ids"], rec["wreckers_present"] = [], False; _save(conn, st)
        return {**res, "poi_id": canon, "cleared_items": cleared}
    if not rec.get("wreckers_present"): return _err("No shore wreckers are looting this coast.")
    rec["wreckers_present"], rec["cleared_wreckers"] = False, True; _save(conn, st)
    fort_id, case_id = econ_edicts._county_forts_map(conn).get(county_id, ""), ""
    try:
        case_id = justice_engine.mint_case(
            conn, f"wreckers_{_crc(f'{wid}|{d_ord}')}", "theft", "", accuser_id=str(pid), fort_id=fort_id, county_id=county_id,
            minted_minute=d_ord * 1440 + 600, detail={"wreck_id": wid, "poi_id": canon, "offense": "wrecking", "caught_by": str(pid)}, state="inquiry") or ""
    except Exception: case_id = ""
    try: fin_st = fe._load_state(conn); finance_roads.note_ambush_won(fin_st, county_id); fe._save_state(conn, fin_st)
    except Exception: pass
    new_piety = religion.grant_piety(conn, str(pid), CATCH_WRECKERS_PIETY, "catch_wreckers")
    judged = sum(1 for kn in econ_edicts._county_knowers(conn, county_id, fort_id, exclude_id=str(pid))[:8]
                 if virtues.judge(conn, kn, str(pid), ("Just", "Brave"), (), virtues.W_FIRSTHAND, "caught shore wreckers", deed_id=case_id or f"wreckers_{wid}"))
    return {"ok": True, "action": "catch_wreckers", "wreck_id": wid, "poi_id": canon, "case_id": case_id,
            "piety_delta": CATCH_WRECKERS_PIETY, "piety": new_piety, "judged": judged, "wreckers_present": False}
