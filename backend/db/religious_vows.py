"""religious_vows.py — Live Religious Vows, Celibacy & Succession Enforcement (OI-4680)."""
import datetime, json
from db import ages, death_engine, deeds, dungeon, kin, location_chain, religion, religion_catalog as catalog, workplace
from db.monastery_life import _VOW_ROLES as VOW_ROLES

_RULER_ROLES = frozenset({"Ruler", "King", "Duke", "Count", "Baron", "Emperor"})
_MON_KINDS = frozenset({"monastery", "abbey", "priory", "convent", "cloister", "madrasa"})
_SACRED_KINDS = _MON_KINDS | frozenset({"church", "chapel", "cathedral", "mosque", "synagogue", "temple", "hof", "shrine"})
MAX_REALM_VOWS_PER_MONTH, RITE_DELAY_DAYS = 2, 2
_rows, _one = religion._rows, religion._one

def _today_ord(conn, day=None):
    if day is not None: return int(day.toordinal() if hasattr(day, "toordinal") else day)
    r = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return r[0].toordinal() if r and r[0] else datetime.date(1066, 10, 14).toordinal()
def is_vowed_roles(roles): return any(str(r).lower() in VOW_ROLES for r in (roles or ()))
def vow_role_for(faith_id, gender):
    cl = (catalog.get(catalog.resolve_id(faith_id or "")) or {}).get("clergy") or {}
    return cl.get("nun") if str(gender or "").lower().startswith("f") else cl.get("monk")
def _skind(blob):
    b = workplace._blob(blob)
    return str(b.get("charter_subcategory") or b.get("kind") or b.get("religious_plan") or "").strip().lower()

def _find_house(conn, cid):
    loc = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
    lid = str(loc[0]) if loc and loc[0] else ""
    co, fort = (location_chain.county_of_location(conn, lid), location_chain.fort_of_location(conn, lid)) if lid else ("", "")
    cands = []
    if co:
        seen_s = set()
        for q in (
            "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, ''), coalesce(s.blob, '') ORDER BY s.id",
            "MATCH (co:LocationNode {id: $co})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, ''), coalesce(s.blob, '') ORDER BY s.id",
        ):
            for sid, sname, blob in _rows(conn, q, {"co": co}):
                if sid in seen_s: continue
                seen_s.add(sid)
                k, low = _skind(blob), str(sname or "").lower()
                if k in _MON_KINDS or any(w in low for w in ("monastery", "abbey", "priory", "convent")): cands.append((0, str(sid)))
                elif k in _SACRED_KINDS or any(w in low for w in ("church", "chapel", "cathedral", "mosque", "temple")): cands.append((1, str(sid)))
    return sorted(cands)[0][1] if cands else str(fort or lid or "")

