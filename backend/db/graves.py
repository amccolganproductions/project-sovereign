"""graves.py — Keep Crypts (z=-1), Churchyard Graves, Raised Bier, Funeral Processions & Sextons (OI-1094, OI-2136).
Additive-only: never mutates footprint/visual_buildings/visual_roads; writes all STRING cols non-NULL.
"""
import datetime, json, math, random, zlib
from db import bodies, clergy_gen, confession, guests, location_chain, pilgrimage_vows, religion, religion_catalog, religion_mechanics as rm, workplace as wp
ACT_FUNERAL_PROCESSION, SEXTON_ROLE, PRAY_PIETY, PRAY_STRESS, PROCESSION_PRE_MIN, PROCESSION_POST_MIN = "In the funeral procession", "Sexton", 1, -4, 30, 30
_CHURCH_SUBCATS = frozenset({"Church", "Cathedral", "Chapel", "Monastery"})
_EPITAPH_CAUSE = {"old_age": "of old age", "illness": "of sickness", "childbirth": "in childbirth", "war": "in war", "road": "on the road", "wounds": "of wounds", "duel": "in single combat"}
_rows, _one, _blob, _crc = bodies._rows, bodies._one, wp._blob, lambda k: zlib.crc32(str(k).encode("utf-8")) & 0xFFFFFFFF

def _is_church(name: str, blob: dict) -> bool:
    sub, low = str(blob.get("charter_subcategory") or blob.get("kind") or ""), (name or "").lower()
    return sub in _CHURCH_SUBCATS or ("keep" not in low and any(k in low for k in ("church", "cathedral", "chapel", "abbey", "monastery")))

def _is_keep(name: str, blob: dict) -> bool:
    return str(blob.get("charter_subcategory") or blob.get("kind") or "").lower() in ("keep", "castle") or "keep" in (name or "").lower()

def _structs_of(conn, nid: str):
    return [(str(s), sn, float(lx or 0.0), float(ly or 0.0), _blob(bs)) for s, sn, lx, ly, bs in _rows(
        conn, "MATCH (p:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, ''), coalesce(s.local_x, 0.0), coalesce(s.local_y, 0.0), coalesce(s.blob, '') ORDER BY s.id", {"id": str(nid)})]

def _poly_bounds(poly_s: str, lx: float, ly: float):
    try:
        if pts := (json.loads(poly_s) or [[]])[0]: return min(float(p[0]) for p in pts), min(float(p[1]) for p in pts), max(float(p[0]) for p in pts), max(float(p[1]) for p in pts)
    except Exception: pass
    return lx - 2.0, ly - 2.0, lx + 2.0, ly + 2.0

def crypt_room_of(conn, fort_id: str) -> str | None:
    """Return the `Room` id of the keep's `z=-1` Family Crypt under `fort_id` (Fortification or Keep), or None."""
    if not conn or not fort_id: return None
    for pat in ("(f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE s.type = 'Structure' AND r.type = 'Room'", "(s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room'"):
        for rid, rname, z, bs in _rows(conn, f"MATCH {pat} RETURN r.id, coalesce(r.name, ''), coalesce(r.z_level, 0), coalesce(r.blob, '') ORDER BY r.id", {"id": str(fort_id)}):
            rb = _blob(bs)
            if rb.get("room_role") == "crypt" or rb.get("plan_key") == "crypt" or (int(z or 0) == -1 and "crypt" in rname.lower()): return str(rid)
    return None

def sexton_of(conn, place_or_struct_id: str) -> str | None:
    """Return living Sexton character id working at `place_or_struct_id` (or its church/chapel), or None."""
    if not conn or not place_or_struct_id or not wp.has_table(conn): return None
    nid = str(place_or_struct_id)
    for tid in [nid] + [s for s, sn, _lx, _ly, sb in _structs_of(conn, nid) if _is_church(sn, sb) or _is_keep(sn, sb)]:
        for w in wp.workers_at(conn, tid):
            if w.get("role") == SEXTON_ROLE or SEXTON_ROLE in (w.get("roles") or []): return str(w["id"])
    return None

