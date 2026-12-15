"""liege_homage.py — Cathedral coronation venues & 3-path liege homage (OI-2150, OI-2151)."""
import datetime, json
import swearing_prompts as sp

HOMAGE_DEADLINE_DAYS, HOMAGE_POSTPONE_DAYS, REFUSED_OPINION_COST = 60, 14, -15
HOMAGE_DELTAS = {"court_ride": (8, 5), "envoy": (3, 0), "letter": (-5, 0)}

def _jload(raw):
    if isinstance(raw, dict): return dict(raw)
    try: d = json.loads(raw or "{}"); return d if isinstance(d, dict) else {}
    except Exception: return {}

def _realm_counties(conn, ruler_cid, seat_fort=""):
    from db import clergy_gen, swearing as sw
    seen = set(r[0] for r in sw._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN DISTINCT t.id ORDER BY t.id", {"c": ruler_cid}) if r[0])
    frontier = sorted(seen)
    for _ in range(3):
        if not frontier: break
        frontier = [r[0] for r in sw._rows(conn, "MATCH (v:TitleNode)-[:DE_FACTO_VASSAL_OF]->(p:TitleNode) WHERE p.id IN $f AND coalesce(v.independent_since, 0) = 0 RETURN DISTINCT v.id ORDER BY v.id", {"f": frontier}) if r[0] and r[0] not in seen]
        seen.update(frontier)
    seat_co, cos = (clergy_gen._county_above(conn, seat_fort) if seat_fort else None), set()
    for lid, lt in (sw._rows(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) WHERE t.id IN $t RETURN DISTINCT l.id, l.type ORDER BY l.id", {"t": sorted(seen)}) if seen else ()):
        co = lid if lt == "County" else (clergy_gen._county_above(conn, lid) if lid else None)
        if co: cos.add(co)
    if seat_co: cos.discard(seat_co); return [seat_co] + sorted(cos)
    return sorted(cos)

def _nave_room(conn, struct_id):
    from db import swearing as sw
    rows = sw._rows(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"s": struct_id}) if struct_id else []
    sanct = nave = None
    for rid, rname, rblob in rows:
        role = str(_jload(rblob).get("room_role") or "").lower()
        if role == "grounds_chapel": return rid or "", rname or "Nave"
        if role == "sanctuary" and sanct is None: sanct = (rid or "", rname or "Sanctuary")
        if "nave" in str(rname or "").lower() and nave is None: nave = (rid or "", rname or "Nave")
    return sanct or nave or ((rows[0][0] or "", rows[0][1] or "Nave") if rows else ("", ""))
def matches_cathedral_room(conn, room_id, venue):
    """True when `room_id` is a worship room inside a cathedral coronation `venue`."""
    from db import swearing as sw
    if not room_id or not isinstance(venue, dict) or venue.get("kind") != "cathedral": return False
    if room_id == venue.get("room_id"): return True
    up = sw._one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $r}) WHERE s.type = 'Structure' RETURN s.id, s.blob ORDER BY s.id LIMIT 1", {"r": room_id})
    if not up: return False
    sid, settle = venue.get("structure_id") or venue.get("structure") or "", venue.get("settlement_id") or ""
    if sid and up[0] == sid: return True
    return bool(settle and _jload(up[1]).get("charter_subcategory") in ("Cathedral", "Church") and sw._one(conn, "MATCH (p:LocationNode {id: $p})-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN p.id", {"p": settle, "s": up[0]}))
