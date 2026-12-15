"""wedding_ceremony.py - Live-Vow Weddings, Church Seating, Altar Objections & Annulment Petitions (OI-1090, OI-1093)."""
import datetime, json, zlib
from db import religion as _rel

EVENT_TYPE, EV_PREFIX, WED_HOUR, OPEN_MIN, AUTO_SETTLE_MIN, DELAY_DAYS = "wedding_ceremony", "evwed_", 11, 640, 735, 30
_CLERGY = frozenset({"Priest", "Chaplain", "Bishop", "Archbishop", "Archdeacon", "Deacon", "Protopresbyter", "Imam", "Qadi", "Rabbi", "Av Beth Din", "Godi", "Shaman", "Volkhv", "Priestess", "High Priestess", "Abbot", "Abbess", "Monk", "Nun", "Perfect", "Cleric", "Vicar", "Rector", "Parson", "Curate", "Canon"})
_NAVE_GOOD = ("nave", "sanctuary", "chapel", "prayer hall", "meeting hall", "abbey church", "chancel", "great hall", "shrine")
_NAVE_SKIP = ("narthex", "portico", "vestry", "sacristy", "chamber", "lodging", "cellar", "store", "porch")
_NO_EV = {"ok": False, "ev_id": "", "phase": "none", "reason": "No wedding ceremony found."}
_rows, _one = _rel._rows, _rel._one
pair_key = lambda a, b: f"{zlib.crc32('|'.join(sorted((str(a or ''), str(b or '')))).encode()) & 0xffffffff:08x}"
event_id = lambda g, b, d: f"{EV_PREFIX}{pair_key(g, b)}_{int(d)}"
_name = lambda c, cid: ((_one(c, "MATCH (x:Character {id: $c}) RETURN x.name", {"c": str(cid)}) or [""])[0] or "someone") if cid else "someone"
_alive = lambda c, cid: bool(cid) and bool(r := _one(c, "MATCH (x:Character {id: $c}) RETURN coalesce(x.is_dead, false)", {"c": str(cid)})) and not bool(r[0])
_pid = lambda c: str((_one(c, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1") or [""])[0] or "")
_edge = lambda c, a, rel, b: bool(_one(c, f"MATCH (a:Character {{id: $a}})-[:{rel}]-(b:Character {{id: $b}}) RETURN a.id ORDER BY a.id LIMIT 1", {"a": a, "b": b}))
_married = lambda c, a, b: bool(_one(c, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id ORDER BY a.id LIMIT 1", {"a": a, "b": b}))
_clock = lambda c: (((r[0].date() if hasattr(r[0], "date") else r[0]).toordinal(), int(r[1] if r[1] is not None else 480)) if ((r := _one(c, "MATCH (g:GameState) RETURN g.current_date, g.current_time")) and r[0] is not None) else (0, 480))
_now_abs = lambda c: (dm[0] * 1440 + dm[1]) if (dm := _clock(c))[0] else 0
_narr = lambda det, msg: det.setdefault("narrations", []).append(msg)
_save_ev = lambda conn, ev_id, det, st=None: conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d" + (", e.state = $s" if st is not None else ""), {"id": ev_id, "d": json.dumps(det), **({"s": str(st)} if st is not None else {})})
def _try(fn, default=None):
    try: return fn()
    except Exception: return default
def _jload(raw): return d if isinstance(d := _try(lambda: json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {}), {}), dict) else {}
def _captive(conn, cid, d_ord): return (bool(r := _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gaoled_until_day, 0)", {"c": str(cid)}) if cid else None) and int(r[0] or 0) > int(d_ord)) or bool(cid and _try(lambda: __import__("db.dungeon", fromlist=["held"]).held(conn, cid), False))

def nave_room_of(conn, struct_id):
    sid = str(struct_id or "")
    if not sid: return ""
    lt = (_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": sid}) or [""])[0]
    if lt == "Room": return sid
    hop, best = ("-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->" if lt == "Fortification" else "-[:CONTAINS]->"), []
    for rid, rname, rblob in _rows(conn, f"MATCH (:LocationNode {{id: $s}}){hop}(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, coalesce(r.name, ''), coalesce(r.blob, '') ORDER BY r.id", {"s": sid}):
        role, low = str(_jload(rblob).get("room_role") or "").lower(), str(rname or "").lower(); skip = any(w in low for w in _NAVE_SKIP)
        best.append((0 if role == "grounds_chapel" else (1 if role in ("sanctuary", "chapel") and not skip else (2 if any(w in low for w in _NAVE_GOOD) and not skip else (3 if not skip else 4))), str(rid)))
    return sorted(best)[0][1] if best else str(_try(lambda: __import__("move_engine").entrance_room_of(sid), "") or "")
def officiant_for_church(conn, church_id, town_id="", fort_id=""):
    pid, tid, fid = _pid(conn), str(town_id or ""), str(fort_id or "")
    if church_id:
        ws = [w for w in (_try(lambda: __import__("db.workplace", fromlist=["workers_or_located"]).workers_or_located(conn, church_id), ()) or ()) if w.get("id") and w["id"] != pid and _alive(conn, w["id"])]
        pick = sorted(w["id"] for w in ws if set(w.get("roles") or ()) & _CLERGY) or sorted(w["id"] for w in ws if "Sexton" not in (w.get("roles") or ()))
        if pick: return pick[0]
    if not tid and not fid and church_id and (par := _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $c}) RETURN p.id, p.type ORDER BY p.id LIMIT 1", {"c": church_id})):
        fid, tid = (str(par[0]), "") if par[1] == "Fortification" else ("", str(par[0]))
    if tid and (cg := _try(lambda: __import__("db.clergy_gen", fromlist=["bishop_of"]))):
        co = cg._county_above(conn, tid)
        for c in (cg.bishop_of(conn, tid), cg.church_head_of(conn, co) if co else None):
            if c and c != pid and _alive(conn, c): return c
    for hop in (("(l:LocationNode)<-[:CONTAINS]-", "(r:LocationNode)<-[:CONTAINS]-(:LocationNode)<-[:CONTAINS]-") if fid else ()):
        for cid, roles, cr in _rows(conn, f"MATCH (c:Character)-[:LOCATED_IN]->{hop}(f:LocationNode {{id: $f}}) WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles, coalesce(c.council_role, '') ORDER BY c.id", {"f": fid}):
            if cid != pid and (cr == "Chaplain" or (set(roles or ()) & _CLERGY)): return str(cid)
    return ""
def is_live_wedding(conn, groom, bride, day_ord):
    c_day, c_min = _clock(conn); pid = _pid(conn)
    if not groom or not bride or not pid or c_day != int(day_ord) or c_min >= AUTO_SETTLE_MIN: return False
    if str(_jload(_try(lambda: (_one(conn, "MATCH (g:GameState) RETURN coalesce(g.span_state, '')") or [""])[0], "")).get("state") or "").lower() in ("running", "active"): return False
    if pid in (groom, bride): return True
    def _in_scope():
        from db import justice_engine as je, kin, matchmaking as mm, render_ride, town_rites as tr, word
        if kin.close_kin(conn, pid) & {groom, bride}: return True
        if any(tr._live(e) and e.get("kind") == "wedding" and int(e.get("day") or 0) == int(day_ord) and set(e.get("principals") or ()) == {groom, bride} for e in (tr.load(conn).get("rites") or {}).values()): return True
        p_pl, g_pl, b_pl = mm._place_of(conn, pid), mm._place_of(conn, groom), mm._place_of(conn, bride)
        if p_pl and p_pl in (g_pl, b_pl): return True
        cos = {c for c in (render_ride.seat_county(conn, pid), je.county_of(conn, word.seat_of(conn, pid) or ""), je.county_of(conn, p_pl or "")) if c}
        return any((je.county_of(conn, pl) if pl else "") in cos for pl in (g_pl, b_pl))
    return bool(_try(_in_scope, False))

def find_objector(conn, groom, bride, attendees=None):
    pool = sorted({str(c) for c in (attendees or ()) if c and c not in (groom, bride) and _alive(conn, c)})
    if not pool: return None
    cands, jh = [], _try(lambda: __import__("db.jealousy_heat", fromlist=["heat"]))
    for cid in pool:
        if (lv := next((t for t in (groom, bride) if _edge(conn, cid, "IS_LOVER", t)), None)): cands.append((0, cid, "prior_bond", lv)); continue
        if jh and (jt := next((t for t in (groom, bride) if int(_try(lambda _t=t: (jh.heat(conn, cid, _t) or {}).get("heat", 0), 0) or 0) >= jh.CONFRONT_HEAT), None)): cands.append((1, cid, "prior_bond", jt)); continue
        if (rv := next((t for t in (groom, bride) if _edge(conn, cid, "IS_RIVAL", t)), None)): cands.append((2, cid, "enmity", rv)); continue
        for ch, oth in ((groom, bride), (bride, groom)):
            if _one(conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character {id: $k}) RETURN p.id ORDER BY p.id LIMIT 1", {"p": cid, "k": ch}):
                op = _one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": cid, "b": oth})
                if op and int(op[0] or 0) <= -25: cands.append((3, cid, "unwilling", oth)); break
    if not cands:
        ok, why = _try(lambda: __import__("db.religion_mechanics", fromlist=["can_marry"]).can_marry(conn, groom, bride, own_promise_ok=True), (True, ""))
        if not ok and any(w in str(why or "").lower() for w in ("kin", "blood")): cands.append((4, pool[0], "kinship", groom))
    if not cands: return None
    _, cid, reason, against = sorted(cands)[0]; return {"cid": cid, "name": _name(conn, cid), "reason": reason, "against": against}
def _load_ev(conn, ev_id): return (None, None) if not (r := _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.fort_id, e.room_id, e.room_name, e.abs_minute, e.state, e.detail", {"id": str(ev_id)}) if ev_id else None) else ({"id": r[0], "fort_id": r[1] or "", "room_id": r[2] or "", "room_name": r[3] or "", "abs_minute": int(r[4] or 0), "state": r[5] or ""}, _jload(r[6]))
def _sdict(ev_id, det, ok=True, reason=""): ns = list(det.get("narrations") or ()); return {"ok": ok, "reason": reason, "ev_id": ev_id, "phase": det.get("phase") or "scheduled", "awaiting_answer": bool(det.get("awaiting_answer")), "objector": det.get("objector"), "groom_id": det.get("groom_id") or "", "bride_id": det.get("bride_id") or "", "groom_name": det.get("groom_name") or "", "bride_name": det.get("bride_name") or "", "officiant_id": det.get("officiant_id") or "", "officiant_name": det.get("officiant_name") or "the priest", "room_id": det.get("room_id") or "", "room_name": det.get("room_name") or "Church Nave", "verdict": det.get("verdict") or "", "halt_mode": det.get("halt_mode") or "", "feast_ready": bool(det.get("feast_ready")), "narration": ns[-1] if ns else "", "narrations": ns}
def _find_at(conn, room_id, day_ord=None):
    for eid, rid, raw in _rows(conn, "MATCH (e:EventNode) WHERE e.type = $t AND e.state = 'scheduled' RETURN e.id, e.room_id, e.detail ORDER BY e.abs_minute, e.id", {"t": EVENT_TYPE}):
        det = _jload(raw)
        if day_ord is not None and int(det.get("day_ord") or 0) != int(day_ord) and det.get("phase") not in ("vows", "objection"): continue
        if not room_id or rid == room_id or (det.get("church_id") and _one(conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN r.id", {"c": det["church_id"], "r": room_id})): return eid, det
    return None, None
def stage_wedding(conn, groom, bride, day_ord, *, fort_id="", church_id="", room_id="", officiant_id="", attendees=None, town_rite_id="", matrilineal=False):
    _try(lambda: __import__("db.drama_engine", fromlist=["ensure_schema"]).ensure_schema(conn))
    ev_id = event_id(groom, bride, day_ord)
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}): return ev_id
    fid, ch_id, tid, rid, tr_id, att = str(fort_id or ""), str(church_id or ""), "", str(room_id or ""), str(town_rite_id or ""), set(attendees or ())
    def _venue():
        nonlocal fid, ch_id, tid, tr_id
        from db import holy_day, matchmaking as mm, town_rites as tr
        for r_id, e in (tr.load(conn).get("rites") or {}).items():
            if tr._live(e) and e.get("kind") == "wedding" and set(e.get("principals") or ()) == {groom, bride}:
                tr_id, ch_id, tid = tr_id or r_id, ch_id or str(e.get("church") or ""), tid or str(e.get("town") or ""); att.update(e.get("cast") or ()); break
        if not ch_id and not fid and not rid and (pl := mm._place_of(conn, groom) or mm._place_of(conn, bride) or ""):
            if (_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": pl}) or [""])[0] == "Fortification": fid = pl
            else: tid, ch_id = pl, str((holy_day.house_of(conn, pl, _rel.religion_of(conn, groom)[0] or "rel_catholic") or {}).get("id") or "")
    _try(_venue)
    _gloc = str((_one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": str(groom)}) or [""])[0] or "")
    rid, off_id = (rid or nave_room_of(conn, ch_id or fid) or ch_id or fid or _gloc), (str(officiant_id or "") or officiant_for_church(conn, ch_id, tid, fid))
    rname = str(((_one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')", {"id": rid}) or [""])[0] if rid else "") or "Church Nave")
    gname, bname, oname = _name(conn, groom), _name(conn, bride), (_name(conn, off_id) if off_id else "the priest")
    if off_id: att.add(off_id)
    det = {"groom_id": str(groom), "bride_id": str(bride), "groom_name": gname, "bride_name": bname, "officiant_id": off_id, "officiant_name": oname, "church_id": ch_id, "town_id": tid, "fort_id": fid, "room_id": rid, "room_name": rname, "day_ord": int(day_ord), "hour": WED_HOUR, "matrilineal": bool(matrilineal), "town_rite_id": tr_id, "phase": "scheduled", "awaiting_answer": False, "attendees": sorted(c for c in att if c), "objector": None, "objection_resolved": "", "player_vowed": False, "verdict": "", "halt_mode": "", "feast_ready": False, "narrations": []}
    conn.execute("CREATE (e:EventNode {id: $id, description: $dsc, type: $type, fort_id: $fort, room_id: $room, room_name: $rname, subject_id: $subj, target_id: $targ, thread_id: '', template_key: 'wedding_ceremony', state: 'scheduled', juiciness: 4, is_public: true, abs_minute: $abs, duration_min: 75, created_date: $day, rumor_t0: 0, detail: $detail})", {"id": ev_id, "dsc": f"Wedding of {gname} and {bname} in {rname}.", "type": EVENT_TYPE, "fort": fid, "room": rid, "rname": rname, "subj": str(groom), "targ": str(bride), "abs": int(day_ord) * 1440 + WED_HOUR * 60, "day": datetime.date.fromordinal(int(day_ord)), "detail": json.dumps(det)})
    return ev_id

def offer_for(conn, room_id, pid, now_min=None):
    now = _now_abs(conn) if now_min is None else int(now_min); d_ord, minute = divmod(now, 1440); ev_id, det = _find_at(conn, room_id, d_ord)
    if not ev_id: return None
    groom, bride, phase = det.get("groom_id") or "", det.get("bride_id") or "", det.get("phase") or "scheduled"; live = phase in ("vows", "objection")
    return None if ((pid and _captive(conn, pid, d_ord) and pid not in (groom, bride)) or (not live and not (OPEN_MIN <= minute < AUTO_SETTLE_MIN))) else {"ev_id": ev_id, "groom_id": groom, "bride_id": bride, "groom_name": det.get("groom_name") or "", "bride_name": det.get("bride_name") or "", "officiant_name": det.get("officiant_name") or "the priest", "hour": int(det.get("hour") or WED_HOUR), "can_convene": phase == "scheduled", "live": live, "room_name": det.get("room_name") or "Church Nave", "phase": phase, "room_id": det.get("room_id") or room_id}
def state(conn, ev_id=None, *, room_id=None, pid=None): ev, det = _load_ev(conn, ev_id) if ev_id else _find_at(conn, room_id); return _sdict(ev["id"] if isinstance(ev, dict) else ev, det) if ev else dict(_NO_EV)
def convene(conn, ev_id=None, *, pid=None, room_id=None, locations=None, now_min=None):
    now, pid = (_now_abs(conn) if now_min is None else int(now_min)), (pid or _pid(conn))
    ev_id = ev_id or _find_at(conn, room_id, now // 1440)[0]; ev, det = _load_ev(conn, ev_id)
    if not ev: return dict(_NO_EV)
    groom, bride = det["groom_id"], det["bride_id"]
    if pid and _captive(conn, pid, now // 1440) and pid not in (groom, bride): return _sdict(ev_id, det, ok=False, reason="A captive cannot attend the wedding.")
    rid, present = det.get("room_id") or room_id or "", set(det.get("attendees") or ())
    if isinstance(locations, dict) and rid:
        for c in (groom, bride, det.get("officiant_id") or "", *present):
            if c and _alive(conn, c) and not _captive(conn, c, now // 1440): locations[c] = rid
        present |= {c for c, r in locations.items() if r == rid}
    det["attendees"] = sorted(c for c in present if c)
    if det.get("phase") == "scheduled":
        det["phase"], det["objector"] = "vows", find_objector(conn, groom, bride, [c for c in det["attendees"] if c != det.get("officiant_id")])
        _narr(det, f"{det['officiant_name']} calls {det['groom_name']} and {det['bride_name']} before the altar in {det['room_name']}."); _save_ev(conn, ev_id, det)
    return _sdict(ev_id, det)
def proceed(conn, ev_id, *, pid=None, llm_verdict=None, objector_act=None, locations=None, now_min=None):
    ev, det = _load_ev(conn, ev_id); pid = pid or _pid(conn)
    if not ev: return dict(_NO_EV)
    if det.get("phase") == "scheduled": return convene(conn, ev_id, pid=pid, locations=locations, now_min=now_min)
    if det.get("phase") == "done": return _sdict(ev_id, det)
    if isinstance(objector_act, dict) and objector_act.get("reason") and not det.get("objection_resolved"):
        oc = str(objector_act.get("cid") or ""); det["objector"] = {"cid": oc, "name": _name(conn, oc) if oc else "a witness", "reason": str(objector_act["reason"]), "against": det["groom_id"]}
    if det.get("phase") != "vows": return _sdict(ev_id, det)
    if det.get("objector") and not det.get("objection_resolved"):
        det["phase"], det["awaiting_answer"] = "objection", True; obj = det["objector"]
        _narr(det, f"{obj['name']} steps forward before the altar and objects to the match ({str(obj['reason']).replace('_', ' ')})."); _save_ev(conn, ev_id, det); return _sdict(ev_id, det)
    if llm_verdict == "refuse_vows": return resolve_wedding(conn, ev_id, verdict="halted", mode="broken", reason="vows refused", actor_cid=det["groom_id"], now_min=now_min, locations=locations, pid=pid)
    if pid in (det["groom_id"], det["bride_id"]) and not det.get("player_vowed") and llm_verdict != "swear_vows":
        det["awaiting_answer"] = True; _narr(det, f"{det['officiant_name']} bids {det['groom_name']} and {det['bride_name']} speak their vows."); _save_ev(conn, ev_id, det); return _sdict(ev_id, det)
    return resolve_wedding(conn, ev_id, verdict="wed", now_min=now_min, locations=locations, pid=pid)
def answer(conn, ev_id, choice, *, pid=None, actor_cid=None, now_min=None, locations=None):
    ev, det = _load_ev(conn, ev_id); pid, ch = (pid or _pid(conn)), str(choice or "").strip().lower()
    actor = str(actor_cid or pid or "")
    if not ev: return dict(_NO_EV)
    if det.get("phase") == "done": return _sdict(ev_id, det)
    if ch in ("delay", "postpone"): return resolve_wedding(conn, ev_id, verdict="halted", mode="delayed", reason="postponed", actor_cid=actor, now_min=now_min, locations=locations, pid=pid)
    if det.get("phase") == "objection":
        if ch in ("overrule", "proceed", "wed", "dismiss"): det["objection_resolved"], det["phase"], det["awaiting_answer"] = "overruled", "vows", False; _narr(det, "The objection is set aside and the rite continues."); _save_ev(conn, ev_id, det); return _sdict(ev_id, det)
        if ch in ("halt", "break", "sustain", "cancel", "refuse"): obj = det.get("objector") or {}; return resolve_wedding(conn, ev_id, verdict="halted", mode="broken", reason=str(obj.get("reason") or "objection"), actor_cid=actor or str(obj.get("cid") or ""), now_min=now_min, locations=locations, pid=pid)
        return _sdict(ev_id, det, ok=False, reason=f"invalid objection choice: {choice}")
    if ch in ("swear", "swear_vows", "accept", "wed"): det["player_vowed"], det["awaiting_answer"] = True, False; _save_ev(conn, ev_id, det); return resolve_wedding(conn, ev_id, verdict="wed", now_min=now_min, locations=locations, pid=pid)
    if ch in ("refuse", "refuse_vows", "halt", "break"): return resolve_wedding(conn, ev_id, verdict="halted", mode="broken", reason="vows refused", actor_cid=actor, now_min=now_min, locations=locations, pid=pid)
    return _sdict(ev_id, det, ok=False, reason=f"invalid choice: {choice}")
def close(conn, ev_id, *, pid=None, now_min=None, locations=None): ev, det = _load_ev(conn, ev_id); return dict(_NO_EV) if not ev else (_sdict(ev_id, det) if (det.get("phase") == "done" or ev["state"] in ("resolved", "cancelled")) else resolve_wedding(conn, ev_id, verdict="wed", now_min=now_min, locations=locations, pid=pid))
def resolve_wedding(conn, ev_id, verdict="wed", *, mode="broken", reason="", actor_cid="", now_min=None, locations=None, pid=None, events=None, state=None):
    ev, det = _load_ev(conn, ev_id)
    if not ev: return dict(_NO_EV)
    if det.get("phase") == "done" or ev["state"] in ("resolved", "cancelled"): return _sdict(ev_id, det)
    groom, bride, d_ord = det["groom_id"], det["bride_id"], int(det.get("day_ord") or (ev["abs_minute"] // 1440))
    wed_date, minute, pid, matri = datetime.date.fromordinal(d_ord), (int(now_min) if now_min is not None else d_ord * 1440 + WED_HOUR * 60), (pid or _pid(conn)), bool(det.get("matrilineal"))
    wits, p_in = sorted(set(det.get("attendees") or ()) - {groom, bride}), bool(pid and (pid in (groom, bride) or (isinstance(locations, dict) and locations.get(pid) == det.get("room_id"))))
    from db import feasts, life_deeds, matchmaking as mm, religion_mechanics as rm
    if verdict == "wed":
        if not (_alive(conn, groom) and _alive(conn, bride)): det.update(phase="done", awaiting_answer=False, verdict="halted", halt_mode="cancelled"); _save_ev(conn, ev_id, det, "cancelled"); return _sdict(ev_id, det)
        if not _married(conn, groom, bride) and rm.wed(conn, groom, bride, wed_date, matrilineal=matri, deed=True):
            mm.finish_wedding_move(conn, groom, bride, wed_date, matri, events=events, state=state); feasts.on_wedding(conn, groom, bride, d_ord, matri, events)
        life_deeds.know(conn, life_deeds.wedding_id(groom, bride), wits + ([pid] if p_in else []), minute, via="saw", kind="wedding", allow=(pid,) if p_in else ())
        if det.get("town_rite_id") and p_in and isinstance(locations, dict): _try(lambda: (tr := __import__("db.town_rites", fromlist=["load"]), ent := (tr.load(conn).get("rites") or {}).get(det["town_rite_id"]), tr.attend(conn, pid, ent, minute, locations) if (ent and not ent.get("attended")) else None))
        det.update(phase="done", awaiting_answer=False, verdict="wed", halt_mode="", feast_ready=bool(feasts.ruling_house_of(conn, groom) or feasts.ruling_house_of(conn, bride)))
        _narr(det, f"{det['groom_name']} and {det['bride_name']} are wed before the congregation."); _save_ev(conn, ev_id, det, "resolved"); return _sdict(ev_id, det)
    if mode == "delayed": mm._reset_wed_day(conn, groom, bride, wed_date + datetime.timedelta(days=DELAY_DAYS)); _narr(det, f"The wedding of {det['groom_name']} and {det['bride_name']} is put off by {DELAY_DAYS} days.")
    else:
        if (did := rm.break_betrothal(conn, groom, bride, jilter=(actor_cid or groom), day=wed_date, deed=True)): life_deeds.know(conn, did, wits + ([pid] if p_in else []), minute, via="saw", kind="betrothal_broken", allow=(pid,) if p_in else ())
        _narr(det, f"The wedding of {det['groom_name']} and {det['bride_name']} is halted ({reason or 'objection sustained'}).")
    if det.get("town_rite_id"): _try(lambda: (tr := __import__("db.town_rites", fromlist=["load"]), st := tr.load(conn), (st["rites"][det["town_rite_id"]].__setitem__("day" if mode == "delayed" else "state", d_ord + DELAY_DAYS if mode == "delayed" else "cancelled"), tr.save(conn, st)) if det["town_rite_id"] in st["rites"] else None))
    det.update(phase="done", awaiting_answer=False, verdict="halted", halt_mode=mode, feast_ready=False); _save_ev(conn, ev_id, det, "resolved"); return _sdict(ev_id, det)
def auto_settle_due(conn, now_abs, *, events=None, state=None):
    now, settled = int(now_abs), 0
    for eid, abs_m, raw in _rows(conn, "MATCH (e:EventNode) WHERE e.type = $t AND e.state = 'scheduled' RETURN e.id, e.abs_minute, e.detail ORDER BY e.abs_minute, e.id", {"t": EVENT_TYPE}):
        det = _jload(raw); d_ord = int(det.get("day_ord") or (int(abs_m or 0) // 1440))
        if now >= d_ord * 1440 + (AUTO_SETTLE_MIN if det.get("phase") == "scheduled" else 18 * 60) and resolve_wedding(conn, eid, verdict="wed", now_min=d_ord * 1440 + AUTO_SETTLE_MIN, events=events, state=state).get("ok"): settled += 1
    return settled
def press_annulment_petition(conn, pid, spouse_cid, now_min=None, *, spend=True):
    from db import church_court as cc, church_session as cs, faith_policy, justice_engine as je, religion_mechanics as rm, word
    err = lambda why, cid="", sun=0: {"ok": False, "case_id": cid, "sitting_day": sun, "reason": why}
    if not pid or not spouse_cid or spouse_cid not in rm.spouses_of(conn, pid): return err("they are not wed")
    seat, loc = word.seat_of(conn, pid) or "", _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": pid})
    county = next((co for co in (je.county_of(conn, "", loc[0]) if loc else "", je.county_of(conn, "", seat) if seat else "") if co and cc.head_of(conn, co) and faith_policy.church_court_sits(conn, co)), "")
    if not county: return err("no church court sits in this county")
    for c in cc.church_docket(conn, county):
        d0 = c.get("detail_obj") or {}
        if d0.get("case_kind") == "annulment" and c.get("accused_id") == pid and d0.get("spouse_id") == spouse_cid: return err("an annulment petition already stands", c["id"], int(d0.get("church_summons_for") or 0))
    now = _now_abs(conn) if now_min is None else int(now_min); d_ord = now // 1440
    if spend:
        me, prow = (rm._char(conn, pid) or {}), _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": pid})
        if (int(prow[0]) if prow else 50) < rm.ANNUL_COST: return err("your standing with the church is too thin")
        if int(me.get("gold") or 0) < rm.ANNUL_GOLD: return err("your purse cannot carry it")
        _rel.grant_piety(conn, pid, -rm.ANNUL_COST, "petition_annul"); rm._pay_county(conn, pid, rm.ANNUL_GOLD, "petition_annul")
    sun = cs.next_sitting_day(conn, now, county)
    if sun == d_ord and now >= cc.sitting_minute(d_ord): sun = cs.next_sitting_day(conn, (d_ord + 1) * 1440, county)
    cid = je.mint_case(conn, f"annul_{pair_key(pid, spouse_cid)}_{d_ord}", "adultery", pid, accuser_id=pid, victim_id=spouse_cid, county_id=county, minted_minute=now, court="church", state="accused", detail={"case_kind": "annulment", "spouse_id": spouse_cid, "petitioner_id": pid, "fee_d": int(rm.ANNUL_GOLD)})
    if not cid: return err("could not open annulment case")
    cs.on_pressed(conn, cid, day=sun); return {"ok": True, "case_id": cid, "sitting_day": sun, "reason": ""}
