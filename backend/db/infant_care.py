"""Infant care authority: carrying, cradles, mood/soothing, nursery heal, visuals.

State lives in GameState.infant_state (STRING DEFAULT '') JSON:
  {"carry": {iid: {"carrier_id": cid, "since_day": d, "since_min": m}},
   "soothed": {iid: {"until_day": d, "until_min": m, "by": cid}}}
Zero new Character STRING columns (Kuzu Law 10).
"""
from __future__ import annotations

import json, re, threading, zlib
from typing import Optional
from db.bulk_reads import _rows
from db.memory_gen import _age_on

_LOCK = threading.RLock()
_CRADLE_RE = re.compile(r"cradle", re.I)
SOOTHE_MINUTES = 90
CARER_ROLES = frozenset({"wet_nurse", "wet-nurse", "wet nurse", "nursemaid"})
_ATTENDANTS = frozenset({"lady-in-waiting", "handmaid", "chambermaid"})
_NOBLE_PALETTES = (("#ede3cf", "#8f2d2b", "#f2ebd9"), ("#efe8d8", "#2f4c73", "#ede4d0"),
                   ("#e8dcc6", "#b88b32", "#f2ebd9"), ("#eee6d4", "#355c3c", "#ebe2cd"),
                   ("#ebe0cc", "#6b3450", "#f0e8d6"))
_COMMON_PALETTES = (("#cbbba0", "#7a4d35", "#d8cdb8"), ("#c4b59b", "#55687a", "#cfc3ac"),
                    ("#d4c8b2", "#646d54", "#dcd2bf"), ("#c8baa2", "#8a6d4b", "#d5cab4"))

def ensure_schema(conn) -> None:
    if conn is None or conn.__dict__.get("_sov_ddl_infant_care"):
        return
    for col in ("infant_state", "pending_namings"):
        try: conn.execute(f"ALTER TABLE GameState ADD {col} STRING DEFAULT ''")
        except Exception: pass
    conn.__dict__["_sov_ddl_infant_care"] = True

def _one(conn, q: str, p: Optional[dict] = None):
    r = _rows(conn, q, p or {})
    return r[0] if r else None

def _err(msg: str) -> dict:
    return {"ok": False, "error": msg}

def _load(conn) -> dict:
    if conn is None: return {"carry": {}, "soothed": {}}
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.infant_state")
        d = json.loads(row[0]) if (row and row[0]) else {}
        if isinstance(d, dict):
            return {"carry": dict(d.get("carry") or {}), "soothed": dict(d.get("soothed") or {})}
    except Exception: pass
    return {"carry": {}, "soothed": {}}

def _save(conn, st: dict) -> None:
    if conn is None: return
    payload = json.dumps({"carry": st.get("carry") or {}, "soothed": st.get("soothed") or {}})
    for attempt in (0, 1):
        try:
            if attempt: ensure_schema(conn)
            conn.execute("MATCH (g:GameState) SET g.infant_state = $s", {"s": payload})
            return
        except Exception as exc:
            if attempt: print(f"[infant_care] save skipped: {exc}")

def _live_locations() -> Optional[dict]:
    try:
        import move_engine
        return move_engine._get_locations()
    except Exception: return None

def _now_clock(conn) -> tuple[int, int, int, object]:
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if row and row[0]:
            d, m = row[0].toordinal(), int(row[1] or 0) % 1440
            return d, m, d * 1440 + m, row[0]
    except Exception: pass
    return 0, 0, 0, None

def _pose_touch(conn, release_cid: Optional[str] = None) -> None:
    try:
        from db import pose_book
        if release_cid: pose_book.release(conn, release_cid)
        pose_book._DIRTY["n"] += 1
    except Exception: pass

def _alive_age(conn, cid: str):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), c.dob", {"id": cid}) if (conn and cid) else None
    if not row or row[0]: return False, None
    _, _, _, today = _now_clock(conn)
    return True, (_age_on(row[1], today) if (row[1] and today) else None)

def mother_of(conn, infant_id: str) -> Optional[str]:
    if not conn or not infant_id: return None
    for q in ("MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
              "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(m:Character) WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1"):
        try:
            row = _one(conn, q, {"id": infant_id})
            if row and row[0]: return row[0]
        except Exception: continue
    return None

def is_carer_role(roles) -> bool:
    return any(str(r).strip().lower() in CARER_ROLES for r in (roles or ()))

def carrier_of(conn, infant_id: str) -> Optional[str]:
    if not infant_id: return None
    with _LOCK:
        rec = _load(conn)["carry"].get(infant_id)
        return rec.get("carrier_id") if isinstance(rec, dict) else None