def coronation_venue(conn, ruler_cid, seat_fort=""):
    """Resolve King/Emperor coronation venue: City Cathedral -> faith holy_sites great church -> Great Hall."""
    from db import clergy_gen, holy_sites, knights, religion, religion_catalog as rc, swearing as sw
    seat_fort = seat_fort or sw._seat_fort_of_ruler(conn, ruler_cid)
    faith = rc.resolve_id(religion.religion_of(conn, ruler_cid)[0] or (religion.fort_faith(conn, seat_fort) if seat_fort else "") or "rel_catholic")
    counties = _realm_counties(conn, ruler_cid, seat_fort)
    seat_co = counties[0] if counties else ""
    cleric = lambda c: c if (c and c != ruler_cid and sw._alive(conn, c) and not sw._is_captive(conn, c)) else ""
    mk = lambda k, rid, rn, stid, stn, sid, sn, co, bp, mat, holy=False: {"kind": k, "room_id": rid, "room_name": rn, "structure_id": stid, "structure_name": stn, "settlement_id": sid, "settlement_name": sn, "county_id": co, "fort_id": seat_fort, "bishop_cid": bp, "materialized": bool(mat), "holy_site": bool(holy)}
    if rc.church_forum(faith) and counties:
        for co in counties:
            town = clergy_gen._county_town(conn, co)
            if not town or town[2] != "City": continue
            sid, sname = town[0], town[1] or ""
            cat_lbl = f"{rc.building_name(faith, 'Cathedral')} of {sname}" if sname else rc.building_name(faith, "Cathedral")
            bp, cats = cleric(clergy_gen.bishop_of(conn, sid)), (clergy_gen._structures_of(conn, sid).get("Cathedral") or [])
            if cats:
                srow = sw._one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": cats[0]})
                st_nm, (rid, rname) = ((srow[0] if srow and srow[0] else "") or cat_lbl), _nave_room(conn, cats[0])
                return mk("cathedral", rid or cats[0], rname or st_nm, cats[0], st_nm, sid, sname, co, bp, rid)
            return mk("cathedral", sid, cat_lbl, "", cat_lbl, sid, sname, co, bp, False)
        co_set = set(counties)
        for loc, site in sorted((holy_sites.sites_of(conn) or {}).items()):
            if site.get("faith") != faith or site.get("rank") != holy_sites.GREAT or site.get("county") not in co_set: continue
            lrow = sw._one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type, l.name", {"i": loc})
            ltype, st_nm = (lrow[0] if lrow else "") or "", site.get("name") or (lrow[1] if lrow else "") or rc.building_name(faith, "Cathedral")
            town = clergy_gen._county_town(conn, site["county"])
            sid, tname, struct_id, rid, rname = (town[0], town[1] or "", "", "", "") if town else ("", "", "", "", "")
            if ltype == "Structure": struct_id, (rid, rname) = loc, _nave_room(conn, loc)
            elif ltype == "Settlement":
                sid, tname = loc, (lrow[1] if lrow and lrow[1] else tname)
                cands = (clergy_gen._structures_of(conn, sid).get("Cathedral") or []) + (clergy_gen._structures_of(conn, sid).get("Church") or [])
                if cands: struct_id, (rid, rname) = cands[0], _nave_room(conn, cands[0])
            bp = cleric((clergy_gen.bishop_of(conn, sid) if sid else None) or clergy_gen.church_head_of(conn, site["county"]))
            return mk("cathedral", rid or struct_id or loc, rname or st_nm, struct_id, st_nm, sid, tname, site["county"], bp, rid, True)
    hall_id, hall_name = sw._find_great_hall(conn, seat_fort)
    return mk("great_hall", hall_id, hall_name or "Great Hall", (knights.keep_of_fort(conn, seat_fort) or "") if seat_fort else "", "Keep", "", "", seat_co, "", hall_id)
def active_homage_for(conn, vassal_cid, liege_cid=None):
    """Return active homage_due record for vassal_cid (optionally filtered to liege_cid), else None."""
    from db import swearing as sw
    if not vassal_cid: return None
    for eid, target, fort, rid, rname, absm, st, raw in sw._rows(conn, "MATCH (e:EventNode) WHERE e.type = 'homage_due' AND e.subject_id = $v AND e.state IN ['open', 'scheduled', 'pending'] RETURN e.id, e.target_id, e.fort_id, e.room_id, e.room_name, e.abs_minute, e.state, e.detail ORDER BY e.abs_minute, e.id", {"v": str(vassal_cid)}):
        if liege_cid and target != liege_cid: continue
        return {"ev_id": eid, "vassal_cid": str(vassal_cid), "liege_cid": target or "", "fort_id": fort or "", "room_id": rid or "", "room_name": rname or "Great Hall", "abs_minute": int(absm or 0), "state": st or "open", "detail": _jload(raw)}
    return None