def can_take_vows(conn, char_id, *, faith=None, allow_ruler=False, day=None):
    """Hard eligibility gate for religious vows. -> (bool, reason)."""
    if not char_id: return False, "unknown soul"
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, coalesce(c.is_dead, false), coalesce(c.gender, ''), c.roles, coalesce(c.gaoled_until_day, 0)", {"c": str(char_id)})
    if not row or row[1]: return False, "not living"
    dob, gender, roles, gaoled = row[0], str(row[2] or ""), list(row[3] or []), int(row[4] or 0)
    if is_vowed_roles(roles): return False, "already bound by religious vows"
    d_ord = _today_ord(conn, day)
    if dungeon.held(conn, str(char_id)) or gaoled > d_ord: return False, "held in captivity"
    if dob:
        d = datetime.date.fromordinal(d_ord)
        if ages.is_minor(d.year - dob.year - ((d.month, d.day) < (dob.month, dob.day))): return False, "too young to take vows"
    if _one(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(s:Character) WHERE coalesce(s.is_dead, false) = false RETURN s.id ORDER BY s.id LIMIT 1", {"c": str(char_id)}): return False, "married souls cannot take vows"
    if not allow_ruler and ((set(roles) & _RULER_ROLES) or _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1", {"c": str(char_id)})): return False, "a landed ruler must abdicate to take vows"
    rid = catalog.resolve_id(faith or (religion.religion_of(conn, str(char_id))[0] or ""))
    cl = (catalog.get(rid) or {}).get("clergy") or {}
    if not bool(cl.get("celibate")) or (not cl.get("monk") and not cl.get("nun")):
        return False, "this faith keeps no monastic vows"
    return (True, "") if vow_role_for(rid, gender) else (False, "this faith's monastic order is closed to that sex")


def can_offer_vows(conn, proposer_id, target_id, *, day=None):
    """Eligibility for proposer urging target into religious vows: celibate faith,
    shared faith, and kin or household/liege authority. -> (bool, reason)."""
    pid, tid = str(proposer_id or ""), str(target_id or "")
    if not pid or not tid or pid == tid:
        return False, "choose another soul"
    ok, why = can_take_vows(conn, tid, day=day)
    if not ok:
        return False, why
    pf = catalog.resolve_id(religion.religion_of(conn, pid)[0] or "")
    tf = catalog.resolve_id(religion.religion_of(conn, tid)[0] or "")
    if pf and tf and pf != tf:
        return False, "they do not share your faith"
    if tid in kin.close_kin(conn, pid, include_self=False):
        return True, ""
    p_home = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": pid})
    t_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, ''), coalesce(c.serves_cid, ''), coalesce(c.council_of, '')", {"c": tid})
    if t_row:
        t_home, t_serves, t_council = str(t_row[0] or ""), str(t_row[1] or ""), str(t_row[2] or "")
        if t_serves == pid or t_council == pid:
            return True, ""
        ph = str(p_home[0] or "") if p_home else ""
        if ph and t_home and t_home == ph:
            return True, ""
        t_anchor = t_home
        if not t_anchor:
            sl = _one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"c": tid})
            t_anchor = str(sl[0] or "") if sl else ""
        t_keep = location_chain.fort_of_location(conn, t_anchor) if t_anchor else ""
        if t_keep:
            if ph and location_chain.fort_of_location(conn, ph) == t_keep:
                return True, ""
            from db import household_roles as _hr
            if _hr.lord_of_keep(conn, t_keep) == pid:
                return True, ""
    return False, "you have no authority to urge vows upon them"