def carried_by(conn, carrier_id: str) -> Optional[str]:
    if not carrier_id: return None
    with _LOCK:
        return next((iid for iid, r in sorted(_load(conn)["carry"].items())
                     if isinstance(r, dict) and r.get("carrier_id") == carrier_id), None)

def all_carried(conn) -> dict[str, str]:
    with _LOCK:
        return {iid: r["carrier_id"] for iid, r in _load(conn)["carry"].items()
                if isinstance(r, dict) and r.get("carrier_id")}

def sync_carried_location(conn, carrier_id: str, new_loc: Optional[str],
                          locations: Optional[dict] = None) -> Optional[str]:
    iid = carried_by(conn, carrier_id) if (carrier_id and new_loc) else None
    if iid:
        locs = locations if locations is not None else _live_locations()
        if isinstance(locs, dict): locs[iid] = new_loc
    return iid

def _assign_carry(conn, to_cid: str, infant_id: str, day: int, minute: int,
                  *, from_cid: Optional[str] = None, room_id: Optional[str] = None,
                  locs: Optional[dict] = None) -> dict:
    if not day and not minute: day, minute, _, _ = _now_clock(conn)
    with _LOCK:
        st = _load(conn)
        cur = st["carry"].get(infant_id)
        cur_cid = cur.get("carrier_id") if isinstance(cur, dict) else None
        if cur_cid == to_cid and from_cid is None:
            return {"ok": True, "already": True, "carrier_id": to_cid, "infant_id": infant_id, "station_id": None}
        if cur_cid and (not from_cid or cur_cid != from_cid):
            return _err("Someone else is holding the babe.")
        if any(oi != infant_id and isinstance(r, dict) and r.get("carrier_id") == to_cid for oi, r in st["carry"].items()):
            return _err("Arms are already full with another babe.")
        st["carry"][infant_id] = {"carrier_id": to_cid, "since_day": int(day), "since_min": int(minute)}
        _save(conn, st)
    _pose_touch(conn, release_cid=infant_id)
    if isinstance(locs, dict) and (locs.get(to_cid) or room_id):
        locs[infant_id] = locs.get(to_cid) or room_id
    out = {"ok": True, "carrier_id": to_cid, "infant_id": infant_id, "station_id": None}
    if from_cid is not None: out["from_cid"] = from_cid
    return out

def pick_up(conn, carrier_id: str, infant_id: str, room_id: Optional[str] = None,
            *, day: int = 0, minute: int = 0) -> dict:
    from db.ages import is_infant
    if not carrier_id or not infant_id or carrier_id == infant_id: return _err("Invalid carrier or infant.")
    i_ok, i_age = _alive_age(conn, infant_id)
    c_ok, c_age = _alive_age(conn, carrier_id)
    if not i_ok: return _err("The child is not here.")
    if not c_ok: return _err("Carrier cannot hold a babe.")
    if i_age is not None and not is_infant(i_age): return _err("That is no babe in arms.")
    if c_age is not None and is_infant(c_age): return _err("An infant cannot carry another.")
    locs = _live_locations()
    if room_id and isinstance(locs, dict) and locs.get(infant_id) and locs.get(infant_id) != room_id:
        return _err("The babe is not in this room.")
    return _assign_carry(conn, carrier_id, infant_id, day, minute, room_id=room_id, locs=locs)

def hand_over(conn, from_cid: str, to_cid: str, infant_id: str, *, day: int = 0, minute: int = 0) -> dict:
    from db.ages import is_infant
    if not to_cid or not infant_id or to_cid in (from_cid, infant_id):
        return _err("Cannot hand the babe to that person.")
    i_ok, i_age = _alive_age(conn, infant_id)
    if not i_ok: return _err("The child is not here.")
    if i_age is not None and not is_infant(i_age): return _err("That is no babe in arms.")
    t_ok, t_age = _alive_age(conn, to_cid)
    if not t_ok: return _err("Recipient is unavailable.")
    if t_age is not None and t_age < 12: return _err("A young child cannot hold a babe.")
    return _assign_carry(conn, to_cid, infant_id, day, minute, from_cid=from_cid or "", locs=_live_locations())