def _ensure_crypt_for_keep(conn, keep_id: str):
    if have := crypt_room_of(conn, keep_id): return have, False
    rooms = _rows(conn, "MATCH (s:LocationNode {id: $sid})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, coalesce(r.name, ''), coalesce(r.z_level, 0), coalesce(r.local_x, 0.0), coalesce(r.local_y, 0.0), coalesce(r.polygon, ''), coalesce(r.blob, ''), coalesce(r.x, 0.0), coalesce(r.y, 0.0), coalesce(r.elevation, 0.0) ORDER BY r.id", {"sid": str(keep_id)})
    if not rooms: return None, False
    crypt_id = f"loc_crypt_{_crc(keep_id):08x}"
    if _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": crypt_id}): return crypt_id, False
    anc = min(rooms, key=lambda r: (0 if (int(r[2] or 0) == -1 and _blob(r[6]).get("plan_key") == "undercroft") else 1 if (int(r[2] or 0) == -1 and _blob(r[6]).get("plan_key") == "stairs_-1") else 2 if (int(r[2] or 0) == -1 and _blob(r[6]).get("room_role") == "undercroft") else 3 if (int(r[2] or 0) == -1 and _blob(r[6]).get("room_role") == "stairs") else 4 if int(r[2] or 0) == -1 else 5 if _blob(r[6]).get("room_role") == "stairs" else 6, r[0]))
    ab = _poly_bounds(anc[5], float(anc[3]), float(anc[4]))
    z1 = [_poly_bounds(r[5], float(r[3]), float(r[4])) for r in rooms if int(r[2] or 0) == -1] or [ab]
    mnx, mny, mxx, mxy = min(b[0] for b in z1), min(b[1] for b in z1), max(b[2] for b in z1), max(b[3] for b in z1)
    acx, acy, cw, ch = (ab[0] + ab[2]) / 2.0, (ab[1] + ab[3]) / 2.0, 5.0, 5.5
    dist, (x1, y1, x2, y2), (dx, dy) = min(((abs(ab[1] - mny), (acx - cw / 2, mny - ch, acx + cw / 2, mny), (acx, mny)), (abs(ab[3] - mxy), (acx - cw / 2, mxy, acx + cw / 2, mxy + ch), (acx, mxy)), (abs(ab[0] - mnx), (mnx - cw, acy - ch / 2, mnx, acy + ch / 2), (mnx, acy)), (abs(ab[2] - mxx), (mxx, acy - ch / 2, mxx + cw, acy + ch / 2), (mxx, acy))), key=lambda t: t[0])
    cx, cy, dpath = (x1 + x2) / 2.0, (y1 + y2) / 2.0, (json.dumps([[round(dx, 3), round(dy, 3)]]) if dist <= 0.35 else "")
    nodes = [{"id": crypt_id, "name": "Family Crypt", "type": "Room", "x": anc[7], "y": anc[8], "elevation": anc[9], "local_x": cx, "local_y": cy, "width": 0.0, "height": 0.0, "z_level": -1, "polygon": json.dumps([[[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]]]), "blob": {"style": {"floor": "stone", "wall": "stone", "kind": "sacred"}, "room_role": "crypt", "plan_key": "crypt", "privacy": 1}}]
    edges = [{"type": "CONTAINS", "from": str(keep_id), "to": crypt_id}, {"type": "CONNECTS_TO", "from": str(anc[0]), "to": crypt_id, "locked": False, "lock_dc": 0, "path": dpath, "kind": "normal"}, {"type": "CONNECTS_TO", "from": crypt_id, "to": str(anc[0]), "locked": False, "lock_dc": 0, "path": dpath, "kind": "normal"}]
    for idx, (pname, px, py) in enumerate((("Stone Sarcophagus", cx - 1.25, cy), ("Stone Sarcophagus", cx + 1.25, cy), ("Candle Stand", cx - 1.9, cy - 1.8), ("Candle Stand", cx + 1.9, cy + 1.8))):
        apid = f"loc_crypt_ap_{_crc(f'{keep_id}|{idx}'):08x}"
        if not _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": apid}):
            nodes.append({"id": apid, "name": pname, "type": "AssetPoint", "x": anc[7], "y": anc[8], "elevation": anc[9], "local_x": px, "local_y": py, "width": 0.0, "height": 0.0, "z_level": -1, "polygon": "[]", "blob": {"yaw": 0.0}}); edges.append({"type": "CONTAINS", "from": crypt_id, "to": apid})
    from db.generate_on_demand import _insert_nodes_edges
    _insert_nodes_edges(conn, nodes, edges)
    return crypt_id, True

