"""Layer-A local keep errands: holy-day kin visits, market provisioning, and weekly deliveries.
Purely `character_locations` + date-memoised oracle (never mutates LOCATED_IN/SLEEPS_AT, zero new tables).
"""
import datetime, hashlib, math
import world_clock
from db import ages, estate, holy_day, outings, workplace

KIN_CAP_PER_HALF, SUPPLY_CAP, SUPPLY_WEEKDAYS = 4, 3, (1, 4)  # Tue & Fri mornings
PROVISION_ROLES = frozenset({"cook", "under_cook", "kitchen_boy", "pantler", "butler", "groom", "stablemaster"})
SUPPLY_SUBCATS = frozenset({"Bakery", "Butcher", "Butchery", "Blacksmith", "Smithy", "Watermill", "Windmill", "Mill"})
_MASTER_TITLES = frozenset({"baker", "butcher", "blacksmith", "smith", "miller", "tailor", "draper", "mercer", "jeweler", "scribe"})
_KITCHEN_ROLES = frozenset({"cook", "under_cook", "kitchen_boy", "baker", "brewer", "butler", "pantler", "laundress"})
_REL_INV = {"spouse": ("wife", "husband", "spouse"), "parent": ("daughter", "son", "child"),
            "child": ("mother", "father", "parent"), "sibling": ("sister", "brother", "sibling")}
_TOPO, _FORT_ROOMS, _DAY, _CID_IDX, _PLACED, _PARENT, _BLOCK_MEMO = {}, {}, {}, {}, {}, {}, {"key": None, "ids": frozenset()}
_MEMO_CONN = [None]
_q = outings._rows
_TOPO_PLACE_TYPES = frozenset({"Fortification", "Settlement", "Village", "Hamlet"})

def reset_memo():
    for d in (_TOPO, _FORT_ROOMS, _DAY, _CID_IDX, _PLACED, _PARENT): d.clear()
    _BLOCK_MEMO.update(key=None, ids=frozenset())
    _MEMO_CONN[0] = None
def _as_date(d): return datetime.date.fromordinal(d) if (isinstance(d, int) and d >= 1) else world_clock._as_date(d)
def _h(cid, d_ord, tag): return hashlib.md5(f"{cid}|{d_ord}|{tag}".encode()).hexdigest()[:12]
def _min_of(hf): return int(round(float(hf) * 60.0)) % 1440
def _win(cid, dk, tag, bs, be): return bs + world_clock.phase_jitter(cid, dk, f"{tag}_in", -10, 15), be + world_clock.phase_jitter(cid, dk, f"{tag}_out", -15, 10)
def _full_rest(fid, d): return bool((hd := holy_day.day_of(fid, d) if holy_day.any_day_on(d) else None) and hd["rest"] == "full" and not hd["secret"])

def _conn_tok(conn):
    d = getattr(conn, "__dict__", None)
    return d.setdefault("_sov_ke_tok", object()) if isinstance(d, dict) else id(conn)

def _sync_conn(conn):
    tok = _conn_tok(conn)
    if _MEMO_CONN[0] is not tok:
        reset_memo()
        _MEMO_CONN[0] = tok
    return tok

def _topo(conn, need_id=None, force=False):
    tok = _sync_conn(conn)
    if (not force) and _TOPO and (not need_id or need_id in _TOPO["forts"] or need_id in _TOPO["places"]):
        return _TOPO
    forts, places, near_p, near_f = {}, {}, {}, {}
    for cid, lid, name, lt, x, y, blob in _q(conn, "MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(l:LocationNode) WHERE l.type IN ['Fortification', 'Settlement', 'Village', 'Hamlet'] RETURN co.id, l.id, l.name, l.type, l.x, l.y, l.blob ORDER BY l.id"):
        (forts if lt == "Fortification" else places)[lid] = {"id": lid, "name": str(name or ""), "type": lt, "x": x, "y": y, "county": cid, "blob": workplace._blob(blob)}
    bound = outings.OUTING_WALK_BOUND_UNITS
    for fid, f in forts.items():
        fx, fy, mv_id, cand = f["x"], f["y"], ((f["blob"].get("setting") or {}).get("manor_village") or {}).get("village_id"), []
        for pid, p in places.items():
            linked = (p["type"] == "Hamlet" and str(p["blob"].get("fort_id") or "") == fid) or pid == mv_id
            ok_xy = fx is not None and fy is not None and p["x"] is not None and p["y"] is not None
            dist = math.hypot(float(p["x"]) - float(fx), float(p["y"]) - float(fy)) if ok_xy else 0.0
            if linked or (ok_xy and dist <= bound): cand.append((round(dist, 4), pid)); near_f.setdefault(pid, []).append(fid)
        near_p[fid] = sorted(cand)
    for pid in near_f: near_f[pid].sort()
    _TOPO.clear(); _TOPO.update(_conn=tok, forts=forts, places=places, near_places=near_p, near_forts=near_f); return _TOPO