def _find_cradle_asset(conn, room_id: str, infant_id: str, now_min: int, station_id: Optional[str] = None):
    from db import pose_book, posture
    import act_engine
    assets = act_engine.affordances_for(conn, room_id).get("assets") or []
    if not assets: return None, None, assets
    held = {aid for aid, ps in pose_book.occupants(conn, room_id, now_min).items() if any(c != infant_id for c, _ in ps)}
    by_id = sorted(assets, key=lambda a: str(a.get("id")))
    want = pose_book.split_slot(station_id)[0] if station_id else None
    pick = next((a for a in by_id if want and a.get("id") == want and a.get("id") not in held
                 and a.get("rolled") is not True
                 and (_CRADLE_RE.search(a.get("name") or "") or posture.furniture_kind(a.get("name")) == "rest")), None)
    if pick is None:
        pick = next((a for a in by_id if _CRADLE_RE.search(a.get("name") or "") and a.get("id") not in held), None)
    if pick is None:
        srow = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"id": infant_id})
        if srow and srow[0] == room_id:
            pick = next((a for a in by_id if posture.furniture_kind(a.get("name")) == "rest"
                         and not _CRADLE_RE.search(a.get("name") or "") and a.get("rolled") is not True
                         and a.get("id") not in held), None)
    return pick, ((posture.slots_for(pick.get("name")) or [None])[0] if pick else None), by_id

def lay_down(conn, carrier_id: str, infant_id: str, room_id: Optional[str] = None,
             station_id: Optional[str] = None) -> dict:
    from db import pose_book
    locs = _live_locations()
    room = room_id or (locs.get(carrier_id) if isinstance(locs, dict) else None) or (locs.get(infant_id) if isinstance(locs, dict) else None)
    if not room: return _err("No room to lay the babe down in.")
    with _LOCK:
        st = _load(conn)
        rec = st["carry"].get(infant_id)
        if carrier_id and (not isinstance(rec, dict) or rec.get("carrier_id") != carrier_id):
            return _err("You are not holding that babe.")
        _, _, now_min, _ = _now_clock(conn)
        asset, slot, assets = _find_cradle_asset(conn, room, infant_id, now_min, station_id)
        if asset is None: return _err("There is no free cradle here to lay the babe in.")
        st["carry"].pop(infant_id, None)
        _save(conn, st)
    pose_book.claim(conn, infant_id, room, asset, "lie", now_min, minutes=240, slot=slot, src=pose_book.INFANT_SRC, assets=assets)
    if isinstance(locs, dict): locs[infant_id] = room
    _pose_touch(conn)
    return {"ok": True, "carrier_id": None, "infant_id": infant_id,
            "room_id": room, "station_id": f"{asset['id']}:{slot}" if slot else asset["id"]}

def eligible_carers_in_room(conn, infant_id: str, room_id: str, exclude_cid: str = "",
                            *, locations: Optional[dict] = None) -> list[dict]:
    if not conn or not room_id: return []
    locs = locations if isinstance(locations, dict) else (_live_locations() or {})
    cands = sorted(c for c, r in locs.items() if r == room_id and c not in (infant_id, exclude_cid))
    if not cands: return []
    busy, mom = set(all_carried(conn).values()), mother_of(conn, infant_id)
    parents = {r[0] for r in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) RETURN p.id", {"id": infant_id})}
    _, _, _, today = _now_clock(conn)
    try: prisoners = {r[0] for r in _rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->() WHERE c.id IN $ids RETURN c.id", {"ids": cands})}
    except Exception: prisoners = set()
    ranked = []
    for cid, name, dob, roles, dead in _rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.name, c.dob, c.roles, coalesce(c.is_dead, false) ORDER BY c.id",
            {"ids": cands}):
        if dead or cid in busy or cid in prisoners or (dob and today and (_age_on(dob, today) or 0) < 12): continue
        rlist = [str(r) for r in (roles or ())]
        rl = {r.strip().lower() for r in rlist}
        if rl & CARER_ROLES: prio, label = 0, ("Wet-Nurse" if any("wet" in r for r in rl) else "Nursemaid")
        elif cid == mom: prio, label = 1, "Mother"
        elif cid in parents: prio, label = 2, "Father"
        elif rl & _ATTENDANTS: prio, label = 3, next((r for r in rlist if r.strip().lower() in _ATTENDANTS), "Attendant")
        else: prio, label = 4, (rlist[0] if rlist else "Household")
        ranked.append((prio, cid, {"id": cid, "name": name or cid, "role": label}))
    return [x[2] for x in sorted(ranked, key=lambda x: (x[0], x[1]))]