def _ensure_sexton_for_struct(conn, work_struct: str, anchor_loc: str):
    from db.placeholder_generator import FEMALE_NAMES, MALE_NAMES, PEASANT_SURNAMES, generate_dob, insert_placeholder_char
    wp.ensure_schema(conn)
    for w in wp.workers_at(conn, work_struct):
        if w.get("role") == SEXTON_ROLE or SEXTON_ROLE in (w.get("roles") or []): return str(w["id"]), False
    have, free_cid = clergy_gen._find(conn, "sexton", work_struct, SEXTON_ROLE)
    if have: wp.set_workplace(conn, have, work_struct, role=SEXTON_ROLE); return have, False
    if not free_cid: return None, False
    county = clergy_gen._county_above(conn, work_struct)
    faith = religion_catalog.resolve_id(religion.county_faith(conn, county)) if county else "rel_catholic"
    rng = random.Random(_crc(f"sexton_rng|{work_struct}"))
    gender = "Male" if rng.random() < 0.78 else "Female"
    name = f"{clergy_gen.draw_first_name(rng, MALE_NAMES if gender == 'Male' else FEMALE_NAMES, clergy_gen.taken_first_names(conn, county, free_cid))} {rng.choice(PEASANT_SURNAMES)}"
    insert_placeholder_char(conn, free_cid, name, generate_dob(rng.randint(36, 62), datetime.date.fromordinal(pilgrimage_vows._today_ord(conn))), gender, is_noble=False, roles=["Resident", SEXTON_ROLE], piety=62, religion_id=faith)
    religion.follow(conn, free_cid, faith)
    clergy_gen._locate(conn, free_cid, anchor_loc or work_struct, workplace_id=work_struct, work_role=SEXTON_ROLE)
    return free_cid, True

def ensure_crypt_and_sexton(conn, fort_or_place_id: str) -> dict:
    """Additive-only retrofit for a Fortification, Settlement, Village, Keep, or Church/Chapel Structure."""
    out = {"crypt_id": None, "sexton_id": None, "created_crypt": False, "created_sexton": False}
    nid = str(fort_or_place_id or "")
    node = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, ''), coalesce(l.name, ''), coalesce(l.blob, '')", {"id": nid}) if (conn and nid) else None
    if not node: return out
    ltype, lname, lblob = node[0], node[1], _blob(node[2])
    keep_id, church_id = (nid if _is_keep(lname, lblob) else None, nid if _is_church(lname, lblob) else None) if ltype == "Structure" else (None, None)
    if ltype in ("Fortification", "Settlement", "Village"):
        for sid, sn, _lx, _ly, sb in _structs_of(conn, nid):
            if ltype == "Fortification" and not keep_id and _is_keep(sn, sb): keep_id = sid
            if not church_id and _is_church(sn, sb): church_id = sid
    if keep_id: out["crypt_id"], out["created_crypt"] = _ensure_crypt_for_keep(conn, keep_id)
    work_struct = church_id or (keep_id if out["crypt_id"] else None)
    if work_struct and _one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"s": work_struct}):
        out["sexton_id"], out["created_sexton"] = _ensure_sexton_for_struct(conn, work_struct, work_struct if church_id else nid)
    return out