def vows_acceptance(conn, proposer_id, target_id, day_ord=None, *, via="parley"):
    """Deterministic consent scorer (headless / letter / LLM-down). -> (accepted, score, reason)."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits, coalesce(c.piety, 0)", {"c": str(target_id)})
    traits, piety = set((row[0] if row else None) or ()), int((row[1] if row else 0) or 0)
    op_r = _one(conn, "MATCH (a:Character {id: $t})-[r:OPINION_OF]->(b:Character {id: $p}) RETURN coalesce(r.score, 0)", {"t": str(target_id), "p": str(proposer_id)})
    op = int(op_r[0]) if op_r else 0
    widowed = bool(_one(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(s:Character) WHERE coalesce(s.is_dead, false) = true RETURN s.id ORDER BY s.id LIMIT 1", {"c": str(target_id)}))
    hr = _one(conn, "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(:TitleNode) RETURN min(r.line_of_succession)", {"c": str(target_id)})
    rank = int(hr[0]) if hr and hr[0] is not None else 0
    score = 5 + (max(-25, op // 3) if op < 0 else min(15, op // 5)) + (20 if widowed else 0) + (10 if piety >= 40 else 0)
    score += sum(w for tr, w in (("Zealous", 35), ("Content", 20), ("Humble", 15), ("Chaste", 15), ("Ambitious", -40), ("Lustful", -35), ("Cynical", -30), ("Greedy", -20)) if tr in traits)
    score += (-40 if rank == 1 else (-5 if rank >= 2 else 0)) + (-5 if via == "letter" else 0)
    if str(target_id) in kin.close_kin(conn, str(proposer_id), include_self=False) and rank != 1: score += 10
    if score >= 0: return True, score, ("devout calling" if ("Zealous" in traits or widowed) else "accepts the cloister")
    if rank == 1: return False, score, "refuses to forfeit their inheritance"
    return False, score, ("has no wish for the cloister" if (traits & {"Ambitious", "Lustful", "Cynical"}) else "declines to take holy vows")

def _apply_refusal(conn, proposer_id, target_id):
    from db import drama_engine as de
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": str(target_id)})
    hr = _one(conn, "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(:TitleNode) WHERE r.line_of_succession = 1 RETURN min(r.line_of_succession)", {"c": str(target_id)})
    de._bump_edge(conn, str(target_id), str(proposer_id), "OPINION_OF", -20 if ((hr and hr[0] is not None) or "Ambitious" in set((row[0] if row else None) or ())) else -12)

def schedule_vows_rite(conn, novitiate_id, *, house_id="", sponsor_id="", day=None):
    """Mint a scheduled vows_rite EventNode via religion_ceremonies."""
    from db import religion_ceremonies as rc
    d_ord, hid = _today_ord(conn, day), str(house_id or "") or _find_house(conn, str(novitiate_id))
    ev_id = rc.schedule_vows_rite(conn, hid, str(novitiate_id), datetime.date.fromordinal(d_ord), sponsor_cid=str(sponsor_id or ""))
    return ({"ok": True, "event_id": ev_id, "rite_day": d_ord, "house_id": hid, "reason": ""} if ev_id else {"ok": False, "event_id": "", "rite_day": d_ord, "house_id": hid, "reason": "could not schedule vows rite"})
def propose_vows(conn, proposer_id, target_id, *, house_id="", via="parley", llm_verdict=None, day=None):
    """Propose vows with dual-control (llm_verdict or deterministic persuasion)."""
    d_ord = _today_ord(conn, day)
    if not proposer_id or not target_id or str(proposer_id) == str(target_id): return {"ok": False, "accepted": False, "event_id": "", "rite_day": 0, "house_id": "", "reason": "choose another living soul"}
    ok, why = can_take_vows(conn, str(target_id), day=d_ord)
    if not ok: return {"ok": False, "accepted": False, "event_id": "", "rite_day": 0, "house_id": "", "reason": why}
    hid = str(house_id or "") or _find_house(conn, str(target_id))
    acc, reason = ((str(llm_verdict).strip().lower() in ("accept", "accepted", "accept_vows", "yes", "true", "1"), "answered in parley") if llm_verdict is not None else vows_acceptance(conn, str(proposer_id), str(target_id), d_ord, via=via)[::2])
    if not acc:
        _apply_refusal(conn, proposer_id, target_id)
        return {"ok": True, "accepted": False, "event_id": "", "rite_day": 0, "house_id": hid, "reason": reason}
    sched = schedule_vows_rite(conn, str(target_id), house_id=hid, sponsor_id=str(proposer_id), day=(d_ord if via == "monastery" else d_ord + RITE_DELAY_DAYS))
    return {"ok": bool(sched["ok"]), "accepted": True, "event_id": sched["event_id"], "rite_day": sched["rite_day"], "house_id": sched["house_id"], "reason": sched.get("reason") or reason}
def _re_dress(conn, cid, faith_id, gender, d_ord):
    today_d = datetime.date.fromordinal(int(d_ord))
    for fn in (lambda: __import__("db.outfit_store", fromlist=["outfit_store"]).dress(conn, cid, today=today_d, faith=faith_id),
               lambda: __import__("db.physique", fromlist=["physique"]).stamp_facial_hair(conn, cid, today=today_d),
               lambda: (__import__("db.dressing", fromlist=["dressing"]).write_hair(conn, cid, lambda p: p.update(hair_length="shorn", hair_style="tonsure"))
                        if (((catalog.get(faith_id) or {}).get("clergy") or {}).get("celibate") in (True, "monastic") and not str(gender or "").lower().startswith("f")) else None)):
        try: fn()
        except Exception: pass

def resolve_vows_rite(conn, event_id, *, attended=False, day=None):
    """Resolve vows_rite: role, anchor, outfit/tonsure, permanent HEIR_TO strip, public vows deed."""
    ev = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail, e.room_id, e.fort_id, e.abs_minute", {"id": str(event_id)})
    if not ev: return {"ok": False, "event_id": str(event_id), "reason": "vows rite not found"}
    state, raw_det, room_id, fort_id, abs_min = ev
    det = json.loads(raw_det or "{}") if raw_det else {}
    nov_id = str(det.get("novitiate") or "")
    if state in ("occurred", "resolved"): return {"ok": True, "already": True, "event_id": str(event_id), "novitiate_id": nov_id, "house_id": str(det.get("house_id") or ""), "role": str(det.get("vow_role") or ""), "deed_id": str(det.get("deed_id") or "")}
    d_ord = int(det.get("rite_day") or (int(abs_min or 0) // 1440) or _today_ord(conn, day))
    fid = catalog.resolve_id(det.get("faith") or (religion.religion_of(conn, nov_id)[0] or "rel_catholic"))
    ok, why = can_take_vows(conn, nov_id, faith=fid, allow_ruler=bool(det.get("abdication")), day=d_ord)
    if not ok: conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'cancelled'", {"id": str(event_id)}); return {"ok": False, "event_id": str(event_id), "novitiate_id": nov_id, "reason": why}
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, ''), coalesce(c.gender, ''), c.roles", {"c": nov_id})
    nov_name, gender, roles = str(crow[0]), str(crow[1]), list(crow[2] or [])
    vow_role = str(det.get("vow_role") or "") or vow_role_for(fid, gender) or "Monk"
    house_id, sponsor_id, off_id = str(det.get("house_id") or "") or _find_house(conn, nov_id), str(det.get("sponsor") or ""), str(det.get("officiant") or "")
    affected = {str(r[0]) for r in _rows(conn, "MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode) RETURN t.id", {"c": nov_id})}
    for pc in (kin.close_kin(conn, nov_id, include_self=False) | ({sponsor_id} if sponsor_id else set())): affected |= {str(r[0]) for r in _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"p": str(pc)})}
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": nov_id, "r": [r for r in roles if r != "Heir"] + ([] if vow_role in roles else [vow_role])})
    try: conn.execute("MATCH (c:Character {id: $c})-[b:BETROTHED_TO]-(:Character) DELETE b", {"c": nov_id})
    except Exception: pass
    conn.execute("MATCH (c:Character {id: $c})-[r:HEIR_TO]->(:TitleNode) DELETE r", {"c": nov_id})
    for tid in sorted(affected): death_engine.refresh_heirs(conn, tid)
    if house_id: workplace.anchor_home(conn, nov_id, house_id, assign_bed=True); workplace.set_workplace(conn, nov_id, house_id, role=vow_role)
    _re_dress(conn, nov_id, fid, gender, d_ord)
    hrow = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN coalesce(l.name, '')", {"id": house_id}) if house_id else None
    hname, county_id = (hrow[0] if hrow and hrow[0] else "the cloister"), location_chain.county_of_location(conn, house_id or room_id or fort_id) or ""
    wits = (set(det.get("congregation") or ()) | set(kin.close_kin(conn, nov_id, include_self=False)) | ({w["id"] for w in workplace.workers_or_located(conn, house_id)} if house_id else set()) | ({sponsor_id} if attended and sponsor_id else set())) - {nov_id}
    deeds.configure(conn)
    deed_id = deeds.record(conn, "vows", nov_id, partner_ids=tuple(x for x in (sponsor_id, off_id) if x and x != nov_id)[:1], place_id=house_id or room_id or fort_id, county_id=county_id, minute=int(abs_min or d_ord * 1440 + 600), deed_id=f"deed_vows_{nov_id}_{d_ord}", roles={nov_id: "vowed"}, witnesses=sorted(wits), text=f"{nov_name} took vows as {vow_role} at {hname}.")
    religion.grant_piety(conn, nov_id, 15, reason="took religious vows")
    if attended and sponsor_id and sponsor_id != nov_id: religion.grant_piety(conn, sponsor_id, 5, reason="attended vows rite")
    det.update(deed_id=deed_id, attended=bool(attended), vow_role=vow_role, house_id=house_id)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'occurred', e.detail = $d", {"id": str(event_id), "d": json.dumps(det)})
    return {"ok": True, "event_id": str(event_id), "novitiate_id": nov_id, "house_id": house_id, "role": vow_role, "celibate": bool(((catalog.get(fid) or {}).get("clergy") or {}).get("celibate")), "deed_id": deed_id, "attended": bool(attended)}
def player_abdicate_to_vows(conn, player_id, *, house_id="", day=None, locations=None):
    """Non-death abdication into vows: skips kill/bodies/WIDOW_OF/funeral; leaves former lord alive in monastery."""
    pid = str(player_id or "")
    prow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_dead, false)", {"c": pid})
    if not prow or prow[1] or "Player" not in (prow[0] or ()): return {"ok": False, "reason": "not the living player"}
    d_ord = _today_ord(conn, day)
    ok, why = can_take_vows(conn, pid, allow_ruler=True, day=d_ord)
    if not ok: return {"ok": False, "reason": why}
    titles = sorted(_rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id, t.name, t.tier, coalesce(t.succession_law, 'primogeniture')", {"c": pid}), key=lambda r: (-death_engine.TIER_ORDER.get(r[2], 0), str(r[0])))
    if not titles: return {"ok": False, "reason": "you hold no seat to pass to an heir"}
    line = death_engine.line_of_succession(conn, pid, titles[0][3])
    if not line: return {"ok": False, "reason": "no living eligible heir exists for your primary seat"}
    heir_id, at_min, hid = str(line[0]), d_ord * 1440 + 600, str(house_id or "") or _find_house(conn, pid)
    sched = schedule_vows_rite(conn, pid, house_id=hid, sponsor_id=heir_id, day=d_ord)
    if not sched.get("ok"): return {"ok": False, "reason": sched.get("reason") or "could not schedule abdication rite"}
    erow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": sched["event_id"]})
    edet = dict(json.loads(erow[0] or "{}") if erow else {}, abdication=True)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": sched["event_id"], "d": json.dumps(edet)})
    death_engine.ensure_schema(conn)
    conn.execute("BEGIN TRANSACTION")
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": pid, "r": [r for r in (prow[0] or ()) if r not in (_RULER_ROLES | {"Player"})]})
        transferred = death_engine.resolve_succession(conn, pid, at_min, new_player_cid=heir_id)
        conn.execute("COMMIT")
    except Exception:
        try: conn.execute("ROLLBACK")
        except Exception: pass
        raise
    res = resolve_vows_rite(conn, sched["event_id"], attended=True, day=d_ord)
    for t in transferred: death_engine.refresh_heirs(conn, t["title_id"])
    try: __import__("db.heir", fromlist=["heir"]).on_succeeded(conn, pid, heir_id, locations=locations, at_minute=at_min, first=False)
    except Exception as exc: print(f"[vows] heir.on_succeeded skipped: {exc}")
    hrow = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.name, '')", {"c": heir_id})
    heir_name = str(hrow[0]) if hrow and hrow[0] else ""
    return {"ok": True, "former_player_id": pid, "new_player_id": heir_id, "heir_id": heir_id, "heir_name": heir_name, "house_id": res.get("house_id") or hid, "event_id": sched["event_id"], "deed_id": res.get("deed_id") or "", "role": res.get("role") or "", "titles": transferred}
def daily_vows_tick(conn, day):
    """Resolve overdue vows_rite EventNodes daily; monthly keyed autonomous realm vows roll."""
    d_ord, resolved, scheduled = _today_ord(conn, day), [], []
    for (ev_id,) in _rows(conn, "MATCH (e:EventNode) WHERE e.template_key = 'vows_rite' AND e.state = 'scheduled' AND e.abs_minute < $cut RETURN e.id ORDER BY e.abs_minute, e.id", {"cut": d_ord * 1440}):
        if resolve_vows_rite(conn, str(ev_id), attended=False, day=d_ord).get("ok"): resolved.append(str(ev_id))
    if d_ord % 30 == 23:
        month, by_co = d_ord // 30, {}
        for sid, sname, blob in _rows(conn, "MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, coalesce(s.name, ''), coalesce(s.blob, '') ORDER BY s.id"):
            if _skind(blob) in _MON_KINDS or any(w in str(sname or "").lower() for w in ("monastery", "abbey", "priory")):
                co = location_chain.county_of_location(conn, str(sid))
                if co and co not in by_co: by_co[co] = str(sid)
        prim = {str(r[0]) for r in _rows(conn, "MATCH (c:Character)-[r:HEIR_TO]->(:TitleNode) WHERE r.line_of_succession = 1 RETURN DISTINCT c.id")} if by_co else set()
        for cid, traits, lid in (_rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles AND coalesce(c.council_of, '') = '' RETURN c.id, c.visible_traits, l.id ORDER BY c.id") if by_co else ()):
            if len(scheduled) >= MAX_REALM_VOWS_PER_MONTH: break
            co = location_chain.county_of_location(conn, str(lid))
            hid = by_co.get(co)
            tset = set(traits or ())
            p = 0.06 if "Zealous" in tset else (0.025 if (tset & {"Content", "Humble"}) else 0.0)
            if not hid or str(cid) in prim or p <= 0.0 or religion.h01(f"realm_vows|{cid}|{month}") >= p: continue
            hf, cf = catalog.resolve_id(religion.county_faith(conn, co) or ""), catalog.resolve_id(religion.religion_of(conn, str(cid))[0] or "")
            if (not hf or not cf or hf == cf) and can_take_vows(conn, str(cid), day=d_ord)[0]:
                s = schedule_vows_rite(conn, str(cid), house_id=hid, day=d_ord + RITE_DELAY_DAYS)
                if s.get("ok"): scheduled.append(s["event_id"])
    return {"resolved": resolved, "scheduled": scheduled}
def offer_check(conn, pid, tid, kind, detail=None):
    if not pid or not tid or str(pid) == str(tid): return {"ok": False, "reason": "choose another soul", "detail": {}}
    det = dict(detail or {})
    if kind == "take_vows":
        ok, why = can_offer_vows(conn, str(pid), str(tid))
        return ({"ok": False, "reason": why, "detail": {}} if not ok
                else {"ok": True, "reason": "", "detail": {"house_id": det.get("house_id") or ""}})
    deeds.configure(conn)
    did = str(det.get("deed_id") or "")
    if not did:
        r = _one(conn, "MATCH (p:Character {id: $p})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) WHERE d.victim_id = $t AND coalesce(d.absolved, false) = false RETURN d.id ORDER BY d.minute DESC, d.id LIMIT 1", {"p": str(pid), "t": str(tid)})
        did = str(r[0]) if r else ""
    return ({"ok": True, "reason": "", "detail": {"deed_id": did, "coin_d": int(det.get("coin_d") or 0)}} if did else {"ok": False, "reason": "no unabsolved wrong between you", "detail": {}})
def contract_answer(conn, kind, proposer_id, target_id, day_ord, detail, via="parley"):
    if kind == "take_vows":
        ok, why = can_take_vows(conn, str(target_id), day=int(day_ord))
        if not ok: return "refused", why
        v = (detail or {}).get("llm_verdict")
        acc, why = (str(v).strip().lower() in ("accept", "accepted", "accept_vows", "yes", "true", "1"), "answered") if v is not None else vows_acceptance(conn, str(proposer_id), str(target_id), int(day_ord), via=via)[::2]
        if not acc: _apply_refusal(conn, proposer_id, target_id)
        return ("accepted" if acc else "refused"), why
    r = _one(conn, "MATCH (a:Character {id: $t})-[r:OPINION_OF]->(b:Character {id: $p}) RETURN coalesce(r.score, 0)", {"t": str(target_id), "p": str(proposer_id)})
    return ("refused", "their grievance runs too deep") if ((int(r[0]) if r else 0) <= -60 and int((detail or {}).get("coin_d") or 0) < 24) else ("accepted", "accepts the amends")
def seal_amends(conn, actor_id, victim_id, detail, day_ord):
    did, coin_d = str((detail or {}).get("deed_id") or ""), max(0, int((detail or {}).get("coin_d") or 0))
    try:
        _cf = __import__("db.confession", fromlist=["confession"])
        if _cf.faith_mode_of(conn, str(actor_id)) == "law_amends":
            return _cf.perform_noncleric_atonement(conn, str(actor_id), did, mode="amends", victim_id=str(victim_id), coin_d=coin_d, day=int(day_ord))
    except ImportError: pass
    from db import drama_engine as de, purse, virtues
    if coin_d > 0:
        if purse.balance(conn, (purse.CHAR, str(actor_id))) < coin_d: return {"ok": False, "reason": "not enough coin for amends"}
        purse.transfer(conn, (purse.CHAR, str(actor_id)), (purse.CHAR, str(victim_id)), coin_d, "amends", day_ord=int(day_ord))
    if did: deeds.configure(conn); deeds.set_outcome(conn, did, "amends", absolved=True, absolved_by=str(victim_id))
    virtues.judge(conn, str(victim_id), str(actor_id), ("Just", "Honest"), (), 0.8, "amends_restitution", deed_id=did, graced=True)
    de._bump_edge(conn, str(victim_id), str(actor_id), "OPINION_OF", min(20, 8 + coin_d // 12))
    return {"ok": True, "deed_id": did, "coin_d": coin_d}