def settle_carried(conn, carrier_id: str, reason: str = "",
                   *, locations: Optional[dict] = None, room_id: Optional[str] = None) -> Optional[dict]:
    iid = carried_by(conn, carrier_id)
    if not iid: return None
    locs = locations if isinstance(locations, dict) else (_live_locations() or {})
    cur_room = room_id or locs.get(carrier_id) or locs.get(iid)
    day, minute, _, _ = _now_clock(conn)
    if cur_room:
        carers = eligible_carers_in_room(conn, iid, cur_room, exclude_cid=carrier_id, locations=locs)
        if carers and hand_over(conn, carrier_id, carers[0]["id"], iid, day=day, minute=minute).get("ok"):
            locs[iid] = cur_room
            return {"infant_id": iid, "action": "handed", "to_cid": carers[0]["id"], "room_id": cur_room, "station_id": None, "reason": reason}
        res = lay_down(conn, carrier_id, iid, cur_room)
        if res.get("ok"):
            locs[iid] = cur_room
            return {"infant_id": iid, "action": "cradle", "to_cid": None, "room_id": cur_room, "station_id": res.get("station_id"), "reason": reason}
    srow = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"id": iid})
    sleep_room = srow[0] if srow else None
    if sleep_room:
        res = lay_down(conn, carrier_id, iid, sleep_room)
        if res.get("ok"):
            locs[iid] = sleep_room
            return {"infant_id": iid, "action": "sleeps_at", "to_cid": None, "room_id": sleep_room, "station_id": res.get("station_id"), "reason": reason}
    with _LOCK:
        st = _load(conn)
        st["carry"].pop(iid, None)
        _save(conn, st)
    if sleep_room: locs[iid] = sleep_room
    _pose_touch(conn)
    return {"infant_id": iid, "action": "sleeps_at" if sleep_room else "cleared",
            "to_cid": None, "room_id": sleep_room or cur_room, "station_id": None, "reason": reason}

def clear_infant_state(conn, infant_id: str) -> None:
    if not conn or not infant_id: return
    with _LOCK:
        st = _load(conn)
        if st["carry"].pop(infant_id, None) is not None or st["soothed"].pop(infant_id, None) is not None:
            _save(conn, st)
    _pose_touch(conn, release_cid=infant_id)

def infant_mood(conn, infant_id: str, day: int, minute: int) -> str:
    mod, soothed = int(minute or 0) % 1440, False
    if conn is not None:
        with _LOCK: srec = _load(conn)["soothed"].get(infant_id)
        if isinstance(srec, dict):
            soothed = (int(srec.get("until_day") or 0), int(srec.get("until_min") or 0)) > (int(day), mod)
    roll = (zlib.crc32(f"mood|{infant_id}|{int(day)}|{mod // 30}".encode()) & 0xFFFFFFFF) % 100
    if mod < 360 or mod >= 1200: return "sleeping" if (soothed or roll >= 12) else "fussing"
    if not soothed and roll < 15: return "fussing"
    return "sleeping" if ((zlib.crc32(f"nap|{infant_id}|{int(day)}|{mod // 90}".encode()) & 0xFFFFFFFF) % 100) < 45 else "awake"

def soothe_infant(conn, infant_id: str, actor_id: str, day: int, minute: int) -> dict:
    was_fussing = (infant_mood(conn, infant_id, day, minute) == "fussing")
    u_day, u_min = divmod(int(day) * 1440 + (int(minute or 0) % 1440) + SOOTHE_MINUTES, 1440)
    with _LOCK:
        st = _load(conn)
        st["soothed"][infant_id] = {"until_day": u_day, "until_min": u_min, "by": str(actor_id or "")}
        _save(conn, st)
    relief = 0
    if was_fussing and conn is not None and actor_id:
        try:
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)", {"id": actor_id})
            if row is not None:
                conn.execute("MATCH (c:Character {id: $id}) SET c.stress = $s", {"id": actor_id, "s": max(0, int(row[0]) - 3)})
                relief = 3
        except Exception: pass
    return {"ok": True, "was_fussing": was_fussing, "mood": infant_mood(conn, infant_id, day, minute), "stress_relief": relief}

def _lay_cradle(fit, rect, asset, outer, avoid, common):
    from db.room_catalog import cradle_positions
    spots = cradle_positions(rect, 1, outer=outer, avoid=avoid, fit=fit)
    return spots[0] if spots else None