def _pick_fort_room(conn, fort_id, cid, d_ord, prefer_kitchen=False):
    _sync_conn(conn)
    if (rm := _FORT_ROOMS.get(fort_id)) is None:
        rm = {"gate": [], "yard": [], "kitchen": []}
        for rid, bid, raw in _q(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE b.type = 'Structure' AND r.type = 'Room' RETURN r.id, b.id, r.blob ORDER BY r.id", {"f": fort_id}):
            b = workplace._blob(raw); ks = {b.get("room_role"), b.get("plan_key")}
            if ks & {"gate_passage", "outer_gate", "porter_lodge"}: rm["gate"].append((rid, bid))
            if ks & {"inner_court", "courtyard"}: rm["yard"].append((rid, bid))
            if ks & {"kitchen_court", "kitchen"}: rm["kitchen"].append((rid, bid))
        if any(rm.values()): _FORT_ROOMS[fort_id] = rm
    pool = (rm["kitchen"] + rm["yard"] + rm["gate"]) if prefer_kitchen else (rm["yard"] + rm["gate"] + rm["kitchen"])
    return pool[int(_h(cid, d_ord, "froom"), 16) % len(pool)] if pool else (fort_id, "")

def _eligible(conn, cids, d, d_ord, min_age, rest_mode=None):
    ids = sorted({c for c in cids if c})
    if not ids or (rest_mode == "full" and not holy_day.any_day_on(d)): return {}
    out = {}
    for cid, name, roles, noble, dob, gender, sick, gaol, outl, serves in _q(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles, coalesce(c.is_noble, false), c.dob, c.gender, coalesce(c.sick_until_day, 0), coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false), coalesce(c.serves_cid, '') ORDER BY c.id", {"ids": ids}):
        age = outings._age_on(dob, d)
        if noble or (set(roles or ()) & {"Player", "Visiting", "Shadow", "Contact"}) or (age is not None and age < min_age) or int(sick or 0) > d_ord or int(gaol or 0) > d_ord or bool(outl): continue
        out[cid] = {"cid": cid, "name": str(name or ""), "roles": list(roles or ()), "gender": str(gender or ""), "serves": str(serves or "")}
    for bad in (holy_day.confined_among(conn, list(out)) if out else ()): out.pop(bad, None)
    if rest_mode and out and holy_day.any_day_on(d):
        fm = {}
        for cid, rid in _q(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) WHERE c.id IN $ids RETURN c.id, r.id ORDER BY c.id, r.id", {"ids": sorted(out)}): fm.setdefault(cid, rid)
        out = {c: m for c, m in out.items() if _full_rest(fm.get(c), d) == (rest_mode == "full")}
    return out

def _build_fort_day(conn, fort_id, d):
    from db.household_generator import role_key_of
    from db.schedule_model import _is_market_day
    from db import town_fair, word
    topo = _topo(conn, fort_id); fort = topo["forts"].get(fort_id)
    if not fort: return []
    d_ord, dk, near = d.toordinal(), d.isoformat(), topo["near_places"].get(fort_id) or []
    near_ids, fname = {pid for _d, pid in near}, fort["name"] or "the keep"
    fnode = {"id": fort_id, "name": fname, "type": "Fortification", "x": fort["x"], "y": fort["y"]}
    recs, used, deliv_n = [], set(), 0
    def _mk(cid, kind, st, en, hpid, did, dsid, drm, dname, dnode, rname="", rlab=""):
        recs.append({"cid": cid, "kind": kind, "start": st, "end": en, "home_place_id": hpid, "dest_id": did, "dest_struct_id": dsid,
                     "dest_room_id": drm, "dest_name": dname, "dest_node": dnode, "rel_name": rname, "rel_label": rlab, "keep_name": fname, "fort_id": fort_id})
    raw_s = [r[0] for pat in ("(:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode {type: 'Structure'})<-[:LOCATED_IN]-(c:Character)", "(c:Character)-[:LOCATED_IN]->(:LocationNode {id: $f})") for r in _q(conn, f"MATCH {pat} WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"f": fort_id})]
    servants = {c: {**m, "key": rk} for c, m in _eligible(conn, raw_s, d, d_ord, outings.MIN_OUTING_AGE).items() if not m["serves"] and (rk := role_key_of(m["roles"])) in outings.OUTING_SERVANT_KEYS}
    # (a) Reverse Holy-Day Kin Visits -> keep gatehouse/courtyard/kitchen yard (cap 4/half)
    if holy_day.any_day_on(d) and servants and near_ids:
        kin_map = outings._close_kin(conn, list(servants)); all_kin = sorted({k for ks in kin_map.values() for k in ks}); loc_of = {}
        for kid, pid in (_q(conn, "MATCH (k:Character)-[:LOCATED_IN]->(b:LocationNode)<-[:CONTAINS]-(s:LocationNode) WHERE k.id IN $ids AND b.type = 'Structure' AND s.type IN ['Settlement', 'Village', 'Hamlet'] RETURN k.id, s.id ORDER BY k.id, s.id", {"ids": all_kin}) if all_kin else ()):
            if pid in near_ids: loc_of.setdefault(kid, pid)
        if (elig := _eligible(conn, list(loc_of), d, d_ord, ages.ADULT_AGE, rest_mode="full")):
            out_tab, cands = outings._table(conn, fort_id, d), {"am": [], "pm": []}
            for scid, ks in sorted(kin_map.items()):
                sinfo, sout = servants[scid], out_tab.get(scid)
                for kcid, rkind in ks.items():
                    if kcid in elig: cands[("pm" if sout["half"] == "am" else "am") if sout else outings.half_of(kcid, d)].append((outings._KIND_RANK[rkind], _h(kcid, d_ord, "kin_vis"), kcid, scid, rkind, sinfo))
            for half, bs, be in (("am", 570, 750), ("pm", 840, 1020)):
                busy, n_h = outings.active_in_window(conn, fort_id, d, bs, be), 0
                for _rk, _hk, kcid, scid, rkind, sinfo in sorted(cands[half]):
                    if n_h >= KIN_CAP_PER_HALF: break
                    if kcid in used or scid in busy: continue
                    used.add(kcid); n_h += 1; fw, mw, nw = _REL_INV.get(rkind, ("kin", "kin", "kin")); g = sinfo["gender"].lower()
                    rm, rs = _pick_fort_room(conn, fort_id, kcid, d_ord, sinfo["key"] in _KITCHEN_ROLES); st, en = _win(kcid, dk, "ke_kin", bs, be)
                    _mk(kcid, "kin_visit", st, en, loc_of[kcid], fort_id, rs, rm, fname, fnode, sinfo["name"], fw if g.startswith("f") else (mw if g.startswith("m") else nw))
    # (b) Market-Day Keep Provisioning -> town Market Ground (08:30-11:30; outings takes priority)
    if servants and near:
        mkt = next(((pid, topo["places"][pid]["name"], mp) for _d, pid in near if topo["places"][pid]["type"] in ("Settlement", "Village") and (_is_market_day(pid, d) or town_fair.fair_on(conn, pid, d)) and (mp := outings._market_place(conn, pid))), None)
        if mkt:
            out_am = outings.active_in_window(conn, fort_id, d, 480, 720)
            prov = sorted((_h(c, d_ord, "prov"), c) for c, s in servants.items() if s["key"] in PROVISION_ROLES and c not in out_am and c not in used)
            pid, pname, mp = mkt
            for _hk, cid in prov[:(2 if len(prov) >= 4 else (1 if prov else 0))]:
                used.add(cid); st, en = _win(cid, dk, "ke_prov", 510, 690); _mk(cid, "provisioning", st, en, fort_id, pid, mp["house"], mp["room"], pname, mp["node"])
    # (c) Weekly Supplier, Ready Commission & Estate Manor-Tithe Deliveries (09:00-11:00, cap 3)
    def _add_deliv(cid, hpid, kind, rname, rlab):
        nonlocal deliv_n
        if deliv_n >= SUPPLY_CAP or cid in used: return False
        used.add(cid); deliv_n += 1; rm, rs = _pick_fort_room(conn, fort_id, cid, d_ord); st, en = _win(cid, dk, "ke_sup", 540, 660)
        _mk(cid, kind, st, en, hpid, fort_id, rs, rm, fname, fnode, rname, rlab); return True
    def _shop_helper(shop_sid):
        staff = workplace.workers_or_located(conn, shop_sid)
        ok = [w for w in staff if w["id"] in _eligible(conn, [x["id"] for x in staff], d, d_ord, outings.MIN_OUTING_AGE, rest_mode="work")] if len(staff) >= 2 else []
        if len(ok) < 2: return None
        wids = [x["id"] for x in ok]
        busy = _dyn_blocked(conn, wids, d, d_ord, 570) | _dyn_blocked(conn, wids, d, d_ord, 630)
        ok = [w for w in ok if w["id"] not in busy]
        if len(ok) < 2: return None
        def _rk(w):
            rs = [str(r).lower() for r in (w.get("roles") or ())]; is_m = any(r in _MASTER_TITLES for r in rs)
            return (0 if any("apprentice" in r or "hand" in r or "helper" in r for r in rs) else (2 if is_m else 1), _h(w["id"], d_ord, "sup_pick"), "" if is_m else w["id"])
        return next((w["id"] for w in sorted(ok, key=_rk)[:-1] if w["id"] not in used), None)
    if near_ids:
        for _eid, state, subj, raw_det in _q(conn, "MATCH (e:EventNode) WHERE e.type = 'commission' AND e.state IN ['ordered', 'ready'] RETURN e.id, e.state, e.subject_id, e.detail ORDER BY e.id"):
            if deliv_n >= SUPPLY_CAP: break
            det = workplace._blob(raw_det); spid, ssid = det.get("settlement"), det.get("shop_sid")
            ready = state == "ready" or (det.get("kind") != "key_copy" and d_ord >= int(det.get("due_day") or 10**9))
            if spid in near_ids and ssid and ready and word.seat_of(conn, subj) == fort_id and (hc := _shop_helper(ssid)):
                _add_deliv(hc, spid, "supply_delivery", str(det.get("shop_title") or "the shop"), "commission")
    if d.weekday() in SUPPLY_WEEKDAYS and near_ids and deliv_n < SUPPLY_CAP:
        tcands, hid = [], estate.hamlet_of_fort(conn, fort_id)
        if hid and hid in topo["places"]:
            hn = topo["places"][hid]["name"]
            tcands.extend((c, hid, hn) for c, r in _q(conn, "MATCH (:LocationNode {id: $h})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id", {"h": hid}) if {"Hamlet Elder", "Bailiff", "Miller"} & set(r or ()))
        if (mid := ((fort["blob"].get("setting") or {}).get("estate_mill") or {}).get("mill_id")):
            tcands.extend((w["id"], hid or mid, topo["places"].get(hid, {}).get("name", fname)) for w in workplace.workers_or_located(conn, mid) if "Miller" in (w.get("roles") or ()) and not any(c == w["id"] for c, _, _ in tcands))
        if isinstance(mv := estate.manor_village(fort), dict) and (mvid := mv.get("village_id")) in topo["places"]:
            heads = [r[0] for r in _q(conn, "MATCH (c:Character)-[:HEADS]->(:LocationNode {id: $v}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"v": mvid})] or [r[0] for r in _q(conn, "MATCH (:LocationNode {id: $v})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND 'Reeve' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"v": mvid})]
            tcands.extend((c, mvid, topo["places"][mvid]["name"]) for c in heads)
        if tcands:
            et = _eligible(conn, [c for c, _, _ in tcands], d, d_ord, ages.ADULT_AGE, rest_mode="work")
            for _hk, cid, hp, pn in sorted((_h(c, d_ord, "tithe"), c, hp, pn) for c, hp, pn in tcands if c in et):
                if not _add_deliv(cid, hp, "manor_tithe", pn, "manor_tithe"): break
        if deliv_n < SUPPLY_CAP:
            shops = [(_h(sid, d_ord, "sup_shop"), sid, str(sn or sub), pid) for _d, pid in near if topo["places"][pid]["type"] in ("Settlement", "Village") for sid, sn, rb in _q(conn, "MATCH (:LocationNode {id: $p})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' RETURN b.id, b.name, b.blob ORDER BY b.id", {"p": pid}) if (sub := str(workplace._blob(rb).get("charter_subcategory") or sn or "")) in SUPPLY_SUBCATS]
            for _hk, sid, sn, pid in sorted(shops):
                if deliv_n >= SUPPLY_CAP: break
                if (hc := _shop_helper(sid)): _add_deliv(hc, pid, "supply_delivery", sn, "wares")
    return recs

def _fort_day(conn, fort_id, d):
    _sync_conn(conn)
    key = (fort_id, d.toordinal())
    if (got := _DAY.get(key)) is None:
        if len(_DAY) > 64: _DAY.clear(); _CID_IDX.clear()
        got = _DAY[key] = _build_fort_day(conn, fort_id, d)
        idx = _CID_IDX.setdefault(key[1], {})
        for r in got: idx.setdefault(r["cid"], []).append(r)
    return got

def _dyn_blocked(conn, cids, d, d_ord, minute):
    _sync_conn(conn)
    ids = sorted({c for c in cids if c})
    if not ids: return frozenset()
    key = (d_ord, minute, tuple(ids))
    if _BLOCK_MEMO["key"] == key: return _BLOCK_MEMO["ids"]
    bad = set()
    try:
        import tick_engine; from db import journey_runtime, render_day, shire_session, town_rites
        bad |= set(journey_runtime.travelling_cids(tick_engine._load_journeys(hydrate=False))) | set(render_day.away_cids(conn)) | set(shire_session.away_cids(conn)) | set(town_rites.active_cast(conn, d, minute))
    except Exception: pass
    for cid, dead, roles, gaol, outl in _q(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, coalesce(c.is_dead, false), c.roles, coalesce(c.gaoled_until_day, 0), coalesce(c.outlawed, false)", {"ids": ids}):
        if dead or "Visiting" in (roles or ()) or int(gaol or 0) > d_ord or bool(outl): bad.add(cid)
    res = frozenset(bad | holy_day.confined_among(conn, [c for c in ids if c not in bad])); _BLOCK_MEMO.update(key=key, ids=res); return res

def _forts_for(conn, place_id, _d=0):
    if not place_id or _d > 4: return []
    topo = _topo(conn)
    if place_id in topo["forts"]: return [place_id]
    if place_id in topo["places"]: return list(topo["near_forts"].get(place_id) or ())
    if place_id in _PARENT:
        par = _PARENT[place_id]
        return _forts_for(conn, par, _d + 1) if par else []
    r = _q(conn, "MATCH (l:LocationNode {id: $b}) OPTIONAL MATCH (p:LocationNode)-[:CONTAINS]->(l) RETURN l.type, p.id ORDER BY p.id LIMIT 1", {"b": place_id})
    if not r:
        return []
    ltype, par = r[0][0], r[0][1]
    if ltype in _TOPO_PLACE_TYPES:
        topo = _topo(conn, force=True)
        if place_id in topo["forts"]: return [place_id]
        if place_id in topo["places"]: return list(topo["near_forts"].get(place_id) or ())
    if len(_PARENT) >= 16384: _PARENT.clear()
    _PARENT[place_id] = par
    return _forts_for(conn, par, _d + 1) if par else []

def _pub(r): return {k: r[k] for k in ("cid", "kind", "dest_id", "dest_room_id", "dest_name", "rel_name", "rel_label", "keep_name")}
def _active(conn, fids, d, minute):
    cand = [r for fid in fids for r in _fort_day(conn, fid, d) if r["start"] <= minute < r["end"]]
    return [r for r in cand if r["cid"] not in _dyn_blocked(conn, [x["cid"] for x in cand], d, d.toordinal(), minute)] if cand else []
def away_cids(conn, place_id, d, hour_f):
    if not (d := _as_date(d)) or not place_id or not (8.0 <= float(hour_f) <= 17.5): return set()
    return {r["cid"] for r in _active(conn, _forts_for(conn, place_id), d, _min_of(hour_f)) if r["home_place_id"] == place_id}
def visitors_at(conn, place_id, d, hour_f):
    if not (d := _as_date(d)) or not place_id or not (8.0 <= float(hour_f) <= 17.5): return []
    return [_pub(r) for r in _active(conn, _forts_for(conn, place_id), d, _min_of(hour_f)) if place_id in (r["dest_id"], r["dest_struct_id"])]
def _rec_for(conn, cid, d, hour_f, place_id=None):
    if not (d := _as_date(d)) or not cid or not (8.0 <= float(hour_f) <= 17.5): return None
    _sync_conn(conn)
    d_ord, minute = d.toordinal(), _min_of(hour_f)
    if (recs := (_CID_IDX.get(d_ord) or {}).get(cid)) is None:
        pid = place_id or (_q(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid}) or [[None]])[0][0]
        for fid in (_forts_for(conn, pid) if pid else ()): _fort_day(conn, fid, d)
        recs = (_CID_IDX.get(d_ord) or {}).get(cid) or ()
    hit = [r for r in recs if r["start"] <= minute < r["end"]]
    return None if (not hit or cid in _dyn_blocked(conn, [cid], d, d_ord, minute)) else hit[0]
def visit_for(conn, cid, d, hour_f, place_id=None): return _pub(r) if (r := _rec_for(conn, cid, d, hour_f, place_id=place_id)) else None
reason_for = visit_for
def activity_label(v):
    k, keep = v["kind"], v["keep_name"]
    return (f"Visiting {v['rel_name'] or 'kin'} at {keep}" if k == "kin_visit" else f"Fetching provisions for {keep}" if k == "provisioning" else
            f"Bringing manor tallies to {keep}" if k == "manor_tithe" else f"Delivering {'an order' if v.get('rel_label') == 'commission' else 'wares'} to {keep}")
def schedule_for(conn, cid, d, hour_f, place_id=None):
    if not (r := _rec_for(conn, cid, d, hour_f, place_id=place_id)): return None
    return {"activity": activity_label(r), "node": r["dest_node"], **({"outdoor": True} if r["dest_node"].get("type") == "Fortification" else {})}

def _live_locs(locs):
    if locs is not None: return locs
    try: import mainref; return getattr(mainref.live_main(), "character_locations", None)
    except Exception: return None
def _place_one(conn, r, locs, now_abs, held, parley=()):
    from db import door_locks, idle_engine as ie
    cid, target, meta = r["cid"], r["dest_room_id"] or r["dest_id"], {"place": r["dest_id"], "room": r["dest_room_id"] or r["dest_id"], "fort": r["fort_id"], "day": now_abs // 1440, "end": r["end"]}
    if locs.get(cid) == target: _PLACED[cid] = meta; return False
    if cid in held or cid in parley or outings._in_lords_talk(cid) or (target != r["dest_id"] and (door_locks.sealed_against(conn, cid, target, now_abs, locs) or sum(1 for v in locs.values() if v == target) >= 20)): return False
    res = ie.send_to(conn, r["dest_id"], cid, outings._names(conn, [cid]).get(cid, ""), target, r["dest_name"], locs, now_abs, why="keep_errand_in")
    if res in ("placed", "walk", "already"): _PLACED[cid] = meta; return res == "placed"
    return False
def seed_visitors(conn, place_id, d, hour_f, locations=None, parley_members=()):
    locs, d = _live_locs(locations), _as_date(d)
    if locs is None or not d or not place_id or not (8.0 <= float(hour_f) <= 17.5): return 0
    minute = _min_of(hour_f); now_abs, held = d.toordinal() * 1440 + minute, outings._feet_held()
    return sum(1 for r in _active(conn, _forts_for(conn, place_id), d, minute) if place_id in (r["dest_id"], r["dest_struct_id"]) and _place_one(conn, r, locs, now_abs, held, parley_members or ()))
def _sweep_placed(conn, locs, now_abs, held, *, place_id=None, active_in=(), d_ord=None, minute=None):
    from db import dungeon, idle_engine as ie
    out = []
    for cid, rec in sorted(_PLACED.items()):
        if place_id is not None and (rec["place"] != place_id or cid in active_in): continue
        if place_id is None and rec.get("day") == d_ord and minute < int(rec.get("end") or 0): continue
        if dungeon.edge_of(conn, cid) or locs.get(cid) != rec["room"]: _PLACED.pop(cid, None); continue
        if cid not in held and not outings._in_lords_talk(cid):
            ie.send_to(conn, rec["place"], cid, outings._names(conn, [cid]).get(cid, ""), None, "", locs, now_abs, why="keep_errand_home")
            out.append(cid)
            if not locs.get(cid): _PLACED.pop(cid, None)
    return out
def _tick_place(conn, place_id, d, hour_f, is_fort, locations=None):
    _sync_conn(conn)
    done, locs, d = {"in": [], "out": []}, _live_locs(locations), _as_date(d)
    if locs is None or not d or not place_id or (not _PLACED and not (8.0 <= float(hour_f) <= 17.5)): return done
    minute = _min_of(hour_f); now_abs, held = d.toordinal() * 1440 + minute, outings._feet_held()
    recs = _active(conn, [place_id] if is_fort else _forts_for(conn, place_id), d, minute) if (8.0 <= float(hour_f) <= 17.5) else []
    from db import door_locks, idle_engine as ie
    for r in recs:
        cid, cur = r["cid"], locs.get(r["cid"])
        at_home = outings._under_fort(conn, cur, place_id) if is_fort else (bool(cur) and cur != r["dest_room_id"] and not outings._under_fort(conn, cur, r["fort_id"]))
        if r["home_place_id"] == place_id and at_home and cid not in held and not outings._in_lords_talk(cid) and not door_locks.sealed_against(conn, cid, cur, now_abs, locs):
            if ie.send_to(conn, place_id, cid, outings._names(conn, [cid]).get(cid, ""), None, "", locs, now_abs, why="keep_errand_out") in ("walk", "placed"): done["out"].append(cid)
        elif r["dest_id"] == place_id and _place_one(conn, r, locs, now_abs, held): done["in"].append(cid)
    done["out"].extend(_sweep_placed(conn, locs, now_abs, held, place_id=place_id, active_in={r["cid"] for r in recs if r["dest_id"] == place_id}))
    return done
def castle_tick(conn, fort_id, d, hour_f, locations=None): return _tick_place(conn, fort_id, d, hour_f, True, locations)
def town_tick(conn, sett_id, d, hour_f, locations=None): return _tick_place(conn, sett_id, d, hour_f, False, locations)
def on_tick(conn, d, hour_f, locations=None):
    _sync_conn(conn)
    locs, d = _live_locs(locations), _as_date(d)
    if locs is None or not d: return
    if _PLACED or (8.0 <= float(hour_f) <= 17.5):
        for fort in outings._forts_in_play(conn, locs): castle_tick(conn, fort, d, hour_f, locations=locs)
    if _PLACED:
        minute = _min_of(hour_f); d_ord = d.toordinal()
        _sweep_placed(conn, locs, d_ord * 1440 + minute, outings._feet_held(), d_ord=d_ord, minute=minute)