def _send_word(conn, fact, subjects, origin_id, kind, at_minute, deed_id="", bearer=None):
    try:
        from db import word
        kw = {"facts": [fact], "subjects": subjects, "origin_id": origin_id, "scope": word.HOUSEHOLD, "kind": kind, "at_minute": at_minute, **({"deed_id": deed_id} if deed_id else {}), **({"bearer": bearer} if bearer is not None else {})}
        word.send_word(conn, **kw)
    except Exception: pass
def open_homage_obligation(conn, vassal_cid, liege_cid, day_ord, ev_id=""):
    """Open a 60-day homage_due EventNode and dispatch a sealed liege summons letter."""
    from db import instrument_cover, swearing as sw, word
    if not vassal_cid or not liege_cid or vassal_cid == liege_cid or not sw._alive(conn, vassal_cid) or not sw._alive(conn, liege_cid): return {"ok": False, "reason": "no_liege"}
    if (cur := active_homage_for(conn, vassal_cid, liege_cid)):
        return {"ok": True, "ev_id": cur["ev_id"], "liege_cid": liege_cid, "due_day": int(cur["detail"].get("due_day") or (cur["abs_minute"] // 1440)), "already": True}
    d_ord = max(1, int(day_ord or sw._today_ord(conn)))
    due_day, l_fort, v_fort = d_ord + HOMAGE_DEADLINE_DAYS, sw._seat_fort_of_ruler(conn, liege_cid), sw._seat_fort_of_ruler(conn, vassal_cid)
    l_hall, l_hname = sw._find_great_hall(conn, l_fort)
    l_name, v_name = sw._name_of(conn, liege_cid) or "your liege", sw._name_of(conn, vassal_cid) or "your vassal"
    base = hom_id = f"hom_{vassal_cid}_{liege_cid}_{d_ord}"; seq = 1
    while sw._one(conn, "MATCH (e:EventNode {id: $i}) RETURN e.id", {"i": hom_id}): seq += 1; hom_id = f"{base}_{seq}"
    det = {"v": 1, "vassal_cid": vassal_cid, "liege_cid": liege_cid, "vassal_name": v_name, "liege_name": l_name, "opened_day": d_ord, "due_day": due_day, "source_ev_id": ev_id or "", "liege_fort": l_fort, "vassal_fort": v_fort, "method": "", "envoy_cid": "", "envoy_name": "", "settled_day": 0, "refused": False}
    due_dt = datetime.date.fromordinal(due_day)
    # Kuzu Law 10: every STRING column explicitly non-NULL.
    conn.execute("CREATE (e:EventNode {id: $id, description: $descr, type: 'homage_due', fort_id: $fort, room_id: $room, room_name: $rn, subject_id: $v, target_id: $l, thread_id: $th, template_key: 'homage_due', state: 'open', juiciness: 3, is_public: true, abs_minute: $at, duration_min: 60, created_date: $today, rumor_t0: -1, detail: $detail})", {"id": hom_id, "descr": f"Homage owed by {v_name} to {l_name}"[:240], "fort": l_fort or "", "room": l_hall or "", "rn": l_hname or "Great Hall", "v": str(vassal_cid), "l": str(liege_cid), "th": str(ev_id or ""), "at": due_day * 1440 + 600, "today": datetime.date.fromordinal(d_ord), "detail": json.dumps(det)})
    due_str = f"{due_dt.day} {due_dt.strftime('%B')}"
    try: instrument_cover.mint_sealed(conn, "homage", liege_cid, vassal_cid, f"Summons to homage: {v_name} is called to swear fealty to {l_name} by {due_str} — in person at court, before a sent envoy, or by sealed letter.", intent="news", drama_ev=hom_id)
    except Exception as exc: print(f"[homage] summons letter skipped: {exc}")
    if vassal_cid == sw._player_id(conn) and v_fort:
        _send_word(conn, f"Your liege {word.tok(liege_cid)} calls for your homage by {due_str}.", [vassal_cid, liege_cid], v_fort, "homage_due", sw._now_abs(conn) or (d_ord * 1440 + 600), bearer=word.steward_of(conn, v_fort))
    return {"ok": True, "ev_id": hom_id, "liege_cid": liege_cid, "due_day": due_day}
def dispatch_liege_envoy(conn, vassal_cid, liege_cid, *, swearing_ev_id="", until_day=0):
    """Lodge a liege envoy into the vassal's swearing hall to receive homage on the liege's behalf."""
    from db import guests, knights, swearing as sw
    if not vassal_cid or not liege_cid or vassal_cid == liege_cid: return {"ok": False, "reason": "no_liege"}
    if sw._is_captive(conn, vassal_cid): return {"ok": False, "reason": "captive"}
    v_fort, l_fort = sw._seat_fort_of_ruler(conn, vassal_cid), sw._seat_fort_of_ruler(conn, liege_cid)
    if swearing_ev_id:
        node, sdet = sw._load_event(conn, swearing_ev_id)
        if node: v_fort, until_day = node["fort_id"] or v_fort, until_day or int(sdet.get("ceremony_day") or (node["abs_minute"] // 1440) or 0)
    pref = ("herald", "chancellor", "steward", "marshal", "seneschal", "knight", "noble")
    cands = [(c, n or "envoy", [str(r).lower() for r in (rs or [])]) for c, n, rs in sw._rows(conn, "MATCH (c:Character) WHERE c.council_of = $l AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles ORDER BY c.id", {"l": liege_cid}) if c not in (liege_cid, vassal_cid) and not sw._is_captive(conn, c)]
    if not cands and l_fort and (tree := sorted(knights._fort_node_tree(conn, l_fort))):
        cands = [(c, n or "envoy", [str(r).lower() for r in (rs or [])]) for c, n, rs in sw._rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $t AND coalesce(c.is_dead, false) = false RETURN c.id, c.name, c.roles ORDER BY c.id", {"t": tree}) if c not in (liege_cid, vassal_cid) and not sw._is_captive(conn, c) and not sw._is_minor(conn, c)]
    if not cands or not v_fort: return {"ok": False, "reason": "no_envoy"}
    cands.sort(key=lambda r: (next((i for i, k in enumerate(pref) if any(k in x for x in r[2])), 99), r[0]))
    envoy_cid, envoy_name, today, hom = cands[0][0], cands[0][1], sw._today_ord(conn), active_homage_for(conn, vassal_cid, liege_cid)
    guests.lodge(conn, v_fort, envoy_cid, reason="homage_envoy", until_day=int(until_day or today + 3), ref_id=swearing_ev_id or (hom["ev_id"] if hom else f"envoy_{vassal_cid}_{today}"))
    if hom: sw._save_detail(conn, hom["ev_id"], dict(hom["detail"], envoy_cid=envoy_cid, envoy_name=envoy_name))
    if swearing_ev_id:
        node, sdet = sw._load_event(conn, swearing_ev_id)
        if node and sdet is not None: sdet["envoy_cid"], sdet["envoy_name"] = envoy_cid, envoy_name; sw._save_detail(conn, swearing_ev_id, sdet)
    return {"ok": True, "envoy_cid": envoy_cid, "envoy_name": envoy_name, "fort_id": v_fort}
def _apply_refusal(conn, vassal, liege, minute, day_ord, room_id, l_fort, hom=None, method="", fact=""):
    from db import drama_engine as de, swearing as sw, word
    did = sw._mint_refused_fealty(conn, vassal, liege, minute, room_id=room_id, fort_id=l_fort)
    if liege != sw._player_id(conn): de._bump_edge(conn, liege, vassal, "OPINION_OF", REFUSED_OPINION_COST)
    sw._ensure_rival(conn, vassal, liege)
    if hom: sw._save_detail(conn, hom["ev_id"], dict(hom["detail"], method=method, settled_day=day_ord, refused=True, deed_id=did), state="lapsed")
    _send_word(conn, fact or f"{word.tok(vassal)} refused homage owed to {word.tok(liege)}.", [vassal, liege], (hom["detail"].get("vassal_fort") if hom else "") or l_fort, "homage_overdue", minute, did)
    return did
def settle_homage(conn, vassal_cid, liege_cid, method, now_min, *, room_id="", llm_verdict=None):
    """Settle homage via 'court_ride' (+8 op/+5 trust), 'envoy' (+3 op), 'letter' (-5 op), or refusal."""
    from db import drama_engine as de, instrument_cover, lieges, life_deeds, swearing as sw, word
    liege_cid, method = liege_cid or lieges.liege_of(conn, vassal_cid), str(method or "letter").strip().lower()
    fail = lambda why: {"ok": False, "reason": why, "method": method, "deed_id": "", "opinion_delta": 0, "narration": ""}
    if method not in HOMAGE_DELTAS: return fail("bad_method")
    if not vassal_cid or not liege_cid or vassal_cid == liege_cid or not sw._alive(conn, liege_cid): return fail("no_liege")
    if sw._is_captive(conn, vassal_cid): return fail("captive")
    minute = int(now_min or sw._now_abs(conn) or (sw._today_ord(conn) * 1440 + 600))
    day_ord, pid = max(1, minute // 1440), sw._player_id(conn)
    v_name, l_name = sw._name_of(conn, vassal_cid) or "the vassal", sw._name_of(conn, liege_cid) or "the liege"
    hom, l_fort = active_homage_for(conn, vassal_cid, liege_cid), sw._seat_fort_of_ruler(conn, liege_cid)
    hall_nm = (hom["room_name"] if hom else "") or "the Great Hall"
    if not hom:
        for (raw_d,) in sw._rows(conn, "MATCH (e:EventNode) WHERE e.type = 'homage_due' AND e.subject_id = $v AND e.target_id = $l AND e.state = 'resolved' RETURN e.detail ORDER BY e.id", {"v": str(vassal_cid), "l": str(liege_cid)}):
            prev = _jload(raw_d)
            if int(prev.get("settled_day") or 0) == day_ord and (prev.get("method") or "") == method:
                return {"ok": True, "already": True, "method": method, "deed_id": prev.get("deed_id") or "", "opinion_delta": 0, "trust_delta": 0, "narration": sp.HOMAGE_NARRATION[method].format(vassal=v_name, liege=l_name, hall=hall_nm)}
    if str(llm_verdict or "").strip().lower() in ("refuse_homage", "refused", "refuse"):
        did = _apply_refusal(conn, vassal_cid, liege_cid, minute, day_ord, room_id, l_fort, hom, method)
        return {"ok": True, "method": method, "refused": True, "deed_id": did, "opinion_delta": REFUSED_OPINION_COST, "narration": sp.HOMAGE_NARRATION["refused"].format(vassal=v_name, liege=l_name, hall=hall_nm)}
    op_d, tr_d, did = HOMAGE_DELTAS[method][0], HOMAGE_DELTAS[method][1], life_deeds.oath_of_fealty(conn, vassal_cid, liege_cid, minute, place_id=room_id) or ""
    if liege_cid != pid:
        if op_d: de._bump_edge(conn, liege_cid, vassal_cid, "OPINION_OF", op_d)
        if tr_d: de._bump_edge(conn, liege_cid, vassal_cid, "TRUST_OF", tr_d)
    if method == "letter":
        try: instrument_cover.mint_sealed(conn, "homage", vassal_cid, liege_cid, sp.SILENT_NARRATION["sworn"].format(name=v_name, lord=l_name), drama_ev=hom["ev_id"] if hom else f"homage_{vassal_cid}_{day_ord}")
        except Exception: pass
    if hom:
        sw._save_detail(conn, hom["ev_id"], dict(hom["detail"], method=method, settled_day=day_ord, deed_id=did, refused=False), state="resolved")
        snode, sdet = sw._load_event(conn, hom["detail"].get("source_ev_id") or "")
        if snode and sdet is not None: sdet.update(homage_done=True, homage_method=method); sw._save_detail(conn, snode["id"], sdet)
    _send_word(conn, f"{word.tok(vassal_cid)} swore homage to {word.tok(liege_cid)}.", [vassal_cid, liege_cid], l_fort or sw._seat_fort_of_ruler(conn, vassal_cid), "homage", minute, did)
    try:
        from db import herald
        if method == "court_ride" and did and l_fort and (hcid := herald._map(conn).get(liege_cid)): herald.proclaim(conn, hcid, did, l_fort, minute, require_known=False)
    except Exception: pass
    return {"ok": True, "method": method, "deed_id": did, "opinion_delta": op_d, "trust_delta": tr_d, "narration": sp.HOMAGE_NARRATION[method].format(vassal=v_name, liege=l_name, hall=hall_nm)}
def daily_homage_pass(conn, d_ord):
    """Expire overdue 60-day homage obligations (postponing cleanly while vassal is captive/infant)."""
    from db import lieges, swearing as sw, word
    d_ord, overdue, postponed, cancelled = int(d_ord if d_ord is not None else sw._today_ord(conn)), 0, 0, 0
    for eid, vassal, liege, absm, raw in sw._rows(conn, "MATCH (e:EventNode) WHERE e.type = 'homage_due' AND e.state IN ['open', 'scheduled', 'pending'] RETURN e.id, e.subject_id, e.target_id, e.abs_minute, e.detail ORDER BY e.id"):
        det = _jload(raw); due_day = int(det.get("due_day") or (int(absm or 0) // 1440))
        if not sw._alive(conn, vassal) or not sw._alive(conn, liege) or lieges.liege_of(conn, vassal) != liege:
            sw._save_detail(conn, eid, det, state="cancelled"); cancelled += 1; continue
        if d_ord < due_day: continue
        if sw._is_captive(conn, vassal) or sw._is_infant(conn, vassal, d_ord):
            new_due = d_ord + HOMAGE_POSTPONE_DAYS; det["due_day"] = new_due; sw._save_detail(conn, eid, det, abs_minute=new_due * 1440 + 600); postponed += 1; continue
        _apply_refusal(conn, vassal, liege, due_day * 1440 + 600, due_day, "", det.get("liege_fort") or sw._seat_fort_of_ruler(conn, liege), {"ev_id": eid, "detail": det}, "", f"{word.tok(vassal)} let the days pass without swearing homage to {word.tok(liege)}.")
        overdue += 1
    return {"overdue": overdue, "postponed": postponed, "cancelled": cancelled}
def offer_liege_hall_homage(conn, room_id, pid, now_min=None):
    """Return homage banner payload when player stands in liege's Great Hall (or coronation venue) with active homage_due."""
    from db import lieges, swearing as sw
    if not conn or not room_id or not pid or not (hom := active_homage_for(conn, pid)): return None
    liege_id = hom["liege_cid"]
    if not liege_id or not sw._alive(conn, liege_id) or lieges.liege_of(conn, pid) != liege_id: return None
    l_hall, _ = sw._find_great_hall(conn, hom["fort_id"] or sw._seat_fort_of_ruler(conn, liege_id))
    matches = room_id in ({hom["room_id"], l_hall} - {""}) or any(r_id == room_id or matches_cathedral_room(conn, room_id, _jload(raw_d).get("venue")) for _eid, r_id, raw_d in sw._rows(conn, "MATCH (e:EventNode) WHERE e.type = 'coronation' AND e.subject_id = $l AND e.state IN ['scheduled', 'gathering', 'open'] RETURN e.id, e.room_id, e.detail ORDER BY e.id", {"l": liege_id}))
    if not matches: return None
    today, due_day = ((int(now_min) // 1440) if now_min else sw._today_ord(conn)), int(hom["detail"].get("due_day") or (hom["abs_minute"] // 1440))
    return {"ev_id": hom["ev_id"], "liege_id": liege_id, "liege_name": hom["detail"].get("liege_name") or sw._name_of(conn, liege_id) or "your liege", "due_day": due_day, "days_left": max(0, due_day - today), "can_swear": bool(not sw._is_captive(conn, pid) and not sw._is_infant(conn, pid, today) and not sw._is_captive(conn, liege_id))}