def ensure_cradles_and_nursery(conn, fort_or_struct_id: str) -> dict:
    """Place missing Cradles (castles/towns/saves/births) & nurse Trundle Beds (OI-3722)."""
    empty = {"ok": False, "cradles_added": 0, "nurse_beds_added": 0, "infants": 0}
    if conn is None or not fort_or_struct_id: return empty
    from db import noble_lodging as nl, sleep_assign as sa
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type ORDER BY l.id LIMIT 1", {"id": fort_or_struct_id})
    if not row: return empty
    fort_id, struct_id = (nl._resolve_fort_and_keep(conn, fort_or_struct_id) if row[0] == "Fortification" else (None, fort_or_struct_id))
    if row[0] == "Structure":
        frow = _one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode {id: $id}) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id LIMIT 1", {"id": struct_id})
        fort_id = frow[0] if frow else None
    rooms = _rows(conn, "MATCH (:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"sid": struct_id}) if struct_id else []
    if not struct_id or not rooms: return {**empty, "ok": bool(struct_id)}
    room_ids = {r[0] for r in rooms}
    rm_meta = {r[0]: (r[1] or "", nl._parse_blob(r[2])) for r in rooms}
    nursery_rid = next((rid for rid, m in rm_meta.items() if nl._is_nursery_room(*m)), None)
    anchors = sorted({struct_id} | room_ids | ({fort_id} if fort_id else set()))
    c_map = {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $a AND coalesce(c.is_dead, false) = false RETURN DISTINCT c.id, c.roles ORDER BY c.id", {"a": anchors})}
    for cid_s, roles_s in _rows(
        conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE r.id IN $rids AND coalesce(c.is_dead, false) = false RETURN DISTINCT c.id, c.roles ORDER BY c.id", {"rids": sorted(room_ids)}):
        c_map.setdefault(cid_s, roles_s)
    c_rows = sorted(c_map.items())
    infants = sorted(sa._infants_among(conn, [r[0] for r in c_rows]))
    cradles_added = nurse_beds_added = 0
    if infants:
        beds = dict(_rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE c.id IN $ids RETURN c.id, r.id", {"ids": infants}))
        want_by_room: dict[str, int] = {}
        for iid in infants:
            rid = beds.get(iid) if beds.get(iid) in room_ids else nursery_rid
            if rid is None:
                mom = mother_of(conn, iid)
                mrow = _one(conn, "MATCH (m:Character {id: $m})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id ORDER BY r.id LIMIT 1", {"m": mom}) if mom else None
                rid = mrow[0] if (mrow and mrow[0] in room_ids) else None
            if rid: want_by_room[rid] = want_by_room.get(rid, 0) + 1
        for rid, want in sorted(want_by_room.items()):
            have = len(_rows(conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' AND a.name = 'Cradle' RETURN a.id", {"r": rid}))
            for _ in range(max(0, want - have)):
                if not nl._place_bed_in_room(conn, struct_id, fort_id, rid, "Cradle", extra_blob={"cradle_auto": True}, lay=_lay_cradle): break
                cradles_added += 1
    nurses = [cid for cid, roles in c_rows if is_carer_role(roles)]
    if nurses:
        n_beds = dict(_rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE c.id IN $ids RETURN c.id, r.id", {"ids": nurses}))
        for rid in sorted({r for r in n_beds.values() if r in room_ids and nl._is_nursery_room(*rm_meta[r])}):
            sleepers = [r[0] for r in _rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id", {"r": rid})]
            cap = sum(sa.BED_CAPACITY.get(nm, 0) for (nm,) in _rows(
                conn, "MATCH (:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' AND a.name IN $b RETURN a.name",
                {"r": rid, "b": sa.BED_ASSETS}))
            for _ in range(max(0, len([c for c in sleepers if c not in set(infants)]) - cap)):
                if not nl._place_bed_in_room(conn, struct_id, fort_id, rid, "Trundle Bed", extra_blob={"nurse_bed": True}): break
                nurse_beds_added += 1
    return {"ok": True, "cradles_added": cradles_added, "nurse_beds_added": nurse_beds_added, "infants": len(infants)}

def infant_visual_palette(infant_id: str, is_noble: bool, physique_json: str = "", gender: str = "") -> dict:
    p = physique_json if isinstance(physique_json, dict) else {}
    if not p and physique_json:
        try:
            d = json.loads(physique_json)
            p = d if isinstance(d, dict) else {}
        except (TypeError, ValueError): p = {}
    pal = _NOBLE_PALETTES if is_noble else _COMMON_PALETTES
    sw, band, bon = pal[(zlib.crc32(f"swaddle|{infant_id}".encode()) & 0xFFFFFFFF) % len(pal)]
    return {"complexion": str(p.get("complexion") or "fair"), "hair_colour": str(p.get("hair_colour") or "brown"),
            "swaddle_hex": sw, "band_hex": band, "bonnet_hex": bon}