def stage_funeral_bier(conn, cid: str, church_id: str, now_min: int) -> str | None:
    """Idempotently lay/move `cid` onto `LIES_IN {state: 'bier'}` in `church_id`'s Nave/Sanctuary."""
    if not conn or not cid or not church_id: return None
    bodies.configure(conn)
    nid = str(church_id)
    lr = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')", {"id": nid})
    if not lr: return None
    if lr[0] == "Room": room_id = nid
    elif lr[0] == "Structure":
        rows = _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, coalesce(r.name, ''), coalesce(r.z_level, 0), coalesce(r.blob, '') ORDER BY r.id", {"id": nid})
        room_id = next((str(r[0]) for w in ("grounds_chapel", "sanctuary", "chapel") for r in rows if _blob(r[3]).get("room_role") == w), None) or next((str(r[0]) for r in rows if int(r[2] or 0) == 0 and any(k in r[1].lower() for k in ("nave", "sanctuary", "prayer hall", "hof hall", "meeting hall", "chapel"))), str(rows[0][0]) if rows else None)
    else: room_id = str(rid) if (rid := bodies.chapel_room(conn, nid)) else None
    if not room_id: return None
    cur = _one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(loc:LocationNode) RETURN coalesce(r.state, ''), loc.id, coalesce(r.since_min, 0) ORDER BY loc.id LIMIT 1", {"c": str(cid)})
    if cur and cur[0] == "buried": return None
    if cur and cur[0] == "bier" and str(cur[1]) == room_id: return room_id
    since = int(cur[2]) if (cur and int(cur[2] or 0) > 0) else int(now_min or 0)
    conn.execute("MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) DELETE r", {"c": str(cid)})
    conn.execute("MATCH (c:Character {id: $c}), (loc:LocationNode {id: $loc}) CREATE (c)-[:LIES_IN {state: 'bier', since_min: $m, place: ''}]->(loc)", {"c": str(cid), "loc": room_id, "m": since})
    return room_id

def burial_target(conn, cid: str, cur_loc: str, is_noble: bool) -> tuple[str, str]:
    """Resolve `(target_node_id, place_str)` for `bodies.bury`."""
    if is_noble:
        fort = bodies._fort_of_room(conn, cur_loc) or bodies._county_fort_of_room(conn, cur_loc)
        return ((crypt_room_of(conn, fort) if fort else None) or cur_loc or ""), "crypt"
    place_id = location_chain.place_of_location(conn, str(cur_loc)) if cur_loc else None
    ptype = (pr[0] if (pr := _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')", {"id": str(place_id)})) else "") if place_id else ""
    if place_id and ptype in ("Settlement", "Village"):
        church = next(((s, lx, ly) for s, sn, lx, ly, sb in _structs_of(conn, str(place_id)) if _is_church(sn, sb)), None)
        if not church: return str(place_id), "churchyard"
        sid, bx, bz, plan = church[0], church[1], church[2], None
        try:
            from db import generate_on_demand as god, street_crowd as sc
            if lay := god.load_cached_layout(str(place_id)):
                plan = sc.plan_for(str(place_id), lay)
                if sid in plan.doors: fx, fz, nx, nz, tx, tz = plan.doors[sid]; bx, bz = fx - nx * 2.0 + tx * 4.5, fz - nz * 2.0 + tz * 4.5
        except Exception: plan = None
        h = _crc(f"grave|{place_id}|{cid}")
        for att in range(8):
            gx, gz = round(bx + (((h + att) % 5) - 2) * 1.6, 2), round(bz + ((((h >> 4) + att) % 4) + 1) * 2.1, 2)
            if plan is None or not plan.in_footprint(gx, gz, 0.4): return str(place_id), f"churchyard:{gx:.2f},{gz:.2f}"
        return str(place_id), f"churchyard:{bx + 3.0:.2f},{bz + 3.0:.2f}"
    if place_id and ptype == "Fortification": return str(bodies.chapel_room(conn, str(place_id)) or cur_loc or place_id), "churchyard"
    return (cur_loc or ""), "churchyard"

def _known_ids(conn, pid: str, cids: list[str]) -> set[str]:
    if not pid or not cids: return set()
    known, pid_s = {str(pid)}, str(pid)
    for pat in ("[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-", "[:WIDOW_OF]-"):
        try: known.update(r[0] for r in _rows(conn, f"MATCH (p:Character {{id: $p}})-{pat}(c:Character) WHERE c.id IN $ids RETURN DISTINCT c.id", {"p": pid_s, "ids": cids}))
        except Exception: pass
    try:
        from db import name_knowledge as nk, outfit_store as os_
        rel = "[:KNOWS_NAME]->" if os_.has_table(conn, "KNOWS_NAME") else "[:HAS_MET]-"
        got = {r[0] for r in _rows(conn, f"MATCH (p:Character {{id: $p}})-{rel}(c:Character) WHERE c.id IN $ids RETURN DISTINCT c.id", {"p": pid_s, "ids": cids})}
        known.update(got - ({s for (v, s) in nk._MASKS if v == pid_s} if (rel == "[:KNOWS_NAME]->" and nk._MASKS) else set()))
    except Exception: pass
    return known

def list_graves(conn, node_id, pid=None) -> list[dict]:
    """Read-only buried `LIES_IN` records at `node_id` with name-masked epitaphs."""
    from db.name_knowledge import stranger_descriptor
    if not conn or not node_id or not bodies._has_lies_in(conn): return []
    seeds, rids, church_only = ([str(node_id)] if isinstance(node_id, str) else [str(x) for x in node_id if x]), set(), set()
    rids.update(seeds)
    for sid in seeds:
        lt = lr[0] if (lr := _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.type, '')", {"id": sid})) else ""
        if lt == "Structure": rids.update(r[0] for r in _rows(conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id", {"id": sid}))
        elif lt == "Fortification" and (chap := bodies.chapel_room(conn, sid)): rids.add(str(chap)); church_only.add(str(chap))
    rows = _rows(conn, "MATCH (c:Character)-[r:LIES_IN]->(loc:LocationNode) WHERE loc.id IN $rids AND coalesce(r.state, '') = 'buried' RETURN c.id, coalesce(c.name, ''), c.dob, c.died_on, coalesce(c.death_cause, ''), coalesce(c.is_noble, false), c.roles, coalesce(c.gender, ''), coalesce(r.place, ''), coalesce(r.since_min, 0), loc.id ORDER BY r.since_min, c.id", {"rids": sorted(rids)})
    known, out, seen = (_known_ids(conn, str(pid), [r[0] for r in rows]) if (pid and rows) else None), [], set()
    for cid, cname, dob, died_on, cause, is_noble, roles, gender, raw_place, since_min, loc_id in rows:
        if not cid or cid in seen or (loc_id in church_only and not str(raw_place or "").startswith("churchyard")): continue
        seen.add(cid)
        died_d = died_on if hasattr(died_on, "year") else (datetime.date.fromordinal(int(since_min) // 1440) if int(since_min or 0) >= 1440 else None)
        age = (died_d.year - dob.year - ((died_d.month, died_d.day) < (dob.month, dob.day))) if (dob and died_d) else None
        shown = stranger_descriptor(list(roles or []), gender, age if age is not None else 35, is_noble=bool(is_noble)) if (known is not None and cid not in known) else (cname or "Someone")
        span, cphrase = (f" ({dob.year}–{died_d.year})" if (hasattr(dob, "year") and died_d) else (f" (d. {died_d.year})" if died_d else "")), _EPITAPH_CAUSE.get(str(cause or ""), "")
        rec = {"cid": str(cid), "name": shown, "born": dob.isoformat() if hasattr(dob, "isoformat") else "", "died": died_d.isoformat() if died_d else "", "cause": str(cause or "") if cphrase else "", "age": age, "place": "churchyard" if str(raw_place or "").startswith("churchyard") else (str(raw_place or "") or ("crypt" if is_noble else "churchyard")), "epitaph": f"Here lies {shown}{span}" + (f", {cphrase}." if cphrase else "."), "is_noble": bool(is_noble)}
        if str(raw_place or "").startswith("churchyard:"):
            try: xs, zs = str(raw_place)[11:].split(",", 1); x, z = float(xs), float(zs); (rec.update(x=x, z=z) if (math.isfinite(x) and math.isfinite(z)) else None)
            except Exception: pass
        out.append(rec)
    return out

def pray_at_grave(conn, pid: str, cid: str, now_min=None) -> dict:
    """Offer prayer at a buried grave: +1 piety / -4 stress, capped 1/day/grave; guest-safe, captive-gated."""
    fail = lambda msg: {"ok": False, "piety_delta": 0, "stress_delta": 0, "already": False, "line": msg}
    if not conn or not pid or not cid: return fail("No grave stands here.")
    day_ord = int(now_min) // 1440 if now_min is not None else pilgrimage_vows._today_ord(conn)
    if not bodies._is_alive(conn, pid): return fail("The dead cannot pray.")
    if guests._is_captive(conn, str(pid)) or confession._is_captive(conn, str(pid), day_ord): return fail("You are held in bonds and cannot tend the grave.")
    if not bodies._has_lies_in(conn) or not _one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(l:LocationNode) WHERE coalesce(r.state, '') = 'buried' RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(cid)}): return fail("There is no grave here for that soul.")
    rm.ensure_schema(conn)
    st = rm._religion_state(conn) or {}
    gp = st.get("grave_prayers") if isinstance(st.get("grave_prayers"), dict) and int((st.get("grave_prayers") or {}).get("day") or 0) == day_ord else {"day": day_ord, "done": []}
    key, done = f"{pid}|{cid}", list(gp.get("done") or [])
    if key in done: return {"ok": True, "piety_delta": 0, "stress_delta": 0, "already": True, "line": "You have already offered a prayer at this grave today."}
    prow = _one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.piety, 50), coalesce(c.stress, 0)", {"p": str(pid)})
    old_p, old_s = (int(prow[0]), int(prow[1])) if prow else (50, 0)
    new_p, new_s = religion.grant_piety(conn, str(pid), PRAY_PIETY, "grave_prayer"), max(0, old_s + PRAY_STRESS)
    conn.execute("MATCH (c:Character {id: $p}) SET c.stress = $s", {"p": str(pid), "s": new_s})
    done.append(key); st["grave_prayers"] = {"day": day_ord, "done": done[-64:]}; rm._save_religion_state(conn, st)
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, ''), c.roles, coalesce(c.gender, ''), coalesce(c.is_noble, false)", {"c": str(cid)})
    shown = (crow[0] or "the departed") if crow else "the departed"
    if crow and str(cid) not in _known_ids(conn, str(pid), [str(cid)]):
        from db.name_knowledge import stranger_descriptor; shown = stranger_descriptor(list(crow[1] or []), crow[2], 35, is_noble=bool(crow[3]))
    return {"ok": True, "piety_delta": (int(new_p) - old_p) if new_p is not None else 0, "stress_delta": new_s - old_s, "already": False, "line": f"You pause in quiet prayer beside the resting place of {shown}."}

def procession_cast(conn, settlement_id: str, now_abs: int) -> dict:
    """Active 30-min pre/post funeral procession cast (mourners + priest + sexton) in `settlement_id`, or {}."""
    if not conn or not settlement_id or int(now_abs or 0) < 1440: return {}
    sid, day, minute, hit = str(settlement_id), int(now_abs) // 1440, int(now_abs) % 1440, None
    try:
        from db import town_rites as tr
        for _rid, e in sorted((tr.load(conn).get("rites") or {}).items()):
            if not isinstance(e, dict) or e.get("kind") != "funeral" or e.get("state") != "planned" or str(e.get("town") or "") != sid or int(e.get("day") or 0) != day or not e.get("church"): continue
            cs, ce = int(e.get("hour") or 10) * 60, int(e.get("hour") or 10) * 60 + int(tr.RITE_MIN)
            if cs - PROCESSION_PRE_MIN <= minute < cs: hit = (str(e["church"]), str(e.get("deceased") or ""), "pre", (minute - (cs - PROCESSION_PRE_MIN)) / float(PROCESSION_PRE_MIN), list(e.get("cast") or []))
            elif ce <= minute < ce + PROCESSION_POST_MIN: hit = (str(e["church"]), str(e.get("deceased") or ""), "post", (minute - ce) / float(PROCESSION_POST_MIN), list(e.get("cast") or []))
            if hit: break
    except Exception: pass
    if not hit: return {}
    church_id, deceased, phase, progress, raw_cast = hit
    sexton = sexton_of(conn, church_id) or sexton_of(conn, sid) or ""
    priest = next((str(w["id"]) for w in wp.workers_at(conn, church_id) if w["id"] != sexton and w.get("role") != SEXTON_ROLE), "")
    leaders = [c for c in (priest, sexton) if c and bodies._is_alive(conn, c)]
    mourners = [str(c) for c in raw_cast if c and str(c) not in (priest, sexton, deceased) and bodies._is_alive(conn, str(c))]
    return {"church_id": church_id, "deceased": deceased, "phase": phase, "progress": round(progress, 4), "mourners": mourners, "priest": priest if priest in leaders else "", "sexton": sexton if sexton in leaders else "", "leaders": leaders, "members": list(dict.fromkeys(leaders + mourners)), "activity": ACT_FUNERAL_PROCESSION}
